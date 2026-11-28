"""T3 delivery against a local webhook; no model calls or T3 credentials."""

import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest import mock

from agent_dashboard import __version__, codex_watch, delivery, registry, store
from agent_dashboard.t3_watch import T3Webhook


class T3WatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = dict(os.environ, XDG_STATE_HOME=str(self.root / "state"),
                        XDG_CONFIG_HOME=str(self.root / "config"))
        self.env.pop("PYTHONPATH", None)
        patch = mock.patch.dict(os.environ, self.env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.folder = str(self.root / "data")
        os.mkdir(self.folder)
        self.entry, _ = registry.register(registry.default_root(), "test/main", "T3 test", self.folder)
        self.thread = str(uuid.uuid4())
        self.base, _ = codex_watch.paths("test/main", self.thread, "t3")
        self.requests = []
        self.agents = []
        self.reject_default_agent = False
        self.response_code = 202
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                test.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                agent = self.headers.get("User-Agent", "")
                test.agents.append(agent)
                code = 403 if test.reject_default_agent and agent.startswith("Python-urllib/") else test.response_code
                self.send_response(code)
                self.send_header("Location", "/must-not-follow")
                self.end_headers()
                self.wfile.write(b"secret-response-body")

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join, 5)
        self.addCleanup(self.server.shutdown)
        self.binding = self.root / "webhook.json"
        self.binding.write_text(json.dumps({"url": f"http://127.0.0.1:{self.server.server_port}/secret-token",
                                            "threadId": self.thread}))
        self.binding.chmod(0o600)
        installed = os.environ.get("AGENT_DASHBOARD_INSTALLED_CLI")
        roots = [str(Path(__file__).resolve().parents[1])] + [p for p in sys.path if p]
        self.command = [installed] if installed else [sys.executable, "-c",
            f"import sys; sys.path[:0]={roots!r}; from agent_dashboard.cli import main; sys.exit(main())"]

    def reply(self):
        store.append_reply(self.folder, {"rid": "r-0001", "id": "NOTE", "v": 0,
            "text": "private operator answer", "at": store.now_iso()})

    def work(self, seconds=0):
        return codex_watch.work("test/main", self.thread, seconds, str(self.binding), lambda _: None, "t3")

    def run_command(self, action, *args):
        return subprocess.run(self.command + ["t3-watch", action, "--id", "test/main", "--thread", self.thread,
            *args], cwd=self.root, env=self.env, capture_output=True, text=True, timeout=35)

    def until(self, predicate):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.05)
        self.fail("Detached T3 worker did not finish")

    def stop(self):
        self.run_command("stop")
        self.until(lambda: bool(codex_watch.read_status(self.base).get("finishedAt")))

    def test_one_metadata_notification_without_ack_or_answer_content(self):
        self.reply()
        self.assertEqual(self.work(), 0)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(set(self.requests[0]), {"dashboardId", "notificationId"})
        self.assertEqual(self.requests[0]["dashboardId"], "test/main")
        uuid.UUID(self.requests[0]["notificationId"])
        self.assertEqual(store.read_acks(self.folder), [])
        self.assertEqual(delivery.read(self.entry)["client"], "t3")
        self.assertEqual(codex_watch.read_status(self.base)["state"], "delivered")
        self.assertEqual(self.work(), 1)
        self.assertEqual(len(self.requests), 1)
        store.append_ack(self.folder, {"rid": "r-0001", "state": "seen", "note": "Reading", "at": store.now_iso()})
        self.assertEqual(self.work(), 3)
        self.assertEqual(len(self.requests), 1)

    def test_idle_start_and_timeout_never_probe_webhook(self):
        self.assertEqual(self.work(), 3)
        self.assertEqual(self.requests, [])
        self.assertEqual(delivery.read(self.entry)["state"], "expired")

    def test_relay_accepts_explicit_product_user_agent(self):
        # The real T3 relay returned 403/1010 to Python-urllib, before T3 saw
        # the request. Identify this client truthfully instead of that default.
        self.reject_default_agent = True
        self.reply()
        self.assertEqual(self.work(), 0)
        self.assertEqual(self.agents, [f"agent-dashboard/{__version__}"])

    def test_failed_or_redirected_delivery_is_visible_and_not_retried(self):
        self.reply()
        for code in (302, 503):
            with self.subTest(code=code):
                self.response_code = code
                # Clear only the previous attempt's guard to exercise the next HTTP case.
                Path(self.base + ".json").unlink(missing_ok=True)
                before = len(self.requests)
                self.assertEqual(self.work(), 1)
                self.assertEqual(self.work(), 1)
                self.assertEqual(len(self.requests), before + 1)
                status = json.dumps(codex_watch.read_status(self.base))
                self.assertNotIn("secret-token", status)
                self.assertNotIn("secret-response-body", status)
                self.assertEqual(store.read_acks(self.folder), [])

    def test_bad_http_response_is_sanitized(self):
        bridge = T3Webhook(self.binding, "test/main")
        with mock.patch("urllib.request.OpenerDirector.open",
                        side_effect=http.client.BadStatusLine("secret-token")):
            with self.assertRaisesRegex(codex_watch.BridgeError, "acceptance is unknown") as error:
                bridge.call("thread/queue/add", {"threadId": self.thread, "clientUserMessageId": "fixture"})
        self.assertNotIn("secret-token", str(error.exception))

    def test_private_file_and_exact_thread_binding_required(self):
        self.binding.chmod(0o644)
        self.assertEqual(self.work(), 1)
        self.assertIn("chmod 600", codex_watch.read_status(self.base)["error"])
        self.binding.chmod(0o600)
        data = json.loads(self.binding.read_text())
        data["threadId"] = str(uuid.uuid4())
        self.binding.write_text(json.dumps(data))
        self.assertEqual(self.work(), 1)
        self.assertIn("does not match", codex_watch.read_status(self.base)["error"])
        self.assertEqual(self.requests, [])

    def test_remote_plain_http_and_invalid_binding_are_refused_without_url(self):
        for content in (json.dumps({"url": "http://example.com/secret-token", "threadId": self.thread}),
                        "secret-token", "[1]", " " * 8193):
            with self.subTest(content=content[:40]):
                self.binding.write_text(content)
                self.assertEqual(self.work(), 1)
                self.assertNotIn("secret-token", json.dumps(codex_watch.read_status(self.base)))
        self.assertEqual(self.requests, [])

    def test_transport_locks_are_separate_and_invalid_thread_does_not_suggest_codex(self):
        self.assertNotEqual(self.base, codex_watch.paths("test/main", self.thread)[0])
        result = subprocess.run(self.command + ["t3-watch", "status", "--id", "test/main", "--thread", "invalid"],
            cwd=self.root, env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertIn("T3 conversation UUID", result.stderr)
        self.assertNotIn("CODEX_THREAD_ID", result.stderr)

    def test_packaged_detached_launch_status_stop_and_delivery(self):
        result = self.run_command("start", "--webhook-file", str(self.binding), "--max", "session")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.addCleanup(self.stop)
        self.assertEqual(json.loads(result.stdout)["state"], "watching")
        self.assertEqual(self.requests, [])
        status = json.loads(self.run_command("status").stdout)
        self.assertTrue(status["running"])
        self.assertEqual(self.run_command("start", "--webhook-file", str(self.binding)).returncode, 0)
        self.reply()
        self.until(lambda: codex_watch.read_status(self.base).get("state") == "delivered")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(store.read_acks(self.folder), [])
        self.assertEqual(delivery.read(self.entry)["state"], "delivered")

    def test_missing_binding_has_actionable_cli_error(self):
        result = self.run_command("start")
        self.assertEqual(result.returncode, 1)
        self.assertIn("requires --webhook-file", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_detached_http_failure_records_transport_error(self):
        # `python -m` executes the worker as __main__; transport exceptions must
        # retain their identity across that entry point and package imports.
        self.response_code = 503
        result = self.run_command("start", "--webhook-file", str(self.binding), "--max", "session")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.addCleanup(self.stop)
        self.reply()
        self.until(lambda: bool(codex_watch.read_status(self.base).get("finishedAt")))
        status = codex_watch.read_status(self.base)
        self.assertEqual(status["state"], "error")
        self.assertIn("HTTP 503", status["error"])
        self.assertEqual(delivery.read(self.entry)["state"], "unavailable")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(store.read_acks(self.folder), [])

    def test_stop_running_session_without_post(self):
        result = self.run_command("start", "--webhook-file", str(self.binding), "--max", "session")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.addCleanup(self.stop)
        self.stop()
        self.assertEqual(codex_watch.read_status(self.base)["state"], "stopped")
        self.assertEqual(self.requests, [])
        self.assertEqual(delivery.read(self.entry)["state"], "unavailable")
