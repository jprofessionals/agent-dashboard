"""Synthetic CLI/HTTP workflow; works with checkout or installed package imports."""
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

from agent_dashboard import config, registry, server, store


class MultiuserWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.env = dict(os.environ, XDG_CONFIG_HOME=str(self.base / "config"),
                        XDG_STATE_HOME=str(self.base / "state"))
        self.config_path = self.base / "config/agent-dashboard/config.toml"
        self.config_path.parent.mkdir(parents=True)
        self.config_path.write_text('''
[projects.sample]
title = "Synthetic Project"
owning_user = "owner"
[projects.private]
owning_user = "owner"
[access]
multiuser = true
[access.users.owner]
default = "write"
[access.users.collaborator]
default = "none"
projects = { sample = "write" }
dashboards = { "sample/orchestrator" = "write" }
[access.users.reader]
projects = { sample = "read" }
''')
        self.dirs = {}
        for dash_id, role in (("sample/orchestrator", "orchestrator"),
                              ("sample/product-owner", "product-owner"),
                              ("private/orchestrator", "orchestrator")):
            folder = self.base / dash_id
            self.dirs[dash_id] = str(folder)
            self.cli("register", "--id", dash_id, "--title", role,
                     "--role", role, "--goal", "Verify synthetic workflow",
                     "--dir", str(folder))
        self.publish({"tasks": [{"id": "DEPLOY", "title": "Synthetic deployment", "status": "doing"}]})
        with mock.patch.dict(os.environ, self.env):
            root = registry.default_root()
        self.srv = server.make_server("127.0.0.1", 0, root, config.load(str(self.config_path)))
        self.port = self.srv.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.01},
                         daemon=True).start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.srv.shutdown()
        self.srv.server_close()

    def cli(self, *args, code=0):
        # The installed Nix check removes the source package directory. Use the
        # interpreter's installed import path, never a source-file path.
        result = subprocess.run([sys.executable, "-m", "agent_dashboard", *args],
                                env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout

    def publish(self, doc, code=0):
        source = self.base / "publication.json"
        source.write_text(json.dumps(doc))
        return self.cli("status", "--id", "sample/orchestrator", str(source), code=code)

    def request(self, method, path, user=None, body=None, code=200):
        headers = {}
        if user is not None:
            headers["X-Dashboard-User"] = user
        if body is not None:
            headers.update({"Content-Type": "application/json", "Origin": self.origin})
            body = json.dumps(body)
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, body, headers)
            response = connection.getresponse()
            raw = response.read()
            self.assertEqual(response.status, code, raw)
            if response.getheader("Content-Type", "").startswith("application/json"):
                return json.loads(raw)
            return raw
        finally:
            connection.close()

    def state(self, user="owner"):
        return self.request("GET", "/d/sample/orchestrator/state.json", user)

    def reply(self, user, body, code=200):
        return self.request("POST", "/d/sample/orchestrator/reply", user, body, code)

    def test_project_write_grant_writes_only_to_listed_dashboards(self):
        # Breaking (#46): the collaborator's project write reaches only the dashboard listed for them.
        note = {"id": "NOTE", "text": "Synthetic note"}
        unlisted = "/d/sample/product-owner/"
        self.assertEqual(self.request("GET", unlisted + "state.json", "collaborator")["viewer"],
                         {"user": "collaborator", "permission": "read", "canResolveConflicts": False})
        self.request("POST", unlisted + "reply", "collaborator", note, code=403)
        self.assertEqual(store.read_replies(self.dirs["sample/product-owner"]), [])
        self.assertEqual(self.state("collaborator")["viewer"]["permission"], "write")
        self.assertEqual(self.reply("collaborator", note)["author"], "collaborator")
        self.assertEqual(self.request("POST", unlisted + "reply", "owner", note)["author"], "owner")
        rows = {d["id"]: d["permission"] for d in self.request("GET", "/api/dashboards", "collaborator")["dashboards"]}
        self.assertEqual(rows, {"sample/orchestrator": "write", "sample/product-owner": "read"})

    def test_attributed_conflict_owner_ruling_and_agent_followthrough(self):
        self.request("GET", "/api/dashboards", code=401)
        self.request("GET", "/api/dashboards", "unknown", code=403)
        visible = self.request("GET", "/api/dashboards", "collaborator")
        self.assertEqual({d["id"] for d in visible["dashboards"]},
                         {"sample/orchestrator", "sample/product-owner"})
        self.assertEqual([p["id"] for p in visible["projects"]], ["sample"])
        po = next(d for d in visible["dashboards"] if d["id"] == "sample/product-owner")
        self.assertEqual((po["agentRole"], po["goal"]),
                         ("product-owner", "Verify synthetic workflow"))
        self.assertEqual(visible["projects"][0]["dashboardCount"], 2)
        self.request("GET", "/p/sample/", "collaborator")
        for path in ("/p/private", "/p/private/", "/api/dashboards?project=private",
                     "/d/private/orchestrator/", "/d/private/orchestrator/state.json"):
            self.request("GET", path, "collaborator", code=404)
        self.assertEqual(self.state("reader")["viewer"]["permission"], "read")
        self.reply("reader", {"id": "NOTE", "text": "Read-only must not write"}, code=403)
        first = self.reply("collaborator", {"id": "NOTE", "text": "Deploy today", "author": "owner"})
        second = self.reply("owner", {"id": "NOTE", "text": "Wait for review"})
        self.assertEqual(first["author"], "collaborator")
        pending = [json.loads(line) for line in self.cli("pending", "--id", "sample/orchestrator", "--full").splitlines()]
        self.assertEqual([r["author"] for r in pending], ["collaborator", "owner"])
        refs = [first["rid"], second["rid"]]
        card = {"id": "CONFLICT-DEPLOY", "v": 2, "type": "ruling", "status": "open",
                "attention": "required", "ask": "Deploy today or wait for review?", "freeText": True,
                "why": "Competing instructions; deployment paused", "conflict": {"replyIds": refs}}
        document = {"needsYou": [card], "tasks": [{"id": "DEPLOY", "title": "Synthetic deployment",
                    "status": "blocked", "note": "Paused pending CONFLICT-DEPLOY"}]}
        self.publish(document)
        for rid in refs:
            self.cli("ack", "--id", "sample/orchestrator", rid, "needs-clarification",
                     "Paused pending CONFLICT-DEPLOY")
        before = store.read_replies(self.dirs["sample/orchestrator"])
        self.reply("collaborator", {"id": card["id"], "v": 2, "text": "Proceed"}, code=403)
        self.reply("owner", {"id": card["id"], "v": 1, "text": "Wait"}, code=409)
        self.assertEqual(store.read_replies(self.dirs["sample/orchestrator"]), before)
        self.assertEqual(self.state()["view"]["cards"][card["id"]]["conflict"]["ownerReplyIds"], [])
        ruling = self.reply("owner", {"id": card["id"], "v": 2, "text": "Wait for review"})
        state = self.state()
        self.assertEqual(state["view"]["cards"][card["id"]]["conflict"]["ownerReplyIds"], [ruling["rid"]])
        self.assertEqual(state["status"]["needsYou"][0]["status"], "open")
        self.assertEqual(len(store.read_acks(self.dirs["sample/orchestrator"])), 2)
        row = next(d for d in self.request("GET", "/api/dashboards?project=sample", "collaborator")["dashboards"]
                   if d["id"] == "sample/orchestrator")
        self.assertEqual((row["conflictCount"], row["awaitingOwner"], row["awaitingAgent"]), (1, 0, 1))
        pending = json.loads(self.cli("pending", "--id", "sample/orchestrator", "--full"))
        self.assertEqual(pending["conflict"], {"replyIds": refs, "owningUser": "owner"})
        record = "synthetic-backlog#deployment-decision"
        for rid, disposition in ((refs[0], "rejected"), (refs[1], "acted"), (ruling["rid"], "acted")):
            self.cli("ack", "--id", "sample/orchestrator", rid, disposition,
                     "Deployment held for review by owner's ruling", "--record", record)
        card.update(status="answered", answer="Owner ruled to wait. Deployment held; Collaborator's deploy instruction rejected; Owner's wait instruction applied. Evidence: synthetic backlog decision.",
                    evidence=[{"label": "Decision", "url": "https://example.invalid/backlog#deployment-decision"}])
        self.publish(document)
        final = self.state()
        self.assertEqual(final["status"]["needsYou"][0]["conflict"]["replyIds"], refs)
        self.assertTrue(final["status"]["needsYou"][0]["answer"])
        self.assertEqual([r["author"] for r in final["view"]["replies"]], ["collaborator", "owner", "owner"])
        acks = store.read_acks(self.dirs["sample/orchestrator"])
        self.assertEqual(len(acks), 5)
        self.assertEqual([a["state"] for a in acks[:2]], ["needs-clarification"] * 2)
        self.assertEqual(self.cli("pending", "--id", "sample/orchestrator"), "")
        summary = self.request("GET", "/api/dashboards", "collaborator")["projects"][0]
        self.assertEqual((summary["conflictCount"], summary["awaitingOwner"], summary["awaitingAgent"]), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
