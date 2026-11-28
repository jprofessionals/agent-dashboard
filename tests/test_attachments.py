import base64
import copy
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from agent_dashboard import attachments

PNG = b"\x89PNG\r\n\x1a\nfixture"
JPEG = b"\xff\xd8\xfffixture"


def upload(name="screen.png", data=PNG):
    return {"name": name, "data": base64.b64encode(data).decode("ascii")}


class AttachmentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name).resolve() / "dashboard"
        self.folder.mkdir()
        self.rid = "r-0001"

    def publish(self, uploads=None):
        return attachments.write(self.folder, self.rid, attachments.decode(uploads or [upload()]))

    def path(self, metadata):
        return self.folder / "attachments" / self.rid / metadata[0]["filename"]

    def test_unicode_case_insensitive_names_and_duplicate_bytes_round_trip(self):
        items = self.publish([upload("Skjermbilde æ ø å.PNG"), upload("Copy.png"), upload("Photo.JPEG", JPEG)])
        self.assertEqual(items[0]["filename"], items[1]["filename"])
        self.assertTrue(items[2]["filename"].endswith(".jpg"))
        self.assertEqual(len(list(self.path(items).parent.iterdir())), 2)
        for item, data in zip(items, (PNG, PNG, JPEG)):
            self.assertEqual(attachments.read(self.folder, self.rid, item["filename"], items), (data, item["contentType"]))
        refs = attachments.local_refs(self.folder, "project/main", {"rid": self.rid, "attachments": items})
        self.assertEqual(refs[0]["path"], str(self.path(items)))
        self.assertEqual(refs[0]["url"], "/d/project/main/attachments/r-0001/" + items[0]["filename"])
        self.assertEqual(attachments.decode(None), [])
        self.assertEqual(attachments.decode([]), [])
        self.assertEqual(attachments.write(self.folder, "r-2", []), [])
        self.assertFalse((self.folder / "attachments" / "r-2").exists())

    def test_opaque_files_share_limits_integrity_and_cleanup(self):
        files = [upload("brief.txt", b"hello"), upload("copy.md", b"hello"), upload("README", b"content")]
        items = self.publish(files)
        self.assertEqual(items[0]["filename"], items[1]["filename"])
        self.assertEqual(attachments.read(self.folder, self.rid, items[0]["filename"], items),
                         (b"hello", "application/octet-stream"))
        with mock.patch.object(attachments, "MAX_IMAGE", 4), self.assertRaises(ValueError):
            attachments.decode(files)
        with mock.patch.object(attachments, "MAX_TOTAL", 9), self.assertRaises(ValueError):
            attachments.decode(files)
        self.path(items).write_bytes(b"wrong")
        with self.assertRaises(ValueError):
            attachments.read(self.folder, self.rid, items[0]["filename"], items)
        self.path(items).write_bytes(b"hello")
        attachments.remove(self.folder, self.rid, items)
        self.assertFalse(self.path(items).parent.exists())

    def test_invalid_shapes_names_types_and_signatures(self):
        for value in ({}, "x", [None], [dict(upload(), extra=True)], [upload()] * 6):
            with self.subTest(value=str(value)[:30]), self.assertRaises(ValueError):
                attachments.decode(value)
        for name in ("../x.png", "a/b.png", "a\\b.png", "x\n.png", "\ud800.png", "x\u202e.png", "x" * 121 + ".png"):
            with self.subTest(name=repr(name)), self.assertRaises(ValueError):
                attachments.decode([upload(name)])
        for data in ("data:image/png;base64," + upload()["data"], "%%%%", "é", ""):
            with self.subTest(data=data), self.assertRaises(ValueError):
                attachments.decode([{"name": "x.png", "data": data}])
        for name, data in (("x.png", JPEG), ("x.jpg", PNG), ("x.png", b"<svg/>")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                attachments.decode([upload(name, data)])
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_decoded_per_file_and_total_limits(self):
        # Small patched budgets exercise the exact production checks without large fixtures.
        with mock.patch.object(attachments, "MAX_IMAGE", 18), mock.patch.object(attachments, "MAX_TOTAL", 30):
            self.assertEqual(len(attachments.decode([upload(data=PNG + b"123")])[0][1]), 18)
            with self.assertRaises(ValueError):
                attachments.decode([upload(data=PNG + b"1234")])
            with self.assertRaises(ValueError):
                attachments.decode([upload(data=PNG + b"1"), upload(data=PNG + b"2")])

    def test_existing_directory_is_never_overwritten(self):
        items = self.publish()
        before = self.path(items).read_bytes()
        with self.assertRaises(ValueError):
            self.publish([upload("photo.jpg", JPEG)])
        self.assertEqual(self.path(items).read_bytes(), before)

    def test_unlisted_files_tampering_and_oversized_reads_fail_closed(self):
        items = self.publish()
        with self.assertRaises(ValueError):
            attachments.read(self.folder, self.rid, "../state.json", items)
        self.path(items).write_bytes(b"x" * len(PNG))
        with self.assertRaises(ValueError):
            attachments.read(self.folder, self.rid, items[0]["filename"], items)
        self.path(items).write_bytes(PNG + b"x")
        with self.assertRaises(ValueError):
            attachments.read(self.folder, self.rid, items[0]["filename"], items)
        for key, value in (("filename", "../state.json"), ("size", True), ("contentType", "image/svg+xml"), ("sha256", "x" * 64), ("name", "a.svg")):
            altered = copy.deepcopy(items)
            altered[0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                attachments.validate_metadata(altered)
        with self.assertRaises(ValueError):
            attachments.local_refs(self.folder, "project/main", {"rid": "../outside", "attachments": items})

    def test_symlinks_are_rejected_at_every_boundary(self):
        items = self.publish()
        path = self.path(items)
        for current in (path, path.parent, path.parent.parent, self.folder):
            moved = current.with_name(current.name + "-moved")
            current.rename(moved)
            current.symlink_to(moved, target_is_directory=moved.is_dir())
            with self.subTest(path=current), self.assertRaises(OSError):
                attachments.read(self.folder, self.rid, items[0]["filename"], items)
            current.unlink()
            moved.rename(current)
        attachments.remove(self.folder, self.rid, items)
        store = self.folder / "attachments"
        external = Path(self.tmp.name) / "external"
        external.mkdir()
        store.rmdir()
        store.symlink_to(external, target_is_directory=True)
        with self.assertRaises(OSError):
            self.publish()
        self.assertEqual(list(external.iterdir()), [])

    def test_log_failure_cleanup_and_partial_write_cleanup(self):
        items = self.publish()
        attachments.remove(self.folder, self.rid, items)
        self.assertEqual(list((self.folder / "attachments").iterdir()), [])
        real_write = attachments._write

        def fail(fd, filename, data):
            real_write(fd, filename, data)
            raise OSError("synthetic disk error")

        with mock.patch.object(attachments, "_write", side_effect=fail), self.assertRaises(OSError):
            self.publish()
        self.assertEqual(list((self.folder / "attachments").iterdir()), [])

        # Failure after the rename must also leave no orphan published directory.
        with mock.patch.object(attachments.os, "fsync", side_effect=[None, None, OSError("sync failure")]), self.assertRaises(OSError):
            self.publish()
        self.assertEqual(list((self.folder / "attachments").iterdir()), [])

    def test_cleanup_does_not_follow_replaced_file_or_delete_unowned_files(self):
        items = self.publish()
        path = self.path(items)
        external = Path(self.tmp.name) / "external.png"
        external.write_bytes(PNG)
        path.unlink()
        path.symlink_to(external)
        with self.assertRaises(OSError):
            attachments.remove(self.folder, self.rid, items)
        self.assertEqual(external.read_bytes(), PNG)
        path.unlink()
        path.write_bytes(b"replacement")
        with self.assertRaises(ValueError):
            attachments.remove(self.folder, self.rid, items)
        self.assertEqual(path.read_bytes(), b"replacement")
