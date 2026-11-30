import contextlib
import fcntl
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from unittest import mock

from websockets.exceptions import ConnectionClosedError
from websockets.sync.server import unix_serve

from agent_dashboard import __version__, cli, codex_watch, delivery, registry, store


class CodexWatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.tmp.name + "/state",
                                          "XDG_CONFIG_HOME": self.tmp.name + "/config"})
        env.start()
        self.addCleanup(env.stop)
        self.folder = self.tmp.name + "/data"
        os.mkdir(self.folder)
        registry.register(registry.default_root(), "test/main", "Test", self.folder)
        self.thread = str(uuid.uuid4())
        self.base, _ = codex_watch.paths("test/main", self.thread)
        self.server = mock.Mock()
        self.server.call.return_value = {"queuedSubmission": {"id": "test-submission"}}
        self.real_server_class = codex_watch.AppServer
        patch = mock.patch.object(codex_watch, "AppServer", return_value=self.server)
        patch.start()
        self.addCleanup(patch.stop)
        self.ready = []

    def reply(self, rid="r-0001"):
        store.append_reply(self.folder, {"rid": rid, "id": "NOTE", "v": 0,
                                        "text": "password=secret-input", "at": store.now_iso()})

    def work(self, seconds=0):
        return codex_watch.work("test/main", self.thread, seconds, None, self.ready.append)

    def test_pending_delivered_once_without_reply_text_or_ack(self):
        self.reply()
        self.assertEqual(self.work(), 0)
        method, params = self.server.call.call_args.args
        self.assertEqual(method, "thread/queue/add")
        self.assertEqual(params["threadId"], self.thread)
        self.assertNotIn("secret-input", json.dumps(params))
        self.assertEqual(store.read_acks(self.folder), [])
        self.assertEqual(codex_watch.read_status(self.base)["state"], "delivered")
        # Repeated starts cannot turn an unhandled reply into a model loop.
        for _ in range(2):
            self.assertEqual(self.work(), 1)
        self.assertEqual(self.server.call.call_count, 1)
        store.append_ack(self.folder, {"rid": "r-0001", "state": "seen", "note": "Reading", "at": store.now_iso()})
        self.assertEqual(self.work(), 3)

    def test_reply_arrives_mid_watch(self):
        with mock.patch.object(codex_watch.time, "sleep", side_effect=lambda _: self.reply()):
            self.assertEqual(self.work(20), 0)
        self.assertEqual(self.server.call.call_count, 1)

    def test_session_mode_keeps_waiting_without_time_limit(self):
        def arrival(_):
            state = delivery.read(cli._entry("test/main"))
            self.assertEqual(state["state"], "listening")
            self.assertIsNone(state["expiresAt"])
            self.reply()
        with mock.patch.object(codex_watch.time, "sleep", side_effect=arrival), \
                mock.patch.object(codex_watch.time, "monotonic", side_effect=AssertionError("No deadline")):
            self.assertEqual(self.work(None), 0)
        self.assertEqual(delivery.read(cli._entry("test/main"))["state"], "delivered")

    def test_startup_failure_reports_child_error_instead_of_json_error(self):
        reader, writer = os.pipe()
        try:
            with tempfile.TemporaryFile() as errors:
                process = subprocess.Popen([sys.executable, "-c",
                    "import sys; print('Synthetic import failure', file=sys.stderr); sys.exit(17)"],
                    pass_fds=(writer,), stderr=errors)
                os.close(writer)
                writer = None
                with self.assertRaisesRegex(codex_watch.BridgeError, "Synthetic import failure"):
                    codex_watch.startup_result(reader, process, errors)
                self.assertEqual(process.returncode, 17)
        finally:
            os.close(reader)
            if writer is not None:
                os.close(writer)

    def start_with_cgroup(self, cgroup, systemd_run):
        # Stop at Popen: only the launch command and the warning matter here.
        args = cli.build_parser().parse_args(["codex-watch", "start", "--id", "test/main",
                                              "--thread", self.thread])
        with mock.patch.object(codex_watch, "cgroup", return_value=cgroup), \
                mock.patch.object(codex_watch.sys, "platform", "linux"), \
                mock.patch.object(codex_watch.shutil, "which", return_value=systemd_run), \
                mock.patch.object(codex_watch.subprocess, "Popen", side_effect=OSError("synthetic")) as popen, \
                contextlib.redirect_stderr(io.StringIO()) as errors, \
                self.assertRaises(OSError):
            codex_watch.command(args)
        return popen.call_args.args[0], errors.getvalue()

    def test_worker_starts_in_its_own_user_scope(self):
        # T3 Code stops each turn's scope; a new session alone stays in it (#1).
        t3 = "0::/user.slice/user-1000.slice/user@1000.service/app.slice/t3code-claude-1.scope"
        launched, warning = self.start_with_cgroup(t3, "/usr/bin/systemd-run")
        unit = "--unit=agent-dashboard-watch-" + os.path.basename(self.base)[:16]
        self.assertEqual(launched[:6], ["systemd-run", "--user", "--scope", "--collect", "--quiet", unit])
        self.assertEqual(launched[6:9], [sys.executable, "-P", "-m"])
        self.assertEqual(warning, "")

    def test_without_user_manager_starts_directly_and_warns_inside_t3(self):
        cases = {"0::/user.slice/user-1000.slice/user@1000.service/app.slice/t3code-claude-1.scope": None,
                 "0::/system.slice/t3code-claude-1.scope": "/usr/bin/systemd-run"}
        for cgroup, systemd_run in cases.items():
            with self.subTest(cgroup=cgroup):
                launched, warning = self.start_with_cgroup(cgroup, systemd_run)
                self.assertEqual(launched[:3], [sys.executable, "-P", "-m"])
                self.assertIn("stops when T3 Code", warning)
        launched, warning = self.start_with_cgroup("0::/", None)
        self.assertEqual(launched[0], sys.executable)
        self.assertEqual(warning, "")

    def test_timeout_does_not_send_or_rearm(self):
        self.assertEqual(self.work(), 3)
        self.server.call.assert_not_called()
        self.assertEqual(codex_watch.read_status(self.base)["state"], "timed-out")
        self.assertEqual(store.read_inbox(self.folder)["via"], "watch")

    def test_closed_startup_channel_with_running_child_is_clean_error(self):
        reader, writer = os.pipe()
        os.close(writer)
        try:
            process = mock.Mock()
            process.wait.side_effect = subprocess.TimeoutExpired("watcher", 5)
            with tempfile.TemporaryFile() as errors:
                with self.assertRaisesRegex(codex_watch.BridgeError, "without a readiness result"):
                    codex_watch.startup_result(reader, process, errors)
        finally:
            os.close(reader)

    def test_dashboard_and_client_lifecycle(self):
        changes = {
            "archive": lambda: registry.archive(registry.default_root(), "test/main"),
            "folder": lambda: os.rmdir(self.folder),
            "stop": lambda: open(self.base + ".stop", "w").close(),
            "signal": lambda: (_ for _ in ()).throw(KeyboardInterrupt()),
            "disconnect": lambda: setattr(self.server.check_thread, "side_effect", codex_watch.BridgeError("closed")),
        }
        for name, change in changes.items():
            with self.subTest(name=name):
                # Remove the successful check file before deleting the folder.
                def step(_):
                    if name == "folder":
                        os.unlink(os.path.join(self.folder, store.INBOX))
                    change()
                with mock.patch.object(codex_watch.time, "sleep", side_effect=step):
                    self.assertEqual(self.work(20), 1)
                self.server.call.assert_not_called()
                self.server.check_thread.side_effect = None
                os.makedirs(self.folder, exist_ok=True)
                registry.register(registry.default_root(), "test/main", "Test", self.folder)

    def test_ambiguous_delivery_is_not_retried(self):
        self.reply()
        self.server.call.side_effect = codex_watch.BridgeError("response lost")
        self.assertEqual(self.work(), 1)
        self.assertEqual(self.work(), 1)
        self.assertEqual(self.server.call.call_count, 1)
        self.assertEqual(store.read_acks(self.folder), [])

    def test_duplicate_lock_never_sends_or_changes_deadline(self):
        self.reply()
        with open(self.base + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.work(), 0)
        self.server.call.assert_not_called()
        self.assertEqual(self.ready, [{"state": "already-watching"}])

    def test_invalid_thread_and_status_after_worker_death(self):
        with self.assertRaises(codex_watch.BridgeError):
            codex_watch.paths("test/main", "friendly session name")
        codex_watch.save(self.base, {"state": "delivering", "rids": ["r-0001"], "workerVersion": __version__})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["codex-watch", "status", "--id", "test/main",
                                       "--thread", self.thread]), 0)
        self.assertEqual(json.loads(out.getvalue())["state"], "interrupted")

    def test_status_reports_worker_version_mismatch(self):
        for version in ("0.0.previous", None):
            with self.subTest(version=version):
                record = {"state": "error", "workerVersion": version, "error": "Thread was unloaded"}
                codex_watch.save(self.base, record)
                with mock.patch.object(codex_watch, "running", return_value=True), \
                        contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(cli.main(["codex-watch", "status", "--id", "test/main",
                                               "--thread", self.thread]), 0)
                status = json.loads(out.getvalue())
                self.assertEqual(status["state"], "error")
                self.assertTrue(status["running"])
                self.assertIn("stop and re-arm", status["error"])
                self.assertEqual(status["workerState"], "error")
                self.assertEqual(status["workerError"], "Thread was unloaded")
                self.assertEqual(codex_watch.read_status(self.base), record)

    def test_upgrade_import_and_attribute_errors_are_visible(self):
        for error in (ImportError("Synthetic upgraded import"), AttributeError("Synthetic upgraded attribute")):
            with self.subTest(error=error):
                self.server.check_thread.side_effect = [None, error]
                self.assertEqual(self.work(20), 1)
                status = codex_watch.read_status(self.base)
                self.assertEqual(status["workerVersion"], __version__)
                self.assertEqual(status["state"], "error")
                self.assertIn(str(error), status["error"])
                self.assertIn(str(error), delivery.read(cli._entry("test/main"))["reason"])
                self.server.call.assert_not_called()

    def test_app_server_rpc_ignores_notifications_and_checks_lifecycle(self):
        with mock.patch.object(codex_watch, "unix_connect") as connect:
            server = self.real_server_class("/tmp/synthetic.sock")
            connection = connect.return_value.__enter__.return_value
            connection.recv.side_effect = [json.dumps({"method": "event"}),
                                           json.dumps({"id": 1, "result": {"thread": {"status": {"type": "idle"}}}})]
            self.assertEqual(server.check_thread(self.thread)["status"]["type"], "idle")
            for status in ("notLoaded", "systemError"):
                connection.recv.side_effect = None
                connection.recv.return_value = json.dumps({"id": server.sequence + 1,
                    "result": {"thread": {"status": {"type": status}}}})
                with self.assertRaises(codex_watch.BridgeError):
                    server.check_thread(self.thread)
            connection.recv.return_value = json.dumps({"id": server.sequence + 1,
                                                      "error": {"message": "unsupported"}})
            with self.assertRaisesRegex(codex_watch.BridgeError, "unsupported"):
                server.call("thread/queue/add", {})
            server.close()
            connect.return_value.__exit__.assert_called_once()

    def test_app_server_receives_large_notifications_and_responses(self):
        # Real App Server events can contain tool output above websockets' 1 MiB
        # default, even when thread/read requests exclude turns.
        large = "x" * (2 * 1024 * 1024)
        socket = self.tmp.name + "/app-server.sock"

        def respond(connection):
            request = json.loads(connection.recv())
            connection.send(json.dumps({"method": "event", "params": {"output": large}}))
            connection.send(json.dumps({"id": request["id"], "result": {
                "thread": {"status": {"type": "idle"}, "instructions": large}}}))

        with unix_serve(respond, socket) as fixture:
            worker = threading.Thread(target=fixture.serve_forever, daemon=True)
            worker.start()
            try:
                server = self.real_server_class(socket)
                try:
                    thread = server.check_thread(self.thread)
                    self.assertEqual(thread["status"]["type"], "idle")
                    self.assertEqual(thread["instructions"], large)
                finally:
                    server.close()
            finally:
                fixture.shutdown()
                worker.join(timeout=5)

    def test_app_server_still_rejects_oversized_messages(self):
        socket = self.tmp.name + "/app-server.sock"

        def respond(connection):
            connection.recv()
            connection.send("x" * (codex_watch.MAX_MESSAGE_BYTES + 1))

        with unix_serve(respond, socket) as fixture:
            worker = threading.Thread(target=fixture.serve_forever, daemon=True)
            worker.start()
            try:
                server = self.real_server_class(socket)
                try:
                    with self.assertRaisesRegex(ConnectionClosedError, "1009"):
                        server.check_thread(self.thread)
                finally:
                    server.close()
            finally:
                fixture.shutdown()
                worker.join(timeout=5)
