"""Operator images cross HTTP, retained history and the real agent CLI."""

import base64
import contextlib
import hashlib
import io
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from agent_dashboard import attachments, cli, config, redaction, registry, server, store
from tests.test_artifact_workflow import PNG
from tests import test_server

JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAMCAgICAgMCAgIDAwMDBAYEBAQEBAgGBgUGCQgKCgkICQkKDA8MCgsOCwkJDRENDg8QEBEQCgwSExIQEw8QEBD/"
    "2wBDAQMDAwQDBAgEBAgQCwkLEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBD/wAARCAABAAEDAREAAhEBAxEB/"
    "8QAFAABAAAAAAAAAAAAAAAAAAAACP/EABQQAQAAAAAAAAAAAAAAAAAAAAD/xAAVAQEBAAAAAAAAAAAAAAAAAAAHCf/EABQRAQAAAAAAAAAAAAAAAAAAAAD/"
    "2gAMAwEAAhEDEQA/ADoDFU3/2Q==")


class AttachmentWorkflowTest(unittest.TestCase):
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
        self.folder = os.path.join(os.path.realpath(self.tmp.name), "repo", ".dashboard", "main")
        self.run_cli("register", "--id", "proj/main", "--title", "Main",
                     "--role", "orchestrator", "--goal", "Review screenshots", "--dir", self.folder)
        store.write_status(self.folder, {"tasks": [{"id": "T1", "title": "Review"}], "needsYou": [
            {"id": "PLAN", "v": 2, "ask": "Approve?", "freeText": True,
             "options": [{"label": "Yes"}, {"label": "No"}]},
            {"id": "CHOICE", "v": 1, "ask": "Choose", "freeText": False,
             "options": [{"label": "Yes"}, {"label": "No"}]},
        ]})
        self.srv = server.make_server("127.0.0.1", 0, self.root,
                                      config.load(os.path.join(self.tmp.name, "absent.toml")))
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.port = self.srv.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        self.assertEqual(code, 0, err.getvalue())
        return out.getvalue()

    def image(self, name="screen.png", data=PNG):
        return {"name": name, "data": base64.b64encode(data).decode("ascii")}

    def post(self, body, headers=None):
        return self.req("POST", "/d/proj/main/reply", body,
                        {"Origin": self.origin, "Content-Type": "application/json", **(headers or {})})

    def get(self, path, user="owner"):
        return self.req("GET", path, headers={"X-Dashboard-User": user})

    def configure(self):
        self.srv.app.cfg.update({
            "projects": {"proj": {"owning_user": "owner"}},
            "access": {"multiuser": True, "users": {
                "owner": {"default": "write"},
                "writer": {"projects": {"proj": "write"}, "dashboards": {"proj/main": "write"}},
                "reader": {"projects": {"proj": "read"}},
                "blocked": {"projects": {"proj": "write"}, "dashboards": {"proj/main": "none"}},
            }},
        })

    def test_card_and_image_only_note_retain_exact_bytes_and_cli_paths(self):
        self.configure()
        context = {"section": "tasks", "id": "T1", "label": "Review"}
        for body in ({"id": "PLAN", "v": 2, "text": "Please inspect this"},
                     {"id": "NOTE", "context": context}):
            code, _, saved, _ = self.post(dict(body, attachments=[self.image()]), {"X-Dashboard-User": "writer"})
            self.assertEqual(code, 200)
            reply = store.read_replies(self.folder)[-1]
            self.assertEqual(reply["author"], "writer")
            metadata = reply["attachments"][0]
            digest = hashlib.sha256(PNG).hexdigest()
            self.assertEqual(metadata, {"name": "screen.png", "filename": digest + ".png",
                                        "sha256": digest, "size": len(PNG), "contentType": "image/png"})
            self.assertEqual(saved["attachments"][0], metadata)
            url = f"/d/proj/main/attachments/{reply['rid']}/{metadata['filename']}"
            code, response, _, data = self.get(url, "reader")
            self.assertEqual(code, 200)
            self.assertEqual(data, PNG)
            self.assertEqual(response.getheader("Content-Type"), "image/png")
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
        before = store.read_replies(self.folder)
        for command, flags in (("pending", ()), ("wait", ("--timeout", "0")), ("watch", ("--max", "0"))):
            for full in ((), ("--full",)):
                rows = [json.loads(line) for line in self.run_cli(command, "--id", "proj/main", *flags, *full).splitlines()]
                self.assertEqual(len(rows), 2)
                for row, reply in zip(rows, before):
                    ref = row["attachments"][0]
                    metadata = reply["attachments"][0]
                    self.assertEqual({k: ref[k] for k in metadata}, metadata)
                    self.assertEqual(ref["url"], f"/d/proj/main/attachments/{row['rid']}/{ref['filename']}")
                    self.assertEqual(ref["path"], os.path.join(self.folder, "attachments", row["rid"], ref["filename"]))
                    with open(ref["path"], "rb") as image:
                        self.assertEqual(image.read(), PNG)
                    self.assertNotIn("data", ref)
        self.assertEqual(store.read_replies(self.folder), before)
        self.assertEqual(store.read_acks(self.folder), [])
        self.assertEqual(before[-1]["context"], context)

    def test_other_files_are_downloads_with_original_names_and_cli_paths(self):
        from urllib.parse import quote
        self.configure()
        files = [("design æ.pdf", b"%PDF-1.7 sample"),
                 ("notes.md", b"# Review"), ("example.html", b"<script>alert(1)</script>"),
                 ("vector.svg", b"<svg onload='alert(1)'/>"), ("photo.heic", b"opaque photo")]
        code, _, saved, _ = self.post({"id": "PLAN", "v": 2,
                                      "attachments": [self.image(name, data) for name, data in files]},
                                     {"X-Dashboard-User": "writer"})
        self.assertEqual(code, 200)
        refs = json.loads(self.run_cli("pending", "--id", "proj/main"))["attachments"]
        for ref, (name, data) in zip(refs, files):
            self.assertEqual(ref["contentType"], "application/octet-stream")
            self.assertTrue(ref["filename"].endswith(".bin"))
            with open(ref["path"], "rb") as uploaded:
                self.assertEqual(uploaded.read(), data)
            code, response, _, body = self.get(ref["url"], "reader")
            self.assertEqual(code, 200)
            self.assertEqual(body, data)
            self.assertEqual(response.getheader("Content-Type"), "application/octet-stream")
            self.assertEqual(response.getheader("Content-Disposition"),
                             "attachment; filename*=UTF-8''" + quote(name, safe=""))
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(self.get(ref["url"], "blocked")[0], 404)
        self.assertFalse(saved.get("option"))
        self.assertEqual(store.read_acks(self.folder), [])
        self.assertEqual(self.post({"id": "NOTE", "attachments": [self.image("empty.txt", b"")]},
                                  {"X-Dashboard-User": "writer"})[0], 400)

    def test_image_only_card_does_not_choose_an_approval_option(self):
        code, _, saved, _ = self.post({"id": "PLAN", "v": 2, "attachments": [self.image()]})
        self.assertEqual(code, 200)
        reply = store.read_replies(self.folder)[0]
        self.assertFalse(reply.get("option"))
        self.assertFalse(reply.get("text"))
        self.assertEqual(saved["rid"], reply["rid"])
        self.assertEqual(store.read_acks(self.folder), [])
        self.assertNotIn("status", store.read_status(self.folder)["needsYou"][0])
        self.assertEqual(self.post({"id": "CHOICE", "v": 1, "attachments": [self.image()]})[0], 400)

    def test_jpeg_followup_keeps_context_and_attachment_history(self):
        context = {"section": "tasks", "id": "T1", "label": "Review"}
        code, _, first, _ = self.post({"id": "NOTE", "context": context, "attachments": [self.image()]})
        self.assertEqual(code, 200)
        store.write_status(self.folder, {"needsYou": []})
        code, _, saved, _ = self.post({"id": "NOTE", "inReplyTo": first["rid"],
                                      "attachments": [self.image("photo.jpeg", JPEG)]})
        self.assertEqual(code, 200)
        replies = self.get("/d/proj/main/state.json")[2]["view"]["replies"]
        self.assertEqual(len(replies), 2)
        for reply in replies:
            self.assertEqual(reply["context"], context)
            self.assertEqual(reply["contextState"], "missing")
            self.assertEqual(len(reply["attachments"]), 1)
        self.assertEqual(replies[-1]["inReplyTo"], first["rid"])
        metadata = saved["attachments"][0]
        self.assertEqual(metadata["name"], "photo.jpeg")
        self.assertEqual(metadata["filename"], hashlib.sha256(JPEG).hexdigest() + ".jpg")
        self.assertEqual(metadata["contentType"], "image/jpeg")
        image = self.get(f"/d/proj/main/attachments/{saved['rid']}/{metadata['filename']}")
        self.assertEqual(image[0], 200)
        self.assertEqual(image[3], JPEG)
        self.assertEqual(image[1].getheader("Content-Type"), "image/jpeg")
        self.assertEqual(store.read_acks(self.folder), [])

    def test_acl_origin_and_identity_precede_image_storage(self):
        self.configure()
        body = {"id": "NOTE", "attachments": [self.image()]}
        code, _, saved, _ = self.post(body, {"X-Dashboard-User": "writer"})
        self.assertEqual(code, 200)
        filename = store.read_replies(self.folder)[0]["attachments"][0]["filename"]
        url = f"/d/proj/main/attachments/{saved['rid']}/{filename}"
        with mock.patch.object(attachments, "read", side_effect=AssertionError("read before ACL")):
            for user, expected in ((None, 401), ("unknown", 403), ("blocked", 404)):
                self.assertEqual(self.get(url, user)[0], expected)
        with mock.patch.object(attachments, "decode", side_effect=AssertionError("decode before authorization")), \
                mock.patch.object(attachments, "write", side_effect=AssertionError("write before authorization")):
            for headers, expected in (({}, 401), ({"X-Dashboard-User": "unknown"}, 403),
                                      ({"X-Dashboard-User": "blocked"}, 404),
                                      ({"X-Dashboard-User": "reader"}, 403),
                                      ({"X-Dashboard-User": "writer", "Origin": "http://evil"}, 403)):
                self.assertEqual(self.post(body, headers)[0], expected)
        self.srv.app.cfg["access"]["users"]["reader"]["dashboards"] = {"proj/main": "none"}
        self.assertEqual(self.get(url, "reader")[0], 404)
        self.assertEqual(len(store.read_replies(self.folder)), 1)

    def test_invalid_images_validate_before_any_write(self):
        invalid = [[self.image(), self.image("bad.png", b"<svg/>")],
                   [self.image("bad.png", b"not an image")],
                   [{"name": "screen.png", "data": "data:image/png;base64,AAAA"}],
                   [self.image("../screen.png")], [self.image()] * 6,
                   [self.image(data=b"x" * (10 * 1024 * 1024 + 1))]]
        for images in invalid:
            with self.subTest(names=[image["name"] for image in images]), \
                    mock.patch.object(attachments, "write", side_effect=AssertionError("wrote invalid request")):
                self.assertIn(self.post({"id": "NOTE", "attachments": images})[0], (400, 413))
        self.assertEqual(store.read_replies(self.folder), [])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "attachments")))

    # Synthetic names matching the shared rules: an assignment, a GitHub-style
    # token and a Bearer value. Whole names are asserted absent from the body,
    # whose pattern sources do contain words like "password".
    SECRET_NAMES = ("password=Tr0ub4dor-not-real.png", "token: hunter2-not-real.txt",
                    "ghp_" + "a" * 36 + ".pdf", "Bearer abc.def-not-real.md")

    def assert_name_refused(self, code, data, raw, names):
        self.assertEqual(code, 422, data)
        self.assertEqual((data["ok"], data["field"], data["patterns"]), (False, "attachment", redaction.PATTERNS))
        self.assertEqual(data["error"], "attachment name looks like a secret: not stored. Rename or remove the file.")
        for name in names:
            self.assertNotIn(name.encode(), raw)
            self.assertNotIn(json.dumps(name).encode(), raw)

    def test_secret_attachment_names_are_refused_before_any_write(self):
        # #15: an image or other file whose display name matches the shared
        # rules refuses the whole reply, even when only the last name matches.
        self.configure()
        clean = [self.image(), self.image("design æ.pdf", b"%PDF-1.7 sample")]
        for name in self.SECRET_NAMES:
            data = PNG if name.endswith(".png") else b"opaque bytes"
            for body in ({"id": "NOTE", "attachments": clean + [self.image(name, data)]},
                         {"id": "PLAN", "v": 2, "text": "See the files", "option": "Yes",
                          "attachments": [self.image(name, data)]},
                         {"id": "NOTE", "context": {"section": "tasks", "id": "T1", "label": "Review"},
                          "attachments": [self.image(name, data)] + clean}):
                stderr = io.StringIO()
                with self.subTest(name=name, card=body["id"], last=body["attachments"][-1]["name"] == name), \
                        mock.patch.object(attachments, "write", side_effect=AssertionError("wrote refused names")), \
                        mock.patch.object(store, "append_reply", side_effect=AssertionError("logged refused reply")), \
                        self.assertNoLogs(level="DEBUG"), contextlib.redirect_stderr(stderr):
                    code, _, d, raw = self.post(body, {"X-Dashboard-User": "writer"})
                    self.assert_name_refused(code, d, raw, [name])
                self.assertNotIn(name, stderr.getvalue())
        self.assertEqual(store.read_replies(self.folder), [])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "attachments")))
        # Five files, every name but the last ordinary: still nothing written.
        last = [self.image(f"shot-{i}.png") for i in range(4)] + [self.image(self.SECRET_NAMES[0])]
        code, _, d, raw = self.post({"id": "NOTE", "attachments": last}, {"X-Dashboard-User": "writer"})
        self.assert_name_refused(code, d, raw, [self.SECRET_NAMES[0]])
        self.assertEqual(store.read_replies(self.folder), [])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "attachments")))
        # The corrected resubmission is stored under its original names.
        fixed = last[:4] + [self.image("renamed.png")]
        code, _, saved, _ = self.post({"id": "NOTE", "attachments": fixed}, {"X-Dashboard-User": "writer"})
        self.assertEqual(code, 200, saved)
        self.assertEqual([a["name"] for a in saved["attachments"]], [f["name"] for f in fixed])
        self.assertEqual(len(store.read_replies(self.folder)), 1)

    def test_malformed_attachments_keep_400_when_a_name_also_matches(self):
        # Shape, base64, size and signature checks run before the name check,
        # so a submission that is both malformed and secret-named gets the 400.
        secret = self.SECRET_NAMES[0]
        malformed = [{"name": secret, "data": base64.b64encode(PNG).decode()},
                     [{"name": secret}],
                     [{"name": secret, "data": "not base64!"}],
                     [self.image(secret, b"x" * (10 * 1024 * 1024 + 1))],
                     [self.image(secret, b"not a png")],
                     [self.image(secret)] * 6,
                     # The whole list is validated before any name is checked:
                     # a later malformed item wins over an earlier matching name.
                     [self.image(secret), self.image("ok.png", b"not a png")],
                     [self.image(secret), {"name": "ok.txt", "data": "not base64!"}]]
        for images in malformed:
            with self.subTest(shape=type(images).__name__, n=len(images)), \
                    mock.patch.object(attachments, "write", side_effect=AssertionError("wrote invalid request")):
                code, _, d, _ = self.post({"id": "NOTE", "attachments": images})
                self.assertEqual(code, 400, d)
                self.assertNotIn("field", d)
                self.assertNotIn("patterns", d)
        self.assertEqual(store.read_replies(self.folder), [])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "attachments")))
        # Reply text is checked before the names: a secret in both reports the text.
        code, _, d, _ = self.post({"id": "NOTE", "text": "password=hunter2-not-real",
                                   "attachments": [self.image(secret)]})
        self.assertEqual((code, d["field"]), (422, "text"))
        # So is a note's context.
        code, _, d, _ = self.post({"id": "NOTE", "context": {"section": "tasks", "id": "T1",
                                                             "label": "password=hunter2-not-real"},
                                   "attachments": [self.image(secret)]})
        self.assertEqual((code, d["field"]), (422, "context"))
        self.assertEqual(store.read_replies(self.folder), [])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "attachments")))

    def test_ordinary_attachment_names_keep_their_original_download_names(self):
        # Keyword-only and Norwegian names are not credentials: no ":" or "="
        # value after the key, no token format, no value after "Bearer".
        from urllib.parse import quote
        groups = [[("design æ.pdf", b"%PDF-1.7 sample"), ("rapport_økonomi.pdf", b"%PDF-1.7 rapport"),
                   ("token.txt", b"just a word"), ("client_secret.json", b"{}"), (".env", b"EMPTY")],
                  [("key.pem", b"public key"), ("id_rsa", b"placeholder"), ("Bearer.pdf", b"%PDF-1.7"),
                   ("password_reset_flow.png", PNG)]]
        for files in groups:
            code, _, saved, _ = self.post({"id": "NOTE", "attachments": [self.image(n, d) for n, d in files]})
            self.assertEqual(code, 200, saved)
            self.assertEqual([a["name"] for a in saved["attachments"]], [n for n, _ in files])
            for meta, (name, data) in zip(saved["attachments"], files):
                self.assertEqual(meta["filename"], hashlib.sha256(data).hexdigest() + os.path.splitext(meta["filename"])[1])
                code, response, _, body = self.get(f"/d/proj/main/attachments/{saved['rid']}/{meta['filename']}")
                self.assertEqual((code, body), (200, data))
                if meta["contentType"] == "application/octet-stream":
                    self.assertEqual(response.getheader("Content-Disposition"),
                                     "attachment; filename*=UTF-8''" + quote(name, safe=""))
        self.assertEqual(len(store.read_replies(self.folder)), 2)

    def test_stored_secret_names_stay_unchanged_and_cli_masks_them(self):
        # Names stored before #15 are not rewritten; the CLI keeps masking them.
        name = self.SECRET_NAMES[0]
        digest = hashlib.sha256(PNG).hexdigest()
        meta = {"name": name, "filename": digest + ".png", "sha256": digest, "size": len(PNG),
                "contentType": "image/png"}
        store.append_reply(self.folder, {"rid": "r-0001", "id": "NOTE", "v": 0, "text": "", "at": store.now_iso(),
                                         "staleVersion": False, "attachments": [meta]})
        for cmd in ("pending", "wait", "watch"):
            for full in (False, True):
                with self.subTest(cmd=cmd, full=full):
                    out = self.run_cli(cmd, "--id", "proj/main", *(["--full"] if full else []))
                    self.assertNotIn("Tr0ub4dor", out)
                    items = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
                    self.assertEqual([item["rid"] for item in items], ["r-0001"])
                    self.assertIn("[REDACTED]", items[0]["attachments"][0]["name"])
        self.assertEqual(store.read_replies(self.folder)[0]["attachments"][0]["name"], name)

    def test_legacy_secret_names_are_masked_in_state_json_and_the_download_name(self):
        # #18: the suggested download name follows state.json; bytes, MIME and route do not change.
        files = test_server.seed_legacy_replies(self.folder)[0]["attachments"]
        before = test_server.file_digests(self.folder)
        bin_meta, png_meta = files
        self.assertEqual((bin_meta["contentType"], png_meta["contentType"]), ("application/octet-stream", "image/png"))
        code, response, _, body = self.get(f"/d/proj/main/attachments/r-0001/{bin_meta['filename']}")
        self.assertEqual((code, body), (200, b"legacy bytes\n"))
        self.assertEqual(response.getheader("Content-Type"), "application/octet-stream")
        self.assertEqual(response.getheader("Content-Disposition"), "attachment; filename*=UTF-8''%5BREDACTED%5D")
        self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
        code, response, _, body = self.get(f"/d/proj/main/attachments/r-0001/{png_meta['filename']}")
        self.assertEqual((code, body), (200, PNG))
        self.assertEqual(response.getheader("Content-Type"), "image/png")
        self.assertIsNone(response.getheader("Content-Disposition"))
        code, _, d, raw = self.get("/d/proj/main/state.json")
        self.assertEqual(code, 200)
        reply = d["view"]["replies"][0]
        self.assertEqual(reply["attachments"], [dict(f, name="[REDACTED]") for f in files])
        self.assertIs(reply["redacted"], True)
        for leak in ("bin-not-real", "png-not-real"):
            self.assertNotIn(leak.encode(), raw)
        self.assertEqual(test_server.file_digests(self.folder), before)
        # The CLI still validates the stored metadata and masks the names itself.
        refs = json.loads(self.run_cli("pending", "--id", "proj/main").splitlines()[0])["attachments"]
        self.assertEqual([r["filename"] for r in refs], [f["filename"] for f in files])
        self.assertTrue(all("[REDACTED]" in r["name"] for r in refs))
        self.assertEqual(store.read_replies(self.folder)[0]["attachments"], files)

    def test_append_sync_failure_preserves_retained_reply_images(self):
        append = store.append_reply

        def append_then_fail(folder, item):
            append(folder, item)
            raise OSError("synthetic fsync failure after append")

        with mock.patch.object(store, "append_reply", side_effect=append_then_fail):
            self.assertEqual(self.post({"id": "NOTE", "attachments": [self.image()]})[0], 500)
        replies = store.read_replies(self.folder)
        self.assertEqual(len(replies), 1)
        reply = replies[0]
        metadata = reply["attachments"][0]
        image = self.get(f"/d/proj/main/attachments/{reply['rid']}/{metadata['filename']}")
        self.assertEqual(image[0], 200)
        self.assertEqual(image[3], PNG)

    def test_append_failure_cleans_images_and_unreferenced_files_are_hidden(self):
        with mock.patch.object(store, "append_reply", side_effect=OSError("disk full")):
            self.assertEqual(self.post({"id": "NOTE", "attachments": [self.image()]})[0], 500)
        self.assertEqual(store.read_replies(self.folder), [])
        parent = os.path.join(self.folder, "attachments")
        self.assertEqual(os.listdir(parent), [])
        code, _, saved, _ = self.post({"id": "NOTE", "attachments": [self.image()]})
        self.assertEqual(code, 200)
        metadata = store.read_replies(self.folder)[0]["attachments"][0]
        base = f"/d/proj/main/attachments/{saved['rid']}/"
        actual = os.path.join(parent, saved["rid"], metadata["filename"])
        with open(os.path.join(parent, saved["rid"], "unlisted.png"), "wb") as f:
            f.write(PNG)
        for suffix in ("unlisted.png", "../replies.jsonl", "%2e%2e/replies.jsonl", metadata["filename"] + "/extra"):
            self.assertEqual(self.get(base + suffix)[0], 404)
        self.assertEqual(self.get(base.replace(saved["rid"], "r-9999") + metadata["filename"])[0], 404)
        with open(actual, "wb") as f:
            f.write(PNG + b"tampered")
        self.assertEqual(self.get(base + metadata["filename"])[0], 404)
        os.unlink(actual)
        outside = os.path.join(self.tmp.name, "outside.png")
        with open(outside, "wb") as f:
            f.write(PNG)
        os.symlink(outside, actual)
        self.assertEqual(self.get(base + metadata["filename"])[0], 404)


if __name__ == "__main__":
    unittest.main()
