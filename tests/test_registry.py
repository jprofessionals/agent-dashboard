import hashlib
import json
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

from agent_dashboard import registry


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "registry.d")
        self.work = os.path.join(self.tmp.name, "work")
        os.makedirs(self.work)

    def tearDown(self):
        self.tmp.cleanup()

    def folder(self, name):
        path = os.path.join(self.work, name)
        os.makedirs(path, exist_ok=True)
        return path

    def test_create_then_get(self):
        entry, how = registry.register(self.root, "proj/main", "Main", self.folder("a"))
        self.assertEqual(how, "created")
        self.assertEqual(registry.get(self.root, "proj/main"), entry)
        self.assertEqual(entry["dir"], os.path.realpath(self.folder("a")))
        self.assertTrue(os.path.exists(os.path.join(self.root, "proj", "main.json")))

    def test_same_dir_again_updates_only_title(self):
        first, _ = registry.register(self.root, "proj/main", "Old", self.folder("a"))
        second, how = registry.register(self.root, "proj/main", "New", self.folder("a"))
        self.assertEqual(how, "updated")
        self.assertEqual(second["title"], "New")
        self.assertEqual(second["registered"], first["registered"])
        self.assertEqual(registry.get(self.root, "proj/main")["title"], "New")

    def test_metadata_partial_updates_preserve_registration_and_other_fields(self):
        folder = self.folder("a")
        first, _ = registry.register(self.root, "proj/main", "Main", folder,
                                     agent_role="  Product Owner  ", goal="  Build café 🚀  ")
        self.assertEqual((first["agentRole"], first["goal"]), ("Product Owner", "Build café 🚀"))
        role, _ = registry.register(self.root, "proj/main", "New", folder, agent_role="Reviewer")
        self.assertEqual(role["goal"], first["goal"])
        goal, _ = registry.register(self.root, "proj/main", "New", folder, goal="Review the result")
        self.assertEqual(goal["agentRole"], "Reviewer")
        self.assertEqual(goal["registered"], first["registered"])
        unchanged, _ = registry.register(self.root, "proj/main", "Latest", folder)
        self.assertEqual((unchanged["agentRole"], unchanged["goal"]), ("Reviewer", "Review the result"))
        self.assertEqual(registry.get(self.root, "proj/main"), unchanged)

    def test_metadata_limits_count_unicode_characters(self):
        entry, _ = registry.register(self.root, "proj/main", "Main", self.folder("a"),
                                     agent_role="🚀" * 80, goal="é" * 2000)
        self.assertEqual(registry.get(self.root, "proj/main"), entry)

    def test_invalid_metadata_creates_no_entry_or_registry_folder(self):
        for key, value in (("agent_role", ""), ("goal", " \n\t"), ("agent_role", "x" * 81),
                           ("goal", "x" * 2001), ("agent_role", "\ud800"), ("goal", 12)):
            with self.subTest(key=key, value=repr(value)):
                with self.assertRaises(registry.RegistryError):
                    registry.register(self.root, "proj/main", "Main", self.folder("a"), **{key: value})
                self.assertFalse(os.path.exists(self.root))

    def test_invalid_update_and_directory_collision_preserve_metadata(self):
        folder = self.folder("a")
        first, _ = registry.register(self.root, "proj/main", "Main", folder,
                                     agent_role="Owner", goal="Build")
        for other_folder, goal in ((folder, " "), (self.folder("b"), "Replace")):
            with self.assertRaises(registry.RegistryError):
                registry.register(self.root, "proj/main", "Changed", other_folder, goal=goal)
            self.assertEqual(registry.get(self.root, "proj/main"), first)

    def test_legacy_metadata_remains_optional_and_can_be_added_independently(self):
        first, _ = registry.register(self.root, "proj/main", "Main", self.folder("a"))
        self.assertNotIn("agentRole", first)
        self.assertNotIn("goal", first)
        updated, _ = registry.register(self.root, "proj/main", "New", self.folder("a"), goal="Build")
        self.assertNotIn("agentRole", updated)
        self.assertEqual(updated["goal"], "Build")
        self.assertEqual(updated["registered"], first["registered"])

    def test_malformed_stored_metadata_reported(self):
        self.folder("a")
        os.makedirs(os.path.join(self.root, "proj"))
        for value in (None, 12, "", " padded ", "x" * 81, "\ud800"):
            with self.subTest(value=repr(value)):
                with open(registry.entry_path(self.root, "proj/main"), "w") as f:
                    json.dump({"id": "proj/main", "title": "Main", "dir": self.folder("a"),
                               "agentRole": value}, f)
                found, problems = registry.entries(self.root)
                self.assertEqual(found, [])
                self.assertEqual(len(problems), 1)

    def test_other_dir_refused(self):
        registry.register(self.root, "proj/main", "A", self.folder("a"))
        with self.assertRaises(registry.RegistryError) as cm:
            registry.register(self.root, "proj/main", "B", self.folder("b"))
        self.assertIn("already registered", str(cm.exception))

    def test_renamed_checkout_reregistration_stores_canonical_path(self):
        # #4: the checkout is renamed and its old path becomes a symlink to the new one.
        old_repo = self.folder("checkout-old")
        new_repo = os.path.join(self.work, "checkout-new")
        data = os.path.join(old_repo, ".dashboard", "x")
        first, _ = registry.register(self.root, "proj/x", "Old", data, agent_role="Owner", goal="Build")
        files = {"status.json": b'{"needsYou": []}\n', "replies.jsonl": b'{"rid": "r-0001"}\n',
                 "acks.jsonl": b'{"rid": "r-0001", "state": "seen"}\n',
                 os.path.join("artifacts", "plan", "1", "plan.md"): b"# Plan\n"}
        for name, body in files.items():
            os.makedirs(os.path.dirname(os.path.join(data, name)), exist_ok=True)
            with open(os.path.join(data, name), "wb") as f:
                f.write(body)

        os.rename(old_repo, new_repo)
        os.symlink(new_repo, old_repo)
        new_data = os.path.join(new_repo, ".dashboard", "x")
        second, how = registry.register(self.root, "proj/x", "New", new_data, goal="Ship")
        self.assertEqual(how, "updated")
        self.assertEqual(second["dir"], os.path.realpath(new_data))
        self.assertEqual((second["id"], second["registered"]), (first["id"], first["registered"]))
        self.assertEqual((second["title"], second["agentRole"], second["goal"]), ("New", "Owner", "Ship"))
        self.assertEqual(registry.get(self.root, "proj/x"), second)

        os.unlink(old_repo)
        found, problems = registry.entries(self.root)
        self.assertEqual(problems, [])
        self.assertEqual(registry.visible(found), [second])
        for name, body in files.items():
            with open(os.path.join(second["dir"], name), "rb") as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), hashlib.sha256(body).hexdigest())

        with self.assertRaises(registry.RegistryError) as cm:
            registry.register(self.root, "proj/x", "Other", self.folder("elsewhere"), goal="Replace")
        self.assertIn("already registered", str(cm.exception))
        self.assertEqual(registry.get(self.root, "proj/x"), second)

    def test_racing_new_registrations_exactly_one_wins(self):
        barrier = threading.Barrier(8)
        results = []

        def go(i):
            folder = self.folder(f"w{i}")
            barrier.wait()
            try:
                results.append(registry.register(self.root, "proj/race", f"t{i}", folder)[1])
            except registry.RegistryError:
                results.append("refused")

        threads = [threading.Thread(target=go, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count("created"), 1)
        self.assertEqual(results.count("refused"), 7)
        self.assertEqual(os.listdir(os.path.join(self.root, "proj")), ["race.json"])

    def test_look_alike_ids_stay_apart(self):
        registry.register(self.root, "a__b/c", "one", self.folder("one"))
        registry.register(self.root, "a/b__c", "two", self.folder("two"))
        found, problems = registry.entries(self.root)
        self.assertEqual(sorted(e["id"] for e in found), ["a/b__c", "a__b/c"])
        self.assertEqual(problems, [])

    def test_bad_ids_refused(self):
        bad_ids = ("proj", "proj/main/x", "Proj/main", "../x", "p/.hidden", "p/main\n", "p/" + "x" * 41, "", None)
        for bad in bad_ids:
            with self.subTest(bad=bad), self.assertRaises(registry.RegistryError):
                registry.parse_id(bad)

    def test_archive(self):
        registry.register(self.root, "proj/main", "A", self.folder("a"))
        self.assertTrue(registry.archive(self.root, "proj/main"))
        self.assertIsNone(registry.get(self.root, "proj/main"))
        self.assertFalse(registry.archive(self.root, "proj/main"))
        self.assertTrue(os.path.isdir(self.folder("a")))

    def test_missing_dir_hidden_not_deleted(self):
        # Review Focus 5.
        registry.register(self.root, "proj/gone", "G", self.folder("gone"))
        registry.register(self.root, "proj/here", "H", self.folder("here"))
        os.rmdir(os.path.join(self.work, "gone"))
        found, _ = registry.entries(self.root)
        self.assertEqual(len(found), 2)
        self.assertEqual([e["id"] for e in registry.visible(found)], ["proj/here"])

    def test_broken_entry_reported_not_fatal(self):
        registry.register(self.root, "proj/ok", "ok", self.folder("ok"))
        with open(os.path.join(self.root, "proj", "bad.json"), "w") as f:
            f.write("{not json")
        found, problems = registry.entries(self.root)
        self.assertEqual([e["id"] for e in found], ["proj/ok"])
        self.assertEqual(len(problems), 1)
        self.assertIn("bad.json", problems[0])

    def test_unreadable_entry_reported_not_fatal(self):
        registry.register(self.root, "proj/ok", "ok", self.folder("ok"))
        os.makedirs(os.path.join(self.root, "proj", "x.json"))
        found, problems = registry.entries(self.root)
        self.assertEqual([e["id"] for e in found], ["proj/ok"])
        self.assertEqual(len(problems), 1)
        self.assertIn("x.json", problems[0])

    def test_empty_root(self):
        self.assertEqual(registry.entries(self.root), ([], []))


class RelocateTest(unittest.TestCase):
    """relocate (#5): only dir changes, only while the registered folder is missing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # realpath: on macOS the temp dir itself sits behind a symlink (/tmp, /var).
        self.base = os.path.realpath(self.tmp.name)
        self.root = os.path.join(self.base, "state", "agent-dashboard", "registry.d")
        self.work = os.path.join(self.base, "work")
        os.makedirs(self.work)

    def tearDown(self):
        self.tmp.cleanup()

    def folder(self, *parts):
        path = os.path.join(self.work, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def hidden(self, dash_id="proj/main", **metadata):
        """Register a folder under a checkout, then delete the checkout. Returns (entry, old dir)."""
        old = self.folder("checkout", ".dashboard", "main")
        entry, _ = registry.register(self.root, dash_id, "Main", old, **metadata)
        shutil.rmtree(os.path.join(self.work, "checkout"))
        return entry, old

    def raw(self, dash_id):
        with open(registry.entry_path(self.root, dash_id), "rb") as f:
            return f.read()

    def test_changes_only_dir_and_keeps_legacy_and_unknown_fields(self):
        entry, _ = self.hidden()  # legacy: no agentRole, no goal
        path = registry.entry_path(self.root, "proj/main")
        with_future = dict(entry, future={"keep": [1, 2]}, note="unknown to this version")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(with_future, f)
        target = self.folder("elsewhere", "main")
        result = registry.relocate(self.root, "proj/main", target)
        self.assertEqual(result, dict(with_future, dir=target))
        self.assertEqual(registry.get(self.root, "proj/main"), result)
        self.assertNotIn("agentRole", result)
        self.assertNotIn("goal", result)
        self.assertEqual(result["registered"], entry["registered"])

    def test_keeps_role_goal_title_and_registration_time(self):
        entry, _ = self.hidden(agent_role="Owner", goal="Build it")
        target = self.folder("moved")
        result = registry.relocate(self.root, "proj/main", target)
        self.assertEqual(result, dict(entry, dir=target))
        found, problems = registry.entries(self.root)
        self.assertEqual((problems, [e["id"] for e in registry.visible(found)]), ([], ["proj/main"]))

    def test_refuses_while_old_folder_exists(self):
        old = self.folder("checkout", ".dashboard", "main")
        entry, _ = registry.register(self.root, "proj/main", "Main", old)
        before = self.raw("proj/main")
        target = self.folder("moved")
        with self.assertRaises(registry.RegistryError) as cm:
            registry.relocate(self.root, "proj/main", target)
        self.assertIn("still exists", str(cm.exception))
        self.assertEqual(self.raw("proj/main"), before)

    def test_refuses_file_or_dangling_symlink_at_old_path(self):
        _, old = self.hidden()
        os.makedirs(os.path.dirname(old))
        target = self.folder("moved")
        before = self.raw("proj/main")
        with open(old, "w") as f:
            f.write("not a folder")
        with self.assertRaises(registry.RegistryError) as cm:
            registry.relocate(self.root, "proj/main", target)
        self.assertIn("still exists", str(cm.exception))
        os.unlink(old)
        os.symlink(os.path.join(self.work, "nowhere"), old)  # dangling: stat says gone, lstat does not
        with self.assertRaises(registry.RegistryError) as cm:
            registry.relocate(self.root, "proj/main", target)
        self.assertIn("still exists", str(cm.exception))
        self.assertEqual(self.raw("proj/main"), before)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores directory permissions")
    def test_refuses_when_old_path_cannot_be_checked(self):
        _, old = self.hidden()
        parent = os.path.dirname(old)
        os.makedirs(parent)
        os.chmod(parent, 0)
        before = self.raw("proj/main")
        try:
            with self.assertRaises(registry.RegistryError) as cm:
                registry.relocate(self.root, "proj/main", self.folder("moved"))
        finally:
            os.chmod(parent, 0o700)
        self.assertIn("cannot tell whether", str(cm.exception))
        self.assertIn("nothing changed", str(cm.exception))
        self.assertEqual(self.raw("proj/main"), before)

    def test_refuses_symlink_in_target_path_and_names_the_canonical_one(self):
        self.hidden()
        real = self.folder("real", "main")
        link = os.path.join(self.work, "link")
        os.symlink(os.path.join(self.work, "real"), link)
        before = self.raw("proj/main")
        with self.assertRaises(registry.RegistryError) as cm:
            registry.relocate(self.root, "proj/main", os.path.join(link, "main"))
        self.assertIn("symlink", str(cm.exception))
        self.assertIn(real, str(cm.exception))
        self.assertEqual(self.raw("proj/main"), before)

    def test_refuses_target_that_is_not_a_directory_or_inside_the_registry(self):
        self.hidden()
        before = self.raw("proj/main")
        with self.assertRaises(registry.RegistryError) as cm:
            registry.relocate(self.root, "proj/main", os.path.join(self.work, "absent"))
        self.assertIn("not a directory", str(cm.exception))
        inside = os.path.join(self.root, "proj", "data")
        os.makedirs(inside)
        with self.assertRaises(registry.RegistryError) as cm:
            registry.relocate(self.root, "proj/main", inside)
        self.assertIn("inside the registry", str(cm.exception))
        self.assertEqual(self.raw("proj/main"), before)

    def test_allows_project_info_folder_beside_the_registry(self):
        # cmd_register keeps <project>/project-info under dirname(root)/projects, not under registry.d.
        entry, _ = self.hidden("proj/project-info")
        target = os.path.join(os.path.dirname(self.root), "projects", "proj", "project-info")
        os.makedirs(target)
        self.assertEqual(registry.relocate(self.root, "proj/project-info", target), dict(entry, dir=target))

    def test_refuses_target_registered_to_another_dashboard(self):
        self.hidden()
        target = self.folder("shared")
        registry.register(self.root, "proj/other", "Other", target)
        before = self.raw("proj/main")
        with self.assertRaises(registry.RegistryError) as cm:
            registry.relocate(self.root, "proj/main", target)
        self.assertIn("already registered for proj/other", str(cm.exception))
        # The other entry may name the same folder through an alias: still the same folder.
        alias = os.path.join(self.work, "alias")
        os.symlink(target, alias)
        other = dict(registry.get(self.root, "proj/other"), dir=alias)
        with open(registry.entry_path(self.root, "proj/other"), "w", encoding="utf-8") as f:
            json.dump(other, f)
        with self.assertRaises(registry.RegistryError) as cm:
            registry.relocate(self.root, "proj/main", target)
        self.assertIn("already registered for proj/other", str(cm.exception))
        self.assertEqual(self.raw("proj/main"), before)

    def test_refuses_unknown_and_corrupt_entries(self):
        with self.assertRaises(registry.RegistryError) as cm:
            registry.relocate(self.root, "proj/none", self.folder("moved"))
        self.assertIn("not registered", str(cm.exception))
        self.hidden()
        with self.assertRaises(registry.RegistryError) as cm:
            registry.relocate(self.root, "proj/none", self.folder("moved"))
        self.assertIn("not registered", str(cm.exception))
        path = registry.entry_path(self.root, "proj/main")
        with open(path, "w") as f:
            f.write("{not json")
        with self.assertRaises(registry.RegistryError):
            registry.relocate(self.root, "proj/main", self.folder("moved"))
        with open(path) as f:
            self.assertEqual(f.read(), "{not json")

    def test_refuses_while_any_project_has_an_unreadable_entry(self):
        self.hidden()
        broken = os.path.join(self.root, "zzz", "bad.json")
        os.makedirs(os.path.dirname(broken))
        with open(broken, "w") as f:
            f.write("{")
        before = self.raw("proj/main")
        with self.assertRaises(registry.RegistryError) as cm:
            registry.relocate(self.root, "proj/main", self.folder("moved"))
        self.assertIn("repair them first", str(cm.exception))
        self.assertIn(broken, str(cm.exception))
        self.assertEqual(self.raw("proj/main"), before)

    def test_archived_interview_folder_stays_byte_identical(self):
        self.hidden()
        target = self.folder("retained")
        files = {"status.json": b'{"discussion": {"kind": "grill-me", "protocol": 1}, "needsYou": []}\n',
                 "replies.jsonl": b'{"rid": "r-0001", "id": "Q1", "v": 1, "option": "Yes"}\n',
                 "acks.jsonl": b'{"rid": "r-0001", "state": "acted"}\n',
                 "discussion-archive.json": (b'{"lifecycle": "archived", "outcome": "completed", "at": "2026-10-21T12:56:36+02:00", '
                                             b'"author": null, "note": "done", "pending": [], "unresolved": []}'),
                 "inbox.json": b'{"checkedAt": "2026-10-21T12:56:36+02:00", "via": "pending"}',
                 os.path.join("question-history", "Q1--1.json"): b'{"id": "Q1", "v": 1}\n',
                 os.path.join("artifacts", "plan", "a" * 64, "plan.md"): b"# Plan\n"}
        for name, body in files.items():
            os.makedirs(os.path.dirname(os.path.join(target, name)), exist_ok=True)
            with open(os.path.join(target, name), "wb") as f:
                f.write(body)

        def snapshot():
            seen = {}
            for dirpath, dirs, names in os.walk(target):
                for n in dirs:
                    seen[os.path.relpath(os.path.join(dirpath, n), target) + os.sep] = "dir"
                for n in names:
                    full = os.path.join(dirpath, n)
                    with open(full, "rb") as f:
                        seen[os.path.relpath(full, target)] = (hashlib.sha256(f.read()).hexdigest(),
                                                               os.stat(full).st_mtime_ns)
            return seen

        before = snapshot()
        self.assertEqual(registry.relocate(self.root, "proj/main", target)["dir"], target)
        self.assertEqual(snapshot(), before)
        self.assertEqual(sorted(os.listdir(target)), sorted({n.split(os.sep)[0] for n in files}))

    def _race(self, target, attr, call, racer):
        """Run `call` with a hook on `target.attr`; the hook's first call starts `racer` in a thread.

        The hook sits inside the lock the operation holds, so the racer meets a
        held lock. The racer signals `entered` right before its own call, so the
        test knows it is contending; then it must still be alive after a short
        join, and it must finish after the hooked write, never before.
        """
        real = getattr(target, attr)
        entered, order = threading.Event(), []

        def run_racer():
            entered.set()
            racer()
            order.append("racer")

        thread = threading.Thread(target=run_racer)
        state = {"fired": False, "blocked": None}

        def hooked(*args, **kwargs):
            result = real(*args, **kwargs)
            if not state["fired"]:
                state["fired"] = True
                thread.start()
                self.assertTrue(entered.wait(5))
                thread.join(0.3)
                state["blocked"] = thread.is_alive()
                order.append("hooked")
            return result

        with mock.patch.object(target, attr, hooked):
            result = call()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(state["blocked"], "the racer ran while the lock was held")
        self.assertEqual(order, ["hooked", "racer"])
        return result

    def test_archive_waits_for_relocate_and_the_entry_is_not_revived(self):
        # The racer starts right after relocate's read, before its write.
        self.hidden()
        target = self.folder("moved")
        outcome = {}

        def racer():
            outcome["archived"] = registry.archive(self.root, "proj/main")

        result = self._race(registry, "get", lambda: registry.relocate(self.root, "proj/main", target), racer)
        self.assertEqual(result["dir"], target)
        self.assertTrue(outcome["archived"])
        self.assertIsNone(registry.get(self.root, "proj/main"))
        self.assertFalse(os.path.exists(registry.entry_path(self.root, "proj/main")))

    def test_register_update_waits_for_relocate_and_is_refused_for_the_old_path(self):
        entry, old = self.hidden()
        target = self.folder("moved")
        outcome = {}

        def racer():
            try:
                outcome["result"] = registry.register(self.root, "proj/main", "Renamed", old)
            except registry.RegistryError as e:
                outcome["error"] = str(e)

        result = self._race(registry.store, "write_atomic",
                            lambda: registry.relocate(self.root, "proj/main", target), racer)
        # register saw the relocated entry: the old path is another folder now, so it is refused.
        self.assertIn("already registered for " + target, outcome["error"])
        self.assertEqual(registry.get(self.root, "proj/main"), dict(entry, dir=target))
        self.assertEqual(result["title"], "Main")
        self.assertFalse(os.path.exists(old))

    def test_relocate_waits_for_register_update_and_keeps_its_title(self):
        # The opposite order: register holds the lock, relocate waits, and both changes land.
        entry, old = self.hidden()
        target = self.folder("moved")
        outcome = {}

        def racer():
            outcome["entry"] = registry.relocate(self.root, "proj/main", target)

        result = self._race(registry.store, "write_atomic",
                            lambda: registry.register(self.root, "proj/main", "Renamed", old), racer)
        self.assertEqual(result[1], "updated")
        self.assertEqual(outcome["entry"], dict(entry, title="Renamed", dir=target))
        self.assertEqual(registry.get(self.root, "proj/main"), outcome["entry"])

    def test_two_projects_cannot_relocate_onto_one_folder_at_once(self):
        self.hidden("p1/x")
        other = self.folder("other-checkout", ".dashboard", "y")
        registry.register(self.root, "p2/y", "Y", other)
        shutil.rmtree(os.path.join(self.work, "other-checkout"))
        target = self.folder("shared")
        outcome = {}

        def racer():
            try:
                outcome["entry"] = registry.relocate(self.root, "p2/y", target)
            except registry.RegistryError as e:
                outcome["error"] = str(e)

        result = self._race(registry.store, "write_atomic",
                            lambda: registry.relocate(self.root, "p1/x", target), racer)
        self.assertEqual(result["dir"], target)
        self.assertIn("already registered for p1/x", outcome["error"])
        self.assertNotEqual(registry.get(self.root, "p2/y")["dir"], target)

    def test_archive_without_project_folder_is_not_registered(self):
        self.assertFalse(registry.archive(self.root, "none/here"))
        self.assertFalse(os.path.exists(self.root))


if __name__ == "__main__":
    unittest.main()
