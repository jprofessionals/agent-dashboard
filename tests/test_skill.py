import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from agent_dashboard import __version__, skill_export


class SkillExportTest(unittest.TestCase):
    def run_cli(self, *args):
        installed = os.environ.get("AGENT_DASHBOARD_INSTALLED_CLI")
        command = [installed] if installed else [sys.executable, "-m", "agent_dashboard"]
        return subprocess.run(command + ["skill", "export", *args], capture_output=True)

    def test_stdout_is_bundled_dashboard_skill(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith(b"---\nname: dashboard\n"))
        self.assertIn(b"## 5. Handle each reply", result.stdout)

    def test_output_creates_once_and_refuses_different_file(self):
        expected = self.run_cli().stdout
        self.assertTrue(expected)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "SKILL.md"
            result = self.run_cli("--output", str(path))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(path.read_bytes(), expected)
            before = path.stat()
            result = self.run_cli("--output", str(path))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(path.stat().st_mtime_ns, before.st_mtime_ns)
            self.assertEqual(path.stat().st_ino, before.st_ino)
            path.write_bytes(b"Keep these instructions")
            result = self.run_cli("--output", str(path))
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"refusing to overwrite", result.stderr)
            self.assertEqual(path.read_bytes(), b"Keep these instructions")

    def test_exported_copy_links_to_its_documents_at_this_version(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "SKILL.md"
            result = self.run_cli("--output", str(path))
            self.assertEqual(result.returncode, 0, result.stderr)
            text = path.read_text()
        flat = " ".join(text.split())
        self.assertIn('gh api "repos/jprofessionals/agent-dashboard/contents/<path>?ref=<tag>"', flat)
        self.assertIn("(source <commit>)", flat)
        # A relative link does not open from a copy, and one at another tag would
        # send the agent to documents from a different version. Links within the
        # file keep working.
        prose = re.sub(r"`[^`\n]*`", "", re.sub(r"^ *```.*?^ *```", "", text, flags=re.S | re.M))
        links = [target for target in re.findall(r"\]\(([^)\s]+)\)", prose) if not target.startswith("#")]
        self.assertTrue(links)
        base = f"https://github.com/jprofessionals/agent-dashboard/blob/v{__version__}/"
        self.assertEqual([link for link in links if not link.startswith(base)], [])

    def test_output_does_not_create_parent_directories(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp) / "client"
            result = self.run_cli("--output", str(parent / "SKILL.md"))
            self.assertEqual(result.returncode, 1)
            self.assertFalse(parent.exists())

    def test_failed_export_leaves_no_partial_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "SKILL.md"
            with mock.patch.object(skill_export.os, "fsync", side_effect=OSError("Synthetic disk failure")):
                with self.assertRaisesRegex(OSError, "Synthetic disk failure"):
                    skill_export.export(path)
            self.assertEqual(list(Path(temp).iterdir()), [])
            skill_export.export(path)
            self.assertTrue(path.read_bytes().startswith(b"---\nname: dashboard\n"))
