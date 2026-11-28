import unittest
from datetime import datetime, timedelta, timezone

from agent_dashboard import state

NOW = datetime(2026, 9, 29, 12, 0, tzinfo=timezone.utc)
STATUS = {"needsYou": [
    {"id": "R1", "ask": "a", "v": 2},
    {"id": "R2", "ask": "b"},
    {"id": "R3", "ask": "c", "status": "answered"},
]}


def at(minutes_ago):
    return (NOW - timedelta(minutes=minutes_ago)).isoformat()


def reply(rid, cid, v, minutes_ago=1, **kw):
    r = {"rid": rid, "id": cid, "v": v, "text": "t", "at": at(minutes_ago)}
    r.update(kw)
    return r


def ack(rid, st, note="n", minutes_ago=0, **kw):
    a = {"rid": rid, "state": st, "note": note, "at": at(minutes_ago)}
    a.update(kw)
    return a


def derive(replies, acks=(), status=STATUS, **kw):
    return state.derive(status, list(replies), list(acks), now=NOW, **kw)


def by_rid(view):
    return {r["rid"]: r for r in view["replies"]}


class DeriveTest(unittest.TestCase):
    def test_author_absent_and_null_are_distinct_through_brief(self):
        rows = [reply("r-0001", "R2", 1), reply("r-0002", "R2", 1, author=None),
                reply("r-0003", "R2", 1, author="collaborator")]
        result = derive(rows)["replies"]
        self.assertNotIn("author", result[0])
        self.assertNotIn("author", state.brief(result[0]))
        self.assertIsNone(state.brief(result[1])["author"])
        self.assertEqual(state.brief(result[2])["author"], "collaborator")

    def test_context_survives_item_changes_without_answering_a_card(self):
        ref = {"section": "waitingOnOthers", "id": "R5", "label": "Prepare the script"}
        r = reply("r-0001", "NOTE", 0, context=ref, inReplyTo="r-0000")
        for rows, expected in (([{"id": "R5", "what": "Prepare the script"}], "current"),
                               ([{"id": "R5", "what": "Script ready"}], "changed"),
                               ([], "missing"), ([{"id": "R5"}, {"id": "R5"}], "ambiguous")):
            with self.subTest(expected=expected):
                view = derive([r], status={"waitingOnOthers": rows, "needsYou": [{"id": "R5", "ask": "Approve?"}]})
                item = view["replies"][0]
                self.assertEqual(item["contextState"], expected)
                self.assertFalse(item["stale"])
                self.assertFalse(view["cards"]["R5"]["answeredCurrent"])
                self.assertEqual(state.brief(item)["context"], ref)
                self.assertEqual(state.brief(item)["inReplyTo"], "r-0000")
        self.assertEqual(state.context_state(None, ref), "unknown")

    def test_project_info_context_resolves_against_cards_by_title(self):
        ref = {"section": "projectInfo", "id": "health", "label": "Is it up?"}
        self.assertTrue(state.valid_context(ref))
        r = reply("r-0001", "NOTE", 0, context=ref)
        for cards, expected in (([{"id": "health", "title": "Is it up?"}], "current"),
                                ([{"id": "health", "title": "Is the API up?"}], "changed"),
                                ([{"id": "logs", "title": "Is it up?"}], "missing"),
                                ([{"id": "health"}, {"id": "health"}], "ambiguous")):
            with self.subTest(expected=expected):
                view = derive([r], status={"projectInfo": {"cards": cards}})
                self.assertEqual(view["replies"][0]["contextState"], expected)
                self.assertEqual(view["pending"], ["r-0001"])
        # The section lives in projectInfo.cards, never in a top-level list.
        for status in ({"projectInfo": [{"id": "health", "title": "Is it up?"}]}, {"projectInfo": None},
                       {"projectInfo": {"cards": "x"}}, {}):
            self.assertEqual(state.context_state(status, ref), "missing")

    def test_project_info_coverage_binds_commands_and_context(self):
        ctx = {"host": "build-01", "account": "deploy"}
        commands = [{"label": "a", "command": "systemctl status x"}, {"label": "b", "command": "curl -sS /healthz"}]
        verified = {"at": "2026-10-20T14:02:00+02:00", "scope": "s", "of": ["systemctl status x", "old"],
                    "context": dict(ctx)}
        ok, uncovered = {"state": "verified", "reason": None}, {"state": "uncovered", "reason": None}
        changed = {"state": "uncovered", "reason": "command-changed"}
        moved = {"state": "uncovered", "reason": "context-changed"}
        section = {"cards": [
            {"id": "both", "context": ctx, "commands": commands, "verified": verified},
            {"id": "untried", "commands": commands},
            {"id": "moved", "context": dict(ctx, host="build-02"), "commands": commands, "verified": verified},
            {"id": "no-context", "commands": commands, "verified": dict(verified, context={})},
            {"id": "added-context", "context": {"host": "build-01"}, "commands": commands,
             "verified": dict(verified, context={})},
            {"id": "text-only", "verified": verified},
            "not a card", {"title": "no id"},
        ]}
        self.assertEqual(state.project_info_coverage(section), {
            "both": {"systemctl status x": ok, "curl -sS /healthz": changed},
            "untried": {"systemctl status x": uncovered, "curl -sS /healthz": uncovered},
            "moved": {"systemctl status x": moved, "curl -sS /healthz": moved},
            "no-context": {"systemctl status x": ok, "curl -sS /healthz": changed},
            "added-context": {"systemctl status x": moved, "curl -sS /healthz": moved},
            "text-only": {},
        })
        self.assertEqual(state.verification_coverage(section["cards"][0])[1:], (False, [1]))
        self.assertEqual(state.verification_coverage(section["cards"][2])[1:], (True, [1]))
        for odd in (None, [], {"cards": None}, {"cards": [{"id": "x", "commands": "c", "verified": []}]}):
            self.assertIsInstance(state.project_info_coverage(odd), dict)

    def test_context_validation_tolerates_untrusted_shapes(self):
        for ref in (None, [], {}, {"section": [], "id": "R5", "label": "x"},
                    {"section": "tasks", "id": "x", "label": "\ud800"}):
            self.assertFalse(state.valid_context(ref))
            self.assertEqual(state.context_state({}, ref), "unknown")

    def test_card_without_replies(self):
        view = derive([])
        self.assertEqual(
            view["cards"]["R2"],
            {"id": "R2", "replies": [], "replyState": "none", "answeredCurrent": False,
             "awaitingAgent": False},
        )
        self.assertNotIn("NOTE", view["cards"])

    def test_concrete_answer_moves_attention_without_completing_followthrough(self):
        doc = {"needsYou": [{"id": "R1", "v": 2, "ask": "Ship?", "options": [{"label": "Yes"}]}]}
        r = reply("r-0001", "R1", 2, option="Yes")
        for acknowledgements in ([], [ack(r["rid"], "seen")], [ack(r["rid"], "acted")],
                                  [ack(r["rid"], "unknown")]):
            with self.subTest(acks=acknowledgements):
                view = derive([r], acknowledgements, status=doc)
                self.assertTrue(view["cards"]["R1"]["awaitingAgent"])
                self.assertEqual(view["replies"][0]["acks"], acknowledgements)
                self.assertEqual(view["pending"], [] if acknowledgements and
                                 acknowledgements[-1]["state"] == "acted" else [r["rid"]])

    def test_comments_and_stale_or_unknown_choices_do_not_remove_attention(self):
        doc = {"needsYou": [{"id": "R1", "v": 2, "ask": "Ship?", "options": [{"label": "Yes"}]}]}
        for r in (reply("r-0001", "R1", 2, text="Explain first?"),
                  reply("r-0001", "R1", 2, option="Yes", staleVersion=True),
                  reply("r-0001", "R1", 1, option="Yes"),
                  reply("r-0001", "R1", 2, option="Removed option"),
                  reply("r-0001", "NOTE", 0, option="Yes")):
            with self.subTest(reply=r):
                self.assertFalse(derive([r], status=doc)["cards"]["R1"]["awaitingAgent"])
        # Ordinary free text has no explicit answer/discussion distinction.
        self.assertFalse(derive([reply("r-0001", "R2", 1)])["cards"]["R2"]["awaitingAgent"])

    def test_clarification_reopens_until_another_concrete_answer(self):
        doc = {"needsYou": [{"id": "R1", "v": 2, "ask": "Ship?", "options": [{"label": "Yes"}]}]}
        answer = reply("r-0001", "R1", 2, option="Yes")
        comment = reply("r-0002", "R1", 2, text="Anything else?")
        replacement = reply("r-0003", "R1", 2, option="Yes")
        self.assertTrue(derive([answer, comment], status=doc)["cards"]["R1"]["awaitingAgent"])
        for st in ("needs-clarification", "rejected"):
            with self.subTest(state=st):
                acks = [ack(answer["rid"], st)]
                self.assertFalse(derive([answer, comment], acks, status=doc)["cards"]["R1"]["awaitingAgent"])
                self.assertTrue(derive([answer, comment, replacement], acks,
                                       status=doc)["cards"]["R1"]["awaitingAgent"])
        self.assertFalse(derive([answer, comment], [ack(comment["rid"], "needs-clarification")],
                                status=doc)["cards"]["R1"]["awaitingAgent"])

    def test_reply_state_follows_latest_ack(self):
        view = derive([reply("r-0001", "R2", 1), reply("r-0002", "R2", 1)], [ack("r-0001", "acted")])
        rs = by_rid(view)
        self.assertEqual(rs["r-0001"]["state"], "acted")
        self.assertEqual(rs["r-0002"]["state"], "sent")
        self.assertEqual(view["cards"]["R2"]["replies"], ["r-0001", "r-0002"])
        self.assertEqual(view["cards"]["R2"]["replyState"], "sent")
        self.assertTrue(view["cards"]["R2"]["answeredCurrent"])

    def test_full_ack_history_kept(self):
        acks = [ack("r-0001", "seen", "looking", 5), ack("r-0001", "acted", "done", 1, record="memlog#42")]
        r = by_rid(derive([reply("r-0001", "R2", 1, 10)], acks))["r-0001"]
        self.assertEqual([a["note"] for a in r["acks"]], ["looking", "done"])
        self.assertEqual([a["at"] for a in r["acks"]], [at(5), at(1)])
        self.assertEqual(r["acks"][1]["record"], "memlog#42")
        self.assertEqual(r["latestAck"], acks[1])

    def test_stale_on_arrival_is_passed_through(self):
        r = by_rid(derive([reply("r-0001", "R1", 1, staleVersion=True)]))["r-0001"]
        self.assertTrue(r["staleVersion"])
        self.assertTrue(r["stale"])
        self.assertEqual(r["currentV"], 2)

    def test_stale_at_read_time_when_card_bumped_after_reply(self):
        r = by_rid(derive([reply("r-0001", "R1", 1, staleVersion=False)]))["r-0001"]
        self.assertFalse(r["staleVersion"])
        self.assertTrue(r["stale"])

    def test_current_reply_not_stale(self):
        view = derive([reply("r-0001", "R1", 2)])
        self.assertFalse(by_rid(view)["r-0001"]["stale"])
        self.assertTrue(view["cards"]["R1"]["answeredCurrent"])

    def test_reply_to_answered_or_missing_card_is_stale(self):
        rs = by_rid(derive([reply("r-0001", "R3", 1), reply("r-0002", "GONE", 1)]))
        self.assertTrue(rs["r-0001"]["stale"])
        self.assertEqual(rs["r-0001"]["cardStatus"], "answered")
        self.assertTrue(rs["r-0002"]["stale"])
        self.assertIsNone(rs["r-0002"]["currentV"])

    def test_note_is_never_stale(self):
        view = derive([reply("r-0001", "NOTE", 0)], status=None)
        r = view["replies"][0]
        self.assertFalse(r["stale"])
        self.assertEqual(r["currentV"], 0)
        self.assertEqual(view["cards"]["NOTE"]["replyState"], "sent")

    def test_pending_unacked_and_brief(self):
        replies = [reply(f"r-000{i}", "R2", 1) for i in range(1, 6)]
        acks = [
            ack("r-0002", "seen"),
            ack("r-0003", "acted"),
            ack("r-0004", "needs-clarification"),
            ack("r-0005", "rejected"),
        ]
        view = derive(replies, acks)
        self.assertEqual(view["pending"], ["r-0001", "r-0002"])
        self.assertEqual(view["unacked"], ["r-0001"])
        self.assertEqual(
            state.brief(by_rid(view)["r-0001"]),
            {"rid": "r-0001", "id": "R2", "v": 1, "currentV": 1, "stale": False,
             "option": None, "text": "t", "at": at(1), "state": "sent"},
        )

    def test_unknown_ack_state_leaves_reply_pending(self):
        replies = [reply("r-0001", "R2", 1), reply("r-0002", "R2", 1)]
        for bad in (ack("r-0001", "done"), {"rid": "r-0001", "note": "n", "at": at(0)}):
            with self.subTest(ack=bad):
                view = derive(replies, [bad])
                r = by_rid(view)["r-0001"]
                self.assertEqual(r["state"], "sent")
                self.assertIn("r-0001", view["pending"])
                self.assertIn("r-0001", view["unacked"])
                self.assertEqual(r["latestAck"], bad)
                self.assertEqual(r["acks"], [bad])

    def test_brief_keeps_option(self):
        r = by_rid(derive([reply("r-0001", "R2", 1, option="Yes")]))["r-0001"]
        self.assertEqual(state.brief(r)["option"], "Yes")

    def test_noack_late(self):
        view = derive([reply("r-0001", "R2", 1, 20), reply("r-0002", "R2", 1, 5)], noack_minutes=15)
        self.assertEqual(view["noackLate"], ["r-0001"])

    def test_tolerates_odd_status(self):
        for status in (None, {}, {"needsYou": {"R1": 1}}, {"needsYou": ["x", {"ask": "no id"}]}):
            with self.subTest(status=status):
                view = derive([reply("r-0001", "R1", 1)], status=status)
                self.assertTrue(view["replies"][0]["stale"])

    def test_reply_without_rid_gets_coerced_rid(self):
        r = reply("x", "R2", 1)
        del r["rid"]
        view = derive([r])
        self.assertEqual(view["replies"][0]["rid"], "None")
        self.assertEqual((view["pending"], view["unacked"]), (["None"], ["None"]))
        self.assertEqual(state.brief(view["replies"][0])["rid"], "None")

    def test_parse_time(self):
        self.assertEqual(state.parse_time("2026-09-29T12:00:00+00:00"), NOW)
        self.assertIsNone(state.parse_time("2026-09-29T12:00:00"))
        self.assertIsNone(state.parse_time("soon"))
        self.assertIsNone(state.parse_time(None))


if __name__ == "__main__":
    unittest.main()
