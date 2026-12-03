"""Exercise detached launch from a foreign cwd with PYTHONPATH unset.

Nix's check phase sets AGENT_DASHBOARD_INSTALLED_CLI to the wrapped executable.
Locally the bootstrap reproduces console-script sys.path injection.
"""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest import mock

from websockets.sync.server import unix_serve

from agent_dashboard import __version__
from agent_dashboard import codex_watch, delivery, registry, store


class PackagedWatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dashboard-package-")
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
        self.entry, _ = registry.register(registry.default_root(), "test/main", "Synthetic", self.folder)
        self.thread = str(uuid.uuid4())
        self.base, _ = codex_watch.paths("test/main", self.thread)
        self.socket = str(self.root / "app.sock")
        self.calls = []
        def handler(connection):
            for raw in connection:
                request = json.loads(raw)
                self.calls.append(request)
                method = request["method"]
                result = {"thread": {"status": {"type": "idle"}}} if method == "thread/read" else \
                         {"queuedSubmission": {"id": "fixture"}} if method == "thread/queue/add" else {}
                connection.send(json.dumps({"id": request["id"], "result": result}))
        server = unix_serve(handler, self.socket)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        installed = os.environ.get("AGENT_DASHBOARD_INSTALLED_CLI")
        if installed:
            self.command = [installed]
        else:
            # Same model as Nix's console script: paths exist only in the parent.
            roots = [str(Path(__file__).resolve().parents[1])] + [p for p in sys.path if p]
            self.command = [sys.executable, "-c", f"import sys; sys.path[:0]={roots!r}; "
                            "from agent_dashboard.cli import main; sys.exit(main())"]
        self.addCleanup(self.stop)

    def run_command(self, action, *args, cwd=None):
        return subprocess.run(self.command + ["codex-watch", action, "--id", "test/main",
            "--thread", self.thread, "--socket", self.socket, *args], cwd=cwd or self.root,
            env=self.env, capture_output=True, text=True, timeout=35)

    def until(self, predicate):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.05)
        self.fail("Detached worker did not reach expected state")

    def stop(self):
        self.run_command("stop")
        def finished():
            status = codex_watch.read_status(self.base)
            return status.get("state") not in ("watching", "delivering") or status.get("finishedAt")
        self.until(finished)

    def test_external_directory_launch_and_reply_delivery(self):
        result = self.run_command("start", "--max", "session")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["state"], "watching")
        self.assertEqual(delivery.read(self.entry)["state"], "listening")
        self.assertIsNone(delivery.read(self.entry)["expiresAt"])
        time.sleep(.2)
        self.assertNotIn("thread/queue/add", [r["method"] for r in self.calls])
        duplicate = self.run_command("start", "--max", "session")
        self.assertEqual(duplicate.returncode, 0, duplicate.stderr)
        store.append_reply(self.folder, {"rid": "r-0001", "id": "NOTE", "v": 0,
                                        "text": "Synthetic reply", "at": store.now_iso()})
        self.until(lambda: codex_watch.read_status(self.base).get("state") == "delivered")
        self.assertEqual([r["method"] for r in self.calls].count("thread/queue/add"), 1)
        self.assertEqual(store.read_acks(self.folder), [])
        self.assertEqual(delivery.read(self.entry)["state"], "delivered")

    def test_launch_inside_older_checkout_runs_installed_worker(self):
        # An older checkout in cwd must not shadow the installation (#73): the
        # worker is started with `python -m`, which would put cwd first.
        checkout = self.root / "old-checkout"
        shutil.copytree(Path(codex_watch.__file__).parent, checkout / "agent_dashboard",
                        ignore=shutil.ignore_patterns("__pycache__"))
        (checkout / "agent_dashboard" / "__init__.py").write_text('__version__ = "0.0.0+shadow"\n')
        result = self.run_command("start", "--max", "session", cwd=checkout)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["workerVersion"], __version__)
        status = json.loads(self.run_command("status", cwd=checkout).stdout)
        self.assertEqual((status["state"], status["running"]), ("watching", True), status)

    def test_connection_error_is_actionable_and_visible(self):
        self.socket = str(self.root / "missing.sock")
        result = self.run_command("start")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Expecting value", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("No such file", result.stderr)
        state = delivery.read(self.entry)
        self.assertEqual(state["state"], "unavailable")
        self.assertIn("No such file", state["reason"])

    @unittest.skipUnless(codex_watch.scope_available(), "needs a systemd user manager")
    def test_worker_survives_when_the_callers_scope_stops(self):
        # T3 Code runs each agent session in a transient scope and stops it (#1).
        # Arm a T3 watcher from inside such a scope, stop the scope, and the
        # worker must keep running in its own scope.
        binding = self.root / "t3-binding.json"
        binding.write_text(json.dumps({"url": "http://127.0.0.1:9/hook", "threadId": self.thread}))
        binding.chmod(0o600)
        t3 = ["t3-watch", "--id", "test/main", "--thread", self.thread]
        self.addCleanup(lambda: subprocess.run(self.command + [t3[0], "stop", *t3[1:]], env=self.env,
                                               cwd=self.root, capture_output=True, timeout=35))
        turn = f"agent-dashboard-test-turn-{uuid.uuid4().hex[:12]}.scope"
        start = shlex.join(self.command + [t3[0], "start", *t3[1:], "--webhook-file", str(binding),
                                           "--max", "session"])
        session = subprocess.Popen(["systemd-run", "--user", "--scope", "--collect", "--quiet", f"--unit={turn}",
                                    "sh", "-c", start + "; exec sleep 60"],
                                   cwd=self.root, env=self.env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(session.wait, timeout=10)
        self.addCleanup(subprocess.run, ["systemctl", "--user", "stop", turn], capture_output=True)
        self.assertEqual(json.loads(session.stdout.readline())["state"], "watching")
        session.stdout.close()
        subprocess.run(["systemctl", "--user", "stop", turn], check=True, timeout=20)
        self.assertIsNotNone(session.wait(timeout=10))
        time.sleep(.5)
        status = json.loads(subprocess.run(self.command + [t3[0], "status", *t3[1:]], env=self.env, cwd=self.root,
                                           capture_output=True, text=True, timeout=35).stdout)
        self.assertEqual((status["state"], status["running"]), ("watching", True), status)
        with open(f"/proc/{status['pid']}/cgroup", encoding="utf-8") as cgroup:
            self.assertIn("/agent-dashboard-watch-", cgroup.read())

    @unittest.skipUnless(os.environ.get("AGENT_DASHBOARD_UPGRADE_WHEEL"), "opt-in same-venv wheel upgrade")
    def test_in_place_upgrade_delivers_or_reports_visible_failure(self):
        # This opt-in mutates the installed test venv. Refuse system/Nix Python
        # and entry points outside that venv; invoke this test alone in scratch.
        installed = os.environ.get("AGENT_DASHBOARD_INSTALLED_CLI")
        self.assertNotEqual(sys.prefix, sys.base_prefix, "upgrade requires a disposable test venv")
        self.assertTrue(installed, "upgrade requires AGENT_DASHBOARD_INSTALLED_CLI")
        self.assertEqual(Path(installed).resolve().parent, Path(sys.prefix).resolve() / "bin")
        wheel = Path(os.environ["AGENT_DASHBOARD_UPGRADE_WHEEL"]).resolve(strict=True)
        uv = shutil.which("uv")
        self.assertTrue(uv, "uv is required for the opt-in upgrade")
        result = self.run_command("start", "--max", "session")
        self.assertEqual(result.returncode, 0, result.stderr)
        upgrade = subprocess.run([uv, "pip", "install", "--reinstall", "--python", sys.executable, str(wheel)],
                                 env=dict(self.env, UV_CACHE_DIR=str(self.root / "uv-cache"), UV_PYTHON_DOWNLOADS="never"),
                                 cwd=self.root, capture_output=True, text=True, timeout=120)
        self.assertEqual(upgrade.returncode, 0, upgrade.stderr)
        store.append_reply(self.folder, {"rid": "r-0001", "id": "NOTE", "v": 0,
                                        "text": "Synthetic post-upgrade reply", "at": store.now_iso()})
        deadline = time.monotonic() + delivery.STALE_SECONDS + 5
        while True:
            # Read the worker's own receipt: the upgraded CLI's version overlay
            # is not evidence that the old worker delivered or stopped.
            raw_status = codex_watch.read_status(self.base)
            if raw_status.get("state") in ("delivered", "error") or raw_status.get("finishedAt"):
                break
            self.assertLess(time.monotonic(), deadline, "Upgrade left a silent or hung worker")
            time.sleep(.1)
        # An uncaught exception still writes finishedAt; only the CLI derives
        # "interrupted" from a worker that exited without a terminal state.
        expected_state = raw_status["state"] if raw_status["state"] in ("delivered", "error") else "interrupted"
        self.until(lambda: not json.loads(self.run_command("status").stdout)["running"])
        result = self.run_command("status")
        self.assertEqual(result.returncode, 0, result.stderr)
        status = json.loads(result.stdout)
        self.assertIn(status["state"], ("delivered", "error", "interrupted"))
        if status["state"] == "error" and "workerState" in status:
            self.assertEqual(status["workerState"], expected_state)
            if expected_state == "interrupted":
                self.assertTrue(status["workerError"], status)
            else:
                self.assertEqual(status["workerError"], raw_status.get("error", ""))
        else:
            self.assertEqual(status["state"], expected_state)
            if expected_state != "delivered":
                self.assertTrue(status.get("error"), status)
        # Import in a fresh interpreter from the upgraded installation, rather
        # than comparing with the old module objects retained by this test.
        receipt = subprocess.run([sys.executable, "-c",
            "import json,sys; from agent_dashboard import delivery, __version__; "
            "print(json.dumps({'version': __version__, 'delivery': delivery.read(json.loads(sys.argv[1]))}))",
            json.dumps(self.entry)],
            env=self.env, cwd=self.root, capture_output=True, text=True, timeout=10)
        self.assertEqual(receipt.returncode, 0, receipt.stderr)
        fresh = json.loads(receipt.stdout)
        self.assertNotEqual(fresh["version"], __version__, "upgrade requires a version-bumped wheel")
        observed = fresh["delivery"]
        self.assertIn(observed["state"], ("delivered", "unavailable"))
        if observed["state"] == "unavailable":
            self.assertTrue(observed.get("reason"), observed)
            if "workerState" in observed:
                self.assertEqual(observed["workerState"],
                                 "delivered" if expected_state == "delivered" else "unavailable")
                self.assertTrue(observed.get("workerReason"), observed)
            else:
                self.assertNotEqual(expected_state, "delivered", observed)
        else:
            self.assertEqual(expected_state, "delivered", observed)
        self.assertEqual(store.read_acks(self.folder), [])
        submissions = [r["method"] for r in self.calls].count("thread/queue/add")
        if expected_state == "delivered":
            self.assertEqual(submissions, 1)
        else:
            self.assertLessEqual(submissions, 1)
