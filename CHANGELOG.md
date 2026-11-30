# Changelog

Issue and pull request numbers (`#NN`) in entries before 0.2.0rc7 refer to the
project's earlier private tracker, not to this repository's issues.

## Unreleased

- Reply watchers started with `codex-watch` or `t3-watch` survive the end of a
  T3 Code agent session (#1). On Linux with a systemd user manager the worker
  now runs in its own user scope, `agent-dashboard-watch-<key>.scope`, instead
  of the caller's scope, which T3 stops. Without one, `start` warns inside a T3
  scope and `doctor` reports where watchers run. The skill now tells Claude Code
  inside T3 to use `t3-watch`, and every agent to check a detached watcher's
  `status` once per turn and report `interrupted` instead of re-arming in a loop.

## 0.2.0rc7 — 2026-11-28

First open-source release. The repository is published fresh, without its
earlier history; earlier tags and releases are not available in it.

- Documentation updated for public access: install from a public HTTPS clone,
  no repository access needed, and the release notes moved to
  [docs/release-notes.md](docs/release-notes.md). Skill document links point at
  the `v0.2.0rc7` tag. Internal process pages and links into the earlier history
  were removed.
- Make grill-me supporting information visible before the answer controls in a
  highlighted disclosure. Its collapsed summary lists available instructions,
  background, evidence links and document counts, with an invitation to read them.

## 0.2.0rc6 — 2026-11-09

- Accept pasted screenshots in grill-me Answer, Change answer and Discuss text
  fields. Pasted files keep the draft text and existing attachments, and share
  the existing per-reply count and size limits with files from the picker.

- Add `t3-watch start|status|stop` alongside the Claude and Codex delivery paths.
  It uses a private, explicit T3 conversation/webhook binding and sends one
  metadata-only notification when replies arrive. Waiting makes no model calls;
  failures are visible without automatic retries, and delivery never acks replies.
  Arming checks the local binding only; actual T3 wake-up requires an operator test.
  Requests carry an explicit `agent-dashboard/<version>` user agent because the
  live relay rejected Python's default with HTTP 403 / error 1010.

- The README no longer names a version. Its agent prompts ask for the latest release,
  and the agent takes the newest entry from the release list, so a release no longer
  needs a README change. The install itself is still bound to one tag and its commit.
  Without `gh`, the agent fetches tags into its clone and takes the newest one instead
  of reading it from the README.

## 0.2.0rc5 — 2026-11-05

GitHub beta source snapshot.

- The README's agent prompts are now a few lines each (#91). You name the tag and the
  scope, and the agent clones that tag and reads the new
  [install steps](docs/agent-install.md). The limits are the same as before. The agent
  now inspects first, tells you what it will change and waits for your yes. You can
  ask it anything first, and it asks at most three questions of its own.
- Document links in the skill are now full GitHub links pinned to the version's tag
  (#86, #91), so they open from an exported or installed copy. The skill also gives
  the `gh` form.
  A build from unreleased source links to the previous tag. The export stays a
  byte-for-byte copy and still refuses to replace a different file. A copy you
  exported earlier now reads as different from the bundled skill, so compare it and
  replace it deliberately.
- `register` now warns on stderr when the dashboard folder is not ignored by Git or
  already holds tracked files (#85). It checks the folder you chose, respects project,
  local and global ignore rules, and names a next step. `doctor` reports the same for
  `.dashboard/` in the current repository, and which documented skill locations hold
  a copy that is missing, matching or different. All of this is advice: exit codes
  stay the same, and no ignore file, skill or index is changed. It checks files, not
  use. It cannot tell whether agents load the skill or use the dashboard, and it does
  not enforce use.
- The README now says how to add another client, project or person when you need
  to (#74). The all-projects prompt also tells you that it reaches only the client
  that runs it. These steps have not been run in a real second client or by a
  second person.
- The README is now a short front door for newcomers (#74). It says what the
  product helps you do, its current limits, the candidate to install, how to choose
  between one project and all your projects, two copyable agent prompts, steps for
  people, and how to use and control it, including grill-me with or without the
  dashboard. The reference text moved unchanged to
  [projects, access and sharing](docs/multiuser.md),
  [replies and input cards](docs/replies.md),
  [designs, progress and text format](docs/cards-and-format.md),
  [project information](docs/project-info.md#8-operator-overview) and
  [development](docs/development.md). The [installation guide](docs/install.md) is
  the one install recipe, and it now says how to check an existing install and how
  to keep `.dashboard/` out of Git in a project. The prompts have not been run in a
  real client session, and the client skip settings are documented behavior, not
  tested here. `dashboard-share` now points to the new page in its proxy message.
- In single-user mode an open owner ruling no longer says "Owner replied" or
  "Owner replies", because any current reply qualifies there. It now says "Reply
  recorded; awaiting agent" and "Current replies" (#16). Multiuser wording and all
  stored data are unchanged. The multiuser rollout and the skill now say to
  increment `v` on every still-open ruling card and republish it before enabling
  multiuser, so the ruling needs a fresh response. This is a manual step. It does
  not authenticate or redact stored names.
- A waiting item can name its local task with `waitingOnOthers[].taskId` (#2). The
  page then shows "Linked task:" with the task's ID, title, status and a link. A
  wrong type or empty value exits 2 and writes nothing; a missing or ambiguous
  target is an advisory warning, and the page says so. A `done` task does not end
  the wait. Items without the field look as before.
- `validate` and the page now agree on which task a `taskId` means, for blockers
  and waiting items (#2). `"12"` matches a task with `id` `12`, so that advisory
  warning goes away, and both `12` and `"12"` together are ambiguous. A task whose
  `id` is neither a string nor a whole number of at most 2^53-1 in magnitude can no
  longer be linked to; a blocker that linked to one on the page now shows as
  missing or ambiguous. Publishing is unaffected.
- A long unbroken task title or status now wraps instead of making the whole page
  scroll sideways on a narrow screen (#2).
- The 0.2.0rc4 heading now carries its publication date. Documentation only.
- The boundary for trusted publisher text is now explicit (#71). Status text,
  ack notes and records, and artifacts are not scanned or masked and show as
  published, so agents must never put a secret value in them. The skill no
  longer implies that ack notes are masked in the browser. The README, skill and
  [field inventory](docs/persisted-fields.md) also say what to do after a
  mistake: rotate or revoke the secret and republish active status, since
  history is not removed. Documentation only; behavior is unchanged.

## 0.2.0rc4 — 2026-10-29

GitHub beta source snapshot.

- The install and upgrade instructions name the `v0.2.0rc4` tag. A commit
  cannot contain its own hash, so the recipes take the tag's full commit from
  the v0.2.0rc4 release page and install only when it is set and the checkout
  matches it. Documentation only.

- The install and upgrade instructions in the README, the
  [installation guide](docs/install.md) and the release notes check out the
  `v0.2.0rc3` tag and install only when the checkout is its commit. Before, they
  installed whatever
  `main` held, which prints the same version. The upgrade recipe fetches and
  checks out the new tag instead of `git pull --ff-only`, which does not work
  on a detached tag. The release notes also list the #73 watcher issue as a
  0.2.0rc3 limitation. Documentation only.

- `codex-watch start` runs the installed package's worker even when started
  from the root of an older agent-dashboard checkout (#73). The detached
  worker was launched with `python -m`, which put the current directory ahead
  of the installation, so it ran the checkout's code and reported that
  checkout's `workerVersion`. It now starts with `python -P`. On 0.2.0rc3 and
  older, start the watcher from a neutral directory such as `/`.

- The release notes no longer say there is no GitHub release (#69).
  The v0.2.0rc3 prerelease attaches the wheel and sdist; there is still no
  public PyPI upload.

## 0.2.0rc3 — 2026-10-26

GitHub beta source snapshot.

- `agent-dashboard --version` prints the installed package version and exits
  (#65). It needs no subcommand, dashboard files, configuration, service or
  Git. A Nix build from a clean flake revision also prints the source commit
  it was built from; uv, wheel and sdist installs, and Nix builds of a dirty
  tree, print the version only. The commit is never guessed from the current
  directory or a checkout. `doctor` still compares the CLI with the running
  service's version.

- In multiuser mode, a project's owner now sees an **Access** section on each
  of the project's dashboards (#47): every configured user with their
  effective permission and where it comes from (exact dashboard rule, project
  rule, user default, or inherited write limited to read). It reflects the
  configuration the service loaded at startup. Only the owner's `state.json`
  carries the new `viewer.access` list; other viewers, single-user mode and
  the overview APIs are unchanged and name no additional users.
- New `agent-dashboard access snippet --dashboard <project>/<name> --user
  <name> --grant read|write|none [--new-user]` prints the TOML and Home
  Manager lines for an exact dashboard grant (#47). With `--new-user` it also
  prints the user with `default = "read"`, a Caddy `basic_auth` line with a
  `<hash from: caddy hash-password>` placeholder and the required
  `header_up X-Dashboard-User {http.auth.user.id}`. It only prints: it reads
  no configuration or registry, writes no files, calls no service and handles
  no password. Invalid names exit 2. See
  [Share a dashboard with a colleague](docs/multiuser.md#share-a-dashboard-with-a-colleague).

- **Breaking:** in multiuser mode, only a project's owner writes through a
  project or default grant (#46). Everyone else writes only to dashboards
  listed for them under `access.users.<user>.dashboards`; an inherited `write`
  now gives them `read`, so future dashboards are readable but not writable.
  An exact dashboard rule still wins, including `read` and `none`. Existing
  configuration still loads and there are no new keys. At startup the service
  prints a warning on stderr for each user and project that lost write to
  registered dashboards, with the TOML and Home Manager lines that restore it
  (at most 20 dashboards each, then `... and N more`); `doctor` prints the
  same as `[warn]` lines. Nothing changes the configuration automatically.
  Single-user mode, owners, owner rulings and a global writer's view of hidden
  project names are unchanged.

- `dashboard-share start` now reads the local configuration and refuses
  before creating a unit when `access.multiuser` is true (#48). It exits 1
  with `dashboard-share: multiuser is enabled; this helper has no login. Use
  the authenticated proxy (README: Authentication and owner rulings).` When
  the local file differs from what the running service loaded, the upstream
  check's HTTP 401 now prints the same hint instead of only `returned HTTP
  401`. A configuration that cannot be read also stops `start`, with exit 1.
  Single-user sharing and the removal of `X-Dashboard-User` (#35) are
  unchanged.

- New operator guides for agent profiles in Claude Code
  (`docs/profiles/claude-code.md`) and Codex (`docs/profiles/codex.md`)
  (#51). For writes limited to the worktree and `.dashboard/`, network,
  isolation from owner credentials and a one-repository GitHub token, each
  guide separates what the client enforces once configured, what the
  operator provisions and what needs a separate OS user, container or VM.
  Every fact keeps its status from the client capability research (#50):
  `runtime-verified` with its probe, `documented, not run`, or a labeled
  inference, and unproven capabilities are listed as gaps. agent-dashboard
  cannot enforce a profile; the operator applies it. The skill now says
  agents do not edit client profiles. Who creates and starts these sessions
  stays open. Documentation only.

- `scripts/check_dist.py` now copies `docs/examples/project-info.json` and
  `docs/project-info.md` from git HEAD into its installed-runtime test bundle
  (#29). Bundled tests read these files since #3, so the installed-wheel suite
  failed with one failure and seven errors and never reached the
  sdist-rebuilt wheel. The same tests still run, with the same exclusions,
  against the freshly installed package. A source release test fails when a
  bundled test reads a docs file the bundle does not include.

- The grill-me interview's question list now scrolls on its own (#43). On a
  two-column screen it fits the window, so scrolling through a long list no
  longer moves the selected question; scrolling past either end of the list
  scrolls the page as before. The review checkpoint stays below the list,
  within reach once the page scrolls past the header. Selecting a question
  while scrolled down brings the start of that question back into view. A
  `#Q10`-style link selects the question, scrolls the list to its entry and
  shows the question's start; a link to anything else selects the first
  question. Polling keeps the list's scroll position and a focused list entry,
  and never pulls the list back to the selection. On narrow or zoomed screens
  the list shows one question per row and gets a bounded height of its own, so
  long labels stay readable and the selected answer is never a whole list
  away. Answers, drafts and review behave as before.

- New [Product Owner role template](docs/roles/product-owner.md) for
  dashboards colleagues can reply on (#49). Each project copies and adapts it
  through its own review. It describes the role's responsibilities, its scope
  (functional requirements, priorities, acceptance criteria and issues), and
  network use: read freely, but publish a required card before submitting
  forms, logging in, uploading, registering or downloading something that will
  be executed. The template does not expand tool permissions. The agent skill
  now tells a session serving a shared dashboard to read and follow the
  project's role file at startup, and to add
  `Requested-by: <author> (dashboard reply <rid> on <dashboard id>)` to an
  issue or commit that a colleague's reply leads to, using the server-recorded
  author (`Local user` for null, `Unknown user` when absent, never a name
  from the reply text). Documentation only.

- The agent skill and README now describe how to review and remove a
  `waitingOnOthers` item (#2). Age, similar text, the same dependency link or
  a `done` local task do not prove that a wait is finished or a duplicate.
  Before removing a wait, the agent reads `pending --full` and handles any
  replies about it; removal acknowledges nothing. It removes the item in its
  next status, in the same document as an event naming the old waiting ID and
  the evidence, moves remaining local work to `tasks`, and never reuses the
  ID. The skill explains that notes about a removed item keep their reference
  and show `contextState: "missing"` (on the page, "Item no longer listed;
  reference retained."), with no acknowledgement and no history deleted, and
  adds a synthetic before and after example that passes `validate`. This is a
  documentation change only: no new field, warning or page behaviour. A link
  from a wait to a task stays an open question in #2.
- `agent-dashboard discussion archive` now masks a secret-shaped `author` in
  the receipt it prints, with the same secret patterns that `pending`, `wait`
  and `watch` apply to reply authors (#37). The archive output gets no
  `redacted` flag and no truncation, so `[REDACTED]` in `author` is the
  signal. A receipt written before #16 could hold any author string, and the
  command printed it unmasked. A clean name, `null`, a non-string value and a
  missing author are printed as stored, and the receipt file is not changed. The web
  `state.json` and the overview still show the stored author. The unmasked
  output was reproduced synthetically.
- A grill-me archive no longer publishes a receipt the dashboard cannot read
  back (#36). A receipt over 1 MiB (1,048,576 bytes) once serialized used to
  be written anyway, and the interview then showed as unreadable with writes
  disabled. Now it is refused before anything is written: HTTP 409 with
  `ok: false`, or exit 1 from `discussion archive`, and the session stays
  active. A receipt of exactly 1 MiB still archives. The oversize path was
  reproduced synthetically; receipts already stored are not changed.
- The LAN share helper no longer forwards a client-supplied
  `X-Dashboard-User` header (#35). `dashboard-share` now removes the header,
  in any letter case and every repeated copy, before the request reaches the dashboard
  service. The helper provides no authenticated identity: with multiuser
  enabled, `dashboard-share start` refuses to share (its upstream check gets
  HTTP 401) and an already running share answers HTTP 401 to everyone.
  Multiuser access needs the authenticated proxy described in the README. Single-user sharing
  is unchanged, since that mode already ignores the header (#16).
- Single-user mode ignores the `X-Dashboard-User` header (#16). Without
  multiuser, new replies, interview amendments, owner-ruling answers and
  archive receipts record `author: null` (Local user), and `state.json` and
  `/api/dashboards` report `viewer.user: null`, whatever the header says.
  A single-user setup whose proxy sets the header loses those names in new
  rows; whether any existing setup does so was not checked. A named author
  requires multiuser mode behind the authenticated proxy. In single-user mode
  anyone with local or shared write access may reply, amend any interview
  answer and answer owner rulings, as before. Multiuser identity checks are
  unchanged. Rows already stored keep their author and are shown as before; a
  stored author is not proof of an authenticated identity.
- Stored replies are masked on the web too (#18). `state.json`, the
  dashboard page and the grill-me page, archived interviews included, mask
  secret-looking values in reply text, the revisit trigger and attachment
  names with the same rules as the CLI. Each reply gets `redacted: true` when
  something was masked, and both pages then say so next to the reply; there
  is no reveal, and Copy and Copy all copy the masked text. Image previews
  stay. A non-image attachment downloads under the masked name, with
  unchanged bytes. Options, context, authors, identifiers and acknowledgement
  notes are shown as before, as are the status section, the archive author
  and artifacts. Pending, attention and conflict state are unchanged. Stored
  files are never rewritten.
- Reply attachment names are checked for secrets (#15). A new reply whose
  attachment display name matches the shared secret rules is refused with
  HTTP 422 and `field: "attachment"`, and nothing is stored; the response
  never echoes the name. Malformed attachments still get HTTP 400 first.
  Both reply pages list the matching files from the names they hold and ask
  you to rename or remove them; the draft, the files and the selected option
  stay. Attachment contents are still not scanned, stored names are
  unchanged, and the CLI keeps masking them. Copy for terminal on both pages
  adds `Refused field: attachment name` for such a refusal.
- After a refusal as a possible secret, focus returns to the control that had
  it when you sent: the text box with its selection, or the Send or Save
  button when the browser had focused it. Both pages; the grill-me page
  restores only while the same question is still selected.
- New `relocate --id <id> --dir <folder>` command (#5). It points a
  registration whose folder is gone at the folder's canonical new path and
  changes nothing else: ID, URL, registration time, role, goal and fields this
  version does not know stay, and the folder is neither read nor written, so a
  retained grill-me archive stays frozen. It refuses while the old folder still
  exists or cannot be checked, for a target with a symlink in its path, inside
  the registry or registered to another dashboard, and while the registry has
  an unreadable entry. This version has no rollback for a relocation; treat
  the target as final. `register` updates, `relocate` and `archive` now
  serialize on a per-project lock, so a racing `archive` is never undone by a
  later write, and `relocate` also holds the registry-wide lock, so two
  relocations never land on one folder.
- Waiting on others items are easier to read (#2). Each item is a stacked
  block whose status wraps, with lines for who it waits for, the next action
  and owner, what could speed it up, the delivery estimate, and when the wait
  began and its facts were last checked. A missing value is shown as not
  published or unknown, never guessed, so existing items stay valid. Check
  times are shown as plain facts with no staleness warning. When the Stuck
  panel is empty, the Waiting panel takes the full width and the empty Stuck
  panel sits below it. Items are not grouped, hidden, merged or closed
  automatically.
- New optional `waitingOnOthers` fields (#2): `checkedAt` for the last actual
  check of the dependency, `accelerate` for what could speed it up,
  `estimate` for a reported delivery estimate with its required `source` and
  `checkedAt` (shown as passed once its time is over, never derived from the
  wait start), and `dependency` for one explicit link to the awaited PR,
  review or issue. The skill asks for one item per actual dependency.
- `validate` and `status` warn about duplicate `waitingOnOthers` IDs (#2).
  The warning is advisory and publication succeeds.
- Permission and secret cards are easier to act on from the dashboard page
  (#24). Fenced code blocks (` ```sh ` … ` ``` `) in card `instructions` and
  `detail` render as code, each with its own keyboard-accessible **Copy**
  button that copies the exact block body without fences or language label.
  The whole-instructions **Copy** stays. This change recognises only fenced
  blocks; the small text format for the surrounding text is the #25 entry
  below. The grill-me interview page does the same for its instructions.
- Open permission and secret cards show a **Required reading** line above the
  instructions with the card's evidence and published artifact links; it
  takes the place of the plain Evidence line on those cards (#24).
- `validate` and `status` warn when a permission or secret card tells the
  operator to read or run a document-like file, such as `NOTES.md` or a
  `README`, and has no http(s) or origin-relative `evidence` URL and no
  `artifacts` (#24). The operator cannot open repository paths from the page.
  The check is a heuristic on English and Norwegian phrasing: fenced blocks
  and inline backtick commands containing spaces are not scanned, paths
  without an extension never warn (only listed bare names such as `README`
  do), and it can miss other phrasings. The warning is advisory and
  publication succeeds. The skill now asks for self-contained cards: literal
  commands in fenced blocks, where to run them, and the expected result.
- Cards, messages and ack notes are easier to read (#25). Card `why`,
  `instructions`, `detail` and decision text, operator messages and agent
  ack notes on the dashboard and in grill-me History, and grill-me saved
  answers and review checkpoints now show paragraphs, flat bullet lists (`-`
  or `*`), numbered lists that keep each item's number, and
  single-backtick inline code. Line breaks and leading spaces are kept, so a
  bullet list typed into a message no longer collapses into one line. Fenced
  blocks inside messages and ack notes get their own **Copy** button, as in
  cards. This is a small fixed format, not a Markdown engine: headings,
  tables, images, emphasis, links and HTML show as typed, and unknown or
  unclosed syntax stays readable text. The question, options, labels,
  recommendation, if-unanswered default, context labels, task notes, events,
  waiting items and project information keep their plain presentation.
  Stored text, CLI output and every Copy action stay raw.
- `pending`, `wait` and `watch` treat a postpone trigger (`revisitWhen`) like
  the other reply fields (#17): masked, then cut at 1,000 characters in the
  preview. Masking changes only legacy or hand-written `replies.jsonl` lines,
  since the service already refuses new triggers that look like secrets. The
  preview cut is new for this field: a trigger longer than 1,000 characters
  (the service accepts up to 2,000) now ends in the truncation marker with
  `truncated: true`, and `--full` prints it whole. Masking happens before the
  cut, so `redacted` is true even when the match lies past it. Stored logs are
  unchanged.
- Narrower secret filter for replies (#1). A label followed by a line of prose,
  public endpoint URLs and status words are accepted, for example
  `Token: pending`, `URL for Access Token: https://…/oauth/token/` and
  `client_secret = none, api_key: [unset]`, Markdown-wrapped labels and values,
  and `Bearer` followed by a prose word such as `token` or `authentication`.
  Real tokens, private keys, quoted values, other Bearer values, OAuth `code=`
  in URLs and a bare value alone on the line after a label (`Token:` then
  `hunter22`) are still rejected and masked.
  Known secret-bearing URL formats are now rejected and masked with or without
  a label: Slack and Discord webhooks, signed `X-Amz-Signature` and
  `X-Goog-Signature` values, and Azure SAS `sig=` with `sv=`/`se=`. Unknown
  webhook providers and secret paths in no known format are not recognised.
- A reply refused as a possible secret keeps its draft on the dashboard page,
  which shows the matching parts locally and offers **Copy for terminal**: the
  full draft and its card or note reference, to paste into the agent's
  session. Copying sends, stores and acknowledges nothing (#1). The grill-me
  interview page does the same since #6.
- Secret 422 responses now include `patterns` and `field` (`text`, `context`
  or `trigger`). The rejected text is never echoed or logged (#1).
- `nix flake check` provides `node`, so the Python/JS secret-pattern parity
  test runs there; elsewhere it skips without `node` (#1).
- The JWT secret pattern runs in linear time (#7). Detection, highlighted
  ranges and masking are unchanged. A long legacy log line of repeated `eyJ-`
  took 2 to 3 s to mask at 100 KB and over a minute at 1 MB; it now takes
  about 18 ms and 126 ms (Python 3.14, AMD Ryzen AI 9 HX 370). The browser's
  `secret-spans.js` with the full pattern list, timed in node 22, went from
  5.3 s to 1.3 ms at 100 KB. The JWT entry in a secret 422 body's `patterns`
  now carries `"group": 1`, the capture group that holds the secret; a pattern
  entry may carry `group`, and `SecretSpans.compile()` now returns
  `{re, group}` objects instead of bare `RegExp`s.
- The grill-me interview page keeps drafts only in page memory (#6). Answer,
  discussion and postponement text, the selected option, the revisit trigger,
  the archive note and outcome survive question changes, mode changes, polling
  and failed submissions, but a reload or leaving the page loses unsaved input.
  The page writes nothing to `sessionStorage` or other browser storage any more; the
  page removes its old autosaved draft entry for that interview and viewer
  without reading it, and leaves other entries alone.
- An interview answer, changed answer, discussion or postponement refused as a
  possible secret keeps its draft, names the refused field and shows the
  matching parts with **Select in field** (#6). **Copy for terminal** copies the
  full draft with the dashboard ID, question and version, interaction, the
  replaced reply for a changed answer, the selected option, the revisit trigger
  and attachment names. Copying saves, sends, acknowledges, requests review and
  archives nothing. If the clipboard is blocked, the text appears selected for
  copying by hand.
- A grill-me archive note that matches a secret pattern is refused before
  anything is archived (#11): HTTP 422 with `field: "note"` and the shared
  patterns, or exit 1 from `discussion archive --note`. Neither echoes the
  note. The session stays active; the interview page keeps the note in memory,
  shows **Why it was not archived** with the matching parts and **Select in
  field**, and offers **Copy for terminal** with the dashboard ID and proposed
  outcome. Archiving an already archived session still returns its receipt.
- Notes in existing archive receipts are shown with detected secrets masked on
  every output: the interview page, the overview's Archives list and linked
  summaries, the archive API response and the CLI (#11). The receipt file and
  the internal lifecycle record are unchanged.
- New document [docs/persisted-fields.md](docs/persisted-fields.md): an
  inventory of every client-supplied value the HTTP service stores, with its
  validation, storage, outputs and tests at one pinned revision (#12). It
  records findings for the Product Owner and changes no behaviour.
- Re-registering a dashboard ID for the same folder through a new path, for
  example after a checkout was renamed and the old path became a symlink, now
  stores the canonical new path (#4). Removing the obsolete alias afterwards
  no longer hides the dashboard. ID, original registration time, omitted
  metadata and all dashboard data are preserved; a genuinely different folder
  is still refused. A `watch` or Codex watcher running during the
  re-registration stops once and must be re-armed.
- Project information (#3, backend). A status document may carry a validated
  `projectInfo` section: cards with summary, execution `context`, links,
  facts, instructions, commands, verification and artifacts
  ([docs/project-info.md](docs/project-info.md)). `status` and `validate`
  refuse unknown keys, over-limit text, links that are not `http(s)` without
  userinfo or a root-relative path, and any string matching the secret
  patterns or a password embedded in a URL, naming the path and rule but never
  the value. They warn when a verification no longer matches a card's commands
  or context. `register --id <project>/project-info` defaults its folder to
  `$XDG_STATE_HOME/agent-dashboard/projects/<project>/project-info`, so it
  needs no checkout and survives every work dashboard. Upgrade note: a
  dashboard already named `<project>/project-info` becomes that project's
  guide. It leaves the dashboards table and the project counts, its
  `projectInfo` section (if any) is validated before exposure, and `register`
  without `--dir` refuses with a message naming its existing folder (pass
  `--dir <that folder>`, or archive it, move the folder and register again).
  `GET
  /api/dashboards?project=` and that dashboard's `state.json` carry a
  re-validated `projectInfo` object with per-command verification coverage,
  delivery state and unacknowledged requests; the reserved dashboard is left
  out of the dashboard list and project counts, and `projectInfo` on any other
  dashboard is ignored. Notes accept `context.section` `projectInfo`.
- Project information (#3, pages). The project overview `/p/<project>/` shows
  a "Project information" section below the active dashboards: nothing when
  there is no readable reserved dashboard, one line when it is enabled but
  unpublished or invalid, otherwise the maintainer, handover note and one card
  per entry with its execution context and links, and a keyboard-operable
  Details part with facts, derived instructions, commands (verbatim, with a
  Copy button and a per-command badge: verified, not covered because the
  context or the command changed, or not verified), uncertainty, the
  verification and its bound context, and artifacts. It states whether a
  watcher is listening ("No watcher armed; the agent is not listening" when
  none was armed; after a watcher delivered a wake-up and exited, that none is
  listening now) and how many requests are unacknowledged.
  Writers get "Ask the responsible agent" on each card: the request is stored
  as a contextual
  note on `<project>/project-info`, the draft survives live updates, and a
  secret refusal points at the matching part of the draft. The reserved
  dashboard's own page renders the same section from the same shared script
  (`web/project-info.js`), reuses its message box for requests, and no longer
  lists `projectInfo` under "Other data".
- Project information requests: after a secret refusal, editing the draft
  re-matches it as the dashboard page's reply box does, so "Select in draft"
  marks the part that still matches and the explanation says when nothing
  does. Before, it kept the refused text's positions and selected unrelated
  text.

## 0.2.0rc2 — 2026-10-23

GitHub beta source snapshot.

- MIT license, clean source history and generic examples.
- Install and upgrade from a retained GitHub clone using uv and Python 3.11+.
- Use the project LaunchAgent label and unload/remove any previous plist.
- Keep the existing dashboard behavior and known native/client limitations.

## 0.2.0rc1 — 2026-10-22

Linux/macOS release candidate.

- Install a wheel with uv and Python 3.11+, without Nix or a source checkout.
- Export the bundled agent skill using `agent-dashboard skill export`.
- Diagnose paths, configuration, clients and service identity with `doctor`.
- Detect an old running service after upgrading the installed CLI.
- Follow native Linux systemd user and macOS LaunchAgent setup instructions.
- Preserve the existing local state and dashboard format across upgrades.
