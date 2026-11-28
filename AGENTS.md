# Agent instructions

Start with [README.md](README.md). The agent protocol lives in
[agent_dashboard/skill/SKILL.md](agent_dashboard/skill/SKILL.md).

## Checks

```sh
python3 -m unittest discover -s tests -t . -v
nix flake check
```

Run the unit tests inside the venv from [docs/development.md](docs/development.md)
(`pip install -e .`): the suite imports `websockets`, so a bare system
`python3` fails. `nix flake check` runs the same suite against the installed
package and provides `node` for the Python/JS secret-pattern parity test; outside
Nix that test needs `node` on `PATH` and skips without it.

Nix sees only files git tracks: stage new files before running `nix` commands.
Develop against isolated `XDG_CONFIG_HOME`/`XDG_STATE_HOME` and a port other
than 8765, as shown in [docs/development.md](docs/development.md), so you never touch the
real registry, access configuration or running service.

## Invariants

- Data commands (`register`, `status`, `pending`, `ack`, ...) work on files
  only and never call the HTTP service, so they keep working when it is down.
  Only `doctor` and `dashboard-share` probe the running service.
- The service binds to loopback only, checks the Host header and sends a strict
  CSP. The frontend in `agent_dashboard/web/` is plain JS and CSS served as-is:
  no build step, no external scripts or stylesheets.
- Only the CLI writes the registry; the service reads it. Creation uses
  `os.link`, so two concurrent creates never clobber each other. Re-registering
  an ID for the same folder updates it in place and stores the canonical
  supplied path, so an obsolete alias such as a symlinked old checkout path can
  be removed; for another folder it is refused. `relocate` is the one
  exception: it changes only `dir`, and only while the registered folder is
  missing. `register` updates, `relocate` and `archive` hold `store.folder_lock`
  on the registry project folder, so a racing `archive` is never undone by a
  later `write_atomic`; `relocate` alone also holds it on the registry root, so
  two relocations never land on one folder.
- Change a dashboard folder only under `store.folder_lock`. New mutations go
  through `@store.writable`, which also refuses writes to an archived grill-me
  discussion.
- Replace whole files with `store.write_atomic` (temp file, fsync, rename).
  `replies.jsonl` and `acks.jsonl` are append-only logs (`store.append_jsonl`).
- A corrupt line in a JSONL log raises `store.CorruptLog`. Never skip it.
- Published artifact revisions are immutable; changed content is a new revision.
- `state.py` derives pending, stale and attention for both CLI and service.
  Change that logic there, not in one caller.
- The only third-party runtime dependency is `websockets`, for the Codex
  wake-up path. Keep everything else in the standard library.

## Changes

- Add tests in the matching `tests/test_*.py` (stdlib `unittest`).
- When behavior agents rely on changes, update `SKILL.md` in the same change,
  plus the README or `docs/` page that describes it.
- Add user-visible changes to `CHANGELOG.md`.
- Keep `.dashboard/` (local dashboard data) out of git.
