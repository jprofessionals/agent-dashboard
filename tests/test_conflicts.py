"""Synthetic file-level owner ruling workflow, without HTTP sockets."""
import copy
import json
import os
import tempfile
import unittest

from agent_dashboard import config, server, state, store


def ruling(**changes):
    card = {"id": "C1", "v": 2, "ask": "Deploy?", "type": "ruling", "attention": "required",
            "conflict": {"replyIds": ["r-0001", "r-0002"]}}
    card.update(changes)
    return card


def feedback():
    return [{"rid": "r-0001", "id": "NOTE", "v": 0, "text": "Deploy", "author": "collaborator"},
            {"rid": "r-0002", "id": "OLD", "v": 1, "text": "Wait", "author": "owner"}]


class ConflictTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = self.tmp.name
        self.entry = {"id": "proj/main", "title": "Synthetic", "dir": self.folder}
        self.cfg = copy.deepcopy(config.DEFAULTS)
        self.cfg.update(projects={"proj": {"owning_user": "owner", "title": "Project"}},
                        access={"multiuser": True, "users": {
                            "owner": {"default": "write"},
                            "collaborator": {"default": "write", "dashboards": {"proj/main": "write"}},
                            "reader": {"default": "read"}}})
        self.app = server.App(os.path.join(self.folder, "registry"), self.cfg)
        for reply in feedback():
            store.append_reply(self.folder, reply)
        self.publish(ruling())

    def publish(self, *cards):
        store.write_status(self.folder, {"needsYou": list(cards)})

    def submit(self, user="owner", **changes):
        body = {"id": "C1", "v": 2, "text": "Wait for review", "author": "forged"}
        body.update(changes)
        return self.app.reply(self.entry, json.dumps(body).encode(), user=user)

    def test_permission_owner_author_and_stale_are_checked_by_reply_itself(self):
        original = store.read_replies(self.folder)
        self.assertEqual(self.submit("collaborator")[0], 403)
        self.assertEqual(self.submit("reader")[0], 403)
        self.assertEqual(self.submit(None)[0], 404)
        self.assertEqual(self.submit(v=1)[0], 409)
        self.assertEqual(store.read_replies(self.folder), original)
        code, body = self.submit()
        self.assertEqual(code, 200)
        self.assertEqual(body["author"], "owner")
        self.assertEqual(store.read_replies(self.folder)[-1]["author"], "owner")
        self.assertEqual(store.read_status(self.folder)["needsYou"][0].get("status", "open"), "open")
        self.assertEqual(store.read_acks(self.folder), [])
        self.assertEqual(self.submit()[0], 200)  # Multiple owner rulings stay append-only.

    def test_latest_status_not_cache_and_ordinary_stale_compatibility(self):
        self.app.snapshot(self.entry)
        self.publish(ruling(v=3))
        self.assertEqual(self.submit()[0], 409)
        self.publish({"id": "C1", "v": 3, "ask": "Ordinary?"})
        code, body = self.submit("collaborator")
        self.assertEqual(code, 200)
        self.assertTrue(body["staleVersion"])

    def test_malformed_conflicts_and_duplicate_card_ids_fail_closed(self):
        cases = [(ruling(conflict=None),), (ruling(type="question"),),
                 (ruling(conflict={"replyIds": ["r-0001", "r-9999"]}),),
                 (ruling(v=True),), (ruling(attention="optional", ifUnanswered="Proceed"),),
                 ({"id": "C1", "ask": "Ordinary?"}, ruling())]
        for cards in cases:
            with self.subTest(cards=cards):
                self.publish(*cards)
                self.assertEqual(self.submit("collaborator")[0], 403)
                self.assertEqual(self.submit()[0], 409)
                view = state.derive(store.read_status(self.folder), feedback() + [
                    {"rid": "r-0003", "id": "C1", "v": 2, "author": "owner"}], [],
                    owning_user="owner", multiuser=True)
                self.assertEqual(view["cards"]["C1"]["conflict"]["ownerReplyIds"], [])
        self.assertEqual(store.read_replies(self.folder), feedback())

    def test_ambiguous_and_self_references_reject_ruling(self):
        store.append_reply(self.folder, feedback()[0])
        self.assertEqual(self.submit()[0], 409)
        self.publish(ruling(conflict={"replyIds": ["r-0002", "r-0003"]}))
        store.append_reply(self.folder, {"rid": "r-0003", "id": "C1", "v": 1})
        self.assertEqual(self.submit()[0], 409)

    def test_local_conflict_author_is_explicit_null_and_accepts_current_reply(self):
        self.cfg["access"]["multiuser"] = False
        self.assertEqual(self.submit(None)[0], 200)
        doc = self.app.state_doc(self.entry)
        self.assertIsNone(doc["view"]["replies"][-1]["author"])
        self.assertEqual(doc["view"]["cards"]["C1"]["conflict"]["ownerReplyIds"], ["r-0003"])

    def test_owner_qualification_retains_history_and_respects_changed_owner(self):
        replies = feedback() + [
            {"rid": "r-0003", "id": "C1", "v": 2, "author": "owner"},
            {"rid": "r-0004", "id": "C1", "v": 2, "author": "collaborator"},
            {"rid": "r-0005", "id": "C1", "v": 1, "author": "owner"},
            {"rid": "r-0006", "id": "C1", "v": 2, "author": "owner", "staleVersion": True},
            {"rid": "r-0007", "id": "C1", "v": 2, "author": "owner"}]
        for owner, expected in (("owner", ["r-0003", "r-0007"]), ("collaborator", ["r-0004"]), (None, [])):
            view = state.derive({"needsYou": [ruling()]}, replies, [], owning_user=owner, multiuser=True)
            self.assertEqual(view["cards"]["C1"]["conflict"]["ownerReplyIds"], expected)
            self.assertEqual(len(view["replies"]), len(replies))
            self.assertEqual(state.brief(view["replies"][2])["conflict"],
                             {"replyIds": ["r-0001", "r-0002"], "owningUser": owner})

    def test_bumping_v_needs_a_fresh_answer_and_keeps_the_old_one_as_history(self):
        replies = feedback() + [{"rid": "r-0003", "id": "C1", "v": 2, "author": "owner"}]
        before = state.derive({"needsYou": [ruling()]}, replies, [], owning_user="owner", multiuser=True)
        self.assertEqual(before["cards"]["C1"]["conflict"]["ownerReplyIds"], ["r-0003"])
        bumped = state.derive({"needsYou": [ruling(v=3)]}, replies, [], owning_user="owner", multiuser=True)
        self.assertEqual(bumped["cards"]["C1"]["conflict"]["ownerReplyIds"], [])
        self.assertEqual([r["rid"] for r in bumped["replies"]], ["r-0001", "r-0002", "r-0003"])
        self.assertTrue(bumped["replies"][2]["stale"])
        self.assertEqual(bumped["replies"][2]["author"], "owner")
        fresh = replies + [{"rid": "r-0004", "id": "C1", "v": 3, "author": "owner"}]
        view = state.derive({"needsYou": [ruling(v=3)]}, fresh, [], owning_user="owner", multiuser=True)
        self.assertEqual(view["cards"]["C1"]["conflict"]["ownerReplyIds"], ["r-0004"])

    def test_state_response_viewer_information_does_not_mutate_cached_snapshots(self):
        first = self.app.state_doc(self.entry, "owner")
        second = self.app.state_doc(self.entry, "reader")
        self.assertTrue(first["viewer"]["canResolveConflicts"])
        self.assertFalse(second["viewer"]["canResolveConflicts"])
        self.assertEqual(second["viewer"]["permission"], "read")
        self.assertNotIn("viewer", self.app.cache[self.entry["id"]])
