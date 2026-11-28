import contextlib
import http.client
import io
import json
import os
import shutil
import socket
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from agent_dashboard import access, cli, config, delivery, discussions, redaction, registry, server, state, store

with open(Path(__file__).parent.parent / "docs" / "examples" / "project-info.json", encoding="utf-8") as _f:
    GUIDE = json.load(_f)

STATUS = {"title": "Demo", "needsYou": [
    {"id": "R1", "ask": "Ship?", "v": 2, "irreversible": True,
     "options": [{"label": "Yes"}, {"label": "No"}]},
    {"id": "R2", "ask": "Old", "status": "answered"},
    {"id": "R3", "ask": "Withdrawn", "status": "closed"},
]}


class ServerTest(unittest.TestCase):
    def test_context_note_followup_and_history_survive_missing_item(self):
        ref = {"section": "waitingOnOthers", "id": "R5", "label": "Prepare the script"}
        doc = dict(STATUS, waitingOnOthers=[{"id": "R5", "what": ref["label"]}])
        store.write_status(self.dir, doc)
        code, _, result, _ = self.post({"id": "NOTE", "text": "Can we do this now?", "context": ref})
        self.assertEqual(code, 200)
        first = result["rid"]
        store.write_status(self.dir, STATUS)
        code, _, _, _ = self.post({"id": "NOTE", "text": "I have time now", "inReplyTo": first})
        self.assertEqual(code, 200)
        rs = self.req("GET", "/d/proj/main/state.json")[2]["view"]["replies"]
        self.assertEqual(len(rs), 2)
        for r in rs:
            self.assertEqual(r["context"], ref)
            self.assertEqual(r["contextState"], "missing")
            self.assertFalse(r["stale"])
        self.assertEqual(rs[1]["inReplyTo"], first)
        self.assertEqual(store.read_acks(self.dir), [])
        self.assertEqual(self.req("GET", "/d/proj/main/state.json")[2]["view"]["cards"]["R1"]["answeredCurrent"], False)

    def test_invalid_context_and_conflicting_followup_never_append(self):
        ref = {"section": "tasks", "id": "T1", "label": "Test"}
        self.assertEqual(self.post({"id": "NOTE", "text": "hi", "context": ref})[0], 200)
        before = store.read_replies(self.dir)
        invalid = [None, [], {}, dict(ref, section=[]), dict(ref, section="needsYou"),
                   dict(ref, id="x" * 201), dict(ref, label="x" * 501), dict(ref, label="\ud800")]
        for value in invalid:
            self.assertEqual(self.post({"id": "NOTE", "text": "hi", "context": value})[0], 400)
        for body, code in (({"id": "R1", "v": 2, "context": ref}, 400),
                           ({"id": "NOTE", "inReplyTo": "r-9999"}, 409),
                           ({"id": "NOTE", "inReplyTo": []}, 400),
                           ({"id": "NOTE", "inReplyTo": "r-0001", "context": dict(ref, id="T2")}, 409),
                           ({"id": "NOTE", "context": dict(ref, label="password=not-for-dashboard")}, 422),
                           ({"id": "NOTE", "context": dict(ref, id="password=not-for-dashboard")}, 422)):
            self.assertEqual(self.post(dict(body, text="hi"))[0], code)
        self.assertEqual(store.read_replies(self.dir), before)

    def test_interaction_on_an_ordinary_dashboard_is_refused_and_never_appends(self):
        # #70: only an interview takes an interaction, so cards and notes refuse every kind.
        self.assertEqual(self.post({"id": "R1", "v": 2, "text": "control"})[0], 200)
        before = store.read_replies(self.dir)
        for kind in discussions.KINDS + ("bogus",):
            for body in ({"id": "R1", "v": 2, "text": "hi"}, {"id": "NOTE", "text": "hi"}):
                with self.subTest(kind=kind, id=body["id"]):
                    code, _, d, _ = self.post(dict(body, interaction=kind))
                    self.assertEqual((code, d["error"]), (400, "interview protocol is not enabled"))
        self.assertEqual(store.read_replies(self.dir), before)
        self.assertEqual(self.post({"id": "NOTE", "text": "control"})[0], 200)

    def test_http_reads_do_not_report_an_inbox_check(self):
        self.assertIsNone(self.req("GET", "/d/proj/main/state.json")[2]["inbox"])
        self.req("GET", "/api/dashboards")
        self.assertFalse(os.path.exists(os.path.join(self.dir, store.INBOX)))
        store.checked_inbox(self.dir, "pending")
        before = store.read_inbox(self.dir)
        self.assertEqual(self.req("GET", "/d/proj/main/state.json")[2]["inbox"], before)
        with open(os.path.join(self.dir, store.INBOX), "w") as f:
            f.write("broken")
        doc = self.req("GET", "/d/proj/main/state.json")[2]
        self.assertIsNone(doc["inbox"])
        self.assertTrue(doc["inboxError"])
        self.assertEqual(doc["read"], "ok")

    def test_delivery_report_uses_service_registry_and_never_implies_ack(self):
        entry = registry.get(self.root, "proj/main")
        self.assertIsNone(self.req("GET", "/d/proj/main/state.json")[2]["delivery"])
        with mock.patch.object(registry, "default_root", return_value=self.root):
            watcher = delivery.Watcher(entry, "codex", None)
            watcher.update()
            self.assertEqual(self.req("GET", "/d/proj/main/state.json")[2]["delivery"]["state"], "listening")
            watcher.failed(RuntimeError("App Server is unavailable"))
            report = self.req("GET", "/d/proj/main/state.json")[2]["delivery"]
        self.assertEqual(report["state"], "unavailable")
        self.assertIn("App Server", report["reason"])
        self.assertEqual(store.read_acks(self.dir), [])
        self.assertIsNone(store.read_inbox(self.dir))

    def test_optional_feedback_does_not_raise_required_count(self):
        store.write_status(self.dir, {"needsYou": [{"id": "A", "ask": "Required"},
                            {"id": "B", "ask": "Optional", "attention": "optional", "ifUnanswered": "Keep default"}]})
        row = self.req("GET", "/api/dashboards")[2]["dashboards"][0]
        self.assertEqual((row["openCards"], row["optionalCards"]), (1, 1))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "registry.d")
        self.project = os.path.join(self.tmp.name, "repo", ".dashboard")
        self.dir = os.path.join(self.project, "main")
        os.makedirs(self.dir)
        registry.register(self.root, "proj/main", "Main", self.dir)
        store.write_status(self.dir, STATUS)
        cfg = config.load(os.path.join(self.tmp.name, "absent.toml"))
        self.srv = server.make_server("127.0.0.1", 0, self.root, cfg)
        self.port = self.srv.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05},
                         daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None):
        h = {"Host": f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        h = {k: v for k, v in h.items() if v is not None}
        data = body if body is None or isinstance(body, bytes) else json.dumps(body).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, data, h)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        return resp.status, resp, parsed, raw

    def post(self, body, headers=None):
        h = {"Origin": self.origin, "Content-Type": "application/json"}
        h.update(headers or {})
        return self.req("POST", "/d/proj/main/reply", body, h)

    def replies_path(self):
        return os.path.join(self.dir, store.REPLIES)

    # --- every request ---

    def test_wrong_host_is_421(self):
        for method in ("GET", "POST"):
            status = self.req(method, "/", headers={"Host": f"evil.example:{self.port}"})[0]
            self.assertEqual(status, 421, method)

    def test_security_headers_on_pages(self):
        status, resp, _, raw = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"/static/overview.js", raw)
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.getheader("Referrer-Policy"), "no-referrer")
        self.assertIn("default-src 'self'", resp.getheader("Content-Security-Policy"))

    def test_static_allowlist(self):
        for path in ("/static/../server.py", "/static/nope.js", "/static/dashboard.html", "/nope"):
            self.assertEqual(self.req("GET", path)[0], 404, path)

    def test_secret_spans_script_is_served(self):
        # The installed package must ship it: the browser highlights 422 matches with it.
        status, resp, _, raw = self.req("GET", "/static/secret-spans.js")
        self.assertEqual(status, 200)
        self.assertEqual(resp.getheader("Content-Type"), "text/javascript; charset=utf-8")
        self.assertIn(b"spans", raw)

    def test_text_format_script_is_served(self):
        # #25: both pages load the shared formatter before their own script.
        status, resp, _, raw = self.req("GET", "/static/text-format.js")
        self.assertEqual(status, 200)
        self.assertEqual(resp.getheader("Content-Type"), "text/javascript; charset=utf-8")
        self.assertIn(b"TextFormat", raw)

    # --- dashboard pages ---

    def test_dashboard_page_and_redirect(self):
        status, resp, _, _ = self.req("GET", "/d/proj/main")
        self.assertEqual(status, 308)
        self.assertEqual(resp.getheader("Location"), "/d/proj/main/")
        status, _, _, raw = self.req("GET", "/d/proj/main/")
        self.assertEqual(status, 200)
        self.assertIn(b"/static/dashboard.js", raw)
        self.assertEqual(self.req("GET", "/d/proj/other/")[0], 404)
        self.assertEqual(self.req("GET", "/d/Proj/main/")[0], 404)

    def test_deleted_dir_hidden_and_404(self):
        # Review Focus 5.
        shutil.rmtree(self.dir)
        self.assertEqual(self.req("GET", "/d/proj/main/")[0], 404)
        self.assertEqual(self.req("GET", "/d/proj/main/state.json")[0], 404)
        data = self.req("GET", "/api/dashboards")[2]
        self.assertEqual(data["dashboards"], [])
        self.assertEqual(data["hidden"], 1)
        self.assertIsNotNone(registry.get(self.root, "proj/main"))

    def test_state_json(self):
        d = self.req("GET", "/d/proj/main/state.json")[2]
        self.assertEqual((d["id"], d["title"], d["read"], d["logRead"]), ("proj/main", "Main", "ok", "ok"))
        self.assertEqual(d["status"]["title"], "Demo")
        self.assertEqual(d["config"], {"staleMinutes": 15, "noackMinutes": 15})
        self.assertIn("R1", d["view"]["cards"])

    def test_last_good_copy_on_broken_status(self):
        self.req("GET", "/d/proj/main/state.json")
        with open(os.path.join(self.dir, store.STATUS), "w") as f:
            f.write("{broken")
        d = self.req("GET", "/d/proj/main/state.json")[2]
        self.assertEqual(d["read"], "failed")
        self.assertIn("not valid JSON", d["error"])
        self.assertEqual(d["status"]["title"], "Demo")

    def test_surrogate_in_status_served(self):
        # The literal six-character escape \ud800, as another tool could write it.
        with open(os.path.join(self.dir, store.STATUS), "wb") as f:
            f.write(b'{"title": "a\\ud800b", "updated": "x\\ud800"}')
        status, _, d, _ = self.req("GET", "/d/proj/main/state.json")
        self.assertEqual(status, 200)
        self.assertEqual(d["status"]["title"], "a\ud800b")
        self.assertEqual(self.req("GET", "/api/dashboards")[0], 200)

    def test_unreadable_entry_is_404(self):
        if os.geteuid() == 0:
            self.skipTest("root can read a mode-0 file")
        path = registry.entry_path(self.root, "proj/main")
        os.chmod(path, 0)
        try:
            self.assertEqual(self.req("GET", "/d/proj/main/")[0], 404)
        finally:
            os.chmod(path, 0o600)

    def test_missing_status(self):
        os.unlink(os.path.join(self.dir, store.STATUS))
        d = self.req("GET", "/d/proj/main/state.json")[2]
        self.assertEqual(d["read"], "missing")
        self.assertIsNone(d["status"])

    def test_corrupt_reply_log(self):
        # Review Focus 3.
        self.assertEqual(self.post({"id": "R1", "v": 2, "text": "yes"})[0], 200)
        self.req("GET", "/d/proj/main/state.json")
        with open(self.replies_path(), "a") as f:
            f.write("{half\n")
        d = self.req("GET", "/d/proj/main/state.json")[2]
        self.assertEqual(d["logRead"], "failed")
        self.assertIn("line 2", d["logError"])
        self.assertEqual([r["rid"] for r in d["view"]["replies"]], ["r-0001"])
        self.assertEqual(self.post({"id": "R1", "v": 2, "text": "again"})[0], 500)
        with open(self.replies_path()) as f:
            self.assertEqual(f.read().count("\n"), 2)

    def test_panel_scripts(self):
        # Review Focus 4, server side.
        os.makedirs(os.path.join(self.project, "panels"))
        with open(os.path.join(self.project, "panels", "deploy.js"), "w") as f:
            f.write("Dashboard.panel('deploy', function () {});")
        status, resp, _, raw = self.req("GET", "/d/proj/main/panels/deploy.js")
        self.assertEqual(status, 200)
        self.assertTrue(resp.getheader("Content-Type").startswith("text/javascript"))
        self.assertIn(b"Dashboard.panel", raw)
        for path in ("/d/proj/main/panels/missing.js", "/d/proj/main/panels/Bad.js",
                     "/d/proj/main/panels/../main/status.json", "/d/proj/main/panels/deploy.json"):
            self.assertEqual(self.req("GET", path)[0], 404, path)

    # --- replies ---

    def test_reply_appended(self):
        status, _, d, _ = self.post({"id": "R1", "v": 2, "text": "ship it"})
        self.assertEqual(status, 200)
        self.assertEqual((d["ok"], d["rid"], d["staleVersion"]), (True, "r-0001", False))
        self.assertEqual(self.post({"id": "R1", "v": 2, "text": "again"})[2]["rid"], "r-0002")
        first = store.read_replies(self.dir)[0]
        self.assertEqual((first["id"], first["v"], first["text"]), ("R1", 2, "ship it"))
        self.assertNotIn("option", first)
        self.assertEqual(stat.S_IMODE(os.stat(self.replies_path()).st_mode), 0o600)

    def test_stale_version_flagged(self):
        d = self.post({"id": "R1", "v": 1, "text": "old question"})[2]
        self.assertTrue(d["staleVersion"])
        self.assertTrue(store.read_replies(self.dir)[0]["staleVersion"])

    def test_option_only_reply(self):
        self.assertEqual(self.post({"id": "R1", "v": 2, "option": "Yes"})[0], 200)
        self.assertEqual(store.read_replies(self.dir)[0]["option"], "Yes")
        self.assertEqual(self.post({"id": "R1", "v": 2, "option": "Maybe"})[0], 400)
        self.assertEqual(self.post({"id": "R1", "v": 2, "text": "  "})[0], 400)

    def test_malformed_card_v_not_stale(self):
        # A non-int card v counts as 1, as in state.derive.
        doc = dict(STATUS, needsYou=STATUS["needsYou"] + [{"id": "R4", "ask": "Odd", "v": "3"}])
        store.write_status(self.dir, doc)
        d = self.post({"id": "R4", "v": 1, "text": "x"})[2]
        self.assertFalse(d["staleVersion"])
        self.assertFalse(store.read_replies(self.dir)[0]["staleVersion"])

    def test_missing_status_card_reply_is_409(self):
        os.unlink(os.path.join(self.dir, store.STATUS))
        status, _, d, _ = self.post({"id": "R1", "v": 2, "text": "x"})
        self.assertEqual(status, 409)
        self.assertEqual(d["error"], "no open card with this id")
        self.assertEqual(store.read_replies(self.dir), [])

    def test_not_open_cards_refused(self):
        # Review Focus 2.
        for cid in ("R2", "R3", "NOPE"):
            self.assertEqual(self.post({"id": cid, "v": 1, "text": "x"})[0], 409, cid)
        self.assertEqual(store.read_replies(self.dir), [])

    def test_note_always_accepted_with_v0(self):
        os.unlink(os.path.join(self.dir, store.STATUS))
        status, _, d, _ = self.post({"id": "NOTE", "v": 7, "text": "fyi"})
        self.assertEqual(status, 200)
        self.assertFalse(d["staleVersion"])
        self.assertEqual(store.read_replies(self.dir)[0]["v"], 0)
        self.assertEqual(self.post({"id": "NOTE", "v": 0, "text": "x", "option": "Yes"})[0], 400)

    def test_unreadable_status_is_503(self):
        with open(os.path.join(self.dir, store.STATUS), "w") as f:
            f.write("{")
        self.assertEqual(self.post({"id": "R1", "v": 2, "text": "x"})[0], 503)

    def test_deeply_nested_body_is_400(self):
        # At MAX_BODY, deep enough that json.loads raises RecursionError
        # (Python 3.12 only does so from a depth of about 10000).
        status, _, d, _ = self.post(b"[" * server.MAX_BODY)
        self.assertEqual(status, 400)
        self.assertEqual(d["error"], "invalid JSON")

    def test_lone_surrogate_refused(self):
        # json.loads accepts the escape \ud800; the text cannot be written as UTF-8.
        status, _, d, _ = self.post(b'{"id":"NOTE","text":"a\\ud800b"}')
        self.assertEqual(status, 400)
        self.assertEqual(d["error"], "text must be valid Unicode")
        self.assertFalse(os.path.exists(self.replies_path()))

    def test_append_failure_is_500(self):
        with mock.patch.object(store, "append_reply", side_effect=OSError("disk full")):
            status, _, d, _ = self.post({"id": "R1", "v": 2, "text": "x"})
        self.assertEqual(status, 500)
        self.assertEqual(d["error"], "could not store reply")

    def test_request_checks(self):
        ok = {"id": "R1", "v": 2, "text": "x"}
        self.assertEqual(self.post(ok, {"Origin": None})[0], 403)
        self.assertEqual(self.post(ok, {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.post(ok, {"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.post(ok, {"Sec-Fetch-Site": "same-origin"})[0], 200)
        self.assertEqual(self.post(ok, {"Origin": f"http://localhost:{self.port}"})[0], 200)
        self.assertEqual(self.post(ok, {"Content-Type": "text/plain"})[0], 415)
        # Header only: the server refuses on the header, so send no body.
        self.assertEqual(self.post(None, {"Content-Length": str(server.MAX_IMAGE_BODY + 1)})[0], 413)
        self.assertEqual(self.post(b"{nope")[0], 400)
        self.assertEqual(self.post([1])[0], 400)
        self.assertEqual(self.post({"id": "bad id", "v": 2, "text": "x"})[0], 400)
        self.assertEqual(self.post({"id": "R1", "v": 2, "text": "x" * 8001})[0], 400)
        self.assertEqual(self.post({"id": "R1", "v": True, "text": "x"})[0], 400)
        self.assertEqual(self.req("OPTIONS", "/d/proj/main/reply")[0], 501)

    def test_more_origin_checks(self):
        ok = {"id": "R1", "v": 2, "text": "x"}
        self.assertEqual(self.post(ok, {"Origin": "null"})[0], 403)
        self.assertEqual(self.post(ok, {"Sec-Fetch-Site": "same-site"})[0], 403)
        self.assertEqual(store.read_replies(self.dir), [])

    def test_missing_content_length_is_411(self):
        # http.client adds Content-Length: 0 to a bodiless POST, so build it by hand.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("POST", "/d/proj/main/reply", skip_host=True)
        conn.putheader("Host", f"127.0.0.1:{self.port}")
        conn.putheader("Origin", self.origin)
        conn.putheader("Content-Type", "application/json")
        conn.endheaders()
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 411)

    def test_systemd_status_reply_is_stored_but_credentials_are_refused(self):
        text = Path(__file__).with_name("fixtures").joinpath("systemd-status.txt").read_text()
        self.assertEqual(self.post({"id": "R1", "v": 2, "text": text})[0], 200)
        before = store.read_replies(self.dir)
        self.assertEqual(before[0]["text"], text)
        for credential in ("password=hunter22", "https://example.invalid/cb?code=oauth-credential"):
            with self.subTest(credential=credential):
                self.assertEqual(self.post({"id": "R1", "v": 2,
                                            "text": text + "\n" + credential})[0], 422)
                self.assertEqual(store.read_replies(self.dir), before)

    def test_recognizable_credentials_refused(self):
        # Recognizable credentials are still refused without storing or echoing them.
        for secret in ("ghp_" + "a" * 36, "glpat-" + "a" * 24,
                       "password = hunter22", "AKIA" + "A" * 16,
                       "https://example.invalid/cb?code=synthetic-value&state=ok",
                       "Authorization: Bearer synthetic-value", 'access_token="synthetic value"'):
            code, _, d, _ = self.post({"id": "R1", "v": 2, "text": f"here {secret} ok"})
            self.assertEqual(code, 422, secret)
            self.assertIn("not stored", d["error"])
            self.assertNotIn(secret, json.dumps(d))
        self.assertEqual(store.read_replies(self.dir), [])
        # Git SHAs (lowercase hex) and ordinary long words are not random runs.
        sha = "3f" * 20
        self.assertEqual(self.post({"id": "R1", "v": 2, "text": f"fixed in {sha}"})[0], 200)
        self.assertEqual(store.read_replies(self.dir)[0]["text"], f"fixed in {sha}")

    def test_secret_rejections_carry_patterns_but_never_the_value(self):
        ref = {"section": "tasks", "id": "T1", "label": "Test"}
        store.write_status(self.dir, dict(STATUS, tasks=[{"id": "T1", "what": "Test"}]))
        cases = [("text", "password=hunter22", {"id": "R1", "v": 2, "text": "see password=hunter22 ok"}),
                 ("text", "ghp_" + "a" * 36, {"id": "NOTE", "text": "line one\nghp_" + "a" * 36}),
                 ("context", "password=not-for-dashboard",
                  {"id": "NOTE", "text": "hi", "context": dict(ref, label="password=not-for-dashboard")}),
                 # #70: the id is scanned too, not only the label.
                 ("context", "password=not-for-dashboard",
                  {"id": "NOTE", "text": "hi", "context": dict(ref, id="password=not-for-dashboard")})]
        for field, secret, body in cases:
            stderr = io.StringIO()
            with self.subTest(field=field, secret=secret), self.assertNoLogs(level="DEBUG"):
                with contextlib.redirect_stderr(stderr):
                    code, _, d, raw = self.post(body)
                self.assertNotIn(secret, stderr.getvalue())
                self.assertNotIn("hunter22", stderr.getvalue())
                self.assertEqual(code, 422)
                self.assertEqual(d["field"], field)
                self.assertEqual(d["patterns"], redaction.PATTERNS)
                # #7: the JWT entry names its secret group, and the key reaches the browser.
                self.assertEqual([p.get("group") for p in d["patterns"] if "eyJ" in p["source"]], [1])
                self.assertIn(field if field == "context" else "not stored", d["error"])
                self.assertNotIn(secret.encode(), raw)
                self.assertNotIn(b"hunter22", raw)
        self.assertEqual(store.read_replies(self.dir), [])

    def test_revisit_trigger_rejection_carries_patterns_but_never_the_value(self):
        store.write_status(self.dir, {"title": "Interview", "discussion": {"kind": "grill-me", "protocol": 1},
                                      "needsYou": [{"id": "Q1", "ask": "When?", "v": 1}]})
        body = {"id": "Q1", "v": 1, "interaction": "postpone", "text": "Need input",
                "revisitWhen": "after rotating password=hunter22"}
        stderr = io.StringIO()
        with self.assertNoLogs(level="DEBUG"), contextlib.redirect_stderr(stderr):
            code, _, d, raw = self.post(body)
        self.assertNotIn("hunter22", stderr.getvalue())
        self.assertEqual(code, 422)
        self.assertEqual((d["ok"], d["field"], d["patterns"]), (False, "trigger", redaction.PATTERNS))
        self.assertIn("trigger", d["error"])
        self.assertNotIn(b"hunter22", raw)
        self.assertEqual(store.read_replies(self.dir), [])

    def test_field_labels_and_public_oauth_endpoints_are_stored_unchanged(self):
        texts = ("URL for Access Token:\nhttps://example.invalid/authz/api/oauth/token/",
                 "URL for Access Token: https://example.invalid/authz/api/oauth/token/",
                 "Token: pending", "Access Token: pending")
        for text in texts:
            code, _, d, _ = self.post({"id": "R1", "v": 2, "text": text})
            self.assertEqual(code, 200, d)
        self.assertEqual([r["text"] for r in store.read_replies(self.dir)], list(texts))

    def test_urls_paths_and_slugs_accepted(self):
        # Separator-dense runs are paths or slugs, not keys.
        for text in ("see https://github.com/NixOS/home-manager/pull/12345",
                     "branch feature/JIRA-1234-add-reply-endpoint",
                     "src/main/java/com/Example/App2ControllerTest.java",
                     "Fix-Issue-42-in-the-dashboard-server-now",
                     "see https://github.com/NixOS/nixpkgs/commit/0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c",
                     "https://github.com/NixOS/nixpkgs/blob/0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c/flake.nix"):
            self.assertEqual(self.post({"id": "R1", "v": 2, "text": text})[0], 200, text)
        self.assertEqual(len(store.read_replies(self.dir)), 6)

    def test_unlabelled_random_strings_are_accepted(self):
        # Length/character variety cannot distinguish credentials from build IDs.
        texts = ("Ab1" * 12,
                 "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                 "q8Xz3LmN0pRt7Vw2Yb5Kc9Hd4Jf6Gs1/Ae8Uo3Ti5Ly7",
                 "branch-name-for-the-feature-q8Xz3LmN0pRt7Vw2Yb5Kc9Hd4Jf6Gs1Ae8Uo3",
                 "Http2ServerConnectionHandlerTest", "code=exited", "code=1")
        for text in texts:
            self.assertEqual(self.post({"id": "R1", "v": 2, "text": text})[0], 200, text)
        self.assertEqual([r["text"] for r in store.read_replies(self.dir)], list(texts))

    def test_nix_lock_diff_is_preserved_without_bypassing_credential_checks(self):
        text = Path(__file__).with_name("fixtures").joinpath("nix-lock-update.txt").read_text()
        self.assertEqual(self.post({"id": "R1", "v": 2, "text": text})[0], 200)
        before = store.read_replies(self.dir)
        self.assertEqual(before[0]["text"], text)
        for credential in ("password=hunter22", "glpat-" + "a" * 24,
                           "Authorization: Bearer synthetic-value"):
            with self.subTest(credential=credential):
                code, _, result, _ = self.post({"id": "R1", "v": 2,
                                               "text": text + "\n" + credential})
                self.assertEqual(code, 422)
                self.assertNotIn(credential, json.dumps(result))
                self.assertEqual(store.read_replies(self.dir), before)

    def test_names_inside_paths_accepted(self):
        # Long class names in paths are ordinary diagnostic context.
        texts = ("src/main/java/com/example/OAuth2LoginAuthenticationFilter.java",
                 "src/main/java/com/example/Http2ServerConnectionHandler.java",
                 "s3://my-bucket/logs/2026/09/30/AppServer2LogRotationHandler.log")
        for text in texts:
            self.assertEqual(self.post({"id": "R1", "v": 2, "text": text})[0], 200, text)
        self.assertEqual([r["text"] for r in store.read_replies(self.dir)], list(texts))

    # --- overview ---

    def test_overviews_stop_counting_answered_cards_before_agent_ack(self):
        doc = {"needsYou": [dict(STATUS["needsYou"][0]),
                           {"id": "R4", "ask": "Choose?", "options": [{"label": "Later"}]},
                           {"id": "R5", "ask": "Feedback?", "attention": "optional",
                            "ifUnanswered": "Use default", "options": [{"label": "Default"}]}]}
        store.write_status(self.dir, doc)
        def counts(required, optional, irreversible):
            for url in ("/api/dashboards", "/api/dashboards?project=proj"):
                data = self.req("GET", url)[2]
                row = data["dashboards"][0]
                self.assertEqual((row["openCards"], row["optionalCards"], row["irreversibleOpen"]),
                                 (required, optional, irreversible))
                self.assertEqual(data["projects"][0]["openCards"], required)
        counts(2, 1, 1)
        self.assertEqual(self.post({"id": "R1", "v": 2, "text": "Please explain"})[0], 200)
        self.assertEqual(self.post({"id": "NOTE", "text": "A question"})[0], 200)
        counts(2, 1, 1)
        result = self.post({"id": "R1", "v": 2, "option": "Yes"})
        self.assertEqual(result[0], 200)
        first = result[2]["rid"]
        counts(1, 1, 0)
        self.assertEqual(store.read_acks(self.dir), [])
        self.assertEqual(self.req("GET", "/d/proj/main/state.json")[2]["status"], doc)
        store.append_ack(self.dir, {"rid": first, "state": "seen", "at": store.now_iso()})
        counts(1, 1, 0)
        self.assertEqual(self.post({"id": "R4", "v": 1, "option": "Later"})[0], 200)
        self.assertEqual(self.post({"id": "R5", "v": 1, "option": "Default"})[0], 200)
        counts(0, 0, 0)
        for st in ("needs-clarification", "rejected"):
            store.append_ack(self.dir, {"rid": first, "state": st, "at": store.now_iso()})
            counts(1, 0, 1)
        self.assertEqual(self.post({"id": "R1", "v": 2, "option": "No"})[0], 200)
        counts(0, 0, 0)
        doc["needsYou"][0]["v"] = 3
        store.write_status(self.dir, doc)
        counts(1, 0, 1)
        self.assertEqual(self.post({"id": "R1", "v": 2, "option": "Yes"})[0], 200)
        counts(1, 0, 1)

    def test_overview_summary_and_order(self):
        quiet = os.path.join(self.tmp.name, "repo2", ".dashboard", "quiet")
        os.makedirs(quiet)
        registry.register(self.root, "proj/quiet", "Quiet", quiet)
        store.write_status(quiet, {"updated": "2026-01-01T10:00:00+00:00",
                                   "tasks": [{"id": "T1", "status": "blocked"}]})
        rows = self.req("GET", "/api/dashboards")[2]["dashboards"]
        self.assertEqual([r["id"] for r in rows], ["proj/main", "proj/quiet"])
        self.assertEqual((rows[0]["openCards"], rows[0]["irreversibleOpen"]), (1, 1))
        self.assertTrue(rows[0]["stale"])
        self.assertTrue(rows[1]["blocked"])
        self.assertEqual(rows[1]["openCards"], 0)

    def test_non_loopback_host_refused(self):
        with self.assertRaises(ValueError):
            server.make_server("0.0.0.0", 0, self.root, config.DEFAULTS)

    # --- project information (#3) ---

    def add_project_info(self, status=None):
        folder = os.path.join(self.tmp.name, "state", "projects", "proj", "project-info")
        os.makedirs(folder)
        registry.register(self.root, "proj/project-info", "Project information", folder,
                          agent_role="orchestrator", goal="Keep the operator guide current")
        if status is not None:
            store.write_status(folder, status)
        return folder

    def overview(self, path="/api/dashboards?project=proj"):
        code, _, data, raw = self.req("GET", path)
        self.assertEqual(code, 200)
        return data, raw

    def test_project_overview_carries_server_produced_project_info(self):
        self.add_project_info(GUIDE)
        data, _ = self.overview()
        info = data["projectInfo"]
        self.assertEqual(set(info), {"dashboardId", "role", "goal", "updated", "handover", "cards", "coverage",
                                     "delivery", "unacked", "permission"})
        self.assertEqual((info["dashboardId"], info["role"], info["goal"]),
                         ("proj/project-info", "orchestrator", "Keep the operator guide current"))
        self.assertEqual(info["cards"], GUIDE["projectInfo"]["cards"])
        self.assertEqual(info["handover"], GUIDE["projectInfo"]["handover"])
        self.assertEqual(info["coverage"], state.project_info_coverage(GUIDE["projectInfo"]))
        self.assertEqual(info["coverage"]["health-check"]["curl -sS http://127.0.0.1:8080/healthz"],
                         {"state": "verified", "reason": None})
        self.assertEqual((info["delivery"], info["unacked"], info["permission"]), (None, 0, "write"))
        self.assertEqual([r["id"] for r in data["dashboards"]], ["proj/main"])
        self.assertEqual(data["archives"], [])
        self.assertEqual(data["projects"][0]["dashboardCount"], 1)
        # The global overview lists work only and never carries the guide.
        data, _ = self.overview("/api/dashboards")
        self.assertNotIn("projectInfo", data)
        self.assertEqual([r["id"] for r in data["dashboards"]], ["proj/main"])
        self.assertEqual(data["projects"][0]["dashboardCount"], 1)
        # The reserved dashboard's own page gets the same object; the raw section
        # is removed from status so only validated data reaches a browser.
        doc = self.req("GET", "/d/proj/project-info/state.json")[2]
        self.assertEqual(doc["projectInfo"], info)
        self.assertNotIn("projectInfo", doc["status"])
        self.assertEqual(doc["status"]["title"], GUIDE["title"])
        self.assertNotIn("projectInfo", self.req("GET", "/d/proj/main/state.json")[2])

    def test_project_info_outlives_every_work_dashboard(self):
        self.add_project_info(GUIDE)
        registry.archive(self.root, "proj/main")
        self.assertEqual(self.req("GET", "/p/proj/")[0], 200)
        data, _ = self.overview()
        self.assertEqual(data["dashboards"], [])
        self.assertEqual(data["projectInfo"]["cards"], GUIDE["projectInfo"]["cards"])
        self.assertEqual(data["projects"], [{"id": "proj", "title": "proj", "owningUser": None, "dashboardCount": 0,
                                             "archiveCount": 0, "openCards": 0, "conflictCount": 0,
                                             "awaitingOwner": 0, "awaitingAgent": 0}])
        self.assertEqual([p["id"] for p in self.overview("/api/dashboards")[0]["projects"]], ["proj"])

    def test_enabled_but_unpublished_project_info_has_null_cards(self):
        folder = self.add_project_info()
        for status in (None, {"title": "Guide", "tasks": [], "updated": "2026-10-20T14:00:00+02:00"}):
            if status is not None:
                store.write_status(folder, status)
            with self.subTest(status=status):
                info = self.overview()[0]["projectInfo"]
                self.assertIsNone(info["cards"])
                self.assertIsNone(info["handover"])
                self.assertEqual(info["coverage"], {})
                self.assertEqual(info["role"], "orchestrator")
                self.assertNotIn("error", info)
        self.assertEqual(info["updated"], "2026-10-20T14:00:00+02:00")
        # A deleted status.json is unpublished again, not the cached last copy.
        store.write_status(folder, GUIDE)
        self.assertTrue(self.overview()[0]["projectInfo"]["cards"])
        os.unlink(os.path.join(folder, store.STATUS))
        self.assertIsNone(self.overview()[0]["projectInfo"]["cards"])

    def test_invalid_or_unreadable_stored_section_yields_error_and_no_raw_data(self):
        folder = self.add_project_info()
        bad = {"projectInfo": {"cards": [{"id": "x", "title": "Rawtitlemarker", "summary": "password=synthetic-not-real"}],
                               "rogue": "rawroguemarker"}}
        # Written by hand, as the CLI would refuse it.
        with open(os.path.join(folder, store.STATUS), "w") as f:
            json.dump(bad, f)
        data, raw = self.overview()
        info = data["projectInfo"]
        self.assertEqual(set(info), {"dashboardId", "role", "goal", "error"})
        self.assertEqual(info["role"], "orchestrator")
        self.assertIn("$.projectInfo", info["error"])
        for marker in (b"synthetic-not-real", b"rawroguemarker", b"Rawtitlemarker"):
            self.assertNotIn(marker, raw)
        # The reserved dashboard's own page gets the same treatment: the raw
        # section never leaves the service, only the re-validated object does.
        code, _, doc, raw = self.req("GET", "/d/proj/project-info/state.json")
        self.assertEqual(code, 200)
        self.assertNotIn("projectInfo", doc["status"])
        self.assertIn("error", doc["projectInfo"])
        for marker in (b"synthetic-not-real", b"rawroguemarker", b"Rawtitlemarker"):
            self.assertNotIn(marker, raw)
        with open(os.path.join(folder, store.STATUS), "w") as f:
            f.write("{broken")
        info = self.overview()[0]["projectInfo"]
        self.assertIn("unreadable", info["error"])
        self.assertNotIn("cards", info)
        with open(os.path.join(folder, store.STATUS), "w") as f:
            json.dump([1], f)
        self.assertIn("error", self.overview()[0]["projectInfo"])
        # Errors elsewhere in the document do not suppress a valid section.
        store.write_status(folder, dict(GUIDE, tasks="not a list"))
        self.assertEqual(self.overview()[0]["projectInfo"]["cards"], GUIDE["projectInfo"]["cards"])

    def test_project_info_on_other_dashboards_is_ignored_and_hidden_guides_vanish(self):
        store.write_status(self.dir, dict(STATUS, projectInfo=GUIDE["projectInfo"]))
        data, raw = self.overview()
        self.assertNotIn("projectInfo", data)
        folder = self.add_project_info(GUIDE)
        self.assertIn("projectInfo", self.overview()[0])
        shutil.rmtree(folder)
        data, _ = self.overview()
        self.assertNotIn("projectInfo", data)
        self.assertEqual(data["hidden"], 1)
        self.assertEqual(self.req("GET", "/d/proj/project-info/state.json")[0], 404)

    def test_requests_reach_the_responsible_agent_as_contextual_notes(self):
        folder = self.add_project_info(GUIDE)
        card = GUIDE["projectInfo"]["cards"][2]
        ref = {"section": "projectInfo", "id": card["id"], "label": card["title"]}
        headers = {"Origin": self.origin, "Content-Type": "application/json"}
        code, _, result, _ = self.req("POST", "/d/proj/project-info/reply",
                                      {"id": "NOTE", "v": 0, "text": "Is staging up right now?", "context": ref},
                                      headers)
        self.assertEqual(code, 200, result)
        doc = self.req("GET", "/d/proj/project-info/state.json")[2]
        self.assertEqual(doc["view"]["replies"][0]["contextState"], "current")
        self.assertEqual(doc["projectInfo"]["unacked"], 1)
        self.assertEqual(self.overview()[0]["projectInfo"]["unacked"], 1)
        entry = registry.get(self.root, "proj/project-info")
        with mock.patch.object(registry, "default_root", return_value=self.root):
            delivery.Watcher(entry, "claude", None).update()
            self.assertEqual(self.overview()[0]["projectInfo"]["delivery"], {"state": "listening", "reason": ""})
        registry.archive(self.root, "proj/project-info")
        code, _, _, _ = self.req("POST", "/d/proj/project-info/reply", {"id": "NOTE", "text": "again", "context": ref},
                                 headers)
        self.assertEqual(code, 404)
        self.assertNotIn("projectInfo", self.overview()[0])
        self.assertEqual(len(store.read_replies(folder)), 1)


# #18: legacy log lines written before the service checked these fields. All
# values are synthetic. MASKED_LEAKS must never reach state.json; KEPT stay as
# stored because the decision masks only text, revisitWhen and attachment names.
OLD = "2026-01-01T00:00:00+00:00"
SECRET_TEXT = "Ship it after this:\n```sh\nexport password=synthetic-text-not-real\n```"
MASKED_TEXT = "Ship it after this:\n```sh\nexport [REDACTED]\n```"
SECRET_BIN = "password=bin-not-real.txt"
SECRET_PNG = "token=png-not-real.png"
LEGACY_CONTEXT = {"section": "tasks", "id": "T1", "label": "password=label-not-real"}
MASKED_LEAKS = ("synthetic-text-not-real", "bin-not-real", "png-not-real", "trigger-not-real", "list-not-real",
                "key-not-real", "ruling-not-real")
KEPT = ("option-not-real", "label-not-real", "author-not-real", "ack-not-real", "record-not-real")
# A published label that matches a pattern: the option must stay as stored.
SECRET_OPTION = "token=option-not-real"
LEGACY_STATUS = {"title": "Legacy", "tasks": [{"id": "T1", "title": LEGACY_CONTEXT["label"]}], "needsYou": [
    {"id": "R1", "ask": "Ship?", "v": 2, "options": [{"label": SECRET_OPTION}, {"label": "No"}]},
    {"id": "C1", "v": 1, "ask": "Which instruction wins?", "type": "ruling", "attention": "required",
     "conflict": {"replyIds": ["r-0002", "r-0003"]}},
]}


def seed_legacy_replies(folder):
    """Write LEGACY_STATUS and legacy reply, attachment and ack records, bypassing the HTTP checks."""
    import base64
    from agent_dashboard import attachments
    from tests.test_artifact_workflow import PNG
    store.write_status(folder, LEGACY_STATUS)
    files = attachments.write(folder, "r-0001", attachments.decode([
        {"name": SECRET_BIN, "data": base64.b64encode(b"legacy bytes\n").decode()},
        {"name": SECRET_PNG, "data": base64.b64encode(PNG).decode()}]))
    replies = [
        {"rid": "r-0001", "id": "R1", "v": 2, "option": SECRET_OPTION, "text": SECRET_TEXT, "at": OLD,
         "staleVersion": False, "author": "token=author-not-real", "attachments": files},
        {"rid": "r-0002", "id": "NOTE", "v": 0, "context": LEGACY_CONTEXT, "text": "Is this still blocked?",
         "at": OLD, "staleVersion": False, "author": None},
        {"rid": "r-0003", "id": "NOTE", "v": 0, "text": "Status?", "at": OLD, "staleVersion": False, "author": None},
        {"rid": "r-0004", "id": "NOTE", "v": 0, "text": "Later", "revisitWhen": "when password=trigger-not-real expires",
         "at": OLD, "staleVersion": False, "author": None},
        # Hand-written, not a string: each string inside, dict keys included, is masked; the shape stays.
        {"rid": "r-0005", "id": "NOTE", "v": 0,
         "text": ["legacy", "password=list-not-real", {"password=key-not-real": "seen"}], "at": OLD,
         "staleVersion": False, "author": None},
        {"rid": "r-0006", "id": "C1", "v": 1, "text": "Rule: rotate token=ruling-not-real first", "at": OLD,
         "staleVersion": False, "author": None},
    ]
    for reply in replies:
        store.append_reply(folder, reply)
    store.append_ack(folder, {"rid": "r-0001", "state": "seen", "note": "Got password=ack-not-real",
                              "record": "token=record-not-real", "at": OLD})
    return replies


def file_digests(folder):
    """sha256 of every file under folder, by relative path."""
    import hashlib
    out = {}
    for base, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(base, name)
            with open(path, "rb") as f:
                out[os.path.relpath(path, folder)] = hashlib.sha256(f.read()).hexdigest()
    return out


class OutputMaskingTest(unittest.TestCase):
    """#18: state.json masks legacy reply text, revisitWhen and attachment names on a copy."""
    setUp, tearDown, req, post = ServerTest.setUp, ServerTest.tearDown, ServerTest.req, ServerTest.post

    def state(self):
        code, _, d, raw = self.req("GET", "/d/proj/main/state.json")
        self.assertEqual(code, 200)
        return d, raw

    def raw_view(self):
        view = state.derive(store.read_status(self.dir), store.read_replies(self.dir), store.read_acks(self.dir),
                            noack_minutes=15)
        return json.loads(json.dumps(view))

    def test_state_json_masks_only_the_chosen_fields_on_a_copy(self):
        seed_legacy_replies(self.dir)
        before = file_digests(self.dir)
        d, raw = self.state()
        for leak in MASKED_LEAKS:
            self.assertNotIn(leak.encode(), raw)
        for kept in KEPT:
            self.assertIn(kept.encode(), raw)
        expected = self.raw_view()
        shown = {r["rid"]: r for r in d["view"]["replies"]}
        self.assertEqual(list(shown), [r["rid"] for r in expected["replies"]])
        masked_fields = {"r-0001": {"text", "attachments"}, "r-0004": {"revisitWhen"}, "r-0005": {"text"},
                         "r-0006": {"text"}}
        for r in expected["replies"]:
            item = shown[r["rid"]]
            with self.subTest(rid=r["rid"]):
                # One new key, every other key as derive produced it from the raw files.
                self.assertEqual(set(item), set(r) | {"redacted"})
                self.assertIs(item["redacted"], r["rid"] in masked_fields)
                for key in set(r) - masked_fields.get(r["rid"], set()):
                    self.assertEqual(item[key], r[key], key)
        r1 = shown["r-0001"]
        self.assertEqual(r1["text"], MASKED_TEXT)
        self.assertEqual(r1["text"], redaction.mask(SECRET_TEXT))
        self.assertEqual([a["name"] for a in r1["attachments"]], ["[REDACTED]", "[REDACTED]"])
        for shown_file, stored in zip(r1["attachments"], expected["replies"][0]["attachments"]):
            self.assertEqual(dict(shown_file, name=stored["name"]), stored)
        self.assertEqual((r1["option"], r1["author"]), (SECRET_OPTION, "token=author-not-real"))
        self.assertEqual(r1["acks"][0]["note"], "Got password=ack-not-real")
        self.assertEqual(r1["latestAck"]["record"], "token=record-not-real")
        self.assertEqual((shown["r-0002"]["context"], shown["r-0002"]["contextState"]), (LEGACY_CONTEXT, "current"))
        self.assertEqual(shown["r-0004"]["revisitWhen"], "when [REDACTED] expires")
        self.assertEqual(shown["r-0005"]["text"], ["legacy", "[REDACTED]", {"[REDACTED]": "seen"}])
        self.assertEqual(shown["r-0006"]["text"], "Rule: rotate [REDACTED] first")
        self.assertEqual(shown["r-0006"]["conflict"], {"replyIds": ["r-0002", "r-0003"], "owningUser": None})
        # pending, unacked, attention and conflicts come from the raw values.
        self.assertEqual({k: v for k, v in d["view"].items() if k != "replies"},
                         {k: v for k, v in expected.items() if k != "replies"})
        self.assertEqual(d["view"]["cards"]["R1"]["awaitingAgent"], True)
        self.assertEqual(d["view"]["cards"]["C1"]["conflict"]["ownerReplyIds"], ["r-0006"])
        self.assertEqual(d["view"]["pending"], [r["rid"] for r in expected["replies"]])
        # Repeatable, and nothing raw was replaced: cache, logs and files.
        again, _ = self.state()
        self.assertEqual(again["view"], d["view"])
        cached = self.srv.app.cache["proj/main"]
        self.assertEqual(cached["replies"], store.read_replies(self.dir))
        self.assertEqual(cached["replies"][0]["text"], SECRET_TEXT)
        self.assertEqual([a["name"] for a in cached["replies"][0]["attachments"]], [SECRET_BIN, SECRET_PNG])
        self.assertNotIn("redacted", cached["replies"][0])
        self.assertEqual(file_digests(self.dir), before)
        # The overview skips masking (present=False) but its counts are unchanged,
        # and state.json still masks afterwards.
        code, _, overview, raw_overview = self.req("GET", "/api/dashboards")
        self.assertEqual(code, 200)
        row = next(r for r in overview["dashboards"] if r["id"] == "proj/main")
        self.assertEqual((row["unacked"], row["conflictCount"], row["awaitingAgent"]),
                         (len(expected["unacked"]), 1, 1))
        for leak in MASKED_LEAKS:
            self.assertNotIn(leak.encode(), raw_overview)
        self.assertEqual(self.state()[0]["view"], d["view"])

    def test_clean_replies_keep_their_shape_apart_from_redacted_false(self):
        self.assertEqual(self.post({"id": "NOTE", "text": "Hello"})[0], 200)
        d, _ = self.state()
        expected = self.raw_view()["replies"]
        self.assertEqual(d["view"]["replies"], [dict(r, redacted=False) for r in expected])

    def test_cache_fallback_after_a_log_failure_serves_masked_copies(self):
        seed_legacy_replies(self.dir)
        first, _ = self.state()
        with open(os.path.join(self.dir, store.REPLIES), "a") as f:
            f.write("{broken\n")
        d, raw = self.state()
        self.assertEqual(d["logRead"], "failed")
        self.assertEqual(d["view"]["replies"], first["view"]["replies"])
        for leak in MASKED_LEAKS:
            self.assertNotIn(leak.encode(), raw)
        self.assertEqual(self.srv.app.cache["proj/main"]["replies"][0]["text"], SECRET_TEXT)

    def test_follow_up_on_a_legacy_secret_context_keeps_the_documented_422(self):
        # The page sends the context it got from state.json, unmasked, so the
        # follow-up is refused as before (422), never a 409 for a changed context.
        seed_legacy_replies(self.dir)
        before = file_digests(self.dir)
        note = next(r for r in self.state()[0]["view"]["replies"] if r["rid"] == "r-0002")
        self.assertEqual(note["context"], LEGACY_CONTEXT)
        code, _, d, _ = self.post({"id": "NOTE", "text": "Any news?", "context": note["context"],
                                   "inReplyTo": "r-0002"})
        self.assertEqual((code, d["field"]), (422, "context"))
        self.assertEqual(file_digests(self.dir), before)


class MultiuserServerTest(unittest.TestCase):
    setUp = ServerTest.setUp
    tearDown = ServerTest.tearDown
    req = ServerTest.req
    post = ServerTest.post

    def configure(self):
        path = os.path.join(self.tmp.name, "multiuser.toml")
        with open(path, "w") as f:
            f.write('''[access]
multiuser = true
[projects.proj]
title = "Shared project"
owning_user = "owner"
[projects.secret]
owning_user = "owner"
[access.users.owner]
default = "write"
[access.users.collaborator]
projects = { proj = "write" }
dashboards = { "proj/main" = "write" }
[access.users.reader]
projects = { proj = "read" }
[access.users.exception]
dashboards = { "secret/one" = "read" }
''')
        self.srv.app.cfg = config.load(path)

    def add(self, dash_id, title="Private title"):
        folder = os.path.join(self.tmp.name, dash_id)
        os.makedirs(folder)
        registry.register(self.root, dash_id, title, folder,
                          agent_role="orchestrator", goal="A synthetic goal")
        store.write_status(folder, STATUS)
        return folder

    def get_as(self, path, user):
        return self.req("GET", path, headers={"X-Dashboard-User": user})

    def test_identity_required_for_pages_assets_apis_and_posts(self):
        self.configure()
        for path in ("/", "/static/app.css", "/api/dashboards", "/p/proj/",
                     "/d/proj/main", "/d/proj/main/state.json", "/unknown"):
            for user, expected in ((None, 401), ("", 401), ("unknown", 403)):
                self.assertEqual(self.get_as(path, user)[0], expected, (path, user))
        for user, expected in ((None, 401), ("unknown", 403)):
            self.assertEqual(self.post({"id": "NOTE", "text": "hi"},
                                      {"X-Dashboard-User": user})[0], expected)
        self.assertEqual(self.get_as("/", "reader")[0], 200)
        self.assertEqual(self.req("GET", "/", headers={"Host": "evil", "X-Dashboard-User": "owner"})[0], 421)

    def test_discovery_project_routes_and_dashboard_override(self):
        self.configure()
        self.add("secret/one")
        self.add("unconfigured/one")
        data = self.get_as("/api/dashboards", "collaborator")[2]
        self.assertEqual([r["id"] for r in data["dashboards"]], ["proj/main"])
        self.assertEqual(data["viewer"], {"user": "collaborator", "multiuser": True})
        self.assertEqual(data["projects"], [{"id": "proj", "title": "Shared project",
                         "owningUser": "owner", "dashboardCount": 1, "archiveCount": 0, "openCards": 1,
                         "conflictCount": 0, "awaitingOwner": 0, "awaitingAgent": 0}])
        for path in ("/api/dashboards?project=secret", "/api/dashboards?project=missing",
                     "/api/dashboards?project=", "/api/dashboards?project=proj&project=secret",
                     "/p/secret", "/p/secret/", "/p/missing/"):
            self.assertEqual(self.get_as(path, "collaborator")[0], 404, path)
        self.assertEqual(self.get_as("/p/proj", "collaborator")[1].getheader("Location"), "/p/proj/")
        self.assertEqual(self.get_as("/p/proj/", "collaborator")[0], 200)
        self.assertEqual(self.get_as("/api/dashboards?project=proj", "reader")[2]["dashboards"][0]["permission"], "read")
        self.assertEqual([p["id"] for p in self.get_as("/api/dashboards", "exception")[2]["projects"]], ["secret"])
        self.assertEqual(self.get_as("/p/secret/", "exception")[0], 200)
        self.assertEqual(self.get_as("/d/unconfigured/one/state.json", "owner")[0], 404)

    def test_no_reads_counts_or_diagnostics_from_denied_dashboards(self):
        self.configure()
        folder = self.add("secret/one")
        shutil.rmtree(folder)
        visible_missing = self.add("proj/missing")
        shutil.rmtree(visible_missing)
        with open(registry.entry_path(self.root, "secret/broken"), "w") as f:
            f.write("{broken private diagnostics")
        original = self.srv.app.snapshot
        with mock.patch.object(self.srv.app, "snapshot", wraps=original) as snapshot:
            with self.assertLogs("agent_dashboard.server", level="WARNING"):
                data = self.get_as("/api/dashboards", "collaborator")[2]
        self.assertEqual([call.args[0]["id"] for call in snapshot.call_args_list], ["proj/main"])
        self.assertEqual(data["hidden"], 1)
        self.assertEqual(data["problems"], [])
        self.assertNotIn("secret", json.dumps(data))

    def test_unconfigured_projects_explained_to_unrestricted_global_writer(self):
        self.configure()
        self.add("unconfigured/one")
        self.add("unconfigured/two")
        self.add("waiting/one")
        original = self.srv.app.snapshot
        with mock.patch.object(self.srv.app, "snapshot", wraps=original) as snapshot:
            data = self.get_as("/api/dashboards", "owner")[2]
        self.assertEqual([call.args[0]["id"] for call in snapshot.call_args_list], ["proj/main"])
        self.assertEqual(len(data["problems"]), 2)
        self.assertIn("2 registered dashboard(s) hidden: project unconfigured", data["problems"][0])
        self.assertIn("projects.unconfigured.owning_user", data["problems"][0])
        self.assertIn("1 registered dashboard(s) hidden: project waiting", data["problems"][1])
        self.assertEqual(data["hidden"], 0)  # The existing count still means missing folders.
        for path in ("/d/unconfigured/one/state.json", "/p/unconfigured/",
                     "/api/dashboards?project=unconfigured"):
            self.assertEqual(self.get_as(path, "owner")[0], 404)
        self.assertEqual(self.get_as("/api/dashboards?project=proj", "owner")[2]["problems"], [])
        # #46 caps a non-owner global writer's writes to read, but not this view of configuration names.
        self.srv.app.cfg["access"]["users"]["global-writer"] = {"default": "write"}
        data = self.get_as("/api/dashboards", "global-writer")[2]
        self.assertEqual(len(data["problems"]), 2)
        self.assertIn("project unconfigured", data["problems"][0])
        self.assertEqual(data["dashboards"][0]["permission"], "read")
        self.assertEqual(self.post({"id": "NOTE", "text": "capped"}, {"X-Dashboard-User": "global-writer"})[0], 403)

    def test_unconfigured_project_names_and_counts_stay_private_for_restricted_viewers(self):
        self.configure()
        self.add("unconfigured/one")
        self.add("unconfigured/two")
        users = self.srv.app.cfg["access"]["users"]
        users.update({"global-reader": {"default": "read"},
                      "limited-project": {"default": "write", "projects": {"secret": "none"}},
                      "limited-dashboard": {"default": "write", "dashboards": {"proj/main": "read"}}})
        for user in ("collaborator", "reader", "exception", "global-reader", "limited-project", "limited-dashboard"):
            with self.subTest(user=user):
                data = self.get_as("/api/dashboards", user)[2]
                self.assertEqual(data["problems"], [])
                self.assertEqual(data["hidden"], 0)
                self.assertNotIn("unconfigured", json.dumps(data))
        for user, explained in (("limited-project", ("read", "capped")), ("limited-dashboard", ("read", "dashboard"))):
            self.assertEqual(access.explain(self.srv.app.cfg, user, "proj/main"), explained)

    def test_direct_routes_panels_and_write_roles(self):
        self.configure()
        self.add("secret/one")
        os.makedirs(os.path.join(self.project, "panels"))
        with open(os.path.join(self.project, "panels", "deploy.js"), "w") as f:
            f.write("Dashboard.panel('deploy', function () {});")
        for suffix in ("", "/", "/state.json", "/panels/deploy.js"):
            self.assertEqual(self.get_as("/d/secret/one" + suffix, "collaborator")[0], 404)
            self.assertIn(self.get_as("/d/proj/main" + suffix, "reader")[0], (200, 308))
        body = {"id": "NOTE", "text": "forged identity", "author": "owner"}
        self.assertEqual(self.post(body, {"X-Dashboard-User": "reader"})[0], 403)
        denied = self.req("POST", "/d/secret/one/reply", body,
                          {"X-Dashboard-User": "collaborator", "Origin": self.origin,
                           "Content-Type": "application/json"})
        self.assertEqual(denied[0], 404)
        response = self.post(body, {"X-Dashboard-User": "collaborator"})
        self.assertEqual((response[0], response[2]["author"]), (200, "collaborator"))
        self.assertEqual(store.read_replies(self.dir)[0]["author"], "collaborator")
        self.assertEqual(self.get_as("/d/proj/main/state.json", "reader")[2]["view"]["replies"][0]["author"], "collaborator")
        for headers, expected in (({"Origin": "http://evil"}, 403),
                                  ({"Content-Type": "text/plain"}, 415),
                                  ({"Sec-Fetch-Site": "cross-site"}, 403)):
            self.assertEqual(self.post(body, dict(headers, **{"X-Dashboard-User": "collaborator"}))[0], expected)
        self.assertEqual(len(store.read_replies(self.dir)), 1)

    def test_cached_snapshots_are_independent_of_viewer_and_revocation(self):
        self.configure()
        owner = self.get_as("/d/proj/main/state.json", "owner")[2]
        with open(os.path.join(self.dir, store.STATUS), "w") as f:
            f.write("{")
        reader = self.get_as("/d/proj/main/state.json", "reader")[2]
        self.assertEqual(reader["status"], owner["status"])
        self.assertEqual(reader["viewer"], {"user": "reader", "permission": "read", "canResolveConflicts": False})
        self.assertEqual({k: v for k, v in owner["viewer"].items() if k != "access"},
                         {"user": "owner", "permission": "write", "canResolveConflicts": True})
        self.assertNotIn("viewer", self.srv.app.cache["proj/main"])
        self.srv.app.cfg["access"]["users"]["reader"]["projects"]["proj"] = "none"
        with mock.patch.object(self.srv.app, "snapshot", side_effect=AssertionError("denied read")):
            self.assertEqual(self.get_as("/d/proj/main/state.json", "reader")[0], 404)
            self.assertEqual(self.get_as("/api/dashboards", "reader")[2]["dashboards"], [])

    def test_conflict_counts_owner_only_ruling_and_followthrough(self):
        self.configure()
        for user in ("owner", "collaborator"):
            self.assertEqual(self.post({"id": "NOTE", "text": "discuss"}, {"X-Dashboard-User": user})[0], 200)
        ruling = {"id": "RULE", "v": 1, "type": "ruling", "ask": "Decide?", "freeText": True,
                  "conflict": {"replyIds": ["r-0001", "r-0002"]}}
        store.write_status(self.dir, {"needsYou": [ruling]})
        def counts(expected):
            data = self.get_as("/api/dashboards?project=proj", "reader")[2]
            for row in (data["dashboards"][0], data["projects"][0]):
                self.assertEqual(tuple(row[k] for k in ("openCards", "conflictCount", "awaitingOwner", "awaitingAgent")), expected)
        counts((1, 1, 1, 0))
        body = {"id": "RULE", "v": 1, "text": "Proceed"}
        self.assertEqual(self.post(body, {"X-Dashboard-User": "collaborator"})[0], 403)
        self.assertEqual(self.post(dict(body, v=2), {"X-Dashboard-User": "owner"})[0], 409)
        self.assertEqual(self.post(body, {"X-Dashboard-User": "owner"})[0], 200)
        counts((1, 1, 0, 1))
        store.write_status(self.dir, {"needsYou": [dict(ruling, status="answered", answer="Proceeded")]})
        counts((0, 0, 0, 0))

    def test_conflict_attention_only_accepts_current_owners_concrete_choice(self):
        self.configure()
        for user in ("owner", "collaborator"):
            self.assertEqual(self.post({"id": "NOTE", "text": "discuss"}, {"X-Dashboard-User": user})[0], 200)
        ruling = {"id": "RULE", "v": 1, "type": "ruling", "ask": "Decide?",
                  "options": [{"label": "Proceed"}], "conflict": {"replyIds": ["r-0001", "r-0002"]}}
        store.write_status(self.dir, {"needsYou": [ruling]})
        def count():
            return self.get_as("/api/dashboards", "reader")[2]["dashboards"][0]["openCards"]
        body = {"id": "RULE", "v": 1, "option": "Proceed"}
        self.assertEqual(self.post(body, {"X-Dashboard-User": "collaborator"})[0], 403)
        self.assertEqual(count(), 1)
        self.assertEqual(self.post(body, {"X-Dashboard-User": "owner"})[0], 200)
        self.assertEqual(count(), 0)
        # Reconfiguring ownership must not treat the former owner's answer as a ruling.
        self.srv.app.cfg["projects"]["proj"]["owning_user"] = "collaborator"
        self.assertEqual(count(), 1)

    def test_local_additive_contracts(self):
        data = self.req("GET", "/api/dashboards")[2]
        self.assertEqual(data["viewer"], {"user": None, "multiuser": False})
        self.assertEqual(data["dashboards"][0]["permission"], "write")
        self.assertIsNone(data["dashboards"][0]["agentRole"])
        self.assertIsNone(data["dashboards"][0]["goal"])
        self.assertEqual(self.req("GET", "/p/proj/")[0], 200)
        self.assertEqual(self.post({"id": "NOTE", "text": "local"})[2]["author"], None)

    def test_project_info_follows_the_reserved_dashboards_own_permission(self):
        path = os.path.join(self.tmp.name, "guide.toml")
        with open(path, "w") as f:
            f.write('''[access]
multiuser = true
[projects.proj]
owning_user = "owner"
[access.users.owner]
default = "write"
[access.users.reader]
projects = { proj = "read" }
[access.users.noguide]
projects = { proj = "write" }
dashboards = { "proj/project-info" = "none" }
[access.users.guideonly]
dashboards = { "proj/project-info" = "read" }
''')
        self.srv.app.cfg = config.load(path)
        ServerTest.add_project_info(self, GUIDE)
        info = self.get_as("/api/dashboards?project=proj", "owner")[2]["projectInfo"]
        self.assertEqual((info["permission"], info["cards"]), ("write", GUIDE["projectInfo"]["cards"]))
        self.assertEqual(self.get_as("/api/dashboards?project=proj", "reader")[2]["projectInfo"]["permission"], "read")
        code, _, data, raw = self.get_as("/api/dashboards?project=proj", "noguide")
        self.assertEqual(code, 200)
        self.assertNotIn("projectInfo", data)
        self.assertNotIn(b"project-info", raw)
        self.assertEqual([r["id"] for r in data["dashboards"]], ["proj/main"])
        self.assertEqual(data["dashboards"][0]["permission"], "read")  # Project write is capped (#46).
        self.assertEqual(data["hidden"], 0)
        self.assertEqual(self.get_as("/d/proj/project-info/state.json", "noguide")[0], 404)
        # Read access to the guide alone is enough to reach the project page.
        self.assertEqual(self.get_as("/p/proj/", "guideonly")[0], 200)
        data = self.get_as("/api/dashboards?project=proj", "guideonly")[2]
        self.assertEqual(data["dashboards"], [])
        self.assertEqual(data["projectInfo"]["permission"], "read")
        self.assertEqual(data["projects"][0]["dashboardCount"], 0)
        ref = {"section": "projectInfo", "id": GUIDE["projectInfo"]["cards"][0]["id"],
               "label": GUIDE["projectInfo"]["cards"][0]["title"]}
        headers = {"Origin": self.origin, "Content-Type": "application/json"}
        for user, expected in (("guideonly", 403), ("reader", 403), ("noguide", 404), ("owner", 200)):
            body = {"id": "NOTE", "text": "Question about the guide", "context": ref}
            code = self.req("POST", "/d/proj/project-info/reply", body, dict(headers, **{"X-Dashboard-User": user}))[0]
            self.assertEqual(code, expected, user)

    SHARING = '''[access]
multiuser = true
[projects.proj]
owning_user = "owner"
[projects.other]
owning_user = "other-owner"
[access.users.owner]
default = "write"
[access.users.other-owner]
default = "read"
projects = { other = "write" }
[access.users.collaborator]
projects = { proj = "write" }
dashboards = { "proj/main" = "write" }
[access.users.reader]
projects = { proj = "read" }
[access.users.global-writer]
default = "write"
[access.users.blocked]
default = "read"
dashboards = { "proj/main" = "none" }
[access.users.unlisted-synthetic]
'''

    def configure_sharing(self):
        path = os.path.join(self.tmp.name, "sharing.toml")
        with open(path, "w") as f:
            f.write(self.SHARING)
        self.srv.app.cfg = config.load(path)
        return path

    def test_owner_sees_every_user_as_explained_by_the_loaded_configuration(self):
        path = self.configure_sharing()
        loaded = self.srv.app.cfg
        # The file changes after startup; the service must keep answering from what it loaded.
        with open(path, "w") as f:
            f.write(self.SHARING.replace('projects = { proj = "read" }', 'dashboards = { "proj/main" = "write" }'))
        with mock.patch.object(config, "load", side_effect=AssertionError("live config read")):
            listed = self.get_as("/d/proj/main/state.json", "owner")[2]["viewer"]["access"]
        self.assertEqual(listed, [{"user": u, "permission": access.explain(loaded, u, "proj/main")[0],
                                   "source": access.explain(loaded, u, "proj/main")[1]}
                                  for u in sorted(loaded["access"]["users"])])
        self.assertEqual({row["user"]: (row["permission"], row["source"]) for row in listed}, {
            "blocked": ("none", "dashboard"), "collaborator": ("write", "dashboard"),
            "global-writer": ("read", "capped"), "other-owner": ("read", "default"),
            "owner": ("write", "default"), "reader": ("read", "project"),
            "unlisted-synthetic": ("none", "default")})
        # A dashboard without an exact rule for the collaborator: project write is capped.
        self.add("proj/second")
        listed = self.get_as("/d/proj/second/state.json", "owner")[2]["viewer"]["access"]
        self.assertIn({"user": "collaborator", "permission": "read", "source": "capped"}, listed)

    def test_access_list_reaches_no_one_but_the_project_owner(self):
        self.configure_sharing()
        self.add("other/one")
        ServerTest.add_project_info(self, GUIDE)
        paths = ("/d/proj/main/state.json", "/d/proj/project-info/state.json",
                 "/api/dashboards", "/api/dashboards?project=proj")
        for user in ("collaborator", "reader", "global-writer", "other-owner"):
            for path in paths:
                with self.subTest(user=user, path=path):
                    code, _, data, raw = self.get_as(path, user)
                    self.assertEqual(code, 200)
                    self.assertNotIn("access", data["viewer"])
                    self.assertNotIn(b"unlisted-synthetic", raw)
                    self.assertNotIn(b'"access"', raw)
        # The owner of another project gets the list only for their own project.
        self.assertNotIn("access", self.get_as("/d/proj/main/state.json", "other-owner")[2]["viewer"])
        self.assertTrue(self.get_as("/d/other/one/state.json", "other-owner")[2]["viewer"]["access"])
        # Even the owner's overview and reply responses carry no list.
        for path in ("/api/dashboards", "/api/dashboards?project=proj"):
            self.assertNotIn(b"unlisted-synthetic", self.get_as(path, "owner")[3])
        self.assertNotIn(b"unlisted-synthetic", self.post({"id": "NOTE", "text": "hi"}, {"X-Dashboard-User": "owner"})[3])
        self.assertTrue(self.get_as("/d/proj/project-info/state.json", "owner")[2]["viewer"]["access"])

    def test_single_user_viewers_get_no_access_list(self):
        path = os.path.join(self.tmp.name, "local.toml")
        with open(path, "w") as f:
            f.write(self.SHARING.replace("multiuser = true", "multiuser = false"))
        self.srv.app.cfg = config.load(path)
        for user in (None, "owner"):
            code, _, data, raw = self.get_as("/d/proj/main/state.json", user)
            self.assertEqual(code, 200)
            self.assertNotIn("access", data["viewer"])
            self.assertNotIn(b"unlisted-synthetic", raw)


SYNTHETIC_INTERVIEW = {"title": "Synthetic interview", "discussion": {"kind": "grill-me", "protocol": 1},
                       "needsYou": [{"id": "Q1", "ask": "Where should it run?", "v": 1}]}
LEGACY_AUTHOR = "legacy-author-synthetic"


class SingleUserIdentityTest(unittest.TestCase):
    """#16: without multiuser the service ignores X-Dashboard-User; new rows record author null."""
    setUp, tearDown, req, post = ServerTest.setUp, ServerTest.tearDown, ServerTest.req, ServerTest.post

    def call(self, method, path, body=None, header=None):
        """One request with `header` as X-Dashboard-User (None: no header).
        http.client refuses CRLF in a value, so an obs-folded one goes over a raw socket."""
        headers = {"Origin": self.origin, "Content-Type": "application/json"} if body is not None else {}
        if header is None or "\r\n" not in header:
            if header is not None:
                headers["X-Dashboard-User"] = header
            code, _, parsed, raw = self.req(method, path, body, headers)
            return code, parsed, raw
        data = b"" if body is None else json.dumps(body).encode()
        lines = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{self.port}", "Connection: close"]
        if body is not None:
            lines.append(f"Content-Length: {len(data)}")
        lines += [f"{k}: {v}" for k, v in headers.items()] + ["X-Dashboard-User: " + header]
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + data)
            response = http.client.HTTPResponse(sock)
            response.begin()
            raw = response.read()
        return response.status, json.loads(raw), raw

    def pending_full(self):
        out, err = io.StringIO(), io.StringIO()
        env = {"XDG_CONFIG_HOME": os.path.join(self.tmp.name, "config")}
        with mock.patch.object(registry, "default_root", return_value=self.root), \
                mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["pending", "--id", "proj/main", "--full"])
        self.assertEqual(code, 0, err.getvalue())
        return out.getvalue()

    def assert_header_ignored(self, header, leaks):
        # Legacy rows: one acknowledged, one unacknowledged with a named author.
        store.append_reply(self.dir, {"rid": "r-0001", "id": "NOTE", "v": 0, "text": "Older note", "at": OLD,
                                      "staleVersion": False, "author": None})
        store.append_ack(self.dir, {"rid": "r-0001", "state": "done", "at": OLD})
        store.append_reply(self.dir, {"rid": "r-0002", "id": "NOTE", "v": 0, "text": "Legacy note", "at": OLD,
                                      "staleVersion": False, "author": LEGACY_AUTHOR})
        talk = os.path.join(self.tmp.name, "talk")
        os.makedirs(talk)
        registry.register(self.root, "proj/talk", "Talk", talk)
        store.write_status(talk, SYNTHETIC_INTERVIEW)
        store.append_reply(talk, {"rid": "r-0001", "id": "Q1", "v": 1, "interaction": "answer", "text": "Home",
                                  "at": OLD, "staleVersion": False, "author": LEGACY_AUTHOR})
        main_before, talk_before = file_digests(self.dir), file_digests(talk)
        self.assertIn(discussions.META, talk_before)
        self.assertTrue(any(k.startswith("question-history") for k in talk_before))
        with open(os.path.join(self.dir, store.REPLIES), "rb") as f:
            log_before = f.read()
        bodies, new_rows = [], []

        code, saved, raw = self.call("POST", "/d/proj/main/reply", {"id": "NOTE", "text": "Local note"}, header)
        self.assertEqual(code, 200, saved)
        self.assertIn("author", saved)
        self.assertIsNone(saved["author"])
        bodies.append(raw)
        # Exactly one appended line; every earlier byte and every other file unchanged.
        with open(os.path.join(self.dir, store.REPLIES), "rb") as f:
            log_after = f.read()
        self.assertTrue(log_after.startswith(log_before))
        appended = log_after[len(log_before):].splitlines()
        self.assertEqual(len(appended), 1)
        self.assertIn(b'"author": null', appended[0])
        self.assertEqual(json.loads(appended[0])["rid"], saved["rid"])
        new_rows.append(appended[0])
        main_after = file_digests(self.dir)
        main_before.pop(store.REPLIES)
        main_after.pop(store.REPLIES)
        self.assertEqual(main_after, main_before)

        code, doc, raw = self.call("GET", "/d/proj/main/state.json", header=header)
        self.assertEqual(code, 200)
        self.assertIsNone(doc["viewer"]["user"])
        shown = {r["rid"]: r for r in doc["view"]["replies"]}
        self.assertIsNone(shown[saved["rid"]]["author"])
        self.assertEqual(shown["r-0002"]["author"], LEGACY_AUTHOR)
        bodies.append(raw)
        code, overview, raw = self.call("GET", "/api/dashboards", header=header)
        self.assertEqual(code, 200)
        self.assertEqual(overview["viewer"], {"user": None, "multiuser": False})
        bodies.append(raw)

        code, archived, raw = self.call("POST", "/d/proj/talk/discussion/archive", {"outcome": "stopped-early"}, header)
        self.assertEqual(code, 200, archived)
        self.assertIsNone(archived["archive"]["author"])
        bodies.append(raw)
        talk_after = file_digests(talk)
        self.assertEqual(set(talk_after) - set(talk_before), {discussions.ARCHIVE})
        self.assertEqual({k: talk_after[k] for k in talk_before}, talk_before)
        with open(os.path.join(talk, discussions.ARCHIVE), "rb") as f:
            receipt = f.read()
        self.assertIn("author", json.loads(receipt))
        self.assertIsNone(json.loads(receipt)["author"])
        new_rows.append(receipt)
        # The archive stays readable afterwards.
        code, talk_doc, raw = self.call("GET", "/d/proj/talk/state.json", header=header)
        self.assertEqual(code, 200)
        self.assertNotIn("error", talk_doc["discussion"])
        self.assertIsNone(talk_doc["discussion"]["archive"]["author"])
        self.assertEqual(talk_doc["view"]["replies"][0]["author"], LEGACY_AUTHOR)
        bodies.append(raw)
        code, overview, raw = self.call("GET", "/api/dashboards", header=header)
        self.assertEqual([r["id"] for r in overview["archives"]], ["proj/talk"])
        self.assertIsNone(overview["archives"][0]["archive"]["author"])
        bodies.append(raw)

        out = self.pending_full()
        rows = {r["rid"]: r for r in map(json.loads, out.splitlines())}
        self.assertIsNone(rows[saved["rid"]]["author"])
        self.assertEqual(rows["r-0002"]["author"], LEGACY_AUTHOR)
        bodies.append(out.encode())
        for blob in bodies + new_rows:
            for leak in leaks:
                self.assertNotIn(leak.encode(), blob)

    def test_no_header_records_the_local_user(self):
        self.assert_header_ignored(None, ())

    def test_a_named_header_is_ignored(self):
        self.assert_header_ignored("operator-synthetic", ("operator-synthetic",))

    def test_a_secret_shaped_header_is_ignored_and_never_stored(self):
        value = "password=synthetic-not-real"
        self.assertTrue(redaction.has_secret(value))
        self.assert_header_ignored(value, (value, "synthetic-not-real"))

    def test_an_obs_folded_header_is_ignored(self):
        self.assert_header_ignored("folded-synthetic\r\n continued-synthetic", ("folded-synthetic", "continued-synthetic"))

    def test_a_large_folded_header_is_ignored(self):
        # Stands in for a few hundred KiB of header: each line stays under http.server's 64 KiB line limit.
        parts = [f"fold{i}-synthetic-" + "q" * 59_980 for i in range(5)]
        value = "\r\n ".join(parts)
        self.assertGreater(len(value), 256 * 1024)
        self.assertTrue(all(len(p) <= 60_000 for p in parts))
        self.assert_header_ignored(value, [f"fold{i}-synthetic" for i in range(5)] + ["q" * 1000])

    def test_local_ruling_with_a_configured_owner_needs_no_identity(self):
        path = os.path.join(self.tmp.name, "owner.toml")
        with open(path, "w") as f:
            f.write('[access]\nmultiuser = false\n[projects.proj]\nowning_user = "owner-synthetic"\n')
        self.srv.app.cfg = config.load(path)
        for text in ("Deploy now", "Wait for review"):
            self.assertEqual(self.post({"id": "NOTE", "text": text})[0], 200)
        ruling = {"id": "C1", "v": 1, "type": "ruling", "ask": "Which instruction wins?", "freeText": True,
                  "conflict": {"replyIds": ["r-0001", "r-0002"]}}
        store.write_status(self.dir, {"needsYou": [ruling]})
        before = file_digests(self.dir)
        with open(os.path.join(self.dir, store.REPLIES), "rb") as f:
            log_before = f.read()
        # A header naming the configured owner is ignored too: the local user rules.
        code, _, saved, _ = self.post({"id": "C1", "v": 1, "text": "Wait for review"},
                                      {"X-Dashboard-User": "owner-synthetic"})
        self.assertEqual(code, 200, saved)
        self.assertIsNone(saved["author"])
        doc = self.req("GET", "/d/proj/main/state.json")[2]
        self.assertEqual(doc["viewer"], {"user": None, "permission": "write", "canResolveConflicts": True})
        self.assertEqual(doc["project"]["owningUser"], "owner-synthetic")
        conflict = doc["view"]["cards"]["C1"]["conflict"]
        self.assertEqual((conflict["owningUser"], conflict["ownerReplyIds"]), ("owner-synthetic", [saved["rid"]]))
        with open(os.path.join(self.dir, store.REPLIES), "rb") as f:
            log_after = f.read()
        self.assertTrue(log_after.startswith(log_before))
        self.assertEqual(len(log_after[len(log_before):].splitlines()), 1)
        after = file_digests(self.dir)
        self.assertEqual({k: v for k, v in after.items() if k != store.REPLIES},
                         {k: v for k, v in before.items() if k != store.REPLIES})


if __name__ == "__main__":
    unittest.main()
