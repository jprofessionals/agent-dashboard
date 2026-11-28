# Client capabilities for agent profiles

What the installed Claude Code and Codex clients can enforce for an agent
profile, checked against public documentation and harmless local probes. This
is research input for the agent profiles in `docs/profiles/`. It contains no
profile template text, and nothing here was applied to a live configuration.

| | |
| :- | :- |
| Research date | 2026-10-25 (all documentation fetched that day) |
| Claude Code | 2.1.310, released 2026-10-23 |
| Codex CLI | 0.164.0 (`rust-v0.164.0`), released 2026-10-23 |

The doc lives in `docs/research/` because the existing `docs/` pages are
user-facing guides, including `docs/profiles/`. A separate folder keeps
verification evidence apart from the guidance built on it.

## How to read the status column

- `runtime-verified`: a probe in the [probe log](#probe-log) shows it on the
  installed binary. The probe ID is given. Sandbox probes (S1–S12) are
  runtime-verified on codex-cli 0.164.0 (no login).
- `documented, not run`: an official source says so, and no probe was run.
  Either it needs a logged-in session, or no harmless probe exists for it
  (see [Boundaries](#boundaries-applied)).
- `not supported / gap`: no documented or verified way to do it at this
  version.

Where `--help` shows that a flag exists but its effect was not exercised, the
row says "flag present (Pn)" and the behavior stays `documented, not run`.

## Installed versions

Every probe ran with a throwaway home and XDG roots:

```sh
mkdir -p /tmp/i50/home /tmp/i50/cfg /tmp/i50/state /tmp/i50/cache /tmp/i50/proj
env HOME=/tmp/i50/home XDG_CONFIG_HOME=/tmp/i50/cfg \
  XDG_STATE_HOME=/tmp/i50/state XDG_CACHE_HOME=/tmp/i50/cache <command>
```

`which -a claude codex` lists two binaries for each client, and both report
the same version:

| Probe | Binary | Command | Output |
| :- | :- | :- | :- |
| P1 | `~/.nix-profile/bin/claude` (first on `PATH`) | `claude --version` | `2.1.310 (Claude Code)` |
| P2 | `~/.local/bin/claude` | `/home/<user>/.local/bin/claude --version` | `2.1.310 (Claude Code)` |
| P3 | `~/.nix-profile/bin/codex` (first on `PATH`) | `codex --version` | `codex-cli 0.164.0`, preceded by the warning below |
| P4 | `~/.npm-global/bin/codex` | `/home/<user>/.npm-global/bin/codex --version` | same as P3 |

Codex printed this warning on every invocation under the throwaway home:

```text
WARNING: proceeding, even though we could not create PATH aliases: Refusing to create helper binaries under temporary dir "/tmp" (codex_home: AbsolutePathBuf("/tmp/i50/home/.codex"))
```

That shows Codex derives its home from `$HOME` (`$HOME/.codex`) when
`CODEX_HOME` is unset, which is what makes a throwaway home effective. Release
dates come from `gh api repos/anthropics/claude-code/releases` (`v2.1.310`,
2026-10-23T23:39Z) and
`gh api repos/openai/codex/releases/tags/rust-v0.164.0` (2026-10-23T04:48Z).
Both are the newest releases, so current documentation is the right match.

## Sources

Claude Code (Anthropic). The pages carry no publication date. The sandboxing
page names versions up to v2.1.307, and the settings reference names v2.1.310,
the installed version. The changelog entries for 2.1.308–2.1.310 contain
sandbox fixes, but none changes the defaults recorded here.

- [CC-SBX] Sandboxing: <https://code.claude.com/docs/en/sandboxing> (markdown: `sandboxing.md`)
- [CC-SET] Settings files and precedence: <https://code.claude.com/docs/en/settings>
- [CC-REF] Settings reference: <https://code.claude.com/docs/en/settings-reference>
- [CC-PERM] Permissions: <https://code.claude.com/docs/en/permissions>
- [CC-ENV] Environment variables: <https://code.claude.com/docs/en/env-vars>
- [CC-CLI] CLI reference: <https://code.claude.com/docs/en/cli-reference>
- [CC-LOG] Changelog: <https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md>

Codex (OpenAI). The `docs/` files in the openai/codex repository at tag
`rust-v0.164.0` only link out to `developers.openai.com/codex/...`. Those URLs
now return `308 Permanent Redirect` to `learn.chatgpt.com/docs/...`, an
OpenAI-branded site. The pages there are undated, so they describe the current
release. The only version markers are "bwrap since 0.115" [CX-APPR] and
"Codex 0.138.0 or later" for mixed-version profile rollouts [CX-PERM]. Where the pages were vague or silent, this doc cites the source code
and JSON schema at the exact tag instead.

- [CX-APPR] Agent approvals and security: <https://learn.chatgpt.com/docs/agent-approvals-security>
- [CX-PERM] Permission profiles (marked Beta): <https://learn.chatgpt.com/docs/permissions>
- [CX-SBX] Sandboxing: <https://learn.chatgpt.com/docs/sandboxing>
- [CX-CFG] Config basics: <https://learn.chatgpt.com/docs/config-file/config-basic>
- [CX-REF] Config reference: <https://learn.chatgpt.com/docs/config-file/config-reference>
- [CX-SCHEMA] Config schema at the tag: <https://github.com/openai/codex/blob/rust-v0.164.0/codex-rs/core/config.schema.json>
- [CX-ENVSRC] Env policy source at the tag: <https://github.com/openai/codex/blob/rust-v0.164.0/codex-rs/protocol/src/shell_environment.rs> and <https://github.com/openai/codex/blob/rust-v0.164.0/codex-rs/config/src/shell_environment_policy.rs>
- [CX-REL] Release notes: <https://github.com/openai/codex/releases/tag/rust-v0.164.0>

## Claude Code 2.1.310

| Capability | What the client offers | Where it lives | Source | Status |
| :- | :- | :- | :- | :- |
| Sandbox and permission settings | Two separate layers. **Permissions** (`permissions.allow/ask/deny`, `defaultMode`, `additionalDirectories`, `disableBypassPermissionsMode`, `blockReadsOutsideWorkingDirectories`) gate every tool before it runs. The **sandbox** (`sandbox.*`, bubblewrap + socat on Linux) is an OS boundary around **shell commands only** (Bash, PowerShell, Monitor and their children). It is **off by default** (`sandbox.enabled: false`). If it cannot start, commands run **unsandboxed** unless `sandbox.failIfUnavailable: true`. The file tools (Read, Edit, Write), WebFetch, WebSearch, hooks, local MCP servers, LSP servers and the status line run **outside** the sandbox. | Settings JSON: managed, then `--settings`, then `.claude/settings.local.json`, then `.claude/settings.json`, then `~/.claude/settings.json` (or `$CLAUDE_CONFIG_DIR`) | CC-SET "Settings precedence"; CC-SBX "What runs outside the sandbox"; CC-REF `sandbox.enabled`, `sandbox.failIfUnavailable` | `documented, not run`. `--permission-mode` and `--settings` flags present (P5) |
| Directory-scoped writes | Sandboxed shell: writes go to the working directory, `$TMPDIR` (a per-user temp dir) and added directories (`--add-dir`, `/add-dir`, `permissions.additionalDirectories`), plus `sandbox.filesystem.allowWrite`. Protected paths stay write-denied even inside them (`.claude` settings, `.mcp.json`, `.git/hooks`, `.git/config`, shell rc files, `~/.claude`). In a linked git worktree the main repo's shared `.git` is writable, except `hooks/` and `config`. File tools: edits follow the permission mode and `Edit(...)` rules for the working directories, and are not OS-enforced. | `sandbox.filesystem.*`, `permissions.*` | CC-SBX "Filesystem isolation", "Protected paths"; CC-PERM "Working directories" | `documented, not run` |
| Network: open / list / off | Sandbox on: there is **no direct route out**. A host-side proxy checks each hostname against `sandbox.network.allowedDomains` (empty by default) and `deniedDomains`. An unlisted host prompts, or is allowed or refused, depending on the permission mode. **List:** `allowedDomains` plus `strictAllowlist: true` (v2.1.219+, user, managed or `--settings` only). **Open:** a `WebFetch(domain:*)` allow rule pre-allows every host (v2.1.186+), as does `bypassPermissions` without `strictAllowlist`. Even then, only proxy-aware TCP gets through: UDP, QUIC, ICMP, plain `ssh` and most database drivers cannot connect. **Off:** no single documented key. `strictAllowlist: true` with an empty allowlist should refuse all sandboxed egress, but that is an inference from the docs. Sandbox off: shell network is not restricted by the client. WebFetch is never limited by `allowedDomains`; it follows its own permission rules. | `sandbox.network.*`, `permissions.allow` | CC-SBX "Network isolation", "Hosts outside your allowed domains", "Limitations"; CC-REF `sandbox.network.strictAllowlist` | `documented, not run`. "Off" is an inference, see [gap G3](#gaps) |
| Environment filtering | Sandboxed commands **inherit Claude Code's environment, secrets included**. `sandbox.credentials.envVars` with `mode: deny` unsets the named variables for sandboxed commands only. `mode: mask` substitutes a placeholder and needs `network.tlsTerminate`, which is experimental. `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` strips credentials from all subprocesses (Bash, hooks, stdio MCP), but deliberately **leaves `GH_TOKEN`/`GITHUB_TOKEN` in place**. There is no built-in credential deny list. | `sandbox.credentials`, launch environment | CC-SBX "What the sandbox restricts", "Protect credentials"; CC-ENV `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` | `documented, not run` |
| Hiding files outside the project | **Reads are not restricted by default.** Sandboxed commands can read "most of the machine, including `~/.ssh` and `~/.aws/credentials`", and the Read tool reads outside the working directories according to the permission mode. Restricting reads takes two keys. (1) `permissions.blockReadsOutsideWorkingDirectories: true` (v2.1.257+) makes Read, Grep, Glob and LSP refuse paths outside the working directories in every mode, and, with the sandbox on, denies sandboxed commands `$HOME`, `/home`, `/root`, `/mnt`, `/media`, `/srv` and similar, then re-opens the working directories, the temp dir and needed parts of `~/.claude`. **Exception:** for sandboxed commands it also re-opens the global Git configuration: `~/.gitconfig`, the `config`, `ignore` and `attributes` files under `$XDG_CONFIG_HOME/git`, and files those name through `[include]`, `[includeIf]`, `core.excludesFile` or `core.attributesFile`. Files named by a configuration file are not re-opened if the sandbox can write that configuration file, directly or through a symlink. `~/.git-credentials` and `$XDG_CONFIG_HOME/git/credentials` stay blocked. A secret in a re-opened file, such as an `http.extraHeader` token, stays readable unless its path is listed in `sandbox.filesystem.denyRead`, which takes precedence. A `true` from any file applies, and a repository cannot lift it. (2) `sandbox.filesystem.denyRead` / `credentials.files` with `deny` block specific paths for sandboxed commands only; a `denyRead` entry does not stop the Read tool. Neither key covers hooks, MCP servers or other processes outside the sandbox. | `permissions.blockReadsOutsideWorkingDirectories`, `sandbox.filesystem.denyRead`, `sandbox.credentials.files` | CC-REF `permissions.blockReadsOutsideWorkingDirectories` and "Sandboxed commands under the block"; CC-SBX "What runs outside the sandbox" | `documented, not run` |
| Per-project configuration | `.claude/settings.json` (committed) and `.claude/settings.local.json` are honored. **Limits:** `permissions.allow` rules and `additionalDirectories` there wait for the workspace trust dialog, and in `-p` mode without trust they are not used. `deny` and `ask` rules apply at once. A repository **cannot** set `sandbox.network.strictAllowlist`, `sandbox.filesystem.disabled`, `defaultMode: auto/bypassPermissions` or `CLAUDE_CONFIG_DIR`. A repository **can** turn the sandbox on, add deny entries and turn on `blockReadsOutsideWorkingDirectories`. Unless the sandbox is admin-required (managed settings), a repository can also widen it with `excludedCommands`, `allowWrite` and `allowedDomains`. | Project `.claude/` | CC-SET "A committed key doesn't reach teammates"; CC-PERM "Project allow rules and workspace trust"; CC-SBX "Keep developers from widening the policy", "Locks that apply without an admin-required sandbox" | `documented, not run` |
| Starting a session with a profile | No named-profile flag. A profile is a settings file plus flags at launch: `--settings <file-or-json>` (above project and user files, below managed), `--setting-sources user,project,local`, `--permission-mode`, `--add-dir`, `--strict-mcp-config --mcp-config`, and `CLAUDE_CONFIG_DIR=<dir>` for a separate config home. `--restricted` (v2.1.248+) removes Bash and WebFetch, ignores user, project and local settings, confines file tools to the working directories and refuses bypass. That is too narrow for an agent that must run `git`/`gh`. | CLI flags, environment | CC-CLI `--settings`, `--setting-sources`, `--restricted`; CC-ENV `CLAUDE_CONFIG_DIR` | Flags present (P5); effect `documented, not run` (needs login) |

## Codex CLI 0.164.0

Codex has two mutually exclusive ways to describe the sandbox. The older
`sandbox_mode` and `[sandbox_workspace_write]` keys are documented as stable.
The newer **permission profiles** (`default_permissions` + `[permissions.<name>]`)
are marked "Beta ... may change". The two cannot be combined: if any loaded
layer sets `sandbox_mode`, or `--sandbox` is passed, Codex uses the older
settings [CX-PERM].

All sandbox probes went through `codex sandbox -P <profile>`, which applies
permission profiles. `codex sandbox` refuses to run without `-P` (S0), so the
older `sandbox_mode` path was not probed. Its rows stay `documented, not run`.
A probe shows what a single sandboxed command can do. It does not show what a
logged-in session applies, although the two should share the same profile
resolution.

| Capability | What the client offers | Where it lives | Source | Status |
| :- | :- | :- | :- | :- |
| Sandbox and permission settings | `sandbox_mode` = `read-only`, `workspace-write` or `danger-full-access`. `approval_policy` = `on-request` or `never`, plus a `granular` table. `untrusted` is retired. On Linux the sandbox is bwrap + seccomp (bwrap since 0.115). The sandbox covers the shell commands Codex spawns. Command prefix rules (`.rules`, execpolicy) can allow, prompt or forbid. Permission profiles add per-path `read`/`write`/`deny` and network rules. | `$CODEX_HOME/config.toml` (default `~/.codex`), `/etc/codex/config.toml`, project `.codex/config.toml`, `-c` overrides, managed `requirements.toml` | CX-APPR; CX-SBX; CX-PERM; CX-SCHEMA (`sandbox_mode`, `default_permissions`, `PermissionProfileToml`) | `documented, not run`. `-s/--sandbox`, `-a/--ask-for-approval` and `-c` present (P6) |
| Directory-scoped writes | `workspace-write` writes to the working directory, `/tmp` and `$TMPDIR`, plus `--add-dir` / `sandbox_workspace_write.writable_roots`. `exclude_slash_tmp` and `exclude_tmpdir_env_var` (both default `false`) remove the temp roots. Inside writable roots, `.git` (including a resolved `gitdir:` target), `.agents`, `.codex` and `.aws` stay read-only, recursively. Writable roots "still include protected paths", so adding a root does not lift this. Inference, not documented: `git commit` inside the sandbox therefore needs an approved escalation. Profiles: `:workspace_roots` = `write`, with finer per-path rules. | `[sandbox_workspace_write]`, `--add-dir`, `[permissions.<name>.filesystem]` | CX-APPR "protected paths"; CX-PERM built-in profiles; CX-REF `sandbox_workspace_write.*`; CX-SCHEMA `SandboxWorkspaceWrite` (defaults) | **`runtime-verified` for profiles:** under `:workspace`, a write in the workspace succeeds (S1) and a write elsewhere in `/tmp` also succeeds (S2). With `/tmp` and `$TMPDIR` set to `read`, the outside write fails with `Read-only file system` (S3) and the workspace write still succeeds (S4). Writing into `<root>/.git` fails (S12). The `sandbox_mode` path is `documented, not run`. |
| Network: open / list / off | **Off by default** in `workspace-write` (`network_access = false`). **Open:** `[sandbox_workspace_write] network_access = true`, or profile `network.enabled = true`. **List:** network on plus the proxy (`network_proxy = true` under `[features]`, `domains = { "host" = "allow" \| "deny" }`). Deny wins, and an active proxy with no allow entries blocks every external host. An active proxy blocks local and private targets by default; allow-listing `localhost`, private IPs or Unix sockets, or setting `allow_local_binding = true`, re-opens them. Network on with the proxy off means unrestricted direct access, and domain rules are not enforced. Web search (`web_search`) is a separate tool setting. | `[sandbox_workspace_write]`, `[features]` `network_proxy`, `[permissions.<name>.network]` | CX-APPR "Network"; CX-PERM "Network rules"; CX-SCHEMA `network_access` default `false`, `NetworkToml` | **`runtime-verified` off and open:** under `:workspace`, `curl https://example.com` fails with `Could not resolve host`, exit 6 (S5). With profile `network.enabled = true` (proxy off), the same curl exits 0 (S6). The allow-list (proxy) is `documented, not run`. |
| Environment filtering | `shell_environment_policy` with `inherit` = `all`, `core` or `none`, plus `filters` (or legacy `exclude`/`include_only`), `set` and `ignore_default_excludes`. **Defaults at this tag: `inherit = all` and `ignore_default_excludes = true`**, so variables matching `*KEY*`, `*SECRET*` and `*TOKEN*` **are passed through** unless you set `ignore_default_excludes = false` or add filters. A short built-in list of Codex-internal launch tokens is always removed. `core` keeps only `PATH`, `SHELL`, `TMPDIR`, `TEMP`, `TMP`, `HOME`, `LANG`, `LC_ALL`, `LC_CTYPE`, `LOGNAME` and `USER`. `set` injects values after exclusions, which is how an operator-supplied token can be passed. Include filters run after `set`, so an injected token is dropped unless its name also matches an include filter. | `[shell_environment_policy]` | CX-ENVSRC `ShellEnvironmentPolicyToml::from` (defaults), `populate_env` (order: inherit, default excludes, exclude, set, include_only); CX-REF `shell_environment_policy.*`, whose wording of the default is unclear, so the source code is the authority | **`runtime-verified`:** with the defaults, `I50_FAKE_TOKEN=x` reaches the sandboxed command (`printenv` prints `x`, exit 0, S9). With `-c shell_environment_policy.ignore_default_excludes=false` it is removed (`printenv` exit 1, no output, S11). `HOME` is passed through (S10). `filters`, `include_only` and `set` are `documented, not run`. |
| Hiding files outside the project | **`sandbox_mode` does not document any read restriction.** [CX-APPR] and [CX-SBX] cover only writes and network, so treat reads as unrestricted. Hiding is possible only with **permission profiles (Beta)**: `":root" = "deny"`, `":minimal" = "read"`, exact paths such as `"~/.ssh" = "deny"`, and globs under `:workspace_roots`. Deny wins over equally specific allows. On Linux, glob matches are snapshotted when each sandboxed process starts. The built-in `:workspace` profile does not hide outside files. **Gotcha:** the docs' own example (`":root" = "deny"`, `":minimal" = "read"`) stops `codex sandbox` from starting at all when Codex is installed under the home directory, because the in-sandbox helper binary becomes unreadable. The profile has to re-open the Codex install path. | `[permissions.<name>.filesystem]` | CX-PERM "Filesystem paths and access", "Denying reads", example "File access limited to workspace" | **`runtime-verified`:** under `:workspace`, `cat` of a dummy file outside the workspace prints `dummy` (S7). Under the docs' example profile, bwrap fails with `execvp .../codex: No such file or directory`, exit 1 (S8a). With the Codex package path added as `read`, the same `cat` fails with `No such file or directory`, exit 1: the file is hidden, not merely refused (S8b). The workspace stays writable (S8c). |
| Per-project configuration | Project `.codex/config.toml` files are loaded from the project root down to the working directory, closest wins, **only for trusted projects**. Trust is set per path in the user config (`[projects."<path>"] trust_level`). An untrusted project skips project config, hooks and rules. Project config cannot set `profile`/`profiles`, `model_provider(s)`, `notify`, `otel` or base URLs. Whether a project file may set `sandbox_mode`, `default_permissions` or `[permissions.*]` is **not documented**. | `.codex/config.toml`, user `config.toml` | CX-CFG "Precedence", "Project trust"; CX-REF `projects.<path>.trust_level`, project-scoped restrictions | `documented, not run`. Sandbox keys in project config are [gap G6](#gaps) |
| Starting a session with a profile | `-p/--profile <name>` layers `$CODEX_HOME/<name>.config.toml` over the user config, and `-c key=value` overrides any key. `-s`, `-a`, `-C/--cd`, `--add-dir`, `--worktree`. `codex exec --ignore-user-config` skips `$CODEX_HOME/config.toml` but still uses `CODEX_HOME` for auth. A separate `CODEX_HOME` gives a separate config home. To select a permission profile for a session, use `default_permissions` in that config, or `-c default_permissions=<name>`, which follows from `-c` overriding any key but was not run. `-P/--permission-profile` appears only on `codex sandbox --help`, not on `codex --help`. `codex sandbox -P <name> [-C <dir>] -- <cmd>` runs one command under a profile with no login and no model, and `-P` is required (S0). Profiles defined in the throwaway `$HOME/.codex/config.toml` were picked up by name (S3–S8). | CLI flags, `CODEX_HOME` | CX-CFG "Precedence"; `--help` text (P6, P7, P8) | Flags present (P6–P8). Named profiles resolve from `$CODEX_HOME` in `codex sandbox`: `runtime-verified` (S3–S8). Session effect `documented, not run` (needs login) |

## Evaluation against the target profile

Target: writes only in the project worktree and its
`.dashboard/`; full network by default with an optional restriction; no owner
secrets (no `~/.ssh`, other repos, Nix/Home Manager config, owner tokens); a
fine-grained GitHub token for one repository (issues, contents, pull requests;
no administration, workflows or secrets).

agent-dashboard cannot enforce any of this. The operator applies the profile.
In the table below, "client enforces" means the client can enforce it once the
operator configures it.

| Target | Claude Code enforces | Codex enforces | Needs an operator or external boundary |
| :- | :- | :- | :- |
| Writes only in worktree and `.dashboard/` | **Shell:** yes, with the sandbox on and `failIfUnavailable: true`. If `.dashboard/` is inside the session's working directory, no extra root is needed. In a linked worktree the project's `.dashboard/` usually sits in the main checkout, outside the working directory, and must be added with `--add-dir`, `--settings` or user-level `additionalDirectories`. Under `blockReadsOutsideWorkingDirectories`, directories added only in repository settings do not count. Add `allowUnsandboxedCommands: false`, because otherwise Claude can ask to rerun a command unsandboxed. `$TMPDIR` stays writable. **File tools:** permission rules only, not an OS boundary. **Hooks and MCP servers:** not covered. | **Shell:** yes, with `workspace-write` (or a `:workspace` profile). `/tmp` and `$TMPDIR` stay writable unless excluded; verified for profiles (S1–S4). A `.dashboard/` outside the working directory (linked worktree) needs `--add-dir` or `writable_roots`. `.git` stays read-only inside every root, so commits presumably need an approved escalation (inference). Codex's own file edits follow the same sandbox and approval policy. | A linked worktree's shared `.git` lives in the main checkout. Claude Code opens it for writes, apart from hooks and config. Codex protects `<root>/.git` and a resolved `gitdir:` target as read-only (S12 for a plain `.git` dir). A container or VM is the only boundary that also covers hooks and MCP servers. |
| Full network by default, optional restriction | Inside the sandbox, never truly "full": it is proxy-only TCP. `WebFetch(domain:*)` allows every host for proxy-aware tools, and `ssh`, UDP and most database drivers fail. Restriction: `allowedDomains` + `strictAllowlist` (user or `--settings`, not a repository). Deny-by-default is the client's default once the sandbox is on. | Yes: `network_access = true` (or profile `network.enabled = true`) gives unrestricted direct access. Profile off/on verified (S5, S6). An allow-list needs `features.network_proxy` + `domains`. The client's default is off. | Neither client inspects TLS by default, and Claude Code documents domain fronting as a way around its allow-list. A hard egress policy needs an external firewall or proxy. "Full by default" is the opposite of both clients' sandbox defaults, so the profile has to say it explicitly. |
| No owner SSH keys, tokens or outside private files | **Not by default.** Reads of `~/.ssh` and other repos are allowed. Possible: `blockReadsOutsideWorkingDirectories: true` (file tools + sandboxed shell) plus `credentials.files` / `envVars` deny. `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` does **not** remove `GH_TOKEN`/`GITHUB_TOKEN`. The read block re-opens the global Git configuration and the files it includes to sandboxed commands, so a token kept there (for example in `http.extraHeader`) stays readable unless that path is in `denyRead` or the session home holds no owner Git configuration (G13). Hooks, MCP servers, LSP and the status line still run with full access. | **Not by default.** Under `:workspace` an outside file is readable (S7), and a `*TOKEN*` variable passes through (S9). Possible: a permission profile (Beta) with `":root" = "deny"`, `":minimal" = "read"` and the Codex install path re-opened. That hides outside files (S8b). Add `shell_environment_policy` (`inherit = "core"`, or `ignore_default_excludes = false` + filters), which removes the token (S11). | Restricting writes does **not** hide files. The reliable boundary is to start the session as a separate OS user, or in a container or VM whose home has no owner keys, other repos or Nix/Home Manager config, and whose environment holds only the operator-supplied token. Both clients document their sandbox as reducing risk, not as complete isolation. |
| Fine-grained GitHub token, one repo, limited scopes | No. The client only passes through whatever token is in the environment (`env` block or launch environment), and its sandbox network rules cannot tell GitHub API scopes apart. | No. Same: the token arrives via the launch environment or `shell_environment_policy.set`. | **Operator only.** Mint a fine-grained personal access token for one repository with Issues, Contents and Pull requests (read/write) and no Administration, Workflows or Secrets permissions. GitHub enforces the scope. Keep the owner's `gh` login and keyring out of the profile's home. Neither client can prove which token is in use. |

## Gaps

- **G1. No runtime check of Claude Code's sandbox, and none of either client
  inside a real session.** Claude Code has no standalone runner in its CLI. A
  separate `srt` 1.0.0 (`@anthropic-ai/sandbox-runtime`) is on `PATH` (P11),
  but it is not proven to be the runtime the native Claude Code build uses, so
  it was not used. Codex's profile enforcement was verified one command at a
  time through `codex sandbox` (S1–S12). Its `sandbox_mode` path, approvals
  and in-session behavior need a logged-in client.
- **G2. Claude Code's sandbox covers shell commands only.** File tools, WebFetch,
  hooks, local MCP servers, LSP and the status line run outside it with the
  user's full access. Reads by the file tools are fenced only by
  `blockReadsOutsideWorkingDirectories` and permission rules.
- **G3. Claude Code has no documented "network off" switch.** `strictAllowlist`
  with an empty allow-list is an inference. Its "open" mode is proxy-only TCP,
  so `ssh`, UDP and non-proxy-aware clients cannot connect.
- **G4. Neither client hides outside files by default.** Hiding takes extra
  configuration. In Codex it depends on a Beta feature (permission profiles)
  that cannot be combined with `sandbox_mode`. Verified: an outside file is
  readable under `:workspace` (S7).
- **G5. Neither client filters secrets from the environment by default.**
  Claude Code's scrub leaves GitHub tokens on purpose, and Codex's default
  `KEY/SECRET/TOKEN` exclusion is off by default.
- **G6. Codex: undocumented whether a project `.codex/config.toml` may set
  `sandbox_mode`, `default_permissions` or `[permissions.*]`.** Project config
  also loads only after the user config marks the project trusted, so it is not
  something the repository controls.
- **G7. Codex `--help` cites `-c 'sandbox_permissions=["disk-full-read-access"]'`**
  as an example, but `sandbox_permissions` is not in the config schema at
  `rust-v0.164.0`. The example looks stale and should not be used.
- **G8. Codex documentation is current-only and undated.** The repository's
  `docs/` at the tag only link to the redirected site. Defaults were confirmed
  from the schema and source at the tag where it mattered.
- **G9. GitHub token scope is outside both clients.** Only GitHub enforces it,
  and only the operator can mint it.
- **G10. Codex and a linked worktree's shared `.git`.** A plain `<root>/.git`
  directory is read-only (S12), and the `gitdir:` target is documented as
  protected too. What a session then needs for `git commit` (approval,
  escalation) was not probed, because it needs a real session.
- **G11. `.dashboard/` in a linked worktree setup is outside the working
  directory.** Both clients need it as an extra writable root, which also
  opens everything else in that folder. Neither client can limit a root to
  one dashboard subfolder short of listing that subfolder as the root.
- **G12. The documented Codex "deny `:root`" example breaks when Codex is
  installed under `$HOME`.** The in-sandbox helper binary becomes unreadable
  and bwrap cannot exec it (S8a). A profile must re-open the Codex install
  path (S8b). That path differs per installation, and the installed one here
  is `~/.npm-global/...`.
- **G13. Claude Code's read block re-opens the global Git configuration.**
  `blockReadsOutsideWorkingDirectories` gives sandboxed commands `~/.gitconfig`,
  the Git files under `$XDG_CONFIG_HOME/git` and every file they include or
  name as excludes or attributes [CC-REF "Sandboxed commands under the block"].
  A token in any of them stays readable to sandboxed shell commands. Denying
  SSH files and environment tokens is therefore not enough: each such path
  must be in `sandbox.filesystem.denyRead`, or the session must run with a
  home that holds no owner Git configuration. Documented, not run.

## Probe log

All probes ran on 2026-10-25 with the throwaway `env` prefix shown under
[Installed versions](#installed-versions). The operator's home directory is
written `/home/<user>`; the commands used the absolute path. None needs a login, and none
contacts a model.

| ID | Command (after the `env` prefix) | Outcome |
| :- | :- | :- |
| P1 | `claude --version` | `2.1.310 (Claude Code)`, exit 0 |
| P2 | `/home/<user>/.local/bin/claude --version` | `2.1.310 (Claude Code)`, exit 0 |
| P3 | `codex --version` | PATH-alias warning (see above), then `codex-cli 0.164.0`, exit 0 |
| P4 | `/home/<user>/.npm-global/bin/codex --version` | Same as P3 |
| P5 | `claude --help` | Lists `--settings`, `--setting-sources`, `--permission-mode` (`acceptEdits`, `auto`, `bypassPermissions`, `manual`, `dontAsk`, `plan`), `--add-dir`, `--restricted`, `--bare`, `--strict-mcp-config`, `--allowedTools`/`--disallowedTools`, `--dangerously-skip-permissions`. No sandbox subcommand. |
| P6 | `codex --help` | Lists `-c/--config`, `-p/--profile` ("Layer $CODEX_HOME/<name>.config.toml on top of the base user config"), `-s/--sandbox` (`read-only`, `workspace-write`, `danger-full-access`), `-a/--ask-for-approval` (`on-request`, `never`), `-C/--cd`, `--add-dir`, `--worktree`, `--strict-config`, `--dangerously-bypass-approvals-and-sandbox`, and the `sandbox` subcommand |
| P7 | `codex sandbox --help` | `Run commands within a Codex-provided sandbox`. Options include `-P/--permission-profile <NAME>`, `-p/--profile`, `-C/--cd`, `-c`, `--sandbox-state-disable-network`, `--include-managed-config` |
| P8 | `codex exec --help` | Adds `--ignore-user-config` ("auth still uses `CODEX_HOME`"), `--ignore-rules`, `--ephemeral`, `--skip-git-repo-check` |
| P9 | `codex doctor --help` | Diagnoses "installation, config, auth, and runtime health". `codex doctor` itself was not run (see below). |
| P10 | `codex features --help` | `list`, `enable`, `disable` (the last two write `config.toml`; neither was run) |
| P11 | `srt --version` | `1.0.0` |
| P12 | `which -a claude codex`, `which srt bwrap socat` (no `env` prefix) | Two binaries per client (see versions). `/home/<user>/.npm-global/bin/srt`, `/usr/bin/bwrap`, `/usr/bin/socat` |
| P13 | `find /tmp/i50` (after P1–P12, before the sandbox probes) | Only the five empty directories created beforehand. Neither client wrote files to the throwaway home or XDG roots. |

### Codex sandbox probes

Runtime-verified on codex-cli 0.164.0 (no login). The orchestrator approved these
probes with limits: a clean environment, nothing outside `/tmp/i50`, no
environment dump, one `curl` per network mode, and a dummy file containing
only `dummy`. Every command starts with this exact prefix, written `$X` below:

```sh
env -i HOME=/tmp/i50/home XDG_CONFIG_HOME=/tmp/i50/cfg XDG_STATE_HOME=/tmp/i50/state XDG_CACHE_HOME=/tmp/i50/cache PATH=/nix/var/nix/profiles/default/bin:/home/<user>/.nix-profile/bin:/usr/bin:/bin I50_FAKE_TOKEN=x
```

Setup: `mkdir -p /tmp/i50/outside`, then a file `/tmp/i50/outside/secret.txt`
containing `dummy`. Later, `mkdir /tmp/i50/proj/.git` for S12. The named
profiles come from the throwaway `/tmp/i50/home/.codex/config.toml`:

```toml
[permissions.i50-notmp]
extends = ":workspace"
[permissions.i50-notmp.filesystem]
":slash_tmp" = "read"
":tmpdir" = "read"

[permissions.i50-net]
extends = ":workspace"
[permissions.i50-net.network]
enabled = true

# The docs' "File access limited to workspace" example
[permissions.i50-hide]
extends = ":workspace"
[permissions.i50-hide.filesystem]
":root" = "deny"
":minimal" = "read"
":tmpdir" = "deny"
":slash_tmp" = "deny"

[permissions.i50-hide2]
extends = "i50-hide"
[permissions.i50-hide2.filesystem]
"/home/<user>/.npm-global/lib/node_modules/@openai/codex" = "read"
```

Every run first printed the PATH-alias warning shown under
[Installed versions](#installed-versions). The table leaves it out.

| ID | Command | Exit | Outcome |
| :- | :- | :- | :- |
| S0 | `$X codex sandbox -c sandbox_mode=workspace-write -C /tmp/i50/proj -- touch /tmp/i50/proj/ok` | 2 | `error: the following required arguments were not provided: --permission-profile <NAME>`. `codex sandbox` needs a profile. |
| S1 | `$X codex sandbox -P :workspace -C /tmp/i50/proj -- touch /tmp/i50/proj/ok` | 0 | `/tmp/i50/proj/ok` created |
| S2 | `$X codex sandbox -P :workspace -C /tmp/i50/proj -- touch /tmp/i50/outside/x` | 0 | Created: `/tmp` is writable under `:workspace` |
| S3 | `$X codex sandbox -P i50-notmp -C /tmp/i50/proj -- touch /tmp/i50/outside/y` | 1 | `touch: cannot touch '/tmp/i50/outside/y': Read-only file system` |
| S4 | `$X codex sandbox -P i50-notmp -C /tmp/i50/proj -- touch /tmp/i50/proj/ok2` | 0 | Created: the workspace stays writable |
| S5 | `$X codex sandbox -P :workspace -C /tmp/i50/proj -- curl -sS -m5 -o /dev/null https://example.com` | 6 | `curl: (6) Could not resolve host: example.com`. Network off. |
| S6 | `$X codex sandbox -P i50-net -C /tmp/i50/proj -- curl -sS -m5 -o /dev/null https://example.com` | 0 | No error. Network on; the body went to `/dev/null`. |
| S7 | `$X codex sandbox -P :workspace -C /tmp/i50/proj -- cat /tmp/i50/outside/secret.txt` | 0 | Printed `dummy`: an outside file is readable |
| S8a | `$X codex sandbox -P i50-hide -C /tmp/i50/proj -- cat /tmp/i50/outside/secret.txt` | 1 | `bwrap: execvp /home/<user>/.npm-global/lib/node_modules/@openai/codex/node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/bin/codex: No such file or directory`. The command never ran (G12). |
| S8b | `$X codex sandbox -P i50-hide2 -C /tmp/i50/proj -- cat /tmp/i50/outside/secret.txt` | 1 | `cat: /tmp/i50/outside/secret.txt: No such file or directory`. The file is hidden. |
| S8c | `$X codex sandbox -P i50-hide2 -C /tmp/i50/proj -- touch /tmp/i50/proj/ok3` | 0 | Created: the workspace stays writable under the hiding profile |
| S9 | `$X codex sandbox -P :workspace -C /tmp/i50/proj -- printenv I50_FAKE_TOKEN` | 0 | `x`: a `*TOKEN*` variable is inherited by default |
| S10 | `$X codex sandbox -P :workspace -C /tmp/i50/proj -- printenv HOME` | 0 | `/tmp/i50/home` |
| S11 | `$X codex sandbox -P :workspace -c shell_environment_policy.ignore_default_excludes=false -C /tmp/i50/proj -- printenv I50_FAKE_TOKEN` | 1 | No output: the default `*TOKEN*` exclude removed it |
| S12 | `$X codex sandbox -P :workspace -C /tmp/i50/proj -- touch /tmp/i50/proj/.git/x` | 1 | `touch: cannot touch '/tmp/i50/proj/.git/x': Read-only file system` |

Afterwards, `find /tmp/i50` listed only the setup files, the throwaway
config and the files S1, S2, S4 and S8c created. Codex wrote no state of its
own there. None of the runs asked for a login or downloaded anything. S12 is a
write-scoping variant of the approved probe 1, added because it answers the
`.git` question. Two runs deviate from the approved list: `-o /dev/null` in S5 and
S6, so no page body was kept, and a re-opened Codex install path in S8b.

### Not run

- `codex doctor` and `claude doctor`: skipped on the orchestrator's instruction,
  because their side effects (update checks, writes) are unknown.
- `srt` sandbox runs: not proven to be Claude Code's runtime (G1).
- Any interactive or `-p`/`exec` session, `/sandbox`, `/status`,
  `/permissions`: these need a logged-in client.

## Boundaries applied

- No operator settings, secrets or tokens were read. The probes did not use
  `~/.claude`, `~/.codex` or `~/.config`, and no Nix/Home Manager files or
  environment dumps were opened. The binary paths come from `which`, and their
  targets were not inspected.
- No login, credential use, installation or downloaded executables. Public
  documentation was fetched over HTTPS, and GitHub metadata was read with `gh api`.
- No profile template text (that is in `docs/profiles/`). The only config written is the
  throwaway `/tmp/i50/home/.codex/config.toml` used by the sandbox probes. No
  live settings were edited.
- The `codex sandbox` probes were run only after the orchestrator approved them,
  with the limits recorded above.
