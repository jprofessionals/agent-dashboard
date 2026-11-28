from datetime import datetime, timedelta, timezone
import json
import os
import tempfile
import unittest
from unittest import mock

from agent_dashboard import __version__, delivery, registry


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.tmp.name})
        patch.start()
        self.addCleanup(patch.stop)
        self.entry = {"id": "test/main", "dir": self.tmp.name + "/data"}

    def test_checking_files_alone_is_not_delivery_availability(self):
        self.assertIsNone(delivery.read(self.entry))

    def test_dead_or_stale_worker_is_not_listening(self):
        watcher = delivery.Watcher(self.entry, "codex", None)
        for change in ({"pid": -1}, {"checkedAt": (datetime.now(timezone.utc)-timedelta(seconds=31)).isoformat()}):
            with self.subTest(change=change):
                watcher.update()
                with open(watcher.path, "w") as f:
                    json.dump(dict(watcher.record, **change), f)
                self.assertEqual(delivery.read(self.entry)["state"], "unavailable")

    def test_deadline_is_expired_and_session_has_no_deadline(self):
        delivery.Watcher(self.entry, "claude", 0)
        self.assertEqual(delivery.read(self.entry)["state"], "expired")
        watcher = delivery.Watcher(self.entry, "claude", None)
        watcher.update()
        self.assertEqual(delivery.read(self.entry)["state"], "listening")
        self.assertIsNone(delivery.read(self.entry)["expiresAt"])

    def test_worker_version_mismatch_and_legacy_receipt_are_not_available(self):
        watcher = delivery.Watcher(self.entry, "claude", None)
        watcher.update()
        self.assertEqual(delivery.read(self.entry)["workerVersion"], __version__)
        for version in ("0.0.previous", None):
            with self.subTest(version=version):
                record = dict(watcher.record)
                if version is None:
                    record.pop("workerVersion")
                else:
                    record["workerVersion"] = version
                with open(watcher.path, "w") as out:
                    json.dump(record, out)
                observed = delivery.read(self.entry)
                self.assertEqual(observed["state"], "unavailable")
                self.assertIn("stop and re-arm", observed["reason"])
                self.assertIn("differs from service", observed["reason"])
                self.assertEqual(observed["workerState"], "listening")

    def test_version_mismatch_retains_operational_failure(self):
        watcher = delivery.Watcher(self.entry, "codex", None)
        watcher.failed(RuntimeError("Thread was unloaded"))
        with mock.patch.object(delivery, "__version__", "0.1.next"):
            observed = delivery.read(self.entry)
        self.assertEqual(observed["state"], "unavailable")
        self.assertEqual(observed["workerState"], "unavailable")
        self.assertEqual(observed["workerReason"], "Thread was unloaded")

    def test_old_worker_cannot_overwrite_replacement(self):
        old = delivery.Watcher(self.entry, "claude", None)
        new = delivery.Watcher(self.entry, "codex", None)
        new.update()
        old.failed(RuntimeError("Old worker stopped"))
        self.assertEqual(delivery.read(self.entry)["instance"], new.record["instance"])
        self.assertEqual(delivery.read(self.entry)["state"], "listening")

    def test_changed_folder_and_corrupt_receipt(self):
        watcher = delivery.Watcher(self.entry, "codex", None)
        self.assertIsNone(delivery.read(dict(self.entry, dir="/another/folder")))
        with open(watcher.path, "w") as f:
            f.write("Invalid JSON")
        self.assertEqual(delivery.read(self.entry)["state"], "unavailable")
