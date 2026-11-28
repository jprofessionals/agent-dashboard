"""Read-only setup diagnostics. They advise; they never edit anything or fail a command."""

from collections import namedtuple
import os
import subprocess

from . import skill_export, store

DATA_FILES = (store.STATUS, store.REPLIES, store.ACKS, store.INBOX)
# One probe per kind of data, so a rule such as `*.json` that hides only some of it still counts as a gap.
DATA_PROBES = (*DATA_FILES, os.path.join("attachments", "r-1", "file"), os.path.join("artifacts", "name", "file"))
SKILL_PATHS = (("Claude Code", os.path.join(".claude", "skills", "dashboard", "SKILL.md")),
               ("Codex", os.path.join(".agents", "skills", "dashboard", "SKILL.md")))

DataCheck = namedtuple("DataCheck", "folder pattern exclude ignored tracked")
SkillCopy = namedtuple("SkillCopy", "client scope path state")


def _git(folder, *args):
    """Return (exit code, stdout), or None when Git is missing or does not answer."""
    try:
        done = subprocess.run(["git", "-C", folder, *args], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.returncode, os.fsdecode(done.stdout)


def toplevel(folder):
    """Return the repository holding folder, or None outside Git or when Git cannot say."""
    found = _git(folder, "rev-parse", "--show-toplevel")
    return found[1].rstrip("\n") if found and found[0] == 0 else None


def check_data(start, below="."):
    """Check dashboard data at start/below, which need not exist below start.

    Return None for no repository, missing Git or any inconclusive answer: those
    are not setup problems, so callers stay quiet about them.
    """
    found = _git(start, "rev-parse", "--show-toplevel", "--show-prefix", "--git-path", "info/exclude")
    lines = found[1].splitlines() if found and found[0] == 0 else []
    if len(lines) != 3:
        return None
    top, prefix, exclude = lines
    in_repo = os.path.normpath(os.path.join(prefix, below))
    if in_repo == ".":
        pattern = None
    elif in_repo.split(os.sep)[0] == ".dashboard":
        pattern = ".dashboard/"
    else:
        pattern = f"/{in_repo}/"
    # --no-index: otherwise a tracked file reads as "not ignored" even with a rule,
    # and the two findings below could not be told apart.
    ignored = _git(start, "check-ignore", "--no-index", "--",
                   *(os.path.join(below, name) for name in DATA_PROBES))
    # At the top of a repository the other files are the project, not dashboard data.
    # Its own attachments/ or artifacts/ folder is too, so only the fixed files count there.
    tracked = _git(start, "ls-files", "-z", "--", *((below,) if pattern else DATA_FILES))
    exposed = _git(start, "ls-files", "--others", "--exclude-standard", "-z", "--", below) if pattern else (0, "")
    if (not ignored or ignored[0] not in (0, 1) or not tracked or tracked[0] != 0
            or not exposed or exposed[0] != 0):
        return None
    return DataCheck(folder=os.path.normpath(os.path.join(top, in_repo)), pattern=pattern,
                     exclude=os.path.normpath(os.path.join(start, exclude)),
                     ignored=len(ignored[1].splitlines()) == len(DATA_PROBES) and not exposed[1],
                     tracked=len(tracked[1].split("\0")) - 1)


def data_concerns(check):
    """Return one actionable sentence per problem found by check_data."""
    concerns = []
    if not check.ignored:
        if check.pattern:
            step = (f"To keep it out on this machine, add {check.pattern} to {check.exclude}. "
                    "To keep it out for a whole team, add it to .gitignore and commit that file instead.")
        else:
            step = ("This folder is the top of the repository, so an ignore line would hide the whole "
                    "project. Use a dashboard folder of its own, inside the repository or outside it.")
        concerns.append(f"dashboard data in {check.folder} is not ignored by Git, so it can be committed. "
                        f"{step} Nothing was changed.")
    if check.tracked:
        names = "" if check.pattern else " -- " + " ".join(DATA_FILES)
        concerns.append(f"{check.tracked} file(s) in {check.folder} are already tracked by Git, and ignore "
                        f"rules do not untrack them. List them with: git -C {check.folder} ls-files{names}. "
                        "Have a person decide whether they should stay. Nothing was changed.")
    return concerns


def skill_copies(top):
    """Compare only the documented skill locations with the bundled skill."""
    # Keyed by folder, so a repository at the home directory is not examined twice.
    scopes = {top: "this repository"} if top else {}
    scopes[os.path.expanduser("~")] = "personal"
    bundled = skill_export.bundled()
    copies = []
    for base, scope in scopes.items():
        for client, relative in SKILL_PATHS:
            path = os.path.join(base, relative)
            try:
                with open(path, "rb") as stream:
                    state = "matches" if stream.read() == bundled else "differs"
            except (FileNotFoundError, NotADirectoryError):
                state = "missing"
            except OSError:
                state = "unreadable"
            copies.append(SkillCopy(client, scope, path, state))
    return copies
