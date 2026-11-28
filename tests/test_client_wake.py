"""Opt-in real-client tests with local fake models, never paid API calls.

AGENT_DASHBOARD_CLIENT_TESTS=1 python -m unittest tests.test_client_wake -v
Requires Codex 0.160.0+, Claude Code with background Bash, and local sockets.
"""

import json
import os
from pathlib import Path
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from agent_dashboard import cli, codex_watch, config, delivery, discussions, registry, server, store

REPO = str(Path(__file__).resolve().parents[1])


class ModelFixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "count_tokens" in self.path:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"input_tokens":10}')
            return
        self.server.requests.append(body)
        number = len(self.server.requests)
        self.server.release.wait(timeout=20)
        if self.server.kind == "codex":
            message = {"id": "msg_test", "type": "message", "role": "assistant", "status": "completed",
                       "content": [{"type": "output_text", "text": "Fixture response", "annotations": []}]}
            events = [
                {"type": "response.created", "response": {"id": "resp_test", "status": "in_progress", "output": []}},
                {"type": "response.output_item.added", "output_index": 0,
                 "item": dict(message, status="in_progress", content=[])},
                {"type": "response.output_text.delta", "item_id": "msg_test", "output_index": 0,
                 "content_index": 0, "delta": "Fixture response"},
                {"type": "response.output_item.done", "output_index": 0, "item": message},
                {"type": "response.completed", "response": {"id": "resp_test", "status": "completed",
                 "output": [message], "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}},
            ]
        else:
            tool = number in (1, 4)
            events = [
                {"type": "message_start", "message": {"id": f"msg_{number}", "type": "message", "role": "assistant",
                 "model": "claude-sonnet-4-5", "content": [], "stop_reason": None, "stop_sequence": None,
                 "usage": {"input_tokens": 10, "output_tokens": 0}}},
                {"type": "content_block_start", "index": 0, "content_block":
                 {"type": "tool_use", "id": f"toolu_watch_{number}", "name": "Bash", "input": {}} if tool
                 else {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 0, "delta":
                 {"type": "input_json_delta", "partial_json": json.dumps({"command": self.server.command,
                  "run_in_background": True, "description": "Watch synthetic dashboard"})} if tool
                 else {"type": "text_delta", "text": "Armed." if number == 2 else "Completion received."}},
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": "tool_use" if tool else "end_turn",
                 "stop_sequence": None}, "usage": {"output_tokens": 10}},
                {"type": "message_stop"},
            ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in events:
            self.wfile.write(("event: " + event["type"] + "\ndata: " + json.dumps(event) + "\n\n").encode())


@unittest.skipUnless(os.environ.get("AGENT_DASHBOARD_CLIENT_TESTS") == "1", "opt-in real client test")
class ClientWakeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dashboard-client-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = {key: os.environ[key] for key in ("PATH", "HOME", "USER") if key in os.environ}
        self.env.update(XDG_STATE_HOME=str(self.root / "state"), XDG_CONFIG_HOME=str(self.root / "config"),
                        CODEX_HOME=str(self.root / "codex"),
                        PYTHONPATH=os.pathsep.join([REPO] + [p for p in sys.path if p]))
        patch = mock.patch.dict(os.environ, self.env)
        patch.start()
        self.addCleanup(patch.stop)
        self.folder = str(self.root / "data")
        os.mkdir(self.folder)
        registry.register(registry.default_root(), "test/main", "Synthetic", self.folder)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), ModelFixture)
        self.server.requests = []
        self.server.kind = "codex"
        self.server.release = threading.Event()
        self.server.release.set()
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def spawn(self, args, **kwargs):
        err = open(self.root / f"stderr-{len(self.processes)}", "w")
        self.addCleanup(err.close)
        process = subprocess.Popen(args, cwd=self.root, env=self.env, stderr=err, **kwargs)
        self.processes.append(process)
        def stop():
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            for stream in (process.stdin, process.stdout):
                if stream:
                    stream.close()
        self.addCleanup(stop)
        return process

    def until(self, predicate, timeout=20):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(.1)
        self.fail("Client did not reach expected state before deadline")

    def reply(self, rid="r-0001"):
        store.append_reply(self.folder, {"rid": rid, "id": "NOTE", "v": 0,
                                        "text": "Synthetic operator reply", "at": store.now_iso()})

    @unittest.skipUnless(shutil.which("codex"), "Codex not installed")
    def test_codex_idle_wake_dedup_timeout_and_shutdown(self):
        self.processes = []
        home = self.root / "codex"
        home.mkdir()
        (home / "config.toml").write_text(f'model="dashboard-test"\nmodel_provider="fixture"\n'
            f'[model_providers.fixture]\nname="fixture"\nbase_url="http://127.0.0.1:{self.server.server_port}/v1"\n'
            'wire_api="responses"\n')
        socket = str(self.root / "server.sock")
        app = self.spawn(["codex", "app-server", "--listen", "unix://" + socket], stdout=subprocess.DEVNULL)
        self.until(lambda: os.path.exists(socket))
        client = codex_watch.AppServer(socket)
        self.addCleanup(client.close)
        client.initialize()
        thread = client.call("thread/start", {"cwd": str(self.root), "approvalPolicy": "never",
                                              "sandbox": "read-only"})["thread"]["id"]
        base, _ = codex_watch.paths("test/main", thread)
        def start(duration="session"):
            result = subprocess.run([sys.executable, "-m", "agent_dashboard", "codex-watch", "start",
                "--id", "test/main", "--thread", thread, "--socket", socket, "--max", duration],
                env=self.env, cwd=REPO, capture_output=True, text=True, timeout=35)
            return result
        armed = start()
        self.assertEqual(armed.returncode, 0, armed.stderr)
        first = codex_watch.read_status(base)
        self.assertEqual(start().returncode, 0)
        self.assertEqual(codex_watch.read_status(base)["pid"], first["pid"])
        time.sleep(2.5)
        self.assertEqual(self.server.requests, [])
        self.reply()
        self.until(lambda: codex_watch.read_status(base)["state"] == "delivered")
        self.until(lambda: len(self.server.requests) == 1)
        self.until(lambda: client.check_thread(thread)["status"]["type"] == "idle")
        self.assertIn("pending --id test/main --full", json.dumps(self.server.requests[0]))
        self.assertEqual(store.read_acks(self.folder), [])
        self.assertEqual(start().returncode, 1)
        store.append_ack(self.folder, {"rid": "r-0001", "state": "seen", "note": "Read", "at": store.now_iso()})
        self.assertEqual(start("1s").returncode, 0)
        self.until(lambda: codex_watch.read_status(base)["state"] == "timed-out")
        self.assertEqual(len(self.server.requests), 1)
        # Queue behind active work; do not steer it or launch concurrent inference.
        self.server.release.clear()
        client.call("turn/start", {"threadId": thread,
                    "input": [{"type": "text", "text": "Synthetic active work", "text_elements": []}]})
        self.until(lambda: len(self.server.requests) == 2)
        self.assertEqual(start().returncode, 0)
        self.reply("r-0002")
        self.until(lambda: codex_watch.read_status(base)["state"] == "delivered")
        self.assertEqual(len(self.server.requests), 2)
        self.server.release.set()
        self.until(lambda: len(self.server.requests) == 3)
        self.until(lambda: client.check_thread(thread)["status"]["type"] == "idle")
        store.append_ack(self.folder, {"rid": "r-0002", "state": "seen", "note": "Read", "at": store.now_iso()})
        self.assertEqual(start().returncode, 0)
        self.assertEqual(cli.main(["codex-watch", "stop", "--id", "test/main", "--thread", thread]), 0)
        self.until(lambda: codex_watch.read_status(base)["state"] == "stopped")
        self.assertEqual(start().returncode, 0)
        os.kill(codex_watch.read_status(base)["pid"], signal.SIGTERM)
        self.until(lambda: codex_watch.read_status(base)["state"] == "error")
        self.assertEqual(start().returncode, 0)
        client.call("thread/archive", {"threadId": thread})
        self.until(lambda: codex_watch.read_status(base)["state"] == "error")
        self.assertEqual(start().returncode, 1)
        thread = client.call("thread/start", {"cwd": str(self.root), "approvalPolicy": "never",
                                              "sandbox": "read-only"})["thread"]["id"]
        base, _ = codex_watch.paths("test/main", thread)
        self.assertEqual(start().returncode, 0)
        app.terminate()
        app.wait(timeout=5)
        self.until(lambda: codex_watch.read_status(base)["state"] == "error")
        self.assertEqual(len(self.server.requests), 3)

    @unittest.skipUnless(shutil.which("codex"), "Codex not installed")
    def test_grill_saved_answer_stays_idle_checkpoint_wakes_and_archive_stops_listener(self):
        self.processes = []
        home = self.root / "codex"
        home.mkdir()
        (home / "config.toml").write_text(f'model="dashboard-test"\nmodel_provider="fixture"\n'
            f'[model_providers.fixture]\nname="fixture"\nbase_url="http://127.0.0.1:{self.server.server_port}/v1"\n'
            'wire_api="responses"\n')
        socket = str(self.root / "server.sock")
        self.spawn(["codex", "app-server", "--listen", "unix://" + socket], stdout=subprocess.DEVNULL)
        self.until(lambda: os.path.exists(socket))
        client = codex_watch.AppServer(socket)
        self.addCleanup(client.close)
        client.initialize()
        thread = client.call("thread/start", {"cwd": str(self.root), "approvalPolicy": "never",
                                              "sandbox": "read-only"})["thread"]["id"]
        base, _ = codex_watch.paths("test/main", thread)
        def start():
            return subprocess.run([sys.executable, "-m", "agent_dashboard", "codex-watch", "start",
                "--id", "test/main", "--thread", thread, "--socket", socket, "--max", "session"],
                env=self.env, cwd=REPO, capture_output=True, text=True, timeout=35)
        store.write_status(self.folder, {"title": "Interview", "discussion": {"kind": "grill-me", "protocol": 1},
                                        "needsYou": [{"id": "Q1", "v": 1, "ask": "Where should it run?"}]})
        app = server.App(registry.default_root(), config.load())
        entry = registry.get(registry.default_root(), "test/main")
        self.assertEqual(start().returncode, 0)
        code, reply = app.reply(entry, json.dumps({"id": "Q1", "v": 1, "interaction": "answer", "text": "Home"}).encode())
        self.assertEqual(code, 200, reply)
        time.sleep(2.5)
        self.assertEqual(self.server.requests, [])
        self.assertEqual(codex_watch.read_status(base)["state"], "watching")
        code, checkpoint = app.reply(entry, json.dumps({"id": "NOTE", "interaction": "review", "text": "Review saved answers"}).encode())
        self.assertEqual(code, 200, checkpoint)
        self.until(lambda: codex_watch.read_status(base)["state"] == "delivered")
        self.until(lambda: len(self.server.requests) == 1)
        self.until(lambda: client.check_thread(thread)["status"]["type"] == "idle")
        self.assertEqual(store.read_acks(self.folder), [])
        self.assertEqual(start().returncode, 1)
        for item in (reply, checkpoint):
            store.append_ack(self.folder, {"rid": item["rid"], "state": "seen", "at": store.now_iso(), "note": "Fixture read"})
        self.assertEqual(start().returncode, 0)
        discussions.archive(self.folder, "stopped-early", note="Synthetic test ended")
        self.until(lambda: codex_watch.read_status(base)["state"] == "error")
        self.assertEqual(start().returncode, 1)
        self.assertEqual(len(self.server.requests), 1)

    @unittest.skipUnless(shutil.which("claude"), "Claude Code not installed")
    def test_claude_background_bash_wakes_after_turn_ends(self):
        import shlex

        self.processes = []
        self.server.kind = "claude"
        self.server.command = shlex.join([sys.executable, "-m", "agent_dashboard", "watch",
                                          "--id", "test/main", "--max", "session"])
        self.env.update(CLAUDE_CONFIG_DIR=str(self.root / "claude"), ANTHROPIC_API_KEY="test-key",
                        ANTHROPIC_BASE_URL=f"http://127.0.0.1:{self.server.server_port}",
                        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
        process = self.spawn(["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--setting-sources", "", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--tools", "Bash", "--allowedTools", "Bash", "--permission-mode", "dontAsk",
            "--model", "claude-sonnet-4-5", "--system-prompt", "Synthetic integration test."],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        events = queue.Queue()
        def read():
            for line in process.stdout:
                events.put(json.loads(line))
        threading.Thread(target=read, daemon=True).start()
        process.stdin.write(json.dumps({"type": "user", "message": {"role": "user",
                            "content": "Arm the watcher and end your turn."}}) + "\n")
        process.stdin.flush()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            event = events.get(timeout=30)
            if event.get("type") == "result":
                self.assertEqual(event.get("subtype"), "success")
                break
        else:
            self.fail("Claude never ended its first turn")
        self.assertEqual(len(self.server.requests), 2)  # arm tool, then finish turn
        time.sleep(2.5)
        self.assertEqual(len(self.server.requests), 2)
        self.reply()
        self.until(lambda: len(self.server.requests) >= 3)
        self.assertEqual(len(self.server.requests), 3)
        self.assertIn("task-notification", json.dumps(self.server.requests[2]))
        self.assertEqual(store.read_acks(self.folder), [])
        # Finish handling the synthetic reply, then arm again in the same
        # real client and check that closing it cleans up session waiting.
        while events.get(timeout=20).get("type") != "result":
            pass
        store.append_ack(self.folder, {"rid": "r-0001", "state": "seen", "note": "Fixture read", "at": store.now_iso()})
        process.stdin.write(json.dumps({"type": "user", "message": {"role": "user",
                            "content": "Arm the watcher again and end your turn."}}) + "\n")
        process.stdin.flush()
        while events.get(timeout=20).get("type") != "result":
            pass
        self.assertEqual(len(self.server.requests), 5)
        entry = registry.get(registry.default_root(), "test/main")
        self.until(lambda: delivery.read(entry)["state"] == "listening")
        report = delivery.read(entry)
        self.assertEqual(report["state"], "listening")
        pid = report["pid"]
        def cancel_worker():
            if delivery.alive(pid):
                os.kill(pid, signal.SIGTERM)
        self.addCleanup(cancel_worker)
        process.terminate()
        process.wait(timeout=5)
        self.until(lambda: not delivery.alive(pid))
        self.assertEqual(delivery.read(entry)["state"], "unavailable")
