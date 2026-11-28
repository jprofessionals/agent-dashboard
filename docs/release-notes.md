# Agent Dashboard 0.2.0rc7: release notes

This prerelease is for technical users on Linux and Apple Silicon macOS. It was
checked on Linux only; macOS is unverified for this candidate.
Python 3.11+ and uv are required. This release installs from a source clone;
Nix is optional. It is a release candidate, not 0.2.0 final: the manual
certification checks below are still open.

## Install

Install from the `v0.2.0rc7` tag, not from `main`: `main` carries later,
unreleased changes and can print the same version. The tag's full commit is in
the **Release artifacts** section of the
[v0.2.0rc7 release page](https://github.com/jprofessionals/agent-dashboard/releases/tag/v0.2.0rc7).

Follow [the installation guide](install.md) to install the tag, start
`agent-dashboard serve`, export the bundled skill and create a synthetic first
dashboard. Its recipe only installs when the checkout matches that commit.
`agent-dashboard --version` should then print `agent-dashboard 0.2.0rc7`; the
version alone does not tell the tag from `main`, so the guide's commit check is
what pins the release. There is no PyPI upload. The v0.2.0rc7 GitHub
prerelease attaches the wheel and sdist with their SHA-256 hashes; this guide
installs from a source clone.
Existing installations should follow the guide's stop/install/restart upgrade
procedure and re-arm their watchers afterwards.
Do not install a competing service on Nix-managed deployments.

## What changed since 0.2.0rc6

The [changelog](../CHANGELOG.md) lists every change.

- **First open-source release.** The repository is published fresh, without its
  earlier history, so tags and releases before 0.2.0rc7 are not available in it.
  The documentation no longer assumes special repository access, and the
  skill's document links point at the `v0.2.0rc7` tag.
- **Grill-me supporting information.** Instructions, background, evidence links
  and documents show in a highlighted disclosure before the answer controls.

## What was checked

The release record on the release page lists the checks run on the release
head, with exact test counts, opt-in skips and artifact hashes. Nothing was run
on macOS for this candidate.

Checks recorded for 0.2.0rc6, on Linux (x86_64) only, and not repeated for this
candidate unless the release record says so:

- the unit suite and `nix flake check`;
- `scripts/check_dist.py`: a fresh wheel and a wheel rebuilt from the sdist, each
  installed in its own environment and checked with the bundled installed-runtime
  test suite.
- One fresh Claude Code agent followed the prompt for one project on an isolated
  Linux setup, with a local tagged clone standing in for GitHub. Three unclear
  points it found were then reworded, and the agent's wait for the person's yes was
  added, without another run. That run did not exercise finding a tag, the
  all-projects prompt or Codex.
- Clipboard files were submitted in a real browser on an isolated service:
  selected files, pasted PNG bytes, draft text and question/version context were
  retained. A saved canvas PNG was opened for inspection. Automated regression
  tests cover Answer, Change answer and Discuss, including combined file limits.
- Real T3 webhook delivery was checked for queueing behind an active turn and
  waking an idle conversation. Replies were read and acknowledged explicitly;
  the test watcher was stopped and the webhook task disabled afterwards.
- Text formatting and code Copy were checked read-only on a running 0.2.0rc3
  service. Owner Access, non-owner privacy and question-list browser checks
  ran before 0.2.0rc3 and were not repeated here. Multiuser access was checked
  only with synthetic users behind a local test proxy.

## Earlier evidence, not rerun on this candidate

These checks ran on 0.2.0rc1 and earlier source checkouts. Later candidates
change server, web, access and CLI code since then, and macOS was not tested
for 0.2.0rc3 or later candidates.

- Native installed wheel and source-rebuild suites on Linux and Apple Silicon
  macOS.
- Real Codex and Claude reply delivery on both operating systems, using earlier
  source checkouts rather than a release wheel.
- Native systemd user and launchd checks: explicit start/stop/restart,
  occupied-port failure, package reinstall, actual Python 3.11 to 3.15
  interpreter replacement, and preserved registry and HTTP/static resources.
  Both temporary native test services were removed afterwards.
- The 0.2.0rc1 artifacts passed checksum and installed-resource checks. Later
  snapshots are not byte-identical to them.

## Known limitations and feedback

- No first-use reports from outside users exist yet. The agent prompts have not
  run in Codex, on macOS or for an outside user.
- Earlier client delivery checks used Codex 0.163.0 and Claude Code 2.1.308;
  0.2.0rc6 added the isolated T3 webhook checks described above. T3 session
  waiting cannot detect conversation closure: stop its watcher and disable/delete
  the webhook task when work ends. Unsupported-client-version handling is not
  certified. Answering a card
  after closing a Codex terminal can still start an unattended agent turn;
  explicitly stop the watcher or archive the dashboard to end the task.
- Automatic startup after a complete logout/login has not been manually
  verified on either OS.
- A synthetic macOS Documents read from launchd timed out. Its cause and
  privacy-prompt behavior are unknown. Start with a project outside protected
  Desktop/Documents folders; this candidate does not certify TCC behavior.
- Native lifecycle and portability evidence for this candidate is Linux only.
  macOS is not certified for it.
- Independent clean-machine adoption, full backup/restore certification,
  all supported dependency-version combinations and unattended approval
  behavior remain unverified. The install guide's backup recipe is not
  represented as a completed restore test.
- Windows/WSL2 and Intel Mac have not been certified. The optional sharing
  helper still requires Linux, systemd and Caddy, and serves single-user
  services only.
- Secret-filter false positives and stale or overlapping waiting entries were
  known follow-ups in 0.2.0rc2. 0.2.0rc3 added a narrower secret filter, and
  waiting-item guidance with a duplicate-ID warning; user feedback decides
  whether they are resolved.

Report installation failures or bugs in the
[project issue tracker](https://github.com/jprofessionals/agent-dashboard/issues).
Include OS/architecture, Python and uv versions, `agent-dashboard --version`,
the failing step and redacted `agent-dashboard doctor` output. Do not include
credentials or client data.
