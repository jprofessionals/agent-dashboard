"""HTTP service: pages, state.json, panel scripts and the reply endpoint.

File names come only from the registry and the ID or type patterns, never raw paths.
"""

import json
import logging
import os
import re
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs, quote, urlsplit

from . import __version__, access, artifacts, attachments, delivery, discussions, documents, redaction, registry, state, store, validate

MAX_BODY = 16 * 1024
# Base64 attachment bytes plus bounded reply metadata. Text limits remain unchanged.
MAX_IMAGE_BODY = 28 * 1024 * 1024
MAX_TEXT = 8000
MAX_OPTION = 200
LOOPBACK = ("127.0.0.1", "localhost")
ROUTE_RE = re.compile(r"^/d/([a-z0-9][a-z0-9._-]{0,39})/([a-z0-9][a-z0-9._-]{0,39})(/.*)?$")
PROJECT_RE = re.compile(r"^/p/([a-z0-9][a-z0-9._-]{0,39})(/)?$")
PANEL_PATH_RE = re.compile(r"^/panels/([a-z0-9][a-z0-9-]{0,39})\.js$")
ARTIFACT_PATH_RE = re.compile(
    r"^/artifacts/([a-z0-9][a-z0-9._-]{0,39})/([0-9a-f]{64})"
    r"(/|/files/([A-Za-z0-9][A-Za-z0-9._-]{0,99}))?$")
RID_RE = re.compile(r"^r-(\d+)$")
ATTACHMENT_PATH_RE = re.compile(r"^/attachments/(r-[0-9]+)/([0-9a-f]{64}\.(?:png|jpg|bin))$")
JSON = "application/json; charset=utf-8"
HTML = "text/html; charset=utf-8"
JS = "text/javascript; charset=utf-8"
STATIC = {"app.css": "text/css; charset=utf-8", "artifacts.css": "text/css; charset=utf-8",
          "dashboard.js": JS, "overview.js": JS, "interview.js": JS, "secret-spans.js": JS,
          "interview-copy.js": JS, "project-info.js": JS, "text-format.js": JS,
          "interview.css": "text/css; charset=utf-8"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
       "base-uri 'none'; form-action 'none'")


def _list(x):
    return x if isinstance(x, list) else []


def _err(msg):
    return {"ok": False, "error": msg}


def _secret_err(msg, field):
    # The browser highlights the matches itself from these patterns, so the
    # rejected value never needs to be echoed back or logged.
    return dict(_err(msg), patterns=[dict(p) for p in redaction.PATTERNS], field=field)


def _masked(value):
    """redaction.mask on a string, or on each string inside a hand-written list or dict value.

    Dict keys are masked as well as values; keys that mask to the same text
    collapse into one entry, which only affects this display copy.
    """
    if isinstance(value, str):
        return redaction.mask(value)
    if isinstance(value, list):
        return [_masked(v) for v in value]
    if isinstance(value, dict):
        return {_masked(k): _masked(v) for k, v in value.items()}
    return value


def _presented_replies(replies):
    """Presentation copy of view["replies"] for state.json, with legacy secrets masked (#18).

    Only text, revisitWhen and attachment names are masked; option, context,
    author and every identifier stay as stored. derive() has already run on the
    raw replies, so pending, attention, contextState and conflicts are
    unaffected, and the CLI masks its own output from its own derive. Every
    reply and attachment dict here is new: the snapshot cache, the derive
    result and the stored logs never see a masked value. redacted is true
    exactly when masking changed one of those fields.
    """
    out = []
    for reply in replies:
        item, changed = dict(reply), False
        for key in ("text", "revisitWhen"):
            if key in reply:
                item[key] = _masked(reply[key])
                changed |= item[key] != reply[key]
        if isinstance(reply.get("attachments"), list):
            files = []
            for f in reply["attachments"]:
                if isinstance(f, dict) and "name" in f:
                    name = _masked(f["name"])
                    changed |= name != f["name"]
                    f = dict(f, name=name)
                files.append(f)
            item["attachments"] = files
        item["redacted"] = changed
        out.append(item)
    return out


def _is_open(card):
    return card.get("status", "open") == "open"


def _web(name):
    return resources.files("agent_dashboard").joinpath("web", name).read_bytes()


def _is_project_info(entry):
    return entry["id"].split("/")[1] == validate.PROJECT_INFO_DASHBOARD


def _project_info(entry, doc):
    """The server-produced projectInfo object for the reserved dashboard's state document.

    The stored section is re-validated here: status.json is a file anyone on the
    host may edit, so invalid data yields an error and never the raw section.
    """
    base = {"dashboardId": entry["id"], "role": entry.get("agentRole"), "goal": entry.get("goal")}
    if doc["read"] == "failed":
        return dict(base, error="status.json is unreadable")
    # On a missing file the snapshot still holds the last good copy; ignore it.
    status = doc["status"] if doc["read"] == "ok" else None
    if status is not None and not isinstance(status, dict):
        return dict(base, error="status.json is not a JSON object")
    section = (status or {}).get(validate.PROJECT_INFO)
    if validate.PROJECT_INFO in (status or {}):
        errs = validate.check_project_info(section)
        if errs:
            more = f" (and {len(errs) - 1} more)" if len(errs) > 1 else ""
            return dict(base, error=errs[0] + more)
    report = doc["delivery"]
    updated = (status or {}).get("updated")
    return dict(
        base,
        updated=updated if isinstance(updated, str) else None,
        handover=section.get("handover") if section else None,
        cards=section["cards"] if section else None,
        coverage=state.project_info_coverage(section) if section else {},
        delivery={"state": report.get("state"), "reason": report.get("reason", "")} if report else None,
        unacked=len(doc["view"]["unacked"]),
        permission=doc["viewer"]["permission"],
    )


class App:
    def __init__(self, registry_root, cfg):
        self.registry_root = registry_root
        self.cfg = cfg
        self.lock = threading.Lock()  # guards reply appends and the cache
        self.cache = {}  # dashboard id -> last good status, replies, acks
        self.hosts = set()
        self.origins = set()

    def entry(self, dash_id):
        """The registry entry, or None when unregistered, broken or its folder is gone."""
        try:
            e = registry.get(self.registry_root, dash_id)
        except (registry.RegistryError, OSError):
            return None
        return e if e and os.path.isdir(e["dir"]) else None

    def snapshot(self, entry):
        """Read the three files, keeping the last good copy of anything unreadable."""
        folder = entry["dir"]
        with self.lock:
            c = self.cache.setdefault(entry["id"], {"status": None, "replies": [], "acks": []})
            read, error = "ok", None
            try:
                c["status"] = store.read_status(folder)
            except FileNotFoundError:
                read = "missing"
            except (OSError, ValueError) as e:
                read, error = "failed", str(e)
            log_read, log_error = "ok", None
            try:
                replies, acks = store.read_replies(folder), store.read_acks(folder)
                c["replies"], c["acks"] = replies, acks
            except (OSError, store.CorruptLog) as e:
                log_read, log_error = "failed", str(e)
            return {"status": c["status"], "read": read, "error": error,
                    "replies": c["replies"], "acks": c["acks"],
                    "logRead": log_read, "logError": log_error}

    def state_doc(self, entry, user=None, include_links=True, present=True):
        snap = self.snapshot(entry)
        try:
            inbox, inbox_error = store.read_inbox(entry["dir"]), None
        except (OSError, ValueError):
            inbox, inbox_error = None, "Inbox check record unreadable"
        ui = self.cfg["ui"]
        view = state.derive(snap["status"], snap["replies"], snap["acks"],
                            noack_minutes=ui["noack_minutes"],
                            owning_user=access.owning_user(self.cfg, entry["id"].split("/")[0]),
                            multiuser=access.is_multiuser(self.cfg))
        # Presentation copy (#18): derive ran on the raw values; its result is not modified.
        if present:
            view = dict(view, replies=_presented_replies(view["replies"]))
        discussion = None
        if discussions.enabled(snap["status"]):
            try:
                discussion = {"archive": discussions.presented(discussions.lifecycle(entry["dir"])),
                              "history": discussions.question_history(entry["dir"])}
            except (OSError, ValueError):
                discussion = {"error": "Interview history or archive receipt unreadable; writes disabled"}
        linked = []
        found, _ = self.readable_entries(user, entry["id"].split("/")[0]) if include_links else ([], [])
        for e in found:
            if e["id"] == entry["id"]:
                continue
            try:
                d = store.read_status(e["dir"])
                if discussions.enabled(d) and d["discussion"].get("originId") == entry["id"]:
                    linked.append({"id": e["id"], "title": e["title"],
                                   "archive": discussions.presented(discussions.lifecycle(e["dir"]))})
            except (OSError, ValueError):
                continue
        links = {}
        meta = (snap["status"] or {}).get("discussion")
        for key in ("originId", "continues"):
            target = meta.get(key) if discussions.enabled(snap["status"]) else None
            if target and access.permission(self.cfg, user, target) != "none" and self.entry(target):
                links[key] = target
        report = delivery.read(entry, self.registry_root)
        if discussion and discussion.get("archive"):
            report = {"state": "unavailable", "reason": "Session archived; automatic replies stopped."}
        doc = {
            "id": entry["id"], "title": entry["title"], "status": snap["status"],
            "agentRole": entry.get("agentRole"), "goal": entry.get("goal"),
            "project": access.project(self.cfg, entry["id"].split("/")[0]),
            "viewer": {"user": user, "permission": access.permission(self.cfg, user, entry["id"]),
                       "canResolveConflicts": access.can_resolve_conflicts(self.cfg, user, entry["id"])},
            "read": snap["read"], "error": snap["error"],
            "logRead": snap["logRead"], "logError": snap["logError"], "view": view,
            "config": {"staleMinutes": ui["stale_minutes"], "noackMinutes": ui["noack_minutes"]},
            "now": store.now_iso(),
            "inbox": inbox, "inboxError": inbox_error,
            "delivery": report, "capabilities": discussions.CAPABILITIES,
            "discussion": discussion, "discussionLinks": links, "discussions": linked,
        }
        # Only the project owner learns who else is configured (#47); everyone
        # else gets no key at all, so the response names no other users.
        if (access.is_multiuser(self.cfg) and isinstance(user, str)
                and user == access.owning_user(self.cfg, entry["id"].split("/")[0])):
            doc["viewer"]["access"] = [
                {"user": name, "permission": permission, "source": source}
                for name in sorted(self.cfg["access"]["users"])
                for permission, source in [access.explain(self.cfg, name, entry["id"])]]
        if _is_project_info(entry):
            doc["projectInfo"] = _project_info(entry, doc)
            # The raw section is file content anyone on the host may have edited;
            # only the re-validated object above leaves the service.
            if isinstance(doc["status"], dict) and validate.PROJECT_INFO in doc["status"]:
                doc["status"] = {k: v for k, v in doc["status"].items() if k != validate.PROJECT_INFO}
        return doc

    def summary(self, entry, now, user=None):
        # The overview row never reads reply text, so skip masking on every poll.
        doc = self.state_doc(entry, user, include_links=False, present=False)
        st = doc["status"] or {}
        open_cards = [c for c in _list(st.get("needsYou")) if isinstance(c, dict) and _is_open(c)]
        needs_you = [c for c in open_cards
                     if not doc["view"]["cards"].get(c.get("id"), {}).get("awaitingAgent")]
        blocked = bool(_list(st.get("stuck"))) or any(
            isinstance(t, dict) and t.get("status") == "blocked" for t in _list(st.get("tasks")))
        updated = st.get("updated") if isinstance(st.get("updated"), str) else None
        t = state.parse_time(updated)
        project, name = entry["id"].split("/")
        conflicts = [doc["view"]["cards"].get(c.get("id"), {}).get("conflict", {})
                     for c in open_cards if "conflict" in c]
        awaiting_agent = sum(bool(c.get("ownerReplyIds")) for c in conflicts)
        return {
            "id": entry["id"], "title": entry["title"], "project": project, "name": name,
            "agentRole": entry.get("agentRole"), "goal": entry.get("goal"),
            "permission": doc["viewer"]["permission"], "conflictCount": len(conflicts),
            "awaitingOwner": len(conflicts) - awaiting_agent, "awaitingAgent": awaiting_agent,
            "updated": updated, "updatedTs": t.timestamp() if t else 0,
            "openCards": sum(c.get("attention") != "optional" for c in needs_you),
            "optionalCards": sum(c.get("attention") == "optional" for c in needs_you),
            "irreversibleOpen": sum(1 for c in needs_you if c.get("irreversible") is True),
            "blocked": blocked, "unacked": len(doc["view"]["unacked"]),
            "read": doc["read"], "logRead": doc["logRead"],
            "stale": t is None or now - t > timedelta(minutes=self.cfg["ui"]["stale_minutes"]),
            "discussion": discussions.enabled(st),
            "archive": (doc.get("discussion") or {}).get("archive"),
        }

    def readable_entries(self, user=None, project=None):
        found, problems = registry.entries(self.registry_root)
        if access.is_multiuser(self.cfg):
            for problem in problems:
                logging.getLogger(__name__).warning("Registry: %s", problem)
            problems = []
            for project_id in sorted({e["id"].split("/")[0] for e in found}):
                if access.owning_user(self.cfg, project_id) is None:
                    logging.getLogger(__name__).warning(
                        "Project %s needs operator owner configuration; web access denied", project_id)
                    if project is None and access.can_inspect_configuration(self.cfg, user):
                        count = sum(e["id"].split("/")[0] == project_id for e in found)
                        problems.append(
                            f"{count} registered dashboard(s) hidden: project {project_id} has no "
                            f"configured owner. Add projects.{project_id}.owning_user to the service "
                            "configuration and apply it. Agents cannot grant web access by registering.")
        found = [e for e in found if access.permission(self.cfg, user, e["id"]) != "none"
                 and (project is None or e["id"].split("/")[0] == project)]
        return found, problems

    def dashboards(self, user=None, project=None):
        found, problems = self.readable_entries(user, project)
        shown = registry.visible(found)
        if project is not None and not shown:
            return None
        now = datetime.now().astimezone()
        # The reserved dashboard is guidance, not work: it stays out of the
        # table and the counts, but its project still gets a summary.
        reserved = [e for e in shown if _is_project_info(e)]
        rows = [self.summary(e, now, user) for e in shown if not _is_project_info(e)]
        rows.sort(key=lambda r: (r["openCards"] == 0, not r["blocked"], -r["updatedTs"]))
        projects = {}

        def project_summary(project_id):
            return projects.setdefault(project_id, dict(
                access.project(self.cfg, project_id), dashboardCount=0,
                archiveCount=0, openCards=0, conflictCount=0, awaitingOwner=0, awaitingAgent=0))
        for e in reserved:
            project_summary(e["id"].split("/")[0])
        for row in rows:
            summary = project_summary(row["project"])
            if row.get("archive"):
                summary["archiveCount"] += 1
                continue
            summary["dashboardCount"] += 1
            for key in ("openCards", "conflictCount", "awaitingOwner", "awaitingAgent"):
                summary[key] += row[key]
        archives = [r for r in rows if r.get("archive")]
        result = {"dashboards": [r for r in rows if not r.get("archive")], "archives": archives,
                  "problems": problems, "hidden": len(found) - len(shown),
                  "projects": [projects[p] for p in sorted(projects)],
                  "viewer": {"user": user, "multiuser": access.is_multiuser(self.cfg)}}
        # Only the project view carries guidance, and only from the reserved
        # entry the viewer may read; a projectInfo key elsewhere is ignored.
        if project is not None and reserved:
            # Only projectInfo leaves this call, never reply text, so skip masking.
            result["projectInfo"] = self.state_doc(reserved[0], user, include_links=False,
                                                   present=False)["projectInfo"]
        return result

    def reply(self, entry, raw, user=None):
        """Validate and append one reply. Returns (HTTP status, JSON body)."""
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError):
            return 400, _err("invalid JSON")
        if not isinstance(body, dict):
            return 400, _err("JSON object required")
        ref, parent = body.get("context"), body.get("inReplyTo")
        if "context" in body and not state.valid_context(ref):
            return 400, _err("context requires a supported section, id and label")
        if "inReplyTo" in body and not (isinstance(parent, str) and RID_RE.fullmatch(parent)):
            return 400, _err("bad inReplyTo")
        cid = body.get("id")
        if not (isinstance(cid, str) and (cid == state.NOTE or validate.CARD_ID_RE.fullmatch(cid))):
            return 400, _err("bad card id")
        text = body.get("text", "")
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            return 400, _err(f"text must be a string of at most {MAX_TEXT} characters")
        option = body.get("option")
        if option is not None and not (isinstance(option, str) and 0 < len(option) <= MAX_OPTION):
            return 400, _err("bad option")
        try:
            # json.loads accepts lone surrogates (\ud800), which cannot be stored as UTF-8.
            text.encode("utf-8")
            if option is not None:
                option.encode("utf-8")
        except UnicodeEncodeError:
            return 400, _err("text must be valid Unicode")
        if cid == state.NOTE and option is not None:
            return 400, _err("a note has no options")
        if cid != state.NOTE and (ref is not None or parent is not None):
            return 400, _err("only notes have context or inReplyTo; answer cards directly")
        if ref and any(redaction.has_secret(s) for s in ref.values()):
            return 422, _secret_err("context looks like a secret: not stored", "context")
        incoming_images = body.get("attachments", [])
        if not isinstance(incoming_images, list):
            return 400, _err("attachments must be a list")
        if not text.strip() and option is None and not incoming_images:
            return 400, _err("write an answer or pick an option")
        v = body.get("v")
        if cid == state.NOTE:
            v = 0
        elif not (type(v) is int and v >= 1):
            return 400, _err("v must be a positive integer")
        if redaction.has_secret(text):
            return 422, _secret_err("looks like a secret: not stored. Put secrets in SOPS, never here.", "text")
        with self.lock, store.folder_lock(entry["dir"]):
            permission = access.permission(self.cfg, user, entry["id"])
            if permission == "none":
                return 404, _err("no such dashboard")
            if permission != "write":
                return 403, _err("write permission required")
            try:
                discussions.require_active(entry["dir"])
            except (OSError, ValueError) as e:
                return 409, _err(str(e))
            stale = False
            conflict_cards = []
            if cid != state.NOTE:
                try:
                    status = store.read_status(entry["dir"])
                except FileNotFoundError:
                    return 409, _err("no open card with this id")
                except (OSError, ValueError):
                    return 503, _err("status.json unreadable, retry")
                matches = [c for c in _list(status.get("needsYou"))
                           if isinstance(c, dict) and c.get("id") == cid]
                conflict_cards = [c for c in matches if "conflict" in c]
                if conflict_cards and not access.can_resolve_conflicts(self.cfg, user, entry["id"]):
                    return 403, _err("only the configured project owner can answer this ruling")
                if conflict_cards and len(matches) != 1:
                    return 409, _err("conflict card is ambiguous")
                card = matches[0] if matches else None
                if card is None or not _is_open(card):
                    return 409, _err("no open card with this id")
                labels = [o.get("label") for o in _list(card.get("options")) if isinstance(o, dict)]
                if option is not None and option not in labels:
                    return 400, _err("unknown option for this card")
                stale = v != state.card_v(card)
                if conflict_cards and stale:
                    return 409, _err("conflict card version changed; reload before ruling")
                if incoming_images and not stale and card.get("freeText") is False:
                    return 400, _err("this card accepts options only; send images as a message")
            try:
                replies = store.read_replies(entry["dir"])
            except (OSError, store.CorruptLog) as e:
                return 500, _err(f"reply log unreadable: {e}")
            try:
                current_doc = store.read_status(entry["dir"])
            except FileNotFoundError:
                current_doc = {}
            except (OSError, ValueError):
                return 503, _err("status unreadable")
            interaction = body.get("interaction")
            extra = {}
            if discussions.enabled(current_doc):
                if interaction not in discussions.KINDS:
                    return 400, _err("explicit interview interaction required")
                if (cid == state.NOTE) != (interaction in ("discuss", "review")):
                    return 400, _err("discussion and review use NOTE; answers and postponement use the question id")
                if ref is not None or parent is not None:
                    return 400, _err("interviews use an exact question reference")
                try:
                    discussions.question_history(entry["dir"])
                    view = state.derive(current_doc, replies, store.read_acks(entry["dir"]))
                except (OSError, ValueError):
                    return 503, _err("interview history unreadable")
                if interaction == "review":
                    covered = {rid for r in view["replies"] if r.get("interaction") == "review"
                               and r["state"] in ("sent", "seen") for rid in r.get("reviewReplies", [])}
                    batch = [r["rid"] for r in view["replies"] if r["state"] in ("sent", "seen")
                             and r.get("interaction") in ("answer", "amend", "postpone") and r["rid"] not in covered]
                    if not batch:
                        return 409, _err("no saved answers awaiting review")
                    extra["reviewReplies"] = batch
                elif interaction == "discuss":
                    q = body.get("question")
                    if (not isinstance(q, dict) or set(q) != {"id", "v"}
                            or not isinstance(q["id"], str) or type(q["v"]) is not int or q["v"] < 1):
                        return 400, _err("discussion requires exact question id and version")
                    matches = [c for c in current_doc.get("needsYou", []) if c["id"] == q["id"] and state.card_v(c) == q["v"]]
                    if len(matches) != 1:
                        return 409, _err("question version changed; reload")
                    extra["question"] = q
                else:
                    if stale:
                        return 409, _err("question version changed; reload before answering")
                    if interaction != "postpone" and view["questions"][cid]["blockedBy"]:
                        return 409, _err("prerequisites need review before this answer can be saved")
                    if interaction in ("answer", "amend") and card.get("freeText") is False and (option is None or text.strip()):
                        return 400, _err("this question accepts options only; use Discuss for comments")
                    prior = [r for r in replies if r.get("id") == cid and r.get("v") == v
                             and r.get("interaction") in ("answer", "amend")]
                    if interaction == "answer" and prior:
                        return 409, _err("an answer exists; use Change answer and name the answer being replaced")
                    if interaction == "amend":
                        if not prior or body.get("replaces") != prior[-1]["rid"]:
                            return 409, _err("answer changed; reload before amending")
                        if prior[-1].get("author") != user and not access.can_resolve_conflicts(self.cfg, user, entry["id"]):
                            return 403, _err("discuss a competing answer with the project owner")
                        extra["replaces"] = body["replaces"]
                    if interaction == "postpone":
                        trigger = body.get("revisitWhen")
                        if not text.strip() or not isinstance(trigger, str) or not trigger.strip() or len(trigger) > 2000:
                            return 400, _err("postpone requires a reason and revisitWhen trigger")
                        if redaction.has_secret(trigger):
                            return 422, _secret_err("revisit trigger looks like a secret: not stored", "trigger")
                        extra["revisitWhen"] = trigger
                extra["interaction"] = interaction
            elif interaction is not None:
                return 400, _err("interview protocol is not enabled")
            if conflict_cards:
                conflict_doc = {"needsYou": conflict_cards}
                if validate.validate(conflict_doc) or validate.conflict_references(conflict_doc, replies):
                    return 409, _err("conflict card or its reply references are invalid")
            if parent:
                matches = [r for r in replies if r.get("rid") == parent]
                if len(matches) != 1 or matches[0].get("id") != state.NOTE:
                    return 409, _err("original note missing or ambiguous")
                original = matches[0].get("context")
                if original is not None and not state.valid_context(original):
                    return 409, _err("original context is invalid")
                if ref is not None and ref != original:
                    return 409, _err("follow-up must keep the original context")
                ref = original
            try:
                decoded = attachments.decode(incoming_images)
            except ValueError as error:
                return 400, _err(str(error))
            # After decode, which writes nothing: a malformed submission keeps
            # its 400. Before any write: one matching name refuses them all.
            # Only names are scanned, never file contents.
            if any(redaction.has_secret(metadata["name"]) for metadata, _ in decoded):
                return 422, _secret_err("attachment name looks like a secret: not stored. "
                                        "Rename or remove the file.", "attachment")
            numbers = [int(m.group(1)) for r in replies if (m := RID_RE.fullmatch(str(r.get("rid", ""))))]
            item = {"rid": f"r-{max(numbers, default=0) + 1:04d}", "id": cid, "v": v}
            if option is not None:
                item["option"] = option
            if ref is not None:
                item["context"] = ref
            if parent:
                item["inReplyTo"] = parent
            item.update(text=text, at=store.now_iso(), staleVersion=stale, author=user)
            item.update(extra)
            try:
                if decoded:
                    item["attachments"] = attachments.write(entry["dir"], item["rid"], decoded)
                store.append_reply(entry["dir"], item)
            except (OSError, ValueError):
                if "attachments" in item:
                    # fsync can fail after the reply line was written. Never
                    # remove images referenced by that line, or when the log
                    # cannot reliably establish that it was not written.
                    try:
                        retained = store.read_replies(entry["dir"])
                        if not any(r.get("rid") == item["rid"] for r in retained):
                            attachments.remove(entry["dir"], item["rid"], item["attachments"])
                    except (OSError, ValueError):
                        logging.getLogger(__name__).exception("Could not clean failed reply attachments")
                return 500, _err("could not store reply")
        result = {"ok": True, "rid": item["rid"], "at": item["at"], "staleVersion": stale, "author": item["author"]}
        if "attachments" in item:
            result["attachments"] = item["attachments"]
        return 200, result

    def archive_discussion(self, entry, raw, user=None):
        if access.permission(self.cfg, user, entry["id"]) != "write":
            return 403, _err("write permission required")
        try:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError("JSON object required")
            record = discussions.archive(entry["dir"], body.get("outcome"), user, body.get("note", ""))
            return 200, {"ok": True, "archive": discussions.presented(record)}
        # SecretNote is a ValueError, so it must come first or it becomes a 409.
        except discussions.SecretNote:
            # Never echo or log the note; the page highlights it from the patterns.
            return 422, _secret_err("archive note refused as a possible secret", "note")
        except (ValueError, OSError) as e:
            return 409, _err(str(e))


class Handler(BaseHTTPRequestHandler):
    server_version = "agent-dashboard"

    def log_message(self, *args):
        pass

    @property
    def app(self):
        return self.server.app

    def send(self, code, body, ctype=JSON, extra=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def fail(self, code, msg):
        self.send(code, _err(msg))

    def host_ok(self):
        # Defeats DNS rebinding: only our own loopback names are served.
        if self.headers.get("Host") in self.app.hosts:
            return True
        self.fail(421, "unexpected Host header")
        return False

    def identity_ok(self):
        # Single-user mode has no authenticated identity (#16): X-Dashboard-User
        # is ignored there and every request is the local user (None).
        self.user = None
        if access.is_multiuser(self.app.cfg):
            self.user = self.headers.get("X-Dashboard-User") or None
            if self.user is None:
                self.fail(401, "authenticated dashboard user required")
                return False
            if self.user not in self.app.cfg["access"]["users"]:
                self.fail(403, "unknown dashboard user")
                return False
        return True

    def readable_entry(self, dash_id):
        if access.permission(self.app.cfg, self.user, dash_id) == "none":
            return None
        return self.app.entry(dash_id)

    def web_file(self, name, ctype):
        try:
            data = _web(name)
        except OSError:
            return self.fail(404, "not found")
        self.send(200, data, ctype)

    def do_GET(self):
        if not self.host_ok() or not self.identity_ok():
            return
        url = urlsplit(self.path)
        path = url.path
        if path == "/":
            return self.web_file("overview.html", HTML)
        if path == "/api/capabilities":
            return self.send(200, dict(discussions.CAPABILITIES, serviceVersion=__version__))
        if path == "/api/dashboards":
            query = parse_qs(url.query, keep_blank_values=True)
            project = query.get("project", [None])[0]
            if project is not None and (len(query["project"]) != 1 or not registry.PART_RE.fullmatch(project)):
                return self.fail(404, "no such project")
            doc = self.app.dashboards(self.user, project)
            return self.send(200, doc) if doc is not None else self.fail(404, "no such project")
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            return self.web_file(name, STATIC[name]) if name in STATIC else self.fail(404, "not found")
        pm = PROJECT_RE.fullmatch(path)
        if pm:
            project = pm.group(1)
            found, _ = self.app.readable_entries(self.user, project)
            if not registry.visible(found):
                return self.fail(404, "no such project")
            if pm.group(2) is None:
                return self.send(308, b"", "text/plain; charset=utf-8", {"Location": f"/p/{project}/"})
            return self.web_file("overview.html", HTML)
        m = ROUTE_RE.fullmatch(path)
        if not m:
            return self.fail(404, "not found")
        dash_id, rest = f"{m.group(1)}/{m.group(2)}", m.group(3)
        entry = self.readable_entry(dash_id)
        if entry is None:
            return self.fail(404, "no such dashboard")
        if rest is None:
            return self.send(308, b"", "text/plain; charset=utf-8", {"Location": f"/d/{dash_id}/"})
        if rest == "/":
            try:
                interview = discussions.enabled(store.read_status(entry["dir"]))
            except (OSError, ValueError):
                interview = False
            return self.web_file("interview.html" if interview else "dashboard.html", HTML)
        if rest == "/state.json":
            return self.send(200, self.app.state_doc(entry, self.user))
        image = ATTACHMENT_PATH_RE.fullmatch(rest)
        if image:
            rid, filename = image.groups()
            try:
                # A file is public only through its uniquely identified reply.
                matches = [r for r in store.read_replies(entry["dir"]) if r.get("rid") == rid]
                if len(matches) != 1:
                    return self.fail(404, "no such attachment")
                data, ctype = attachments.read(entry["dir"], rid, filename,
                                               matches[0].get("attachments", []))
                extra = None
                if ctype == "application/octet-stream":
                    item = next(f for f in matches[0]["attachments"] if f["filename"] == filename)
                    # The suggested name follows state.json (#18): masked, bytes unchanged.
                    name = redaction.mask(item["name"])
                    extra = {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe="")}
                return self.send(200, data, ctype, extra)
            except (OSError, ValueError):
                return self.fail(404, "no such attachment")
        am = ARTIFACT_PATH_RE.fullmatch(rest)
        if am:
            name, revision, suffix, filename = am.groups()
            base = f"/d/{dash_id}/artifacts/{name}/{revision}/"
            try:
                manifest = artifacts.read_manifest(entry["dir"], name, revision)
                if suffix is None:
                    return self.send(308, b"", "text/plain; charset=utf-8", {"Location": base})
                if filename:
                    data, ctype = artifacts.read_file(entry["dir"], name, revision, filename)
                    extra = {"Content-Disposition": f'attachment; filename="{filename}"'} if filename == manifest["document"] else None
                    return self.send(200, data, ctype, extra)
                raw, _ = artifacts.read_file(entry["dir"], name, revision, manifest["document"])
                return self.send(200, documents.render(manifest, raw.decode("utf-8"), base, f"/d/{dash_id}/"), HTML)
            except (OSError, ValueError):
                return self.fail(404, "no such artifact")
        pm = PANEL_PATH_RE.fullmatch(rest)
        if pm:
            script = os.path.join(os.path.dirname(entry["dir"]), "panels", pm.group(1) + ".js")
            try:
                with open(script, "rb") as f:
                    return self.send(200, f.read(), JS)
            except OSError:
                return self.fail(404, "no such panel script")
        return self.fail(404, "not found")

    def do_POST(self):
        if not self.host_ok():
            return
        # After the Host check: size first, then read the body before any other
        # refusal. Closing a socket with unread data sends a reset that can
        # swallow the response.
        length = self.headers.get("Content-Length")
        if length is None:
            return self.fail(411, "Content-Length required")
        try:
            n = int(length)
        except ValueError:
            return self.fail(400, "bad Content-Length")
        if n < 0 or n > MAX_IMAGE_BODY:
            return self.fail(413, "body too large")
        raw = self.rfile.read(n)
        if not self.identity_ok():
            return
        m = ROUTE_RE.fullmatch(urlsplit(self.path).path)
        if not m or m.group(3) not in ("/reply", "/discussion/archive"):
            return self.fail(404, "not found")
        if self.headers.get("Origin") not in self.app.origins:
            return self.fail(403, "cross-origin request")
        fetch_site = self.headers.get("Sec-Fetch-Site")
        if fetch_site is not None and fetch_site != "same-origin":
            return self.fail(403, "cross-site request")
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return self.fail(415, "Content-Type must be application/json")
        entry = self.readable_entry(f"{m.group(1)}/{m.group(2)}")
        if entry is None:
            return self.fail(404, "no such dashboard")
        if access.permission(self.app.cfg, self.user, entry["id"]) != "write":
            return self.fail(403, "write permission required")
        action = self.app.archive_discussion if m.group(3) == "/discussion/archive" else self.app.reply
        code, body = action(entry, raw, self.user)
        self.send(code, body)


def make_server(host, port, registry_root, cfg):
    if host not in LOOPBACK:
        raise ValueError(f"host {host!r}: v1 serves loopback only (127.0.0.1 or localhost)")
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    bound = srv.server_address[1]
    app = App(registry_root, cfg)
    app.hosts = {f"127.0.0.1:{bound}", f"localhost:{bound}"}
    app.origins = {"http://" + h for h in app.hosts}
    srv.app = app
    return srv
