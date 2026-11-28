import json
import os
import stat
import tempfile
import unittest
from unittest import mock

from agent_dashboard import store


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def mode(self, path):
        return stat.S_IMODE(os.stat(path).st_mode)

    def test_write_status_round_trips_with_mode_0600(self):
        store.write_status(self.dir, {"title": "t", "needsYou": []})
        self.assertEqual(store.read_status(self.dir), {"title": "t", "needsYou": []})
        self.assertEqual(self.mode(os.path.join(self.dir, store.STATUS)), 0o600)

    def test_write_atomic_leaves_no_temp_files(self):
        path = os.path.join(self.dir, "f.json")
        store.write_atomic(path, b"one")
        store.write_atomic(path, b"two")
        self.assertEqual(os.listdir(self.dir), ["f.json"])
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"two")

    def test_failed_swap_keeps_old_file_and_cleans_up(self):
        path = os.path.join(self.dir, "f.json")
        store.write_atomic(path, b"old")
        with mock.patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                store.write_atomic(path, b"new")
        self.assertEqual(os.listdir(self.dir), ["f.json"])
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"old")

    def test_read_status_errors(self):
        with self.assertRaises(FileNotFoundError):
            store.read_status(self.dir)
        path = os.path.join(self.dir, store.STATUS)
        cases = (
            (b"{nope", "not valid JSON"),
            (b"[1]", "not a JSON object"),
            (b" " * (store.MAX_STATUS + 1), "over"),
        )
        for data, needle in cases:
            with open(path, "wb") as f:
                f.write(data)
            with self.assertRaises(ValueError) as cm:
                store.read_status(self.dir)
            self.assertIn(needle, str(cm.exception))

    def test_read_status_deep_nesting_is_value_error(self):
        data = b"[" * 200000
        self.assertLess(len(data), store.MAX_STATUS)
        with open(os.path.join(self.dir, store.STATUS), "wb") as f:
            f.write(data)
        with self.assertRaises(ValueError) as cm:
            store.read_status(self.dir)
        self.assertIn("not valid JSON", str(cm.exception))

    def test_write_status_refuses_over_limit_after_indent(self):
        store.write_status(self.dir, {"schema": 1})
        big = {"schema": 1, "pad": [0] * 300000}
        # Compact it fits (about 600 KB); indented, one element per line, it does not.
        self.assertLess(len(json.dumps(big, separators=(",", ":"))), store.MAX_STATUS)
        with self.assertRaises(ValueError) as cm:
            store.write_status(self.dir, big)
        self.assertIn("over", str(cm.exception))
        self.assertEqual(store.read_status(self.dir), {"schema": 1})
        self.assertEqual(sorted(os.listdir(self.dir)), [store.STATUS])

    def test_jsonl_missing_is_empty_and_blank_lines_skipped(self):
        path = os.path.join(self.dir, "log.jsonl")
        self.assertEqual(store.read_jsonl(path), [])
        with open(path, "w") as f:
            f.write('{"a": 1}\n\n{"a": 2}\n')
        self.assertEqual(store.read_jsonl(path), [{"a": 1}, {"a": 2}])

    def test_jsonl_is_fail_closed(self):
        path = os.path.join(self.dir, "log.jsonl")
        for bad in (b'{"a": 1}\n{"a": \n', b'{"a": 1}\n[1, 2]\n', b'{"a": 1}\n{"a": "\xff"}\n'):
            with open(path, "wb") as f:
                f.write(bad)
            with self.assertRaises(store.CorruptLog) as cm:
                store.read_jsonl(path)
            self.assertIn("line 2", str(cm.exception))

    def test_append_creates_0600_and_appends(self):
        store.append_reply(self.dir, {"rid": "r-0001"})
        store.append_reply(self.dir, {"rid": "r-0002"})
        store.append_ack(self.dir, {"rid": "r-0001", "state": "seen"})
        path = os.path.join(self.dir, store.REPLIES)
        self.assertEqual(self.mode(path), 0o600)
        self.assertEqual(self.mode(os.path.join(self.dir, store.ACKS)), 0o600)
        self.assertEqual([r["rid"] for r in store.read_replies(self.dir)], ["r-0001", "r-0002"])
        self.assertEqual(store.read_acks(self.dir), [{"rid": "r-0001", "state": "seen"}])


if __name__ == "__main__":
    unittest.main()
