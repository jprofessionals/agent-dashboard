import argparse
import contextlib
import http.client
import http.server
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from agent_dashboard import config, discussions, registry, server, share, store
from tests.test_server import OLD, SYNTHETIC_INTERVIEW, file_digests

OWNER = "owner-synthetic"
COLLABORATOR = "collaborator-synthetic"
IDENTITY = "x-dashboard-user"
# Every spelling and repetition a client might send; the share helper must forward none of them (#35).
SPOOFS = (
    [("X-Dashboard-User", OWNER)],
    [("x-dashboard-user", OWNER)],
    [("X-DASHBOARD-USER", OWNER)],
    [("X-Dashboard-User", OWNER), ("X-Dashboard-User", COLLABORATOR)],
    [("x-dashboard-user", OWNER), ("X-DASHBOARD-USER", COLLABORATOR)],
)
MULTIUSER_TOML = f'''[access]
multiuser = true
[projects.demo]
owning_user = "{OWNER}"
[access.users.{OWNER}]
default = "write"
[access.users.{COLLABORATOR}]
projects = {{ demo = "read" }}
'''
RULING = {"id": "RULE", "v": 1, "type": "ruling", "ask": "Which instruction wins?", "freeText": True,
          "conflict": {"replyIds": ["r-0001", "r-0002"]}}
STRIP = "header_up -X-Dashboard-User"
# Spelled out, not share.MULTIUSER_HINT, so the text cannot drift from #48.
HINT = ("multiuser is enabled; this helper has no login. "
        "Use the authenticated proxy (docs/multiuser.md: Authentication and owner rulings).")


def trusted_proxy_config(bind, listen_port, upstream_port, user):
    """Test-only stand-in for the docs/multiuser.md "Authentication and owner rulings" route:
    the share helper's own config, but the proxy overwrites the identity header
    with a fixed user instead of removing it. No login; never deploy this."""
    text = share.caddy_config(bind, listen_port, upstream_port)
    assert text.count(STRIP) == 1
    return text.replace(STRIP, f"header_up X-Dashboard-User {user}")


class CaptureHandler(http.server.BaseHTTPRequestHandler):
    """Records each request's header list as received, repeats included, and answers 200."""

    def log_message(self, *args):
        pass

    def capture(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.seen.append({"method": self.command, "headers": list(self.headers.items()),
                                 "raw": str(self.headers), "body": body})
        data = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = capture


class StatusHandler(http.server.BaseHTTPRequestHandler):
    """Answers every GET with the server's fixed status, like a multiuser service without an identity."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(self.server.status)
        self.send_header("Content-Length", "0")
        self.end_headers()


class ShareTest(unittest.TestCase):
    def setUp(self):
        # start reads the local config; never the operator's.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config_home = Path(tmp.name)
        patch = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp.name})
        patch.start()
        self.addCleanup(patch.stop)

    def write_config(self, text):
        path = self.config_home / "agent-dashboard" / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def upstream(self, status):
        srv = http.server.HTTPServer(("127.0.0.1", 0), StatusHandler)
        srv.status = status
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return srv.server_address[1]

    def test_config_strips_identity_header_and_keeps_rewrites(self):
        text = share.caddy_config("192.0.2.10", 8768, 8765)
        for line in ("header_up -X-Dashboard-User", "header_up Host 127.0.0.1:8765",
                     "header_up Origin http://127.0.0.1:8765", "@foreign {", "method POST",
                     "not header Origin http://192.0.2.10:8768", 'respond @foreign "unexpected Origin" 403'):
            self.assertIn(line, text)
        # The removal is a whole directive line inside the reverse_proxy block and the only mention of the header.
        self.assertIn(f"\n        {STRIP}\n", text)
        self.assertNotIn("X-Dashboard-User", text.split("reverse_proxy 127.0.0.1:8765 {", 1)[0])
        self.assertEqual(text.count("X-Dashboard-User"), 1)

    def test_share_refuses_non_linux_before_subprocess(self):
        with mock.patch.object(share.sys, "platform", "darwin"), \
                mock.patch.object(share.subprocess, "run") as run, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(share.main(["status"]), 2)
        run.assert_not_called()
        self.assertIn("dashboard-share is Linux-only", err.getvalue())

    def test_invalid_arguments(self):
        for value in ("0.0.0.0", "224.0.0.1", "255.255.255.255", "host", "::1", "192.0.2.1\n}"):
            with self.assertRaises(argparse.ArgumentTypeError):
                share.address(value)
        for value in ("0", "80", "65536", "no"):
            with self.assertRaises(argparse.ArgumentTypeError):
                share.port(value)
        for value in ("0s", "-3h", "25h", "infinity", "1.5h"):
            with self.assertRaises(argparse.ArgumentTypeError):
                share.duration(value)
        self.assertEqual(share.duration("3h"), 10800)

    def test_missing_dependency_and_user_manager_are_explained(self):
        with mock.patch.object(share.sys, "platform", "linux"), \
                mock.patch.object(share.shutil, "which", return_value=None), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(share.main(["start", "--bind", "127.0.0.1"]), 1)
            self.assertIn("Caddy is missing", err.getvalue())
        result = subprocess.CompletedProcess([], 1, "", "Failed to connect to bus")
        with mock.patch.object(share.sys, "platform", "linux"), \
                mock.patch.object(share, "run", return_value=result), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(share.main(["status"]), 1)
            self.assertIn("Failed to connect to bus", err.getvalue())

    def test_second_start_does_not_replace_existing_share(self):
        with mock.patch.object(share.sys, "platform", "linux"), \
                mock.patch.object(share.shutil, "which", return_value="/caddy"), \
                mock.patch.object(share, "unit_state", return_value={"LoadState": "loaded", "ActiveState": "active"}), \
                mock.patch.object(share, "run") as run, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(share.main(["start", "--bind", "127.0.0.1"]), 1)
            run.assert_not_called()

    def test_multiuser_config_refuses_before_systemd_run(self):
        self.write_config(MULTIUSER_TOML)
        # Every later step would succeed, so only the config check can refuse.
        with mock.patch.object(share.sys, "platform", "linux"), \
                mock.patch.object(share.shutil, "which", return_value="/caddy"), \
                mock.patch.object(share, "unit_state", return_value={"LoadState": "not-found"}) as state, \
                mock.patch.object(share, "probe") as probe, \
                mock.patch.object(share, "run") as run, \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(share.main(["start", "--bind", "127.0.0.1"]), 1)
        run.assert_not_called()
        state.assert_not_called()
        probe.assert_not_called()
        self.assertEqual(err.getvalue(), f"dashboard-share: {HINT}\n")
        self.assertEqual(out.getvalue(), "")

    def test_invalid_config_refuses_before_systemd_run(self):
        self.write_config("[access\n")
        with mock.patch.object(share.sys, "platform", "linux"), \
                mock.patch.object(share.shutil, "which", return_value="/caddy"), \
                mock.patch.object(share, "unit_state", return_value={"LoadState": "not-found"}), \
                mock.patch.object(share, "probe"), mock.patch.object(share, "run") as run, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(share.main(["start", "--bind", "127.0.0.1"]), 1)
        run.assert_not_called()
        self.assertTrue(err.getvalue().startswith("dashboard-share: cannot read configuration: "), err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_upstream_401_shows_multiuser_hint(self):
        # The local config says single-user, but the running service answers 401.
        upstream_port = self.upstream(401)
        with mock.patch.object(share.sys, "platform", "linux"), \
                mock.patch.object(share.shutil, "which", return_value="/caddy"), \
                mock.patch.object(share, "unit_state", return_value={"LoadState": "not-found"}), \
                mock.patch.object(share, "run") as run, contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(share.main(["start", "--bind", "127.0.0.1", "--upstream-port", str(upstream_port)]), 1)
        run.assert_not_called()
        self.assertEqual(err.getvalue(),
                         f"dashboard-share: http://127.0.0.1:{upstream_port}/ returned HTTP 401; {HINT}\n")

    def test_other_upstream_errors_carry_no_hint(self):
        with self.assertRaisesRegex(RuntimeError, r"^http://127\.0\.0\.1:\d+/ returned HTTP 500$"):
            share.probe("127.0.0.1", self.upstream(500))

    def test_single_user_start_still_creates_the_unit(self):
        for text in (None, "[access]\nmultiuser = false\n"):
            if text:
                self.write_config(text)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                listen_port = sock.getsockname()[1]
            states = [{"LoadState": "not-found"}, {"LoadState": "loaded", "ActiveState": "active"}]
            with mock.patch.object(share.sys, "platform", "linux"), \
                    mock.patch.object(share.shutil, "which", return_value="/caddy"), \
                    mock.patch.object(share, "unit_state", side_effect=states), \
                    mock.patch.object(share, "probe") as probe, mock.patch.object(share, "run") as run, \
                    contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(share.main(["start", "--bind", "127.0.0.1", "--port", str(listen_port)]), 0, err.getvalue())
            self.assertEqual(probe.call_args_list, [mock.call("127.0.0.1", 8765), mock.call("127.0.0.1", listen_port)])
            run.assert_called_once()
            self.assertEqual(run.call_args.args[:4], ("systemd-run", "--user", "--collect", f"--unit={share.UNIT}"))
            self.assertIn(f"Dashboard sharing: http://127.0.0.1:{listen_port}/", out.getvalue())
            self.assertIn("No login or TLS.", out.getvalue())
            self.assertNotIn("multiuser", out.getvalue() + err.getvalue())

    def test_no_share_status_and_stop_are_idempotent(self):
        with mock.patch.object(share.sys, "platform", "linux"), \
                mock.patch.object(share, "unit_state", return_value={"LoadState": "not-found"}), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(share.main(["status"]), 0)
            self.assertEqual(share.main(["stop"]), 0)
            self.assertEqual(out.getvalue(), "Not sharing.\nNot sharing.\n")


@unittest.skipUnless(shutil.which("caddy"), "Caddy required (included in Nix checks)")
class ProxyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.folder = root / "data"
        self.folder.mkdir()
        registry.register(root / "registry", "demo/share", "Synthetic share", self.folder)
        store.write_status(self.folder, {"title": "Synthetic share", "tasks": [{"id": "T1", "title": "Test proxy"}]})
        self.backend = server.make_server("127.0.0.1", 0, root / "registry", config.DEFAULTS)
        self.addCleanup(self.backend.server_close)
        threading.Thread(target=self.backend.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(self.backend.shutdown)
        self.upstream_port = self.backend.server_address[1]
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.origin = f"http://127.0.0.1:{self.port}"

    def launch(self, upstream_port=None, config_text=None, ready_status=200):
        """Run Caddy on self.port; by default with the share helper's own config.
        Ready once GET / through it answers ready_status (a multiuser backend answers 401)."""
        upstream_port = upstream_port or self.upstream_port
        path = Path(self.tmp.name) / "Caddyfile"
        path.write_text(config_text or share.caddy_config("127.0.0.1", self.port, upstream_port))
        proc = subprocess.Popen([shutil.which("caddy"), "run", "--config", str(path), "--adapter", "caddyfile"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=dict(os.environ, XDG_DATA_HOME=self.tmp.name, XDG_CONFIG_HOME=self.tmp.name))
        def stop():
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        self.addCleanup(stop)
        deadline = time.monotonic() + 5
        while True:
            try:
                if self.request("GET", "/")[0] == ready_status:
                    return proc
            except (OSError, http.client.HTTPException):
                pass
            if time.monotonic() > deadline or proc.poll() is not None:
                self.fail("Caddy failed to start")
            time.sleep(0.05)

    def serve(self, srv):
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return srv.server_address[1]

    def capture_upstream(self):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), CaptureHandler)
        srv.daemon_threads = True
        srv.seen = []
        return srv, self.serve(srv)

    def multiuser_backend(self):
        """A synthetic multiuser service: one dashboard with an owner-ruling card, one grill-me interview."""
        root = Path(self.tmp.name) / "multi"
        data, talk = root / "data", root / "talk"
        data.mkdir(parents=True)
        talk.mkdir()
        (root / "config.toml").write_text(MULTIUSER_TOML)
        registry.register(root / "registry", "demo/share", "Synthetic multiuser share", data)
        registry.register(root / "registry", "demo/talk", "Synthetic interview", talk)
        # The ruling must point at retained replies, so those come first.
        for rid, user, text in (("r-0001", OWNER, "Deploy now"), ("r-0002", COLLABORATOR, "Wait for review")):
            store.append_reply(data, {"rid": rid, "id": "NOTE", "v": 0, "text": text, "at": OLD,
                                      "staleVersion": False, "author": user})
        store.write_status(data, {"title": "Synthetic multiuser share", "needsYou": [RULING]})
        store.write_status(talk, SYNTHETIC_INTERVIEW)
        backend = server.make_server("127.0.0.1", 0, root / "registry", config.load(root / "config.toml"))
        return root, data, talk, self.serve(backend)

    def raw(self, method, path, headers=(), body=None, port=None):
        """One request over a raw socket, so repeated and odd-case header names go out exactly as written."""
        port = port or self.port
        data = b"" if body is None else json.dumps(body).encode()
        lines = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{port}", "Connection: close"]
        if body is not None:
            lines += ["Content-Type: application/json", f"Content-Length: {len(data)}"]
        lines += [f"{k}: {v}" for k, v in headers]
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + data)
            response = http.client.HTTPResponse(sock)
            response.begin()
            return response.status, response.read()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            conn.request(method, path, body, headers or {})
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_reads_and_contextual_replies_reach_same_backend(self):
        self.launch()
        for path in ("/", "/static/dashboard.js", "/d/demo/share/", "/d/demo/share/state.json"):
            self.assertEqual(self.request("GET", path)[0], 200)
        ref = {"section": "tasks", "id": "T1", "label": "Test proxy"}
        body = json.dumps({"id": "NOTE", "text": "Synthetic LAN message", "context": ref})
        code, result = self.request("POST", "/d/demo/share/reply", body,
                                    {"Origin": self.origin, "Content-Type": "application/json"})
        self.assertEqual(code, 200, result)
        replies = store.read_replies(self.folder)
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["context"], ref)
        self.assertEqual(replies[0]["text"], "Synthetic LAN message")
        share.probe("127.0.0.1", self.upstream_port)

    def test_unexpected_origin_and_host_are_not_forwarded(self):
        self.launch()
        for origin in (None, "http://elsewhere.example", "null"):
            headers = {"Content-Type": "application/json"}
            if origin:
                headers["Origin"] = origin
            self.assertEqual(self.request("POST", "/d/demo/share/reply", '{"id":"NOTE","text":"Hi"}', headers)[0], 403)
        self.assertNotIn(b"Synthetic share", self.request("GET", "/d/demo/share/state.json", headers={"Host": "elsewhere.example"})[1])
        self.assertEqual(store.read_replies(self.folder), [])

    def test_identity_header_never_reaches_the_upstream(self):
        upstream, upstream_port = self.capture_upstream()
        self.launch(upstream_port)
        control = ("X-Synthetic-Control", "kept")
        cases = [("POST", spoof + [("Origin", self.origin), control]) for spoof in SPOOFS]
        cases += [("GET", spoof + [control]) for spoof in SPOOFS]
        for method, headers in cases:
            seen = len(upstream.seen)
            body = {"id": "NOTE", "text": "Synthetic"} if method == "POST" else None
            code, _ = self.raw(method, "/d/demo/share/reply", headers, body)
            self.assertEqual(code, 200, headers)
            self.assertEqual(len(upstream.seen), seen + 1)
            forwarded = upstream.seen[-1]
            self.assertEqual(forwarded["method"], method)
            names = [name.lower() for name, _ in forwarded["headers"]]
            self.assertNotIn(IDENTITY, names, headers)
            self.assertNotIn(IDENTITY, forwarded["raw"].lower())
            for user in (OWNER, COLLABORATOR):
                self.assertNotIn(user, forwarded["raw"])
            values = {name.lower(): value for name, value in forwarded["headers"]}
            self.assertEqual((names.count("host"), names.count("origin")), (1, 1))
            self.assertEqual(values["host"], f"127.0.0.1:{upstream_port}")
            self.assertEqual(values["origin"], f"http://127.0.0.1:{upstream_port}")
            # Other client headers still pass, so the capture would have seen the identity header.
            self.assertEqual(values["x-synthetic-control"], "kept")

    def test_single_user_backend_through_the_proxy_records_no_identity(self):
        self.launch()
        ref = {"section": "tasks", "id": "T1", "label": "Test proxy"}
        bodies = []
        for spoof in SPOOFS:
            code, raw = self.raw("POST", "/d/demo/share/reply", spoof + [("Origin", self.origin)],
                                 {"id": "NOTE", "text": "Synthetic LAN message", "context": ref})
            self.assertEqual(code, 200, raw)
            self.assertIsNone(json.loads(raw)["author"])
            bodies.append(raw)
            code, raw = self.raw("GET", "/d/demo/share/state.json", spoof)
            self.assertEqual(code, 200)
            self.assertIsNone(json.loads(raw)["viewer"]["user"])
            bodies.append(raw)
        replies = store.read_replies(self.folder)
        self.assertEqual(len(replies), len(SPOOFS))
        self.assertEqual({r["author"] for r in replies}, {None})
        stored = [p.read_bytes() for p in Path(self.tmp.name).rglob("*") if p.is_file()]
        for blob in bodies + stored:
            for user in (OWNER, COLLABORATOR):
                self.assertNotIn(user.encode(), blob)

    def test_multiuser_identity_cannot_be_spoofed_through_the_share(self):
        root, data, talk, backend_port = self.multiuser_backend()
        self.launch(backend_port, ready_status=401)
        before = file_digests(root)
        refused = b"authenticated dashboard user required"
        valid, foreign = ("Origin", self.origin), ("Origin", "http://elsewhere.example")
        note = {"id": "NOTE", "text": "Spoofed note"}
        ruling = {"id": "RULE", "v": 1, "text": "Deploy now"}
        archive = {"outcome": "stopped-early"}
        for spoof in SPOOFS:
            for path in ("/d/demo/share/state.json", "/api/dashboards"):
                code, raw = self.raw("GET", path, spoof)
                self.assertEqual(code, 401, (path, spoof))
                self.assertIn(refused, raw)
            for path, body in (("/d/demo/share/reply", note), ("/d/demo/share/reply", ruling),
                               ("/d/demo/talk/discussion/archive", archive)):
                # The backend refuses: Caddy forwarded the POST without any identity.
                code, raw = self.raw("POST", path, spoof + [valid], body)
                self.assertEqual(code, 401, (path, body, spoof))
                self.assertIn(refused, raw)
                # Caddy refuses a foreign Origin itself; the backend never sees it.
                code, raw = self.raw("POST", path, spoof + [foreign], body)
                self.assertEqual(code, 403, (path, body, spoof))
                self.assertEqual(raw, b"unexpected Origin")
        # No reply, ack, ruling answer or archive receipt was written, and no file was added.
        self.assertEqual(file_digests(root), before)
        self.assertFalse((talk / discussions.ARCHIVE).exists())
        self.assertEqual(len(store.read_replies(data)), 2)
        self.assertEqual(store.read_acks(data), [])

        # Control: the same requests straight to the backend carry the identity and are accepted.
        direct = [("X-Dashboard-User", OWNER), ("Origin", f"http://127.0.0.1:{backend_port}")]
        code, raw = self.raw("GET", "/d/demo/share/state.json", direct[:1], port=backend_port)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["viewer"]["user"], OWNER)
        for body in (note, ruling):
            code, raw = self.raw("POST", "/d/demo/share/reply", direct, body, port=backend_port)
            self.assertEqual(code, 200, raw)
            self.assertEqual(json.loads(raw)["author"], OWNER)
        self.assertEqual([r["author"] for r in store.read_replies(data)[2:]], [OWNER, OWNER])
        code, raw = self.raw("POST", "/d/demo/talk/discussion/archive", direct, archive, port=backend_port)
        self.assertEqual(code, 200, raw)
        self.assertEqual(json.loads(raw)["archive"]["author"], OWNER)
        self.assertEqual(json.loads((talk / discussions.ARCHIVE).read_bytes())["author"], OWNER)

    def test_a_trusted_proxy_that_sets_the_identity_still_works(self):
        _, data, _, backend_port = self.multiuser_backend()
        self.launch(backend_port, trusted_proxy_config("127.0.0.1", self.port, backend_port, OWNER))
        # The proxy replaces whatever the client sent.
        for headers in ([], [("X-Dashboard-User", COLLABORATOR)]):
            code, raw = self.raw("GET", "/d/demo/share/state.json", headers)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(raw)["viewer"]["user"], OWNER)
        code, raw = self.raw("POST", "/d/demo/share/reply", [("Origin", self.origin)],
                             {"id": "NOTE", "text": "Through the trusted proxy"})
        self.assertEqual(code, 200, raw)
        self.assertEqual(json.loads(raw)["author"], OWNER)
        self.assertEqual(store.read_replies(data)[-1]["author"], OWNER)

    @unittest.skipUnless(os.environ.get("DASHBOARD_SHARE_SYSTEMD_TESTS") == "1", "opt-in user-systemd lifecycle check")
    def test_systemd_expiry_stop_and_restart(self):
        # Refuse to interfere with a real share started by the operator.
        self.assertEqual(share.unit_state().get("LoadState"), "not-found")
        self.addCleanup(lambda: share.run("systemctl", "--user", "stop", share.UNIT, check=False))
        args = ["start", "--bind", "127.0.0.1", "--port", str(self.port),
                "--upstream-port", str(self.upstream_port), "--duration", "8s"]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(share.main(args), 0)
            self.assertEqual(share.main(["status"]), 0)
            self.assertIn(self.origin, out.getvalue())
            self.assertIn("expires", out.getvalue())
        self.assertEqual(self.request("GET", "/d/demo/share/state.json")[0], 200)
        deadline = time.monotonic() + 15
        while share.unit_state().get("LoadState") != "not-found" and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(share.unit_state().get("LoadState"), "not-found")
        with self.assertRaises(OSError):
            share.probe("127.0.0.1", self.port)
        share.probe("127.0.0.1", self.upstream_port)
        self.assertEqual(share.main(args), 0)
        self.assertEqual(share.main(["stop"]), 0)
        with self.assertRaises(OSError):
            share.probe("127.0.0.1", self.port)
        share.probe("127.0.0.1", self.upstream_port)
