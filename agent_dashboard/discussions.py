"""Grill-me protocol 1: explicit intent, immutable questions and retained end."""

import json
import os
import re
import stat

from . import redaction, registry, store

CAPABILITIES = {"grillMe": 1}
META = "discussion.json"
ARCHIVE = "discussion-archive.json"
HISTORY = "question-history"
KINDS = ("answer", "amend", "discuss", "postpone", "review")
OUTCOMES = ("completed", "stopped-early", "continued")


def enabled(doc):
    d = doc.get("discussion") if isinstance(doc, dict) else None
    return isinstance(d, dict) and d.get("kind") == "grill-me" and type(d.get("protocol")) is int and d["protocol"] == 1


def validate(doc):
    if "discussion" not in doc:
        return []
    if not enabled(doc):
        return ["$.discussion: requires kind grill-me and integer protocol 1"]
    errs = []
    meta = doc["discussion"]
    if set(meta) - {"kind", "protocol", "originId", "continues"}:
        errs.append("$.discussion: unknown protocol field")
    for key in ("originId", "continues"):
        if key in meta:
            try:
                registry.parse_id(meta[key])
            except registry.RegistryError:
                errs.append(f"$.discussion.{key}: valid dashboard ID required")
    cards = doc.get("needsYou", [])
    cards = [c for c in cards if isinstance(c, dict)] if isinstance(cards, list) else []
    ids = {c.get("id") for c in cards if isinstance(c.get("id"), str)}
    edges = {}
    for c in cards:
        cid = c.get("id")
        if not isinstance(cid, str):
            continue
        deps, basis = c.get("dependsOn", []), c.get("basis", {})
        path = f"$.needsYou[{cid}]"
        if (not isinstance(deps, list) or any(not isinstance(d, str) or d not in ids or d == cid for d in deps)
                or len(set(d for d in deps if isinstance(d, str))) != len(deps)):
            errs.append(f"{path}.dependsOn: distinct existing question IDs required, excluding self")
            deps = []
        if (not isinstance(basis, dict) or any(k not in deps or not isinstance(v, str)
                or not re.fullmatch(r"r-[0-9]+", v) for k, v in basis.items())):
            errs.append(f"{path}.basis: map prerequisite IDs to reply IDs")
        if "conflict" in c:
            errs.append(f"{path}: owner rulings belong on the originating dashboard")
        edges[cid] = deps
    remaining = {cid: set(deps) for cid, deps in edges.items()}
    ready = [cid for cid, deps in remaining.items() if not deps]
    while ready:
        cid = ready.pop()
        del remaining[cid]
        for other, deps in remaining.items():
            if cid in deps:
                deps.remove(cid)
                if not deps:
                    ready.append(other)
    if remaining:
        errs.append("$.needsYou: question dependencies must be acyclic")
    return errs


def _read(path, limit=store.MAX_STATUS):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("discussion record must be a regular file")
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("discussion record too large")
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("invalid discussion record")
    return doc


def lifecycle(folder):
    """Raw record; never return it to a client or print it without presented()."""
    record = _read(os.path.join(folder, ARCHIVE))
    if record is not None and (record.get("lifecycle") != "archived" or record.get("outcome") not in OUTCOMES
            or not isinstance(record.get("at"), str) or not isinstance(record.get("note"), str)
            or any(not isinstance(record.get(key), list) or any(not isinstance(v, str) for v in record[key])
                   for key in ("pending", "unresolved"))):
        raise ValueError("invalid archive receipt; writes refused")
    return record


def presented(record):
    """Copy of an archive receipt for clients and terminals, with the note masked.

    A receipt written before notes were checked (#11) may hold a secret. The
    receipt is permanent and never rewritten, so mask it on the way out.
    """
    return None if record is None else dict(record, note=redaction.mask(record["note"]))


def require_active(folder):
    if lifecycle(folder):
        raise ValueError("session is archived and read-only; create a new linked continuation")


def question_history(folder):
    root = os.path.join(folder, HISTORY)
    if os.path.islink(root):
        raise ValueError("question history must not be a symlink")
    if not os.path.isdir(root):
        return []
    records = []
    for name in sorted(os.listdir(root)):
        if re.fullmatch(r"[A-Za-z0-9._-]{1,40}--[1-9][0-9]*\.json", name):
            record = _read(os.path.join(root, name))
            card = (record or {}).get("card")
            if (not isinstance(card, dict) or not isinstance(record.get("at"), str)
                    or not isinstance(card.get("id"), str) or type(card.get("v")) is not int
                    or name != f"{card['id']}--{card['v']}.json"):
                raise ValueError("invalid question history")
            records.append(record)
    return records


def _wording(card):
    # Disposition and publication time may change without changing the question.
    return dict({k: v for k, v in card.items() if k not in ("status", "since", "answer")}, v=card.get("v", 1))


def prepare_publish(folder, doc):
    meta = _read(os.path.join(folder, META))
    if not enabled(doc):
        if meta:
            raise ValueError("cannot remove discussion protocol from an existing interview")
        return
    from . import validate as status_validation
    errors = status_validation.validate(doc)
    if errors:
        raise ValueError("; ".join(errors))
    if meta and meta != doc["discussion"]:
        raise ValueError("discussion origin and continuation are immutable")
    history = question_history(folder)
    known = {(r["card"]["id"], r["card"].get("v", 1)): r for r in history}
    cards = doc.get("needsYou", [])
    replies = store.read_replies(folder)
    for card in cards:
        cid, v = card["id"], card.get("v", 1)
        old = known.get((cid, v))
        if old and _wording(old["card"]) != _wording(card):
            raise ValueError(f"{cid} v{v}: question changed; bump v to preserve original context")
        if any(k == cid and old_v > v for k, old_v in known):
            raise ValueError(f"{cid}: question version cannot go backwards")
        for dep, rid in card.get("basis", {}).items():
            matches = [r for r in replies if r.get("rid") == rid and r.get("id") == dep
                       and r.get("interaction") in ("answer", "amend")]
            if len(matches) != 1:
                raise ValueError(f"{cid}: basis {dep}/{rid} does not identify one saved answer")
    # History first. An interrupted publish can be retried with the same wording.
    root = os.path.join(folder, HISTORY)
    os.makedirs(root, mode=0o700, exist_ok=True)
    for card in cards:
        cid, v = card["id"], card.get("v", 1)
        if (cid, v) not in known:
            record = {"card": dict(card, v=v), "at": store.now_iso()}
            store.write_atomic(os.path.join(root, f"{cid}--{v}.json"), json.dumps(record, ensure_ascii=False).encode())
    if meta is None:
        store.write_atomic(os.path.join(folder, META), json.dumps(doc["discussion"]).encode())


def extend_view(doc, view):
    """Mechanical prerequisite checks only; publishers own semantic conclusions."""
    if not enabled(doc):
        view["wakeReplies"] = list(view["unacked"])
        return view
    questions = {c["id"]: c for c in doc.get("needsYou", [])}
    result = {}
    def resolve(cid):
        if cid in result:
            return result[cid]
        # Invalid hand-written documents must fail closed, including cycles.
        result[cid] = {"state": "conditional", "blockedBy": [cid]}
        c = questions[cid]
        rs = [r for r in view["replies"] if r.get("id") == cid and r.get("v") == c.get("v", 1)
              and r.get("interaction") in ("answer", "amend", "postpone")]
        latest = rs[-1] if rs else None
        blocked = []
        for dep in c.get("dependsOn", []):
            source = resolve(dep) if dep in questions else {}
            if (source.get("state") != "reviewed" or not source.get("answerRid")
                    or c.get("basis", {}).get(dep) != source.get("answerRid")):
                blocked.append(dep)
        s = "unanswered"
        if latest:
            if latest["interaction"] == "postpone":
                s = "postponed"
            elif latest["state"] == "acted":
                s = "reviewed"
            elif latest["state"] in ("needs-clarification", "rejected"):
                s = "needs-clarification"
            else:
                s = "saved"
        result[cid] = {"state": "conditional" if blocked else s, "blockedBy": blocked,
                       "answerRid": latest["rid"] if latest and latest["interaction"] != "postpone" else None,
                       "replyState": latest["state"] if latest else None}
        return result[cid]
    for cid in questions:
        resolve(cid)
    checkpoints = {rid for r in view["replies"] if r.get("interaction") == "review"
                   for rid in r.get("reviewReplies", [])}
    view["questions"] = result
    view["wakeReplies"] = [r["rid"] for r in view["replies"] if r["rid"] in view["unacked"]
                           and (r.get("interaction") != "answer" or r["rid"] in checkpoints)]
    return view


class SecretNote(ValueError):
    """An archive note that looks like a secret. Its text is never stored or echoed."""


def archive(folder, outcome, user=None, note=""):
    """Raw record; never return it to a client or print it without presented()."""
    if outcome not in OUTCOMES or not isinstance(note, str) or len(note) > 8000:
        raise ValueError("valid archive outcome and note required")
    secret = redaction.has_secret(note)
    with store.folder_lock(folder):
        previous = lifecycle(folder)
        if previous:
            # A repeat ignores the new note: the session is archived, so
            # refusing it as "nothing was archived" would misstate the state.
            return previous
        # Before the grill-me check on purpose: a secret note is refused the
        # same way on any dashboard, and "nothing was archived" stays true.
        if secret:
            raise SecretNote("archive note refused as a possible secret")
        doc = store.read_status(folder)
        if not enabled(doc):
            raise ValueError("retained archive requires a grill-me interview")
        from . import state
        view = state.derive(doc, store.read_replies(folder), store.read_acks(folder))
        question_history(folder)  # Refuse a damaged history, never silently lose it.
        record = {"lifecycle": "archived", "outcome": outcome, "at": store.now_iso(),
                  "author": user, "note": note, "pending": view["pending"],
                  "unresolved": [cid for cid, q in view["questions"].items() if q["state"] != "reviewed"]}
        # _read refuses a record over MAX_STATUS bytes, so a larger receipt would
        # freeze the interview as unreadable. Check the exact bytes written.
        data = json.dumps(record, ensure_ascii=False).encode()
        if len(data) > store.MAX_STATUS:
            raise ValueError(f"archive receipt would be {len(data)} bytes once written, over {store.MAX_STATUS}; "
                             "nothing was archived")
        store.write_atomic(os.path.join(folder, ARCHIVE), data)
        return record
