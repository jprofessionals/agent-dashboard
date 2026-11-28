import os
import tempfile
import unittest
from unittest import mock

from agent_dashboard import config


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "config.toml")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, text):
        with open(self.path, "w") as f:
            f.write(text)

    def test_missing_file_gives_defaults(self):
        self.assertEqual(config.load(self.path), config.DEFAULTS)

    def test_values_override_defaults(self):
        self.write("[server]\nport = 8766\n")
        cfg = config.load(self.path)
        self.assertEqual(cfg["server"], {"host": "127.0.0.1", "port": 8766})
        self.assertEqual(cfg["ui"], {"stale_minutes": 15, "noack_minutes": 15})
        self.assertEqual(config.DEFAULTS["server"]["port"], 8765)

    def test_bad_toml_and_types(self):
        for text in ("[server\n", '[server]\nport = "x"\n', "[ui]\nstale_minutes = true\n"):
            self.write(text)
            with self.subTest(text=text), self.assertRaises(ValueError):
                config.load(self.path)

    def test_multiuser_nested_rules_and_owner(self):
        self.write('''[projects.sample]
title = "Sample"
owning_user = "owner"
[access]
multiuser = true
[access.users.owner]
default = "write"
[access.users.viewer]
projects = { sample = "read" }
dashboards = { "sample/future" = "write" }
''')
        cfg = config.load(self.path)
        self.assertEqual(cfg["projects"]["sample"]["owning_user"], "owner")
        self.assertEqual(cfg["access"]["users"]["viewer"]["dashboards"], {"sample/future": "write"})
        self.assertEqual(config.DEFAULTS["projects"], {})
        self.assertEqual(config.DEFAULTS["access"]["users"], {})

    def test_strict_access_and_project_schema(self):
        invalid = [
            'access = "bad"', 'projects = []',
            '[access]\nmultiuser = "true"', '[access]\nmultiUser = true',
            '[access]\nusers = []', '[access.users.owner]\ndefault = "write"',
            '[access]\nmultiuser = false\n[access.users.owner]\nextra = "write"',
            '[access]\nmultiuser = false\n[access.users.owner]\ndefault = "admin"',
            '[access]\nmultiuser = false\n[access.users.owner]\nprojects = []',
            '[access]\nmultiuser = false\n[access.users.owner.projects]\n"bad/project" = "read"',
            '[access]\nmultiuser = false\n[access.users.owner.dashboards]\n"missing-slash" = "read"',
            '[access]\nmultiuser = false\n[access.users." owner"]\ndefault = "write"',
            '[access]\nmultiuser = false\n[access.users."bad\\u0001name"]\ndefault = "write"',
            '[projects."bad/project"]\ntitle = "Bad"',
            '[projects.sample]\nowner = "owner"', '[projects.sample]\ntitle = 3',
            '[projects.sample]\nowning_user = " owner "',
        ]
        for value in invalid:
            with self.subTest(value=value):
                self.write(value)
                with self.assertRaises(ValueError):
                    config.load(self.path)

    def test_multiuser_owner_requires_project_wide_write_and_all_future_overrides(self):
        base = '[access]\nmultiuser = true\n[projects.sample]\n'
        invalid = [
            base + 'title = "Missing owner"',
            base + 'owning_user = "unknown"',
            base + 'owning_user = "owner"\n[access.users.owner]\ndefault = "read"',
            base + 'owning_user = "owner"\n[access.users.owner]\ndashboards = {"sample/main" = "write"}',
            base + 'owning_user = "owner"\n[access.users.owner]\ndefault = "write"\nprojects = {sample = "none"}',
        ]
        for grant in ("read", "none"):
            invalid.append(base + 'owning_user = "owner"\n[access.users.owner]\ndefault = "write"\n'
                           + f'dashboards = {{"sample/not-registered" = "{grant}"}}')
        for value in invalid:
            with self.subTest(value=value):
                self.write(value)
                with self.assertRaises(ValueError):
                    config.load(self.path)
        self.write(base + 'owning_user = "owner"\n[access.users.owner]\nprojects = {sample = "write"}\n'
                   + 'dashboards = {"other/future" = "none", "sample/future" = "write"}')
        self.assertTrue(config.load(self.path)["access"]["multiuser"])

    def test_local_project_metadata_and_explicit_disabled_rules(self):
        self.write('[projects.sample]\ntitle = "Sample"\n[access]\nmultiuser = false\n'
                   '[access.users.viewer]\ndefault = "none"')
        self.assertFalse(config.load(self.path)["access"]["multiuser"])

    def test_path_follows_xdg(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/x"}):
            self.assertEqual(config.config_path(), "/x/agent-dashboard/config.toml")


if __name__ == "__main__":
    unittest.main()
