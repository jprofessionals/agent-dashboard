import json
import os
import random
import re
import time
import unittest

from agent_dashboard import redaction, validate as v


def card(**kw):
    c = {"id": "R1", "ask": "Ship it?"}
    c.update(kw)
    return c


class ValidateTest(unittest.TestCase):
    def artifact(self, **changes):
        value = {"dashboardId": "project/product-owner", "name": "my-items", "revision": "a" * 64,
                 "title": "My items design", "status": "Conceptual — not implemented", "preview": "my-items-list-v1.png"}
        value.update(changes)
        return value

    def test_artifact_references_are_optional_and_structural(self):
        # No registration, file existence, or ACL lookup is needed to validate.
        for artifacts in ([], [self.artifact()], [self.artifact()] * 8,
                          [{k: value for k, value in self.artifact().items() if k not in ("preview", "status")}],
                          [self.artifact(title="é" * 200, status="x" * 200, preview="a" * 96 + ".jpg")]):
            self.assertEqual(v.validate({"needsYou": [card(artifacts=artifacts)]}), [])
        for extension in ("png", "jpg", "jpeg"):
            self.assertEqual(v.validate({"needsYou": [card(artifacts=[self.artifact(preview="image." + extension)])]}), [])

    def test_artifact_reference_errors_report_precise_paths(self):
        cases = {
            "dashboardId": (None, "project", "a/b/c", "../name", "https://example.test/p", "a/b\n"),
            "name": (None, ".hidden", "UPPER", "a/b", "x" * 41, "a\n"),
            "revision": (None, "a" * 63, "A" * 64, "a" * 64 + "\n", 3),
            "title": (None, "", " ", " Design", "Design ", "x" * 201),
            "status": (None, [], "x" * 201),
            "preview": (None, "../image.png", ".image.png", "a/b.png", "https://example.test/a.png",
                        "image.svg", "image.PNG", "_image.png", "-image.jpeg", "image.png\n", "image.png\r", "a" * 97 + ".png", "å.png"),
        }
        for field, values in cases.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    errors = v.validate({"needsYou": [card(artifacts=[self.artifact(**{field: value})])]})
                    self.assertEqual(len(errors), 1)
                    self.assertTrue(errors[0].startswith(f"$.needsYou[0].artifacts[0].{field}:"))
        for field in ("dashboardId", "name", "revision", "title"):
            value = self.artifact()
            del value[field]
            self.assertTrue(v.validate({"needsYou": [card(artifacts=[value])]}))
        for value in (None, {}, "design"):
            self.assertEqual(v.validate({"needsYou": [card(artifacts=value)]}),
                             ["$.needsYou[0].artifacts: must be a list"])
        self.assertEqual(v.validate({"needsYou": [card(artifacts=[None])]}),
                         ["$.needsYou[0].artifacts[0]: must be an object"])
        self.assertEqual(v.validate({"needsYou": [card(artifacts=[self.artifact()] * 9)]}),
                         ["$.needsYou[0].artifacts: at most 8 artifacts"])

    def test_conflict_structure_and_retained_reference_validation(self):
        c = card(type="ruling", conflict={"replyIds": ["r-0001", "r-0002"]})
        doc = {"needsYou": [c]}
        replies = [{"rid": "r-0001", "id": "NOTE"}, {"rid": "r-0002", "id": "OLD"}]
        self.assertEqual(v.validate(doc), [])
        self.assertEqual(v.conflict_references(doc, replies), [])
        self.assertTrue(v.conflict_references(doc, replies[:1]))
        self.assertTrue(v.conflict_references(doc, replies + replies[:1]))
        self.assertTrue(v.conflict_references(doc, [replies[0], {"rid": "r-0002", "id": "R1"}]))
        for value in (None, {}, {"replyIds": []}, {"replyIds": ["r-1", "r-1"]},
                      {"replyIds": ["r-1", {}]}, {"replyIds": ["r-1", "r-2"], "owner": "collaborator"}):
            self.assertTrue(v.validate({"needsYou": [card(type="ruling", conflict=value)]}))
        self.assertTrue(v.validate({"needsYou": [c, c]}))
        for changes in ({"attention": "optional", "ifUnanswered": "Proceed"},
                        {"type": "question"}, {"status": "answered"}, {"status": "answered", "answer": " "}):
            self.assertTrue(v.validate({"needsYou": [dict(c, **changes)]}))
        self.assertEqual(v.validate({"needsYou": [dict(c, status="answered", answer="Wait; deployment deferred.")]}), [])

    def test_attention_defaults_and_optional_feedback_consequence(self):
        self.assertEqual(v.validate({"needsYou": [card()]}), [])
        self.assertEqual(v.validate({"needsYou": [card(attention="optional", ifUnanswered="Keep the default")]}), [])
        for fields in ({"attention": "maybe"}, {"attention": "optional"}, {"attention": "optional", "ifUnanswered": ""}):
            self.assertTrue(v.validate({"needsYou": [card(**fields)]}))

    def test_upcoming_requires_next_action_and_owner(self):
        doc = {"waitingOnOthers": [{"id": "R5", "what": "Secret", "phase": "upcoming"}]}
        errs = v.validate(doc)
        self.assertTrue(any("nextAction" in e for e in errs))
        self.assertTrue(any("nextOwner" in e for e in errs))
        doc["waitingOnOthers"][0].update(nextAction="Prepare script", nextOwner="agent")
        self.assertEqual(v.validate(doc), [])
        doc["waitingOnOthers"][0]["phase"] = "maybe"
        self.assertTrue(v.validate(doc))

    def waiting(self, **changes):
        value = {"id": "R5", "who": "Vendor support", "what": "License key", "since": "2026-10-20T09:00:00+02:00",
                 "checkedAt": "2026-10-24T08:00:00Z",
                 "estimate": {"at": "2026-10-28T12:00:00+02:00", "text": "End of next week",
                              "source": "Support ticket reply", "checkedAt": "2026-10-24T08:00:00Z"},
                 "accelerate": "Ask the account manager to escalate",
                 "dependency": {"label": "Ticket 4411", "url": "https://example.invalid/tickets/4411"}}
        value.update(changes)
        return value

    def estimate(self, **changes):
        value = dict(self.waiting()["estimate"], **changes)
        return {k: x for k, x in value.items() if x is not None}

    def test_waiting_new_fields_are_optional_and_accept_a_full_item(self):
        for items in ([{"who": "Legal", "what": "Contract review"}],
                      [{"id": "W1", "what": "Contract review", "status": "asked"}]):
            with self.subTest(items=items):
                self.assertEqual(v.validate({"waitingOnOthers": items}), [])
                self.assertEqual(v.warnings({"waitingOnOthers": items}), [])
        self.assertEqual(v.validate({"waitingOnOthers": [self.waiting()]}), [])
        self.assertEqual(v.warnings({"waitingOnOthers": [self.waiting()]}), [])
        for estimate in (self.estimate(at=None), self.estimate(text=None), self.estimate(text="é" * 200)):
            self.assertEqual(v.validate({"waitingOnOthers": [self.waiting(estimate=estimate)]}), [])
        for extra in ({"accelerate": "x" * 500}, {"dependency": {"label": "x" * 200, "url": self.long_url(2000)}},
                      {"dependency": {"label": "Board", "url": "/d/proj/main"}},
                      {"dependency": {"label": "CI", "url": "https://ci.example/run/1"}},
                      {"dependency": {"label": "Board", "url": "/d/agent-dashboard/x"}},
                      {"dependency": {"label": "Project", "url": "/p/agent-dashboard"}}):
            self.assertEqual(v.validate({"waitingOnOthers": [self.waiting(**extra)]}), [])

    @staticmethod
    def long_url(size):
        prefix = "https://example.invalid/"
        return prefix + "a" * (size - len(prefix))

    def test_waiting_new_field_errors_name_exact_paths(self):
        p = "$.waitingOnOthers[0]"
        when = "an ISO 8601 timestamp with a timezone offset"
        cases = [
            ({"checkedAt": "2026-10-24T08:00:00"}, f"{p}.checkedAt: must be {when}"),
            ({"checkedAt": None}, f"{p}.checkedAt: must be {when}"),
            ({"estimate": self.estimate(checkedAt=None)}, f"{p}.estimate.checkedAt: required, {when}"),
            ({"estimate": self.estimate(checkedAt="yesterday")}, f"{p}.estimate.checkedAt: required, {when}"),
            ({"estimate": self.estimate(source=None)},
             f"{p}.estimate.source: required, a trimmed non-empty string of at most 200 characters"),
            ({"estimate": self.estimate(source=" ticket")},
             f"{p}.estimate.source: required, a trimmed non-empty string of at most 200 characters"),
            ({"estimate": self.estimate(source="x" * 201)},
             f"{p}.estimate.source: required, a trimmed non-empty string of at most 200 characters"),
            ({"estimate": self.estimate(at=None, text=None)}, f"{p}.estimate: needs at or text"),
            ({"estimate": self.estimate(at="2026-10-28T12:00:00")}, f"{p}.estimate.at: must be {when}"),
            ({"estimate": self.estimate(text="x" * 201)},
             f"{p}.estimate.text: must be a trimmed non-empty string of at most 200 characters"),
            ({"estimate": self.estimate(text="")},
             f"{p}.estimate.text: must be a trimmed non-empty string of at most 200 characters"),
            ({"estimate": self.estimate(eta="soon")},
             f"{p}.estimate.eta: unknown key; allowed: at, checkedAt, source, text"),
            ({"estimate": "next week"}, f"{p}.estimate: must be an object"),
            ({"estimate": None}, f"{p}.estimate: must be an object"),
            ({"accelerate": ""}, f"{p}.accelerate: must be a trimmed non-empty string of at most 500 characters"),
            ({"accelerate": "x" * 501}, f"{p}.accelerate: must be a trimmed non-empty string of at most 500 characters"),
            ({"accelerate": 5}, f"{p}.accelerate: must be a trimmed non-empty string of at most 500 characters"),
            ({"accelerate": None}, f"{p}.accelerate: must be a trimmed non-empty string of at most 500 characters"),
            ({"dependency": {"label": "Ticket 4411"}},
             f"{p}.dependency.url: required, a trimmed non-empty string of at most 2000 characters"),
            ({"dependency": {"url": "https://example.invalid/t"}},
             f"{p}.dependency.label: required, a trimmed non-empty string of at most 200 characters"),
            ({"dependency": {"label": "x" * 201, "url": "https://example.invalid/t"}},
             f"{p}.dependency.label: required, a trimmed non-empty string of at most 200 characters"),
            ({"dependency": {"label": "Ticket", "url": self.long_url(2001)}},
             f"{p}.dependency.url: required, a trimmed non-empty string of at most 2000 characters"),
            *(({"dependency": {"label": "Ticket", "url": url}},
               f"{p}.dependency.url: must start with http:// or https:// (lowercase) or /d/ or /p/")
              for url in ("javascript:alert(1)", "javascript:x", "docs/x.md", "https://user:pw@example.invalid/x",
                          "https://u:p@host/x", "/home/user/NOTES.md", "//host/x", "HTTP://x")),
            ({"dependency": "Ticket 4411"}, f"{p}.dependency: must be an object"),
        ]
        for changes, message in cases:
            with self.subTest(changes=changes):
                self.assertEqual(v.validate({"waitingOnOthers": [self.waiting(**changes)]}), [message])
        # Errors are per item: the second item is reported at its own index.
        errors = v.validate({"waitingOnOthers": [self.waiting(), self.waiting(estimate=self.estimate(source=None))]})
        self.assertEqual(errors, ["$.waitingOnOthers[1].estimate.source: required, a trimmed non-empty string "
                                  "of at most 200 characters"])

    def test_duplicate_waiting_ids_warn_without_refusing(self):
        doc = {"waitingOnOthers": [{"id": "R5", "what": "a"}, {"id": "R5", "what": "b"}]}
        self.assertEqual(v.validate(doc), [])
        self.assertEqual(v.warnings(doc), [
            "$.waitingOnOthers[1].id: duplicate of $.waitingOnOthers[0].id; "
            "keep one item per dependency or give it a distinct id"])
        # Every later copy points at the first occurrence, not at the previous copy.
        for items, later in (([{"id": "R5"}] * 3, (1, 2)), ([{"id": "R5"}, {"id": "R6"}, {"id": "R5"}, {"id": "R5"}], (2, 3))):
            with self.subTest(items=items):
                self.assertEqual(v.validate({"waitingOnOthers": items}), [])
                self.assertEqual(v.warnings({"waitingOnOthers": items}), [
                    f"$.waitingOnOthers[{j}].id: duplicate of $.waitingOnOthers[0].id; "
                    "keep one item per dependency or give it a distinct id" for j in later])
        for items in ([{"id": 5}, {"id": 5}], [{"id": None}, {"id": None}], [{}, {}],
                      [{"id": "R5"}, {"id": "r5"}, {"id": "R5 "}], [{"id": "R5"}, {"id": "R6"}]):
            with self.subTest(items=items):
                self.assertEqual(v.warnings({"waitingOnOthers": items}), [])

    def test_waiting_text_is_treated_like_other_status_text_by_the_secret_rules(self):
        # Status text in needsYou, waitingOnOthers, stuck and tasks is published
        # and displayed escaped but unmasked. Only projectInfo is scanned at
        # publish, so a secret here is accepted like one in what/who. Recorded
        # as a finding on #12. Change both together or neither.
        for changes in ({"what": SECRET}, {"accelerate": SECRET}, {"estimate": self.estimate(source=SECRET)},
                        {"estimate": self.estimate(text=SECRET)}, {"dependency": {"label": SECRET, "url": "/d/x"}}):
            with self.subTest(changes=changes):
                self.assertEqual(v.validate({"waitingOnOthers": [self.waiting(**changes)]}), [])
        self.assertTrue(redaction.has_secret(SECRET))
        self.assertTrue(any("looks like a secret" in e for e in v.validate(info(info_card(summary=SECRET)))))

    def activity(self, **changes):
        value = {"state": "fixing", "owner": "worker", "summary": "Fixing the rounding case from review 2",
                 "nextAction": "Push the fix and request review", "nextOwner": "worker",
                 "checkedAt": "2026-10-04T12:00:00Z", "revision": "a" * 40,
                 "evidence": [{"label": "Round 2: not approved", "url": "https://example.invalid/review/2",
                               "at": "2026-10-03T12:00:00Z", "revision": "a" * 40}]}
        value.update(changes)
        return value

    def test_activity_is_optional_and_accepts_each_reported_state(self):
        for state in v.ACTIVITY_STATES:
            doc = {"tasks": [{"id": "T1", "status": "doing", "activity": self.activity(state=state)}],
                   "stuck": [{"id": "B1", "taskId": "T1"}]}
            with self.subTest(state=state):
                self.assertEqual(v.validate(doc), [])
                self.assertEqual(v.warnings(doc), [])
        self.assertEqual(v.validate({"tasks": [{"id": "legacy", "note": "old text"}],
                                     "stuck": [{"what": "Waiting", "waitingOn": "someone"}]}), [])

    def test_activity_errors_have_paths_and_do_not_accept_invented_freshness(self):
        invalid = self.activity(owner="", nextAction=None, checkedAt="2026-10-04T12:00:00", revision=3,
                                evidence=[{"label": "review", "url": 3, "at": "yesterday"}])
        errors = v.validate({"tasks": [{"activity": invalid}], "stuck": [{"taskId": []}]})
        for field in ("owner", "nextAction", "checkedAt", "revision", "evidence[0].url", "evidence[0].at"):
            self.assertTrue(any(e.startswith(f"$.tasks[0].activity.{field}:") for e in errors), field)
        self.assertIn("$.stuck[0].taskId: must be a non-empty string", errors)
        for activity in (None, [], "running"):
            self.assertEqual(v.validate({"tasks": [{"activity": activity}]}),
                             ["$.tasks[0].activity: must be an object"])
        for evidence, suffix in (("link", "evidence: must be a list"), ([None], "evidence[0]: must be an object")):
            self.assertEqual(v.validate({"tasks": [{"activity": self.activity(evidence=evidence)}]}),
                             [f"$.tasks[0].activity.{suffix}"])

    def test_broken_links_warn_without_discarding_legacy_tasks(self):
        for tasks in ([], [{"id": "T1"}, {"id": "T1"}]):
            doc = {"tasks": tasks, "stuck": [{"taskId": "T1"}]}
            self.assertEqual(v.validate(doc), [])
            self.assertIn("progress will be unknown", v.warnings(doc)[0])
        for cards in ([], [card(status="answered")]):
            doc = {"tasks": [{"activity": self.activity(state="idle", needsYouId="R1")}], "needsYou": cards}
            self.assertEqual(v.validate(doc), [])
            self.assertIn("no open card", v.warnings(doc)[0])
        doc["needsYou"] = [card()]
        self.assertEqual(v.warnings(doc), [])

    def test_waiting_task_id_type_is_refused_with_its_path(self):
        for bad in ("", "   ", 12, None, [], {}, True):
            with self.subTest(bad=bad):
                self.assertEqual(v.validate({"waitingOnOthers": [{"what": "x", "taskId": bad}]}),
                                 ["$.waitingOnOthers[0].taskId: must be a non-empty string"])

    def test_waiting_task_id_warns_only_when_the_link_is_broken(self):
        advisory = "$.waitingOnOthers[0].taskId: must refer to one task; the page marks it missing or ambiguous"
        for tasks in ([], [{"id": "T2"}], [{"id": "T1"}, {"id": "T1"}]):
            doc = {"tasks": tasks, "waitingOnOthers": [{"what": "x", "taskId": "T1"}]}
            with self.subTest(tasks=tasks):
                self.assertEqual(v.validate(doc), [])
                self.assertEqual(v.warnings(doc), [advisory])
        for status in ("todo", "doing", "done", "blocked"):
            doc = {"tasks": [{"id": "T1", "status": status}], "waitingOnOthers": [{"what": "x", "taskId": "T1"}]}
            with self.subTest(status=status):
                self.assertEqual(v.validate(doc), [])
                self.assertEqual(v.warnings(doc), [])
        self.assertEqual(v.warnings({"tasks": [], "waitingOnOthers": [{"what": "no link"}]}), [])

    def test_task_key_is_a_string_or_a_safe_integer_as_decimal_text(self):
        limit = 2 ** 53 - 1
        for value, key in (("T1", "T1"), ("12", "12"), ("12 ", "12 "), ("012", "012"), ("", ""), (12, "12"),
                           (12.0, "12"), (0, "0"), (-0.0, "0"), (-12, "-12"), (limit, str(limit)), (-limit, str(-limit)),
                           (float(limit), str(limit))):
            with self.subTest(value=value):
                self.assertEqual(v.task_key(value), key)
        for value in (True, False, None, 1.5, 1e21, limit + 1, -limit - 1, float(limit + 1), float("inf"), float("nan"),
                      [], [1], {}, {"a": 1}):
            with self.subTest(value=value):
                self.assertIsNone(v.task_key(value))

    def test_blockers_and_waits_resolve_task_ids_the_same_way(self):
        for ids, ref, broken in (([12], "12", False), ([12.0], "12", False), ([12, "12"], "12", True), ([12, 12.0], "12", True),
                                 (["12"], "12", False), ([12], "12.0", True), ([12], "012", True), (["12"], " 12", True),
                                 ([True], "True", True), ([True], "true", True), ([1.5], "1.5", True), ([None], "None", True),
                                 ([2 ** 53], str(2 ** 53), True), ([2 ** 53 - 1], str(2 ** 53 - 1), False)):
            doc = {"tasks": [{"id": i} for i in ids], "stuck": [{"taskId": ref}], "waitingOnOthers": [{"what": "x", "taskId": ref}]}
            with self.subTest(ids=ids, ref=ref):
                self.assertEqual(v.validate(doc), [])
                notes = v.warnings(doc)
                self.assertEqual(len(notes), 2 if broken else 0, notes)

    def test_unsubstantiated_and_unknown_activity_warn_not_infer(self):
        doc = {"tasks": [{"activity": self.activity(state="awaiting-review", evidence=[])}]}
        self.assertEqual(v.validate(doc), [])
        self.assertIn("pushed revision and evidence", v.warnings(doc)[0])
        activity = self.activity(state="custom-state")
        doc = {"tasks": [{"activity": activity}]}
        self.assertEqual(v.validate(doc), [])
        self.assertIn("progress will be unknown", v.warnings(doc)[0])
        self.assertEqual(activity["state"], "custom-state")
        self.assertNotIn("needsYou", doc)

    def test_minimal_and_empty_docs_pass(self):
        self.assertEqual(v.validate({}), [])
        self.assertEqual(v.validate({"schema": 1, "title": "t", "needsYou": [card()]}), [])

    def test_unknown_sections_fields_and_values_pass(self):
        # Review Focus 1: example-project uses task status "implementing".
        doc = {
            "packages": [{"id": "p"}],
            "review": {},
            "updatedAt": "x",
            "needsYou": [card(type="decision", extra={"k": 1}, answer=None)],
            "tasks": [{"id": "t", "status": "implementing"}],
        }
        self.assertEqual(v.validate(doc), [])

    def test_not_an_object(self):
        self.assertEqual(v.validate([1]), ["$: must be a JSON object"])

    def test_optional_card_flags_require_booleans(self):
        for key in ("freeText", "irreversible"):
            for value in (None, 0, 1, "false", [], {}):
                with self.subTest(key=key, value=value):
                    self.assertEqual(v.validate({"needsYou": [card(**{key: value})]}),
                                     [f"$.needsYou[0].{key}: must be a boolean"])
            for value in (True, False):
                self.assertEqual(v.validate({"needsYou": [card(**{key: value})]}), [])

    def test_known_times_require_timezone_and_valid_date(self):
        for section, field in (("needsYou", "since"), ("waitingOnOthers", "since"),
                               ("stuck", "since"), ("tasks", "since"),
                               ("deliverables", "at"), ("events", "at")):
            base = card() if section == "needsYou" else {}
            for value in (None, 1, [], "nonsense", "2026-10-04", "2026-10-04T12:00:00", "2026-02-30T12:00:00Z"):
                with self.subTest(section=section, value=value):
                    self.assertEqual(v.validate({section: [dict(base, **{field: value})]}),
                                     [f"$.{section}[0].{field}: must be an ISO 8601 timestamp with a timezone offset"])
            for value in ("2026-10-04T12:00:00Z", "2026-10-04T12:00:00.123+02:00", "2026-10-04T12:00:00-07:00"):
                self.assertEqual(v.validate({section: [dict(base, **{field: value})]}), [])
        # Opaque custom/panel data is not subjected to built-in field rules.
        self.assertEqual(v.validate({"custom": {"at": "later"},
                                     "panels": [{"type": "table", "data": {"since": "forever"}}]}), [])

    def test_advisories_allow_custom_values_and_warn_only_above_event_limit(self):
        self.assertEqual(v.warnings({"needsYou": [card(type="unblock")],
                                     "tasks": [{"status": "blocked"}], "events": [{"kind": "ok"}] * 200}), [])
        doc = {"packages": [], "tasks": [{"status": "implementing"}], "events": [{"kind": "info"}]}
        self.assertEqual(v.validate(doc), [])
        warnings = v.warnings(doc)
        self.assertEqual(len(warnings), 3)
        self.assertIn("Other data", warnings[0])
        self.assertIn("$.tasks[0].status", warnings[1])
        self.assertIn("$.events[0].kind", warnings[2])
        self.assertEqual(len(v.warnings({"events": [{}] * 201})), 1)

    REPORTED = "Kjør kommandoene i docs/investigations/2026-10-24-example-project/NOTES.md, punkt 2 under Neste steg."

    def offline_warnings(self, text, field="instructions", **kw):
        doc = {"needsYou": [card(**dict({"type": "permission", field: text}, **kw))]}
        return [w for w in v.warnings(doc) if "mentions reading" in w]

    def test_offline_card_pointing_at_repository_file_warns(self):
        cases = [
            (self.REPORTED, {}, "docs/investigations/2026-10-24-example-project/NOTES.md"),
            ("Read docs/runbook/rotation.md before approving.", {}, "docs/runbook/rotation.md"),
            ("Les docs/drift/rotasjon.md i repoet før du godkjenner.", {"type": "secret"}, "docs/drift/rotasjon.md"),
            ("See README for the steps.", {}, "README"),
            ("Follow CONTRIBUTING, then AGENTS.", {}, "CONTRIBUTING"),
            ("Use the SSH steps in OPS.md.", {}, "OPS.md"),
            ("Follow the steps in `docs/x.md` first.", {}, "docs/x.md"),
            ("Sjekk ./NOTES.txt og /srv/notes.txt.", {}, "./NOTES.txt"),
            ("Use the steps (see [NOTES](docs/x/NOTES.md)).", {}, "docs/x/NOTES.md"),
            ("```\nRun docs/x.md\n", {}, "docs/x.md"),  # an unclosed fence is prose
            # Phrases that say where the steps are, with the file directly after.
            ("the commands are in NOTES.md", {}, "NOTES.md"),
            ("kommandoene ligger i FUNN.md", {}, "FUNN.md"),
            ("kommandoene finnes i FUNN.md", {}, "FUNN.md"),
            ("kommandoene er i NOTES.md", {}, "NOTES.md"),
            ("The steps are in `docs/x.md`, section 2.", {}, "docs/x.md"),
            ("Se docs/x.md", {}, "docs/x.md"),
            ("se docs/x.md", {}, "docs/x.md"),
            ("Read the steps - README.md has them.", {}, "README.md"),  # a lone dash is not a flag
            ("Read README.", {"status": "open"}, "README"),
        ]
        for text, extra, token in cases:
            with self.subTest(text=text):
                doc = {"needsYou": [card(**dict({"type": "permission", "instructions": text}, **extra))]}
                self.assertEqual(v.validate(doc), [])
                self.assertEqual(v.warnings(doc), [
                    f"$.needsYou[0].instructions: mentions reading {token} but the card has no evidence link or "
                    "published artifact; the operator cannot open repository files from the dashboard. "
                    "Publish it with `artifact publish` or link it in evidence"])
        detail = self.offline_warnings(self.REPORTED, field="detail")
        self.assertEqual(len(detail), 1)
        self.assertTrue(detail[0].startswith("$.needsYou[0].detail: mentions reading docs/investigations/"))
        # At most one warning per field, but each field is checked.
        both = self.offline_warnings("Read a.md. Read b.md.", detail="See README.")
        self.assertEqual([w.split(":")[0] for w in both],
                         ["$.needsYou[0].instructions", "$.needsYou[0].detail"])
        self.assertIn("mentions reading a.md ", both[0])

    @staticmethod
    def quadratic_strip_code(text):
        """The pre-fix _strip_code, kept as the reference for what counts as code."""
        lines, kept, i = text.split("\n"), [], 0
        while i < len(lines):
            if v._FENCE_OPEN_RE.fullmatch(lines[i]):
                end = next((j for j in range(i + 1, len(lines)) if v._FENCE_CLOSE_RE.fullmatch(lines[j])), None)
                if end is not None:
                    i = end + 1
                    continue
            kept.append(lines[i])
            i += 1
        return v._INLINE_CODE_RE.sub(lambda m: " " if re.search(r"\s", m.group(1)) else m.group(1), "\n".join(kept))

    def test_offline_card_warning_is_linear_in_unmatched_fences(self):
        # Rescanning for a closer after every unmatched opener was quadratic:
        # 72 KB of "```sh" lines took 8-10 s. One pass takes about 0.02 s.
        matched = "```sh\nRun docs/hidden.md\n```\n"  # code: never a warning
        text = matched + "```sh\n" * 12000 + "Read docs/z.md before approving."
        self.assertGreater(len(text), 72000)
        started = time.perf_counter()
        warned = self.offline_warnings(text)
        self.assertLess(time.perf_counter() - started, 0.5)
        # The unclosed openers and everything after them stay prose, as on the page.
        self.assertEqual(len(warned), 1)
        self.assertIn("mentions reading docs/z.md ", warned[0])
        # Only the matched block goes; the inline pass then drops each empty ``
        # span. test_strip_code_matches_previous_parser covers equivalence on
        # small inputs; the old parser is too slow to compare here.
        self.assertEqual(v._strip_code(text), "`sh\n" * 12000 + "Read docs/z.md before approving.")

    def test_strip_code_matches_previous_parser(self):
        pieces = ["```", "```sh", "```sh ", "````", "``` not a close", "Run `a b` and `docs/x.md`", "prose", ""]
        rng = random.Random(24)
        for _ in range(2000):
            text = "\n".join(rng.choice(pieces) for _ in range(rng.randint(0, 12)))
            self.assertEqual(v._strip_code(text), self.quadratic_strip_code(text), repr(text))

    # Mirrors dashboard.js linkUrl: only these render as links the operator can open.
    LINKED_URLS = ("https://example.invalid/x", "HTTP://x", "/d/synth/ops/", "/p/synth/")
    PLAIN_URLS = ("/home/user/project/docs/NOTES.md", "//intranet/NOTES.md", "docs/NOTES.md", "ftp://x/NOTES.md", "", 3)

    def test_offline_card_warning_suppressed_only_by_linked_evidence(self):
        for url in self.LINKED_URLS + self.PLAIN_URLS:
            with self.subTest(url=url):
                warned = self.offline_warnings(self.REPORTED, evidence=[{"label": "x", "url": url}])
                self.assertEqual(len(warned), 0 if url in self.LINKED_URLS else 1)

    def test_offline_card_warning_skips_reachable_or_non_reading_text(self):
        notes = {"label": "NOTES", "url": "/d/example-project/ops/artifacts/notes/" + "a" * 64 + "/"}
        self.assertEqual(v.warnings({"needsYou": [card(instructions=self.REPORTED)]}), [])
        self.assertEqual(v.warnings({"needsYou": [card(type="question", instructions=self.REPORTED)]}), [])
        for status in ("answered", "closed"):
            self.assertEqual(self.offline_warnings(self.REPORTED, status=status), [])
        for extra in ({"evidence": [notes]},
                      {"evidence": [{"label": "x", "url": "relative/NOTES.md"}, notes]},
                      {"artifacts": [self.artifact()]}):
            with self.subTest(extra=extra):
                self.assertEqual(self.offline_warnings(self.REPORTED, **extra), [])
        self.assertEqual(len(self.offline_warnings(self.REPORTED, artifacts=[])), 1)
        for text in ("Run `systemctl restart example-service` from /srv/example-service",
                     "cat /etc/hosts",
                     "Check /var/log/x and docs/ first.",
                     "Copy this:\n```sh\ncp docs/x.md /tmp/\n```\nThen approve.",
                     "Run `cat docs/x.md` on the host.",
                     "Lesson learned: docs/x.md",
                     "Read the card. The file is docs/x.md",
                     "see https://example.invalid/docs/x.md",
                     "Use v0.2.0 of the tool.",
                     "Read docs/x.md.bak on the host.",
                     "the details are in the log at /var/log/x",
                     "the details are in the file docs/x.md",
                     "The commands are in. NOTES.md has history.",
                     # Only listed doc names count without an extension.
                     "Use the SSH key from the vault.",
                     "Kjør sudo i TERMINALEN.",
                     "see the readme",
                     "Check READMEFILE first.",
                     # "read-only" is not a verb; upper-case "SE" is not Norwegian "se".
                     "Grant read-only access to the bucket listed in NOTES.md.",
                     "Grant SE access per TEAM.md.",
                     # A flag's value is an argument, not reading material.
                     "In /srv/app, run ./deploy.sh --notes release-notes.txt",
                     # A doc name followed by ":" is a marker.
                     "Approve the push. TODO: check the build afterwards.",
                     "NOTES: run this as root."):
            with self.subTest(text=text):
                self.assertEqual(self.offline_warnings(text), [])
        for value in (["Read docs/x.md"] * 500, {"text": "Read README"}, 3, None):
            with self.subTest(value=type(value).__name__):
                self.assertEqual(self.offline_warnings(value), [])
                self.assertEqual(self.offline_warnings(value, field="detail"), [])

    def test_schema(self):
        self.assertEqual(v.validate({"schema": 2}), ["$.schema: must be 1"])
        self.assertEqual(v.validate({"schema": True}), ["$.schema: must be 1"])

    def test_section_types(self):
        self.assertEqual(v.validate({"tasks": {}}), ["$.tasks: must be a list"])
        self.assertEqual(v.validate({"events": [{"at": "2026-10-04T12:00:00Z"}, "oops"]}), ["$.events[1]: must be an object"])
        self.assertEqual(v.validate({"title": 3}), ["$.title: must be a string"])

    def test_card_rules(self):
        cases = [
            ({"ask": "x"}, "$.needsYou[0].id: required"),
            (card(id="bad id"), "$.needsYou[0].id: must match ^[A-Za-z0-9._-]{1,40}$"),
            (card(id="R1\n"), "$.needsYou[0].id: must match ^[A-Za-z0-9._-]{1,40}$"),
            (card(id="NOTE"), "$.needsYou[0].id: NOTE is reserved for general notes"),
            (card(ask=""), "$.needsYou[0].ask: required, a non-empty string"),
            ({"id": "R1"}, "$.needsYou[0].ask: required, a non-empty string"),
            (card(v=0), "$.needsYou[0].v: must be a positive integer"),
            (card(v=True), "$.needsYou[0].v: must be a positive integer"),
            (card(status="pending"), "$.needsYou[0].status: must be one of open, answered, closed"),
            (card(type=3), "$.needsYou[0].type: must be a string"),
            (card(options=[{"consequence": "x"}]), "$.needsYou[0].options[0]: must be an object with a string label"),
            (card(options={}), "$.needsYou[0].options: must be a list"),
            (card(evidence=[{"label": "x"}]), "$.needsYou[0].evidence[0]: must be an object with a string url"),
        ]
        for c, want in cases:
            with self.subTest(want=want):
                self.assertEqual(v.validate({"needsYou": [c]}), [want])

    def test_duplicate_card_ids(self):
        self.assertEqual(
            v.validate({"needsYou": [card(), card()]}),
            ["$.needsYou[1].id: duplicate of $.needsYou[0].id"],
        )

    def test_panel_type(self):
        self.assertEqual(v.validate({"panels": [{"type": "table", "data": {}}]}), [])
        self.assertEqual(
            v.validate({"panels": [{"type": "Bad_Type"}]}),
            ["$.panels[0].type: must match ^[a-z0-9][a-z0-9-]{0,39}$"],
        )

    def test_every_problem_reported(self):
        errs = v.validate({"schema": 2, "needsYou": [card(id="NOTE", v=0)]})
        self.assertEqual(errs, [
            "$.schema: must be 1",
            "$.needsYou[0].id: NOTE is reserved for general notes",
            "$.needsYou[0].v: must be a positive integer",
        ])

    def test_validate_bytes(self):
        self.assertEqual(v.validate_bytes(b'{"title": "t"}'), ({"title": "t"}, []))
        doc, errs = v.validate_bytes(b"{nope")
        self.assertIsNone(doc)
        self.assertTrue(errs[0].startswith("$: not valid JSON"))
        doc, errs = v.validate_bytes(b" " * (1024 * 1024 + 1))
        self.assertIsNone(doc)
        self.assertIn("limit", errs[0])

    def test_validate_bytes_deep_nesting(self):
        doc, errs = v.validate_bytes(b"[" * 200000)
        self.assertIsNone(doc)
        self.assertEqual(len(errs), 1)
        self.assertTrue(errs[0].startswith("$: not valid JSON"))


EXAMPLE = os.path.join(os.path.dirname(__file__), "..", "docs", "examples", "project-info.json")
SECRET = "password=synthetic-not-real"


def info_card(**kw):
    c = {"id": "health", "title": "Is it up?", "summary": "One command.",
         "commands": [{"label": "State", "command": "systemctl --user status demo.service"}],
         "context": {"host": "build-01", "account": "deploy"},
         "verified": {"at": "2026-10-20T14:02:00+02:00", "scope": "Ran it once",
                      "of": ["systemctl --user status demo.service"],
                      "context": {"host": "build-01", "account": "deploy"}}}
    c.update(kw)
    return c


def info(*cards, **kw):
    return {"projectInfo": dict({"cards": list(cards) or [info_card()]}, **kw)}


class ProjectInfoValidateTest(unittest.TestCase):
    def load_example(self):
        with open(EXAMPLE, encoding="utf-8") as f:
            return json.load(f)

    def errors(self, doc):
        return v.validate(doc)

    def test_example_is_valid_without_warnings_or_secret_hits(self):
        doc = self.load_example()
        self.assertEqual(v.validate(doc), [])
        self.assertEqual(v.warnings(doc), [])
        strings = [s for _, s in v._strings(doc, "$")]
        self.assertGreater(len(strings), 50)
        self.assertFalse([s for s in strings if redaction.has_secret(s)])

    def test_minimal_and_full_card_shapes_are_valid(self):
        self.assertEqual(self.errors(info()), [])
        full = info_card(details="Line one\nline two", uncertainty="Port may differ",
                         links=[{"label": "Repo", "url": "https://git.example.invalid/acme/shop", "kind": "repo"},
                                {"label": "Overview", "url": "/p/acme/"},
                                {"label": "Local", "url": "http://localhost:8080/x?y=1#z"}],
                         facts=[{"text": "Unit file exists", "source": "deploy/x.service"}],
                         instructions=[{"text": "Check it", "source": "derived; not tried"}],
                         artifacts=[])
        full["commands"][0].update(interpretation="active means up", limits="Not the proxy")
        self.assertEqual(self.errors(info(full, handover="Register this ID with your role.")), [])
        self.assertEqual(self.errors(info(*[info_card(id=f"c{i}") for i in range(50)])), [])

    def test_section_shape_and_unknown_keys(self):
        cases = {
            "must be an object": {"projectInfo": []},
            "$.projectInfo.cards: required, a list of 1 to 50": {"projectInfo": {}},
            "$.projectInfo.cards: required, a list of 1 to 50 cards": info(*[info_card(id=f"c{i}") for i in range(51)]),
            "$.projectInfo.maintainer: unknown key": info(maintainer="orchestrator"),
            "$.projectInfo.cards[0].notes: unknown key": info(info_card(notes="x")),
            "$.projectInfo.cards[0].commands[0].shell: unknown key": info(info_card(
                commands=[{"label": "x", "command": "true", "shell": "sh"}])),
            "$.projectInfo.handover: must be a trimmed string of at most 2000": info(handover="x" * 2001),
        }
        for expected, doc in cases.items():
            with self.subTest(expected=expected):
                errs = self.errors(doc)
                self.assertEqual(len(errs), 1, errs)
                self.assertIn(expected, errs[0])
        self.assertEqual(self.errors({"projectInfo": {"cards": []}}),
                         ["$.projectInfo.cards: required, a list of 1 to 50 cards"])

    def test_card_ids(self):
        for bad, message in (("bad id", "must match"), ("x" * 41, "must match"), (None, "must match"),
                             ("NOTE", "NOTE is reserved")):
            with self.subTest(id=bad):
                errs = self.errors(info(info_card(id=bad)))
                self.assertEqual(len(errs), 1, errs)
                self.assertIn(message, errs[0])
        self.assertEqual(self.errors(info(info_card(), info_card(), info_card(id="other"))),
                         ["$.projectInfo.cards[1].id: duplicate of $.projectInfo.cards[0].id"])

    def test_text_limits_trimming_and_required_fields(self):
        cases = [("title", "x" * 121), ("title", ""), ("title", " padded"), ("summary", "x" * 501),
                 ("details", "x" * 8001), ("details", "trailing\n"), ("uncertainty", "x" * 2001), ("summary", 3)]
        for field, value in cases:
            with self.subTest(field=field, value=value[:10] if isinstance(value, str) else value):
                errs = self.errors(info(info_card(**{field: value})))
                self.assertEqual(len(errs), 1, errs)
                self.assertTrue(errs[0].startswith(f"$.projectInfo.cards[0].{field}:"))
        for field in ("title", "summary"):
            card = info_card()
            del card[field]
            self.assertEqual(len(self.errors(info(card))), 1)
        self.assertEqual(self.errors(info(info_card(details="x" * 8000))), [])
        lists = {"links": ({"label": "x", "url": "/x"}, 20), "facts": ({"text": "x", "source": "y"}, 40),
                 "instructions": ({"text": "x", "source": "y"}, 40),
                 "commands": ({"label": "x", "command": "true"}, 20)}
        for key, (item, limit) in lists.items():
            with self.subTest(list=key):
                card = info_card(**{key: [item] * limit})
                card["verified"]["of"] = ["true"]
                self.assertEqual(self.errors(info(card)), [])
                errs = self.errors(info(info_card(**{key: [item] * (limit + 1)})))
                self.assertIn(f"$.projectInfo.cards[0].{key}: at most {limit} items", errs)
        for key, item in (("facts", {"text": "x"}), ("commands", {"label": "x"}), ("links", {"url": "/x"})):
            self.assertEqual(len(self.errors(info(info_card(**{key: [item]})))), 1, key)

    def test_link_urls(self):
        good = ("https://git.example.invalid/acme/shop", "http://127.0.0.1:8765/p/acme/", "/d/acme/project-info/",
                "/", "https://[::1]:8080/x")
        bad = ("https://user:pass@git.example.invalid/x", "https://token@git.example.invalid/x",
               "git@git.example.invalid:acme/shop.git", "ssh://git.example.invalid/acme", "relative/path",
               "//evil.example.invalid/x", "/\\evil.example.invalid", "https://", "https:///path",
               "javascript:alert(1)", "HTTPS://git.example.invalid", "https://host:port/", "https://a b/",
               "https://[::1/x", "", " /x", "ftp://files.example.invalid/x")
        for url in good:
            with self.subTest(url=url):
                self.assertEqual(self.errors(info(info_card(links=[{"label": "x", "url": url}]))), [])
        for url in bad:
            with self.subTest(url=url):
                errs = self.errors(info(info_card(links=[{"label": "x", "url": url}])))
                self.assertTrue(any(e.startswith("$.projectInfo.cards[0].links[0].url:") for e in errs), errs)
                self.assertFalse(any(len(url) > 8 and url in e for e in errs))

    def test_verified(self):
        cases = {"at": ("2026-10-20T14:02:00", "yesterday", None), "scope": ("", "x" * 2001),
                 "of": ([], ["x"] * 21, [""], [" padded"], "systemctl", [3]),
                 "context": (None, [], "build-01", {"host": ""}, {f"k{i}": "v" for i in range(9)})}
        for field, values in cases.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    card = info_card()
                    card["verified"] = dict(card["verified"], **{field: value})
                    errs = self.errors(info(card))
                    self.assertTrue(errs, value)
                    self.assertTrue(all(e.startswith(f"$.projectInfo.cards[0].verified.{field}") for e in errs), errs)
        for value in ("checked", [], {"at": "2026-10-20T14:02:00+02:00", "scope": "s", "of": ["x"], "context": {},
                                      "by": "me"}):
            self.assertTrue(self.errors(info(info_card(verified=value))))
        card = info_card()
        del card["verified"]["context"]
        self.assertEqual(self.errors(info(card)), ["$.projectInfo.cards[0].verified.context: required, a copy of "
                                                   "the card's context at verification time ({} for none)"])
        self.assertEqual(self.errors(info(info_card(verified={"at": "2026-10-20T12:02:00Z", "scope": "s",
                                                               "of": ["anything at all"], "context": {}}))), [])

    def test_card_context(self):
        good = ({"host": "build-01"}, {f"k{i}": "v" * 200 for i in range(8)}, {"working directory": "/srv/x"})
        for context in good:
            self.assertEqual(self.errors(info(self.no_verified(context))), [])
        bad = ({}, [], "build-01", {f"k{i}": "v" for i in range(9)}, {"host": ""}, {"host": " x"},
               {"host": "v" * 201}, {"k" * 41: "v"}, {"": "v"}, {" host": "v"}, {"host": 3})
        for context in bad:
            with self.subTest(context=context):
                errs = self.errors(info(self.no_verified(context)))
                self.assertTrue(errs)
                self.assertTrue(all(e.startswith("$.projectInfo.cards[0].context") for e in errs), errs)

    def test_artifacts_use_the_card_artifact_rules(self):
        ref = {"dashboardId": "acme/project-info", "name": "runbook", "revision": "a" * 64, "title": "Runbook"}
        self.assertEqual(self.errors(info(info_card(artifacts=[ref] * 8))), [])
        self.assertEqual(self.errors(info(info_card(artifacts=[ref] * 9))),
                         ["$.projectInfo.cards[0].artifacts: at most 8 artifacts"])

    def test_secret_looking_strings_name_path_and_pattern_never_the_value(self):
        spots = [info(info_card(summary=SECRET)),
                 info(info_card(commands=[{"label": "x", "command": f"psql --{SECRET}"}])),
                 info(self.no_context(verified={"at": "2026-10-20T14:02:00+02:00", "scope": "s", "of": [SECRET],
                                                "context": {}})),
                 info(handover=f"Use {SECRET}"),
                 info(self.no_verified({"account": SECRET})),
                 info(info_card(**{SECRET: "x"}))]
        paths = ["$.projectInfo.cards[0].summary", "$.projectInfo.cards[0].commands[0].command",
                 "$.projectInfo.cards[0].verified.of[0]", "$.projectInfo.handover",
                 "$.projectInfo.cards[0].context.account", "$.projectInfo.cards[0][?] (key)"]
        for doc, path in zip(spots, paths):
            with self.subTest(path=path):
                errs = self.errors(doc)
                hits = [e for e in errs if "looks like a secret" in e]
                self.assertEqual(len(hits), 1, errs)
                self.assertTrue(hits[0].startswith(path + ":"), hits)
                self.assertIn("credential assignment", hits[0])
                self.assertNotIn("synthetic-not-real", "\n".join(errs))
        token = "ghp_" + "A" * 30
        errs = self.errors(info(info_card(details=f"{token} and {SECRET}")))
        self.assertIn("GitHub token", errs[0])
        self.assertIn("credential assignment", errs[0])
        self.assertNotIn(token, errs[0])

    def test_placeholders_pass(self):
        for text in ("curl -H 'Authorization: Bearer $TOKEN' https://api.example.invalid/health",
                     "psql --password=<password> -h db.example.invalid", "token: <TOKEN>",
                     "Set $DB_PASSWORD from the operator's secret store", "export API_KEY=<api-key>"):
            with self.subTest(text=text):
                self.assertEqual(self.errors(info(self.without_verified(command=text))), [])
        self.assertEqual(self.errors(info(self.without_verified(command="psql --password=<db-password>"))), [])
        self.assertTrue(self.errors(info(self.without_verified(command="psql --password=hunter2"))))
        # The shared patterns read key=$NAME as an assignment; that form is refused.
        self.assertTrue(self.errors(info(self.without_verified(command="psql --password=$DB_PASSWORD"))))

    def no_verified(self, context):
        card = info_card(context=context)
        del card["verified"]
        return card

    def no_context(self, **kw):
        card = info_card(**kw)
        del card["context"]
        return card

    def without_verified(self, command):
        card = info_card(commands=[{"label": "x", "command": command}])
        del card["verified"]
        return card

    def test_lone_surrogates_refused_anywhere(self):
        for doc, path in ((info(info_card(summary="bad \ud800")), "$.projectInfo.cards[0].summary"),
                          (info(handover="\udfff"), "$.projectInfo.handover")):
            self.assertIn(f"{path}: must be valid Unicode", self.errors(doc))

    def test_deep_nesting_in_unknown_keys_does_not_recurse(self):
        nested = []
        for _ in range(5000):
            nested = [nested]
        errs = self.errors(info(info_card(extra=nested)))
        self.assertEqual(len(errs), 1)

    def test_url_embedded_credentials(self):
        # Synthetic regression set for the contract's url-embedded-credential rule.
        accepted = ("https://alice:<token>@git.example", "ssh://alice@git.example",
                    "postgres://$DB_USER:$DB_PASSWORD@db", "postgres://${DB_USER}:${DB_PASSWORD}@db",
                    "https://registry.example:8080/@scope/pkg", "https://alice:@git.example",
                    "ssh deploy@build-01", "git clone git@git.example.invalid:acme/shop.git",
                    "https://registry.example:8080?ref=@x", "HTTPS://alice:<token>@git.example",
                    # Documented boundary: no URL authority, or digits then "/" read as a port.
                    "alice:secret@host", "https://alice:123/x@host")
        refused = ("https://alice:s3cret@git.example", "https://alice:ab/cd+ef@git.example", "mysql://root:123456@db",
                   "https://alice:pa#ss@git.example", "https://:s3cret@git.example",
                   "HTTPS://alice:s3cret@git.example", "https://alice:s3cret:<x>@git.example",
                   "psql postgres://app:hunter2@db.example.invalid/shop")
        for text in accepted:
            with self.subTest(accepted=text):
                self.assertFalse(v.url_credential(text))
                self.assertEqual(self.errors(info(self.without_verified(command=text))), [])
        for text in refused:
            with self.subTest(refused=text):
                self.assertTrue(v.url_credential(text))
                errs = self.errors(info(self.no_verified({"connection": text})))
                self.assertEqual(len(errs), 1, errs)
                self.assertTrue(errs[0].startswith("$.projectInfo.cards[0].context.connection: looks like a secret"))
                self.assertIn("url-embedded-credential", errs[0])
                self.assertNotIn(text, errs[0])
        self.assertFalse(v.url_credential("a" * 20000 + "://" * 2000))

    def test_url_credential_scan_is_bounded(self):
        # Every "a" is a scheme start and no "@" follows: the unbounded password class made this
        # quadratic (900 KB took minutes), and the service re-runs the scan on every poll.
        for text, hit in (("a://:" * 20000, False), ("a://b:" * 20000, False),
                          ("a" * 20000 + "://" * 2000, False), ("a://:" * 20000 + "@", True)):
            with self.subTest(text=text[:12]):
                started = time.perf_counter()
                found = v.url_credential(text)
                self.assertLess(time.perf_counter() - started, 1.0)  # bounded scan takes ~0.1 s
                self.assertEqual(found, hit)
        # The bound is on each part, not on the whole URL.
        self.assertTrue(v.url_credential("https://alice:" + "s" * v.USERINFO_PART + "@host"))
        self.assertFalse(v.url_credential("https://alice:" + "s" * (v.USERINFO_PART + 1) + "@host"))
        # A string above every field limit is refused before any pattern runs.
        long = "x" * (v.SCAN_LIMIT + 1)
        errs = self.errors(info(info_card(details=long + " password=hunter2-synthetic")))
        self.assertEqual(errs, [f"$.projectInfo.cards[0].details: must be a trimmed string of at most "
                                f"{v.SCAN_LIMIT} characters"])
        # A string no field limit names (an unknown key) is refused with the scan limit.
        errs = v.check_project_info({"cards": [info_card()], long: "x"})
        self.assertEqual(len(errs), 2, errs)
        self.assertTrue(any(e.endswith(f"at most {v.SCAN_LIMIT} characters") for e in errs), errs)
        errs = self.errors(info(info_card(links=[{"label": "L", "url": "https://h.example/" + long}])))
        self.assertTrue(any(f".url: required, at most {v.LINK_URL} characters" in e for e in errs), errs)
        self.assertFalse(any("looks like a secret" in e for e in errs))

    def test_warnings_report_uncovered_verification_and_projectinfo_is_known(self):
        card = info_card(commands=[{"label": "State", "command": "systemctl --user status demo.service"},
                                   {"label": "New", "command": "curl -sS http://127.0.0.1:8080/healthz"}])
        card["verified"]["of"] = ["systemctl --user status demo.service", "old-command --flag"]
        doc = info(card)
        self.assertEqual(v.validate(doc), [])
        warnings = v.warnings(doc)
        # The untried second command is shown by coverage, not warned about.
        self.assertEqual(len(warnings), 1, warnings)
        self.assertTrue(warnings[0].startswith("$.projectInfo.cards[0].verified.of[1]: verification refers to "
                                               "a string no longer in this card"))
        moved = info_card(context={"host": "build-02", "account": "deploy"})
        warnings = v.warnings(info(moved))
        self.assertEqual(len(warnings), 1, warnings)
        self.assertTrue(warnings[0].startswith("$.projectInfo.cards[0].verified.context: verification was "
                                               "recorded for a different context"))
        self.assertEqual(v.warnings(info()), [])
        self.assertFalse([w for w in v.warnings(info()) if "Other data" in w])

    def test_secret_labels_follow_the_shared_pattern_list(self):
        self.assertEqual(len(v.SECRET_PATTERN_LABELS), len(redaction.PATTERNS))


if __name__ == "__main__":
    unittest.main()
