import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from agent_dashboard import __version__, access, cli, config, delivery, registry, store

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CARD = {"id": "R1", "ask": "Ship?"}


class CliTest(unittest.TestCase):
    def test_serve_port_override_warns_about_link_port(self):
        from agent_dashboard import server
        cfg = cli.config.load()
        with mock.patch.object(cli.config, "load", return_value=cfg), \
                mock.patch.object(server, "make_server") as make:
            make.return_value.server_address = ("127.0.0.1", 9876)
            code, _, err = self.run_cli("serve", "--port", "9876")
        self.assertEqual(code, 0, err)
        self.assertIn(f"CLI links use port {cfg['server']['port']}", err)
        self.assertIn(cli.config.config_path(), err)

    def test_serve_warns_about_capped_project_grants_before_serving(self):
        from agent_dashboard import server
        path = cli.config.config_path()
        os.makedirs(os.path.dirname(path))
        for name in ("main", "po"):
            code, _, err = self.run_cli("register", "--id", f"proj/{name}", "--title", name, "--dir",
                                        os.path.join(self.tmp.name, name), "--role", "orchestrator", "--goal", "Build")
            self.assertEqual(code, 0, err)
        rules = ('[projects.proj]\nowning_user = "owner"\n[access.users.owner]\ndefault = "write"\n'
                 '[access.users.colleague]\nprojects = { proj = "write" }\ndashboards = { "proj/po" = "write" }\n')
        expected = '''\
access: colleague no longer writes to proj dashboards through a project or default
grant; only listed dashboards are writable. To keep write, add:
  [access.users.colleague.dashboards]
  "proj/main" = "write"
  (Home Manager: services.agent-dashboard.settings.access.users.colleague.dashboards."proj/main" = "write";)
'''
        for multiuser, warning in (("true", expected), ("false", "")):
            with self.subTest(multiuser=multiuser):
                with open(path, "w") as f:
                    f.write(f"[access]\nmultiuser = {multiuser}\n" + rules)
                with mock.patch.object(server, "make_server") as make:
                    make.return_value.server_address = ("127.0.0.1", 9876)
                    make.return_value.serve_forever.side_effect = lambda: print("serving", file=sys.stderr)
                    code, _, err = self.run_cli("serve")
                self.assertEqual(code, 0, err)
                self.assertEqual(err, warning + "agent-dashboard: serving http://127.0.0.1:9876/\nserving\n")
                self.assertEqual(make.call_args.args[3]["access"]["users"]["colleague"]["projects"], {"proj": "write"})

    def test_conflict_publication_rejects_bad_log_references_without_writes(self):
        self.register()
        store.write_status(self.dir, {"title": "Original"})
        with open(os.path.join(self.dir, store.STATUS), "rb") as f:
            original = f.read()
        self.reply("r-0001", id="NOTE", v=0, author="collaborator")
        self.reply("r-0002", author="owner")
        card = {"id": "C1", "ask": "Deploy?", "type": "ruling",
                "conflict": {"replyIds": ["r-0001", "r-0003"]}}
        path = self.write("new.json", {"needsYou": [card]})
        replies = store.read_replies(self.dir)
        self.assertEqual(self.run_cli("validate", path)[0], 0)  # Structural only.
        self.assertEqual(self.run_cli("status", "--id", "proj/main", path)[0], 2)
        with open(os.path.join(self.dir, store.STATUS), "rb") as f:
            self.assertEqual(f.read(), original)
        self.assertEqual(store.read_replies(self.dir), replies)
        card["conflict"]["replyIds"] = ["r-0001", "r-0002"]
        path = self.write("new.json", {"needsYou": [card]})
        self.assertEqual(self.run_cli("status", "--id", "proj/main", path)[0], 0)
        store.append_reply(self.dir, replies[0])
        published = store.read_status(self.dir)
        self.assertEqual(self.run_cli("status", "--id", "proj/main", path)[0], 2)
        self.assertEqual(store.read_status(self.dir), published)
        with open(os.path.join(self.dir, store.REPLIES), "a") as f:
            f.write("bad JSON\n")
        self.assertEqual(self.run_cli("status", "--id", "proj/main", path)[0], 2)
        self.assertEqual(store.read_status(self.dir), published)

    def test_attribution_conflict_fields_and_masking_in_pending_wait_watch(self):
        self.register()
        self.reply("r-0001", id="NOTE", v=0)
        self.reply("r-0002", author=None)
        self.reply("r-0003", id="C1", author="owner")
        store.write_status(self.dir, {"needsYou": [{"id": "C1", "ask": "Deploy?", "type": "ruling",
                                                   "conflict": {"replyIds": ["r-0001", "r-0002"]}}]})
        cfg = cli.config.load()
        cfg.update(projects={"proj": {"owning_user": "owner"}}, access={"multiuser": True})
        with mock.patch.object(cli.config, "load", return_value=cfg):
            view = cli._view({"dir": self.dir, "id": "proj/main"})
            self.assertEqual(view["cards"]["C1"]["conflict"]["ownerReplyIds"], ["r-0003"])
            for command, flags in (("pending", ()), ("wait", ("--timeout", "0")), ("watch", ("--max", "0"))):
                code, out, err = self.run_cli(command, "--id", "proj/main", *flags)
                self.assertEqual(code, 0, err)
                rows = [json.loads(line) for line in out.splitlines()]
                self.assertNotIn("author", rows[0])
                self.assertIsNone(rows[1]["author"])
                self.assertEqual(rows[2]["author"], "owner")
                self.assertEqual(rows[2]["conflict"], {"replyIds": ["r-0001", "r-0002"], "owningUser": "owner"})
        raw = {"author": "password=do-not-show", "conflict": {"replyIds": ["r-1"], "owningUser": "password=do-not-show"}}
        for full in (False, True):
            safe = cli._reply_output(raw, full)
            self.assertNotIn("do-not-show", json.dumps(safe))
            self.assertIsInstance(safe["conflict"]["replyIds"], list)
            self.assertTrue(safe["redacted"])
        self.assertEqual(raw["author"], "password=do-not-show")

    def test_pending_records_check_without_ack_and_status_only_warns(self):
        self.register()
        self.reply("r-0001", id="NOTE", v=0, context={"section": "tasks", "id": "T1", "label": "Prepare"})
        path = self.write("status.json", {})
        code, _, err = self.run_cli("status", "--id", "proj/main", path)
        self.assertEqual(code, 0)
        self.assertIn("1 unacknowledged", err)
        self.assertIsNone(store.read_inbox(self.dir))
        code, out, _ = self.run_cli("pending", "--id", "proj/main")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["context"]["id"], "T1")
        self.assertEqual(store.read_inbox(self.dir)["via"], "pending")
        self.assertEqual(store.read_acks(self.dir), [])
        before = store.read_inbox(self.dir)
        self.run_cli("status", "--id", "proj/main", path)
        self.assertEqual(store.read_inbox(self.dir), before)

    def test_failed_read_does_not_claim_inbox_was_checked(self):
        self.register()
        with open(os.path.join(self.dir, store.REPLIES), "w") as f:
            f.write("bad JSON")
        self.assertEqual(self.run_cli("pending", "--id", "proj/main")[0], 1)
        self.assertIsNone(store.read_inbox(self.dir))

    def test_wait_records_check_even_on_timeout_but_never_acknowledges(self):
        self.register()
        self.assertEqual(self.run_cli("wait", "--id", "proj/main", "--timeout", "1s")[0], 3)
        self.assertEqual(store.read_inbox(self.dir)["via"], "wait")
        self.reply("r-0001")
        self.assertEqual(self.run_cli("wait", "--id", "proj/main", "--timeout", "1s")[0], 0)
        self.assertEqual(store.read_acks(self.dir), [])

    def test_context_labels_are_masked_without_mutating_stored_replies(self):
        self.register()
        ref = {"section": "tasks", "id": "T1", "label": "password=not-for-dashboard"}
        self.reply("r-0001", id="NOTE", v=0, context=ref, inReplyTo="r-0000")
        for full in ((), ("--full",)):
            code, out, _ = self.run_cli("pending", "--id", "proj/main", *full)
            self.assertEqual(code, 0)
            self.assertNotIn("not-for-dashboard", out)
            self.assertTrue(json.loads(out)["redacted"])
            self.assertEqual(json.loads(out)["inReplyTo"], "r-0000")
        self.assertEqual(store.read_replies(self.dir)[0]["context"], ref)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = {"XDG_STATE_HOME": os.path.join(self.tmp.name, "state"),
               "XDG_CONFIG_HOME": os.path.join(self.tmp.name, "config")}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.dir = os.path.join(self.tmp.name, "repo", ".dashboard", "main")

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def write(self, name, doc):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w") as f:
            json.dump(doc, f)
        return path

    def register(self):
        code, out, err = self.run_cli("register", "--id", "proj/main", "--title", "Main", "--dir", self.dir,
                                      "--role", "orchestrator", "--goal", "Build the synthetic project")
        self.assertEqual(code, 0, err)
        return out

    def reply(self, rid, text="t", **kw):
        item = {"rid": rid, "id": "R1", "v": 1, "text": text, "at": store.now_iso()}
        item.update(kw)
        store.append_reply(self.dir, item)

    def test_register_list_archive(self):
        out = self.register()
        self.assertTrue(os.path.isdir(self.dir))
        self.assertIn("created proj/main", out)
        self.assertIn("http://127.0.0.1:8765/d/proj/main/", out)
        self.assertIn("updated proj/main", self.register())
        code, out, _ = self.run_cli("list")
        self.assertEqual(out.split("\t")[0], "proj/main")
        self.assertEqual(self.run_cli("archive", "--id", "proj/main")[0], 0)
        self.assertEqual(self.run_cli("archive", "--id", "proj/main")[0], 1)
        self.assertEqual(self.run_cli("register", "--id", "Bad", "--title", "x", "--dir", self.dir)[0], 1)

    def test_new_registration_requires_both_metadata_flags_without_creating_files(self):
        base = ("register", "--id", "proj/main", "--title", "Main", "--dir", self.dir)
        for flags in ((), ("--role", "Owner"), ("--goal", "Build")):
            with self.subTest(flags=flags):
                code, _, err = self.run_cli(*base, *flags)
                self.assertEqual(code, 1)
                self.assertIn("require --role and --goal", err)
                self.assertFalse(os.path.exists(self.dir))
                self.assertFalse(os.path.exists(registry.default_root()))

    def test_register_rejects_invalid_metadata_before_creating_files(self):
        base = ("register", "--id", "proj/main", "--title", "Main", "--dir", self.dir)
        for role, goal in ((" ", "Build"), ("Owner", ""), ("x" * 81, "Build"),
                           ("Owner", "x" * 2001), ("\ud800", "Build"), ("Owner", "\udfff")):
            with self.subTest(role=repr(role), goal=repr(goal)):
                self.assertEqual(self.run_cli(*base, "--role", role, "--goal", goal)[0], 1)
                self.assertFalse(os.path.exists(self.dir))
                self.assertFalse(os.path.exists(registry.default_root()))

    def test_registration_metadata_and_existing_id_partial_updates(self):
        base = ("register", "--id", "proj/main", "--title", "Main", "--dir", self.dir)
        self.assertEqual(self.run_cli(*base, "--role", " Owner ", "--goal", " Build café 🚀 ")[0], 0)
        first = registry.get(registry.default_root(), "proj/main")
        self.assertEqual((first["agentRole"], first["goal"]), ("Owner", "Build café 🚀"))
        self.assertEqual(self.run_cli(*base, "--role", "Reviewer")[0], 0)
        self.assertEqual(self.run_cli(*base, "--goal", "Review")[0], 0)
        self.assertEqual(self.run_cli(*base)[0], 0)
        updated = registry.get(registry.default_root(), "proj/main")
        self.assertEqual((updated["agentRole"], updated["goal"]), ("Reviewer", "Review"))
        self.assertEqual(updated["registered"], first["registered"])

    def test_legacy_registration_warns_and_accepts_missing_metadata(self):
        registry.register(registry.default_root(), "proj/main", "Legacy", self.dir)
        base = ("register", "--id", "proj/main", "--title", "Main", "--dir", self.dir)
        code, _, err = self.run_cli(*base)
        self.assertEqual(code, 0)
        self.assertIn("--role and --goal", err)
        self.assertIn("metadata not specified", self.run_cli("list")[2])
        code, _, err = self.run_cli(*base, "--role", "Owner")
        self.assertEqual(code, 0)
        self.assertIn("--goal", err)
        self.assertNotIn("--role", err)
        code, _, err = self.run_cli(*base, "--goal", "Build")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.run_cli("list")[2], "")

    def test_project_info_registers_outside_every_checkout(self):
        expected = os.path.realpath(os.path.join(self.tmp.name, "state", "agent-dashboard", "projects", "proj",
                                                 "project-info"))
        base = ("register", "--id", "proj/project-info", "--title", "Project information")
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        outputs = []
        # No git lookup at all: a successor may work from any checkout, or none.
        with mock.patch.object(cli, "_git_toplevel", side_effect=AssertionError("git consulted")):
            for i, flags in enumerate((("--role", "orchestrator", "--goal", "Keep the guide current"),
                                       ("--role", "successor"))):
                checkout = os.path.join(self.tmp.name, f"checkout-{i}")
                os.makedirs(checkout)
                os.chdir(checkout)
                code, out, err = self.run_cli(*base, *flags)
                self.assertEqual(code, 0, err)
                outputs.append(out)
        self.assertIn(f"created proj/project-info -> {expected}", outputs[0])
        self.assertIn(f"updated proj/project-info -> {expected}", outputs[1])
        self.assertTrue(os.path.isdir(expected))
        self.assertEqual(registry.get(registry.default_root(), "proj/project-info")["agentRole"], "successor")
        # --dir still wins, and for other names the git default is unchanged.
        own = os.path.join(self.tmp.name, "own-guide")
        code, out, err = self.run_cli("register", "--id", "other/project-info", "--title", "Guide", "--dir", own,
                                      "--role", "r", "--goal", "g")
        self.assertEqual(code, 0, err)
        self.assertIn(f"-> {os.path.realpath(own)}", out)
        with mock.patch.object(cli, "_git_toplevel", return_value=self.tmp.name) as toplevel:
            self.assertEqual(self.run_cli("register", "--id", "proj/main", "--title", "Main",
                                          "--role", "r", "--goal", "g")[0], 0)
        toplevel.assert_called_once_with()
        self.assertEqual(registry.get(registry.default_root(), "proj/main")["dir"],
                         os.path.realpath(os.path.join(self.tmp.name, ".dashboard", "main")))

    def test_project_info_registered_in_a_checkout_before_the_default_points_at_its_folder(self):
        legacy = os.path.join(self.tmp.name, "checkout", ".dashboard", "project-info")
        self.assertEqual(self.run_cli("register", "--id", "proj/project-info", "--title", "Guide", "--dir", legacy,
                                      "--role", "orchestrator", "--goal", "g")[0], 0)
        legacy = os.path.realpath(legacy)
        code, out, err = self.run_cli("register", "--id", "proj/project-info", "--title", "Guide",
                                      "--role", "successor", "--goal", "g")
        self.assertEqual(code, 1)
        self.assertIn("already registered", err)
        self.assertIn(f"--dir {legacy}", err)
        default = os.path.join(os.path.dirname(registry.default_root()), "projects", "proj", "project-info")
        self.assertIn(f"move that folder to {default}", err)
        self.assertEqual(registry.get(registry.default_root(), "proj/project-info")["agentRole"], "orchestrator")
        self.assertFalse(os.path.exists(default))
        # Other names keep the plain registry message, and so does an explicit --dir.
        other = os.path.join(self.tmp.name, "elsewhere")
        _, _, err = self.run_cli("register", "--id", "proj/project-info", "--title", "Guide", "--dir", other,
                                 "--role", "successor", "--goal", "g")
        self.assertIn("already registered", err)
        self.assertNotIn("reserved default", err)
        code, _, err = self.run_cli("register", "--id", "proj/project-info", "--title", "Guide", "--dir", legacy,
                                    "--role", "successor", "--goal", "g")
        self.assertEqual(code, 0, err)
        self.assertEqual(registry.get(registry.default_root(), "proj/project-info")["agentRole"], "successor")
        # A guide already in the default folder keeps the registry's own message for other errors.
        self.assertEqual(self.run_cli("register", "--id", "other/project-info", "--title", "Guide",
                                      "--role", "r", "--goal", "g")[0], 0)
        code, _, err = self.run_cli("register", "--id", "other/project-info", "--title", "Guide",
                                    "--role", "r" * 81, "--goal", "g")
        self.assertEqual(code, 1)
        self.assertNotIn("reserved default", err)
        self.assertIn("agentRole", err)

    def test_project_info_status_publishes_the_example_and_refuses_secrets(self):
        self.assertEqual(self.run_cli("register", "--id", "proj/project-info", "--title", "Project information",
                                      "--role", "orchestrator", "--goal", "Keep the guide current")[0], 0)
        example = os.path.join(REPO, "docs", "examples", "project-info.json")
        code, out, err = self.run_cli("status", "--id", "proj/project-info", example)
        self.assertEqual(code, 0, err)
        self.assertIn("published proj/project-info", out)
        self.assertEqual(err, "")
        folder = registry.get(registry.default_root(), "proj/project-info")["dir"]
        with open(example, encoding="utf-8") as f:
            published = json.load(f)
        self.assertEqual(store.read_status(folder)["projectInfo"], published["projectInfo"])
        before = store.read_status(folder)
        for leak in ("password=synthetic-not-real", "postgres://app:synthetic-not-real@db.example.invalid/shop"):
            with self.subTest(leak=leak):
                doc = json.loads(json.dumps(published))
                doc["projectInfo"]["cards"][0]["facts"][0]["text"] = f"Connect with {leak}"
                code, out, err = self.run_cli("status", "--id", "proj/project-info", self.write("leak.json", doc))
                self.assertEqual(code, 2)
                self.assertIn("$.projectInfo.cards[0].facts[0].text: looks like a secret", err)
                self.assertNotIn("synthetic-not-real", out + err)
                self.assertEqual(store.read_status(folder), before)
        # Verification is the agent's record; republishing never refreshes it, but a changed command
        # or context warns.
        doc = json.loads(json.dumps(published))
        card = next(c for c in doc["projectInfo"]["cards"] if c.get("verified"))
        card["commands"][0]["command"] += " --no-pager"
        card["context"] = dict(card.get("context", {}), host="another-host")
        code, _, err = self.run_cli("status", "--id", "proj/project-info", self.write("changed.json", doc))
        self.assertEqual(code, 0, err)
        self.assertIn("verification was recorded for a different context", err)
        self.assertIn("verification refers to a string no longer in this card", err)
        self.assertEqual(store.read_status(folder)["projectInfo"]["cards"], doc["projectInfo"]["cards"])
        self.assertEqual(self.run_cli("validate", self.write("changed.json", doc))[0], 0)

    def test_register_other_directory_preserves_entry_and_creates_no_folder(self):
        self.register()
        first = registry.get(registry.default_root(), "proj/main")
        other = os.path.join(self.tmp.name, "other")
        code, _, err = self.run_cli("register", "--id", "proj/main", "--title", "Other", "--dir", other,
                                    "--goal", "Replace")
        self.assertEqual(code, 1)
        self.assertIn("already registered", err)
        self.assertFalse(os.path.exists(other))
        self.assertEqual(registry.get(registry.default_root(), "proj/main"), first)

    def test_register_renamed_checkout_then_alias_removed_keeps_data_commands_working(self):
        # #4, with no service running: data commands use files only.
        self.register()
        store.write_status(self.dir, {"needsYou": [CARD]})
        self.reply("r-0001")
        names = ("status.json", "replies.jsonl")
        before = {}
        for n in names:
            with open(os.path.join(self.dir, n), "rb") as f:
                before[n] = f.read()
        old_repo, new_repo = os.path.join(self.tmp.name, "repo"), os.path.join(self.tmp.name, "repo-new")
        os.rename(old_repo, new_repo)
        os.symlink(new_repo, old_repo)
        new_dir = os.path.realpath(os.path.join(new_repo, ".dashboard", "main"))
        code, out, err = self.run_cli("register", "--id", "proj/main", "--title", "Main", "--dir", new_dir)
        self.assertEqual(code, 0, err)
        self.assertIn(f"updated proj/main -> {new_dir}", out)
        os.unlink(old_repo)
        code, out, err = self.run_cli("list")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, f"proj/main\tMain\t{new_dir}\n")
        code, out, err = self.run_cli("pending", "--id", "proj/main", "--full")
        self.assertEqual(code, 0, err)
        self.assertEqual([json.loads(line)["rid"] for line in out.splitlines()], ["r-0001"])
        for n in names:
            with open(os.path.join(new_dir, n), "rb") as f:
                self.assertEqual(f.read(), before[n])

    def test_register_and_status_warn_without_failing_for_unconfigured_multiuser_project(self):
        path = cli.config.config_path()
        os.makedirs(os.path.dirname(path))
        status = self.write("ok.json", {"title": "Saved even when hidden"})
        for multiuser, configured, warning in ((True, False, True), (True, True, False),
                                                (False, False, False)):
            with self.subTest(multiuser=multiuser, configured=configured):
                with open(path, "w") as f:
                    f.write(f'[access]\nmultiuser = {str(multiuser).lower()}\n'
                            '[access.users.owner]\ndefault = "write"\n')
                    if configured:
                        f.write('[projects.proj]\nowning_user = "owner"\n')
                for command in (("register", "--id", "proj/main", "--title", "Main",
                                 "--dir", self.dir, "--role", "orchestrator", "--goal", "Build"),
                                ("status", "--id", "proj/main", status)):
                    code, out, err = self.run_cli(*command)
                    self.assertEqual(code, 0, err)
                    self.assertIn("proj/main", out)
                    if warning:
                        self.assertIn("web access is disabled", err)
                        self.assertIn(path, err)
                        self.assertIn("projects.proj.owning_user", err)
                        self.assertIn("Ask the operator", err)
                    else:
                        self.assertEqual(err, "")
                self.assertIsNotNone(registry.get(registry.default_root(), "proj/main"))
                self.assertEqual(store.read_status(self.dir)["title"], "Saved even when hidden")

    def test_status_validates_and_stamps(self):
        self.register()
        code, _, err = self.run_cli("status", "--id", "proj/main", self.write("bad.json", {"needsYou": [{"id": "NOTE"}]}))
        self.assertEqual(code, 2)
        self.assertIn("$.needsYou[0].id", err)
        self.assertFalse(os.path.exists(os.path.join(self.dir, store.STATUS)))
        code, out, _ = self.run_cli("status", "--id", "proj/main", self.write("ok.json", {"needsYou": [CARD]}))
        self.assertEqual(code, 0)
        self.assertIn("1 open card", out)
        doc = store.read_status(self.dir)
        self.assertEqual(doc["schema"], 1)
        self.assertIsInstance(doc["updated"], str)

    def test_status_too_big_once_indented(self):
        self.register()
        self.assertEqual(self.run_cli("status", "--id", "proj/main", self.write("ok.json", {"title": "t"}))[0], 0)
        before = store.read_status(self.dir)
        # Under the limit as input (compact), over it once pretty-printed.
        path = os.path.join(self.tmp.name, "big.json")
        with open(path, "w") as f:
            json.dump({"pad": [0] * 300000}, f, separators=(",", ":"))
        code, _, err = self.run_cli("status", "--id", "proj/main", path)
        self.assertEqual(code, 2)
        self.assertIn("over", err)
        self.assertEqual(store.read_status(self.dir), before)

    def test_status_unregistered(self):
        self.assertEqual(self.run_cli("status", "--id", "proj/none", self.write("ok.json", {}))[0], 1)

    def test_validate(self):
        self.assertEqual(self.run_cli("validate", self.write("ok.json", {"title": "t"}))[:2], (0, "ok\n"))
        self.assertEqual(self.run_cli("validate", self.write("bad.json", {"schema": 2}))[0], 2)
        # Same size rule as status: compact input that grows past the limit once indented.
        path = os.path.join(self.tmp.name, "big.json")
        with open(path, "w") as f:
            json.dump({"pad": [0] * 300000}, f, separators=(",", ":"))
        code, out, err = self.run_cli("validate", path)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("over", err)

    def test_pending(self):
        self.register()
        store.write_status(self.dir, {"needsYou": [dict(CARD, v=2)]})
        for rid in ("r-0001", "r-0002", "r-0003"):
            self.reply(rid)
        store.append_ack(self.dir, {"rid": "r-0002", "state": "seen", "note": "", "at": store.now_iso()})
        store.append_ack(self.dir, {"rid": "r-0003", "state": "acted", "note": "", "at": store.now_iso()})
        code, out, _ = self.run_cli("pending", "--id", "proj/main")
        lines = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(code, 0)
        self.assertEqual([x["rid"] for x in lines], ["r-0001", "r-0002"])
        self.assertEqual((lines[0]["currentV"], lines[0]["stale"], lines[1]["state"]), (2, True, "seen"))

    def test_pending_fails_closed_on_corrupt_log(self):
        # Review Focus 3.
        self.register()
        self.reply("r-0001")
        with open(os.path.join(self.dir, store.REPLIES), "a") as f:
            f.write("{half\n")
        code, out, err = self.run_cli("pending", "--id", "proj/main")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("line 2", err)

    def test_pending_tolerates_reply_without_rid(self):
        self.register()
        store.append_reply(self.dir, {"id": "R1", "v": 1, "text": "t", "at": store.now_iso()})
        code, out, err = self.run_cli("pending", "--id", "proj/main")
        self.assertEqual(code, 0, err)
        self.assertEqual([json.loads(line)["rid"] for line in out.splitlines()], ["None"])

    def test_pending_and_wait_mask_before_truncating_and_full_stays_masked(self):
        self.register()
        store.write_status(self.dir, {"needsYou": [dict(CARD, v=2)]})
        text = "x " * 495 + "https://example.invalid/cb?code=synthetic-oauth-credential&end " + "tail " * 300
        self.reply("r-0001", text, option="Bearer synthetic-option-credential")
        with open(os.path.join(self.dir, store.REPLIES), "rb") as f:
            before = f.read()
        for cmd in ("pending", "wait", "watch"):
            for full in (False, True):
                with self.subTest(cmd=cmd, full=full):
                    code, out, err = self.run_cli(cmd, "--id", "proj/main", *(["--full"] if full else []))
                    self.assertEqual(code, 0, err)
                    item = json.loads(out)
                    self.assertNotIn("synthetic-", out)
                    self.assertTrue(item["redacted"])
                    self.assertEqual(item["truncated"], not full)
                    self.assertEqual((item["rid"], item["v"], item["currentV"], item["stale"]),
                                     ("r-0001", 1, 2, True))
                    self.assertEqual(item["option"], "[REDACTED]")
                    if full:
                        self.assertTrue(item["text"].endswith("tail " * 300))
                    else:
                        self.assertLess(len(item["text"]), 1100)
        with open(os.path.join(self.dir, store.REPLIES), "rb") as f:
            self.assertEqual(f.read(), before)

    def test_nix_lock_diff_reaches_agent_inboxes_without_masking(self):
        self.register()
        with open(os.path.join(REPO, "tests", "fixtures", "nix-lock-update.txt")) as f:
            text = f.read()
        self.reply("r-0001", text)
        before = store.read_replies(self.dir)
        for cmd in ("pending", "wait", "watch"):
            with self.subTest(cmd=cmd):
                code, out, err = self.run_cli(cmd, "--id", "proj/main", "--full")
                self.assertEqual(code, 0, err)
                item = json.loads(out)
                self.assertFalse(item["redacted"])
                self.assertFalse(item["truncated"])
                self.assertEqual(item["text"], text)
        self.assertEqual(store.read_replies(self.dir), before)

    def test_legacy_reply_field_types_are_masked(self):
        self.register()
        self.reply("r-0001", {"token": "synthetic-credential"}, option=["Bearer synthetic-option"])
        code, out, err = self.run_cli("pending", "--id", "proj/main")
        self.assertEqual(code, 0, err)
        self.assertNotIn("synthetic-", out)
        self.assertTrue(json.loads(out)["redacted"])

    def test_legacy_revisit_when_is_masked_before_truncation_in_pending_wait_watch(self):
        # #17: a hand-written postpone line whose trigger carries a credential-looking
        # value after the preview boundary. Nothing else on the line changes.
        self.register()
        store.write_status(self.dir, {"needsYou": [dict(CARD, v=2)]})
        prefix = "after the release train " * 50  # 1200 characters, past REPLY_PREVIEW_CHARS
        self.reply("r-0001", "Postponed until the trigger below.", option="Later", interaction="postpone",
                   question="R1", revisitWhen=prefix + "legacy password=synthetic-not-real")
        self.reply("r-0002", "Harmless.", interaction="postpone", question="R1",
                   revisitWhen="when the 2026-11 release is tagged")
        # A harmless trigger over the preview limit (the service accepts up to 2,000
        # characters) is cut like text and options, never marked redacted.
        long_trigger = "when the release ships " * 70
        self.reply("r-0003", "Long but harmless.", interaction="postpone", question="R1", revisitWhen=long_trigger)
        with open(os.path.join(self.dir, store.REPLIES), "rb") as f:
            before = f.read()
        for cmd in ("pending", "wait", "watch"):
            for full in (False, True):
                with self.subTest(cmd=cmd, full=full):
                    code, out, err = self.run_cli(cmd, "--id", "proj/main", *(["--full"] if full else []))
                    self.assertEqual(code, 0, err)
                    self.assertNotIn("synthetic-not-real", out + err)
                    items = {json.loads(line)["rid"]: json.loads(line) for line in out.splitlines() if line.startswith("{")}
                    hit, clean, long = items["r-0001"], items["r-0002"], items["r-0003"]
                    self.assertTrue(hit["redacted"])
                    self.assertEqual(hit["truncated"], not full)
                    if full:
                        self.assertIn("[REDACTED]", hit["revisitWhen"])
                    else:
                        self.assertTrue(hit["revisitWhen"].endswith("… [truncated; use --full]"))
                    self.assertTrue(hit["revisitWhen"].startswith(prefix[:200]))
                    self.assertEqual((hit["text"], hit["option"], hit["interaction"], hit["question"]),
                                     ("Postponed until the trigger below.", "Later", "postpone", "R1"))
                    self.assertEqual((clean["redacted"], clean["truncated"], clean["revisitWhen"]),
                                     (False, False, "when the 2026-11 release is tagged"))
                    self.assertFalse(long["redacted"])
                    self.assertEqual(long["truncated"], not full)
                    if full:
                        self.assertEqual(long["revisitWhen"], long_trigger)
                    else:
                        self.assertEqual(long["revisitWhen"], long_trigger[:1000] + "… [truncated; use --full]")
        with open(os.path.join(self.dir, store.REPLIES), "rb") as f:
            self.assertEqual(f.read(), before)

    def test_cleanup_seen_previews_then_appends_only_eligible_acks(self):
        self.register()
        store.write_status(self.dir, {"needsYou": [
            dict(CARD, v=2), {"id": "R2", "ask": "Withdrawn?", "status": "closed"},
            {"id": "R3", "ask": "Completed?", "status": "answered"},
        ]})
        replies = [("r-0001", {}), ("r-0002", {"id": "R2"}), ("r-0003", {"id": "gone"}),
                   ("r-0004", {"v": 2}), ("r-0005", {"id": "NOTE", "v": 0}),
                   ("r-0006", {}), ("r-0007", {}), ("r-0008", {"id": "R3"})]
        for rid, fields in replies:
            self.reply(rid, "https://example.invalid/cb?code=synthetic-credential", **fields)
            if rid != "r-0006":
                store.append_ack(self.dir, {"rid": rid, "state": "seen", "note": "seen"})
        store.append_ack(self.dir, {"rid": "r-0007", "state": "acted", "note": "done"})
        before = store.read_acks(self.dir)
        before_replies, before_status = store.read_replies(self.dir), store.read_status(self.dir)
        code, out, err = self.run_cli("cleanup-seen", "--id", "proj/main")
        self.assertEqual(code, 0, err)
        items = [json.loads(line) for line in out.splitlines()]
        self.assertEqual([i["rid"] for i in items], ["r-0001", "r-0002", "r-0003", "r-0008"])
        self.assertTrue(all(not i["applied"] and i["cleanupReason"] for i in items))
        self.assertNotIn("synthetic-credential", out)
        self.assertEqual(store.read_acks(self.dir), before)
        code, out, err = self.run_cli("cleanup-seen", "--id", "proj/main", "--apply")
        self.assertEqual(code, 0, err)
        after = store.read_acks(self.dir)
        self.assertEqual(after[:len(before)], before)
        self.assertEqual([a["rid"] for a in after[len(before):]], [i["rid"] for i in items])
        self.assertTrue(all(a["state"] == "needs-clarification" and a["note"] and a["at"]
                            for a in after[len(before):]))
        code, out, err = self.run_cli("pending", "--id", "proj/main")
        self.assertEqual([json.loads(line)["rid"] for line in out.splitlines()], ["r-0004", "r-0005", "r-0006"])
        self.assertEqual(self.run_cli("cleanup-seen", "--id", "proj/main", "--apply")[:2], (0, ""))
        self.assertEqual(store.read_acks(self.dir), after)
        self.assertEqual(store.read_replies(self.dir), before_replies)
        self.assertEqual(store.read_status(self.dir), before_status)

    def test_cleanup_seen_refuses_missing_invalid_status_and_corrupt_logs(self):
        self.register()
        self.reply("r-0001")
        store.append_ack(self.dir, {"rid": "r-0001", "state": "seen"})
        before = store.read_acks(self.dir)
        for doc in (None, {"needsYou": "broken"}, {"needsYou": [dict(CARD, v=2)]}):
            if doc is not None:
                store.write_status(self.dir, doc)
            if doc and isinstance(doc["needsYou"], list):
                with open(os.path.join(self.dir, store.ACKS), "a") as f:
                    f.write("{broken\n")
            code, out, err = self.run_cli("cleanup-seen", "--id", "proj/main", "--apply")
            self.assertEqual((code, out), (1, ""), err)
            if doc is None or not isinstance(doc["needsYou"], list):
                self.assertEqual(store.read_acks(self.dir), before)

    def test_cleanup_seen_rechecks_before_appending(self):
        self.register()
        store.write_status(self.dir, {"needsYou": [dict(CARD, v=2)]})
        self.reply("r-0001")
        store.append_ack(self.dir, {"rid": "r-0001", "state": "seen"})
        original = cli._cleanup_candidates
        def settle_after_scan(entry):
            candidates = original(entry)
            store.append_ack(self.dir, {"rid": "r-0001", "state": "acted"})
            return candidates
        with mock.patch.object(cli, "_cleanup_candidates", side_effect=settle_after_scan):
            self.assertEqual(self.run_cli("cleanup-seen", "--id", "proj/main", "--apply")[:2], (0, ""))
        self.assertNotIn("needs-clarification", [a["state"] for a in store.read_acks(self.dir)])

    def test_validation_warnings_publish_without_changing_custom_data(self):
        self.register()
        doc = {"packages": {"x": 1}, "tasks": [{"status": "implementing"}],
               "events": [{"kind": "info"}] * 201, "needsYou": [dict(CARD, type="unblock")]}
        path = self.write("warnings.json", doc)
        for args in (("validate", path), ("status", "--id", "proj/main", path)):
            code, out, err = self.run_cli(*args)
            self.assertEqual(code, 0, err)
            for message in ("Other data", "$.tasks[0].status", "$.events[0].kind", "more than 200"):
                self.assertIn(message, err)
            self.assertNotIn("warning:", out)
            self.assertNotIn("needsYou", err)
        stored = store.read_status(self.dir)
        for key, value in doc.items():
            self.assertEqual(stored[key], value)

    def test_status_publishes_permission_card_and_warns_about_repository_file(self):
        self.register()
        doc = {"needsYou": [dict(CARD, type="permission",
                                 instructions="Read docs/runbook/rotation.md before approving.")]}
        code, out, err = self.run_cli("status", "--id", "proj/main", self.write("offline.json", doc))
        self.assertEqual(code, 0, err)
        self.assertIn("$.needsYou[0].instructions: mentions reading docs/runbook/rotation.md", err)
        self.assertNotIn("mentions reading", out)
        self.assertEqual(store.read_status(self.dir)["needsYou"][0]["instructions"], doc["needsYou"][0]["instructions"])

    def test_status_publishes_duplicate_waiting_ids_with_a_warning(self):
        self.register()
        doc = {"waitingOnOthers": [{"id": "R5", "what": "License key"}, {"id": "R5", "what": "License key again"}]}
        code, out, err = self.run_cli("status", "--id", "proj/main", self.write("duplicate.json", doc))
        self.assertEqual(code, 0, err)
        self.assertIn("warning: $.waitingOnOthers[1].id: duplicate of $.waitingOnOthers[0].id; "
                      "keep one item per dependency or give it a distinct id", err)
        self.assertNotIn("warning:", out)
        self.assertEqual(store.read_status(self.dir)["waitingOnOthers"], doc["waitingOnOthers"])

    def test_status_refuses_a_bad_waiting_task_id_and_keeps_the_old_status(self):
        self.register()
        store.write_status(self.dir, {"title": "keep me"})
        doc = {"tasks": [{"id": "T1"}], "waitingOnOthers": [{"what": "x", "taskId": 12}]}
        for command in (("status", "--id", "proj/main"), ("validate",)):
            code, _, err = self.run_cli(*command, self.write("bad.json", doc))
            self.assertEqual(code, 2)
            self.assertIn("$.waitingOnOthers[0].taskId: must be a non-empty string", err)
        self.assertEqual(store.read_status(self.dir)["title"], "keep me")

    def test_status_publishes_a_broken_waiting_task_link_with_a_warning(self):
        self.register()
        doc = {"tasks": [{"id": 12}, {"id": "12"}], "waitingOnOthers": [{"what": "x", "taskId": "12"}, {"what": "y", "taskId": "gone"}]}
        code, _, err = self.run_cli("status", "--id", "proj/main", self.write("broken.json", doc))
        self.assertEqual(code, 0, err)
        for i in (0, 1):
            self.assertIn(f"warning: $.waitingOnOthers[{i}].taskId: must refer to one task; "
                          "the page marks it missing or ambiguous", err)
        self.assertEqual(store.read_status(self.dir)["waitingOnOthers"], doc["waitingOnOthers"])

    def test_invalid_flags_and_times_do_not_replace_status(self):
        self.register()
        store.write_status(self.dir, {"title": "keep me"})
        path = self.write("invalid.json", {"needsYou": [dict(CARD, freeText="false", irreversible=1)],
                                           "events": [{"at": "2026-10-04T12:00:00"}]})
        for args in (("validate", path), ("status", "--id", "proj/main", path)):
            code, out, err = self.run_cli(*args)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("freeText", err)
            self.assertIn("irreversible", err)
            self.assertIn("timezone offset", err)
        self.assertEqual(store.read_status(self.dir), {"title": "keep me"})

    def test_ack(self):
        self.register()
        self.reply("r-0001")
        code, _, err = self.run_cli("ack", "--id", "proj/main", "r-0009", "seen", "x")
        self.assertEqual(code, 1)
        self.assertIn("unknown reply r-0009", err)
        code, out, _ = self.run_cli("ack", "--id", "proj/main", "r-0001", "acted", "done", "--record", "memlog#1")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["record"], "memlog#1")
        self.assertEqual(store.read_acks(self.dir)[0]["state"], "acted")
        with self.assertRaises(SystemExit):
            self.run_cli("ack", "--id", "proj/main", "r-0001", "maybe", "x")

    def test_interrupt_exits_1_without_traceback(self):
        self.register()
        with mock.patch.object(cli, "cmd_wait", side_effect=KeyboardInterrupt):
            code, out, err = self.run_cli("wait", "--id", "proj/main", "--timeout", "1s")
        self.assertEqual((code, out), (1, ""))
        self.assertNotIn("Traceback", err)

    def test_parse_duration(self):
        self.assertEqual([cli.parse_duration(s) for s in ("10m", "90s", "600", "20m")], [600, 90, 600, 600])
        for bad in ("2h", "", "m"):
            with self.subTest(bad=bad), self.assertRaises(Exception):
                cli.parse_duration(bad)

    def spawn_wait(self, timeout):
        return subprocess.Popen(
            [sys.executable, "-m", "agent_dashboard", "wait", "--id", "proj/main", "--timeout", timeout],
            cwd=REPO, env=dict(os.environ), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )

    def test_wait_returns_on_new_reply_only(self):
        self.register()
        store.write_status(self.dir, {"needsYou": [CARD]})
        self.reply("r-0001", "old")
        store.append_ack(self.dir, {"rid": "r-0001", "state": "seen", "note": "", "at": store.now_iso()})
        proc = self.spawn_wait("30s")
        time.sleep(0.8)
        self.assertIsNone(proc.poll(), "a reply acked seen must not wake wait")
        self.reply("r-0002", "new")
        out, err = proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 0, err)
        lines = [json.loads(line) for line in out.splitlines()]
        self.assertEqual([x["rid"] for x in lines], ["r-0002"])
        self.assertEqual((lines[0]["currentV"], lines[0]["stale"]), (1, False))

    def test_wait_times_out_with_exit_3(self):
        self.register()
        proc = self.spawn_wait("1s")
        _, err = proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 3)
        self.assertIn("no new reply", err)

    def test_watch_duration_parsing_and_cap(self):
        parser = cli.build_parser()
        self.assertEqual(parser.parse_args(["watch", "--id", "proj/main"]).max, 7200)
        for command in (["watch"], ["codex-watch", "start"]):
            self.assertIsNone(parser.parse_args(command + ["--id", "proj/main", "--max", "session"]).max)
        cases = [("0", 0), ("0h", 0), ("1s", 1), ("90", 90), ("90s", 90),
                 ("30m", 1800), (" 2h ", 7200), ("7h", 25200), ("8h", 28800),
                 ("480m", 28800), ("28800s", 28800), ("28801", 28800),
                 ("9h", 28800), ("100000m", 28800),
                 ("", None), ("h", None), ("-1s", None), ("1.5h", None),
                 ("2H", None), ("1d", None), ("1h30m", None), ("1 s", None)]
        for duration, expected in cases:
            with self.subTest(duration=duration):
                argv = ["watch", "--id", "proj/main", "--max=" + duration]
                if expected is None:
                    with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                        parser.parse_args(argv)
                    self.assertEqual(exc.exception.code, 2)
                else:
                    self.assertEqual(parser.parse_args(argv).max, expected)

    def test_watch_returns_all_already_unacked_replies_without_sleep_or_ack(self):
        self.register()
        store.write_status(self.dir, {"needsYou": [dict(CARD, v=2)]})
        for rid in ("r-0001", "r-0002", "r-0003", "r-0004"):
            self.reply(rid)
        for rid, ack in (("r-0002", "seen"), ("r-0003", "acted")):
            store.append_ack(self.dir, {"rid": rid, "state": ack})
        before = store.read_acks(self.dir)
        with mock.patch.object(cli.time, "sleep", side_effect=AssertionError("must return immediately")):
            code, out, err = self.run_cli("watch", "--id", "proj/main", "--max", "0")
        self.assertEqual(code, 0, err)
        lines = [json.loads(line) for line in out.splitlines()]
        self.assertEqual([r["rid"] for r in lines], ["r-0001", "r-0004"])
        self.assertTrue(all(r["stale"] and r["currentV"] == 2 for r in lines))
        self.assertEqual(store.read_acks(self.dir), before)
        self.assertEqual(store.read_inbox(self.dir)["via"], "watch")

    def test_session_watch_has_no_clock_deadline_and_still_delivers(self):
        self.register()
        def arrival(_):
            self.assertEqual(delivery.read(cli._entry("proj/main"))["state"], "listening")
            self.reply("r-0001")
        with mock.patch.object(cli.time, "monotonic", side_effect=AssertionError("Session mode must not expire")), \
                mock.patch.object(cli.time, "sleep", side_effect=arrival):
            code, out, _ = self.run_cli("watch", "--id", "proj/main", "--max", "session")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["rid"], "r-0001")
        self.assertEqual(delivery.read(cli._entry("proj/main"))["state"], "delivered")

    def spawn_watch(self, maximum="30s"):
        # Wait for a successful read, so lifecycle tests never signal a process
        # that is still importing Python or observe an earlier watch's marker.
        inbox = os.path.join(self.dir, store.INBOX)
        if os.path.exists(inbox):
            os.unlink(inbox)
        proc = subprocess.Popen(
            [sys.executable, "-m", "agent_dashboard", "watch", "--id", "proj/main", "--max", maximum],
            cwd=REPO, env=dict(os.environ), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        def cleanup():
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=5)
        self.addCleanup(cleanup)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if store.read_inbox(self.dir):
                return proc
            if proc.poll() is not None:
                self.fail(f"watch exited before checking: {proc.communicate()}")
            time.sleep(0.02)
        self.fail("watch did not check the inbox")

    def test_watch_new_reply_and_concurrent_status_ack(self):
        self.register()
        self.reply("r-0001", "old")
        store.append_ack(self.dir, {"rid": "r-0001", "state": "seen"})
        proc = self.spawn_watch()
        path = self.write("status.json", {"needsYou": [CARD]})
        for argv in (("status", "--id", "proj/main", path),
                     ("ack", "--id", "proj/main", "r-0001", "acted", "done")):
            result = subprocess.run([sys.executable, "-m", "agent_dashboard", *argv],
                                    cwd=REPO, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(proc.poll(), "seen/acted replies must not wake watch")
        self.reply("r-0002", "new")
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, err)
        reply = json.loads(out)
        self.assertEqual((reply["rid"], reply["text"], reply["currentV"], reply["stale"]),
                         ("r-0002", "new", 1, False))

    def test_watch_timeout(self):
        self.register()
        start = time.monotonic()
        proc = self.spawn_watch("1s")
        out, err = proc.communicate(timeout=10)
        self.assertEqual((proc.returncode, out), (3, ""))
        self.assertGreaterEqual(time.monotonic() - start, 1)
        self.assertIn("no new reply within 1s", err)
        self.assertIn("/d/proj/main/", err)
        self.assertEqual(store.read_inbox(self.dir)["via"], "watch")

    def test_watch_sleep_is_bounded_by_poll_interval_and_deadline(self):
        self.register()
        with mock.patch.object(cli.time, "monotonic", side_effect=[0, 0, 2, 3]), \
                mock.patch.object(cli.time, "sleep") as sleep:
            self.assertEqual(self.run_cli("watch", "--id", "proj/main", "--max", "3s")[0], 3)
        self.assertEqual(sleep.call_args_list, [mock.call(2), mock.call(1)])

    def test_watch_archived_dashboard(self):
        self.register()
        proc = self.spawn_watch()
        self.assertEqual(self.run_cli("archive", "--id", "proj/main")[0], 0)
        out, err = proc.communicate(timeout=10)
        self.assertEqual((proc.returncode, out), (1, ""))
        self.assertIn("archived", err)
        self.assertNotIn("Traceback", err)
        self.assertTrue(os.path.isdir(self.dir))

    def test_watch_folder_disappears(self):
        self.register()
        proc = self.spawn_watch()
        shutil.rmtree(self.dir)
        out, err = proc.communicate(timeout=10)
        self.assertEqual((proc.returncode, out), (1, ""))
        self.assertIn("data folder missing", err)
        self.assertNotIn("Traceback", err)
        self.assertFalse(os.path.exists(self.dir))

    def test_watch_does_not_follow_replacement_registration(self):
        self.register()
        proc = self.spawn_watch()
        replacement = os.path.join(self.tmp.name, "replacement")
        os.mkdir(replacement)
        registry.archive(registry.default_root(), "proj/main")
        registry.register(registry.default_root(), "proj/main", "Replacement", replacement)
        out, err = proc.communicate(timeout=10)
        self.assertEqual((proc.returncode, out), (1, ""))
        self.assertIn("registered folder changed", err)
        self.assertIsNone(store.read_inbox(replacement))

    def test_watch_signals_exit_1_without_traceback(self):
        self.register()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=sig):
                proc = self.spawn_watch()
                proc.send_signal(sig)
                out, err = proc.communicate(timeout=5)
                self.assertEqual((proc.returncode, out), (1, ""))
                self.assertIn("interrupted", err)
                self.assertNotIn("Traceback", err)

    def test_watch_read_error_preserves_check_and_signal_handlers(self):
        self.register()
        store.checked_inbox(self.dir, "pending")
        before = store.read_inbox(self.dir)
        handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
        self.assertEqual(self.run_cli("watch", "--id", "proj/main", "--max", "0")[0], 3)
        self.assertEqual({sig: signal.getsignal(sig) for sig in handlers}, handlers)
        store.write_atomic(os.path.join(self.dir, store.INBOX), json.dumps(before).encode())
        with open(os.path.join(self.dir, store.REPLIES), "w") as f:
            f.write("bad JSON")
        code, out, err = self.run_cli("watch", "--id", "proj/main")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("line 1", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(store.read_inbox(self.dir), before)
        self.assertEqual({sig: signal.getsignal(sig) for sig in handlers}, handlers)


class RelocateCliTest(unittest.TestCase):
    """`relocate` (#5) through the CLI, against an isolated registry."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = os.path.realpath(self.tmp.name)
        env = {"XDG_STATE_HOME": os.path.join(self.base, "state"),
               "XDG_CONFIG_HOME": os.path.join(self.base, "config")}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = os.path.join(self.base, "repo")
        self.dir = os.path.join(self.repo, ".dashboard", "main")

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def register(self):
        code, out, err = self.run_cli("register", "--id", "proj/main", "--title", "Main", "--dir", self.dir,
                                      "--role", "orchestrator", "--goal", "Build the synthetic project")
        self.assertEqual(code, 0, err)
        return registry.get(registry.default_root(), "proj/main")

    def test_relocate_points_hidden_registration_at_the_moved_folder(self):
        entry = self.register()
        store.write_status(self.dir, {"needsYou": [CARD]})
        store.append_reply(self.dir, {"rid": "r-0001", "id": "R1", "v": 1, "text": "t", "at": store.now_iso()})
        moved = os.path.join(self.base, "repo-moved")
        os.rename(self.repo, moved)  # no symlink left behind: the registered folder is gone
        new_dir = os.path.join(moved, ".dashboard", "main")
        code, out, err = self.run_cli("list")
        self.assertEqual(code, 0, err)
        self.assertIn("(folder missing, hidden)", out)
        code, out, err = self.run_cli("pending", "--id", "proj/main", "--full")
        self.assertEqual(code, 1)

        code, out, err = self.run_cli("relocate", "--id", "proj/main", "--dir", new_dir)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, f"relocated proj/main -> {new_dir}\nhttp://127.0.0.1:8765/d/proj/main/\n")
        self.assertEqual(registry.get(registry.default_root(), "proj/main"), dict(entry, dir=new_dir))
        code, out, err = self.run_cli("list")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, f"proj/main\tMain\t{new_dir}\n")
        code, out, err = self.run_cli("pending", "--id", "proj/main", "--full")
        self.assertEqual(code, 0, err)
        self.assertEqual([json.loads(line)["rid"] for line in out.splitlines()], ["r-0001"])

    def test_relocate_refuses_and_changes_nothing(self):
        entry = self.register()
        other = os.path.join(self.base, "other")
        os.makedirs(other)
        code, _, err = self.run_cli("relocate", "--id", "proj/main", "--dir", other)
        self.assertEqual(code, 1)
        self.assertIn("still exists", err)
        self.assertEqual(registry.get(registry.default_root(), "proj/main"), entry)

        shutil.rmtree(self.repo)
        link = os.path.join(self.base, "link")
        os.symlink(other, link)
        code, _, err = self.run_cli("relocate", "--id", "proj/main", "--dir", link)
        self.assertEqual(code, 1)
        self.assertIn(f"use the canonical path {other}", err)
        self.assertEqual(registry.get(registry.default_root(), "proj/main"), entry)
        self.assertFalse(os.path.exists(self.dir))

        code, _, err = self.run_cli("relocate", "--id", "proj/none", "--dir", other)
        self.assertEqual(code, 1)
        self.assertIn("not registered", err)

    def test_relocate_needs_both_arguments(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_cli("relocate", "--id", "proj/main")
        self.assertEqual(cm.exception.code, 2)


SNIPPET_READ = '''\
# User colleague: read on proj/main. This command changed
# nothing; the operator applies these lines and restarts the service.

# Dashboard configuration (config.toml):
[access.users.colleague.dashboards]
"proj/main" = "read"

# Or Home Manager:
services.agent-dashboard.settings.access.users.colleague.dashboards."proj/main" = "read";
'''

SNIPPET_NEW_USER = '''\
# New user colleague: write on proj/main. This command changed
# nothing; the operator applies these lines and restarts the service.

# Dashboard configuration (config.toml):
[access.users.colleague]
default = "read"

[access.users.colleague.dashboards]
"proj/main" = "write"

# Or Home Manager:
services.agent-dashboard.settings.access.users.colleague = {
  default = "read";
  dashboards."proj/main" = "write";
};

# Caddy, in the authenticated route: the login name must equal the dashboard user.
# The operator runs caddy hash-password and keeps the hash in Caddy's secret mechanism.
basic_auth {
\tcolleague <hash from: caddy hash-password>
}
# Its reverse_proxy must overwrite the identity header:
header_up X-Dashboard-User {http.auth.user.id}
'''


class AccessSnippetCliTest(unittest.TestCase):
    """`access snippet` (#47) prints operator text and touches nothing else."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.roots = {name: os.path.join(self.tmp.name, name) for name in ("state", "config", "home", "tmp")}
        for path in self.roots.values():
            os.makedirs(path)
        env = {"XDG_STATE_HOME": self.roots["state"], "XDG_CONFIG_HOME": self.roots["config"],
               "HOME": self.roots["home"], "TMPDIR": self.roots["tmp"]}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        refuse = mock.Mock(side_effect=AssertionError("snippet must not read configuration, registry or network"))
        with contextlib.ExitStack() as stack:
            for target, name in ((config, "load"), (registry, "default_root"), (registry, "get"),
                                 (registry, "entries"), (socket, "socket"), (socket, "create_connection")):
                stack.enter_context(mock.patch.object(target, name, refuse))
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def snippet(self, user, grant, *extra, dashboard="proj/main"):
        return self.run_cli("access", "snippet", "--dashboard", dashboard, "--user", user, "--grant", grant, *extra)

    def test_golden_read_write_and_new_user_snippets(self):
        self.assertEqual(self.snippet("colleague", "read"), (0, SNIPPET_READ, ""))
        self.assertEqual(self.snippet("colleague", "write"), (0, SNIPPET_READ.replace('"read"', '"write"')
                                                              .replace(": read on", ": write on"), ""))
        self.assertEqual(self.snippet("colleague", "write", "--new-user"), (0, SNIPPET_NEW_USER, ""))

    def test_invalid_names_exit_2_and_print_nothing(self):
        for user, dashboard in ((" colleague", "proj/main"), ("", "proj/main"), ("col\nleague", "proj/main"),
                                ("colleague", "proj"), ("colleague", "Proj/main"), ("colleague", "proj/main/x"),
                                ("colleague", "../main")):
            with self.subTest(user=user, dashboard=dashboard):
                code, out, err = self.snippet(user, "read", "--new-user", dashboard=dashboard)
                self.assertEqual((code, out), (2, ""))
                self.assertTrue(err.startswith("agent-dashboard: "), err)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            self.snippet("colleague", "admin")
        self.assertEqual(cm.exception.code, 2)

    def test_creates_no_files_under_isolated_roots(self):
        for args in (("colleague", "read"), ("colleague", "none", "--new-user"), ("bad\tname", "write")):
            self.snippet(*args)
        created = [os.path.join(d, f) for root in self.roots.values() for d, _, files in os.walk(root) for f in files]
        self.assertEqual(created, [])
        self.assertEqual(sorted(os.listdir(self.tmp.name)), sorted(self.roots))
        self.assertTrue(all(os.listdir(path) == [] for path in self.roots.values()))

    def test_odd_names_stay_valid_toml_that_grants_exactly_that_user(self):
        base = ('[access]\nmultiuser = true\n[projects.proj]\nowning_user = "owner"\n'
                '[access.users.owner]\ndefault = "write"\n')
        for user in ("ana@example.com", "in", "with space", 'quo"te', "æøå", "a${b}"):
            with self.subTest(user=user):
                code, out, _ = self.snippet(user, "write", "--new-user")
                self.assertEqual(code, 0)
                toml = out.split("# Dashboard configuration (config.toml):\n")[1].split("# Or Home Manager:")[0]
                path = os.path.join(self.tmp.name, "check.toml")
                with open(path, "w", encoding="utf-8") as f:
                    f.write(base + toml)
                cfg = config.load(path)
                os.remove(path)
                self.assertEqual(cfg["access"]["users"][user], {"default": "read", "dashboards": {"proj/main": "write"}})
                self.assertEqual(access.explain(cfg, user, "proj/main"), ("write", "dashboard"))

    def test_caddy_names_it_cannot_represent_are_not_printed(self):
        for user in ("a:b", "back\\slash", "env{$HOME}"):
            with self.subTest(user=user):
                code, out, _ = self.snippet(user, "read", "--new-user")
                self.assertEqual(code, 0)
                self.assertNotIn("basic_auth", out)
                self.assertIn("# Not printed: ", out)
                self.assertIn("header_up X-Dashboard-User {http.auth.user.id}", out)
        out = self.snippet('quo"te sp', "read", "--new-user")[1]
        self.assertIn('\t"quo\\"te sp" <hash from: caddy hash-password>', out)

    @unittest.skipUnless(shutil.which("caddy"), "Caddy required (included in Nix checks)")
    def test_caddy_reads_the_printed_login_name_unchanged(self):
        names = ["colleague", "ana@example.com", "with space", 'quo"te', "æøå#x", "{http.request.host}"]
        blocks = []
        for user in names:
            out = self.snippet(user, "read", "--new-user")[1]
            block = out[out.index("basic_auth {\n") + len("basic_auth {\n"):out.index("\n}\n")]
            blocks.append(block.replace("<hash from: caddy hash-password>", "$2a$14$synthetic-placeholder"))
        path = os.path.join(self.tmp.name, "Caddyfile")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{\n\tadmin off\n}\nhttp://127.0.0.1:1 {\n\tbasic_auth {\n" + "\n".join(blocks)
                    + "\n\t}\n\trespond ok\n}\n")
        result = subprocess.run(["caddy", "adapt", "--config", path, "--adapter", "caddyfile"],
                                capture_output=True, text=True, timeout=60, env=dict(os.environ))
        self.assertEqual(result.returncode, 0, result.stderr)
        handler = json.loads(result.stdout)["apps"]["http"]["servers"]["srv0"]["routes"][0]["handle"][0]
        accounts = handler["routes"][0]["handle"][0]["providers"]["http_basic"]["accounts"]
        self.assertEqual([a["username"] for a in accounts], names)


class VersionCliTest(unittest.TestCase):
    """--version needs no subcommand, registry, configuration, service or Git (#65)."""

    def test_prints_the_installed_version_and_exits_0(self):
        installed = os.environ.get("AGENT_DASHBOARD_INSTALLED_CLI")
        command = [installed] if installed else [sys.executable, "-m", "agent_dashboard"]
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, XDG_STATE_HOME=os.path.join(tmp, "state"),
                       XDG_CONFIG_HOME=os.path.join(tmp, "config"))
            result = subprocess.run(command + ["--version"], capture_output=True, text=True,
                                    cwd=tmp, env=env, timeout=60)
            self.assertEqual(os.listdir(tmp), [])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertRegex(result.stdout,
                         rf"\Aagent-dashboard {re.escape(__version__)}( \(source [0-9a-f]{{40}}\))?\n\Z")

    def test_source_commit_comes_only_from_a_valid_packaged_stamp(self):
        revision = "0123456789abcdef0123456789abcdef01234567"
        plain = f"agent-dashboard {__version__}"
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(cli.resources, "files", return_value=Path(tmp)):
            self.assertEqual(cli.version_text(), plain)
            stamp = Path(tmp, "SOURCE_REVISION")
            stamp.write_text(revision + "\n")
            self.assertEqual(cli.version_text(), f"{plain} (source {revision})")
            for bad in ("", revision[:7], revision + "-dirty", revision.upper(), "not a commit"):
                stamp.write_text(bad)
                self.assertEqual(cli.version_text(), plain, bad)


if __name__ == "__main__":
    unittest.main()
