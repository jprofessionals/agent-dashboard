# Install Agent Dashboard: steps for an agent

A person asked you to install the latest release of Agent Dashboard, or a tag they
named, for a scope. This file is the procedure. People installing by hand use the
[README](../README.md#install-by-hand) instead. The commands live in the
[guide](install.md), which is `docs/install.md` in your clone.

## Before you change anything

**Reading this file.** Cloning the repository to read this file is allowed, and is
the only change you make before reading it. The clone belongs in
`~/agent-dashboard-src`, outside any project, and stays there for upgrades. If that
folder already holds this repository with no uncommitted changes, check out the tag
there. If it holds anything else, stop and ask. If the clone fails, stop and say so.

**The tag.** Use the tag the person named, never `main`. If they said "latest" or
named none, take the newest entry from
`gh release list --repo jprofessionals/agent-dashboard --limit 1`. Every release so
far is a prerelease, so `gh release view` without a tag fails. Without gh, run
`git fetch --tags origin` in the clone, and stop if it fails, because an older clone
lacks newer tags. Then take the first tag from `git tag --sort=-creatordate`. If that
is not the tag you checked out, check it out and read this file again.

**The scope.** "This project" means the Git repository you are running in. Run this
file's commands from its root. If you are not in one, stop and ask. "All my projects"
means the personal skill folder, with no target project. If the person gave no scope,
ask.

**Inspect, then wait for a yes.** Run step 1 first. Then tell the person what you
found, what you will change, from the list below for their scope, and what will
happen. Invite their questions and answer them. Change nothing else until they give
a clear yes: their request to install does not replace it. If they say no, stop, and
tell them the clone is the only thing you changed and that they can delete it.

**Your questions.** Ask at most three of your own, and only about what inspection
cannot settle and what would change the result, such as a missing scope or the commit
in step 2. The person can ask as many as they want.

## What you may change

For either scope: the clone; the uv tool install, including any Python it downloads
and `uv tool update-shell`, which edits the person's shell profile; the service's
default state folder; and temporary files in the system temp folder.

For this project, also: in the target project, `.dashboard/`, the skill folder from
step 4 with its parents, and Git's local exclude file from step 5.

For all projects, also: `~/agent-dashboard-demo`, and the one skill folder from step 4
with its parents, which is `~/.claude/skills/dashboard` or
`~/.agents/skills/dashboard`.

Do not sign in to anything, change client settings or any other file under
`~/.claude`, `~/.codex` or `~/.config`, edit `CLAUDE.md` or `AGENTS.md`, commit,
replace an installed CLI or start a second service. Stop and explain on any failure
the steps do not call expected, or when this file does not cover something.

## Steps

`<version>` is the tag without its leading `v`.

1. **Inspect without changing anything:** `command -v agent-dashboard`,
   `agent-dashboard --version`, `agent-dashboard doctor`, and existing dashboard
   skills under `~/.claude/skills` and `~/.agents/skills`, plus `.claude/skills` and
   `.agents/skills` for this project. If another version is installed or Nix manages
   it, stop and explain what an upgrade would involve. Otherwise wait for the person's
   yes. Then, if the command is missing, go to step 2. If `<version>` is already
   installed, reuse it and go to step 3.
2. **Install the CLI.** Read the guide and run the commands of its "Install the CLI"
   section from the checkout line on, in the clone. The `commit=` line needs the full
   commit from the "Release artifacts" section of the release page:
   `gh release view <tag> --repo jprofessionals/agent-dashboard --json body` if gh is
   installed and signed in, otherwise ask the person to paste it. Read each result:
   stop if uv is missing, the commit does not match or the install fails. If your shell
   cannot find `agent-dashboard` afterwards, run it from the folder
   `uv tool dir --bin` prints and tell the person to open a new terminal.
3. **Start or reuse the service.** Doctor fails its service check until a service
   runs. If it shows a reachable service of the same version, reuse it. Otherwise run
   `agent-dashboard serve` as a background task of this session and tell the person it
   ends with the session. After a few seconds run doctor again: it must exit 0.
   Warnings do not fail it, so report them and go on. If the port is taken, stop.
4. **Export the skill for the agent you are.** Create the folder, then run
   `agent-dashboard skill export --output <path>`. If a different copy exists, keep it
   and tell the person. The path depends on the scope:

   | | Claude Code | Codex |
   | --- | --- | --- |
   | This project | `.claude/skills/dashboard/SKILL.md` | `.agents/skills/dashboard/SKILL.md` |
   | All projects | `~/.claude/skills/dashboard/SKILL.md` | `~/.agents/skills/dashboard/SKILL.md` |

5. **For this project, keep the trial out of Git.** Run `git ls-files .dashboard` and
   `git ls-files <skill folder>`. Tell the person about anything tracked and leave it
   tracked. In the file named by `git rev-parse --git-path info/exclude`, keep the
   content and append any missing lines: always `.dashboard/`, and `<skill folder>/`
   only if nothing in that folder is tracked. For all projects, skip this step.
6. **Make a first dashboard** from the guide's "Make a synthetic first dashboard".
   Save its status document as a temporary file instead of `first-status.json`, publish
   it, then delete the file. Stop there: the guide's later steps are in step 7. Give the
   person the link.
   - **This project:** register `<project>/first-run` with no `--dir`, so it lands in
     `.dashboard/first-run/`. For `<project>`, use the repository folder's name in
     lowercase letters, digits, `.`, `_` and `-`, at most 40 characters. Take the
     title, role and goal from the guide; its demo ID and folder and its advice to run
     outside a repository do not apply here.
   - **All projects:** use `demo/first-run` and `$HOME/agent-dashboard-demo` as the
     guide does.
7. **List what is left for the person,** in this order: to keep the link working after
   this session, end it or ask you to stop the service you started, then run the service
   in its own terminal or with the guide's optional user service; open the link, but do
   not answer yet; give a new agent session the guide's prompt that arms a watcher, with
   this dashboard's ID, and for this project start that session in the repository, or
   it will not find the skill; then send the answer and check for the acknowledgement.
   Also list anything you skipped.

   **For all projects, also say** that this skill reaches only the client you are, and
   that another client on this computer needs the same prompt run in it too. Say that
   using this in every project takes the optional instruction from the "Use it" section
   of `README.md`, and that adding it is the person's choice. Do not add it.
