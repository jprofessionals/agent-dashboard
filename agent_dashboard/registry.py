"""The registry: one JSON file per dashboard, one folder per project.

Only the CLI writes it. The service only reads it.
"""

import json
import os
import re
import tempfile

from . import store

PART_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
METADATA_LIMITS = {"agentRole": 80, "goal": 2000}


class RegistryError(Exception):
    pass


def default_root():
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "agent-dashboard", "registry.d")


def parse_id(dash_id):
    parts = dash_id.split("/") if isinstance(dash_id, str) else []
    if len(parts) != 2 or not all(PART_RE.fullmatch(p) for p in parts):
        raise RegistryError(
            f"bad dashboard id {dash_id!r}: want <project>/<name>, each matching {PART_RE.pattern}"
        )
    return parts[0], parts[1]


def entry_path(root, dash_id):
    project, name = parse_id(dash_id)
    return os.path.join(root, project, name + ".json")


def _dump(entry):
    return json.dumps(entry, ensure_ascii=False, indent=1).encode("utf-8")


def _metadata_value(key, value):
    if not isinstance(value, str):
        raise RegistryError(f"{key} must be a nonempty Unicode string")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise RegistryError(f"{key} must be valid Unicode") from None
    value = value.strip()
    if not value or len(value) > METADATA_LIMITS[key]:
        raise RegistryError(f"{key} must contain 1 to {METADATA_LIMITS[key]} characters after trimming")
    return value


def _create(path, entry):
    """Put a new entry in place. FileExistsError if one exists: os.link never overwrites."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(_dump(entry))
            f.flush()
            os.fsync(f.fileno())
        os.link(tmp, path)
    finally:
        os.unlink(tmp)


def _check(entry, dash_id, path):
    ok = (
        isinstance(entry, dict)
        and entry.get("id") == dash_id
        and isinstance(entry.get("title"), str)
        and isinstance(entry.get("dir"), str)
        and os.path.isabs(entry["dir"])
    )
    if not ok:
        raise RegistryError(f"{path}: not a valid entry for {dash_id}")
    for key in METADATA_LIMITS:
        if key in entry:
            if _metadata_value(key, entry[key]) != entry[key]:
                raise RegistryError(f"{path}: {key} must be trimmed")


def get(root, dash_id):
    path = entry_path(root, dash_id)
    try:
        with open(path, encoding="utf-8") as f:
            entry = json.load(f)
    except FileNotFoundError:
        return None
    except ValueError as e:
        raise RegistryError(f"{path}: {e}") from None
    _check(entry, dash_id, path)
    return entry


def register(root, dash_id, title, folder, *, agent_role=None, goal=None):
    metadata = {key: _metadata_value(key, value)
                for key, value in (("agentRole", agent_role), ("goal", goal))
                if value is not None}
    folder = os.path.realpath(folder)
    path = entry_path(root, dash_id)
    entry = {"id": dash_id, "title": title, "dir": folder, "registered": store.now_iso()}
    entry.update(metadata)
    try:
        _create(path, entry)
        return entry, "created"
    except FileExistsError:
        pass
    with _project_lock(path):
        old = get(root, dash_id)
        if old is None:
            raise RegistryError(f"{dash_id} was archived while registering; run register again")
        if os.path.realpath(old["dir"]) != folder:
            raise RegistryError(
                f"{dash_id} is already registered for {old['dir']}; archive it first or pick another id"
            )
        # Same folder through another path (#4): store the canonical one so an old alias can go.
        entry = dict(old, title=title, dir=folder)
        entry.update(metadata)
        store.write_atomic(path, _dump(entry))
    return entry, "updated"


def _project_lock(path):
    """The lock every update of an existing entry holds, from its read to its write.

    write_atomic ends in os.replace, which would recreate an entry that archive
    unlinked a moment earlier. register (update), relocate and archive serialize
    on the project folder, so that cannot happen. Creation stays outside: os.link
    already refuses an existing id.
    """
    return store.folder_lock(os.path.dirname(path))


def archive(root, dash_id):
    path = entry_path(root, dash_id)
    if not os.path.isdir(os.path.dirname(path)):
        return False
    with _project_lock(path):
        try:
            os.unlink(path)
        except FileNotFoundError:
            return False
    return True


def _require_missing(dash_id, folder):
    """Only a path that is not there at all counts as missing (#5).

    A dangling symlink, a file or an unreadable parent is refused. A path under
    an unmounted volume is not there and so counts as missing; nothing is
    written to either place. This version has no rollback for a relocation:
    once the target exists, relocating back to the old path is refused, so
    treat the target as final.
    """
    try:
        os.lstat(folder)
    except FileNotFoundError:
        return
    except OSError as e:
        raise RegistryError(
            f"{dash_id}: cannot tell whether {folder} is missing ({e.strerror}); nothing changed"
        ) from None
    raise RegistryError(
        f"{dash_id}: {folder} still exists; relocate only replaces a missing folder"
    )


def relocate(root, dash_id, folder):
    """Point an entry whose folder is gone at the folder's new place (#5).

    Only "dir" changes. ID, title, registration time, metadata and fields this
    version does not know stay as they are. Neither folder is read or written.
    """
    path = entry_path(root, dash_id)
    given = os.path.normpath(os.path.abspath(folder))
    canonical = os.path.realpath(given)
    if canonical != given:
        raise RegistryError(f"{folder} has a symlink in its path; use the canonical path {canonical}")
    if not os.path.isdir(canonical):
        raise RegistryError(f"{canonical} is not a directory")
    registry_root = os.path.realpath(root)
    if os.path.commonpath([registry_root, canonical]) == registry_root:
        raise RegistryError(f"{canonical} is inside the registry {root}")
    if not os.path.isdir(os.path.dirname(path)):
        raise RegistryError(f"{dash_id} is not registered")
    # The registry root lock, outermost and taken only here: two relocations from
    # different projects must not land on one folder. register and archive never
    # take it, so there is no lock-order inversion.
    with store.folder_lock(registry_root), _project_lock(path):
        old = get(root, dash_id)
        if old is None:
            raise RegistryError(f"{dash_id} is not registered")
        _require_missing(dash_id, old["dir"])
        found, problems = entries(root)
        if problems:
            raise RegistryError("registry has unreadable entries; repair them first: " + "; ".join(problems))
        for other in found:
            if other["id"] == dash_id:
                continue
            taken = os.path.realpath(other["dir"]) == canonical
            if not taken and os.path.isdir(other["dir"]):
                taken = os.path.samefile(other["dir"], canonical)
            if taken:
                raise RegistryError(f"{canonical} is already registered for {other['id']}")
        entry = dict(old, dir=canonical)
        store.write_atomic(path, _dump(entry))
    return entry


def entries(root):
    """All readable entries, and a message for each broken one."""
    found, problems = [], []
    try:
        projects = sorted(os.listdir(root))
    except FileNotFoundError:
        return found, problems
    for project in projects:
        pdir = os.path.join(root, project)
        if not PART_RE.fullmatch(project) or not os.path.isdir(pdir):
            continue
        try:
            fnames = sorted(os.listdir(pdir))
        except OSError as e:
            problems.append(str(e))
            continue
        for fname in fnames:
            name = fname[:-5] if fname.endswith(".json") else ""
            if not PART_RE.fullmatch(name):
                continue
            try:
                entry = get(root, f"{project}/{name}")
            except (RegistryError, OSError) as e:
                problems.append(str(e))
                continue
            if entry is not None:
                found.append(entry)
    return found, problems


def visible(found):
    """Entries whose folder still exists. The others are hidden, never deleted."""
    return [e for e in found if os.path.isdir(e["dir"])]
