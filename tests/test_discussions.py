"""Prepared interviews: durable intent, exact context and an irreversible end."""

import base64
import contextlib
import copy
import io
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from agent_dashboard import (access, artifacts, cli, codex_watch, config, discussions, redaction, registry, server,
                             state, store, validate)
from tests import test_cli as cli_tests, test_codex_watch as watcher_tests, test_server as server_tests


def interview():
    return {"title": "Decision interview", "discussion": {"kind": "grill-me", "protocol": 1}, "needsYou": [
        {"id": "Q1", "ask": "Where should it run?", "v": 1, "why": "Choose who operates it.",
         "options": [{"label": "Home"}, {"label": "Hosted"}]},
        {"id": "Q2", "ask": "How should we back it up?", "v": 1, "dependsOn": ["Q1"]},
        {"id": "Q3", "ask": "Who needs remote access?", "v": 1},
    ]}


def answer(rid, cid="Q1", **kw):
    return dict({"rid": rid, "id": cid, "v": 1, "interaction": "answer", "text": "Home",
                 "at": store.now_iso(), "author": None}, **kw)


# #11: synthetic secrets the shared PATTERNS detect, in a multi-line Unicode note.
TOKEN = "ghp_" + "a" * 36
SK_KEY = "sk-" + "b" * 24
SECRET_NOTE = "Closing marker words\nFørste linje 🚀\npassword=hunter22 og så\n" + TOKEN
LEAKS = ("hunter22", TOKEN, SK_KEY, "Closing marker words", "Første linje")


def snapshot(folder):
    files = {}
    for base, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(base, name)
            with open(path, "rb") as f:
                files[os.path.relpath(path, folder)] = f.read()
    return files


NO_AUTHOR = object()


def write_legacy_receipt(folder, author=None, note=SECRET_NOTE):
    """A receipt from before notes were checked, written by hand, never via archive().

    author=NO_AUTHOR leaves the key out, like a receipt from before authors.
    """
    record = {"lifecycle": "archived", "outcome": "stopped-early", "at": store.now_iso(), "author": author,
              "note": note, "pending": [], "unresolved": ["Q1", "Q2", "Q3"]}
    if author is NO_AUTHOR:
        del record["author"]
    store.write_atomic(os.path.join(folder, discussions.ARCHIVE), json.dumps(record, ensure_ascii=False).encode())
    return snapshot(folder)[discussions.ARCHIVE]


# #37: a pre-#16 single-user receipt may hold any header value as its author.
SECRET_AUTHOR = TOKEN
CLEAN_NOTE = "Stopped before the trip"


# #36: the reader refuses a discussion record over store.MAX_STATUS bytes, so
# archive() must never publish one. These use the real limit, not a smaller mock.
LIMIT = store.MAX_STATUS
FIXED_AT = "2026-01-02T03:04:05+00:00"
OVER = f"over {LIMIT}; nothing was archived"


def receipt_text(folder, user, note, outcome="completed"):
    """The receipt archive() would serialize now, with now_iso() fixed at FIXED_AT."""
    view = state.derive(store.read_status(folder), store.read_replies(folder), store.read_acks(folder))
    record = {"lifecycle": "archived", "outcome": outcome, "at": FIXED_AT, "author": user, "note": note,
              "pending": view["pending"],
              "unresolved": [cid for cid, q in view["questions"].items() if q["state"] != "reviewed"]}
    return json.dumps(record, ensure_ascii=False)


def receipt_size(folder, user, note, outcome="completed"):
    return len(receipt_text(folder, user, note, outcome).encode())


def padded_user(folder, size, note, outcome="completed"):
    """A synthetic ASCII author that makes the receipt exactly size bytes."""
    return "u" * (size - receipt_size(folder, "", note, outcome))


def fixed_time():
    return mock.patch.object(store, "now_iso", return_value=FIXED_AT)


def seed_pending(folder, author=None):
    """Unacknowledged synthetic replies whose rids alone push the receipt past LIMIT.

    Each 200-character rid adds 204 bytes to pending, so about 5,100 replies
    suffice. With r-NNNN rids it would take about 87,000, and deriving the view
    grows faster than linearly in the number of replies.
    """
    n = LIMIT // 204 + 1
    for i in range(1, n + 1):
        store.append_reply(folder, answer(f"r-{i:0198d}", cid="Q3", author=author))
    return n


def assert_masked(test, note):
    test.assertIn("[REDACTED]", note)
    for secret in ("hunter22", TOKEN):
        test.assertNotIn(secret, note)
    test.assertIn("Closing marker words\nFørste linje 🚀\n", note)
    test.assertIn(" og så\n", note)


class DiscussionStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.doc = interview()
        store.write_status(self.dir, self.doc)

    def view(self):
        return state.derive(store.read_status(self.dir), store.read_replies(self.dir), store.read_acks(self.dir))

    def test_explicit_answers_and_postponement_remove_attention_but_discussion_does_not(self):
        store.append_reply(self.dir, answer("r-0001", cid="NOTE", v=0, interaction="discuss",
                                           question={"id": "Q1", "v": 1}, text="Explain first"))
        self.assertFalse(self.view()["cards"]["Q1"]["awaitingAgent"])
        store.append_reply(self.dir, answer("r-0002"))
        self.assertTrue(self.view()["cards"]["Q1"]["awaitingAgent"])
        store.append_ack(self.dir, {"rid": "r-0002", "state": "needs-clarification", "at": store.now_iso()})
        self.assertFalse(self.view()["cards"]["Q1"]["awaitingAgent"])
        store.append_reply(self.dir, answer("r-0003", interaction="amend", replaces="r-0002"))
        self.assertTrue(self.view()["cards"]["Q1"]["awaitingAgent"])
        store.append_reply(self.dir, answer("r-0004", cid="Q3", interaction="postpone",
                                           text="Need evidence", revisitWhen="Evidence arrives"))
        self.assertTrue(self.view()["cards"]["Q3"]["awaitingAgent"])

    def test_question_history_is_automatic_and_material_edits_require_a_new_version(self):
        self.assertEqual(len(discussions.question_history(self.dir)), 3)
        self.doc["needsYou"][0].update(status="answered", since=store.now_iso(), answer="A conclusion")
        store.write_status(self.dir, self.doc)
        self.doc["needsYou"][0]["options"][0]["label"] = "On premise"
        with self.assertRaisesRegex(ValueError, "bump v"):
            store.write_status(self.dir, self.doc)
        self.doc["needsYou"][0]["v"] = 2
        store.write_status(self.dir, self.doc)
        history = discussions.question_history(self.dir)
        self.assertEqual([r["card"]["v"] for r in history if r["card"]["id"] == "Q1"], [1, 2])
        self.assertEqual(history[0]["card"]["options"][0]["label"], "Home")
        self.doc["needsYou"][0]["v"] = 1
        with self.assertRaises(ValueError):
            store.write_status(self.dir, self.doc)

    def test_interrupted_publication_retains_context_and_can_retry_the_exact_version(self):
        self.doc["needsYou"][0].update(v=2, ask="Which hosted service?")
        write = store.write_atomic
        def fail_status(path, data):
            if path.endswith(store.STATUS):
                raise OSError("interrupted")
            return write(path, data)
        with mock.patch.object(store, "write_atomic", side_effect=fail_status):
            with self.assertRaises(OSError):
                store.write_status(self.dir, self.doc)
        self.assertEqual(store.read_status(self.dir)["needsYou"][0]["v"], 1)
        self.assertEqual(len(discussions.question_history(self.dir)), 4)
        store.write_status(self.dir, self.doc)
        self.assertEqual(len(discussions.question_history(self.dir)), 4)

    def test_mode_and_origin_cannot_be_removed_or_retargeted(self):
        for doc in ({"title": "ordinary"}, dict(self.doc, discussion=dict(self.doc["discussion"], originId="proj/other"))):
            with self.assertRaises(ValueError):
                store.write_status(self.dir, doc)

    def test_prerequisite_requires_reviewed_exact_answer_and_changes_block_only_its_branch(self):
        store.append_reply(self.dir, answer("r-0001"))
        self.doc["needsYou"][1].update(v=2, basis={"Q1": "r-0001"})
        store.write_status(self.dir, self.doc)
        self.assertEqual(self.view()["questions"]["Q2"]["blockedBy"], ["Q1"])
        store.append_ack(self.dir, {"rid": "r-0001", "state": "acted", "at": store.now_iso(), "note": "Reviewed Home"})
        self.assertEqual(self.view()["questions"]["Q2"]["state"], "unanswered")
        store.append_reply(self.dir, answer("r-0002", interaction="amend", text="Hosted", replaces="r-0001"))
        view = self.view()
        self.assertEqual(view["questions"]["Q2"]["state"], "conditional")
        self.assertEqual(view["questions"]["Q3"]["state"], "unanswered")
        store.append_ack(self.dir, {"rid": "r-0002", "state": "acted", "at": store.now_iso()})
        self.assertEqual(self.view()["questions"]["Q2"]["state"], "conditional")
        self.doc["needsYou"][1].update(v=3, basis={"Q1": "r-0002"}, ask="Which hosted backup?")
        store.write_status(self.dir, self.doc)
        self.assertEqual(self.view()["questions"]["Q2"]["state"], "unanswered")

    def test_invalid_protocol_dependencies_and_history_paths_are_refused(self):
        for change in ({"dependsOn": ["missing"]}, {"dependsOn": ["Q1", "Q1"]},
                       {"basis": {"Q3": "r-0001"}}, {"v": True}, {"id": "../../elsewhere"}):
            doc = copy.deepcopy(self.doc)
            doc["needsYou"][1].update(change)
            self.assertTrue(validate.validate(doc), change)
            with self.assertRaises(ValueError):
                store.write_status(self.dir, doc)
        doc = copy.deepcopy(self.doc)
        doc["needsYou"][0]["dependsOn"] = ["Q2"]
        self.assertTrue(validate.validate(doc))
        self.doc["needsYou"][1].update(v=2, basis={"Q1": "r-9999"})
        with self.assertRaisesRegex(ValueError, "saved answer"):
            store.write_status(self.dir, self.doc)

    def test_archive_freezes_all_agent_writes_retains_pending_and_survives_a_new_app(self):
        store.append_reply(self.dir, answer("r-0001"))
        store.checked_inbox(self.dir, "pending")
        before = store.read_inbox(self.dir)
        receipt = discussions.archive(self.dir, "stopped-early", note="Revisit next week")
        self.assertEqual(receipt["pending"], ["r-0001"])
        self.assertEqual(receipt["unresolved"], ["Q1", "Q2", "Q3"])
        self.assertEqual(discussions.archive(self.dir, "completed"), receipt)
        for write in (lambda: store.write_status(self.dir, self.doc),
                      lambda: store.append_reply(self.dir, answer("r-0002")),
                      lambda: store.append_ack(self.dir, {"rid": "r-0001", "state": "acted"}),
                      lambda: artifacts.publish(self.dir, "notes", "missing.md", "Notes")):
            with self.assertRaisesRegex(ValueError, "archived"):
                write()
        store.checked_inbox(self.dir, "watch")
        self.assertEqual(store.read_inbox(self.dir), before)
        self.assertEqual(store.read_acks(self.dir), [])
        self.assertEqual(discussions.lifecycle(self.dir), receipt)
        self.assertEqual(len(discussions.question_history(self.dir)), 3)

    def test_archive_and_inflight_publisher_are_serialized(self):
        entered, release, archived = threading.Event(), threading.Event(), threading.Event()
        errors = []
        write = store.write_atomic
        def paused_write(path, data):
            if path.endswith(store.STATUS):
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("test release missing")
            write(path, data)
        def publish():
            try:
                store.write_status(self.dir, self.doc)
            except BaseException as e:
                errors.append(e)
        def freeze():
            try:
                discussions.archive(self.dir, "completed")
                archived.set()
            except BaseException as e:
                errors.append(e)
        with mock.patch.object(store, "write_atomic", side_effect=paused_write):
            publisher = threading.Thread(target=publish)
            publisher.start()
            self.assertTrue(entered.wait(5))
            archiver = threading.Thread(target=freeze)
            archiver.start()
            try:
                self.assertFalse(archived.wait(.05))
            finally:
                release.set()
                publisher.join(5)
                archiver.join(5)
        self.assertEqual(errors, [])
        self.assertTrue(archived.is_set())
        with self.assertRaisesRegex(ValueError, "archived"):
            store.write_status(self.dir, self.doc)

    def test_invalid_archive_receipt_or_nonregular_record_fails_closed(self):
        path = os.path.join(self.dir, discussions.ARCHIVE)
        for raw in (b"not json", b"{}"):
            store.write_atomic(path, raw)
            with self.assertRaises(ValueError):
                store.write_status(self.dir, self.doc)
        os.unlink(path)
        os.mkfifo(path)
        with self.assertRaisesRegex(ValueError, "regular file"):
            store.write_status(self.dir, self.doc)

    def test_secret_archive_note_is_refused_before_anything_is_written(self):
        store.append_reply(self.dir, answer("r-0001"))
        before = snapshot(self.dir)
        for note in (SECRET_NOTE, "Stopped, password=hunter22", "Key " + SK_KEY):
            with self.subTest(note=note[:12]), self.assertRaises(discussions.SecretNote) as caught:
                discussions.archive(self.dir, "stopped-early", note=note)
            for leak in LEAKS:
                self.assertNotIn(leak, str(caught.exception))
        self.assertEqual(snapshot(self.dir), before)
        self.assertNotIn(discussions.ARCHIVE, before)
        self.assertIsNone(discussions.lifecycle(self.dir))
        discussions.require_active(self.dir)
        store.append_reply(self.dir, answer("r-0002", cid="Q3"))

    def test_legacy_secret_note_stays_raw_internally_and_presented_masks_it(self):
        raw = write_legacy_receipt(self.dir)
        record = discussions.lifecycle(self.dir)
        self.assertEqual(record["note"], SECRET_NOTE)
        self.assertEqual((record["lifecycle"], record["outcome"]), ("archived", "stopped-early"))
        # An idempotent repeat returns the stored receipt as is, whatever the new note.
        for note in ("Clean note", SECRET_NOTE):
            self.assertEqual(discussions.archive(self.dir, "completed", note=note), record)
        shown = discussions.presented(record)
        assert_masked(self, shown["note"])
        self.assertEqual(dict(shown, note=SECRET_NOTE), record)
        self.assertEqual(record["note"], SECRET_NOTE)
        self.assertIsNone(discussions.presented(None))
        self.assertEqual(discussions.presented({"note": "Plain words"}), {"note": "Plain words"})
        with self.assertRaisesRegex(ValueError, "archived"):
            discussions.require_active(self.dir)
        with self.assertRaisesRegex(ValueError, "archived"):
            store.append_reply(self.dir, answer("r-0001"))
        self.assertEqual(snapshot(self.dir)[discussions.ARCHIVE], raw)

    def fresh(self, name):
        folder = os.path.join(self.dir, name)
        os.mkdir(folder)
        store.write_status(folder, interview())
        return folder

    def test_archive_receipt_of_exactly_the_reader_limit_is_written_and_readable(self):
        note = "At the limit, Første 🚀"
        user = padded_user(self.dir, LIMIT, note)
        with fixed_time():
            receipt = discussions.archive(self.dir, "completed", user=user, note=note)
        self.assertEqual(os.path.getsize(os.path.join(self.dir, discussions.ARCHIVE)), LIMIT)
        self.assertEqual(snapshot(self.dir)[discussions.ARCHIVE], json.dumps(receipt, ensure_ascii=False).encode())
        self.assertEqual(discussions.lifecycle(self.dir), receipt)
        self.assertEqual((receipt["author"], receipt["at"], receipt["note"]), (user, FIXED_AT, note))
        self.assertEqual(discussions.presented(receipt), receipt)
        with self.assertRaisesRegex(ValueError, "archived"):
            discussions.require_active(self.dir)
        with self.assertRaisesRegex(ValueError, "archived"):
            store.append_reply(self.dir, answer("r-0001"))

    def test_archive_receipt_one_byte_over_the_limit_is_refused_and_changes_nothing(self):
        store.append_reply(self.dir, answer("r-0001"))
        store.append_ack(self.dir, {"rid": "r-0001", "state": "acted", "at": store.now_iso()})
        store.append_reply(self.dir, answer("r-0002", cid="Q3"))
        before = snapshot(self.dir)
        self.assertLessEqual({store.STATUS, discussions.META, store.REPLIES, store.ACKS,
                              os.path.join(discussions.HISTORY, "Q1--1.json")}, set(before))
        note = "One byte too many"
        user = padded_user(self.dir, LIMIT + 1, note)
        with fixed_time(), self.assertRaises(ValueError) as caught:
            discussions.archive(self.dir, "completed", user=user, note=note)
        self.assertEqual(str(caught.exception), f"archive receipt would be {LIMIT + 1} bytes once written, {OVER}")
        self.assertNotIsInstance(caught.exception, discussions.SecretNote)
        self.assertEqual(snapshot(self.dir), before)
        self.assertEqual([n for n in os.listdir(self.dir) if n.startswith(".tmp-")], [])
        self.assertIsNone(discussions.lifecycle(self.dir))
        discussions.require_active(self.dir)
        store.append_reply(self.dir, answer("r-0003", cid="NOTE", v=0, interaction="discuss",
                                            question={"id": "Q3", "v": 1}, text="Still open"))
        receipt = discussions.archive(self.dir, "stopped-early", note="Ordinary note")
        self.assertEqual(receipt["pending"], ["r-0002", "r-0003"])
        self.assertEqual(discussions.lifecycle(self.dir), receipt)

    def test_archive_size_counts_utf8_bytes_and_json_escaping_not_characters(self):
        cases = {
            # One character, four UTF-8 bytes each.
            "multibyte": "🚀" * 2000,
            # A quote or backslash is written as two bytes, \u0001 as six.
            "escaping": '"\\' * 500 + "\u0001" * 500,
            # ASCII only: the JSON syntax around the fields tips it over.
            "overhead": "Plain note",
        }
        for name, note in cases.items():
            with self.subTest(name):
                folder = self.fresh(name)
                user = padded_user(folder, LIMIT + 1, note)
                text = receipt_text(folder, user, note)
                self.assertEqual(len(text.encode()), LIMIT + 1)
                self.assertLess(len(user) + len(note), LIMIT)
                if name == "multibyte":
                    self.assertLess(len(text), LIMIT)
                with fixed_time(), self.assertRaisesRegex(ValueError, f"would be {LIMIT + 1} bytes once written, {OVER}"):
                    discussions.archive(folder, "completed", user=user, note=note)
                self.assertNotIn(discussions.ARCHIVE, os.listdir(folder))
                # One character shorter fits.
                user, note = (user[:-1], note) if name == "overhead" else (user, note[:-1])
                size = receipt_size(folder, user, note)
                self.assertLessEqual(size, LIMIT)
                with fixed_time():
                    receipt = discussions.archive(folder, "completed", user=user, note=note)
                self.assertEqual(os.path.getsize(os.path.join(folder, discussions.ARCHIVE)), size)
                self.assertEqual(discussions.lifecycle(folder), receipt)

    def test_repeat_archive_returns_the_receipt_even_when_new_arguments_exceed_the_limit(self):
        receipt = discussions.archive(self.dir, "stopped-early", note="First")
        raw = snapshot(self.dir)[discussions.ARCHIVE]
        self.assertEqual(discussions.archive(self.dir, "completed", user="x" * 2_000_000, note="Ü" * 8000), receipt)
        self.assertEqual(snapshot(self.dir)[discussions.ARCHIVE], raw)
        with self.assertRaisesRegex(ValueError, "archived"):
            store.append_reply(self.dir, answer("r-0001"))


class DiscussionHttpTest(unittest.TestCase):
    req, post, tearDown = server_tests.ServerTest.req, server_tests.ServerTest.post, server_tests.ServerTest.tearDown
    configure, get_as = server_tests.MultiuserServerTest.configure, server_tests.MultiuserServerTest.get_as

    def setUp(self):
        server_tests.ServerTest.setUp(self)
        self.doc = interview()
        store.write_status(self.dir, self.doc)

    def send(self, cid="Q1", mode="answer", **kw):
        body = dict({"id": cid, "v": 1, "text": "Home", "interaction": mode}, **kw)
        result = self.post(body)
        self.assertEqual(result[0], 200, result[2])
        return result[2]["rid"]

    def test_prepared_answers_do_not_wake_and_checkpoint_is_one_durable_batch(self):
        first = self.send()
        self.assertEqual(self.send("Q3"), "r-0002")
        view = self.req("GET", "/d/proj/main/state.json")[2]["view"]
        self.assertEqual(view["wakeReplies"], [])
        self.assertEqual(view["pending"], [first, "r-0002"])
        self.assertEqual(view["questions"]["Q1"]["state"], "saved")
        checkpoint = self.send("NOTE", "review", text="Review this batch")
        self.assertEqual(store.read_replies(self.dir)[-1]["reviewReplies"], [first, "r-0002"])
        self.assertEqual(self.post({"id": "NOTE", "interaction": "review", "text": "Review again"})[0], 409)
        self.assertEqual(len(store.read_replies(self.dir)), 3)
        self.assertEqual(store.read_acks(self.dir), [])
        self.assertEqual(self.req("GET", "/d/proj/main/state.json")[2]["view"]["wakeReplies"], [first, "r-0002", checkpoint])

    def test_answers_saved_after_a_checkpoint_wait_for_the_next_batch(self):
        first = self.send()
        checkpoint = self.send("NOTE", "review", text="Review Q1")
        later = self.send("Q3")
        view = self.req("GET", "/d/proj/main/state.json")[2]["view"]
        self.assertEqual(view["wakeReplies"], [first, checkpoint])
        self.send("NOTE", "review", text="Review later inputs")
        self.assertEqual(store.read_replies(self.dir)[-1]["reviewReplies"], [later])

    def test_origin_and_continuation_links_respect_destination_access(self):
        for name in ("origin", "previous"):
            folder = os.path.join(self.root, name)
            os.mkdir(folder)
            registry.register(self.root, "proj/" + name, name, folder)
            store.write_status(folder, {"title": name})
        # Origin metadata is immutable, so create a separate interview.
        folder = os.path.join(self.root, "linked")
        os.mkdir(folder)
        registry.register(self.root, "proj/linked", "Linked interview", folder)
        doc = interview()
        doc["discussion"].update(originId="proj/origin", continues="proj/previous")
        store.write_status(folder, doc)
        links = self.req("GET", "/d/proj/linked/state.json")[2]["discussionLinks"]
        self.assertEqual(links, {"originId": "proj/origin", "continues": "proj/previous"})
        self.assertEqual(self.req("GET", "/d/proj/origin/state.json")[2]["discussions"][0]["id"], "proj/linked")
        self.configure()
        self.srv.app.cfg["access"]["users"]["reader"]["dashboards"] = {"proj/previous": "none"}
        visible = self.get_as("/d/proj/linked/state.json", "reader")[2]["discussionLinks"]
        self.assertEqual(visible, {"originId": "proj/origin"})

    def test_amend_discuss_postpone_retain_exact_context_without_implicit_answers(self):
        first = self.send()
        self.assertEqual(self.post({"id": "Q1", "v": 1, "interaction": "answer", "text": "Changed"})[0], 409)
        self.assertEqual(self.post({"id": "Q1", "v": 1, "interaction": "amend", "text": "Changed", "replaces": "r-9999"})[0], 409)
        changed = self.send(mode="amend", text="Hosted", replaces=first)
        discussed = self.send("NOTE", "discuss", text="Why this protocol?", question={"id": "Q3", "v": 1})
        self.assertEqual(self.post({"id": "Q3", "v": 1, "interaction": "postpone", "text": "Need input"})[0], 400)
        self.assertEqual(self.post({"id": "Q3", "v": 1, "interaction": "postpone", "text": "Need input",
                                    "revisitWhen": "password=example"})[0], 422)
        trigger = "After build sha256-" + "aB3+" * 11
        postponed = self.send("Q3", "postpone", text="Need input", revisitWhen=trigger)
        view = self.req("GET", "/d/proj/main/state.json")[2]["view"]
        self.assertEqual(view["wakeReplies"], [changed, discussed, postponed])
        self.assertEqual(view["questions"]["Q3"]["state"], "postponed")
        self.assertEqual([r["text"] for r in store.read_replies(self.dir)][:2], ["Home", "Hosted"])
        self.assertEqual(view["replies"][2]["question"], {"id": "Q3", "v": 1})
        self.assertEqual(view["replies"][-1]["revisitWhen"], trigger)

    def test_multiuser_writer_cannot_replace_another_authors_answer_but_the_owner_can(self):
        # #16: the authorization in reply(); Q3 because Q2 depends on an unreviewed Q1.
        self.configure()
        log = os.path.join(self.dir, store.REPLIES)

        def as_user(user, body):
            return self.post(dict({"v": 1, "text": "Home"}, **body), {"X-Dashboard-User": user})

        code, _, owner_answer, _ = as_user("owner", {"id": "Q1", "interaction": "answer"})
        self.assertEqual((code, owner_answer["author"]), (200, "owner"))
        before = snapshot(self.dir)
        code, _, d, _ = as_user("collaborator", {"id": "Q1", "interaction": "amend", "text": "Hosted",
                                                 "replaces": owner_answer["rid"]})
        self.assertEqual((code, d["error"]), (403, "discuss a competing answer with the project owner"))
        self.assertEqual(snapshot(self.dir), before)
        code, _, own, _ = as_user("collaborator", {"id": "Q3", "interaction": "answer", "text": "Only me"})
        self.assertEqual((code, own["author"]), (200, "collaborator"))
        code, _, amended, _ = as_user("collaborator", {"id": "Q3", "interaction": "amend", "text": "Me and the owner",
                                                       "replaces": own["rid"]})
        self.assertEqual((code, amended["author"]), (200, "collaborator"))
        code, _, ruled, _ = as_user("owner", {"id": "Q3", "interaction": "amend", "text": "The whole team",
                                              "replaces": amended["rid"]})
        self.assertEqual((code, ruled["author"]), (200, "owner"))
        rows = store.read_replies(self.dir)
        self.assertEqual([(r["rid"], r["author"], r.get("replaces")) for r in rows],
                         [(owner_answer["rid"], "owner", None), (own["rid"], "collaborator", None),
                          (amended["rid"], "collaborator", own["rid"]), (ruled["rid"], "owner", amended["rid"])])
        with open(log, "rb") as f:
            self.assertTrue(f.read().startswith(before[store.REPLIES]))

    def test_single_user_amend_of_a_legacy_named_answer_records_the_local_user(self):
        # #16: a stored author is history, not identity; any local writer may amend it.
        store.append_reply(self.dir, answer("r-0001", author="legacy-author-synthetic"))
        before = snapshot(self.dir)
        # Even a header naming the historical author is ignored in single-user mode.
        code, _, d, _ = self.post({"id": "Q1", "v": 1, "interaction": "amend", "text": "Hosted", "replaces": "r-0001"},
                                  {"X-Dashboard-User": "legacy-author-synthetic"})
        self.assertEqual(code, 200, d)
        self.assertIsNone(d["author"])
        after = snapshot(self.dir)
        self.assertTrue(after[store.REPLIES].startswith(before[store.REPLIES]))
        appended = after[store.REPLIES][len(before[store.REPLIES]):].splitlines()
        self.assertEqual(len(appended), 1)
        self.assertEqual((json.loads(appended[0])["author"], json.loads(appended[0])["replaces"]), (None, "r-0001"))
        self.assertEqual(store.read_replies(self.dir)[0]["author"], "legacy-author-synthetic")
        self.assertEqual({k: v for k, v in after.items() if k != store.REPLIES},
                         {k: v for k, v in before.items() if k != store.REPLIES})

    def test_refused_interview_inputs_name_the_field_and_change_nothing(self):
        # #6: the interview page explains refusals locally from patterns and field.
        first = self.send()
        token = "ghp_" + "a" * 36
        two = "Første linje 🚀\npassword=hunter22 og så\n" + token

        def named(name):
            return {"name": name, "data": base64.b64encode(b"file body").decode()}

        before = (store.read_replies(self.dir), self.req("GET", "/d/proj/main/state.json")[2]["view"]["questions"])
        cases = [
            ("answer", "text", {"id": "Q3", "v": 1, "interaction": "answer", "text": two}),
            ("amend", "text", {"id": "Q1", "v": 1, "interaction": "amend", "option": "Hosted",
                               "text": "Hosted, password=hunter22", "replaces": first}),
            ("discuss", "text", {"id": "NOTE", "interaction": "discuss", "question": {"id": "Q3", "v": 1},
                                 "text": "Is " + token + " fine?"}),
            ("postpone trigger", "trigger", {"id": "Q3", "v": 1, "interaction": "postpone", "text": "Need input",
                                             "revisitWhen": "after rotating password=hunter22"}),
            # The reason is checked first, so a secret in both is reported as text.
            ("postpone both", "text", {"id": "Q3", "v": 1, "interaction": "postpone", "text": "password=hunter22",
                                       "revisitWhen": "when " + token + " expires"}),
            # #15: attachment names are checked after the trigger, and on every interaction.
            ("postpone trigger and name", "trigger", {"id": "Q3", "v": 1, "interaction": "postpone", "text": "Need input",
                                                      "revisitWhen": "after rotating password=hunter22",
                                                      "attachments": [named(token + ".txt")]}),
            ("answer name", "attachment", {"id": "Q3", "v": 1, "interaction": "answer", "text": "See file",
                                           "attachments": [named("notes.md"), named(token + ".txt")]}),
            ("discuss name", "attachment", {"id": "NOTE", "interaction": "discuss", "question": {"id": "Q3", "v": 1},
                                            "text": "About this file", "attachments": [named(token + ".txt")]}),
        ]
        for name, field, body in cases:
            stderr = io.StringIO()
            with self.subTest(name), self.assertNoLogs(level="DEBUG"), contextlib.redirect_stderr(stderr):
                code, _, d, raw = self.post(body)
                self.assertEqual(code, 422)
                self.assertEqual((d["ok"], d["field"], d["patterns"]), (False, field, redaction.PATTERNS))
                for secret in ("hunter22", token):
                    self.assertNotIn(secret.encode(), raw)
                    self.assertNotIn(secret, stderr.getvalue())
        after = (store.read_replies(self.dir), self.req("GET", "/d/proj/main/state.json")[2]["view"]["questions"])
        self.assertEqual(after, before)
        self.assertEqual(store.read_acks(self.dir), [])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "attachments")))
        # The option is never scanned (it must be one of the card's labels), so an
        # option-only answer cannot be refused as a secret.
        self.send(mode="amend", option="Hosted", text="", replaces=first)

    def test_file_only_answer_remains_downloadable_after_archive(self):
        data = b"# Recovery discussion\nKeep the original document.\n"
        rid = self.send("Q3", text="", attachments=[{"name": "notes.md", "data": base64.b64encode(data).decode()}])
        reply = store.read_replies(self.dir)[-1]
        self.assertEqual(reply["attachments"][0]["contentType"], "application/octet-stream")
        path = f"/d/proj/main/attachments/{rid}/{reply['attachments'][0]['filename']}"
        discussions.archive(self.dir, "stopped-early")
        code, response, _, body = self.req("GET", path)
        self.assertEqual(code, 200)
        self.assertEqual(body, data)
        self.assertIn("attachment;", response.getheader("Content-Disposition"))
        self.assertEqual(self.req("GET", "/d/proj/main/state.json")[2]["view"]["replies"][-1]["attachments"], reply["attachments"])

    def test_conditional_and_stale_answers_are_refused_but_discussion_is_available(self):
        self.assertEqual(self.post({"id": "Q2", "v": 1, "interaction": "answer", "text": "Daily"})[0], 409)
        self.send("NOTE", "discuss", question={"id": "Q2", "v": 1}, text="What needs review first?")
        self.assertEqual(self.post({"id": "NOTE", "interaction": "discuss", "question": {"id": "Q1", "v": True}, "text": "Why?"})[0], 400)
        self.doc["needsYou"][0].update(v=2, ask="Which host?")
        store.write_status(self.dir, self.doc)
        self.assertEqual(self.post({"id": "Q1", "v": 1, "interaction": "answer", "text": "Old draft"})[0], 409)
        self.assertEqual(self.post({"id": "NOTE", "interaction": "discuss", "question": {"id": "Q1", "v": 1}, "text": "Old question"})[0], 409)

    def test_unknown_interaction_kind_on_an_interview_is_refused_and_never_appends(self):
        # #70: an interview reply names a known interaction; anything else is a 400.
        self.send()
        before = snapshot(self.dir)
        for kind in ("bogus", "archive", None):
            for body in ({"id": "Q3", "v": 1, "text": "Home"}, {"id": "NOTE", "text": "Why?"}):
                with self.subTest(kind=kind, id=body["id"]):
                    code, _, d, _ = self.post(dict(body, interaction=kind))
                    self.assertEqual((code, d["error"]), (400, "explicit interview interaction required"))
        self.assertEqual(snapshot(self.dir), before)
        self.send("Q3")

    def test_capability_page_and_options_only_contract(self):
        from agent_dashboard import __version__
        self.assertEqual(self.req("GET", "/api/capabilities")[2], {"grillMe": 1, "serviceVersion": __version__})
        page = self.req("GET", "/d/proj/main/")[3]
        # The refusal panel needs SecretSpans and InterviewCopy before interview.js runs.
        order = [page.index(b"/static/" + name) for name in (b"secret-spans.js", b"interview-copy.js", b"interview.js")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(self.post({"id": "Q1", "v": 1, "text": "No intent"})[0], 400)
        self.doc["needsYou"][0].update(v=2, freeText=False)
        store.write_status(self.dir, self.doc)
        self.assertEqual(self.post({"id": "Q1", "v": 2, "interaction": "answer", "text": "Only prose"})[0], 400)
        self.send(v=2, option="Home", text="")

    def test_archive_without_an_agent_keeps_url_discovery_history_and_read_permissions(self):
        self.send()
        headers = {"Origin": self.origin, "Content-Type": "application/json"}
        path = "/d/proj/main/discussion/archive"
        self.assertEqual(self.req("POST", path, {"outcome": "stopped-early"}, dict(headers, Origin="https://elsewhere.invalid"))[0], 403)
        self.assertEqual(self.req("POST", path, {"outcome": "stopped-early"}, headers)[0], 200)
        # A fresh App represents a service restart; no cached archive state is needed.
        previous = self.srv.app
        self.srv.app = server.App(self.root, previous.cfg)
        self.srv.app.hosts, self.srv.app.origins = previous.hosts, previous.origins
        self.assertEqual(self.req("GET", "/d/proj/main/")[0], 200)
        doc = self.req("GET", "/d/proj/main/state.json")[2]
        self.assertEqual(doc["discussion"]["archive"]["pending"], ["r-0001"])
        self.assertEqual(len(doc["discussion"]["history"]), 3)
        overview = self.req("GET", "/api/dashboards")[2]
        self.assertEqual(overview["dashboards"], [])
        self.assertEqual([d["id"] for d in overview["archives"]], ["proj/main"])
        self.assertEqual(overview["projects"][0]["openCards"], 0)
        self.assertIsNotNone(registry.get(self.root, "proj/main"))
        self.assertEqual(self.post({"id": "Q1", "v": 1, "interaction": "amend", "replaces": "r-0001", "text": "Too late"})[0], 409)
        self.configure()
        self.assertEqual(self.get_as("/d/proj/main/state.json", "reader")[0], 200)
        self.assertEqual(self.req("POST", path, {"outcome": "completed"}, dict(headers, **{"X-Dashboard-User": "reader"}))[0], 403)
        self.assertEqual(self.get_as("/d/proj/main/state.json", "exception")[0], 404)
        self.assertEqual(self.get_as("/api/dashboards", "exception")[2]["archives"], [])

    def archive(self, body, dash="proj/main"):
        headers = {"Origin": self.origin, "Content-Type": "application/json"}
        return self.req("POST", f"/d/{dash}/discussion/archive", body, headers)

    def assert_refused_note(self, body):
        stderr = io.StringIO()
        with self.assertNoLogs(level="DEBUG"), contextlib.redirect_stderr(stderr):
            code, _, d, raw = self.archive(body)
        self.assertEqual(code, 422)
        self.assertEqual((d["ok"], d["field"], d["patterns"]), (False, "note", redaction.PATTERNS))
        self.assertTrue(any("group" in p for p in d["patterns"]))
        text = json.dumps(d, ensure_ascii=False)
        for leak in LEAKS:
            self.assertNotIn(leak.encode(), raw)
            self.assertNotIn(leak, text)
            self.assertNotIn(leak, stderr.getvalue())

    def test_secret_archive_note_is_refused_with_patterns_and_changes_nothing(self):
        self.send()
        before = snapshot(self.dir)
        for name, note in (("multi-line Unicode", SECRET_NOTE), ("assignment", "Stopped, password=hunter22"),
                           ("sk key", "Key " + SK_KEY)):
            with self.subTest(name):
                self.assert_refused_note({"outcome": "stopped-early", "note": note})
        self.assertEqual(snapshot(self.dir), before)
        self.assertNotIn(discussions.ARCHIVE, before)
        self.assertIsNone(self.req("GET", "/d/proj/main/state.json")[2]["discussion"]["archive"])
        # Still writable: the refused archive froze nothing.
        self.send("Q3")
        # An ordinary note archives, and a repeat returns the first receipt unchanged.
        code, _, d, _ = self.archive({"outcome": "stopped-early", "note": "Revisit after the trip, Første 🚀"})
        self.assertEqual(code, 200, d)
        receipt = d["archive"]
        self.assertEqual(receipt["note"], "Revisit after the trip, Første 🚀")
        code, _, d, _ = self.archive({"outcome": "completed", "note": "A different clean note"})
        self.assertEqual((code, d["archive"]), (200, receipt))

    def test_empty_or_missing_archive_note_still_archives(self):
        code, _, d, _ = self.archive({"outcome": "completed", "note": ""})
        self.assertEqual((code, d["archive"]["note"], d["archive"]["outcome"]), (200, "", "completed"))
        self.assertEqual(self.archive({"outcome": "completed"})[2]["archive"], d["archive"])

    def test_secret_note_is_422_but_other_archive_errors_stay_409(self):
        # SecretNote subclasses ValueError; the server catches it before the
        # generic ValueError handler. Swapping those two excepts turns 422 into 409.
        plain = os.path.join(self.tmp.name, "plain")
        os.mkdir(plain)
        registry.register(self.root, "proj/plain", "Plain", plain)
        store.write_status(plain, {"title": "Plain"})
        self.assertEqual(self.archive({"outcome": "abandoned", "note": "Done"})[0], 409)
        self.assertEqual(self.archive({"outcome": "completed", "note": 7})[0], 409)
        code, _, d, _ = self.archive({"outcome": "completed", "note": "Done"}, dash="proj/plain")
        self.assertEqual((code, d["ok"]), (409, False))
        self.assertNotIn("field", d)
        self.assert_refused_note({"outcome": "completed", "note": SECRET_NOTE})
        self.assertIsNone(discussions.lifecycle(self.dir))
        self.assertIsNone(discussions.lifecycle(plain))

    def test_new_archive_with_secret_is_refused_but_a_repeat_returns_the_receipt(self):
        # A new archive with a secret note is refused and nothing changes...
        before = snapshot(self.dir)
        self.assert_refused_note({"outcome": "completed", "note": SECRET_NOTE})
        self.assertEqual(snapshot(self.dir), before)
        self.send()
        # ...but once archived, a repeat is idempotent and answers with the receipt.
        code, _, d, _ = self.archive({"outcome": "completed", "note": "Done"})
        self.assertEqual(code, 200)
        receipt = snapshot(self.dir)[discussions.ARCHIVE]
        code, _, again, raw = self.archive({"outcome": "stopped-early", "note": SECRET_NOTE})
        self.assertEqual((code, again["archive"]), (200, d["archive"]))
        for leak in LEAKS:
            self.assertNotIn(leak.encode(), raw)
        self.assertEqual(snapshot(self.dir)[discussions.ARCHIVE], receipt)

    def test_legacy_secret_note_is_masked_on_every_public_output(self):
        origin = os.path.join(self.tmp.name, "origin")
        os.mkdir(origin)
        registry.register(self.root, "proj/origin", "Origin", origin)
        store.write_status(origin, {"title": "Origin"})
        linked = os.path.join(self.tmp.name, "linked")
        os.mkdir(linked)
        registry.register(self.root, "proj/linked", "Linked interview", linked)
        doc = interview()
        doc["discussion"]["originId"] = "proj/origin"
        store.write_status(linked, doc)
        raw_receipt = write_legacy_receipt(linked)
        archive = "/d/proj/linked/discussion/archive"
        reads = {
            "interview state": ("GET", "/d/proj/linked/state.json", None, lambda d: d["discussion"]["archive"]),
            "linked summary": ("GET", "/d/proj/origin/state.json", None, lambda d: d["discussions"][0]["archive"]),
            "overview row": ("GET", "/api/dashboards", None,
                             lambda d: next(r for r in d["archives"] if r["id"] == "proj/linked")["archive"]),
            "repeat archive, clean note": ("POST", archive, {"outcome": "completed", "note": "Clean"},
                                           lambda d: d["archive"]),
            "repeat archive, secret note": ("POST", archive, {"outcome": "completed", "note": SECRET_NOTE},
                                            lambda d: d["archive"]),
        }
        headers = {"Origin": self.origin, "Content-Type": "application/json"}
        for name, (method, path, body, pick) in reads.items():
            with self.subTest(name):
                code, _, d, raw = self.req(method, path, body, headers if body else None)
                self.assertEqual(code, 200, d)
                assert_masked(self, pick(d)["note"])
                self.assertEqual(pick(d)["outcome"], "stopped-early")
                for secret in ("hunter22", TOKEN):
                    self.assertNotIn(secret.encode(), raw)
        reply = self.req("POST", "/d/proj/linked/reply", {"id": "Q1", "v": 1, "interaction": "answer", "text": "Home"},
                         headers)
        self.assertEqual(reply[0], 409)
        self.assertEqual(snapshot(linked)[discussions.ARCHIVE], raw_receipt)
        # Internal callers still see the stored note byte for byte.
        self.assertEqual(discussions.lifecycle(linked)["note"], SECRET_NOTE)

    def test_archived_interview_shows_legacy_reply_fields_masked(self):
        # #18: the retained view masks reply text and the revisit trigger like
        # the archive note; the receipt, logs and derived interview state stay.
        store.append_reply(self.dir, answer("r-0001", option="Home", text="Home, password=answer-not-real"))
        store.append_reply(self.dir, answer("r-0002", cid="Q3", interaction="postpone", text="Later",
                                            revisitWhen="after token=trigger-not-real rotates"))
        store.append_reply(self.dir, answer("r-0003", cid="NOTE", v=0, interaction="discuss", text="Plain question",
                                            question={"id": "Q1", "v": 1}))
        raw_receipt = write_legacy_receipt(self.dir)
        before = snapshot(self.dir)
        code, _, d, raw = self.req("GET", "/d/proj/main/state.json")
        self.assertEqual(code, 200)
        assert_masked(self, d["discussion"]["archive"]["note"])
        for leak in ("answer-not-real", "trigger-not-real", "hunter22", TOKEN):
            self.assertNotIn(leak.encode(), raw)
        rs = {r["rid"]: r for r in d["view"]["replies"]}
        self.assertEqual((rs["r-0001"]["text"], rs["r-0001"]["option"]), ("Home, [REDACTED]", "Home"))
        self.assertEqual((rs["r-0002"]["text"], rs["r-0002"]["revisitWhen"]), ("Later", "after [REDACTED] rotates"))
        self.assertEqual([rs[rid]["redacted"] for rid in ("r-0001", "r-0002", "r-0003")], [True, True, False])
        self.assertEqual(rs["r-0003"]["question"], {"id": "Q1", "v": 1})
        raw_view = json.loads(json.dumps(state.derive(store.read_status(self.dir), store.read_replies(self.dir),
                                                      store.read_acks(self.dir))))
        for key in ("questions", "pending", "unacked", "wakeReplies", "cards"):
            self.assertEqual(d["view"][key], raw_view[key], key)
        reply = self.post({"id": "Q3", "v": 1, "interaction": "answer", "text": "Nobody"})
        self.assertEqual(reply[0], 409)
        self.assertEqual(snapshot(self.dir), before)
        self.assertEqual(before[discussions.ARCHIVE], raw_receipt)
        self.assertEqual(store.read_replies(self.dir)[0]["text"], "Home, password=answer-not-real")

    def test_web_keeps_a_legacy_receipt_author_as_stored_and_masks_the_note(self):
        # #37 masks a string author only in the CLI's `discussion archive`
        # output. The web keeps the stored author, as #18 decided; this pins
        # that intentional CLI/web split and is not an access-control property.
        origin = os.path.join(self.tmp.name, "origin")
        os.mkdir(origin)
        registry.register(self.root, "proj/origin", "Origin", origin)
        store.write_status(origin, {"title": "Origin"})
        linked = os.path.join(self.tmp.name, "linked")
        os.mkdir(linked)
        registry.register(self.root, "proj/linked", "Linked interview", linked)
        doc = interview()
        doc["discussion"]["originId"] = "proj/origin"
        store.write_status(linked, doc)
        raw_receipt = write_legacy_receipt(linked, author=SECRET_AUTHOR)
        before = snapshot(linked)
        headers = {"Origin": self.origin, "Content-Type": "application/json"}
        reads = {
            "interview state": ("GET", "/d/proj/linked/state.json", None, lambda d: d["discussion"]["archive"]),
            "linked summary": ("GET", "/d/proj/origin/state.json", None, lambda d: d["discussions"][0]["archive"]),
            "overview row": ("GET", "/api/dashboards", None,
                             lambda d: next(r for r in d["archives"] if r["id"] == "proj/linked")["archive"]),
            # A repeat archive is idempotent: 200 with the stored receipt.
            "repeat archive": ("POST", "/d/proj/linked/discussion/archive", {"outcome": "completed", "note": "Clean"},
                               lambda d: d["archive"]),
        }
        for name, (method, path, body, pick) in reads.items():
            with self.subTest(name):
                code, _, d, _ = self.req(method, path, body, headers if body else None)
                self.assertEqual(code, 200, d)
                self.assertEqual(pick(d)["author"], SECRET_AUTHOR)
                assert_masked(self, pick(d)["note"])
                self.assertEqual(pick(d)["outcome"], "stopped-early")
        self.assertEqual(snapshot(linked), before)
        self.assertEqual(before[discussions.ARCHIVE], raw_receipt)

    def configure_author(self, name):
        """Add name as a multiuser writer through the TOML loader, after configure().

        Usernames have no length cap, so config accepts a name of about 1 MiB.
        No request can carry it (the header-line limit), so only a direct App
        call can pass it as the identity.
        """
        path = os.path.join(self.tmp.name, "multiuser.toml")
        with open(path, "a") as f:
            f.write(f'[access.users."{name}"]\ndefault = "write"\ndashboards = {{ "proj/main" = "write" }}\n')
        self.srv.app.cfg = config.load(path)
        self.assertEqual(access.explain(self.srv.app.cfg, name, "proj/main"), ("write", "dashboard"))

    def direct_archive(self, user, note, outcome="completed"):
        entry = registry.get(self.root, "proj/main")
        return self.srv.app.archive_discussion(entry, json.dumps({"outcome": outcome, "note": note}).encode(), user)

    def owner_post(self, path, body):
        headers = {"Origin": self.origin, "Content-Type": "application/json", "X-Dashboard-User": "owner"}
        return self.req("POST", path, body, headers)

    def test_direct_app_archive_over_the_limit_is_409_and_at_the_limit_succeeds(self):
        # #36. Every mutation here is a direct App call (archive_discussion,
        # reply). The socket carries only read-only GETs as owner: state.json
        # and /api/dashboards.
        self.configure()
        entry = registry.get(self.root, "proj/main")
        store.append_reply(self.dir, answer("r-0001", author="owner"))
        note = "Long synthetic author"
        user = padded_user(self.dir, LIMIT + 1, note)
        self.configure_author(user)
        before = snapshot(self.dir)
        # The secret check keeps precedence over the size check.
        code, body = self.direct_archive(user, SECRET_NOTE)
        self.assertEqual((code, body["field"]), (422, "note"))
        with fixed_time():
            code, body = self.direct_archive(user, note)
        self.assertEqual((code, body), (409, {"ok": False, "error":
                                              f"archive receipt would be {LIMIT + 1} bytes once written, {OVER}"}))
        self.assertEqual(snapshot(self.dir), before)
        code, _, doc, _ = self.get_as("/d/proj/main/state.json", "owner")
        self.assertEqual((code, doc["discussion"]["archive"]), (200, None))
        self.assertNotIn("error", doc["discussion"])
        # Still writable.
        reply = json.dumps({"id": "Q3", "v": 1, "interaction": "answer", "text": "Home"}).encode()
        code, body = self.srv.app.reply(entry, reply, "owner")
        self.assertEqual((code, body["rid"]), (200, "r-0002"))
        # At exactly the limit the same path succeeds and every reader shows it.
        user = padded_user(self.dir, LIMIT, note)
        self.configure_author(user)
        with fixed_time():
            code, body = self.direct_archive(user, note)
        self.assertEqual(code, 200)
        receipt = body["archive"]
        self.assertEqual((receipt["author"] == user, receipt["pending"]), (True, ["r-0001", "r-0002"]))
        self.assertEqual(os.path.getsize(os.path.join(self.dir, discussions.ARCHIVE)), LIMIT)
        self.assertTrue(self.get_as("/d/proj/main/state.json", "owner")[2]["discussion"]["archive"] == receipt)
        archives = self.get_as("/api/dashboards", "owner")[2]["archives"]
        self.assertTrue([(r["id"], r["archive"]) for r in archives] == [("proj/main", receipt)])
        # A repeat returns the first receipt, whatever its arguments; writes stay refused.
        raw = snapshot(self.dir)[discussions.ARCHIVE]
        longer = user + "u" * 10
        self.configure_author(longer)
        code, body = self.direct_archive(longer, "Another note", "stopped-early")
        self.assertTrue((code, body["archive"]) == (200, receipt))
        code, body = self.srv.app.reply(entry, reply, "owner")
        self.assertEqual(code, 409)
        self.assertEqual(snapshot(self.dir)[discussions.ARCHIVE], raw)

    def test_socket_repeat_archive_and_amend_after_an_at_limit_receipt(self):
        # #36. Every mutation here is a socket request as owner. Setup, not under
        # test: discussions.archive writes an at-limit receipt whose author is a
        # configured name too long for any request header.
        self.configure()
        store.append_reply(self.dir, answer("r-0001", author="owner"))
        note = "Long synthetic author"
        user = padded_user(self.dir, LIMIT, note)
        self.configure_author(user)
        with fixed_time():
            receipt = discussions.presented(discussions.archive(self.dir, "completed", user=user, note=note))
        self.assertEqual(os.path.getsize(os.path.join(self.dir, discussions.ARCHIVE)), LIMIT)
        raw = snapshot(self.dir)[discussions.ARCHIVE]
        code, _, d, _ = self.owner_post("/d/proj/main/discussion/archive",
                                        {"outcome": "stopped-early", "note": "A different note"})
        self.assertTrue((code, d["archive"]) == (200, receipt))
        self.assertTrue(self.get_as("/d/proj/main/state.json", "owner")[2]["discussion"]["archive"] == receipt)
        archives = self.get_as("/api/dashboards", "owner")[2]["archives"]
        self.assertTrue([(r["id"], r["archive"]) for r in archives] == [("proj/main", receipt)])
        code, _, d, _ = self.owner_post("/d/proj/main/reply", {"id": "Q1", "v": 1, "interaction": "amend",
                                                               "replaces": "r-0001", "text": "Too late"})
        self.assertEqual((code, d["ok"]), (409, False))
        self.assertEqual(snapshot(self.dir)[discussions.ARCHIVE], raw)

    def test_pending_growth_past_the_limit_is_a_409_for_a_configured_user(self):
        self.configure()
        n = seed_pending(self.dir, author="owner")
        note = "Stopping with input still pending"
        size = receipt_size(self.dir, "owner", note)
        self.assertGreater(size, LIMIT)
        before = snapshot(self.dir)
        headers = {"Origin": self.origin, "Content-Type": "application/json", "X-Dashboard-User": "owner"}
        path = "/d/proj/main/discussion/archive"
        code, _, d, _ = self.req("POST", path, {"outcome": "completed", "note": SECRET_NOTE}, headers)
        self.assertEqual((code, d["ok"], d["field"]), (422, False, "note"))
        with fixed_time():
            code, _, d, _ = self.req("POST", path, {"outcome": "completed", "note": note}, headers)
        self.assertEqual((code, d), (409, {"ok": False, "error": f"archive receipt would be {size} bytes once written, {OVER}"}))
        self.assertEqual(snapshot(self.dir), before)
        doc = self.get_as("/d/proj/main/state.json", "owner")[2]
        self.assertEqual((doc["discussion"]["archive"], len(doc["view"]["pending"])), (None, n))
        self.assertEqual(self.post({"id": "Q1", "v": 1, "interaction": "answer", "text": "Home"},
                                   {"X-Dashboard-User": "owner"})[0], 200)

    def test_historical_oversize_receipt_still_fails_closed_and_is_never_rewritten(self):
        record = {"lifecycle": "archived", "outcome": "completed", "at": FIXED_AT, "author": "", "note": "Legacy",
                  "pending": [], "unresolved": ["Q1", "Q2", "Q3"]}
        record["author"] = "u" * (LIMIT + 1 - len(json.dumps(record, ensure_ascii=False).encode()))
        data = json.dumps(record, ensure_ascii=False).encode()
        self.assertEqual(len(data), LIMIT + 1)
        store.write_atomic(os.path.join(self.dir, discussions.ARCHIVE), data)
        before = snapshot(self.dir)
        with self.assertRaisesRegex(ValueError, "discussion record too large"):
            discussions.lifecycle(self.dir)
        code, _, doc, _ = self.req("GET", "/d/proj/main/state.json")
        self.assertEqual((code, doc["discussion"]),
                         (200, {"error": "Interview history or archive receipt unreadable; writes disabled"}))
        code, _, d, _ = self.archive({"outcome": "completed", "note": "Again"})
        self.assertEqual((code, d), (409, {"ok": False, "error": "discussion record too large"}))
        self.assertEqual(self.post({"id": "Q1", "v": 1, "interaction": "answer", "text": "Home"})[0], 409)
        self.assertEqual(snapshot(self.dir), before)


class DiscussionCliTest(unittest.TestCase):
    setUp, run_cli = cli_tests.CliTest.setUp, cli_tests.CliTest.run_cli
    register, write = cli_tests.CliTest.register, cli_tests.CliTest.write

    def test_cli_capabilities_save_wait_and_retained_archive(self):
        self.register()
        self.assertEqual(json.loads(self.run_cli("capabilities")[1]), {"grillMe": 1})
        path = self.write("interview.json", interview())
        self.assertEqual(self.run_cli("status", "--id", "proj/main", path)[0], 0)
        store.append_reply(self.dir, answer("r-0001"))
        self.assertEqual(self.run_cli("wait", "--id", "proj/main", "--timeout", "0")[0], 3)
        self.assertEqual(store.read_acks(self.dir), [])
        self.assertEqual(self.run_cli("discussion", "archive", "--id", "proj/main", "--outcome", "stopped-early")[0], 0)
        self.assertIsNotNone(registry.get(registry.default_root(), "proj/main"))
        self.assertEqual(self.run_cli("status", "--id", "proj/main", path)[0], 2)
        self.assertEqual(self.run_cli("watch", "--id", "proj/main", "--max", "0")[0], 1)
        before = store.read_inbox(self.dir)
        code, out, _ = self.run_cli("pending", "--id", "proj/main", "--full")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["interaction"], "answer")
        self.assertEqual(store.read_inbox(self.dir), before)

    def publish_interview(self):
        self.register()
        self.assertEqual(self.run_cli("status", "--id", "proj/main", self.write("interview.json", interview()))[0], 0)

    def test_cli_secret_archive_note_is_refused_without_echo(self):
        self.publish_interview()
        before = snapshot(self.dir)
        for note in (SECRET_NOTE, "Key " + SK_KEY):
            with self.subTest(note=note[:12]):
                code, out, err = self.run_cli("discussion", "archive", "--id", "proj/main",
                                              "--outcome", "stopped-early", "--note", note)
                self.assertEqual(code, 1)
                self.assertIn("refused as a possible secret; nothing was archived", err)
                for leak in LEAKS:
                    self.assertNotIn(leak, out + err)
        self.assertEqual(snapshot(self.dir), before)
        self.assertNotIn(discussions.ARCHIVE, before)
        code, out, err = self.run_cli("discussion", "archive", "--id", "proj/main",
                                      "--outcome", "stopped-early", "--note", "Revisit next week")
        self.assertEqual(code, 0, err)
        receipt = json.loads(out)
        self.assertEqual((receipt["lifecycle"], receipt["note"]), ("archived", "Revisit next week"))

    def test_cli_repeat_archive_and_watch_mask_a_legacy_secret_note(self):
        self.publish_interview()
        raw = write_legacy_receipt(self.dir)
        for note in ("Clean", SECRET_NOTE):
            with self.subTest(note=note[:12]):
                code, out, err = self.run_cli("discussion", "archive", "--id", "proj/main",
                                              "--outcome", "completed", "--note", note)
                self.assertEqual(code, 0, err)
                receipt = json.loads(out)
                assert_masked(self, receipt["note"])
                self.assertEqual(receipt["outcome"], "stopped-early")
                for secret in ("hunter22", TOKEN):
                    self.assertNotIn(secret, out + err)
        # watch only tests that the session is archived; it never prints the receipt.
        code, out, err = self.run_cli("watch", "--id", "proj/main", "--max", "0")
        self.assertEqual(code, 1)
        self.assertIn("session archived; watch stopped", err)
        for secret in ("hunter22", TOKEN):
            self.assertNotIn(secret, out + err)
        self.assertEqual(snapshot(self.dir)[discussions.ARCHIVE], raw)

    def test_cli_oversize_receipt_exits_1_and_writes_nothing(self):
        self.publish_interview()
        seed_pending(self.dir)
        note = "Stopping with input still pending"
        size = receipt_size(self.dir, None, note, "stopped-early")
        self.assertGreater(size, LIMIT)
        before = snapshot(self.dir)
        with fixed_time():
            code, out, err = self.run_cli("discussion", "archive", "--id", "proj/main",
                                          "--outcome", "stopped-early", "--note", note)
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, f"agent-dashboard: archive receipt would be {size} bytes once written, {OVER}\n")
        self.assertEqual(snapshot(self.dir), before)
        discussions.require_active(self.dir)

    # #37: `discussion archive` masks a string author in its output, like
    # pending/wait/watch mask reply authors. The receipt file is never changed.
    def archive_cli(self, outcome="completed", note=None):
        argv = ["discussion", "archive", "--id", "proj/main", "--outcome", outcome]
        return self.run_cli(*argv, *(["--note", note] if note is not None else []))

    def test_cli_archive_masks_a_legacy_secret_author_and_keeps_the_receipt(self):
        self.publish_interview()
        raw = write_legacy_receipt(self.dir, author=SECRET_AUTHOR, note=CLEAN_NOTE)
        stored = json.loads(raw)
        code, out, err = self.archive_cli()
        self.assertEqual(code, 0, err)
        shown = json.loads(out)
        self.assertEqual(list(shown), list(stored))
        self.assertEqual(shown["author"], "[REDACTED]")
        self.assertNotIn(SECRET_AUTHOR, out + err)
        self.assertEqual(dict(shown, author=SECRET_AUTHOR), stored)
        self.assertEqual(snapshot(self.dir)[discussions.ARCHIVE], raw)

    def test_cli_archive_masks_both_a_secret_author_and_a_secret_note(self):
        self.publish_interview()
        author = "Key " + SK_KEY
        raw = write_legacy_receipt(self.dir, author=author, note=SECRET_NOTE)
        code, out, err = self.archive_cli()
        self.assertEqual(code, 0, err)
        shown = json.loads(out)
        self.assertEqual(shown["author"], "Key [REDACTED]")
        assert_masked(self, shown["note"])
        for leak in ("hunter22", TOKEN, SK_KEY):
            self.assertNotIn(leak, out + err)
        self.assertEqual(dict(shown, author=author, note=SECRET_NOTE), json.loads(raw))
        self.assertEqual(snapshot(self.dir)[discussions.ARCHIVE], raw)

    def test_cli_archive_prints_clean_null_missing_and_non_string_authors_as_stored(self):
        self.publish_interview()
        for name, author in (("clean name", "kari"), ("null", None), ("missing", NO_AUTHOR), ("non-string", 7)):
            with self.subTest(name):
                # Each case replaces the hand-written receipt; none goes through archive().
                raw = write_legacy_receipt(self.dir, author=author, note=CLEAN_NOTE)
                code, out, err = self.archive_cli()
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(out, json.dumps(json.loads(raw)) + "\n")
                shown = json.loads(out)
                if author is NO_AUTHOR:
                    self.assertNotIn("author", shown)
                else:
                    self.assertIs(type(shown["author"]), type(author))
                    self.assertEqual(shown["author"], author)
                self.assertEqual(snapshot(self.dir)[discussions.ARCHIVE], raw)

    def test_cli_new_archive_on_an_active_interview_prints_a_null_author(self):
        self.publish_interview()
        code, out, err = self.archive_cli("stopped-early", "Revisit next week")
        self.assertEqual((code, err), (0, ""))
        raw = snapshot(self.dir)[discussions.ARCHIVE]
        self.assertEqual(out, json.dumps(json.loads(raw)) + "\n")
        shown = json.loads(out)
        self.assertEqual(list(shown), ["lifecycle", "outcome", "at", "author", "note", "pending", "unresolved"])
        self.assertIsNone(shown["author"])
        self.assertEqual((shown["lifecycle"], shown["outcome"], shown["note"]),
                         ("archived", "stopped-early", "Revisit next week"))

    def test_cli_archive_output_helper_masks_a_copy_and_never_the_record(self):
        # Module-level check of cli._archive_output: the caller's receipt dict
        # is never changed, whatever the author.
        for name, author in (("secret", SECRET_AUTHOR), ("clean name", "kari"), ("null", None),
                             ("non-string", 7), ("missing", NO_AUTHOR)):
            with self.subTest(name):
                record = {"lifecycle": "archived", "outcome": "stopped-early", "at": FIXED_AT, "author": author,
                          "note": SECRET_NOTE, "pending": ["r-0001"], "unresolved": ["Q1"]}
                if author is NO_AUTHOR:
                    del record["author"]
                before = copy.deepcopy(record)
                shown = cli._archive_output(record)
                self.assertEqual(record, before)
                self.assertIsNot(shown, record)
                assert_masked(self, shown["note"])
                if author is NO_AUTHOR:
                    self.assertNotIn("author", shown)
                else:
                    self.assertEqual(shown["author"], "[REDACTED]" if author == SECRET_AUTHOR else author)

    def test_cli_repeat_archive_keeps_the_masked_author_and_changes_nothing(self):
        self.publish_interview()
        store.append_reply(self.dir, answer("r-0001"))
        store.append_ack(self.dir, {"rid": "r-0001", "state": "seen", "note": "Read", "at": store.now_iso()})
        raw = write_legacy_receipt(self.dir, author=SECRET_AUTHOR, note=CLEAN_NOTE)
        stored = json.loads(raw)
        before = snapshot(self.dir)
        for name in (discussions.ARCHIVE, discussions.META, store.STATUS, store.REPLIES, store.ACKS):
            self.assertIn(name, before)
        self.assertTrue(any(name.startswith(discussions.HISTORY + os.sep) for name in before))
        outputs = []
        for outcome, note in (("completed", None), ("continued", "Another clean note"), ("stopped-early", SECRET_NOTE)):
            with self.subTest(outcome=outcome):
                code, out, err = self.archive_cli(outcome, note)
                self.assertEqual(code, 0, err)
                outputs.append(json.loads(out))
                for leak in LEAKS:
                    self.assertNotIn(leak, out + err)
        first = outputs[0]
        self.assertEqual(outputs, [first] * 3)
        self.assertEqual(first["author"], "[REDACTED]")
        for key in ("lifecycle", "at", "outcome", "pending", "unresolved", "note"):
            self.assertEqual(first[key], stored[key], key)
        self.assertEqual(snapshot(self.dir), before)
        # Internal readers and the shared presentation still see the stored author.
        record = discussions.lifecycle(self.dir)
        self.assertEqual(record["author"], SECRET_AUTHOR)
        self.assertEqual(discussions.presented(record)["author"], SECRET_AUTHOR)
        with self.assertRaisesRegex(ValueError, "archived"):
            discussions.require_active(self.dir)
        with self.assertRaisesRegex(ValueError, "archived"):
            store.append_reply(self.dir, answer("r-0002", cid="Q3"))


class DiscussionWatcherTest(unittest.TestCase):
    setUp, work = watcher_tests.CodexWatchTest.setUp, watcher_tests.CodexWatchTest.work

    def test_saved_answers_do_not_launch_a_model_but_checkpoint_does_once(self):
        store.write_status(self.folder, interview())
        store.append_reply(self.folder, answer("r-0001"))
        self.assertEqual(self.work(), 3)
        self.server.call.assert_not_called()
        store.append_reply(self.folder, answer("r-0002", cid="NOTE", v=0, interaction="review", reviewReplies=["r-0001"]))
        self.assertEqual(self.work(), 0)
        self.assertEqual(self.work(), 1)
        self.assertEqual(self.server.call.call_count, 1)
        self.assertEqual(store.read_acks(self.folder), [])

    def test_archive_during_wait_stops_worker_without_delivery_and_rearming_fails(self):
        store.write_status(self.folder, interview())
        with mock.patch.object(codex_watch.time, "sleep", side_effect=lambda _: discussions.archive(self.folder, "stopped-early")):
            self.assertEqual(self.work(20), 1)
        self.server.call.assert_not_called()
        self.assertEqual(self.work(), 1)
        self.assertEqual(store.read_acks(self.folder), [])

    def test_archive_between_delivery_intent_and_queue_blocks_stale_wake(self):
        store.write_status(self.folder, interview())
        store.append_reply(self.folder, answer("r-0001", cid="NOTE", v=0, interaction="discuss", question={"id": "Q1", "v": 1}))
        save = codex_watch.save
        def freeze_on_intent(base, record):
            save(base, record)
            if record["state"] == "delivering":
                discussions.archive(self.folder, "stopped-early")
        with mock.patch.object(codex_watch, "save", side_effect=freeze_on_intent):
            self.assertEqual(self.work(), 1)
        self.server.call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
