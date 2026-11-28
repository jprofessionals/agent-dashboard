"""Operator-controlled project access; independent of HTTP and file state."""

import json
import re

from . import config, registry

# Dashboards listed per user and project in a capped-grant warning.
WARNING_LIMIT = 20


def is_multiuser(cfg):
    return cfg.get("access", {}).get("multiuser", False)


def owning_user(cfg, project_id):
    return cfg.get("projects", {}).get(project_id, {}).get("owning_user")


def project(cfg, project_id):
    settings = cfg.get("projects", {}).get(project_id, {})
    return {"id": project_id, "title": settings.get("title", project_id),
            "owningUser": settings.get("owning_user")}


def can_inspect_configuration(cfg, user):
    """Only unrestricted global writers may learn about hidden projects."""
    if not is_multiuser(cfg) or not isinstance(user, str):
        return False
    rules = cfg.get("access", {}).get("users", {}).get(user, {})
    return rules.get("default") == "write" and all(
        grant == "write" for section in ("projects", "dashboards")
        for grant in rules.get(section, {}).values())


def explain(cfg, user, dash_id):
    """(permission, source): exact dashboard > project > default.

    Unconfigured projects stay denied. Inherited write is the project owner's
    alone; anyone else needs an exact dashboard rule, so a project or default
    write grant gives them read ("capped").
    """
    if not is_multiuser(cfg):
        return "write", "single-user"
    try:
        project_id, _ = registry.parse_id(dash_id)
    except registry.RegistryError:
        return "none", "denied"
    users = cfg.get("access", {}).get("users", {})
    owner = owning_user(cfg, project_id)
    if not isinstance(user, str) or user not in users or owner not in users:
        return "none", "denied"
    rules = users[user]
    exact = rules.get("dashboards", {}).get(dash_id)
    if exact is not None:
        return exact, "dashboard"
    if project_id in rules.get("projects", {}):
        grant, source = rules["projects"][project_id], "project"
    else:
        grant, source = rules.get("default", "none"), "default"
    if grant == "write" and user != owner:
        return "read", "capped"
    return grant, source


def permission(cfg, user, dash_id):
    return explain(cfg, user, dash_id)[0]


def capped_grants(cfg, entries):
    """[(user, project, [dashboard ids])] for registered dashboards whose inherited write is capped."""
    groups = {}
    for user in sorted(cfg.get("access", {}).get("users", {})):
        for dash_id in sorted(entry["id"] for entry in entries):
            if explain(cfg, user, dash_id) == ("read", "capped"):
                groups.setdefault((user, dash_id.split("/")[0]), []).append(dash_id)
    return [(user, project, ids) for (user, project), ids in sorted(groups.items())]


def _toml_key(name):
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name, ensure_ascii=False)


NIX_KEYWORDS = {"assert", "else", "if", "in", "inherit", "let", "or", "rec", "then", "with"}


def _nix_attr(name):
    # A keyword is a valid user name but not a bare Nix attribute name.
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_'-]*", name) and name not in NIX_KEYWORDS:
        return name
    return json.dumps(name, ensure_ascii=False).replace("${", "\\${")


def capped_warning(user, project_id, dash_ids):
    """The operator's copy-paste fix for one capped_grants group; nothing applies it."""
    lines = [f"access: {user} no longer writes to {project_id} dashboards through a project or default",
             "grant; only listed dashboards are writable. To keep write, add:",
             f"  [access.users.{_toml_key(user)}.dashboards]"]
    for dash_id in dash_ids[:WARNING_LIMIT]:
        lines += [f'  "{dash_id}" = "write"',
                  f"  (Home Manager: services.agent-dashboard.settings.access.users.{_nix_attr(user)}"
                  f'.dashboards."{dash_id}" = "write";)']
    if len(dash_ids) > WARNING_LIMIT:
        lines.append(f"  ... and {len(dash_ids) - WARNING_LIMIT} more")
    return "\n".join(lines)


CADDY_HASH_PLACEHOLDER = "<hash from: caddy hash-password>"
IDENTITY_HEADER = "header_up X-Dashboard-User {http.auth.user.id}"


def _caddy_user(name):
    """(Caddyfile token, None), or (None, why) when Caddy would change or reject the name."""
    if ":" in name:
        return None, "HTTP basic auth user names cannot contain ':'"
    # Caddy expands {$VAR} even inside quotes, and keeps a backslash unless it escapes a quote.
    if "\\" in name or "{$" in name:
        return None, "Caddy would change a name containing '\\' or '{$'"
    if re.fullmatch(r"[A-Za-z0-9._@+-]+", name):
        return name, None
    return '"' + name.replace('"', '\\"') + '"', None


def snippet(dash_id, user, grant, new_user=False):
    """Operator text granting user an exact dashboard rule. Reads and writes nothing (#47)."""
    registry.parse_id(dash_id)
    config._name(user, "user")
    config._permission(grant, "grant")
    key, attr = _toml_key(user), _nix_attr(user)
    lines = [f"# {'New user' if new_user else 'User'} {user}: {grant} on {dash_id}. This command changed",
             "# nothing; the operator applies these lines and restarts the service.", "",
             "# Dashboard configuration (config.toml):"]
    if new_user:
        lines += [f"[access.users.{key}]", 'default = "read"', ""]
    lines += [f"[access.users.{key}.dashboards]", f'"{dash_id}" = "{grant}"', "",
              "# Or Home Manager:"]
    if new_user:
        lines += [f"services.agent-dashboard.settings.access.users.{attr} = {{",
                  '  default = "read";', f'  dashboards."{dash_id}" = "{grant}";', "};"]
    else:
        lines.append(f'services.agent-dashboard.settings.access.users.{attr}.dashboards."{dash_id}" = "{grant}";')
    if new_user:
        token, problem = _caddy_user(user)
        lines += ["", "# Caddy, in the authenticated route: the login name must equal the dashboard user."]
        if problem:
            lines.append(f"# Not printed: {problem}. Choose another user name.")
        else:
            lines += ["# The operator runs caddy hash-password and keeps the hash in Caddy's secret mechanism.",
                      "basic_auth {", f"\t{token} {CADDY_HASH_PLACEHOLDER}", "}"]
        lines += ["# Its reverse_proxy must overwrite the identity header:", IDENTITY_HEADER]
    return "\n".join(lines)


def can_resolve_conflicts(cfg, user, dash_id):
    if not is_multiuser(cfg):
        return True
    try:
        project_id, _ = registry.parse_id(dash_id)
    except registry.RegistryError:
        return False
    return permission(cfg, user, dash_id) == "write" and user == owning_user(cfg, project_id)
