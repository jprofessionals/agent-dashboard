import contextlib
import copy
import io
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock

from agent_dashboard import __version__, cli, codex_watch, config, doctor, registry, server


class DoctorTest(unittest.TestCase):
    def setUp(self):
        # macOS's default temp root can exceed the Unix socket limit by itself.
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        # doctor looks at the repository it runs in; keep that away from this checkout.
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.tmp.name)
        self.cfg = copy.deepcopy(config.DEFAULTS)
        for patch in (
            mock.patch.dict(os.environ, {"HOME": self.tmp.name, "CODEX_HOME": self.tmp.name + "/codex",
                                       "XDG_CONFIG_HOME": self.tmp.name + "/config",
                                       "XDG_STATE_HOME": self.tmp.name + "/state"}),
            mock.patch.object(doctor.config, "load", return_value=self.cfg),
            mock.patch.object(doctor.shutil, "which", return_value=None),
            mock.patch.object(doctor.sys, "argv", ["__main__.py"]),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def start_server(self):
        srv = server.make_server("127.0.0.1", 0, self.tmp.name + "/registry", self.cfg)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": .01}, daemon=True).start()
        self.cfg["server"]["port"] = srv.server_address[1]
        return srv

    def run_doctor(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli.main(["doctor", *args])
        return code, output.getvalue()

    def test_doctor_reports_unreachable_service_without_traceback(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.cfg["server"]["port"] = sock.getsockname()[1]
            code, output = self.run_doctor()
        self.assertEqual(code, 1)
        self.assertIn("[fail] Configured service unavailable", output)
        self.assertNotIn("Traceback", output)

    def test_doctor_reports_invalid_configured_port_without_traceback(self):
        for port in (-1, 65536):
            with self.subTest(port=port):
                self.cfg["server"]["port"] = port
                code, output = self.run_doctor()
                self.assertEqual(code, 1)
                self.assertIn("configured service port must be between 1 and 65535", output)
                self.assertNotIn("Traceback", output)

    def test_doctor_ok_against_running_test_server(self):
        self.start_server()
        code, output = self.run_doctor()
        self.assertEqual(code, 0, output)
        self.assertIn(f"Service reachable; version {__version__} matches", output)

    def test_multiuser_requires_explicit_identity_and_compares_service_version(self):
        self.cfg["access"] = {"multiuser": True, "users": {"test-reader": {"default": "none"}}}
        self.start_server()
        code, output = self.run_doctor()
        self.assertEqual(code, 1, output)
        self.assertIn("use doctor --user NAME", output)
        code, output = self.run_doctor("--user", "unknown")
        self.assertEqual(code, 1, output)
        self.assertIn("not recognized by the running service", output)
        code, output = self.run_doctor("--user", "test-reader")
        self.assertEqual(code, 0, output)
        self.assertIn(f"version {__version__} matches", output)
        with mock.patch.object(server, "__version__", "0.0.old"):
            code, output = self.run_doctor("--user", "test-reader")
        self.assertEqual(code, 1, output)
        self.assertIn("Service version 0.0.old differs", output)

    def test_doctor_warns_about_capped_project_grants_without_failing(self):
        root = registry.default_root()
        for n in range(23):
            registry.register(root, f"proj/d{n:02}", "Synthetic", self.tmp.name + f"/d{n:02}")
        self.cfg["projects"] = {"proj": {"owning_user": "owner"}}
        self.cfg["access"] = {"multiuser": True, "users": {"owner": {"default": "write"},
                                                           "colleague": {"default": "write"}}}
        self.start_server()
        code, output = self.run_doctor("--user", "owner")
        self.assertEqual(code, 0, output)
        lines = ["[warn] access: colleague no longer writes to proj dashboards through a project or default",
                 "grant; only listed dashboards are writable. To keep write, add:",
                 "  [access.users.colleague.dashboards]"]
        for n in range(20):
            lines += [f'  "proj/d{n:02}" = "write"', "  (Home Manager: services.agent-dashboard.settings.access"
                      f'.users.colleague.dashboards."proj/d{n:02}" = "write";)']
        self.assertIn("\n".join(lines + ["  ... and 3 more", "[ok] Configured URL"]), output)
        self.assertEqual(output.count("no longer writes"), 1)
        self.cfg["access"]["multiuser"] = False
        code, output = self.run_doctor()
        self.assertEqual(code, 0, output)
        self.assertNotIn("no longer writes", output)

    def test_doctor_reports_old_service_version_and_missing_version(self):
        self.start_server()
        with mock.patch.object(server, "__version__", "0.0.old"):
            code, output = self.run_doctor()
        self.assertEqual(code, 1)
        self.assertIn("Service version 0.0.old differs", output)
        original = server.Handler.send

        def legacy(handler, status, data, *args):
            if handler.path == "/api/capabilities":
                data = {"grillMe": 1}
            return original(handler, status, data, *args)

        with mock.patch.object(server.Handler, "send", legacy):
            code, output = self.run_doctor()
        self.assertEqual(code, 1)
        self.assertIn("Service version unknown; upgrade and restart", output)
        self.assertEqual(self.run_doctor()[0], 0)

    def test_doctor_flags_overlong_socket_path(self):
        self.start_server()
        with mock.patch.dict(os.environ, {"CODEX_HOME": self.tmp.name + "/" + "x" * 104}):
            code, output = self.run_doctor()
        self.assertEqual(code, 1)
        self.assertIn("exceeds the portable 103-byte limit", output)

    def test_doctor_reports_where_reply_watchers_run(self):
        self.start_server()
        user = "0::/user.slice/user-1000.slice/user@1000.service/app.slice/"
        cases = (
            (user + "t3code-claude-1.scope", "/usr/bin/systemd-run", "[ok] Reply watchers: start in their own"),
            (user + "t3code-claude-1.scope", None, "[warn] Reply watchers: no systemd user manager"),
            ("0::/", None, "[ok] Reply watchers: start as detached processes"),
        )
        for cgroup, systemd_run, expected in cases:
            with self.subTest(expected=expected), \
                    mock.patch.object(codex_watch, "cgroup", return_value=cgroup), \
                    mock.patch.object(codex_watch.sys, "platform", "linux"), \
                    mock.patch.object(doctor.shutil, "which",
                                      side_effect=lambda name: systemd_run if name == "systemd-run" else None):
                code, output = self.run_doctor()
            self.assertEqual(code, 0, output)
            self.assertIn(expected, output)

    def test_doctor_redacts_home(self):
        self.start_server()
        with mock.patch.object(doctor.sys, "executable", self.tmp.name + "/bin/python"):
            code, output = self.run_doctor()
        self.assertEqual(code, 0, output)
        self.assertNotIn(self.tmp.name, output)
        self.assertIn("~/bin/python", output)
        self.assertIn("~/config/agent-dashboard/config.toml", output)

    def test_home_redaction_preserves_sibling_path(self):
        self.start_server()
        with mock.patch.object(doctor.sys, "executable", self.tmp.name + "-sibling/bin/python"):
            code, output = self.run_doctor()
        self.assertEqual(code, 0, output)
        self.assertIn(self.tmp.name + "-sibling/bin/python", output)

    def test_doctor_fails_for_different_cli_on_path(self):
        self.start_server()
        with mock.patch.object(doctor.sys, "argv", ["/first/bin/agent-dashboard"]), \
                mock.patch.object(doctor.shutil, "which", side_effect=lambda name: "/second/bin/agent-dashboard" if name == "agent-dashboard" else None):
            code, output = self.run_doctor()
        self.assertEqual(code, 1)
        self.assertIn("differs from this CLI", output)

    def test_client_version_timeouts_are_bounded_warnings(self):
        self.start_server()
        with mock.patch.object(doctor.shutil, "which", side_effect=lambda name: "/bin/codex" if name == "codex" else None), \
                mock.patch.object(doctor.subprocess, "run", side_effect=doctor.subprocess.TimeoutExpired("codex", 5)) as run:
            code, output = self.run_doctor()
        self.assertEqual(code, 0, output)
        self.assertIn("--version unavailable (TimeoutExpired)", output)
        self.assertEqual(run.call_args.kwargs["timeout"], 5)
