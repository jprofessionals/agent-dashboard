"""Check that the service shows everything in a dashboard folder.

Usage: check_served.py BASE_URL DASHBOARD_ID FOLDER
Example: check_served.py http://127.0.0.1:8766 example-project/orchestrator-copy /path/.dashboard/orchestrator

Exit 0 when both files read cleanly, the served status equals status.json,
and every reply in replies.jsonl is in the view, in order. Exit 1 otherwise,
printing one line per problem.
"""
import json
import os
import sys
import urllib.request


def rids_in(folder):
    path = os.path.join(folder, "replies.jsonl")
    if not os.path.exists(path):
        return []
    with open(path) as f:
        # The service reports every rid as a string.
        return [str(json.loads(line)["rid"]) for line in f if line.strip()]


def check(base, dash_id, folder):
    with urllib.request.urlopen(f"{base}/d/{dash_id}/state.json", timeout=5) as resp:
        served = json.load(resp)
    with open(os.path.join(folder, "status.json")) as f:
        status = json.load(f)
    problems = []
    for key in ("read", "logRead"):
        if served.get(key) != "ok":
            problems.append(f"{key}: {served.get(key)!r}")
    if served.get("status") != status:
        problems.append("served status differs from status.json")
    want = rids_in(folder)
    got = [r["rid"] for r in served.get("view", {}).get("replies", [])]
    if got != want:
        problems.append(f"replies: served {len(got)}, file has {len(want)}")
    return problems


def main(argv):
    if len(argv) != 4:
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    problems = check(argv[1], argv[2], argv[3])
    for p in problems:
        print(p)
    if not problems:
        print("ok")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
