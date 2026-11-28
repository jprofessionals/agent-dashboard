"""Synthetic native-filesystem contracts shared by source and installed suites."""

import base64
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import unittest

from agent_dashboard import artifacts, attachments, registry, store

PNG = b"\x89PNG\r\n\x1a\nsynthetic"


class NativeStorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.folder = self.root / "ancestor" / "dashboard"
        self.folder.mkdir(parents=True)
        self.document = self.folder / "design.md"
        self.document.write_bytes(b"# Synthetic design\n")

    def publish(self, **kwargs):
        return artifacts.publish(self.folder, "design", "Synthetic design", self.document, **kwargs)

    def test_registered_through_symlinked_path_is_canonical_and_publishes(self):
        alias = self.root / "alias"
        alias.symlink_to(self.folder.parent, target_is_directory=True)
        entry, _ = registry.register(str(self.root / "registry"), "test/native", "Synthetic",
                                     str(alias / "dashboard"))
        self.assertEqual(entry["dir"], str(self.folder))
        manifest = artifacts.publish(entry["dir"], "design", "Synthetic", "design.md")
        self.assertEqual(artifacts.read_file(entry["dir"], "design", manifest["revision"],
                                           "design.md")[0], self.document.read_bytes())

    def test_ancestor_swapped_for_symlink_after_registration_is_rejected(self):
        entry, _ = registry.register(str(self.root / "registry"), "test/native", "Synthetic",
                                     str(self.folder))
        manifest = self.publish()
        decoded = attachments.decode([{"name": "A.png", "data": base64.b64encode(PNG).decode()}])
        metadata = attachments.write(self.folder, "r-0001", decoded)
        moved = self.root / "moved"
        self.folder.parent.rename(moved)
        self.folder.parent.symlink_to(moved, target_is_directory=True)
        operations = (
            lambda: artifacts.read_file(entry["dir"], "design", manifest["revision"], "design.md"),
            lambda: artifacts.publish(entry["dir"], "second", "Synthetic", "design.md"),
            lambda: attachments.read(entry["dir"], "r-0001", metadata[0]["filename"], metadata),
            lambda: attachments.write(entry["dir"], "r-0002", decoded),
        )
        for operation in operations:
            with self.subTest(operation=operation), self.assertRaises(OSError):
                operation()
        self.assertFalse((moved / "dashboard" / "artifacts" / "second").exists())
        self.assertFalse((moved / "dashboard" / "attachments" / "r-0002").exists())

    def test_absolute_source_through_symlinked_prefix_is_actionable(self):
        alias = self.root / "alias"
        alias.symlink_to(self.folder.parent, target_is_directory=True)
        with self.assertRaises(ValueError) as error:
            artifacts.publish(self.folder, "design", "Synthetic", alias / "dashboard" / "design.md")
        self.assertIn(str(self.folder), str(error.exception))
        self.assertIn("relative", str(error.exception))
        self.assertFalse((self.folder / "artifacts").exists())

    def test_attachment_case_and_unicode_display_names_preserve_bytes(self):
        names = ["A.png", "a.png", "caf\u00e9.png", "cafe\u0301.png"]
        payloads = [PNG + bytes([index]) for index in range(len(names))]
        decoded = attachments.decode([
            {"name": name, "data": base64.b64encode(data).decode()}
            for name, data in zip(names, payloads)
        ])
        metadata = attachments.write(self.folder, "r-0001", decoded)
        self.assertEqual([item["name"] for item in metadata], names)
        self.assertEqual(len({item["filename"] for item in metadata}), len(names))
        for item, expected in zip(metadata, payloads):
            self.assertEqual(attachments.read(self.folder, "r-0001", item["filename"], metadata)[0], expected)

    def test_artifact_case_collisions_fail_cleanly_or_preserve_both_contents(self):
        probe = self.folder / "CaseProbe"
        probe.write_bytes(b"probe")
        case_sensitive = not (self.folder / "caseprobe").exists()
        probe.unlink()
        print(f"Native artifact destination case_sensitive={case_sensitive}", flush=True)
        images = []
        for directory, name, data in (("first", "A.png", PNG + b"A"),
                                      ("second", "a.png", PNG + b"a")):
            path = self.folder / directory / name
            path.parent.mkdir()
            path.write_bytes(data)
            images.append(path)
        if case_sensitive:
            manifest = self.publish(images=images)
            for source in images:
                self.assertEqual(artifacts.read_file(self.folder, "design", manifest["revision"],
                                                     source.name)[0], source.read_bytes())
        else:
            with self.assertRaises(FileExistsError):
                self.publish(images=images)
            self.assertEqual(list((self.folder / "artifacts" / "design").iterdir()), [])

    def test_unicode_artifact_basenames_are_rejected_but_directory_paths_work(self):
        for index, form in enumerate(("NFC", "NFD")):
            name = unicodedata.normalize(form, "caf\u00e9")
            bad = self.folder / (name + ".md")
            bad.write_bytes(b"# Synthetic\n")
            with self.subTest(form=form), self.assertRaises(ValueError):
                artifacts.publish(self.folder, "design", "Synthetic", bad)
            self.assertFalse((self.folder / "artifacts").exists())
            folder = self.root / str(index) / name
            source = folder / name / "design.md"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"# Unicode directories\n")
            manifest = artifacts.publish(folder, "design", "Synthetic", source)
            self.assertEqual(artifacts.read_file(folder, "design", manifest["revision"], "design.md")[0],
                             source.read_bytes())

    def test_folder_lock_excludes_another_process(self):
        child = subprocess.Popen([sys.executable, "-c", """
import sys
from pathlib import Path
from agent_dashboard import store
with store.folder_lock(sys.argv[1]):
    Path(sys.argv[2]).write_text('locked')
    sys.stdin.readline()
""", str(self.folder), str(self.root / "locked")], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        writer = None
        attempted, finished = threading.Event(), threading.Event()
        errors = []

        def append():
            attempted.set()
            try:
                store.append_reply(str(self.folder), {"rid": "r-0001", "text": "synthetic"})
            except Exception as error:
                errors.append(error)
            finally:
                finished.set()

        try:
            deadline = time.monotonic() + 10
            while not (self.root / "locked").exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue((self.root / "locked").exists(), "child did not acquire folder lock")
            writer = threading.Thread(target=append)
            writer.start()
            self.assertTrue(attempted.wait(5))
            self.assertFalse(finished.wait(.2), "append_reply bypassed the other process's folder lock")
            self.assertEqual(store.read_replies(str(self.folder)), [])
            child.communicate("release\n", timeout=10)
            self.assertEqual(child.returncode, 0)
            self.assertTrue(finished.wait(5))
            self.assertEqual(errors, [])
            self.assertEqual(store.read_replies(str(self.folder))[0]["text"], "synthetic")
        finally:
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=5)
            if writer:
                writer.join(timeout=5)
