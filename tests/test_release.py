"""Source/release checks; not part of the isolated installed-runtime bundle."""

import ast
import importlib.util
from pathlib import Path
import plistlib
import re
import unittest

from agent_dashboard import __version__


ROOT = Path(__file__).resolve().parents[1]


def doc_pages():
    pages = [ROOT / "README.md", ROOT / "AGENTS.md", ROOT / "CHANGELOG.md",
             ROOT / "agent_dashboard" / "skill" / "SKILL.md"]
    return pages + sorted((ROOT / "docs").glob("**/*.md"))


def without_code(text):
    """Links and headings inside fences or inline code are examples, not targets."""
    return re.sub(r"`[^`\n]*`", "", re.sub(r"^ *```.*?^ *```", "", text, flags=re.S | re.M))


def anchors(path):
    """GitHub's heading anchors: lowercase, punctuation dropped, spaces to hyphens."""
    seen = {}
    text = re.sub(r"^ *```.*?^ *```", "", path.read_text(), flags=re.S | re.M)
    yield from re.findall(r'<a id="([^"]+)"></a>', text)
    for heading in re.findall(r"^#{1,6} +(.+?) *$", text, re.M):
        plain = re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", heading).replace("`", "").replace("*", "")
        slug = re.sub(r"[^\w\- ]", "", plain.lower()).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        yield slug if not count else f"{slug}-{count}"


class DocLinksTest(unittest.TestCase):
    # The Nix check deletes the source package to test the installed copy, so
    # SKILL.md and every link to it are only checkable in a source tree.
    @unittest.skipUnless((ROOT / "agent_dashboard").is_dir(), "source package not present")
    def test_relative_links_and_anchors_resolve(self):
        broken = []
        for page in doc_pages():
            for target in re.findall(r"\]\(([^)\s]+)\)", without_code(page.read_text())):
                # A link pinned to a tag must still name a real path and anchor here.
                pinned = re.match(r"https://github\.com/jprofessionals/agent-dashboard/blob/v[^/]+/(.+)", target)
                if pinned:
                    name, _, anchor = pinned[1].partition("#")
                    path = ROOT / name
                elif re.match(r"[a-z]+:", target):
                    continue
                else:
                    name, _, anchor = target.partition("#")
                    path = (page.parent / name).resolve() if name else page
                if not path.exists():
                    broken.append(f"{page.relative_to(ROOT)}: {target}")
                elif anchor and path.suffix == ".md" and anchor not in set(anchors(path)):
                    broken.append(f"{page.relative_to(ROOT)}: {target}")
        self.assertEqual(broken, [])

    def test_readme_names_no_version(self):
        # A release must not need a README change, so nothing in it names one.
        version = re.compile(r"\bv\d+\.\d+|(?<!\d)(?<!\d\.)\d+\.\d+\.\d+(?!\.?\d)")
        for text in ("v0.2.0rc5", "0.2.0rc5", "version 0.3.0."):
            self.assertRegex(text, version)
        self.assertNotRegex("http://127.0.0.1:8765/", version)
        readme = (ROOT / "README.md").read_text()
        self.assertNotIn(__version__, readme)
        self.assertNotRegex(readme, version)
        # Earlier published install steps look for this heading without gh.
        self.assertIn("\n## Current candidate\n", readme)
        # A reused clone lacks newer tags until it fetches them.
        flat = " ".join(readme.split())
        self.assertIn("run `git fetch --tags origin` and stop if it fails. Then "
                      "`git tag --sort=-creatordate` lists its tag first", flat)
        # Both prompts ask for the latest release and the steps file it carries.
        prompts = re.findall(r"```text\n(Install the latest release.*?)```", readme, re.S)
        self.assertEqual(len(prompts), 2)
        for prompt in prompts:
            flat = " ".join(prompt.split())
            self.assertIn("follow docs/agent-install.md from that release", flat)

    def test_install_guide_is_the_only_install_recipe(self):
        for name in ("README.md", "docs/release-notes.md", "docs/agent-install.md"):
            with self.subTest(page=name):
                text = (ROOT / name).read_text()
                self.assertNotIn("git clone", text)
                self.assertNotRegex(text, r"uv tool install +-")
        guide = (ROOT / "docs" / "install.md").read_text()
        self.assertIn("uv tool install --python", guide)
        # A tag cannot contain its own commit, so the recipe must not pin one.
        self.assertNotRegex(guide, r"commit=[0-9a-f]{40}")


class ReleaseTest(unittest.TestCase):
    def test_dist_bundle_includes_docs_read_by_bundled_tests(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("check_dist", root / "scripts" / "check_dist.py")
        check_dist = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check_dist)
        docs = [p.relative_to(root).as_posix() for p in root.glob("docs/**/*") if p.is_file()]
        literals = set()
        for module in root.glob("tests/test_*.py"):
            if module.name not in check_dist.EXCLUDED_TESTS:
                literals |= {node.value for node in ast.walk(ast.parse(module.read_text()))
                             if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        # Tests build these paths from components, so match the file name too.
        read = {doc for doc in docs if doc in literals or Path(doc).name in literals}
        self.assertEqual(read, set(check_dist.DOC_FIXTURES))

    def test_install_guide_embeds_current_service_templates(self):
        root = Path(__file__).resolve().parents[1]
        guide = (root / "docs" / "install.md").read_text()
        for language, relative in (("ini", "contrib/systemd/agent-dashboard.service"),
                                   ("xml", "contrib/launchd/agent-dashboard.plist")):
            with self.subTest(template=relative):
                blocks = re.findall(r"```" + language + r"\n(.*?)\n```", guide, re.S)
                self.assertIn((root / relative).read_text().rstrip("\n"), blocks)

    def test_nix_version_matches_package(self):
        source = Path(__file__).resolve().parents[1] / "nix" / "package.nix"
        self.assertEqual(re.search(r'version = "([^"]+)";', source.read_text())[1],
                         __version__)

    def test_launchd_template_parses(self):
        path = Path(__file__).resolve().parents[1] / "contrib" / "launchd" / "agent-dashboard.plist"
        # Substitute through plistlib so paths containing spaces and XML
        # metacharacters remain single argv values and well-formed XML.
        template = plistlib.loads(path.read_bytes())
        home = "/Users/Synthetic User & Co"
        template["ProgramArguments"][0] = home + "/.local/bin/agent-dashboard"
        template["EnvironmentVariables"] = {"XDG_CONFIG_HOME": home + "/Config Root",
                                             "XDG_STATE_HOME": home + "/State Root"}
        for key, name in (("StandardOutPath", "agent-dashboard.log"),
                          ("StandardErrorPath", "agent-dashboard.error.log")):
            template[key] = home + "/Library/Logs/" + name
        parsed = plistlib.loads(plistlib.dumps(template))
        self.assertEqual(parsed["ProgramArguments"], [home + "/.local/bin/agent-dashboard", "serve"])
        self.assertTrue(parsed["RunAtLoad"])
        self.assertEqual(parsed["KeepAlive"], {"SuccessfulExit": False})
        self.assertTrue(all(Path(value).is_absolute() for value in parsed["EnvironmentVariables"].values()))
        for key in ("StandardOutPath", "StandardErrorPath"):
            self.assertTrue(Path(parsed[key]).is_absolute())
        self.assertNotIn("~", repr(parsed))
