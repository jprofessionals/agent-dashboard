# Agent profile: Codex CLI

How an operator can set up a Codex session for an agent that works on one
repository, and which parts of that setup Codex enforces. Everything here
comes from the reviewed research in
[docs/research/client-capabilities.md](../research/client-capabilities.md).
Nothing on this page was run as a profile. It is guidance for an operator,
not a tested or certified configuration.

| | |
| :- | :- |
| Client | Codex CLI `codex-cli 0.164.0` (`rust-v0.164.0`), released 2026-10-23 |
| Research | [client-capabilities.md](../research/client-capabilities.md), research date 2026-10-25 |
| Primary sources | [CX-APPR] [Agent approvals and security](https://learn.chatgpt.com/docs/agent-approvals-security), [CX-PERM] [Permission profiles](https://learn.chatgpt.com/docs/permissions) (Beta), [CX-SBX] [Sandboxing](https://learn.chatgpt.com/docs/sandboxing), [CX-CFG] [Config basics](https://learn.chatgpt.com/docs/config-file/config-basic), [CX-REF] [Config reference](https://learn.chatgpt.com/docs/config-file/config-reference), [CX-SCHEMA] [config schema at the tag](https://github.com/openai/codex/blob/rust-v0.164.0/codex-rs/core/config.schema.json), [CX-ENVSRC] env policy source at the tag ([protocol](https://github.com/openai/codex/blob/rust-v0.164.0/codex-rs/protocol/src/shell_environment.rs), [config](https://github.com/openai/codex/blob/rust-v0.164.0/codex-rs/config/src/shell_environment_policy.rs)), [CX-REL] [release notes](https://github.com/openai/codex/releases/tag/rust-v0.164.0) |

The Codex pages are undated and describe the current release (gap G8). A
newer Codex may change defaults; check the research again before relying on
this page with another version.

## Who applies this profile

- **agent-dashboard cannot enforce a profile.** It does not start, configure
  or inspect client sessions. The operator applies the profile.
- **A dashboard role or ACL proves nothing about the session.** A registered
  role, a goal or a web permission does not show that the agent behind it runs
  under this profile.
- **An ask-first instruction is not a security boundary.** A rule in a role's
  working instructions, such as asking before using the network, depends on
  the agent following it. Only what Codex, GitHub or an external boundary
  enforces is a boundary.
- **Agents never write access configuration, and they do not edit client
  profiles either.** Codex configuration, permission profiles and tokens
  belong to the operator.
- **Who creates and starts these sessions is not decided here.** That
  question (U2) stays open.

## Status labels

Each fact keeps the label it has in the research:

- `runtime-verified (Sn)`: a probe on codex-cli 0.164.0 showed it, through
  `codex sandbox` with no login. The probe ID points into the
  [sandbox probe log](../research/client-capabilities.md#codex-sandbox-probes).
  A probe shows what one sandboxed command can do, not what a logged-in
  session applies.
- `documented, not run`: an official source says so; nothing was run.
- `inference`: follows from documented or verified facts, but neither the
  sources nor a probe state it.
- `gap Gn`: not supported or not proven at this version, numbered as in the
  research's [gap list](../research/client-capabilities.md#gaps).

## Two sandbox systems: use permission profiles

Codex has two ways to describe the sandbox, and they cannot be combined
[CX-PERM]:

- the older `sandbox_mode` with `[sandbox_workspace_write]`, documented as
  stable (`documented, not run`; `codex sandbox` cannot run it, probe S0);
- **permission profiles**, `default_permissions` plus
  `[permissions.<name>]`, marked "Beta ... may change" (probed through
  `codex sandbox -P`, S1–S12).

If any loaded configuration layer sets `sandbox_mode`, or `--sandbox` is
passed, Codex uses the older settings. Only permission profiles can hide
files outside the project (gap G4), so the target below needs them. That makes
the profile depend on a Beta feature.

A permission profile is not the same thing as Codex's `-p/--profile` flag.
`-p <name>` layers a configuration file; a permission profile is a table that
`default_permissions` selects.

## The target and who enforces each part

The approved target has four parts. For each, this section separates what
Codex enforces once configured, what the operator must provision, and what
needs a boundary outside the client.

### 1. Writes only in the project worktree and `.dashboard/`

**Codex enforces, once configured:**

- Under `:workspace`, a write in the workspace succeeds and a write elsewhere
  in `/tmp` also succeeds (`runtime-verified`, S1, S2). Setting `":slash_tmp"`
  and `":tmpdir"` to `read` makes the outside write fail with
  `Read-only file system` while the workspace stays writable
  (`runtime-verified`, S3, S4).
- Inside writable roots, `.git` (including a resolved `gitdir:` target),
  `.agents`, `.codex` and `.aws` stay read-only. Adding a root does not lift
  this (`documented, not run`; `runtime-verified` for a plain `.git`
  directory, S12).
- Codex's own file edits follow the same sandbox and approval policy
  (`documented, not run`).

If `.dashboard/` is outside the session's working directory, it needs to be an
extra writable root: a per-path `write` rule in the permission profile, or
`--add-dir` / `sandbox_workspace_write.writable_roots` for the older system
(`documented, not run`). Whether `--add-dir` also applies to a permission
profile is not recorded in the research. Adding the folder opens everything in
it; the only way to limit it to one dashboard is to add that dashboard's
subfolder as the root (gap G11).

**Consequence (`inference`):** because `.git` stays read-only, `git commit`
inside the sandbox needs an approved escalation. What a session then needs was
not probed (gap G10).

**Operator provisions:** which worktree the session starts in (`-C/--cd`) and
which extra roots it gets.

**Needs an external boundary:** the sandbox covers the shell commands Codex
spawns and its file edits. A container or VM is the only boundary that also
covers hooks and MCP servers.

### 2. Full network by default, optional restriction

**Codex enforces, once configured:**

- The sandbox default is **off**. Under `:workspace`,
  `curl https://example.com` fails with `Could not resolve host`
  (`runtime-verified`, S5). "Full by default" is the opposite of the client's
  default, so the profile has to turn network on explicitly.
- **Open:** permission profile `network.enabled = true` gives unrestricted
  direct access; the same curl exits 0 (`runtime-verified`, S6, proxy off).
  For the older system, `[sandbox_workspace_write] network_access = true`
  (`documented, not run`).
- **Restricted:** network on plus the proxy, `network_proxy = true` under
  `[features]` and `domains = { "<host>" = "allow" | "deny" }` in the
  profile's network table (`documented, not run`). Deny wins. An active proxy
  with no allow entries blocks every external host. It also blocks local and
  private targets by default; allow-listing `localhost`, private IPs or Unix
  sockets, or setting `allow_local_binding = true`, re-opens them. With the
  network on and the proxy off, domain rules are not enforced.
- Web search (`web_search`) is a separate tool setting, not covered by these
  rules (`documented, not run`).

**Operator provisions:** the allow and deny lists, if the network is
restricted.

**Needs an external boundary:** Codex does not inspect TLS. A hard egress
policy needs a firewall or proxy outside the client.

### 3. No owner credentials or private files outside the project

**Restricting writes does not hide files.** A write-limited session can still
read whatever the sandbox does not deny.

**Codex enforces, once configured:**

- By default nothing is hidden. Under `:workspace`, `cat` of a dummy file
  outside the workspace prints its content (`runtime-verified`, S7). The older
  `sandbox_mode` documents no read restriction, so treat its reads as
  unrestricted (`documented, not run`).
- A permission profile with `":root" = "deny"` and `":minimal" = "read"`
  hides outside files: the same `cat` fails with `No such file or directory`,
  and the workspace stays writable (`runtime-verified`, S8b, S8c). Exact paths
  such as `"~/.ssh" = "deny"` and globs under `:workspace_roots` are also
  possible. Deny wins over equally specific allows. On Linux, glob matches are
  snapshotted when each sandboxed process starts (`documented, not run`).
- **The documented example breaks when Codex is installed under the home
  directory** (gap G12). With `:root` denied, the in-sandbox helper binary is
  unreadable and the command never runs (`runtime-verified`, S8a). The
  profile must re-open the Codex install path as `read` (S8b). That path
  differs per installation; for the npm install in the research it was the
  package folder `~/.npm-global/lib/node_modules/@openai/codex`.
- **Environment:** at this tag the defaults are `inherit = all` and
  `ignore_default_excludes = true`, so `*KEY*`, `*SECRET*` and `*TOKEN*`
  variables reach sandboxed commands. A fake token did (`runtime-verified`,
  S9), and so does `HOME` (S10). Setting
  `shell_environment_policy.ignore_default_excludes = false` removed it
  (`runtime-verified`, S11). `inherit = "core"` keeps only `PATH`, `SHELL`,
  `TMPDIR`, `TEMP`, `TMP`, `HOME`, `LANG`, `LC_ALL`, `LC_CTYPE`, `LOGNAME` and
  `USER` (`documented, not run`). The default excludes also match a GitHub
  token such as `GH_TOKEN` (`inference`), so a profile that removes tokens
  removes the operator-supplied one too unless it is passed back in (see
  part 4).

**Operator provisions:** a session home that holds no owner keys, other
repositories, Nix/Home Manager configuration or owner tokens. A separate
`CODEX_HOME` gives a separate configuration home (`documented, not run`), and
auth also uses `CODEX_HOME` (`codex exec --help` text, P8). The research saw
Codex derive its home from `$HOME` when `CODEX_HOME` is unset (P3).

**Needs an external boundary:** the reliable boundary is a separate OS user,
or a container or VM, whose home has none of the owner's files and whose
environment holds only the operator-supplied token. Codex documents its
sandbox as reducing risk, not as complete isolation.

### 4. A fine-grained GitHub token for one repository

**Codex enforces:** nothing about the token. It passes whatever arrives
through the launch environment or `shell_environment_policy.set`. Its network
rules cannot tell GitHub API scopes apart (gap G9).

**Operator provisions:** mint a fine-grained personal access token for one
repository with Issues, Contents and Pull requests (read and write) and no
Administration, Workflows or Secrets permissions. GitHub enforces the scope.
Keep the owner's `gh` login and keyring out of the session's home.

How the token reaches the sandbox (`documented, not run`): `set` injects
values after the exclusions, so it can pass a token that the default excludes
or `inherit = "core"` would drop. Include filters run after `set`, so an
injected token is dropped unless its name also matches an include filter. A
value written under `set` lives in that configuration file; keep that file out
of every repository (`inference`).

**Needs an external boundary:** none beyond GitHub. Neither Codex nor
agent-dashboard can prove which token a session uses.

## Set up a session

Configuration locations, in the research's terms [CX-CFG]:

| Location | Notes | Status |
| :- | :- | :- |
| `$CODEX_HOME/config.toml` (default `~/.codex/config.toml`) | User configuration; put the permission profile here | `documented, not run`; profiles there resolved by name in S3–S8 |
| `$CODEX_HOME/<name>.config.toml` | Layered over the user configuration by `-p <name>` | `documented, not run` (flag present, P6) |
| `/etc/codex/config.toml`, managed `requirements.toml` | System and managed layers | `documented, not run` |
| Project `.codex/config.toml` | Loaded only for projects the user configuration marks trusted (`[projects."<path>"] trust_level`). Whether it may set `sandbox_mode`, `default_permissions` or `[permissions.*]` is undocumented (gap G6), so do not put the profile there | `documented, not run` |
| `-c key=value` | Overrides any key for one launch | `documented, not run` (flag present, P6) |

An illustrative fragment for the profile's `$CODEX_HOME/config.toml`. Adapt
every placeholder. **This exact combination was never run**; the comments
give each line's status:

```toml
# Select the profile for sessions. documented, not run.
default_permissions = "agent"

[permissions.agent]
extends = ":workspace"

[permissions.agent.filesystem]
# Hide everything outside the workspace. runtime-verified with codex sandbox
# (S8b, S8c), where the lines below were split over two chained profiles.
":root" = "deny"
":minimal" = "read"
":tmpdir" = "deny"
":slash_tmp" = "deny"
# Re-open the Codex install path, or nothing runs (G12, S8a/S8b).
"<codex-install-path>" = "read"
# Extra writable root when .dashboard/ is outside the working directory.
# Per-path write rule: documented, not run.
"<main-checkout>/.dashboard" = "write"

[permissions.agent.network]
# Network on, no proxy: unrestricted direct access. runtime-verified (S6).
enabled = true

[shell_environment_policy]
# Pass only the core variables. documented, not run.
# This also drops GH_TOKEN; pass the operator's token back with
# shell_environment_policy.set (documented, not run), see part 4.
inherit = "core"
```

Launch options from the research:

| Option | Effect | Status |
| :- | :- | :- |
| `CODEX_HOME=<profile-home>` | Separate configuration and auth home | `documented, not run` |
| `-C/--cd <worktree>` | Working directory, and so the workspace root | flag present (P6), `documented, not run` |
| `--add-dir <dir>` | Extra writable root (documented for `workspace-write`) | flag present (P6), `documented, not run` |
| `-c default_permissions=<name>` | Select a permission profile for one launch; follows from `-c` overriding any key | `inference`, not run |
| `-p/--profile <name>` | Layer `$CODEX_HOME/<name>.config.toml` | flag present (P6), `documented, not run` |
| `-a/--ask-for-approval on-request\|never` | Approval policy (`approval_policy`; `untrusted` is retired) | flag present (P6), `documented, not run` |

Do not combine a permission profile with `-s/--sandbox` or `sandbox_mode` in
any layer: either one switches Codex to the older settings [CX-PERM]. Do not
use the `sandbox_permissions` example from `codex --help`; that key is not in
the schema at this tag (gap G7). `codex --help` also lists
`--dangerously-bypass-approvals-and-sandbox`, which a profile session should
not use; the research did not run it.

## Check what applies

`codex sandbox` runs one command under a named permission profile, with no
login and no model (`runtime-verified`, S1–S12). An operator can repeat the
research's probes against the profile's own `CODEX_HOME`, using a dummy file
and a fake token rather than real ones:

```sh
CODEX_HOME=<profile-home> codex sandbox -P agent -C <worktree> -- touch <worktree>/probe-ok
CODEX_HOME=<profile-home> codex sandbox -P agent -C <worktree> -- cat <dummy-file-outside-the-worktree>
CODEX_HOME=<profile-home> FAKE_TOKEN=x codex sandbox -P agent -C <worktree> -- printenv FAKE_TOKEN
```

If the fragment above behaves as the probes and documentation describe, the
first command succeeds, the second fails with `No such file or directory`
(as in S8b), and the third prints nothing and exits 1 (`inherit = "core"`
drops the variable; that line was not run). Remove the probe file afterwards.

Limits of this check:

- It shows what one sandboxed command can do. It does not show what a
  logged-in session applies, although the two should share the same profile
  resolution (gap G1).
- `-P` is required (S0), so it cannot check the older `sandbox_mode` path.
- `codex sandbox --help` lists `--include-managed-config` (P7). The research
  did not establish whether managed configuration applies without it, so the
  check may not reflect managed layers.
- `codex --version` confirms the version (P3). A machine can have more than one
  Codex install (P12); check which binary the launch command resolves.
- `codex doctor` was not run in the research, because its side effects are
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
- Under `":root" = "deny"`, those paths are hidden, and so is a CLI installed
  under the home directory, such as a uv install in `~/.local/bin`, for the
  same reason as G12. Data commands then fail inside the sandbox.
- `codex-watch` connects to the App Server socket under
  `$CODEX_HOME/app-server-control/`. An active network proxy blocks Unix
  sockets unless allow-listed, and the hiding profile hides `$CODEX_HOME`
  unless re-opened.
- The mechanisms the research names are per-path `read` and `write` rules,
  `--add-dir` and `writable_roots`. Each opens a whole folder, including other
  projects' registry entries.
- A session with a clean home, or a separate OS user, has its own
  `$XDG_STATE_HOME`. Its registrations would then not reach a dashboard
  service that reads the operator's registry.

How dashboard state should fit an isolated session is not decided here; it
belongs with U2.

## Gaps for Codex

From the research's [gap list](../research/client-capabilities.md#gaps):

- **G1:** Codex was checked one command at a time through `codex sandbox`; its
  `sandbox_mode` path, approvals and in-session behavior need a logged-in
  client and were not run.
- **G4:** no outside file is hidden by default (S7). Hiding depends on Beta
  permission profiles, which cannot be combined with `sandbox_mode`.
- **G5:** secrets in the environment pass through by default (S9).
- **G6:** undocumented whether a project `.codex/config.toml` may set sandbox
  keys; it loads only for trusted projects anyway.
- **G7:** the `sandbox_permissions` example in `--help` is not in the schema.
- **G8:** the documentation is current-only and undated.
- **G9:** the GitHub token's scope is outside the client.
- **G10:** what a session needs for `git commit` with a read-only `.git` was
  not probed.
- **G11:** an extra writable root opens the whole folder.
- **G12:** the documented `:root` deny example breaks when Codex is installed
  under `$HOME`; the profile must re-open the install path.
