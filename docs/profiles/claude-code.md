# Agent profile: Claude Code

How an operator can set up a Claude Code session for an agent that works on
one repository, and which parts of that setup Claude Code enforces.
Everything here comes from the reviewed research in
[docs/research/client-capabilities.md](../research/client-capabilities.md).
Nothing on this page was run. It is guidance for an operator, not a tested or
certified configuration.

| | |
| :- | :- |
| Client | Claude Code 2.1.310, released 2026-10-23 |
| Research | [client-capabilities.md](../research/client-capabilities.md), research date 2026-10-25 |
| Primary sources | [CC-SBX] [Sandboxing](https://code.claude.com/docs/en/sandboxing), [CC-SET] [Settings files and precedence](https://code.claude.com/docs/en/settings), [CC-REF] [Settings reference](https://code.claude.com/docs/en/settings-reference), [CC-PERM] [Permissions](https://code.claude.com/docs/en/permissions), [CC-ENV] [Environment variables](https://code.claude.com/docs/en/env-vars), [CC-CLI] [CLI reference](https://code.claude.com/docs/en/cli-reference), [CC-LOG] [Changelog](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md) |

**Every Claude Code fact on this page is `documented, not run`**, apart from
the version and the list of flags in `claude --help` (P1, P5). Claude Code has
no standalone sandbox runner, so the research could not probe its sandbox
(gap G1). A newer Claude Code may change defaults; check the research again
before relying on this page with another version.

## Who applies this profile

- **agent-dashboard cannot enforce a profile.** It does not start, configure
  or inspect client sessions. The operator applies the profile.
- **A dashboard role or ACL proves nothing about the session.** A registered
  role, a goal or a web permission does not show that the agent behind it runs
  under this profile.
- **An ask-first instruction is not a security boundary.** A rule in a role's
  working instructions, such as asking before using the network, depends on
  the agent following it. Only what Claude Code, GitHub or an external
  boundary enforces is a boundary.
- **Agents never write access configuration, and they do not edit client
  profiles either.** Claude Code settings, launch flags and tokens belong to
  the operator.
- **Who creates and starts these sessions is not decided here.** That
  question (U2) stays open.

## Status labels

Each fact keeps the label it has in the research:

- `documented, not run`: an official source says so; nothing was run.
- `flag present (Pn)`: `claude --help` lists the flag (probe P5 in the
  [probe log](../research/client-capabilities.md#probe-log)); its effect is
  still `documented, not run`.
- `inference`: follows from documented facts, but no source states it.
- `gap Gn`: not supported or not proven at this version, numbered as in the
  research's [gap list](../research/client-capabilities.md#gaps).

## Two layers, and what the sandbox does not cover

Claude Code has two separate layers [CC-SET, CC-SBX]:

- **Permissions** (`permissions.allow/ask/deny`, `defaultMode`,
  `additionalDirectories`, `disableBypassPermissionsMode`,
  `blockReadsOutsideWorkingDirectories`) gate every tool before it runs.
- The **sandbox** (`sandbox.*`, bubblewrap and socat on Linux) is an OS
  boundary around **shell commands only**: Bash, PowerShell, Monitor and their
  children.

The sandbox is **off by default** (`sandbox.enabled: false`). If it cannot
start, commands run **unsandboxed** unless `sandbox.failIfUnavailable: true`.
Even when it runs, the file tools (Read, Edit, Write), WebFetch, WebSearch,
hooks, local MCP servers, LSP servers and the status line run **outside** it,
with the user's full access (gap G2).

## The target and who enforces each part

The approved target has four parts. For each, this section separates what
Claude Code enforces once configured, what the operator must provision, and
what needs a boundary outside the client.

### 1. Writes only in the project worktree and `.dashboard/`

**Claude Code enforces, once configured (`documented, not run`):**

- **Shell commands**, with the sandbox on and `failIfUnavailable: true`:
  writes go to the working directory, `$TMPDIR` (a per-user temp dir), added
  directories (`--add-dir`, `/add-dir`, `permissions.additionalDirectories`)
  and `sandbox.filesystem.allowWrite`. `$TMPDIR` stays writable.
- Protected paths stay write-denied even inside those: `.claude` settings,
  `.mcp.json`, `.git/hooks`, `.git/config`, shell rc files and `~/.claude`.
- In a linked git worktree, the main repository's shared `.git` is writable,
  except `hooks/` and `config`. That is a write outside the worktree which the
  target does not list.
- Set `allowUnsandboxedCommands: false`; otherwise Claude can ask to rerun a
  command unsandboxed. The research names this key without its parent object;
  look up its exact place in [CC-REF] before using it.
- **File tools** (Edit, Write): edits follow the permission mode and
  `Edit(...)` rules for the working directories. That is a permission rule,
  not an OS boundary.

If `.dashboard/` is outside the session's working directory, add it with
`--add-dir`, `--settings` or user-level `additionalDirectories`. Under
`blockReadsOutsideWorkingDirectories`, directories added only in repository
settings do not count. Adding the folder opens everything in it; the only way
to limit it to one dashboard is to add that dashboard's subfolder (gap G11).

**Operator provisions:** which worktree the session starts in and which extra
directories it gets, at user level or through `--settings`, not in the
repository (see [Settings a repository can change](#settings-a-repository-can-change)).

**Needs an external boundary:** hooks, MCP servers and the other processes
listed above are not covered. A container or VM is the only boundary that also
covers them.

### 2. Full network by default, optional restriction

**Claude Code enforces, once configured (`documented, not run`):**

- With the sandbox on there is **no direct route out**. A host-side proxy
  checks each hostname against `sandbox.network.allowedDomains` (empty by
  default) and `deniedDomains`. An unlisted host prompts, or is allowed or
  refused, depending on the permission mode.
- **Open:** a `WebFetch(domain:*)` allow rule pre-allows every host (v2.1.186
  and later). Even then only proxy-aware TCP gets through: UDP, QUIC, ICMP,
  plain `ssh` and most database drivers cannot connect. Inside the sandbox
  the network is therefore never fully open (gap G3).
- **Restricted:** `allowedDomains` plus `sandbox.network.strictAllowlist:
  true` (v2.1.219 and later). Only user settings, managed settings or
  `--settings` can set `strictAllowlist`, not a repository.
- **Off:** there is no documented key. `strictAllowlist: true` with an empty
  allow-list should refuse all sandboxed egress, but that is an inference
  from the docs (gap G3).
- WebFetch is never limited by `allowedDomains`; it follows its own
  permission rules.
- With the sandbox off, the client does not restrict shell network at all.

**Consequence (`inference`):** because plain `ssh` cannot connect from the
sandbox, Git access to GitHub from sandboxed commands has to use HTTPS, with
the token from part 4. How `git` and `gh` pick up that token is operator
setup the research does not cover.

**Operator provisions:** the allow and deny lists, if the network is
restricted.

**Needs an external boundary:** Claude Code does not inspect TLS by default,
and it documents domain fronting as a way around its allow-list. A hard egress
policy needs a firewall or proxy outside the client.

### 3. No owner credentials or private files outside the project

**Restricting writes does not hide files.** A write-limited session can still
read whatever is not blocked.

**Claude Code enforces, once configured (`documented, not run`):**

- **Reads are not restricted by default.** Sandboxed commands can read "most
  of the machine, including `~/.ssh` and `~/.aws/credentials`", and the Read
  tool reads outside the working directories according to the permission mode
  (gap G4).
- `permissions.blockReadsOutsideWorkingDirectories: true` (v2.1.257 and later)
  makes Read, Grep, Glob and LSP refuse paths outside the working directories
  in every mode. With the sandbox on, it also denies sandboxed commands
  `$HOME`, `/home`, `/root`, `/mnt`, `/media`, `/srv` and similar, then
  re-opens the working directories, the temp dir and needed parts of
  `~/.claude`. A `true` from any settings file applies, and a repository
  cannot lift it.
- **The read block re-opens the global Git configuration** to sandboxed
  commands (gap G13): `~/.gitconfig`; the `config`, `ignore` and
  `attributes` files under `$XDG_CONFIG_HOME/git`; and files those name
  through `[include]`, `[includeIf]`, `core.excludesFile` or
  `core.attributesFile`. Files named by a configuration file are not
  re-opened if the sandbox can write that configuration file. `~/.git-credentials`
  and `$XDG_CONFIG_HOME/git/credentials` stay blocked. A secret in a
  re-opened file, such as an `http.extraHeader` token, stays readable unless
  its path is in `sandbox.filesystem.denyRead`, which takes precedence. So
  either list each such path in `denyRead`, or run the session with a home
  that holds no owner Git configuration.
- `sandbox.filesystem.denyRead`, and `sandbox.credentials.files` with
  `deny`, block specific paths for sandboxed commands only. A `denyRead`
  entry does not stop the Read tool.
- **Environment:** sandboxed commands inherit Claude Code's environment,
  secrets included. `sandbox.credentials.envVars` with `mode: deny` unsets
  the named variables for sandboxed commands only. `mode: mask` needs
  `network.tlsTerminate`, which is experimental. `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`
  in the launch environment strips credentials from all subprocesses (Bash,
  hooks, stdio MCP), but deliberately **leaves `GH_TOKEN` and `GITHUB_TOKEN`
  in place**. There is no built-in credential deny list (gap G5). The
  research does not record the value shape of `credentials.envVars` or
  `credentials.files`; take it from [CC-SBX] "Protect credentials".
- None of these keys covers hooks, MCP servers, LSP, the status line or other
  processes outside the sandbox (gap G2).

**Operator provisions:** a launch environment that holds only the
operator-supplied token, and a session home without owner keys, other
repositories, Nix/Home Manager configuration or owner Git configuration.
`CLAUDE_CONFIG_DIR=<dir>` gives the session a separate configuration home
(`documented, not run`).

**Needs an external boundary:** the reliable boundary is a separate OS user,
or a container or VM, whose home has none of the owner's files and whose
environment holds only the operator-supplied token. Claude Code documents its
sandbox as reducing risk, not as complete isolation.

### 4. A fine-grained GitHub token for one repository

**Claude Code enforces:** nothing about the token. It passes through whatever
token is in the environment (the settings `env` block or the launch
environment). Its sandbox network rules cannot tell GitHub API scopes apart
(gap G9). `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` keeps `GH_TOKEN` and
`GITHUB_TOKEN`, so the scrub alone does not remove an owner token under
either name.

**Operator provisions:** mint a fine-grained personal access token for one
repository with Issues, Contents and Pull requests (read and write) and no
Administration, Workflows or Secrets permissions. GitHub enforces the scope.
Keep the owner's `gh` login and keyring out of the session's home.

**Needs an external boundary:** none beyond GitHub. Neither Claude Code nor
agent-dashboard can prove which token a session uses.

## Set up a session

### Where settings live

Precedence, highest first [CC-SET] (`documented, not run`):

1. managed settings;
2. `--settings <file-or-json>`;
3. `.claude/settings.local.json` in the project;
4. `.claude/settings.json` in the project;
5. `~/.claude/settings.json`, or `$CLAUDE_CONFIG_DIR/settings.json`.

Put the profile in the session's user settings (a dedicated
`CLAUDE_CONFIG_DIR`) or in a file passed with `--settings`.

### Settings a repository can change

A repository's `.claude/` settings are honored, with limits [CC-SET, CC-PERM,
CC-SBX] (`documented, not run`):

- `permissions.allow` rules and `additionalDirectories` there wait for the
  workspace trust dialog, and in `-p` mode without trust they are not used.
  `deny` and `ask` rules apply at once.
- A repository **cannot** set `sandbox.network.strictAllowlist`,
  `sandbox.filesystem.disabled`, `defaultMode: auto` or `bypassPermissions`,
  or `CLAUDE_CONFIG_DIR`.
- A repository **can** turn the sandbox on, add deny entries and turn on
  `blockReadsOutsideWorkingDirectories`.
- Unless managed settings require the sandbox, a repository **can widen it**
  with `excludedCommands`, `allowWrite` and `allowedDomains`.

The sandbox protects `.claude` settings from shell writes. The research does
not say whether file-tool edits to a repository's `.claude/settings.json` are
blocked, so a profile cannot assume that the repository's settings stay as the
operator reviewed them.

### Illustrative settings

An illustrative fragment for the session's settings file. Adapt every
placeholder. Key names come from the research; the research does not record
value shapes, so check each against [CC-REF]. **This was never run.**

```json
{
  "permissions": {
    "blockReadsOutsideWorkingDirectories": true,
    "additionalDirectories": ["<main-checkout>/.dashboard"],
    "allow": ["WebFetch(domain:*)"]
  },
  "sandbox": {
    "enabled": true,
    "failIfUnavailable": true,
    "filesystem": {
      "denyRead": ["<each-file-under-G13-that-holds-a-secret>"]
    }
  }
}
```

Not shown, because the research does not give their exact form:
`allowUnsandboxedCommands: false` (part 1), `sandbox.credentials.envVars` and
`credentials.files` (part 3), and `disableBypassPermissionsMode`. For a
restricted network, replace the `WebFetch(domain:*)` rule with
`sandbox.network.allowedDomains` and `strictAllowlist: true`, and give
WebFetch its own permission rules (part 2).

### Launch flags

| Flag or variable | Effect | Status |
| :- | :- | :- |
| `CLAUDE_CONFIG_DIR=<dir>` | Separate configuration home | `documented, not run` |
| `--settings <file-or-json>` | Adds a settings layer above project and user settings, below managed | flag present (P5), `documented, not run` |
| `--setting-sources user,project,local` | Settings sources to load; the research records only this value form | flag present (P5), `documented, not run` |
| `--permission-mode <mode>` | Starting permission mode (`acceptEdits`, `auto`, `bypassPermissions`, `manual`, `dontAsk`, `plan`) | flag present (P5), `documented, not run` |
| `--add-dir <dir>` | Extra working directory | flag present (P5), `documented, not run` |
| `--strict-mcp-config --mcp-config <file>` | MCP server configuration for the session; the research lists the flags without describing their effect. MCP servers run outside the sandbox | flag present (P5), `documented, not run` |

There is no named-profile flag: a profile is a settings file plus these flags
at launch. The research does not record whether leaving `project` out of
`--setting-sources` keeps a repository from widening the sandbox; see [CC-CLI]
before relying on it.

Not for this profile:

- `--restricted` (v2.1.248 and later) removes Bash and WebFetch and confines
  the file tools. That is too narrow for an agent that must run `git` and
  `gh`.
- `bypassPermissions` without `strictAllowlist` pre-allows every host. The
  research also lists `--dangerously-skip-permissions` (flag present, P5)
  without describing it. Neither was run.

## Check what applies

The research has no runtime check of Claude Code's sandbox (gap G1). What an
operator can do without claiming more than it shows:

- Run `claude --version` and compare it with 2.1.310 (P1). A machine can have
  more than one install (P12); check which binary the launch command
  resolves.
- Read every settings layer the session will load, in the order above:
  managed settings, the `--settings` file, the project's two files and the
  session's user settings. A repository layer can widen the sandbox; a `true`
  for `blockReadsOutsideWorkingDirectories` from any layer applies.
- Confirm `sandbox.failIfUnavailable: true`. Without it, commands run
  unsandboxed when the sandbox cannot start.
- The research names `/status`, `/permissions` and `/sandbox` as commands of
  a logged-in session. It did not run them and does not describe what they
  show.
- A one-off check inside the session, such as trying to read a dummy file
  placed outside the working directories, shows the result for that path in
  that session only. The research did not run such a check.
- `claude doctor` was not run in the research, because its side effects are
  unknown.

## agent-dashboard commands inside this profile

This section is `inference`: it combines this repository's documented paths
with the research. None of it was run.

- The CLI finds every dashboard through the registry at
  `$XDG_STATE_HOME/agent-dashboard/registry.d` (default `~/.local/state`).
  `register`, `relocate` and `archive` write there. Watcher outcomes live
  under `$XDG_STATE_HOME/agent-dashboard/watchers/`, delivery receipts under
  `$XDG_STATE_HOME/agent-dashboard/delivery/`, and `<project>/project-info`
  defaults to `$XDG_STATE_HOME/agent-dashboard/projects/`. `pending`, `wait`
  and `watch` write `inbox.json` in the dashboard folder.
- `watch` runs as managed background Bash, so it is a sandboxed command like
  the others.
- With `blockReadsOutsideWorkingDirectories`, sandboxed commands are denied
  `$HOME`, so those state paths are unreadable, and so is a CLI installed
  under the home directory, such as a uv install in `~/.local/bin`. Without
  the read block, the state paths are still not writable. Data commands then
  fail inside the sandbox.
- The mechanisms the research names are added directories (`--add-dir`,
  `additionalDirectories`) and `sandbox.filesystem.allowWrite`. Each opens a
  whole folder, including other projects' registry entries.
- A session with a clean home, or a separate OS user, has its own
  `$XDG_STATE_HOME`. Its registrations would then not reach a dashboard
  service that reads the operator's registry.

How dashboard state should fit an isolated session is not decided here; it
belongs with U2.

## Gaps for Claude Code

From the research's [gap list](../research/client-capabilities.md#gaps):

- **G1:** no runtime check of Claude Code's sandbox, and none inside a real
  session.
- **G2:** the sandbox covers shell commands only. File tools, WebFetch,
  hooks, local MCP servers, LSP and the status line run outside it.
- **G3:** no documented "network off" switch, and "open" is proxy-only TCP.
- **G4:** outside files are not hidden by default.
- **G5:** secrets in the environment pass through by default, and the scrub
  keeps GitHub tokens on purpose.
- **G9:** the GitHub token's scope is outside the client.
- **G11:** an extra writable directory opens the whole folder.
- **G13:** the read block re-opens the global Git configuration and the files
  it names to sandboxed commands.
