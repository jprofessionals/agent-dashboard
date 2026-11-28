# Install and run Agent Dashboard

**Prerelease: 0.2.0rc7.** Install from a clone of the public GitHub repository
as described below. Like 0.2.0rc6, it was checked on Linux
only; macOS is unverified for it. Native service restart and upgrade
checks passed on earlier candidates and were not rerun on 0.2.0rc7; manual login
startup and macOS protected-folder behavior remain unverified. See the
[release notes](release-notes.md) for the remaining limitations.

This guide targets Linux and Apple Silicon macOS, using uv and Python 3.11 or
newer. Native Windows and WSL2 have not been certified. Nix users should keep
using their existing Home Manager deployment instead of installing a second
CLI or service.

## Install the CLI

**Already installed?** Check first with `command -v agent-dashboard`,
`agent-dashboard --version` and `agent-dashboard doctor`. If this version is
already installed, reuse it and skip to the service. If another version is
installed, follow [Upgrade, backup and uninstall](#upgrade-backup-and-uninstall).
If Nix manages it, or something already holds the service port, stop and sort
that out first: do not install a second CLI or start a second service.

Install uv using its [official instructions](https://docs.astral.sh/uv/getting-started/installation/).
Then clone the repository and install the release
tag. Clone it outside any project you want to use the dashboard in, and keep
the clone for upgrades. Do not install `main`: it carries unreleased changes and
can print the same version. The tag is `v0.2.0rc7`. A commit cannot contain its
own hash, so the tag's full commit is listed in the **Release artifacts** section
of the
[v0.2.0rc7 release page](https://github.com/jprofessionals/agent-dashboard/releases/tag/v0.2.0rc7).
Copy it into the `commit=` line; the install only runs when the checkout
matches it. An agent can read that section with
`gh release view v0.2.0rc7 --repo jprofessionals/agent-dashboard --json body`
when gh is signed in, and otherwise asks you to paste the commit:

```sh
git clone https://github.com/jprofessionals/agent-dashboard.git
cd agent-dashboard
git checkout v0.2.0rc7
commit=PASTE_THE_FULL_COMMIT_FROM_THE_RELEASE_PAGE
if [ "$(git rev-parse HEAD)" = "$commit" ]; then
  uv tool install --python 3.11 . &&
    uv tool update-shell
else
  echo "Not the v0.2.0rc7 commit. Stop and report it; do not install." >&2
fi
```

Open a new terminal after updating the shell. Run:

```sh
command -v agent-dashboard
agent-dashboard --version
agent-dashboard doctor
```

`agent-dashboard --version` prints the installed package version without reading
any dashboard files or calling the service. A Nix build from a clean flake
revision also prints its source commit; uv and wheel installs print the version
only. `doctor` reports the running service's version too and fails while it
differs, so a service left running after an upgrade shows up.

uv installs a persistent tool environment and exposes its commands through a
stable executable directory, normally `~/.local/bin`. Keep that directory on
PATH in the terminals that launch your agents. Do not use `uvx` for the service
or reply watchers. See [uv tools](https://docs.astral.sh/uv/concepts/tools/).

Before starting the service, `doctor` should fail its service check. Missing
Codex or Claude is a warning; install and authenticate whichever clients you
intend to use separately. Account credentials belong in the client's own
authentication flow.

## Choose configuration and state locations

Linux and macOS use the same paths:

| Data | Default location |
| --- | --- |
| Configuration | `~/.config/agent-dashboard/config.toml` |
| Registry and application state | `~/.local/state/agent-dashboard/` |
| Registered dashboard content | `<repository>/.dashboard/<name>/`, or an explicit `--dir` |

`XDG_CONFIG_HOME` and `XDG_STATE_HOME` override the first two roots. Set them
to absolute paths and use the same values for every CLI, agent and service.
macOS does not switch these paths to `Library/Application Support`.

With no config file, the service uses `127.0.0.1:8765` and local read/write
access. To choose another port, create the config directory and edit the file
without overwriting an existing configuration:

```sh
mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/agent-dashboard"
```

```toml
[server]
host = "127.0.0.1"
port = 8765
```

Start the service in one terminal and leave it running:

```sh
agent-dashboard serve
```

In another terminal, run `agent-dashboard doctor` again. Its service check
should now pass and report the same CLI/service version. Restart the service
after changing configuration. Store your chosen port in the config: a
`serve --port` override changes the listener while other CLI links still use
the configured port.

For an existing multiuser service, run `agent-dashboard doctor --user NAME`
with your configured dashboard user name. Without an explicit identity the
service check fails with guidance. Diagnostics never choose another user's
identity or make the capabilities endpoint public.

## Install the bundled agent skill

Choose either or both clients. These commands explicitly create the client
directories; `skill export` itself never creates directories.

Codex's documented personal skill root is
[`~/.agents/skills`](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills):

```sh
mkdir -p "$HOME/.agents/skills/dashboard"
agent-dashboard skill export --output "$HOME/.agents/skills/dashboard/SKILL.md"
```

Claude Code's documented personal skill root is
[`~/.claude/skills`](https://code.claude.com/docs/en/skills#choose-where-skills-load):

```sh
mkdir -p "$HOME/.claude/skills/dashboard"
agent-dashboard skill export --output "$HOME/.claude/skills/dashboard/SKILL.md"
```

For one project, export to `.agents/skills/dashboard/SKILL.md` or
`.claude/skills/dashboard/SKILL.md` inside that project instead. The
[README](../README.md#choose-a-scope) explains the scopes. Installing a skill does
not make every agent use it.

The exported file is a byte-for-byte copy. Its links to other documents are full
GitHub links pinned to this version's tag, so they open from the copy. Near its
top, the file also tells the agent how to read them with `gh`.

Export succeeds without rewriting an identical file. It refuses to replace a
different file. If you already have a dashboard skill, compare it with
`agent-dashboard skill export`, preserve local changes, and deliberately
replace the old copy when ready. Avoid installing duplicate dashboard skills
in multiple discovery locations. Start a fresh client session or ask an
existing session to read the updated skill explicitly.

## Check your setup with doctor

`agent-dashboard doctor` also gives setup advice. These lines are `ok` or `warn`,
never `fail`, so they do not change its exit status, and it edits nothing.

- **Git:** whether `.dashboard/` in the repository you run it from is ignored or
  already holds tracked files. It checks only that default folder: a custom `--dir`
  folder is checked by `register`. Outside a repository it skips this and says so.
- **Skill copies:** whether `.claude/skills/dashboard/SKILL.md` and
  `.agents/skills/dashboard/SKILL.md` exist in that repository and in your home
  directory, and whether they match the skill in this version. It names each location
  it examined and looks nowhere else. A copy that differs may be customized, so compare
  it with `agent-dashboard skill export`. Nothing replaces it for you.

This checks files, not whether agents load or use them. A matching file does not prove
a client loaded it, and a missing file does not prove that no plugin or managed
installation provides the skill. `doctor` does not read your instruction files, so a
clean result does not mean agents use the dashboard. The
[README](../README.md#use-it) says how to ask them to.

## Make a synthetic first dashboard

Run outside any client-data repository. This example uses an explicit folder
and requires no Git checkout:

```sh
mkdir -p "$HOME/agent-dashboard-demo"
agent-dashboard register --id demo/first-run --title "First dashboard" \
  --role orchestrator --goal "Verify installation and reply handling" \
  --dir "$HOME/agent-dashboard-demo"
```

Save this as `first-status.json` in your working directory:

```json
{
  "schema": 1,
  "title": "First dashboard",
  "needsYou": [{
    "id": "HELLO", "v": 1,
    "ask": "Did the first dashboard open?",
    "why": "Verify the reply path before using real project data.",
    "recommendation": "Yes",
    "options": [{"label": "Yes", "consequence": "The agent verifies and acknowledges the reply."}],
    "ifUnanswered": "The demonstration waits."
  }]
}
```

```sh
agent-dashboard status --id demo/first-run first-status.json
```

Open the URL printed by `register`. To test automatic replies, first start a normal local
Codex or Claude Code session with `agent-dashboard` on its PATH. Ask it:

> Use the dashboard skill with the existing dashboard demo/first-run. Check
> whether it is archived, read pending replies, then arm exactly one watcher
> for this session and finish your turn. When I answer HELLO, read the reply,
> acknowledge what you verified and publish the answered card. Stop the
> demonstration watcher when finished.

After the agent has armed its watcher, send **Yes** in the browser. The same
agent session should wake, read the reply and publish an acknowledgement.
Notification sent means delivery was attempted; it does not mean the agent
read or acted. Confirm the acknowledgement in the card thread. For a manual
check, use:

```sh
agent-dashboard pending --id demo/first-run --full
```

The agent owns acknowledgement and status publication. One session publishes
and acknowledges each dashboard.

**In a project.** From the root of its Git repository, use `<project>/first-run`
and leave out `--dir`. The data then lands in `.dashboard/first-run/`.
Registration does not edit ignore files, and nothing ignores that folder for you,
so keep it out of Git yourself. Check first, then add a local exclusion:

```sh
git ls-files .dashboard
printf '%s\n' .dashboard/ >> "$(git rev-parse --git-path info/exclude)"
```

If `git ls-files` prints anything, those files are already tracked and the
exclusion does not affect them, so decide what to do with them yourself. A local
exclusion stays on your machine and does not stop a forced add. A team can add
`.dashboard/` to `.gitignore` instead.

`register` warns on stderr when the folder it registers is not ignored by Git or
already holds tracked files, and names the folder and a next step. It checks the
folder you chose, including one given with `--dir`, and respects project, local and
global ignore rules. Registration still succeeds and nothing is changed for you.
Outside a repository, or when Git is missing or cannot answer, it says nothing.

For prepared grill-me interviews, **Save answer** stores input without waking
the agent. **Review answers now** requests review of that saved batch;
**Discuss** asks for clarification without answering the question. See the
[interview guide](https://github.com/jprofessionals/agent-dashboard/blob/main/docs/grill-me.md).

## Client lifecycle and recovery

The web service and browser do not keep an agent session alive. Codex delivery
uses the client's existing local App Server and the exact current thread ID.
Claude Code delivery uses a managed background Bash task. Follow section 4 of
the bundled skill for the commands and required launch surface.

Codex terminal detachment can leave the loaded thread and watcher running;
closing the terminal is not a reliable task-cancellation command. Use an
explicit watcher stop or retained dashboard archive when the task should end.
If the thread unloads or the client stops accepting input, automatic delivery
becomes unavailable. Claude's **Exit and stop tasks** stops managed watchers.
Other client shutdown/background modes remain subject to certification.

If delivery is unavailable, prompt the agent in its terminal to continue
`demo/first-run`, check archive state and read `pending --full` before acting.
Use the same published dashboard ID and registered folder. Re-arm one watcher
only after handling pending replies and checking its retained failure reason.
Do not start a separate Codex App Server to make arming succeed. A tool that
needs approval may require you to return to the client terminal.

## Optional user service

**Native start/stop, restart, port-conflict and upgrade checks passed on both
OSes; login startup and macOS protected-folder access remain unverified.** Stop
the foreground server before starting a user service. Existing Home Manager
users should use their managed unit instead. Use the stable executable path
printed by `command -v agent-dashboard`, and supply the same explicit XDG
roots as the foreground run.

### Linux (systemd user manager)

Create `~/.config/systemd/user/agent-dashboard.service` with the following
complete template. `%h` expands to the user's home directory. If uv uses a
different executable directory or you chose different XDG roots, substitute
those absolute paths, retaining quotes for paths containing spaces.

```ini
[Unit]
Description=Agent Dashboard

[Service]
Type=simple
ExecStart=%h/.local/bin/agent-dashboard serve
Environment="XDG_CONFIG_HOME=%h/.config"
Environment="XDG_STATE_HOME=%h/.local/state"
Restart=on-failure

[Install]
WantedBy=default.target
```

For an executable path containing spaces, quote the complete first argument
on `ExecStart`, for example `ExecStart="/home/Example User/.local/bin/agent-dashboard" serve`.

```sh
systemctl --user daemon-reload
systemctl --user enable --now agent-dashboard.service
systemctl --user status agent-dashboard.service
journalctl --user -u agent-dashboard.service -n 50
agent-dashboard doctor
```

Use `systemctl --user restart agent-dashboard.service` after upgrades/config
changes; `systemctl --user stop agent-dashboard.service` stops it. Login
startup depends on your user manager; enabling lingering is not part of this
guide. LAN sharing is separate and Linux-only, with systemd/Caddy prerequisites.

### macOS (LaunchAgent)

If replacing an existing Agent Dashboard LaunchAgent, list the existing files
with `find "$HOME/Library/LaunchAgents" -name '*agent-dashboard*.plist' -print`.
For each previous Agent Dashboard plist, run `launchctl bootout "gui/$(id -u)" /absolute/path/to/previous.plist`,
then move that plist outside `~/Library/LaunchAgents` before bootstrapping this
one. Otherwise the old agent can start again at login and compete for the port.

Create `~/Library/LaunchAgents/io.github.jprofessionals.agent-dashboard.plist` with the complete
template below. Replace every `/ABSOLUTE/...` placeholder: choose your stable
uv executable, XDG roots and log paths. Paths must be absolute; launchd does
not expand `~` or shell variables. XML-escape `&` as `&amp;` in paths. Spaces
remain literal inside each `<string>`.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>io.github.jprofessionals.agent-dashboard</string>
    <key>ProgramArguments</key>
    <array>
        <string>/ABSOLUTE/USER/HOME/.local/bin/agent-dashboard</string>
        <string>serve</string>
    </array>
    <key>EnvironmentVariables</key>
    <dict>
        <key>XDG_CONFIG_HOME</key>
        <string>/ABSOLUTE/CONFIG/ROOT</string>
        <key>XDG_STATE_HOME</key>
        <string>/ABSOLUTE/STATE/ROOT</string>
    </dict>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <dict>
        <key>SuccessfulExit</key>
        <false/>
    </dict>
    <key>StandardOutPath</key>
    <string>/ABSOLUTE/USER/HOME/Library/Logs/agent-dashboard.log</string>
    <key>StandardErrorPath</key>
    <string>/ABSOLUTE/USER/HOME/Library/Logs/agent-dashboard.error.log</string>
</dict>
</plist>
```

Create the chosen log directories before loading the agent. In a terminal in
your logged-in GUI session:

```sh
plutil -lint "$HOME/Library/LaunchAgents/io.github.jprofessionals.agent-dashboard.plist"
launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/io.github.jprofessionals.agent-dashboard.plist"
launchctl print "gui/$(id -u)/io.github.jprofessionals.agent-dashboard"
agent-dashboard doctor
```

Restart with `launchctl kickstart -k "gui/$(id -u)/io.github.jprofessionals.agent-dashboard"`.
Stop/unload with `launchctl bootout "gui/$(id -u)" "$HOME/Library/LaunchAgents/io.github.jprofessionals.agent-dashboard.plist"`.
Inspect the configured stdout/stderr logs if startup fails. An occupied port
can prevent startup while `doctor` reaches another process. A matching version
does not prove which service owns the port; check launchd state and logs too.
If macOS denies access to a project under Documents or another protected
folder, report the denied path and launch surface before changing privacy
permissions; native TCC behavior remains an open certification gate.

## Upgrade, backup and uninstall

Before changing the tool or Python interpreter, pause dashboard publishers,
stop the service and every watcher, and wait for in-flight writers to finish.
Keep direct CLI mutations paused too: status, replies, acknowledgements,
artifacts, registration and archive all write files.

Keep a quiescent backup of the selected configuration/state directories and
every distinct registered dashboard folder, including replies, acks,
attachments, artifacts and retained archives. Registry files map IDs to exact
canonical paths; copying only `~/.local/state/agent-dashboard` omits dashboard
content. Do not parse human `list` output by whitespace. A tested structured
inventory and restore procedure is still pending; this guide does not yet
provide a verified backup/restore recipe. Keep writers paused through
inventory, copy, restore and verification. On macOS, compare existing folders
with `os.path.samefile` when deduplicating paths that differ only by case.

After stopping writers, the service and watchers, fetch the new release tag
into your retained clone, check out that tag and reinstall from it. Take the
tag and its full commit from the release page; this example uses 0.2.0rc7.
The clone is on a detached tag rather than a branch, so `git pull` does not
apply. Replace the example path and the `commit=` value:

```sh
cd /absolute/path/to/agent-dashboard
git fetch --tags origin
git checkout v0.2.0rc7
commit=PASTE_THE_FULL_COMMIT_FROM_THE_RELEASE_PAGE
if [ "$(git rev-parse HEAD)" = "$commit" ]; then
  uv tool install --reinstall --python 3.11 .
else
  echo "Not the v0.2.0rc7 commit. Stop and report it; do not install." >&2
fi
```

Restart the service through its stable shim, check
`agent-dashboard --version`, run `doctor` (its service check fails while the
running service reports an older version), refresh the exported
skill after reviewing any differences, and re-arm one watcher per active
dashboard/session. A running process can retain old imported modules while
reading newly installed assets from disk. Replacing its Python interpreter
can also remove paths it still needs. Updating the installation does not
upgrade that running process; follow the stop-first sequence above. A
worker-version mismatch means stop and re-arm.

To uninstall, first stop the service and watchers. For systemd, disable the
unit with `systemctl --user disable --now agent-dashboard.service`, remove the
unit file you installed and run `systemctl --user daemon-reload`. For launchd,
boot out the agent using the command above and remove its plist to prevent
loading on next login. Then run:

```sh
uv tool uninstall agent-dashboard
```

Remove only skill copies you deliberately installed when you no longer need
them, including project copies, and any lines you added to a project's
`info/exclude`. Uninstalling the tool keeps configuration, registry, logs and dashboard
folders. Data deletion is a separate deliberate action.
