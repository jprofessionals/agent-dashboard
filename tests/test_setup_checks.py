import contextlib
import copy
import hashlib
import io
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from agent_dashboard import cli, config, doctor, server, setup_checks, skill_export

CUSTOM_SKILL = b"CUSTOM-SKILL-MARKER\n"


def tree_digests(root):
    digests = {}
    for folder, _, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as stream:
                digests[path] = hashlib.sha256(stream.read()).hexdigest()
    return digests


@unittest.skipUnless(shutil.which("git"), "Git required (included in Nix checks)")
class SetupCheckCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        # Resolved, because Git reports real paths and macOS's /tmp is a symlink.
        self.root = os.path.realpath(self.tmp.name)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        self.home = os.path.join(self.root, "home")
        os.mkdir(self.home)
        # Git also reads ~/.config/git/ignore, so GIT_CONFIG_GLOBAL alone would not isolate these.
        env = {"HOME": self.home, "CODEX_HOME": self.root + "/codex",
               "XDG_CONFIG_HOME": self.root + "/xdg-config", "XDG_STATE_HOME": self.root + "/xdg-state",
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True, text=True).stdout

    def repo(self, name="repo"):
        path = os.path.join(self.root, name)
        os.makedirs(path)
        self.git(path, "init", "-q")
        return path

    def write(self, path, text="x\n"):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as stream:
            stream.write(text)


class RegisterWarningTest(SetupCheckCase):
    registered = 0

    def register(self, folder):
        # A new ID per call: one ID may not move to another folder.
        RegisterWarningTest.registered += 1
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["register", "--id", f"proj/n{RegisterWarningTest.registered}", "--title", "T",
                             "--role", "r", "--goal", "g", "--dir", folder])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("-> " + folder, out.getvalue())
        return err.getvalue()

    def test_unignored_data_warns_with_exact_folder_and_both_steps(self):
        repo = self.repo()
        folder = os.path.join(repo, ".dashboard", "work")
        err = self.register(folder)
        # Control: a real file there shows Git would pick the data up.
        self.write(os.path.join(folder, "status.json"))
        self.assertIn("?? .dashboard/", self.git(repo, "status", "--porcelain"))
        self.assertIn(f"dashboard data in {folder} is not ignored", err)
        self.assertIn(f"add .dashboard/ to {repo}/.git/info/exclude", err)
        self.assertIn("add it to .gitignore and commit that file", err)
        self.assertIn("Nothing was changed.", err)
        self.assertTrue(err.startswith("warning: proj/n"))

    def test_every_kind_of_ignore_rule_is_respected(self):
        project = self.repo("project")
        self.write(os.path.join(project, ".gitignore"), ".dashboard/\n")
        local = self.repo("local")
        self.write(os.path.join(local, ".git", "info", "exclude"), ".dashboard/\n")
        self.assertEqual(self.register(os.path.join(project, ".dashboard", "a")), "")
        self.assertEqual(self.register(os.path.join(local, ".dashboard", "a")), "")

        config_file = os.path.join(self.root, "global-config")
        excludes = os.path.join(self.root, "global-ignore")
        self.write(config_file, f"[core]\n\texcludesFile = {excludes}\n")
        self.write(excludes, ".dashboard/\n")
        configured = self.repo("configured")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": config_file}):
            self.assertEqual(self.register(os.path.join(configured, ".dashboard", "a")), "")

        default_global = self.repo("default-global")
        self.write(os.path.join(os.environ["XDG_CONFIG_HOME"], "git", "ignore"), ".dashboard/\n")
        self.assertEqual(self.register(os.path.join(default_global, ".dashboard", "a")), "")

    def test_rule_covering_only_some_data_still_warns(self):
        repo = self.repo()
        self.write(os.path.join(repo, ".gitignore"), "*.json\n")
        self.assertIn("is not ignored", self.register(os.path.join(repo, ".dashboard", "a")))

    def test_rules_for_the_log_files_alone_leave_attachments_exposed(self):
        repo = self.repo()
        self.write(os.path.join(repo, ".gitignore"), "*.json\n*.jsonl\n")
        folder = os.path.join(repo, ".dashboard", "a")
        self.write(os.path.join(folder, "attachments", "r-1", "note.txt"))
        # Control: Git really would pick this file up.
        self.assertIn("note.txt", self.git(repo, "ls-files", "--others", "--exclude-standard"))
        self.assertIn("is not ignored", self.register(folder))

    def test_rules_for_the_whole_folder_in_other_forms_stay_quiet(self):
        for name, rule in (("star", ".dashboard/*\n"), ("deep", ".dashboard/a/**\n")):
            with self.subTest(rule=rule):
                repo = self.repo(name)
                self.write(os.path.join(repo, ".gitignore"), rule)
                folder = os.path.join(repo, ".dashboard", "a")
                self.write(os.path.join(folder, "attachments", "r-1", "note.txt"))
                self.assertEqual(self.register(folder), "")

    def test_an_existing_unignored_file_counts_whatever_the_rules_hide(self):
        repo = self.repo()
        self.write(os.path.join(repo, ".gitignore"), "*.json\n*.jsonl\nattachments/\nartifacts/\n")
        folder = os.path.join(repo, ".dashboard", "a")
        self.assertEqual(self.register(folder), "")
        self.write(os.path.join(folder, "notes.txt"))
        self.assertIn("is not ignored", self.register(folder))

    def test_tracked_data_gets_its_own_explanation_and_stays_tracked(self):
        repo = self.repo()
        self.write(os.path.join(repo, ".gitignore"), ".dashboard/\n")
        folder = os.path.join(repo, ".dashboard", "a")
        self.write(os.path.join(folder, "status.json"))
        self.git(repo, "add", "-f", ".dashboard/a/status.json")
        self.git(repo, "commit", "-qm", "data")
        err = self.register(folder)
        self.assertNotIn("is not ignored", err)
        self.assertIn(f"1 file(s) in {folder} are already tracked", err)
        self.assertIn("ignore rules do not untrack them", err)
        self.assertIn(f"git -C {folder} ls-files", err)
        self.assertEqual(self.git(repo, "ls-files"), ".dashboard/a/status.json\n")

    def test_tracked_and_unignored_are_both_reported(self):
        repo = self.repo()
        folder = os.path.join(repo, ".dashboard", "a")
        self.write(os.path.join(folder, "status.json"))
        self.git(repo, "add", ".dashboard/a/status.json")
        err = self.register(folder)
        self.assertIn("is not ignored", err)
        self.assertIn("already tracked", err)

    def test_custom_folder_is_named_with_an_anchored_pattern(self):
        repo = self.repo()
        folder = os.path.join(repo, "notes", "dash")
        err = self.register(folder)
        self.assertIn(f"dashboard data in {folder} is not ignored", err)
        self.assertIn(f"add /notes/dash/ to {repo}/.git/info/exclude", err)

    def test_chosen_folder_decides_the_repository_not_the_caller(self):
        caller, other = self.repo("caller"), self.repo("other")
        self.write(os.path.join(caller, ".gitignore"), ".dashboard/\n")
        os.chdir(caller)
        err = self.register(os.path.join(other, ".dashboard", "a"))
        self.assertIn(f"{other}/.git/info/exclude", err)
        self.assertNotIn(caller, err)

    def test_folder_outside_git_is_silent_even_from_an_unignored_repository(self):
        os.chdir(self.repo())
        self.assertEqual(self.register(os.path.join(self.root, "plain", "a")), "")

    def test_repository_top_gets_no_ignore_pattern_and_no_tracked_alarm(self):
        repo = self.repo()
        self.write(os.path.join(repo, "code.py"))
        self.git(repo, "add", "code.py")
        err = self.register(repo)
        self.assertIn("top of the repository", err)
        self.assertNotIn(".git/info/exclude", err)
        self.assertNotIn("already tracked", err)

    def test_repository_top_still_reports_a_tracked_dashboard_log(self):
        repo = self.repo()
        self.write(os.path.join(repo, ".gitignore"), "*.json\n*.jsonl\n")
        self.write(os.path.join(repo, "code.py"))
        self.write(os.path.join(repo, "replies.jsonl"))
        self.git(repo, "add", "-f", "code.py", "replies.jsonl")
        err = self.register(repo)
        self.assertIn(f"1 file(s) in {repo} are already tracked", err)
        # The listing must name the dashboard files: a bare ls-files here would print the whole project.
        self.assertIn(f"git -C {repo} ls-files -- status.json replies.jsonl", err)
        self.assertEqual(self.git(repo, "ls-files", "--", "replies.jsonl"), "replies.jsonl\n")

    def test_following_the_local_step_clears_the_warning(self):
        repo = self.repo()
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "start")
        linked = os.path.join(self.root, "linked")
        self.git(repo, "worktree", "add", "-q", linked)
        for start, below in ((repo, ".dashboard/a"), (repo, "sub/dash"), (linked, "other/dash")):
            with self.subTest(start=start, below=below):
                folder = os.path.join(start, below)
                os.makedirs(folder)
                check = setup_checks.check_data(folder)
                self.assertFalse(check.ignored)
                with open(check.exclude, "a") as stream:
                    stream.write(check.pattern + "\n")
                self.assertEqual(setup_checks.data_concerns(setup_checks.check_data(folder)), [])

    def test_git_that_cannot_answer_never_fails_or_warns(self):
        repo = self.repo()
        folder = os.path.join(repo, ".dashboard", "a")
        with self.subTest("missing Git"), mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(self.register(folder), "")
        with self.subTest("timeout"), mock.patch.object(
                setup_checks.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 5)):
            self.assertEqual(self.register(folder), "")
        with self.subTest("check-ignore refuses"):
            real = setup_checks._git

            def refuse(start, *args):
                return (128, "") if args[0] == "check-ignore" else real(start, *args)
            with mock.patch.object(setup_checks, "_git", refuse):
                self.assertEqual(self.register(folder), "")
        with self.subTest("corrupt repository"):
            broken = os.path.join(self.root, "broken")
            self.write(os.path.join(broken, ".git"), "gitdir: nowhere\n")
            self.assertEqual(self.register(os.path.join(broken, ".dashboard", "a")), "")

    def test_register_stays_file_only_and_changes_nothing_in_git(self):
        repo = self.repo()
        self.write(os.path.join(repo, "code.py"))
        self.git(repo, "add", "code.py")
        self.git(repo, "commit", "-qm", "code")
        self.write(os.path.join(repo, ".gitignore"), "*.log\n")
        before = tree_digests(os.path.join(repo, ".git"))
        with open(os.path.join(repo, ".gitignore"), "rb") as stream:
            ignore = stream.read()
        status = self.git(repo, "status", "--porcelain")
        with mock.patch("http.client.HTTPConnection", side_effect=AssertionError("HTTP from register")):
            self.assertIn("is not ignored", self.register(os.path.join(repo, ".dashboard", "a")))
        self.assertEqual(tree_digests(os.path.join(repo, ".git")), before)
        with open(os.path.join(repo, ".gitignore"), "rb") as stream:
            self.assertEqual(stream.read(), ignore)
        self.assertEqual(self.git(repo, "status", "--porcelain"), status)


class DoctorSetupTest(SetupCheckCase):
    def setUp(self):
        super().setUp()
        self.cfg = copy.deepcopy(config.DEFAULTS)
        srv = server.make_server("127.0.0.1", 0, self.root + "/registry", self.cfg)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": .01}, daemon=True).start()
        self.cfg["server"]["port"] = srv.server_address[1]
        for patch in (mock.patch.object(doctor.config, "load", return_value=self.cfg),
                      mock.patch.object(doctor.shutil, "which", return_value=None),
                      mock.patch.object(doctor.sys, "argv", ["__main__.py"])):
            patch.start()
            self.addCleanup(patch.stop)

    def doctor(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli.main(["doctor"])
        return code, output.getvalue()

    def test_rules_for_the_log_files_alone_are_not_reported_as_ignored(self):
        repo = self.repo()
        self.write(os.path.join(repo, ".gitignore"), "*.json\n*.jsonl\n")
        self.write(os.path.join(repo, ".dashboard", "a", "attachments", "r-1", "note.txt"))
        os.chdir(repo)
        code, output = self.doctor()
        self.assertEqual(code, 0, output)
        self.assertIn(f"[warn] Git: dashboard data in {repo}/.dashboard is not ignored", output)
        self.assertNotIn("is ignored and none is tracked", output)

    def skill(self, base, client_folder, data=CUSTOM_SKILL):
        path = os.path.join(base, client_folder, "skills", "dashboard", "SKILL.md")
        os.makedirs(os.path.dirname(path))
        with open(path, "wb") as stream:
            stream.write(data)
        return path

    def test_unignored_repository_warns_without_changing_the_exit_status(self):
        repo = self.repo()
        os.chdir(repo)
        code, output = self.doctor()
        self.assertEqual(code, 0, output)
        self.assertIn(f"[warn] Git: dashboard data in {repo}/.dashboard is not ignored", output)
        self.assertIn(f"add .dashboard/ to {repo}/.git/info/exclude", output)

    def test_warning_does_not_hide_an_existing_failure(self):
        os.chdir(self.repo())
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.cfg["server"]["port"] = sock.getsockname()[1]
            code, output = self.doctor()
        self.assertEqual(code, 1)
        self.assertIn("[fail] Configured service unavailable", output)
        self.assertIn("[warn] Git:", output)

    def test_ignored_repository_is_ok_also_from_a_subfolder(self):
        repo = self.repo()
        self.write(os.path.join(repo, ".gitignore"), ".dashboard/\n")
        sub = os.path.join(repo, "src", "deep")
        os.makedirs(sub)
        os.chdir(sub)
        code, output = self.doctor()
        self.assertEqual(code, 0, output)
        self.assertIn(f"[ok] Git: dashboard data in {repo}/.dashboard is ignored", output)
        self.assertNotIn("[warn] Git:", output)

    def test_tracked_data_is_reported(self):
        repo = self.repo()
        self.write(os.path.join(repo, ".gitignore"), ".dashboard/\n")
        self.write(os.path.join(repo, ".dashboard", "a", "status.json"))
        self.git(repo, "add", "-f", ".dashboard/a/status.json")
        os.chdir(repo)
        code, output = self.doctor()
        self.assertEqual(code, 0, output)
        self.assertIn(f"[warn] Git: 1 file(s) in {repo}/.dashboard are already tracked", output)

    def test_outside_a_repository_the_repository_checks_are_skipped(self):
        code, output = self.doctor()
        self.assertEqual(code, 0, output)
        self.assertIn("[ok] Git ignore check skipped", output)
        self.assertIn("Project locations were not examined", output)
        self.assertNotIn(".git/info/exclude", output)

    def test_missing_git_is_skipped_too(self):
        os.chdir(self.repo())
        with mock.patch.dict(os.environ, {"PATH": ""}):
            code, output = self.doctor()
        self.assertEqual(code, 0, output)
        self.assertIn("[ok] Git ignore check skipped", output)

    def test_missing_copies_state_the_locations_and_their_limits(self):
        repo = self.repo()
        os.chdir(repo)
        code, output = self.doctor()
        self.assertEqual(code, 0, output)
        for path in (f"{repo}/.claude/skills/dashboard/SKILL.md", f"{repo}/.agents/skills/dashboard/SKILL.md",
                     "~/.claude/skills/dashboard/SKILL.md", "~/.agents/skills/dashboard/SKILL.md"):
            self.assertIn(path, output)
        self.assertIn("[warn] No skill copy at:", output)
        self.assertIn("agent-dashboard skill export --output", output)
        self.assertIn("does not prove that no plugin or managed installation", output)

    def test_a_good_result_never_claims_that_agents_use_the_dashboard(self):
        repo = self.repo()
        self.write(os.path.join(repo, ".gitignore"), ".dashboard/\n")
        path = os.path.join(repo, ".claude", "skills", "dashboard", "SKILL.md")
        os.makedirs(os.path.dirname(path))
        skill_export.export(path)
        os.chdir(repo)
        code, output = self.doctor()
        self.assertEqual(code, 0, output)
        self.assertIn(f"[ok] Skill for Claude Code, this repository: {path} matches", output)
        self.assertIn("checks files, not whether agents load or use them", output)
        self.assertIn("does not prove a client loaded it", output)
        self.assertIn("see Use it in the README", output)

    def test_one_copy_found_makes_the_missing_ones_only_informational(self):
        self.skill(self.home, ".agents", skill_export.bundled())
        code, output = self.doctor()
        self.assertEqual(code, 0, output)
        self.assertIn("[ok] Skill for Codex, personal: ~/.agents/skills/dashboard/SKILL.md matches", output)
        self.assertIn("[ok] No skill copy at: ~/.claude/skills/dashboard/SKILL.md", output)

    def test_customized_copy_is_left_alone_and_compared_not_replaced(self):
        repo = self.repo()
        path = self.skill(repo, ".agents")
        os.chdir(repo)
        code, output = self.doctor()
        self.assertEqual(code, 0, output)
        self.assertIn(f"[warn] Skill for Codex, this repository: {path} differs", output)
        self.assertIn("may be customized", output)
        self.assertIn("nothing replaces it for you", output)
        self.assertNotIn("CUSTOM-SKILL-MARKER", output)
        with open(path, "rb") as stream:
            self.assertEqual(stream.read(), CUSTOM_SKILL)

    def test_unreadable_copy_warns_without_failing(self):
        os.makedirs(os.path.join(self.home, ".claude", "skills", "dashboard", "SKILL.md"))
        code, output = self.doctor()
        self.assertEqual(code, 0, output)
        self.assertIn("[warn] Skill for Claude Code, personal: ~/.claude/skills/dashboard/SKILL.md could not be read",
                      output)

    def test_only_documented_locations_are_examined(self):
        self.skill(os.path.join(self.home, "other"), ".claude")
        self.write(os.path.join(self.home, "skills", "dashboard", "SKILL.md"))
        _, output = self.doctor()
        self.assertNotIn("~/other", output)
        self.assertNotIn("~/skills", output)
        self.assertEqual([copy.path for copy in setup_checks.skill_copies(None)],
                         [os.path.join(self.home, ".claude", "skills", "dashboard", "SKILL.md"),
                          os.path.join(self.home, ".agents", "skills", "dashboard", "SKILL.md")])

    def test_repository_at_home_is_examined_once(self):
        self.git(self.home, "init", "-q")
        copies = setup_checks.skill_copies(self.home)
        self.assertEqual(len(copies), 2)
        self.assertEqual({copy.scope for copy in copies}, {"personal"})

    def test_doctor_changes_nothing(self):
        repo = self.repo()
        path = self.skill(repo, ".claude")
        self.write(os.path.join(repo, ".gitignore"), "*.log\n")
        before = tree_digests(repo)
        status = self.git(repo, "status", "--porcelain")
        os.chdir(repo)
        self.doctor()
        self.assertEqual(tree_digests(repo), before)
        self.assertEqual(self.git(repo, "status", "--porcelain"), status)
        self.assertTrue(os.path.exists(path))
        self.assertFalse(os.path.exists(os.path.join(repo, ".dashboard")))


if __name__ == "__main__":
    unittest.main()
