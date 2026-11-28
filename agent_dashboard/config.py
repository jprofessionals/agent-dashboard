"""User- or Nix-written config at $XDG_CONFIG_HOME/agent-dashboard/config.toml."""

import copy
import os
import tomllib
import unicodedata

from . import registry

DEFAULTS = {
    "server": {"host": "127.0.0.1", "port": 8765},
    "ui": {"stale_minutes": 15, "noack_minutes": 15},
    "projects": {},
    "access": {"multiuser": False, "users": {}},
}
TYPES = {
    ("server", "host"): str,
    ("server", "port"): int,
    ("ui", "stale_minutes"): int,
    ("ui", "noack_minutes"): int,
}


def config_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "agent-dashboard", "config.toml")


def load(path=None):
    path = path or config_path()
    cfg = copy.deepcopy(DEFAULTS)
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        return cfg
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"{path}: {e}") from None
    for (section, key), typ in TYPES.items():
        values = data.get(section)
        if not isinstance(values, dict) or key not in values:
            continue
        if type(values[key]) is not typ:
            raise ValueError(f"{path}: [{section}] {key} must be {typ.__name__}")
        cfg[section][key] = values[key]
    try:
        _load_access(cfg, data)
    except ValueError as e:
        raise ValueError(f"{path}: {e}") from None
    return cfg


def _table(value, label, allowed=None):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a table")
    if allowed is not None and value.keys() - allowed:
        raise ValueError(f"{label}: unknown keys {sorted(value.keys() - allowed)}")
    return value


def _name(value, label):
    if (not isinstance(value, str) or not value or value != value.strip()
            or any(unicodedata.category(c) in {"Cc", "Cs"} for c in value)):
        raise ValueError(f"{label} must be a nonempty, trimmed Unicode string without control characters")


def _project_id(value):
    if not isinstance(value, str) or not registry.PART_RE.fullmatch(value):
        raise ValueError(f"invalid project id {value!r}")


def _permission(value, label):
    if not isinstance(value, str) or value not in {"none", "read", "write"}:
        raise ValueError(f"{label}: permission must be none, read or write")


def _load_access(cfg, data):
    projects = _table(data.get("projects", {}), "projects")
    for project_id, values in projects.items():
        _project_id(project_id)
        _table(values, f"projects.{project_id}", {"title", "owning_user"})
        for key, value in values.items():
            _name(value, f"projects.{project_id}.{key}")
    access = _table(data.get("access", {}), "access", {"multiuser", "users"})
    if "multiuser" in access and type(access["multiuser"]) is not bool:
        raise ValueError("access.multiuser must be bool")
    users = _table(access.get("users", {}), "access.users")
    if users and "multiuser" not in access:
        raise ValueError("access.multiuser must be explicit when user rules are configured")
    for user, rules in users.items():
        _name(user, "access username")
        _table(rules, f"access.users.{user}", {"default", "projects", "dashboards"})
        if "default" in rules:
            _permission(rules["default"], f"access.users.{user}.default")
        for section in ("projects", "dashboards"):
            for key, value in _table(rules.get(section, {}), f"access.users.{user}.{section}").items():
                if section == "projects":
                    _project_id(key)
                else:
                    try:
                        registry.parse_id(key)
                    except registry.RegistryError as e:
                        raise ValueError(str(e)) from None
                _permission(value, f"access.users.{user}.{section}.{key}")
    if access.get("multiuser", False):
        for project_id, values in projects.items():
            owner = values.get("owning_user")
            if owner not in users:
                raise ValueError(f"projects.{project_id}.owning_user must name a configured user")
            rules = users[owner]
            if rules.get("projects", {}).get(project_id, rules.get("default", "none")) != "write":
                raise ValueError(f"owner {owner!r} requires project-wide write access to {project_id}")
            for dash_id, grant in rules.get("dashboards", {}).items():
                if dash_id.split("/")[0] == project_id and grant != "write":
                    raise ValueError(f"owner {owner!r} cannot reduce access to {dash_id}")
    cfg["projects"] = copy.deepcopy(projects)
    cfg["access"].update(copy.deepcopy(access))
