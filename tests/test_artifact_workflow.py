"""Published designs cross the real CLI/HTTP boundary and dashboard ACL."""

import base64
import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from agent_dashboard import access, artifacts, cli, config, registry, server, store
from tests import test_server

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jP1sAAAAASUVORK5CYII=")


class ArtifactWorkflowTest(unittest.TestCase):
    req = test_server.ServerTest.req

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {
            "XDG_STATE_HOME": os.path.join(self.tmp.name, "state"),
            "XDG_CONFIG_HOME": os.path.join(self.tmp.name, "config"),
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = registry.default_root()
        self.folder = os.path.join(os.path.realpath(self.tmp.name), "repo", ".dashboard", "product-owner")
        self.run_cli("register", "--id", "proj/product-owner", "--title", "PO",
                     "--role", "product-owner", "--goal", "Review design", "--dir", self.folder)
        self.document = os.path.join(self.folder, "brief.md")
        with open(self.document, "w") as f:
            f.write("# Frozen design\n\n<script>alert(1)</script>\n\n[bad](javascript:alert)\n")
        os.mkdir(os.path.join(self.folder, "mockups"))
        with open(os.path.join(self.folder, "mockups", "list.png"), "wb") as f:
            f.write(PNG)
        with open(os.path.join(self.folder, "private.md"), "w") as f:
            f.write("Never selected")
        store.write_status(self.folder, {"needsYou": [{"id": "PLAN", "v": 1, "ask": "Approve?"}]})
        cfg = config.load(os.path.join(self.tmp.name, "absent.toml"))
        self.srv = server.make_server("127.0.0.1", 0, self.root, cfg)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        self.assertEqual(code, 0, err.getvalue())
        return out.getvalue()

    def publish(self):
        return json.loads(self.run_cli(
            "artifact", "publish", "--id", "proj/product-owner", "--name", "my-items",
            "--title", "My items", "--document", self.document,
            "--image", os.path.join(self.folder, "mockups", "list.png"),
            "--status", "Conceptual — not implemented", "--back-to", "/d/proj/main/#card-PLAN"))

    def configure(self):
        self.srv.app.cfg.update({
            "projects": {"proj": {"owning_user": "owner"}},
            "access": {"multiuser": True, "users": {
                "owner": {"default": "write"},
                "collaborator": {"projects": {"proj": "write"}},
                "reader": {"projects": {"proj": "read"}},
                "blocked": {"projects": {"proj": "write"},
                            "dashboards": {"proj/product-owner": "none"}},
            }},
        })

    def get(self, path, user="owner"):
        return self.req("GET", path, headers={"X-Dashboard-User": user})

    def test_cli_publication_card_reference_and_frozen_http_bytes(self):
        before = store.read_status(self.folder)
        result = self.publish()
        self.assertEqual(self.publish(), result)
        self.assertEqual(store.read_status(self.folder), before)
        self.assertEqual(store.read_acks(self.folder), [])
        self.assertEqual(store.read_replies(self.folder), [])
        card = dict(before["needsYou"][0], artifacts=[result["artifact"]])
        status_path = os.path.join(self.tmp.name, "status.json")
        with open(status_path, "w") as f:
            json.dump({"needsYou": [card]}, f)
        self.run_cli("status", "--id", "proj/product-owner", status_path)
        base = result["url"]
        self.assertTrue(base.startswith("/d/proj/product-owner/artifacts/"))
        code, response, _, raw = self.get(base)
        self.assertEqual(code, 200)
        self.assertIn("text/html", response.getheader("Content-Type"))
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertIn("nosniff", response.getheader("X-Content-Type-Options"))
        self.assertIn("frame-ancestors 'none'", response.getheader("Content-Security-Policy"))
        self.assertIn(b"Frozen design", raw)
        self.assertNotIn(b"<script>", raw)
        self.assertNotIn(b'href="javascript:', raw)
        self.assertIn(b'/d/proj/main/#card-PLAN', raw)
        self.assertIn((base + "files/list.png").encode(), raw)
        self.assertEqual(self.get(base + "files/list.png")[3], PNG)
        download = self.get(base + "files/brief.md")
        self.assertEqual(download[0], 200)
        self.assertIn("attachment", download[1].getheader("Content-Disposition"))
        self.assertEqual(self.get(base.rstrip("/"))[1].getheader("Location"), base)
        with open(self.document, "w") as f:
            f.write("# Changed design\n")
        self.assertIn(b"Frozen design", self.get(base)[3])
        newer = self.publish()
        self.assertNotEqual(result["revision"], newer["revision"])
        self.assertIn(b"Changed design", self.get(newer["url"])[3])
        self.assertIn(b"Frozen design", self.get(base)[3])

    def test_destination_dashboard_acl_applies_to_page_image_and_download(self):
        result = self.publish()
        self.configure()
        base = result["url"]
        paths = [base, base.rstrip("/"), base + "files/list.png", base + "files/brief.md"]
        # Reading is enough: the collaborator's project write is capped to read here (#46).
        self.assertEqual(access.explain(self.srv.app.cfg, "collaborator", "proj/product-owner"), ("read", "capped"))
        for user in ("owner", "collaborator", "reader"):
            for path in paths:
                with self.subTest(user=user, path=path):
                    self.assertIn(self.get(path, user)[0], (200, 308))
        for user, code in ((None, 401), ("unknown", 403), ("blocked", 404)):
            with mock.patch.object(artifacts, "read_manifest", side_effect=AssertionError("read before ACL")):
                for path in paths:
                    self.assertEqual(self.get(path, user)[0], code)
        # Repeated requests must enforce new overrides, including previously read images.
        self.srv.app.cfg["access"]["users"]["collaborator"]["dashboards"] = {"proj/product-owner": "none"}
        for path in paths:
            self.assertEqual(self.get(path, "collaborator")[0], 404)

    def test_only_selected_named_files_are_exposed_and_tampering_fails_closed(self):
        result = self.publish()
        base = result["url"]
        for suffix in ("files/private.md", "manifest.json", "files/../manifest.json",
                       "files/%2e%2e/private.md", "files/mockups/list.png", "files/list.png/extra"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.get(base + suffix)[0], 404)
        image = os.path.join(self.folder, "artifacts", "my-items", result["revision"], "files", "list.png")
        with open(image, "wb") as f:
            f.write(PNG + b"changed")
        self.assertEqual(self.get(base + "files/list.png")[0], 404)
        self.assertEqual(self.get(base + "files/brief.md")[0], 200)


if __name__ == "__main__":
    unittest.main()
