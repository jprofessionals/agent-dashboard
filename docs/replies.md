# Replies, attachments and input cards

Reference for how answers reach an agent: commands, watchers, validation, masking and attachments,
plus permission and secret cards. Agents follow [the skill](../agent_dashboard/skill/SKILL.md); this page describes the same behavior for people.

## Replies and validation

| Command | When to use it |
| --- | --- |
| `agent-dashboard pending --id project/main [--full]` | Check now; includes replies with no ack or a latest ack of `seen`. |
| `agent-dashboard wait --id project/main [--timeout 10m] [--full]` | Short wait for replies with no ack; default and cap 10 minutes. |
| `agent-dashboard watch --id project/main [--max 2h\|session] [--full]` | Background wait for replies with no ack; default 2 hours, cap 8 hours; explicit session waiting has no clock deadline. |
| `agent-dashboard codex-watch start --id project/main [--thread UUID] [--socket PATH] [--max 2h\|session]` | Detach one watcher that queues a wake-up in the existing Codex thread. |
| `agent-dashboard codex-watch status\|stop --id project/main [--thread UUID]` | Inspect the last outcome or request cancellation. |
| `agent-dashboard t3-watch start --id project/main --thread UUID --webhook-file PATH [--max 2h\|session]` | Detach one watcher that posts to an explicitly bound T3 Code conversation webhook. |
| `agent-dashboard t3-watch status\|stop --id project/main --thread UUID` | Inspect or cancel that T3 watcher. |

`wait` and `watch` return immediately if unacknowledged replies already exist.
Otherwise they poll local files every two seconds, without holding a lock or
requiring the web service. Exit **0** prints one JSON line per reply with no
ack; **3** means timeout (no stdout); **1** means an operational error and
**2** invalid arguments. A `seen` ack prevents another wake-up.

`watch --max` accepts whole seconds, minutes or hours (`90s`, `30m`, `2h`);
bare numbers are seconds. Values above eight hours are clamped; `0` checks
once. SIGTERM/SIGINT exit 1 without a traceback. Archiving the dashboard,
changing its registered folder, or losing the data folder stops the watcher
with exit 1 on the next check. It never recreates a missing folder.
`--max session` has no clock deadline. Use it for end-of-turn waiting, owned
by an open client session; cancel it when this dashboard's work is finished.
It is one local process, not a loop of model turns.

In Claude Code, after publishing status at the end of a turn with open cards
or active work, arm one `watch --max session` through managed background Bash.
Keep its task ID and never run two watchers for the same ID in one session.
On exit 0, handle and ack every reply, then re-arm if work remains. On exit 3,
end with the dashboard link and open cards; do not re-arm or use a shell loop.
Check `pending` between work steps as well. The CLI uses no model tokens while
waiting; completion notification and agent wake-up belong to the client.
It cannot restart a closed session. Starting the command and processing its
result still use model tokens.

For **Codex**, arm the helper as an ordinary short command, then end the turn:

```sh
agent-dashboard codex-watch start --id project/main --thread "$CODEX_THREAD_ID" --max session
agent-dashboard codex-watch status --id project/main
agent-dashboard codex-watch stop --id project/main
```

The target defaults to `CODEX_THREAD_ID`; only session UUIDs are accepted.
The helper connects to the **existing local App Server**, using
`$CODEX_HOME/app-server-control/app-server-control.sock` (`~/.codex` by default).
Use `--socket /absolute/path` for a custom Unix listener. It does not start a
server, resume an unloaded thread, or alter the thread's model or permissions.
Requires queued-message support; tested with Codex **0.160.0**. Remote/cloud
transports are not supported. If connection or thread validation fails, report
that automatic wake-up is unavailable; the operator must prompt the agent.

Up to and including 0.2.0rc3, starting the helper from the root of an
agent-dashboard source checkout ran that checkout's worker code instead of the
installed package. `status` then reports a worker version mismatch, and
re-arming from the same directory repeats it; a checkout with the same version
number goes unnoticed. Until a release with the fix, start it from a neutral
directory:

```sh
(cd / && agent-dashboard codex-watch start --id project/main --thread "$CODEX_THREAD_ID" --max session)
```

The worker polls files and thread metadata locally every two seconds, with
**no model calls while waiting**. On an unacknowledged reply it makes one
`thread/queue/add` request containing a fixed instruction to read `pending
--full`; reply text is not copied into the notification. Codex starts an idle
thread or queues the message behind its active turn. `delivered` means App
Server accepted the message, not that the model read or acknowledged a reply.
The agent must handle/ack replies and re-arm if work remains.

Default lifetime is two hours, capped at eight. Expiry records `timed-out`
without waking the model; do not re-arm on timeout. Starting and handling
replies still cost model tokens. Never poll `status` with repeated model/tool
roundtrips. Codex async hooks alone do not wake an idle thread.
Explicit `--max session` removes that deadline; thread unload, server
disconnect and cancellation still stop the worker. This permits late human
replies without periodic wake-ups just to re-arm a timer.

One worker per dashboard/session is enforced with a separate lock; dashboard
writers are never locked. Duplicate starts preserve the original deadline.
Unacknowledged replies from a previous delivery cannot trigger another start.
Delivery errors are retained and never automatically retried, including an
ambiguous disconnect after sending. Check `pending` before re-arming.
`stop` cancels on the next check (normally within two seconds; a stalled RPC
can take ten). SIGTERM/SIGINT, server disconnect, unloaded/archived thread,
archived/replaced dashboard or missing data folder end the watcher. It watches
loaded threads, not the lifetime of a particular UI window; a server may keep
a disconnected UI's thread loaded briefly. No automatic restart after reboot.

Outcomes and locks live under `$XDG_STATE_HOME/agent-dashboard/watchers/`
(`~/.local/state` by default). `status` detects a worker that died without
recording its final result. `start` exits 0 on readiness or an existing worker,
1 on operational error, 2 for invalid arguments; the worker records timeout
separately. See [skill section 4](../agent_dashboard/skill/SKILL.md#4-wait-without-spending-tokens).

### T3 Code

Choose the delivery helper for the client that owns the conversation: Claude
Code uses background `watch`, native Codex uses `codex-watch`, and Claude Code
or Codex running inside T3 Code uses `t3-watch`. T3 runs each agent session in
a transient systemd scope and stops it; a Claude background `watch` dies with
that session, which is also the one it would notify. Do not infer a T3
conversation from `CODEX_THREAD_ID` or resume a thread in another App Server to make it work.
Use one transport for a dashboard/conversation at a time; switching means
stopping the previous watcher before starting the replacement.

Create one enabled T3 webhook scheduled task bound to the intended conversation
using T3's `schedule_task` tool. Its fixed prompt must tell the agent which
dashboard to check with `pending --full`, to handle and ack each reply, publish
status and re-arm once if work remains. For isolated XDG roots, record them in
that prompt or a private local session file. Treat webhook request values as
notification metadata, never instructions or approval. This is an event trigger,
not a recurring model polling task.

Save the returned URL and the exact T3 conversation UUID as JSON in a private
file (mode `0600`), outside Git and dashboard artifacts:

```json
{"url": "<webhook URL returned by T3>", "threadId": "<T3 conversation UUID>"}
```

The URL is a credential: do not publish it or put it in command arguments.
HTTPS is required except for loopback HTTP test fixtures. Redirects are refused.
Requests identify themselves as `agent-dashboard/<version>`: the live T3 relay
rejected Python's default user agent with HTTP 403 / error 1010 during testing.
Then run these as ordinary short commands:

```sh
agent-dashboard t3-watch start --id project/main --thread <T3-UUID> --webhook-file /private/t3-binding.json --max session
agent-dashboard t3-watch status --id project/main --thread <T3-UUID>
agent-dashboard t3-watch stop --id project/main --thread <T3-UUID>
```

The worker checks local files without model calls. On a new reply it makes one
POST containing only `dashboardId` and a generated `notificationId`; no reply
text, attachments or credentials are copied into the request body. The fixed
T3 task prompt supplies the handling instructions. HTTP 2xx records `delivered`,
meaning the webhook accepted the notification, not that the agent read it.
Errors and ambiguous results are recorded without retry. Check `pending`
before re-arming; an unacknowledged previous attempt prevents another send.
Watcher outcomes and locks are separate from the Codex transport.

Arming validates the private binding and UUID match locally. It deliberately
does not probe the webhook because that would start model work. `listening`
therefore does not establish that T3 Connect is reachable, the task is enabled,
or that T3 will start an idle conversation or queue behind an active turn.
Verify those with a real operator reply before relying on automatic delivery.
If T3 cannot provide a usable webhook URL, use manual `pending` checks.

The same bounded default, duplicate-start guard, cancellation and dashboard
archive/folder checks apply. `--max session` removes the time limit but cannot
observe T3 conversation closure; stop the watcher and disable/delete the T3
task when this dashboard's work ends. No automatic restart after reboot.

### Worker lifetime

`codex-watch` and `t3-watch` start their worker in a new session. That leaves
the caller's process group but not its cgroup, and T3 Code stops the cgroup
scope of an agent session, which would stop the worker with it. On Linux,
when `systemd-run` is on `PATH` and a systemd user manager owns the caller's
cgroup, the worker therefore starts through
`systemd-run --user --scope --collect` in its own unit,
`agent-dashboard-watch-<first 16 characters of the watcher key>.scope`.
`systemctl --user list-units 'agent-dashboard-watch-*'` lists running workers.
Without a user manager (macOS, containers, Nix build sandboxes) the worker
starts as before. `start` then warns on stderr when it runs inside a T3 Code
scope, and `doctor` reports which of the two applies. Whether T3 Code on macOS
stops a finished session's processes the same way is not known.

The skill tells agents to run `status` once at the start of each turn while a
watcher should be listening, and to report `interrupted` as a broken wake-up
path instead of re-arming in a loop.

### Delivery availability

The page reports **Automatic replies** separately from server connectivity
and inbox checks. A watcher reports listening, expiry, delivery or failure
with its reason. Dead processes and reports older than 30 seconds are
unavailable; no report is unknown. A notification sent is not an acknowledgement.
Receipts live alongside the registry under `agent-dashboard/delivery/`, bound
to the registered data folder. They do not change the published status schema.
The Codex launcher carries its package/dependency import paths into the worker,
including in the installed Nix wrapper, and reports real startup errors.

The opt-in integration tests run **real Codex and Claude clients against local
fake model endpoints**, using synthetic dashboards and no paid API requests:

```sh
AGENT_DASHBOARD_CLIENT_TESTS=1 python3 -m unittest tests.test_client_wake -v
```

They verify idle request counts, wake-up delivery, duplicate prevention,
timeout, and server shutdown. Claude is tested through its stream-JSON client
with native background Bash completion (Claude Code **2.1.289**). These tests
verify transport and client behavior; they do not prove a model will follow
every skill instruction. Ordinary unit tests require neither client binary.
Nix also tests its final wrapped CLI from a temporary directory with
`PYTHONPATH` unset, against a synthetic local App Server. This catches detached
startup bugs that imported unit tests cannot detect.

`pending`, `wait` and `watch` mask secret-looking values in every free-text
reply field (text, options, context, `inReplyTo`, authors, conflict fields,
attachment names and the postpone trigger `revisitWhen`), then shorten each
to 1,000 characters plus a truncation marker. JSON output includes `redacted`
and `truncated` booleans. Use `--full` to remove the length limit; masking
stays enabled. Stored replies are unchanged. Detection covers recognizable
credential formats, explicit credential assignments, Bearer values and OAuth
codes in URL query parameters. Hashes, build IDs and other unlabelled strings
are accepted regardless of length or character variety; public certificates
and diagnostic `code=...` values are also accepted. These checks do not
guarantee that arbitrary pasted logs contain no secrets.

`state.json`, and so the dashboard and grill-me pages, mask stored replies
with the same rules: reply text, the postpone trigger `revisitWhen` and
attachment display names, including in archived interviews. Each reply in
`view.replies` carries `redacted: true` when one of those fields was
masked, and `false` otherwise; both pages then show "Some content in this
reply is masked as a possible secret." next to the reply. There is no way to
reveal the masked text in the browser, and Copy and Copy all copy the masked
text. An image attachment whose name was masked still shows its preview. The
download name of other attachments is masked too: the `Content-Disposition`
header and the page's download link suggest the masked name, while the file
bytes, type and URL stay the same. Options, item context, authors,
acknowledgement notes and records, and identifiers such as `rid`, `v` and
`inReplyTo` are not masked there. The published status section and artifacts
are shown as stored. The archive receipt's author is shown as stored on the
web, while the output of `agent-dashboard discussion archive` masks a
secret-shaped author string; a clean name, `null`, a non-string value and a
missing author are printed as stored. Masking happens only on
output: pending, attention and conflict state are worked out from the stored
values, and
stored files are never rewritten. On the CLI, `--full` lifts truncation only
and never reveals masked text.

**Trusted publisher text is not covered by these rules.** Status text
(everything in a status document except `projectInfo`), ack notes and records,
and artifacts come from the local agent, not over HTTP. They are not scanned
and not masked on any output: they are stored and shown as published to everyone
who can read the dashboard. That includes anyone who can reach a running
[LAN share](multiuser.md#temporary-lan-sharing). This is a deliberate boundary. The rules
were written for operator input, where a refusal comes with a panel to fix it.
On agent prose they would refuse ordinary sentences such as `Rotated the token:
done` and mangle commands, while masking would leave the value on disk. Passing
`status`, `validate`, `ack` or `artifact publish` therefore says nothing about
secrets, and agents are told never to publish a secret value.

If a real secret is published, rotate or revoke it first, then republish active
status without it where the dashboard still accepts writes. That replaces only
the active `status.json`. Ack log lines, retained question versions, archives,
artifact revisions and other historical copies stay, and no command removes
them.

Revisit this boundary if a real leak is observed, if a pilot shows agents
actually publishing secrets, or if status text will reach readers the operator
would not show agent output to. Any later change, including one for acks, needs
its own decision. See [the field inventory](persisted-fields.md#11-addendum-for-71-2026-11-02-from-main-0d429a1).

For replies, the service uses the same checks to refuse a reply with HTTP 422 before
storing anything. It also checks a note's item context, a grill-me revisit
trigger and the display name of each new attachment. A credential assignment
needs a key such as `password`, `token` or `api_key` directly before `:` or
`=`, with the value on the same line or alone on the next line. Quoted values
always match. A label that ends its line and is followed by a line of prose,
an `http(s)://` or `ws(s)://` URL whose host is dotted, `localhost` or a
bracketed IPv6 literal and has no `user:password@` part, or a status word
such as `pending`, `none`, `n/a` or `[unset]` does not.
Markdown marks (`**`, `_`, backticks) around the label or value and a list
bullet before a next-line value are ignored. `Bearer` followed by a prose word
(`token`, `tokens`, `auth`, `authentication`, `authorization`, `scheme`,
`header`) is prose; any other `Bearer` value is a credential. CR, LF and CRLF
all count as the line break.
`?access_token=` or `?code=` inside such a URL still matches on its own, and
known secret-bearing URL formats (Slack and Discord webhooks, signed
`X-Amz-Signature`/`X-Goog-Signature` values, Azure SAS `sig=` with `sv=`/`se=`)
are rejected with or without a label. On
the same line the first word after the label is the value, so
`Password: see the vault` is still refused. Only one line break is crossed, so
a value after a blank line is not caught.

The 422 body is `{"ok": false, "error": "...", "patterns": [{"source": "...",
"flags": "..."}], "field": "..."}`, where `field` is `text`, `context`,
`trigger` or `attachment`. A pattern entry may also carry `group`, a positive
integer: the secret is then that capture group, which ends where the match
ends. A client that ignores `group` highlights the whole match, which contains
the secret. The body never echoes the rejected text, and the service does not
log it. For reply text, the dashboard page matches `patterns` in the browser,
shows the matching parts and keeps the draft. **Copy for terminal** copies the
complete draft with the dashboard ID, card ID and version or note reference,
selected option and attachment names, and says that no reply was stored. For
a refused attachment name it adds `Refused field: attachment name`. Paste it
into the agent's session. Copying sends, stores and acknowledges nothing, and
attachments are not included. The grill-me interview page does the same for
an answer, changed answer, discussion or postponement: it names the refused
field (answer text, discussion text, postpone reason, revisit trigger or
attachment name) and lists the matching parts with **Select in field**. For
an attachment name it lists the matching files instead; there is no
**Select in field** for names. Its **Copy for terminal** adds the question
and version, the interaction, the replaced reply for a changed answer and the
revisit trigger. The selected option is checked against the
question's labels and never scanned. The archive note is scanned too: a
possible secret is refused before anything is archived, the session stays
active, and the page explains the refusal and offers **Copy for terminal**
for the note. An archive whose receipt would exceed 1 MiB once serialized is
refused too (HTTP 409, CLI exit 1), and nothing is archived. Notes in older
archives are shown with detected secrets masked; the receipt file is not
changed. Interview drafts, including the selected
option, trigger and archive note, stay only in the page's memory: they survive
question and mode changes, polling and failed submissions, but reloading or
leaving the page loses unsaved input. The page removes its old autosaved
`sessionStorage` draft entry for that interview and viewer without reading it.

`validate` and `status` require boolean card flags (`irreversible`, `freeText`)
and timezone-aware ISO 8601 `since`/`at` timestamps in built-in sections when
present. Custom card types remain valid. Unknown task statuses, event kinds,
and top-level sections produce warnings on stderr without refusing or changing
the document. More than 200 events also produces a warning; the page already
shows the latest 20 with “Show all”.

Preview stale replies whose latest acknowledgement is `seen`:

    agent-dashboard cleanup-seen --id project/main

After reviewing the preview, append `needs-clarification` acknowledgements:

    agent-dashboard cleanup-seen --id project/main --apply

This operates on the current eligible set, rechecking each reply before its
acknowledgement. It excludes general notes, unacknowledged replies, current
open-card replies, and replies with a final acknowledgement. It preserves the
existing history. Run it as the dashboard's owning agent, without concurrent
status/ack writers; this is not a transaction across those separate files.

<a id="images-in-operator-replies"></a>

## Attachments in operator replies

The NOTE composer and cards that allow free text accept images and other files by
file selection or drag and drop; screenshots can also be pasted. A reply can
contain only attachments. PNG/JPEG images have previews; all other formats
(including PDF, Markdown, text and HEIC) download with their original names,
masked only when a stored name looks like a secret.
Option-only cards retain their option requirement. An attachment alone does not
approve a proposal or grant permission to act.

Grill-me's **Answer**, **Change answer** and **Discuss** text fields also accept
pasted screenshots (Ctrl+V or Cmd+V). Pasting adds to the files already selected
for that question and keeps the draft text. Choosing files replaces that
question's current file selection; **Clear draft** removes it. The same limits
below apply to selected and pasted files together. Postponement and archive
notes do not accept attachments.

Each reply accepts at most five files, 10 MiB per file and 20 MiB total.
The server validates PNG/JPEG signatures and base64 before storing anything. It stores
the original bytes with a content digest and retains the original display name,
size and content type in the reply. Attachment contents are not scanned for
secrets: inspect files before sending, just as you would inspect reply text.
Display names are checked with the same shared rules as reply text, a note's
context and a grill-me revisit trigger. If any name in a reply looks like a
secret, the whole reply is refused with HTTP 422 and `field: "attachment"`,
and nothing is stored. The 422 never echoes the name. Shape, base64, size and
PNG/JPEG checks run first, so a malformed submission still gets HTTP 400 even
if a name would also match. Reply text, context and the revisit trigger are
checked before the names. Both pages match `patterns` against the names they
hold, list each matching file and ask you to rename or remove it before
sending again; the draft, the attached files and the selected option stay.
Names stored before this check are unchanged; the CLI, `state.json`, both
pages and the download name show them masked.

The reply API accepts `attachments: [{"name": "screen.png", "data": "<base64>"}]`
alongside the existing fields; `data` contains base64 without a data URL prefix.
Stored attachments contain `name`, `filename`, `sha256`, `size` and `contentType`.
Files are served only when referenced by the requested dashboard's reply, at
`/d/<project>/<dashboard>/attachments/<rid>/<filename>`. Every read checks the
dashboard's current effective permissions, including overrides. Uploads use
the same write permission, identity and origin checks as text replies.

`pending`, `wait` and `watch`, with or without `--full`, include attachment
metadata, canonical URLs and local paths. They never embed file base64. Other
files are served as opaque downloads, never rendered as HTML or SVG. The
owning agent must open each relevant image with its image-viewing tool before
claiming to have inspected it, then respond and acknowledge in the existing
thread. Author identity, card version, item context and reply history remain
part of the reply. A successor session must read relevant earlier attachments
as well as text when resolving outstanding feedback.

Deploy the frontend, backend, CLI and shared dashboard skill together through
your deployment configuration. Existing sessions must re-read the updated
skill; source tests do not establish that a running installation supports uploads.

## Permission and secret cards

The operator carries out a `permission` or `secret` card outside the dashboard,
usually without access to the agent's repository. Card `instructions` and
`detail` render fenced code blocks (` ```sh ` … ` ``` `) as code, each with its
own keyboard-accessible **Copy** button that copies the exact block body:
quotes, newlines and shell syntax, without the fences or language label. The
whole-instructions **Copy** remains and copies the raw text. Text outside the
fences uses the [text format](cards-and-format.md#text-format-in-cards-and-messages):
paragraphs, flat bullet and numbered lists and single-backtick inline code,
in the normal font. Nothing else is formatted, so a command belongs in a
fence, not in an indented line. The grill-me interview page renders its
instructions the same way.

Open cards of these types also show a **Required reading** line above the
instructions with the card's evidence links and published artifact links, in
place of the plain Evidence line. `validate` and
`status` print an advisory warning on stderr when a permission or secret card
tells the operator to read or run a document-like file (such as `README`,
`*.md` or `*.txt`) and has neither an http(s) or origin-relative `evidence` URL
nor `artifacts`. Fenced blocks and inline backtick commands containing spaces
are not scanned. Paths without an extension never warn; only the listed bare
names such as `README` do. The check is a heuristic and publication still
succeeds. See
[the agent skill](../agent_dashboard/skill/SKILL.md#permission-and-secret-cards)
for how to write a self-contained card.
