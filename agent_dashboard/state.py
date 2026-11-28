"""Join status, replies and acks into the per-card view.

One function for the service (state.json) and the CLI (pending, wait), so
both always agree on what is pending and what is stale.
"""

from datetime import datetime, timedelta

NOTE = "NOTE"
ACK_STATES = ("seen", "acted", "needs-clarification", "rejected")
BRIEF_KEYS = ("rid", "id", "v", "currentV", "stale", "option", "text", "at", "state")
CONTEXT_FIELDS = {"tasks": "title", "stuck": "what", "waitingOnOthers": "what", "projectInfo": "title"}


def valid_context(ref):
    if not isinstance(ref, dict) or set(ref) != {"section", "id", "label"}:
        return False
    if not isinstance(ref.get("section"), str) or ref["section"] not in CONTEXT_FIELDS:
        return False
    for key, limit in (("id", 200), ("label", 500)):
        value = ref.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            return False
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return False
    return True


def context_state(status, ref):
    """A reference is context, never an answer or permission to act."""
    if not valid_context(ref) or not isinstance(status, dict):
        return "unknown"
    rows = status.get(ref["section"], [])
    if ref["section"] == "projectInfo":
        rows = rows.get("cards", []) if isinstance(rows, dict) else []
    found = [x for x in rows if isinstance(x, dict) and x.get("id") == ref["id"]] if isinstance(rows, list) else []
    if not found:
        return "missing"
    if len(found) != 1:
        return "ambiguous"
    label = str(found[0].get(CONTEXT_FIELDS[ref["section"]], ""))[:500]
    return "current" if label == ref["label"] else "changed"


def verification_coverage(card):
    """Per-command verification of one projectInfo card.

    Returns (coverage, context_changed, orphans): coverage maps each command
    string to {"state": "verified"|"uncovered", "reason": None|"context-changed"
    |"command-changed"}; orphans are indices of verified.of strings that match
    no current command. A command is verified only when its exact string was
    tried in exactly the card's current context, so edited text or a moved
    host loses the badge without comparing with an earlier document.
    """
    card = card if isinstance(card, dict) else {}
    commands = card.get("commands")
    commands = [c["command"] for c in commands if isinstance(c, dict) and isinstance(c.get("command"), str)] \
        if isinstance(commands, list) else []
    verified = card.get("verified")
    if not isinstance(verified, dict):
        return {c: {"state": "uncovered", "reason": None} for c in commands}, False, []
    tried = verified.get("of") if isinstance(verified.get("of"), list) else []
    context_changed = verified.get("context") != card.get("context", {})
    coverage = {}
    for c in commands:
        if context_changed:
            coverage[c] = {"state": "uncovered", "reason": "context-changed"}
        elif c in tried:
            coverage[c] = {"state": "verified", "reason": None}
        else:
            coverage[c] = {"state": "uncovered", "reason": "command-changed"}
    orphans = [i for i, value in enumerate(tried) if value not in commands]
    return coverage, context_changed, orphans


def project_info_coverage(section):
    """{card id: {command: {"state", "reason"}}} for a projectInfo section."""
    cards = section.get("cards") if isinstance(section, dict) else None
    out = {}
    for card in cards if isinstance(cards, list) else []:
        if isinstance(card, dict) and isinstance(card.get("id"), str):
            out[card["id"]] = verification_coverage(card)[0]
    return out


def parse_time(s):
    """An aware datetime, or None. Naive times are refused: they can't be compared safely."""
    try:
        t = datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else None


def _cards(status):
    items = status.get("needsYou") if isinstance(status, dict) else None
    cards = {}
    for c in items if isinstance(items, list) else []:
        if isinstance(c, dict) and isinstance(c.get("id"), str):
            cards.setdefault(c["id"], c)
    return cards


def card_v(card):
    v = card.get("v", 1)
    return v if type(v) is int else 1


def _card_status(card):
    return card.get("status", "open")


def _awaiting_agent(card, replies, interview=False):
    """A concrete answer moves attention to the agent, without closing the card.

    Free text alone may ask for clarification; never infer an answer from prose.
    A later explicit request for clarification restores the operator's attention.
    """
    options = card.get("options", [])
    labels = [o.get("label") for o in options if isinstance(o, dict)] if isinstance(options, list) else []
    waiting = False
    for reply in replies:
        if reply["stale"] or reply.get("staleVersion"):
            continue
        if reply["state"] in ("needs-clarification", "rejected"):
            waiting = False
        elif ((reply.get("option") is not None and reply["option"] in labels)
              or (interview and reply.get("interaction") in ("answer", "amend", "postpone"))):
            waiting = True
    return waiting


def derive(status, replies, acks, now=None, noack_minutes=15, owning_user=None, multiuser=False):
    now = now or datetime.now().astimezone()
    cards = _cards(status)
    history = {}
    for a in acks:
        history.setdefault(str(a.get("rid")), []).append(a)

    # Import here to keep validation's timestamp helper independent of this join.
    from . import discussions, validate
    raw_cards = status.get("needsYou", []) if isinstance(status, dict) else []
    raw_cards = [c for c in raw_cards if isinstance(c, dict)] if isinstance(raw_cards, list) else []
    conflict_cards = {c["id"]: c for c in raw_cards if isinstance(c.get("id"), str) and "conflict" in c}
    valid_conflicts = set()
    for cid in conflict_cards:
        conflict_doc = {"needsYou": [c for c in raw_cards if c.get("id") == cid]}
        if not validate.validate(conflict_doc) and not validate.conflict_references(conflict_doc, replies):
            valid_conflicts.add(cid)
    out, per_card = [], {}
    for r in replies:
        rid, cid = str(r.get("rid")), str(r.get("id"))
        acks_for = history.get(rid, [])
        latest = acks_for[-1] if acks_for else None
        # An ack with a state outside ACK_STATES counts as no ack, so the reply
        # stays pending and unacked; the raw ack is still kept in acks/latestAck.
        acked = latest is not None and latest.get("state") in ACK_STATES
        if cid == NOTE:
            current_v, card_status, stale = 0, "open", False
        else:
            card = cards.get(cid)
            current_v = card_v(card) if card else None
            card_status = _card_status(card) if card else None
            stale = card is None or r.get("v") != current_v or card_status != "open"
        item = dict(
            r,
            rid=rid,
            acks=acks_for,
            latestAck=latest,
            state=latest["state"] if acked else "sent",
            currentV=current_v,
            cardStatus=card_status,
            stale=stale,
        )
        if "context" in r:
            item["contextState"] = context_state(status, r["context"])
        if cid in conflict_cards:
            conflict = conflict_cards[cid].get("conflict")
            item["conflict"] = {"replyIds": list(conflict["replyIds"]) if cid in valid_conflicts else [],
                                "owningUser": owning_user}
        out.append(item)
        per_card.setdefault(cid, []).append(item)

    view_cards = {}
    for cid in list(cards) + ([NOTE] if NOTE in per_card else []):
        rs = per_card.get(cid, [])
        cv = 0 if cid == NOTE else card_v(cards[cid])
        view_cards[cid] = {
            "id": cid,
            "replies": [x["rid"] for x in rs],
            "replyState": rs[-1]["state"] if rs else "none",
            "answeredCurrent": any(x.get("v") == cv for x in rs),
        }

    for cid, card in conflict_cards.items():
        owners = [r["rid"] for r in per_card.get(cid, [])
                  if cid in valid_conflicts and r.get("v") == card_v(card)
                  and not r.get("staleVersion")
                  and (not multiuser or (owning_user is not None and r.get("author") == owning_user))]
        view_cards[cid]["conflict"] = {"replyIds": list(card["conflict"]["replyIds"]) if cid in valid_conflicts else [],
            "owningUser": owning_user, "ownerReplyIds": owners}

    for cid, card in cards.items():
        rs = per_card.get(cid, [])
        if cid in conflict_cards:
            owners = view_cards[cid]["conflict"]["ownerReplyIds"]
            rs = [r for r in rs if r["rid"] in owners]
        view_cards[cid]["awaitingAgent"] = _awaiting_agent(card, rs, discussions.enabled(status))

    cutoff = now - timedelta(minutes=noack_minutes)
    unacked = [x for x in out if x["state"] == "sent"]
    view = {
        "replies": out,
        "cards": view_cards,
        "pending": [x["rid"] for x in out if x["state"] in ("sent", "seen")],
        "unacked": [x["rid"] for x in unacked],
        "noackLate": [
            x["rid"] for x in unacked
            if (t := parse_time(x.get("at"))) is not None and t < cutoff
        ],
    }
    return discussions.extend_view(status, view)


def brief(reply):
    """What pending and wait print for one reply."""
    item = {k: reply.get(k) for k in BRIEF_KEYS}
    item.update({k: reply[k] for k in ("context", "contextState", "inReplyTo", "author", "conflict", "attachments",
        "interaction", "question", "replaces", "revisitWhen", "reviewReplies") if k in reply})
    return item
