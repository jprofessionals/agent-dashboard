"""Check a status document against schema v1. Reports every problem with its JSON path."""

import json
import re
from urllib.parse import urlsplit

from . import redaction, state
from .store import MAX_STATUS
from .state import parse_time
from .registry import PART_RE, RegistryError, parse_id

RID_RE = re.compile(r"^r-[0-9]+$")
CARD_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
PANEL_TYPE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
CARD_STATUSES = ("open", "answered", "closed")
LIST_SECTIONS = ("needsYou", "waitingOnOthers", "stuck", "tasks", "deliverables", "events", "panels")
PROJECT_INFO = "projectInfo"
# The one dashboard name per project whose projectInfo the service exposes.
PROJECT_INFO_DASHBOARD = "project-info"
KNOWN_KEYS = ("schema", "title", "updated", "discussion", PROJECT_INFO) + LIST_SECTIONS
EVENT_WARNING_COUNT = 200
TIME_FIELDS = {"needsYou": "since", "waitingOnOthers": "since", "stuck": "since",
               "tasks": "since", "deliverables": "at", "events": "at"}
ACTIVITY_STATES = ("fixing", "awaiting-review", "idle", "unknown")
ARTIFACT_REVISION_RE = re.compile(r"[0-9a-f]{64}")
ARTIFACT_PREVIEW_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def _check_artifacts(artifacts, path, errs):
    # References are structural: publication and access belong to the destination.
    if not isinstance(artifacts, list):
        errs.append(f"{path}: must be a list")
        return
    if len(artifacts) > 8:
        errs.append(f"{path}: at most 8 artifacts")
    for i, artifact in enumerate(artifacts):
        ap = f"{path}[{i}]"
        if not isinstance(artifact, dict):
            errs.append(f"{ap}: must be an object")
            continue
        try:
            parse_id(artifact.get("dashboardId"))
        except RegistryError:
            errs.append(f"{ap}.dashboardId: must be a valid dashboard ID")
        for key, pattern in (("name", PART_RE), ("revision", ARTIFACT_REVISION_RE)):
            value = artifact.get(key)
            if not isinstance(value, str) or not pattern.fullmatch(value):
                errs.append(f"{ap}.{key}: must match {pattern.pattern}")
        title = artifact.get("title")
        if not isinstance(title, str) or not title.strip() or title != title.strip() or len(title) > 200:
            errs.append(f"{ap}.title: required, a trimmed non-empty string of at most 200 characters")
        if "status" in artifact and (not isinstance(artifact["status"], str) or len(artifact["status"]) > 200):
            errs.append(f"{ap}.status: must be a string of at most 200 characters")
        if "preview" in artifact:
            preview = artifact["preview"]
            if (not isinstance(preview, str) or not ARTIFACT_PREVIEW_RE.fullmatch(preview)
                    or not preview.endswith((".png", ".jpg", ".jpeg"))):
                errs.append(f"{ap}.preview: must be a safe PNG/JPEG basename of at most 100 characters")


def _check_activity(activity, path, errs):
    if not isinstance(activity, dict):
        errs.append(f"{path}: must be an object")
        return
    for key in ("state", "owner", "summary", "nextAction", "nextOwner"):
        if not isinstance(activity.get(key), str) or not activity[key].strip():
            errs.append(f"{path}.{key}: required, a non-empty string")
    if parse_time(activity.get("checkedAt")) is None:
        errs.append(f"{path}.checkedAt: required, an ISO 8601 timestamp with a timezone offset")
    for key in ("revision", "needsYouId"):
        if key in activity and (not isinstance(activity[key], str) or not activity[key].strip()):
            errs.append(f"{path}.{key}: must be a non-empty string")
    if "evidence" in activity:
        if not isinstance(activity["evidence"], list):
            errs.append(f"{path}.evidence: must be a list")
        else:
            for i, evidence in enumerate(activity["evidence"]):
                ep = f"{path}.evidence[{i}]"
                if not isinstance(evidence, dict):
                    errs.append(f"{ep}: must be an object")
                    continue
                for key in ("label", "url"):
                    if not isinstance(evidence.get(key), str) or not evidence[key].strip():
                        errs.append(f"{ep}.{key}: required, a non-empty string")
                if "at" in evidence and parse_time(evidence["at"]) is None:
                    errs.append(f"{ep}.at: must be an ISO 8601 timestamp with a timezone offset")
                if "revision" in evidence and (not isinstance(evidence["revision"], str) or not evidence["revision"].strip()):
                    errs.append(f"{ep}.revision: must be a non-empty string")


def _positive_int(x):
    return type(x) is int and x >= 1


# Human labels for redaction.PATTERNS, by position. Agents fixing a refused
# document need to know which rule fired; the value itself is never repeated.
SECRET_PATTERN_LABELS = (
    "private key", "GitHub token", "GitLab token", "AWS access key", "sk- API key", "Slack token", "JWT",
    "credential assignment (key=value or key: value)", "OAuth code in a URL", "Bearer token",
    "Slack webhook", "Discord webhook", "signed cloud storage URL", "Azure SAS signature",
)
_SAFE_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,39}")
# url-embedded-credential belongs to this contract only, not to the shared reply
# patterns. The password may contain "/" or "#" because a pasted credential need
# not be URL-encoded. The user part stops at the first ":", as in RFC 3986, so
# "a:secret:<x>@h" is read as password "secret:<x>" and refused. User and
# password are bounded: an unbounded password made "a://:" repeated N times
# cost N^2 (every "a" is a scheme start, every password ran to the end), and
# the service runs this scan per poll. Strings longer than SCAN_LIMIT are
# refused before any pattern runs, so the scan cost is bounded by the document.
URL_CREDENTIAL = "url-embedded-credential"
USERINFO_PART = 512
_URL_USERINFO_RE = re.compile(r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://[^\s/?#@:]{0,%d}:([^\s@]{0,%d})@"
                              % (USERINFO_PART, USERINFO_PART))
_PLACEHOLDER_RE = re.compile(r"<[^<>\s]+>|\$[A-Za-z_][A-Za-z0-9_]*|\$\{[A-Za-z_][A-Za-z0-9_]*\}")
# "host:8080/@scope/pkg" is a port and a path: digits then "/", "?" or "#" is never read as a password.
_PORT_PATH_RE = re.compile(r"[0-9]+[/?#]")
PROJECT_INFO_CARDS = 50
CONTEXT_ENTRIES = 8
LINK_URL = 2000
# Longest string any projectInfo field accepts (details); longer strings are refused unscanned.
SCAN_LIMIT = 8000
_CARD_TEXT = {"title": (120, True), "summary": (500, True), "details": (8000, False), "uncertainty": (2000, False)}
_CARD_LISTS = {
    "links": (20, {"label": (120, True), "url": (LINK_URL, True), "kind": (40, False)}),
    "facts": (40, {"text": (2000, True), "source": (500, True)}),
    "instructions": (40, {"text": (2000, True), "source": (500, True)}),
    "commands": (20, {"label": (120, True), "command": (2000, True),
                      "interpretation": (2000, False), "limits": (2000, False)}),
}
_CARD_KEYS = {"id", "context", "verified", "artifacts"} | set(_CARD_TEXT) | set(_CARD_LISTS)


def url_credential(text):
    """True when a URL authority carries a real password: scheme://user:password@host."""
    for m in _URL_USERINFO_RE.finditer(text):
        password = m.group(1)
        if password and not _PLACEHOLDER_RE.fullmatch(password) and not _PORT_PATH_RE.match(password):
            return True
    return False


def _pattern_label(index):
    return SECRET_PATTERN_LABELS[index] if index < len(SECRET_PATTERN_LABELS) else f"pattern {index}"


def _member(path, key):
    # Keys are untrusted text too: paths end up in CLI output and in the
    # service's error field, so only plain identifiers are spelled out.
    if isinstance(key, str) and _SAFE_KEY_RE.fullmatch(key) and not redaction.has_secret(key):
        return f"{path}.{key}"
    return f"{path}[?]"


def _unknown_keys(obj, allowed, path, errs):
    for key in obj:
        if key not in allowed:
            errs.append(f"{_member(path, key)}: unknown key; allowed: {', '.join(sorted(allowed))}")


def _text(obj, key, path, limit, required, errs):
    if key not in obj:
        if required:
            errs.append(f"{path}.{key}: required, a trimmed non-empty string of at most {limit} characters")
        return
    value = obj[key]
    if (not isinstance(value, str) or value != value.strip() or len(value) > limit
            or (required and not value)):
        what = "required, a trimmed non-empty string" if required else "must be a trimmed string"
        errs.append(f"{path}.{key}: {what} of at most {limit} characters")


def _present_text(obj, key, path, limit, errs):
    # Optional, but an empty value is never a meaningful answer once the key is written.
    if key in obj and (not isinstance(obj[key], str) or not obj[key] or obj[key] != obj[key].strip()
                       or len(obj[key]) > limit):
        errs.append(f"{path}.{key}: must be a trimmed non-empty string of at most {limit} characters")


def _check_waiting(waiting, path, errs):
    """Optional freshness, estimate, acceleration and dependency fields; absent means a legacy item."""
    if "checkedAt" in waiting and parse_time(waiting["checkedAt"]) is None:
        errs.append(f"{path}.checkedAt: must be an ISO 8601 timestamp with a timezone offset")
    if "estimate" in waiting:
        estimate, ep = waiting["estimate"], f"{path}.estimate"
        if not isinstance(estimate, dict):
            errs.append(f"{ep}: must be an object")
        else:
            _unknown_keys(estimate, {"at", "text", "source", "checkedAt"}, ep, errs)
            if "at" not in estimate and "text" not in estimate:
                errs.append(f"{ep}: needs at or text")
            if "at" in estimate and parse_time(estimate["at"]) is None:
                errs.append(f"{ep}.at: must be an ISO 8601 timestamp with a timezone offset")
            _present_text(estimate, "text", ep, 200, errs)
            _text(estimate, "source", ep, 200, True, errs)
            if parse_time(estimate.get("checkedAt")) is None:
                errs.append(f"{ep}.checkedAt: required, an ISO 8601 timestamp with a timezone offset")
    _present_text(waiting, "accelerate", path, 500, errs)
    if "dependency" in waiting:
        dependency, dp = waiting["dependency"], f"{path}.dependency"
        if not isinstance(dependency, dict):
            errs.append(f"{dp}: must be an object")
        else:
            _text(dependency, "label", dp, 200, True, errs)
            before = len(errs)
            _text(dependency, "url", dp, LINK_URL, True, errs)
            # Safe as a link (link_url_ok) and matching the page's scheme/prefix rule
            # (_linked_url). The page may still reject a malformed host or path
            # (odd host characters, an invalid IPv4 address, dot segments such as
            # /d/../x) and render it as plain text.
            url = dependency.get("url")
            if len(errs) == before and not (link_url_ok(url) and _linked_url(url)):
                errs.append(f"{dp}.url: must start with http:// or https:// (lowercase) or /d/ or /p/")


def link_url_ok(url):
    """http(s) with a host and no userinfo, or a root-relative path; nothing else is a link."""
    if not isinstance(url, str) or not url or url != url.strip() or len(url) > LINK_URL:
        return False
    # Browsers read a backslash as a slash, so "/\\host" would leave the site.
    if "\\" in url or any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in url):
        return False
    if url.startswith("/"):
        return not url.startswith("//")
    if not url.startswith(("http://", "https://")):
        return False
    try:
        parts = urlsplit(url)
        parts.port  # raises ValueError for a malformed port
    except ValueError:
        return False
    return bool(parts.netloc) and "@" not in parts.netloc and bool(parts.hostname)


def _check_items(card, key, path, errs):
    limit, fields = _CARD_LISTS[key]
    items = card[key]
    if not isinstance(items, list):
        errs.append(f"{path}.{key}: must be a list")
        return
    if len(items) > limit:
        errs.append(f"{path}.{key}: at most {limit} items")
    for i, item in enumerate(items):
        ip = f"{path}.{key}[{i}]"
        if not isinstance(item, dict):
            errs.append(f"{ip}: must be an object")
            continue
        _unknown_keys(item, set(fields), ip, errs)
        for field, (size, required) in fields.items():
            if field == "url":
                if not link_url_ok(item.get("url")):
                    errs.append(f"{ip}.url: required, at most {LINK_URL} characters, http:// or https:// with a "
                                "host and no user:password@, or a path starting with a single /")
            else:
                _text(item, field, ip, size, required, errs)


def _check_context(context, path, minimum, errs):
    if not isinstance(context, dict) or not minimum <= len(context) <= CONTEXT_ENTRIES:
        errs.append(f"{path}: must be an object with {minimum} to {CONTEXT_ENTRIES} entries")
        return
    for key, value in context.items():
        kp = _member(path, key)
        if not key or key != key.strip() or len(key) > 40:
            errs.append(f"{kp}: keys must be trimmed non-empty strings of at most 40 characters")
        if not isinstance(value, str) or not value or value != value.strip() or len(value) > 200:
            errs.append(f"{kp}: must be a trimmed non-empty string of at most 200 characters")


def _check_verified(verified, path, errs):
    if not isinstance(verified, dict):
        errs.append(f"{path}: must be an object with at, scope, of and context")
        return
    _unknown_keys(verified, {"at", "scope", "of", "context"}, path, errs)
    if "context" not in verified:
        errs.append(f"{path}.context: required, a copy of the card's context at verification time ({{}} for none)")
    else:
        _check_context(verified["context"], f"{path}.context", 0, errs)
    if parse_time(verified.get("at")) is None:
        errs.append(f"{path}.at: required, an ISO 8601 timestamp with a timezone offset")
    _text(verified, "scope", path, 2000, True, errs)
    tried = verified.get("of")
    if not isinstance(tried, list) or not 1 <= len(tried) <= 20:
        errs.append(f"{path}.of: required, a list of 1 to 20 strings that were tried")
        return
    for i, value in enumerate(tried):
        if not isinstance(value, str) or not value or value != value.strip() or len(value) > 2000:
            errs.append(f"{path}.of[{i}]: must be a trimmed non-empty string of at most 2000 characters")


def _check_info_card(card, path, errs):
    _unknown_keys(card, _CARD_KEYS, path, errs)
    cid = card.get("id")
    if not (isinstance(cid, str) and CARD_ID_RE.fullmatch(cid)):
        errs.append(f"{path}.id: required, must match {CARD_ID_RE.pattern}")
    elif cid == state.NOTE:
        errs.append(f"{path}.id: NOTE is reserved for general notes")
    for key, (limit, required) in _CARD_TEXT.items():
        _text(card, key, path, limit, required, errs)
    if "context" in card:
        _check_context(card["context"], f"{path}.context", 1, errs)
    for key in _CARD_LISTS:
        if key in card:
            _check_items(card, key, path, errs)
    if "verified" in card:
        _check_verified(card["verified"], f"{path}.verified", errs)
    if "artifacts" in card:
        _check_artifacts(card["artifacts"], f"{path}.artifacts", errs)


def _strings(value, path):
    """Every string, dict key included, with its JSON path. Iterative: nesting depth is untrusted."""
    stack = [(value, path)]
    while stack:
        value, path = stack.pop()
        if isinstance(value, str):
            yield path, value
        elif isinstance(value, dict):
            for key, item in value.items():
                member = _member(path, key)
                yield member + " (key)", key
                stack.append((item, member))
        elif isinstance(value, list):
            stack.extend((item, f"{path}[{i}]") for i, item in enumerate(value))


def _scan_strings(value, path, errs):
    found = []
    for spot, text in _strings(value, path):
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            found.append(f"{spot}: must be valid Unicode")
            continue
        if len(text) > SCAN_LIMIT:
            # Already refused by its field limit; the message here covers a string no limit named.
            if not any(e.startswith(f"{spot}:") for e in errs):
                found.append(f"{spot}: at most {SCAN_LIMIT} characters")
            continue
        hits = [_pattern_label(i) for i, rx in enumerate(redaction.SECRET_RES) if rx.search(text)]
        if url_credential(text):
            hits.append(URL_CREDENTIAL)
        if hits:
            found.append(f"{spot}: looks like a secret ({'; '.join(hits)}); not published. Write a placeholder "
                         "such as <name> and say where the operator's secret store keeps the value")
    errs.extend(sorted(found))


def check_project_info(section, path="$.projectInfo"):
    """Errors for the projectInfo section. Messages name paths and rules, never values."""
    errs = []
    if not isinstance(section, dict):
        return [f"{path}: must be an object with cards and optional handover"]
    _unknown_keys(section, {"cards", "handover"}, path, errs)
    _text(section, "handover", path, 2000, False, errs)
    cards = section.get("cards")
    if not isinstance(cards, list) or not 1 <= len(cards) <= PROJECT_INFO_CARDS:
        errs.append(f"{path}.cards: required, a list of 1 to {PROJECT_INFO_CARDS} cards")
        cards = cards if isinstance(cards, list) else []
    first_seen = {}
    for i, card in enumerate(cards):
        cp = f"{path}.cards[{i}]"
        if not isinstance(card, dict):
            errs.append(f"{cp}: must be an object")
            continue
        _check_info_card(card, cp, errs)
        cid = card.get("id")
        if isinstance(cid, str):
            if cid in first_seen:
                errs.append(f"{cp}.id: duplicate of {first_seen[cid]}.id")
            else:
                first_seen[cid] = cp
    _scan_strings(section, path, errs)
    return errs


def conflict_structure(card, path="$.conflict"):
    """Errors for an explicitly declared conflict, including malformed declarations."""
    errs = []
    conflict = card.get("conflict")
    if not isinstance(conflict, dict) or set(conflict) != {"replyIds"}:
        return [f"{path}: must contain exactly replyIds"]
    ids = conflict["replyIds"]
    if (not isinstance(ids, list) or len(ids) < 2
            or any(not isinstance(rid, str) or not RID_RE.fullmatch(rid) for rid in ids)
            or len(set(ids)) != len(ids)):
        errs.append(f"{path}.replyIds: at least two distinct valid reply IDs required")
    if card.get("attention", "required") != "required":
        errs.append(f"{path}: conflict cards must require input")
    if card.get("type") != "ruling":
        errs.append(f"{path}: conflict cards must have type ruling")
    if card.get("status", "open") == "answered" and (not isinstance(card.get("answer"), str) or not card["answer"].strip()):
        errs.append(f"{path}: answered conflicts require a nonempty answer")
    return errs


def conflict_references(doc, replies):
    """Validate retained same-dashboard references without altering either input."""
    cards = doc.get("needsYou", []) if isinstance(doc, dict) else []
    cards = [c for c in cards if isinstance(c, dict)] if isinstance(cards, list) else []
    errs = []
    for i, card in enumerate(cards):
        if "conflict" not in card:
            continue
        path = f"$.needsYou[{i}].conflict"
        structural = conflict_structure(card, path)
        errs.extend(structural)
        if sum(c.get("id") == card.get("id") for c in cards) != 1:
            errs.append(f"{path}: conflict card ID must be unique")
        if structural:
            continue
        for rid in card["conflict"]["replyIds"]:
            matches = [r for r in replies if r.get("rid") == rid]
            if len(matches) != 1 or matches[0].get("id") == card.get("id"):
                errs.append(f"{path}.replyIds: {rid} must identify exactly one retained reply to another card or NOTE")
    return errs


def _check_card(c, path, errs):
    if "artifacts" in c:
        _check_artifacts(c["artifacts"], path + ".artifacts", errs)
    if "conflict" in c:
        errs.extend(conflict_structure(c, path + ".conflict"))
    cid = c.get("id")
    if cid is None:
        errs.append(f"{path}.id: required")
    elif not (isinstance(cid, str) and CARD_ID_RE.fullmatch(cid)):
        errs.append(f"{path}.id: must match {CARD_ID_RE.pattern}")
    elif cid == "NOTE":
        errs.append(f"{path}.id: NOTE is reserved for general notes")
    ask = c.get("ask")
    if not (isinstance(ask, str) and ask.strip()):
        errs.append(f"{path}.ask: required, a non-empty string")
    if "v" in c and not _positive_int(c["v"]):
        errs.append(f"{path}.v: must be a positive integer")
    if "status" in c and c["status"] not in CARD_STATUSES:
        errs.append(f"{path}.status: must be one of {', '.join(CARD_STATUSES)}")
    if "type" in c and not isinstance(c["type"], str):
        errs.append(f"{path}.type: must be a string")
    if "attention" in c and c["attention"] not in ("required", "optional"):
        errs.append(f"{path}.attention: must be required or optional")
    if c.get("attention") == "optional" and (not isinstance(c.get("ifUnanswered"), str) or not c["ifUnanswered"].strip()):
        errs.append(f"{path}.ifUnanswered: optional feedback must explain what happens without a reply")
    for key in ("irreversible", "freeText"):
        if key in c and type(c[key]) is not bool:
            errs.append(f"{path}.{key}: must be a boolean")
    # The server matches option labels and the page links evidence urls.
    for key, need in (("options", "label"), ("evidence", "url")):
        if key not in c:
            continue
        if not isinstance(c[key], list):
            errs.append(f"{path}.{key}: must be a list")
            continue
        for j, o in enumerate(c[key]):
            if not (isinstance(o, dict) and isinstance(o.get(need), str)):
                errs.append(f"{path}.{key}[{j}]: must be an object with a string {need}")


MAX_SAFE_INTEGER = 2 ** 53 - 1


def task_key(value):
    """The text a taskId must equal to refer to a task with this id, or None if it cannot be linked.

    tasks[].id may be any JSON value, and Python str() and JavaScript String()
    disagree on many of them (1.0, true, 1e21, large integers). So only strings
    and integer values JavaScript holds exactly can be link targets. taskKey in
    web/dashboard.js is the same rule; change both together.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if type(value) is int and abs(value) <= MAX_SAFE_INTEGER:
        return str(value)
    return None


def _refers_to_one_task(task_id, tasks):
    return sum(task_key(t.get("id")) == task_id for t in tasks) == 1


def validate(doc):
    if not isinstance(doc, dict):
        return ["$: must be a JSON object"]
    from . import discussions
    errs = discussions.validate(doc)
    if "schema" in doc and not (type(doc["schema"]) is int and doc["schema"] == 1):
        errs.append("$.schema: must be 1")
    for key in ("title", "updated"):
        if key in doc and not isinstance(doc[key], str):
            errs.append(f"$.{key}: must be a string")
    sections = {}
    for key in LIST_SECTIONS:
        if key not in doc:
            continue
        if not isinstance(doc[key], list):
            errs.append(f"$.{key}: must be a list")
            continue
        sections[key] = doc[key]
        for i, item in enumerate(doc[key]):
            if not isinstance(item, dict):
                errs.append(f"$.{key}[{i}]: must be an object")
            elif (field := TIME_FIELDS.get(key)) and field in item and parse_time(item[field]) is None:
                errs.append(f"$.{key}[{i}].{field}: must be an ISO 8601 timestamp with a timezone offset")
    first_seen = {}
    for i, c in enumerate(sections.get("needsYou", [])):
        if not isinstance(c, dict):
            continue
        path = f"$.needsYou[{i}]"
        _check_card(c, path, errs)
        cid = c.get("id")
        if isinstance(cid, str):
            if cid in first_seen:
                errs.append(f"{path}.id: duplicate of {first_seen[cid]}.id")
            else:
                first_seen[cid] = path
    for i, p in enumerate(sections.get("panels", [])):
        if isinstance(p, dict):
            t = p.get("type")
            if not (isinstance(t, str) and PANEL_TYPE_RE.fullmatch(t)):
                errs.append(f"$.panels[{i}].type: must match {PANEL_TYPE_RE.pattern}")
    for i, task in enumerate(sections.get("tasks", [])):
        if isinstance(task, dict) and "activity" in task:
            _check_activity(task["activity"], f"$.tasks[{i}].activity", errs)
    for i, blocker in enumerate(sections.get("stuck", [])):
        if isinstance(blocker, dict) and "taskId" in blocker:
            if not isinstance(blocker["taskId"], str) or not blocker["taskId"].strip():
                errs.append(f"$.stuck[{i}].taskId: must be a non-empty string")
    for i, waiting in enumerate(sections.get("waitingOnOthers", [])):
        if not isinstance(waiting, dict):
            continue
        path = f"$.waitingOnOthers[{i}]"
        if "phase" in waiting and waiting["phase"] not in ("waiting", "upcoming"):
            errs.append(f"{path}.phase: must be waiting or upcoming")
        for key in ("nextOwner", "nextAction"):
            if (key in waiting or waiting.get("phase") == "upcoming") and (not isinstance(waiting.get(key), str) or not waiting[key].strip()):
                errs.append(f"{path}.{key}: required for upcoming items, a non-empty string")
        if "taskId" in waiting and (not isinstance(waiting["taskId"], str) or not waiting["taskId"].strip()):
            errs.append(f"{path}.taskId: must be a non-empty string")
        _check_waiting(waiting, path, errs)
    if PROJECT_INFO in doc:
        errs.extend(check_project_info(doc[PROJECT_INFO]))
    return errs


# Permission and secret cards are done outside the dashboard, so a pointer to a
# repository file leaves the operator stuck. Heuristic and advisory only.
_OFFLINE_CARD_TYPES = ("permission", "secret")
_FENCE_OPEN_RE = re.compile(r"```[A-Za-z0-9_+-]*\s*")
_FENCE_CLOSE_RE = re.compile(r"```\s*")
_INLINE_CODE_RE = re.compile(r"`([^`\n]*)`")
# Dots inside tokens (FUNN.md, v0.2.0) never end a sentence.
_SENTENCE_END_RE = re.compile(r"[.!?](?=\s|$)|\n")
# "read-only" is not an instruction to read, and "SE" is usually an acronym, so
# Norwegian "se" is matched case-sensitively as "se" or "Se" only.
_READ_VERB_RE = re.compile(r"\b(?:(?i:read(?!-)|see|run|execute|follow|use|check|les|kjør|følg|bruk|utfør|sjekk)|[Ss]e)\b")
# "the commands are in FUNN.md": the file must follow the phrase directly.
_WHERE_PHRASE_RE = re.compile(r"\b(?:(?:commands?|details?|steps?|instructions?)\s+(?:is|are)\s+in"
                              r"|(?:kommandoen|kommandoene|detaljene|stegene|instruksjonene)\s+(?:ligger|finnes|står|er)\s+i)"
                              r"\s+(\S+)", re.IGNORECASE)
_PATH_CHAR = r"[\w./~-]"
_DOC_EXT = r"\.(?:md|markdown|txt|rst|adoc)"
_DOC_PATH_RE = re.compile(rf"(?<!{_PATH_CHAR}){_PATH_CHAR}*{_DOC_EXT}(?!\.?{_PATH_CHAR})", re.IGNORECASE)
# Without an extension only well-known doc names count; acronyms like SSH or
# AWS are everyday words on these cards. Case-sensitive on purpose. A name
# followed by ":" is a marker ("TODO: check the build"), not a file.
_DOC_NAMES = ("README", "FUNN", "NOTES", "CHANGELOG", "TODO", "LICENSE", "AGENTS", "CONTRIBUTING")
_DOC_NAME_RE = re.compile(rf"(?<!{_PATH_CHAR})(?:{'|'.join(_DOC_NAMES)})(?i:{_DOC_EXT})?(?!{_PATH_CHAR}|:)")


def _linked_url(url):
    """Mirror dashboard.js linkUrl's prefix check; "/home/x" renders as plain text."""
    return isinstance(url, str) and bool(re.match(r"https?://", url, re.IGNORECASE) or url.startswith(("/d/", "/p/")))


def _strip_code(text):
    """Drop fenced blocks and inline commands; keep backtick-free inline names.

    One forward pass, matching fenceSegments in dashboard.js and interview.js:
    an opener pairs with the next closing fence line. An opener with no closer
    stays prose together with everything after it, since no later opener could
    find a closer either. Rescanning per opener made this quadratic.
    """
    lines, kept, opener = text.split("\n"), [], None
    for i, line in enumerate(lines):
        if opener is None:
            if _FENCE_OPEN_RE.fullmatch(line):
                opener = i
            else:
                kept.append(line)
        elif _FENCE_CLOSE_RE.fullmatch(line):
            opener = None
    if opener is not None:
        kept.extend(lines[opener:])
    return _INLINE_CODE_RE.sub(lambda m: " " if re.search(r"\s", m.group(1)) else m.group(1), "\n".join(kept))


def _doc_reference(token):
    if "://" in token:
        return None
    if m := _DOC_PATH_RE.search(token):
        return m.group(0)
    if m := _DOC_NAME_RE.search(token):
        return m.group(0)
    return None


def _unreachable_doc(text):
    """The first doc-like file a sentence asks to read or run, or says holds the steps."""
    for sentence in _SENTENCE_END_RE.split(_strip_code(text)):
        words = sentence.split()
        # The first doc token in a verb sentence is never later than a phrase
        # match. A flag's value ("--notes release-notes.txt") is an argument.
        tokens = [w for prev, w in zip([""] + words, words)
                  if not (prev.startswith("-") and len(prev) > 1)] if _READ_VERB_RE.search(sentence) else []
        tokens += [m.group(1) for m in _WHERE_PHRASE_RE.finditer(sentence)]
        for token in tokens:
            if found := _doc_reference(token):
                return found
    return None


def _has_reachable_source(card):
    evidence = card.get("evidence")
    if isinstance(evidence, list) and any(
            isinstance(e, dict) and _linked_url(e.get("url")) for e in evidence):
        return True
    artifacts = card.get("artifacts")
    return isinstance(artifacts, list) and bool(artifacts)


def _offline_card_warnings(cards):
    notes = []
    for i, card in enumerate(cards if isinstance(cards, list) else []):
        if (not isinstance(card, dict) or card.get("type") not in _OFFLINE_CARD_TYPES
                or card.get("status", "open") != "open" or _has_reachable_source(card)):
            continue
        for field in ("instructions", "detail"):
            text = card.get(field)
            if isinstance(text, str) and (token := _unreachable_doc(text)):
                notes.append(f"$.needsYou[{i}].{field}: mentions reading {token} but the card has no evidence link "
                             "or published artifact; the operator cannot open repository files from the dashboard. "
                             "Publish it with `artifact publish` or link it in evidence")
    return notes


def warnings(doc):
    """Advisory diagnostics for a valid document; never change or reject it."""
    notes = []
    for key in doc:
        if key not in KNOWN_KEYS:
            notes.append(f"$[{json.dumps(key)}]: rendered under Other data; consider a panel")
    for section, field, known in (("tasks", "status", ("todo", "doing", "done", "blocked")),
                                   ("events", "kind", ("ok", "warn", "err"))):
        for i, item in enumerate(doc.get(section, [])):
            if field in item and item[field] not in known:
                notes.append(f"$.{section}[{i}].{field}: unrecognized value; expected {', '.join(known)}; kept unchanged")
    if len(doc.get("events", [])) > EVENT_WARNING_COUNT:
        notes.append(f"$.events: more than {EVENT_WARNING_COUNT} entries; archive old events outside status.json; "
                     "the page initially shows the latest 20")
    tasks = doc.get("tasks", [])
    for i, blocker in enumerate(doc.get("stuck", [])):
        if "taskId" in blocker and not _refers_to_one_task(blocker["taskId"], tasks):
            notes.append(f"$.stuck[{i}].taskId: must refer to one task; progress will be unknown")
    for i, waiting in enumerate(doc.get("waitingOnOthers", [])):
        if "taskId" in waiting and not _refers_to_one_task(waiting["taskId"], tasks):
            notes.append(f"$.waitingOnOthers[{i}].taskId: must refer to one task; "
                         "the page marks it missing or ambiguous")
    for i, task in enumerate(tasks):
        activity = task.get("activity")
        if not activity:
            continue
        path = f"$.tasks[{i}].activity"
        if activity["state"] not in ACTIVITY_STATES:
            notes.append(f"{path}.state: unrecognized value; progress will be unknown")
        if activity["state"] == "awaiting-review" and (not activity.get("revision") or not activity.get("evidence")):
            notes.append(f"{path}: awaiting-review needs a pushed revision and evidence of checks/review request")
        if "needsYouId" in activity and not any(c.get("id") == activity["needsYouId"] and c.get("status", "open") == "open"
                                                for c in doc.get("needsYou", [])):
            notes.append(f"{path}.needsYouId: no open card; publish a concrete operator request or remove the link")
    notes.extend(_offline_card_warnings(doc.get("needsYou", [])))
    # Advisory, unlike needsYou: legacy documents may repeat an id, and refusing
    # them would stop an agent from publishing anything at all.
    first_waiting = {}
    for j, waiting in enumerate(doc.get("waitingOnOthers", [])):
        wid = waiting.get("id") if isinstance(waiting, dict) else None
        if not isinstance(wid, str):
            continue
        if wid in first_waiting:
            notes.append(f"$.waitingOnOthers[{j}].id: duplicate of $.waitingOnOthers[{first_waiting[wid]}].id; "
                         "keep one item per dependency or give it a distinct id")
        else:
            first_waiting[wid] = j
    cards = doc.get(PROJECT_INFO, {}).get("cards", [])
    for i, card in enumerate(cards):
        path = f"$.projectInfo.cards[{i}]"
        # An untried command next to a verified one is normal and shown by
        # coverage; only a stale verification record is worth a warning.
        _, context_changed, orphans = state.verification_coverage(card)
        if context_changed:
            notes.append(f"{path}.verified.context: verification was recorded for a different context; every "
                         "command on this card shows uncovered until the check is run again")
        for j in orphans:
            notes.append(f"{path}.verified.of[{j}]: verification refers to a string no longer in this card; "
                         "replace or drop verified when a command changes")
    return notes


def validate_bytes(data):
    if len(data) > MAX_STATUS:
        return None, [f"$: document is {len(data)} bytes, limit {MAX_STATUS}"]
    try:
        doc = json.loads(data)
    except (ValueError, RecursionError) as e:
        return None, [f"$: not valid JSON: {e}"]
    return doc, validate(doc)
