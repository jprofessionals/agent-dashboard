import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from agent_dashboard import artifacts


class ArtifactsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name).resolve() / "dashboard"
        self.folder.mkdir()
        self.document = self.source("notes/design.md", b"# Design\nCaf\xc3\xa9\n")
        self.png = self.source("images/mock.png", b"\x89PNG\r\n\x1a\nfixture")
        self.jpeg = self.source("images/photo.jpg", b"\xff\xd8\xfffixture")

    def source(self, name, data):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def publish(self, **kwargs):
        return artifacts.publish(self.folder, "design", "Design proposal",
                                 self.document, **kwargs)

    def bundle(self, manifest):
        return self.folder / "artifacts" / "design" / manifest["revision"]

    def read(self, manifest, filename):
        return artifacts.read_file(self.folder, "design", manifest["revision"], filename)

    def test_bundle_copies_nested_sources_and_has_content_derived_identity(self):
        manifest = self.publish(images=[self.png, self.jpeg], status="Draft",
                                back_to="/d/project/main/#card-decision")
        unsigned = dict(manifest)
        revision = unsigned.pop("revision")
        encoded = json.dumps(unsigned, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":")).encode("utf-8")
        self.assertEqual(revision, hashlib.sha256(encoded).hexdigest())
        self.assertEqual(manifest["images"], ["mock.png", "photo.jpg"])
        self.assertEqual(artifacts.read_manifest(self.folder, "design", revision), manifest)
        for source, expected_type in ((self.document, "text/markdown; charset=utf-8"),
                                      (self.png, "image/png"), (self.jpeg, "image/jpeg")):
            original = source.read_bytes()
            source.unlink()
            self.assertEqual(self.read(manifest, source.name), (original, expected_type))

    def test_idempotent_and_new_revisions_preserve_original(self):
        first = self.publish()
        path = self.bundle(first) / "manifest.json"
        before = path.stat().st_mtime_ns
        self.assertEqual(self.publish(), first)
        self.assertEqual(path.stat().st_mtime_ns, before)
        self.document.write_text("# Changed", encoding="utf-8")
        second = self.publish()
        self.assertNotEqual(first["revision"], second["revision"])
        self.assertTrue(self.read(first, "design.md")[0].startswith(b"# Design"))
        self.assertEqual(self.read(second, "design.md")[0], b"# Changed")

    def test_concurrent_identical_publishers_reuse_one_complete_revision(self):
        barrier = threading.Barrier(4)
        results, errors = [], []

        def run():
            barrier.wait()
            try:
                results.append(self.publish(images=[self.png]))
            except Exception as error:
                errors.append(error)

        threads = [threading.Thread(target=run) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 4)
        self.assertTrue(all(result == results[0] for result in results))
        self.assertEqual(len(list((self.folder / "artifacts" / "design").iterdir())), 1)
        self.assertEqual(self.read(results[0], "mock.png")[0], self.png.read_bytes())

    def test_invalid_names_paths_and_extensions_write_nothing(self):
        for name in ("../escape", ".hidden", "Upper", "x" * 41, "name\n", None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                artifacts.publish(self.folder, name, "Title", self.document)
        external = Path(self.tmp.name) / "outside.md"
        external.write_text("outside")
        for source in (external, "../outside.md", "notes/../notes/design.md",
                       self.source("hidden/.design.md", b"x"),
                       self.source("wrong.html", b"x"),
                       self.source("UPPER.MD", b"x")):
            with self.subTest(source=source), self.assertRaises(ValueError):
                artifacts.publish(self.folder, "design", "Title", source)
        self.assertFalse((self.folder / "artifacts").exists())

    def test_source_symlinks_and_special_files_are_rejected(self):
        (self.folder / "linked.md").symlink_to(self.document)
        (self.folder / "linked-dir").symlink_to(self.document.parent, target_is_directory=True)
        os.mkfifo(self.folder / "pipe.md")
        for source in ("linked.md", "linked-dir/design.md", "pipe.md", "notes"):
            with self.subTest(source=source), self.assertRaises((ValueError, OSError)):
                artifacts.publish(self.folder, "design", "Title", source)
        self.assertFalse((self.folder / "artifacts").exists())

    def test_duplicate_basenames_and_count_limit_are_rejected(self):
        duplicate = self.source("other/mock.png", self.png.read_bytes())
        for images in ([self.png, duplicate], [self.png] * 13):
            with self.assertRaises(ValueError):
                self.publish(images=images)
        self.assertFalse((self.folder / "artifacts").exists())

    def test_utf8_and_image_signatures_are_checked(self):
        self.document.write_bytes(b"\xff")
        with self.assertRaises(ValueError):
            self.publish()
        self.document.write_bytes(b"# Valid")
        for image in (self.png, self.jpeg):
            image.write_bytes(b"<svg>wrong format</svg>")
            with self.subTest(image=image), self.assertRaises(ValueError):
                self.publish(images=[image])

    def test_per_file_and_total_limits_are_enforced_before_publication(self):
        self.document.write_bytes(b"x" * (artifacts.MAX_DOCUMENT + 1))
        with self.assertRaises(ValueError):
            self.publish()
        self.document.write_bytes(b"# Valid")
        with self.png.open("wb") as stream:
            stream.write(b"\x89PNG\r\n\x1a\n")
            stream.truncate(artifacts.MAX_IMAGE + 1)
        with self.assertRaises(ValueError):
            self.publish(images=[self.png])
        self.png.write_bytes(b"\x89PNG\r\n\x1a\nfixture")
        # A small configured limit exercises aggregation without a large fixture.
        with mock.patch.object(artifacts, "MAX_TOTAL", 20):
            with self.assertRaises(ValueError):
                self.publish(images=[self.png])
        self.assertFalse((self.folder / "artifacts").exists())

    def test_metadata_and_back_link_are_strict(self):
        for kwargs in ({"title": "x" * 201}, {"status": "x" * 201},
                       {"title": ""}, {"title": " Title "},
                       {"title": "\ud800"}, {"back_to": "https://example.org/"},
                       {"back_to": "//example.org/d/p/d/"},
                       {"back_to": "/d/p/d/?secret=x"},
                       {"back_to": "/d/p/d/#card-" + "x" * 41},
                       {"back_to": "/d/p/d/\n"}, {"back_to": None}):
            arguments = dict(title="Title", status="", back_to="")
            arguments.update(kwargs)
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                artifacts.publish(self.folder, "design", document=self.document, **arguments)
        self.assertFalse((self.folder / "artifacts").exists())

    def test_unpublished_file_and_request_traversal_are_rejected(self):
        manifest = self.publish()
        (self.bundle(manifest) / "files" / "unlisted.md").write_text("private")
        for filename in ("unlisted.md", "../manifest.json", ".hidden", "design.md\n"):
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                self.read(manifest, filename)
        for name, revision in (("../design", manifest["revision"]), ("design", "../revision"),
                               ("design", manifest["revision"].upper())):
            with self.assertRaises(ValueError):
                artifacts.read_manifest(self.folder, name, revision)

    def test_tampered_file_is_rejected_and_cannot_be_repaired_by_republish(self):
        manifest = self.publish()
        path = self.bundle(manifest) / "files" / "design.md"
        path.write_bytes(b"x" * manifest["files"]["design.md"]["size"])
        with self.assertRaises(ValueError):
            self.read(manifest, "design.md")
        with self.assertRaises(ValueError):
            self.publish()
        self.assertTrue(path.read_bytes().startswith(b"x"))

    def test_manifest_tampering_and_malformed_shapes_are_rejected(self):
        manifest = self.publish()
        path = self.bundle(manifest) / "manifest.json"
        for update in ({"title": "Replaced"}, {"files": {"../../private": {}}},
                       {"title": []}, {"status": {}}, {"backTo": []},
                       {"document": []}, {"images": [None]}, {"images": {}},
                       {"files": []}, {"files": {"design.md": None}},
                       {"files": {"design.md": {"size": True, "sha256": "x" * 64,
                                                  "contentType": "text/markdown; charset=utf-8"}}},
                       {"schema": True}, {"backTo": "javascript:alert(1)"}):
            altered = dict(manifest)
            altered.update(update)
            path.write_text(json.dumps(altered), encoding="utf-8")
            with self.subTest(update=update), self.assertRaises(ValueError):
                artifacts.read_manifest(self.folder, "design", manifest["revision"])
            with self.assertRaises(ValueError):
                self.read(manifest, "design.md")
        path.write_bytes(b"x" * (artifacts.MAX_MANIFEST + 1))
        with self.assertRaises(ValueError):
            artifacts.read_manifest(self.folder, "design", manifest["revision"])
        for content in (b"null", b"[]", b"{}", b"{", b"\xff", b"[" * 1500):
            path.write_bytes(content)
            with self.subTest(content=content[:20]), self.assertRaises(ValueError):
                artifacts.read_manifest(self.folder, "design", manifest["revision"])

    def test_stored_symlinks_are_rejected_at_every_boundary(self):
        manifest = self.publish()
        bundle = self.bundle(manifest)
        original = bundle / "files" / "design.md"
        original.unlink()
        original.symlink_to(self.document)
        with self.assertRaises(OSError):
            self.read(manifest, "design.md")
        original.unlink()
        original.write_bytes(self.document.read_bytes())
        for path in (bundle / "manifest.json", bundle / "files", bundle,
                     bundle.parent, bundle.parent.parent):
            moved = path.with_name(path.name + "-moved")
            path.rename(moved)
            path.symlink_to(moved, target_is_directory=moved.is_dir())
            with self.subTest(path=path), self.assertRaises(OSError):
                self.read(manifest, "design.md")
            path.unlink()
            moved.rename(path)

    def test_publish_store_symlink_does_not_write_to_its_target(self):
        external = Path(self.tmp.name) / "external"
        external.mkdir()
        (self.folder / "artifacts").symlink_to(external, target_is_directory=True)
        with self.assertRaises(OSError):
            self.publish()
        self.assertEqual(list(external.iterdir()), [])

    def test_failed_publication_leaves_no_revision_or_temporary_directory(self):
        real_write = artifacts._write

        def fail_manifest(fd, filename, data):
            if filename == "manifest.json":
                raise OSError("synthetic write failure")
            real_write(fd, filename, data)

        with mock.patch.object(artifacts, "_write", side_effect=fail_manifest):
            with self.assertRaises(OSError):
                self.publish(images=[self.png])
        self.assertEqual(list((self.folder / "artifacts" / "design").iterdir()), [])
        manifest = self.publish(images=[self.png])
        self.assertEqual(self.read(manifest, "mock.png")[0], self.png.read_bytes())


if __name__ == "__main__":
    unittest.main()
