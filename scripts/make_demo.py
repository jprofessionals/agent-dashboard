"""Write a demo dashboard that exercises every section, card type and panel kind.

Usage:
  python3 scripts/make_demo.py DEST            write DEST/.dashboard/{main,panels}
  python3 scripts/make_demo.py DEST --bump D3     republish with card D3 at v2 (draft test)
  python3 scripts/make_demo.py DEST --bump D3,D5  also D5 at v2, which turns free text off
  python3 scripts/make_demo.py DEST --activity awaiting-review  show another progress state
"""

import argparse
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent_dashboard import store  # noqa: E402

NOW = datetime.now().astimezone().replace(microsecond=0)


def ago(minutes):
    return (NOW - timedelta(minutes=minutes)).isoformat()


def status(bumps=(), activity="fixing"):
    d3 = {"id": "D3", "type": "decision", "ask": "Name for the new service?", "since": ago(90)}
    if "D3" in bumps:
        d3.update(v=2, ask="Name for the new service? (now also used for the CLI)")
    d5 = {"id": "D5", "ask": "Which region?", "since": ago(15),
          "options": [{"label": "EU"}, {"label": "US"}]}
    if "D5" in bumps:
        d5.update(v=2, ask="Which region? (options only now)", freeText=False)
    progress = {
        "state": activity, "owner": "implementation agent", "checkedAt": ago(2), "revision": "b" * 40,
        "summary": "Fixing the timestamp boundary case identified in review round 2; checks are running locally.",
        "nextAction": "Finish checks, push the fix and request review", "nextOwner": "implementation agent",
        "evidence": [{"label": "PR 12", "url": "https://example.invalid/pr/12"},
                     {"label": "Review round 2: NOT APPROVED (2 review rounds)",
                      "url": "https://example.invalid/pr/12#review-2", "at": ago(960), "revision": "b" * 40}],
    }
    if activity == "awaiting-review":
        progress.update(revision="c" * 40, summary="Fix pushed; checks passed and round 3 requested.",
                        nextAction="Review the pushed fix", nextOwner="review agent")
        progress["evidence"].append({"label": "Checks passed; round 3 requested", "url": "https://example.invalid/pr/12#request-3",
                                     "at": ago(3), "revision": "c" * 40})
    elif activity == "idle":
        progress.update(summary="Worker stopped at the review-round limit. No remediation is running.",
                        nextAction="Decide whether to allow another remediation round", nextOwner="you", needsYouId="D6")
    elif activity == "unknown":
        progress.update(summary="The worker's activity could not be confirmed; the review outcome is known.",
                        nextAction="Check the worker session and report its state", nextOwner="orchestrator")
    doc = {
        "schema": 1,
        "title": "Demo dashboard",
        "updated": store.now_iso(),
        "needsYou": [
            {"id": "D1", "type": "ruling", "since": ago(30),
             "ask": "Merge the storage refactor now or after the release?",
             "why": "The release branch is cut tomorrow.", "recommendation": "After the release",
             "options": [{"label": "Now", "consequence": "The release carries the refactor"},
                         {"label": "After the release", "consequence": "Two more days on the old code"}],
             "ifUnanswered": "Merges after the release", "irreversible": True, "unblocks": ["T3", "T4"],
             "evidence": [{"label": "PR 12", "url": "https://example.invalid/pr/12"}],
             "detail": "Longer notes. See https://example.invalid/notes for the benchmark."},
            {"id": "D2", "type": "secret", "since": ago(20), "ask": "Add the deploy key to SOPS",
             "instructions": "sops secrets/deploy.yaml", "freeText": False, "options": [{"label": "Done"}]},
            dict(d3, attention="optional", ifUnanswered="Keep the working name until release"),
            d5,
            {"id": "D4", "ask": "Old question", "status": "answered", "answer": "Went with B", "since": ago(300)},
        ],
        "waitingOnOthers": [{"id": "W1", "who": "reviewer", "what": "Review PR 12", "since": ago(120), "status": "waiting"},
                            {"id": "R5", "who": "agent", "what": "Prepare setup before the operator adds the test credential",
                             "phase": "upcoming", "nextOwner": "implementation agent",
                             "nextAction": "Finish the setup script, then publish the operator instructions", "since": ago(180)}],
        "stuck": [{"id": "S1", "what": "Release proof cannot run", "waitingOn": "Server fix and review, then merge and infra enablement",
                   "since": ago(200), "taskId": "T2"}],
        "tasks": [{"id": "T1", "title": "Write store", "status": "done"},
                  {"id": "T2", "title": "Resolve server review feedback", "status": "doing", "activity": progress},
                  {"id": "T3", "title": "Release", "status": "blocked", "note": "needs D1"},
                  {"id": "T4", "title": "Port the page", "status": "implementing"}],
        "deliverables": [{"title": "Design spec", "where": "https://example.invalid/spec", "at": ago(240)}],
        "events": [{"at": ago(5 * i), "text": f"event {i}", "kind": ["ok", "warn", "err", ""][i % 4]} for i in range(25)],
        "panels": [
            {"type": "table", "title": "Packages", "data": {"columns": [{"key": "id", "label": "ID"}, {"key": "stage", "label": "Stage"}],
                                                          "rows": [{"id": "P1", "stage": "review"}, {"id": "P2", "stage": "merged"}]}},
            {"type": "kv", "title": "Deploy facts", "data": [{"key": "main", "value": "abc123"}, {"key": "run", "value": "https://example.invalid/run/1"}]},
            {"type": "list", "title": "Checks", "data": ["lint", {"text": "tests", "status": "ok"}, {"text": "e2e", "status": "failed"}]},
            {"type": "timeline", "title": "Milestones", "data": [{"at": ago(600), "text": "Spec approved"}, {"at": ago(60), "text": "Server done"}]},
            {"type": "deploy", "title": "Deploy (project panel)", "data": {"sha": "abc123", "state": "live"}},
            {"type": "broken", "title": "Throws on render", "data": {}},
            {"type": "ghost", "title": "Script missing", "data": {}},
        ],
        "packages": [{"id": "P1", "stage": "review", "blockers": ["CI"]}],
        "review": {"outstanding": None, "lastVerdict": {"pr": "PR 11", "verdict": "approved"}},
        "notes": "A plain string section.",
    }
    if activity == "idle":
        doc["needsYou"].append({"id": "D6", "type": "ruling", "ask": "Allow another remediation round?",
                                "why": "The worker stopped at the configured limit.", "since": ago(2),
                                "options": [{"label": "Continue"}, {"label": "Pause"}],
                                "recommendation": "Continue", "ifUnanswered": "The worker stays stopped."})
    return doc


PANELS = {
    "deploy.js": 'Dashboard.panel("deploy", function render(el, data, ctx) {\n'
                 '  var html = \'<dl class="kv"><dt>sha</dt><dd>\' + ctx.esc(data.sha) + \'</dd><dt>state</dt><dd>\' + ctx.esc(data.state) + "</dd></dl>";\n'
                 '  if (el.__last !== html) { el.__last = html; el.innerHTML = html; }\n'
                 '});\n',
    "broken.js": 'Dashboard.panel("broken", function () { throw new Error("demo failure"); });\n',
}


def main(dest, bumps=(), activity="fixing"):
    folder = os.path.join(dest, ".dashboard", "main")
    panels = os.path.join(dest, ".dashboard", "panels")
    os.makedirs(folder, exist_ok=True)
    os.makedirs(panels, exist_ok=True)
    store.write_status(folder, status(bumps, activity))
    if bumps:
        print(f"bumped {', '.join(bumps)}")
        return
    for name, text in PANELS.items():
        with open(os.path.join(panels, name), "w") as f:
            f.write(text)
    if not os.path.exists(os.path.join(folder, store.REPLIES)):
        store.append_reply(folder, {"rid": "r-0001", "id": "D3", "v": 1, "text": "Call it atlas",
                                    "at": ago(80), "staleVersion": False})
        store.append_ack(folder, {"rid": "r-0001", "state": "seen", "note": "reading", "at": ago(79)})
        store.append_ack(folder, {"rid": "r-0001", "state": "needs-clarification",
                                  "note": "atlas is taken; another?", "at": ago(70), "record": "memlog#7"})
        # Eight general notes: unresolved notes stay visible; the oldest is
        # longer than 200 characters and acked twice (completed-history check).
        for i in range(8):
            rid = f"r-{i + 2:04d}"
            text = ("A long note. " * 20).strip() if i == 0 else f"note {i + 1}"
            store.append_reply(folder, {"rid": rid, "id": "NOTE", "v": 0, "text": text,
                                        "at": ago(60 - i), "staleVersion": False})
            if i == 0:
                store.append_ack(folder, {"rid": rid, "state": "seen", "note": "reading", "at": ago(59)})
                store.append_ack(folder, {"rid": rid, "state": "acted", "note": "done",
                                          "at": ago(50), "record": "memlog#9"})
    print(folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest")
    parser.add_argument("--bump", default="")
    parser.add_argument("--activity", choices=("fixing", "awaiting-review", "idle", "unknown"), default="fixing")
    args = parser.parse_args()
    main(args.dest, tuple(args.bump.split(",")) if args.bump else (), args.activity)
