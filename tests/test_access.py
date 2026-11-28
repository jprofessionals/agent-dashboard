import unittest

from agent_dashboard import access, config


class AccessTest(unittest.TestCase):
    def setUp(self):
        self.cfg = {
            "access": {"multiuser": True, "users": {
                "owner": {"default": "write"},
                "viewer": {"default": "none", "projects": {"sample": "read"},
                           "dashboards": {"sample/private": "none", "sample/write": "write",
                                          "other/one": "read"}},
                "global": {"default": "write"},
            }},
            "projects": {"sample": {"owning_user": "owner", "title": "Sample"},
                         "other": {"owning_user": "owner"}},
        }

    def test_local_defaults_are_open(self):
        disabled = {"access": {"multiuser": False, "users": {"viewer": {"default": "none"}}}}
        for cfg in ({}, config.DEFAULTS, disabled):
            self.assertEqual(access.explain(cfg, None, "sample/main"), ("write", "single-user"))
            self.assertEqual(access.explain(cfg, "viewer", "malformed"), ("write", "single-user"))
            self.assertEqual(access.permission(cfg, None, "sample/main"), "write")
            self.assertTrue(access.can_resolve_conflicts(cfg, None, "sample/main"))
            self.assertFalse(access.is_multiuser(cfg))

    def test_dashboard_project_default_precedence_and_future_dashboards(self):
        expected = {"sample/future": ("read", "project"), "sample/private": ("none", "dashboard"),
                    "sample/write": ("write", "dashboard"), "other/one": ("read", "dashboard"),
                    "other/two": ("none", "default")}
        for dash_id, explained in expected.items():
            with self.subTest(dash_id=dash_id):
                self.assertEqual(access.explain(self.cfg, "viewer", dash_id), explained)
                self.assertEqual(access.permission(self.cfg, "viewer", dash_id), explained[0])
        self.assertEqual(access.explain(self.cfg, "owner", "sample/future"), ("write", "default"))
        self.cfg["access"]["users"]["owner"]["projects"] = {"sample": "write"}
        self.assertEqual(access.explain(self.cfg, "owner", "sample/future"), ("write", "project"))

    def test_inherited_write_is_capped_to_read_for_non_owners(self):
        # A non-owner's future dashboards are readable; write needs an exact rule.
        self.assertEqual(access.explain(self.cfg, "global", "sample/future"), ("read", "capped"))
        self.cfg["access"]["users"]["viewer"]["projects"]["sample"] = "write"
        self.assertEqual(access.explain(self.cfg, "viewer", "sample/new-registration"), ("read", "capped"))
        self.assertEqual(access.permission(self.cfg, "viewer", "sample/new-registration"), "read")
        self.assertEqual(access.explain(self.cfg, "viewer", "sample/write"), ("write", "dashboard"))
        self.assertEqual(access.explain(self.cfg, "viewer", "sample/private"), ("none", "dashboard"))
        rules = self.cfg["access"]["users"]["global"]
        rules["dashboards"] = {"sample/listed": "write", "sample/read": "read", "sample/hidden": "none"}
        for dash_id, explained in (("sample/listed", ("write", "dashboard")), ("sample/read", ("read", "dashboard")),
                                   ("sample/hidden", ("none", "dashboard")), ("sample/other", ("read", "capped"))):
            self.assertEqual(access.explain(self.cfg, "global", dash_id), explained)
        rules["projects"] = {"other": "none"}
        self.assertEqual(access.explain(self.cfg, "global", "other/main"), ("none", "project"))
        # Capping keeps the owner's rights and ruling authority, and the global writer's view of hidden projects.
        self.assertEqual(access.explain(self.cfg, "owner", "sample/future"), ("write", "default"))
        self.assertTrue(access.can_resolve_conflicts(self.cfg, "owner", "sample/future"))
        self.assertFalse(access.can_resolve_conflicts(self.cfg, "global", "sample/listed"))
        self.assertTrue(access.can_inspect_configuration(
            {"access": {"multiuser": True, "users": {"global": {"default": "write"}}}}, "global"))

    def test_unknown_identity_unconfigured_or_ownerless_project_denied(self):
        for user in (None, "unknown", "Owner", " owner", []):
            self.assertEqual(access.explain(self.cfg, user, "sample/main"), ("none", "denied"))
            self.assertEqual(access.permission(self.cfg, user, "sample/main"), "none")
        for project in ({}, {"title": "Ownerless"}, {"owning_user": "unknown"}):
            self.cfg["projects"]["ownerless"] = project
            self.assertEqual(access.explain(self.cfg, "global", "ownerless/main"), ("none", "denied"))
        for dash_id in ("unconfigured/main", "malformed", "sample/main/extra", "Sample/main", None):
            self.assertEqual(access.explain(self.cfg, "owner", dash_id), ("none", "denied"))
            self.assertEqual(access.permission(self.cfg, "global", dash_id), "none")

    def test_capped_grants_group_registered_dashboards_by_user_and_project(self):
        self.cfg["access"]["users"]["viewer"]["projects"]["sample"] = "write"
        entries = [{"id": i} for i in ("sample/write", "other/one", "sample/b", "other/two", "sample/a")]
        self.assertEqual(access.capped_grants(self.cfg, entries), [
            ("global", "other", ["other/one", "other/two"]),
            ("global", "sample", ["sample/a", "sample/b", "sample/write"]),
            ("viewer", "sample", ["sample/a", "sample/b"])])
        # Owners, exact rules, unconfigured projects and single-user mode report nothing.
        self.assertEqual(access.capped_grants(self.cfg, [{"id": "sample/write"}, {"id": "unconfigured/one"}]),
                         [("global", "sample", ["sample/write"])])
        self.cfg["access"]["multiuser"] = False
        self.assertEqual(access.capped_grants(self.cfg, entries), [])
        self.assertEqual(access.capped_grants(config.DEFAULTS, entries), [])

    def test_capped_warning_lists_twenty_dashboards_then_counts_the_rest(self):
        self.assertEqual(access.capped_warning("viewer", "sample", ["sample/a", "sample/b"]), '''\
access: viewer no longer writes to sample dashboards through a project or default
grant; only listed dashboards are writable. To keep write, add:
  [access.users.viewer.dashboards]
  "sample/a" = "write"
  (Home Manager: services.agent-dashboard.settings.access.users.viewer.dashboards."sample/a" = "write";)
  "sample/b" = "write"
  (Home Manager: services.agent-dashboard.settings.access.users.viewer.dashboards."sample/b" = "write";)''')
        ids = [f"sample/d{n:02}" for n in range(23)]
        lines = access.capped_warning("viewer", "sample", ids).splitlines()
        self.assertEqual(len(lines), 3 + 2 * 20 + 1)
        self.assertEqual(lines[-3:], ['  "sample/d19" = "write"', '  (Home Manager: services.agent-dashboard.settings'
                                      '.access.users.viewer.dashboards."sample/d19" = "write";)', "  ... and 3 more"])
        self.assertEqual(len(access.capped_warning("viewer", "sample", ids[:20]).splitlines()), 3 + 2 * 20)
        # Names that are not bare keys stay valid TOML and Nix when pasted.
        text = access.capped_warning("ana@example.com", "sample", ["sample/a"])
        self.assertIn('  [access.users."ana@example.com".dashboards]', text)
        self.assertIn('settings.access.users."ana@example.com".dashboards."sample/a"', text)
        self.assertIn('users."a\\${b}"', access.capped_warning("a${b}", "sample", ["sample/a"]))
        for keyword in ("if", "in", "or", "with"):
            text = access.capped_warning(keyword, "sample", ["sample/a"])
            self.assertIn(f"  [access.users.{keyword}.dashboards]", text)
            self.assertIn(f'settings.access.users."{keyword}".dashboards."sample/a"', text)

    def test_owner_authority_and_project_context(self):
        self.assertTrue(access.can_resolve_conflicts(self.cfg, "owner", "sample/main"))
        self.assertFalse(access.can_resolve_conflicts(self.cfg, "global", "sample/main"))
        self.assertFalse(access.can_resolve_conflicts(self.cfg, None, "sample/main"))
        self.assertEqual(access.owning_user(self.cfg, "sample"), "owner")
        self.assertEqual(access.project(self.cfg, "sample"),
                         {"id": "sample", "title": "Sample", "owningUser": "owner"})
        self.assertEqual(access.project(self.cfg, "missing"),
                         {"id": "missing", "title": "missing", "owningUser": None})


if __name__ == "__main__":
    unittest.main()
