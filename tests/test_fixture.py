import http.client
import json
import os
import re
import shutil
import tempfile
import threading
import unittest

from agent_dashboard import config, registry, server, state, validate

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "example")

# The lists below are an independent copy of the ones in scripts/scrub_fixture.py,
# on purpose: importing them would let a bad edit to the script pass its own test.
# A regenerated fixture with a new key or enum word fails here until both copies
# are extended.
KEEP = {"id", "rid", "v", "status", "type", "state", "at", "since", "updated",
        "updatedAt", "owner", "kind", "schema"}
KNOWN_KEYS = {
    "answer", "ask", "at", "blockers", "ci", "consequence", "deliverables",
    "deploy", "detail", "events", "evidence", "freeText", "host", "id",
    "ifUnanswered", "instructions", "irreversible", "kind", "label",
    "lastVerdict", "needsYou", "note", "options", "outstanding", "owner",
    "packages", "pr", "questions", "recommendation", "record", "rev", "review",
    "rid", "round", "sha", "since", "stage", "state", "status", "story",
    "stuck", "tasks", "text", "title", "type", "unblocks", "updated",
    "updatedAt", "url", "v", "waitingOnOthers", "what", "where", "who", "why",
}
ENUMS = {
    "status": {"answered", "done", "implementing", "in-progress", "merged",
               "open", "queued"},
    "state": {"acted", "needs-clarification", "ready", "seen"},
    "type": {"decision", "permission", "ruling", "verification"},
    "kind": {"", "deploy", "info", "merge", "ok", "package", "review"},
}
OWNER_ROLES = {"operator", "orchestrator", "package agent"}
TIME_KEYS = {"at", "since", "updated", "updatedAt"}
TIME_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:\d\d)?$")
ID_KEEP_RE = re.compile(r"^([A-Za-z]{1,4}[0-9]*|[0-9]+)([-.][0-9A-Za-z]{1,3})*$")
RID_KEEP_RE = re.compile(r"^r-[0-9]{4}$")
URL_RE = re.compile(r"^https://example\.invalid/\d+$")


def load():
    with open(os.path.join(FIXTURE, "status.json")) as f:
        status = json.load(f)
    logs = []
    for name in ("replies.jsonl", "acks.jsonl"):
        with open(os.path.join(FIXTURE, name)) as f:
            logs.append([json.loads(line) for line in f if line.strip()])
    return status, logs[0], logs[1]


def walk(key, v, path="$"):
    """Yield ("key", path, k) for every dict key and ("str", path, key, s) for every string."""
    if isinstance(v, dict):
        for k, x in v.items():
            yield "key", f"{path}.{k}", k
            yield from walk(k, x, f"{path}.{k}")
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from walk(key, x, f"{path}[{i}]")
    elif isinstance(v, str):
        yield "str", path, key, v


def placeholder(key, s):
    """The scrubber's replacement for a string under key."""
    return re.fullmatch(rf"{re.escape(key or 'text')} \d+", s) or URL_RE.fullmatch(s)


def kept_ok(key, s):
    if key in ENUMS:
        return s in ENUMS[key] or placeholder(key, s)
    if key == "id":
        return ID_KEEP_RE.fullmatch(s) or re.fullmatch(r"x_id_\d+", s)
    if key == "rid":
        return (ID_KEEP_RE.fullmatch(s) or RID_KEEP_RE.fullmatch(s)
                or re.fullmatch(r"x_rid_\d+", s))
    if key == "owner":
        return s in OWNER_ROLES or placeholder(key, s)
    if key in TIME_KEYS:
        return TIME_RE.fullmatch(s) or placeholder(key, s)
    return placeholder(key, s)  # v, schema


class FixtureTest(unittest.TestCase):
    def test_fixture_is_scrubbed(self):
        status, replies, acks = load()
        for item in walk("", [status, replies, acks]):
            if item[0] == "key":
                _, path, k = item
                self.assertIn(k, KNOWN_KEYS, f"unknown key at {path}")
                continue
            _, path, key, s = item
            if key in KEEP:
                self.assertTrue(kept_ok(key, s), f"kept {key} at {path} looks like text: {s[:40]!r}")
            else:
                self.assertTrue(placeholder(key, s), f"unscrubbed {key} at {path}: {s[:40]!r}")

    def test_validates_clean(self):
        self.assertEqual(validate.validate(load()[0]), [])

    def test_derive_keeps_every_reply_and_ack(self):
        status, replies, acks = load()
        view = state.derive(status, replies, acks)
        self.assertEqual([r["rid"] for r in view["replies"]], [r["rid"] for r in replies])
        known = {r["rid"] for r in replies}
        self.assertEqual(sum(len(r["acks"]) for r in view["replies"]),
                         sum(1 for a in acks if a["rid"] in known))
        # The join survived the scrub: every reply still points at a real card.
        card_ids = {c["id"] for c in status["needsYou"]}
        for r in replies:
            if r["id"] == "NOTE":
                self.assertEqual(r["v"], 0, r["rid"])
            else:
                self.assertIn(r["id"], card_ids, r["rid"])
                self.assertIs(type(r["v"]), int, r["rid"])
                self.assertGreaterEqual(r["v"], 1, r["rid"])
        for cid in {r["id"] for r in replies}:
            self.assertTrue(view["cards"][cid]["replies"], cid)

    def test_served_without_loss(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = os.path.join(tmp.name, "example-project", ".dashboard", "orchestrator")
        shutil.copytree(FIXTURE, folder)
        root = os.path.join(tmp.name, "registry.d")
        registry.register(root, "example-project/orchestrator", "example-project", folder)
        srv = server.make_server("127.0.0.1", 0, root, config.DEFAULTS)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05},
                         daemon=True).start()
        port = srv.server_address[1]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/d/example-project/orchestrator/state.json", headers={"Host": f"127.0.0.1:{port}"})
        d = json.loads(conn.getresponse().read())
        conn.close()
        status, replies, _ = load()
        self.assertEqual((d["read"], d["logRead"]), ("ok", "ok"))
        self.assertEqual(d["status"], status)
        for key in ("packages", "review", "deploy"):
            self.assertIn(key, d["status"])
        self.assertEqual(len(d["view"]["replies"]), len(replies))


if __name__ == "__main__":
    unittest.main()
