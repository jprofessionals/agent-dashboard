# agent-dashboard

Live local dashboards for long agent sessions. Agents publish their progress
and questions with the `agent-dashboard` command; the operator reads and
answers them at `http://127.0.0.1:8765/`, and the agent receives each answer
as structured data and acknowledges it.

## What it helps you do

- **Follow long tasks without watching a terminal.** Tasks, blockers and
  deliverables stay on one page per line of work.
- **Answer decisions properly.** A card gives the question, the agent's
  recommendation and the consequence of each option. Your answer reaches the
  agent as structured data.
- **Let agents wait without spending tokens.** A local watcher wakes the session
  when you answer. Waiting makes no model calls; starting the watcher and
  handling the reply do.
- **Keep the record.** Replies and acknowledgements stay in files on your disk.
- **Work through a plan in the browser.** Prepared grill-me interviews save your
  answers until you ask for a review.

The service runs on your own machine and binds to loopback only.
Reply delivery has separate paths for Claude Code, native Codex and T3 Code
(explicit conversation webhook). See [connection setup and limits](docs/replies.md#t3-code).
The T3 path requires a real reply test before relying on it.

## Status and limits

This is a **prerelease for technical users**, not a finished release. It was
checked on Linux x86_64 only. Apple Silicon macOS is targeted but unverified
for this candidate; Windows, WSL2 and Intel Mac are uncertified. No first-use
reports from outside users exist yet. Read the
[release notes](docs/release-notes.md) for the full limitations.

## Current candidate

Install the newest release, not `main`: `main` carries unreleased changes and
can print the same version. The newest release is the top entry on the
[releases page](https://github.com/jprofessionals/agent-dashboard/releases). In a
clone, run `git fetch --tags origin` and stop if it fails. Then
`git tag --sort=-creatordate` lists its tag first. Every release so far is a
prerelease, so none is marked "Latest".

## Prerequisites

- `git`, and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv
  provides Python 3.11 or newer.
- Codex or Claude Code, installed and signed in.
- If you use Nix, read [Nix](#nix) first and do not install a second CLI or
  service.

## Choose a scope

Four separate things are involved. **Installing the skill does not make every
agent use it, and there is no laptop-wide switch.**

| Layer | What it does | Scope |
| --- | --- | --- |
| CLI and service | The command and the local page | Your whole user account, always. One service per user, even for a one-project trial |
| Skill | Teaches an agent the protocol | One project, or personal for all your projects |
| Persistent instruction (optional) | Asks agents to use the skill | Project `AGENTS.md` or `CLAUDE.md`, or personal `~/.codex/AGENTS.md` or `~/.claude/CLAUDE.md`. Only you add it |
| Watcher | Wakes one session when you answer | One dashboard in one session. The agent arms it |

Skill locations, one placement per client:

| Client | One project | All your projects |
| --- | --- | --- |
| Claude Code | `.claude/skills/dashboard/SKILL.md` | `~/.claude/skills/dashboard/SKILL.md` |
| Codex | `.agents/skills/dashboard/SKILL.md` | `~/.agents/skills/dashboard/SKILL.md` |

If a copy exists in both places, Claude Code uses the personal one and Codex can
show both in its skill selector. To add another client or person later, see
[Add more agents or people](#add-more-agents-or-people).

## Install with your agent

Start your agent in the right place and paste one prompt. The agent finds the
newest release, clones it, reads [its steps](docs/agent-install.md) there,
inspects your setup and tells you what it will change. It then waits for your yes,
so ask it anything you want first. It stops rather than replace an existing setup,
and asks at most three questions of its own if something is unclear.

**For this project only.** Start your agent in the project's repository:

```text
Install the latest release of https://github.com/jprofessionals/agent-dashboard
for this project only. Clone it to ~/agent-dashboard-src, then follow
docs/agent-install.md from that release.
```

**For all your projects.** Start your agent in any folder that holds no customer
data:

```text
Install the latest release of https://github.com/jprofessionals/agent-dashboard
for all my projects. Clone it to ~/agent-dashboard-src, then follow
docs/agent-install.md from that release.
```

**What stays yours:** installing uv, approving client
prompts and project trust, opening the page, any client configuration, and any
persistent instruction.

**How far this is tested:** a fresh Claude Code agent followed these steps on an
isolated Linux setup, with a local clone standing in for GitHub. That does not
exercise finding the newest release, and the wait for your yes was added after
it. They have not run in Codex, on macOS or for an outside user.

## Install by hand

1. **Get the tools** from [Prerequisites](#prerequisites).
2. **Install the CLI** with [the guide's recipe](docs/install.md#install-the-cli),
   using the newest tag from [Current candidate](#current-candidate). Clone
   outside your project and keep the clone for upgrades. Open a new terminal.
3. **Start the service** with `agent-dashboard serve` and leave it running. Run
   `agent-dashboard doctor` in another terminal. It fails its service check
   before `serve` runs, so run it after. Warnings do not fail it. To keep the
   service across logins, see
   the guide's optional user service.
4. **Export the skill** to the path you chose in [Choose a scope](#choose-a-scope).
   For one project with Claude Code, from the repository root:

   ```sh
   mkdir -p .claude/skills/dashboard
   agent-dashboard skill export --output .claude/skills/dashboard/SKILL.md
   ```

   For Codex, use `.agents/skills/dashboard` instead. For all your projects, use
   the personal folder from the table, and skip step 5.
5. **For one project, keep the trial out of Git.** Check first, then add local
   exclusions, using your client's skill folder:

   ```sh
   git ls-files .dashboard .claude/skills/dashboard
   printf '%s\n' .dashboard/ .claude/skills/dashboard/ >> "$(git rev-parse --git-path info/exclude)"
   ```

   If the first command lists the skill, your team already commits it, so leave its
   folder out of the second command. Always exclude `.dashboard/`: it holds
   statuses and replies, and nothing ignores it for you.
   Local exclusions do not protect files that are already tracked or a forced add.
   A team can deliberately commit the skill later; keep `.dashboard/` out either
   way, for example with a line in `.gitignore`.
6. **Make a first dashboard** with [the guide's synthetic example](docs/install.md#make-a-synthetic-first-dashboard).
   In a project you can leave out `--dir` and use `<project>/first-run`. The data
   then lands in `.dashboard/first-run/`.
7. **Answer it from an agent.** The guide gives a prompt that arms one watcher,
   so your answer wakes the session.

## Use it

**On one task.** Ask: "Use the dashboard skill for this task and give me the
link." The client may also load the skill by itself on a long task, based on the
skill's description. That depends on the client, so do not count on it.

**On one project, or on all your projects.** Add this instruction yourself to
the project's `AGENTS.md` or `CLAUDE.md`, or to your personal `~/.codex/AGENTS.md`
or `~/.claude/CLAUDE.md`. It is optional, and it is a request that agents follow,
not enforcement:

```text
For work with more than 5 steps or likely longer than 30 minutes, when the
`dashboard` skill is available, use it: register a dashboard before starting and
keep its status current. When you need a decision: if the choice is reversible and
stays internal, add a card with the default and continue. If it is irreversible,
outward-facing, or needs someone else's approval, add a card with
`irreversible: true`, mark that branch blocked and work on something else. List
open questions in your chat reply too. The dashboard is only a view; the project's
tracker stays the source of truth.
```

**Where to look.** `/` lists everything, `/p/<project>/` shows one project and
`/d/<project>/<dashboard>/` shows one dashboard. A project can also publish a
[guide for its operators](docs/project-info.md#8-operator-overview).

## Add more agents or people

Start small and add these when you need them. Each one reaches only what it names.

| You want to add | Do this |
| --- | --- |
| Another client on this laptop | A prompt installs the skill only for the client running it. Paste the same prompt in the other client: it reuses the CLI and a running service of the same version, adds that client's copy and keeps a different copy you already have. By hand, export to that client's path from [Choose a scope](#choose-a-scope) |
| Another project | Paste the prompt for this project there, or give the client a personal copy that covers all your projects |
| A standing request to use it | Add the instruction from [Use it](#use-it) yourself, for each client: Claude Code reads `CLAUDE.md`, Codex reads `AGENTS.md`. Agents may still not follow it |
| Another person on a project | Follow the steps below |

**Another person** needs repository access, their own CLI and their own service.
Committing a skill is a deliberate choice, and it shares only that file: no running
dashboards, credentials, access grants or local data. To do it:

1. **Allow the skill folder in Git.** If you excluded it, remove its line from the
   file named by `git rev-parse --git-path info/exclude`.
2. **Commit the skill.** Commit each client's copy, for example
   `.claude/skills/dashboard/SKILL.md`, the way your team commits anything else.
3. **Keep the data out for everyone.** Add `.dashboard/` to `.gitignore` and commit
   `.gitignore`.
4. **Have each person install.** They paste the prompt for this project in the repository. It
   keeps the committed copy and excludes `.dashboard/` on their machine.

**Before you commit it, know three things.** An agent can see a committed skill
even when that person has no CLI, so its commands will fail until they install.
A committed copy does not follow upgrades, so compare it after each upgrade and
replace it deliberately. An instruction in a committed `AGENTS.md` or `CLAUDE.md`
reaches everyone working in the repository, so agree on it first.

Each person's dashboards stay on their own machine. Letting others see them is a
separate setup: see [projects, access and sharing](docs/multiuser.md).

## Control it

| You want to | Do this |
| --- | --- |
| Opt in | Install the skill in the scope you chose, then ask for it or add the instruction |
| Skip one task | Say "Do not use the dashboard for this task." The agent follows this; nothing enforces it |
| Skip one session, enforced (Claude Code) | `claude --settings '{"skillOverrides":{"dashboard":"off"}}'` |
| Skip one project (Claude Code) | Add `{"skillOverrides": {"dashboard": "off"}}` to `<project>/.claude/settings.local.json` yourself |
| Skip one project (Codex) | Put a line saying so in the project's `AGENTS.md`. The agent follows this; nothing enforces it |
| Turn the skill off everywhere (Codex) | Add `[[skills.config]]` with `name = "dashboard"` and `enabled = false` to `~/.codex/config.toml` yourself, then restart Codex. This covers every copy with that name. If several entries match a skill, the last one wins |
| Stop a watcher | Claude Code: stop its background task. Codex: `agent-dashboard codex-watch stop --id <id>`. T3 Code: `agent-dashboard t3-watch stop --id <id> --thread <T3-UUID>` |
| Finish a dashboard | `agent-dashboard archive --id <id>`, which keeps its folder |
| Finish a grill-me interview | **Archive session** in the browser, or `agent-dashboard discussion archive --id <id> --outcome stopped-early --note "..."` |
| Stop the service | Ctrl-C in its terminal, or stop the user service as the guide describes |
| Remove it | Stop the service and watchers, delete the skill copies you made, then run `uv tool uninstall agent-dashboard`. Your data stays |

**These are separate controls, and each stops only its own layer.** Stopping a
watcher or removing a skill does not cancel an agent turn already running.
Uninstalling does not stop a running service or watcher, so stop those first.
Answering a card after you close a Codex terminal can still start an unattended
agent turn, so stop the watcher or archive the dashboard to end the task.

**The client settings above are documented behavior, not tested here.** They come
from the [Claude Code skills docs](https://code.claude.com/docs/en/skills) and
[Codex skills docs](https://learn.chatgpt.com/docs/build-skills), read on
2026-11-05, and can change between client versions. Claude Code's override does
not apply to plugin skills. Codex documents `[[skills.config]]` for the user's
config file and does not say a project can use it to turn one skill off.

## Grill-me

Grill-me is a critical interview about a plan. No separate grill-me skill ships
with this package; the dashboard skill describes the browser form.

**With the dashboard.** Ask: "Grill me on this plan in the dashboard." The agent
checks that both the CLI and the service support it. You then answer in the
browser: **Save answer** stores your input without waking the agent, **Review
answers now** requests a review of what you saved, and **Discuss** asks for
clarification without answering. **Archive session** keeps the record. See the
[interview guide](docs/grill-me.md).

**Without the dashboard.** Ask: "Grill me on this plan in chat; do not use the
dashboard."

## Nix

    inputs.agent-dashboard.url = "github:jprofessionals/agent-dashboard";
    inputs.agent-dashboard.inputs.nixpkgs.follows = "nixpkgs";
    # in a host's modules:
    agent-dashboard.homeManagerModules.default
    services.agent-dashboard.enable = true;   # port defaults to 8765

When the corresponding Home Manager program is enabled, the module installs
the same dashboard skill for both `programs.claude-code` and `programs.codex`.
Existing sessions must re-read the updated skill after deployment.
After a switch, `agent-dashboard --version` shows the deployed version and
source commit, for example `agent-dashboard <version> (source <commit>)`.

## Where next

**Set up and run**

- [Install, configure, upgrade and uninstall](docs/install.md)
- [Release notes and known limitations](docs/release-notes.md)

**Reference**

- [Replies, attachments and input cards](docs/replies.md)
- [Designs, progress, waiting and text format](docs/cards-and-format.md)
- [Project information](docs/project-info.md)
- [Prepared grill-me interviews and retained archives](docs/grill-me.md)
- [Projects, access and sharing](docs/multiuser.md), for registration details,
  multiuser access and sharing a dashboard
- [Persisted HTTP fields: validation and exposure inventory](docs/persisted-fields.md)

**For agents and teams**

- Agent instructions: [`agent_dashboard/skill/SKILL.md`](agent_dashboard/skill/SKILL.md)
- [Install steps for agents](docs/agent-install.md)
- [Publishing conventions and agent roles](docs/publishing-conventions.md)
- [Product Owner role template](docs/roles/product-owner.md) for shared dashboards
- Agent profiles the operator applies to client sessions:
  [Claude Code](docs/profiles/claude-code.md) and [Codex](docs/profiles/codex.md).
  agent-dashboard cannot enforce them; they rest on the
  [client capability research](docs/research/client-capabilities.md).

**Develop:** [run from a checkout and test](docs/development.md).

## License

[MIT](LICENSE)
