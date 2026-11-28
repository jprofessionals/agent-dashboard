# Persisted HTTP fields: inventory

Inventory for issue #12: every client-supplied value the HTTP service stores,
how it is validated, where it is stored and where it is shown again. It
describes revision `266975a` (PR #14 head); line references point there.
Issue and PR numbers, revisions and branch names on this page come from the
project's earlier history and tracker, which were not published. The `file:line`
links open the current file, so their line numbers can differ.
Later changes are marked inline where they alter a row or a finding (#3 in
section 7, #17 in the `revisitWhen` row and finding F3). It is a review aid,
not a policy: it authorises no implementation.

## 1. Scope and method

**Write paths.** `do_POST` accepts exactly two routes, `/d/<id>/reply` and
`/d/<id>/discussion/archive` ([server.py:616][s616], dispatch at
[server.py:631][s631]). Both require `Content-Type: application/json`
([server.py:623][s623]); there is no multipart path. Attachments arrive as
JSON objects `{name, data}` with base64 data.

**Bounded destinations.** The reply handler builds the stored record from
named keys only ([server.py:405][s405] to [server.py:413][s413]); unknown body
keys are dropped. A body `author` is ignored, too. HTTP writes reach exactly
three places:

- `replies.jsonl`, one appended line per reply ([server.py:417][s417],
  [store.py:157][st157]).
- `attachments/<rid>/<sha256>.<png|jpg|bin>` ([server.py:416][s416]).
- `discussion-archive.json`, written once ([discussions.py:253][d253]); since
  #36 only when the serialized receipt fits `store.MAX_STATUS` (section 10).

`status.json`, `question-history/`, `discussion.json`, `inbox.json`, acks,
artifacts and the registry are written only by the CLI (section 3).

**Persisted client-supplied string**: any value taken from the request body or
request headers that ends up in one of those three places.

**Dispositions.**

- **Scan**: refused with 422 and the shared patterns when
  `redaction.has_secret` matches ([redaction.py:132][r132], refusal shape at
  [server.py:52][s52]).
- **Fixed set or reference**: only values from a closed set or that name an
  existing record are accepted. Such a field is not arbitrary text.
- **Exempt**: stored without a scan, with a stated reason.

**Outputs, abbreviated in the tables.**

- **SJ**: `/d/<id>/state.json`. `view.replies` copies each stored reply
  ([state.py:124][t124], served at [server.py:553][s553]). No reply field is
  masked there.
- **WEB**: the dashboard and interview pages, which render SJ values escaped but
  unmasked.
- **CLI**: `pending`, `wait`, `watch` and `cleanup-seen` print
  `_reply_output`, which masks `text`, `option`, `context`, `inReplyTo`,
  `author`, `conflict` and attachment names ([cli.py:124][c124],
  [cli.py:136][c136]).
- **OV**: `/api/dashboards`, which carries no reply fields, only the archive
  receipt ([server.py:186][s186]).

## 2. Inventory

### POST /d/&lt;id&gt;/reply (16 fields)

| Field | Constraints | Disposition | Stored | Outputs | Tests | Gap |
|---|---|---|---|---|---|---|
| `id` | `NOTE` or card-ID regex ([server.py:248][s248], [validate.py:11][v11]) | Reference: a non-NOTE id must name an open card ([server.py:300][s300]-[308][s308]) | replies `id` | SJ, WEB, CLI | test_server::test_request_checks, ::test_not_open_cards_refused | None |
| `v` (int) | int ≥ 1; NOTE forced to 0 ([server.py:274][s274]-[278][s278]) | Not a string | replies `v` | SJ, CLI | test_server::test_request_checks, ::test_note_always_accepted_with_v0 | None |
| `text` | string ≤ 8000, valid UTF-8 ([server.py:251][s251], [258][s258]) | Scan ([server.py:279][s279]) | replies `text` | SJ, WEB unmasked; CLI masked | test_server::test_recognizable_credentials_refused, ::test_secret_rejections_carry_patterns_but_never_the_value, ::test_lone_surrogate_refused; test_discussions::test_refused_interview_inputs_name_the_field_and_change_nothing | Legacy lines unmasked on SJ (F4) |
| `option` | string 1 to 200 ([server.py:254][s254]); refused on NOTE ([server.py:263][s263]) | Fixed set: one of the card's published labels ([server.py:310][s310]-[312][s312]); a card with no options accepts none | replies `option` | SJ, WEB; CLI masked | test_server::test_option_only_reply, ::test_note_always_accepted_with_v0; test_discussions::test_refused_interview_inputs_name_the_field_and_change_nothing | None |
| `context.section` | NOTE only ([server.py:265][s265]); refused in interviews ([server.py:336][s336]); one of `tasks`, `stuck`, `waitingOnOthers` ([state.py:12][t12], [18][t18]); since #3 also `projectInfo`, resolved against `projectInfo.cards` by `title` (`agent_dashboard/state.py`, `CONTEXT_FIELDS`) | Fixed set; also scanned with the other values ([server.py:267][s267]) | replies `context` | SJ, WEB; CLI masked | test_server::test_invalid_context_and_conflicting_followup_never_append | None |
| `context.id` | as `section`; non-blank string ≤ 200 ([state.py:20][t20]) | Scan ([server.py:267][s267]). No reference check: the item may be missing, shown as `contextState` ([state.py:31][t31]) | replies `context` | SJ, WEB; CLI masked | test_server::test_invalid_context_and_conflicting_followup_never_append (length only) | Scan of `id` untested (R4) |
| `context.label` | as `section`; non-blank string ≤ 500 ([state.py:20][t20]) | Scan ([server.py:267][s267]) | replies `context` | SJ, WEB; CLI masked | test_server::test_invalid_context_and_conflicting_followup_never_append, ::test_secret_rejections_carry_patterns_but_never_the_value; test_cli::test_context_labels_are_masked_without_mutating_stored_replies | None |
| `inReplyTo` | NOTE only, refused in interviews (as `context`); `r-<digits>` ([server.py:245][s245], [30][s30]) | Reference: exactly one existing NOTE ([server.py:390][s390]-[393][s393]) | replies `inReplyTo` | SJ, WEB; CLI masked | test_server::test_invalid_context_and_conflicting_followup_never_append, ::test_context_note_followup_and_history_survive_missing_item | None |
| `interaction` | interview only; else must be absent ([server.py:384][s384]) | Fixed set `KINDS` ([server.py:331][s331], [discussions.py:14][d14]) | replies `interaction` | SJ, WEB, CLI | test_discussions::test_capability_page_and_options_only_contract (missing interaction only) | Unknown kind, and any kind on a non-interview dashboard, untested (R5) |
| `question.id` | dict with exactly `id`, `v` ([server.py:352][s352]) | Reference: one card in the current status with that id and version, open or not ([server.py:355][s355]); read only for `discuss` | replies `question` | SJ, WEB, CLI unmasked | test_discussions::test_conditional_and_stale_answers_are_refused_but_discussion_is_available | None |
| `question.v` (int) | int ≥ 1 ([server.py:353][s353]) | Not a string | replies `question` | as above | as above | None |
| `replaces` | read only for `amend` | Reference: the latest answer's rid ([server.py:371][s371]) | replies `replaces` | SJ, WEB, CLI unmasked | test_discussions::test_amend_discuss_postpone_retain_exact_context_without_implicit_answers | None |
| `revisitWhen` | read only for `postpone`; non-blank string ≤ 2000 ([server.py:377][s377]-[378][s378]); dropped otherwise | Scan ([server.py:380][s380]) | replies `revisitWhen` | SJ, WEB; CLI masked since #17 | test_server::test_revisit_trigger_rejection_carries_patterns_but_never_the_value; test_discussions::test_refused_interview_inputs_name_the_field_and_change_nothing; test_cli::test_legacy_revisit_when_is_masked_before_truncation_in_pending_wait_watch | F3 resolved by #17 |
| `attachments[].name` | 1 to 120 characters, no `/` or `\`, not `.`/`..`, no Unicode category C (control, format, surrogate, private-use, unassigned; [attachments.py:30][a30]) ([attachments.py:27][a27]-[31][a31]); ≤ 5 items ([attachments.py:76][a76]) | **None.** Shape only; the extension picks the content type ([attachments.py:32][a32]) | replies `attachments[].name` | SJ, WEB unmasked; download `Content-Disposition` ([server.py:567][s567]); CLI masked | test_attachments::test_invalid_shapes_names_types_and_signatures; test_attachment_workflow::test_other_files_are_downloads_with_original_names_and_cli_paths | Unscanned; whether the README exemption covers names is unstated (F1); see section 8 |
| `attachments[].data` | base64, 1 byte to 10 MiB each, 20 MiB total; PNG/JPEG signatures checked ([attachments.py:85][a85]-[96][a96]); whole body ≤ 28 MiB ([server.py:20][s20], enforced at [610][s610]) | Documented exemption: "Attachments are not scanned for secrets" ([README.md:510][rm510]). Images are checked as images; other types are served only as downloads with `nosniff` | file bytes under `attachments/<rid>/` ([attachments.py:138][a138]) | download route ([server.py:562][s562]) | test_attachments::test_decoded_per_file_and_total_limits; test_attachment_workflow::test_invalid_images_validate_before_any_write | Deliberate exemption |
| header `X-Dashboard-User` | multiuser: must be a configured user ([server.py:488][s488]-[494][s494]); single-user: any value, bounded only by the `http.server` header-line limit ([server.py:487][s487]); meant to come from a trusted proxy ([README.md:164][rm164]-[168][rm168]) | Multiuser: fixed set. Single-user: **none** | replies `author` ([server.py:412][s412]) | SJ, WEB unmasked ([dashboard.js:24][w24], [interview.js:25][i25]); CLI masked | test_server::test_identity_required_for_pages_assets_apis_and_posts (multiuser); test_conflicts::test_local_conflict_author_is_explicit_null_and_accepts_current_reply (no header); test_cli::test_attribution_conflict_fields_and_masking_in_pending_wait_watch (CLI mask) | Single-user value unscanned (F2) |

### POST /d/&lt;id&gt;/discussion/archive (3 fields)

| Field | Constraints | Disposition | Stored | Outputs | Tests | Gap |
|---|---|---|---|---|---|---|
| `outcome` | one of `OUTCOMES` ([discussions.py:15][d15], [231][d231]) | Fixed set | archive `outcome` | SJ `discussion.archive`, OV, CLI | test_discussions::test_secret_note_is_422_but_other_archive_errors_stay_409 | None |
| `note` | string ≤ 8000, default `""` ([discussions.py:231][d231]) | Scan ([discussions.py:233][d233]), raised after the repeat check ([discussions.py:236][d236]-[243][d243]); a repeat returns the first receipt and stores nothing | archive `note` | Masked everywhere by `presented()` ([discussions.py:107][d107]): SJ ([server.py:119][s119]), OV, CLI ([cli.py:236][c236]) | test_discussions::test_secret_archive_note_is_refused_with_patterns_and_changes_nothing, ::test_new_archive_with_secret_is_refused_but_a_repeat_returns_the_receipt, ::test_legacy_secret_note_is_masked_on_every_public_output, ::test_cli_secret_archive_note_is_refused_without_echo | None |
| header `X-Dashboard-User` | as for replies | as for replies | archive `author` ([discussions.py:251][d251]) | SJ, OV unmasked: `presented()` masks only `note`; CLI `discussion archive` output masks a string `author` since #37 (section 10) | test_discussions::test_cli_archive_masks_a_legacy_secret_author_and_keeps_the_receipt, ::test_cli_archive_masks_both_a_secret_author_and_a_secret_note, ::test_cli_archive_prints_clean_null_missing_and_non_string_authors_as_stored, ::test_cli_repeat_archive_keeps_the_masked_author_and_changes_nothing, ::test_cli_archive_output_helper_masks_a_copy_and_never_the_record (CLI); ::test_web_keeps_a_legacy_receipt_author_as_stored_and_masks_the_note (SJ, OV unmasked); test_server::SingleUserIdentityTest (new single-user receipts store null) | Single-user value unscanned (F2) |

## 3. Server-generated and trusted publication fields

HTTP client policy does not apply to these automatically.

**Server-generated on the HTTP paths.** `rid` ([server.py:405][s405]); `at`
and `staleVersion` ([server.py:412][s412]); `reviewReplies`
([server.py:349][s349]); attachment `filename`, `sha256`, `size` and
`contentType`, derived from the bytes and the name's extension
([attachments.py:97][a97]-[99][a99]); archive `lifecycle`, `at`, `pending`
and `unresolved` ([discussions.py:250][d250]-[252][d252]). `author` is
**not** server-generated: it is the request header, see F2.

**Trusted agent publication through the CLI.** These are written by the agent
on the host, not by an HTTP client:

- `status` writes `status.json`: titles, cards, option labels, notes,
  evidence. It is protected by schema validation only ([cli.py:242][c242]).
  The same write copies cards into `question-history/` and writes
  `discussion.json` ([discussions.py:173][d173]-[176][d176]).
- `ack` appends to `acks.jsonl`. Its `note` and `record` are not validated
  for secrets ([cli.py:437][c437]), and WEB shows them unmasked.
- `register` writes title, role and goal to the registry; OV shows them.
  `artifact publish` writes immutable artifact revisions.
- `discussion archive` shares `discussions.archive`, so its note is scanned
  like the HTTP note.
- Since #3, `status` and `validate` also check the `projectInfo` section of
  any status document (the service exposes only the reserved
  `<project>/project-info` dashboard's): every string in it, dict
  keys included (card text, `context` values, `commands`, `facts`,
  `instructions`, link labels and URLs, `verified.scope` and `verified.of`,
  artifact titles), is scanned with the shared patterns and the
  `url-embedded-credential` rule of section 7 and refused with exit 2, naming
  the JSON path and the matched rules, never the value
  (`agent_dashboard/validate.py`, `check_project_info`). The service runs the
  same check again before it attaches the section to `/api/dashboards?project=`
  or the reserved dashboard's `state.json` (`agent_dashboard/server.py`,
  `_project_info`) and exposes only an `error` and the registry role on
  failure, and removes the raw `projectInfo` section from the `status` object
  of the reserved dashboard's `state.json`, so the file content never reaches
  a browser unvalidated.

No other trusted path calls `has_secret` (at this revision; #3 adds the
`projectInfo` check above); the CLI archive is covered only
because it reuses `discussions.archive`. The only scan callers are
[server.py:267][s267], [server.py:279][s279], [server.py:380][s380] and
[discussions.py:233][d233]. What protects trusted content today is the agent
protocol, which tells agents never to ask for or publish secrets
([SKILL.md](../agent_dashboard/skill/SKILL.md), the `secret` card type), plus
output masking on the CLI for legacy reply logs.

## 4. Findings

Each was reproduced in-process against an isolated service on port 8794 with
synthetic data. The sample value `password=synthetic-not-real` matches the
assignment rule.

**F1. Attachment names are stored and shown unscanned.** Confidence: high
for the behaviour; impact low to medium. Whether this is a gap or a
documented exemption is for the Product Owner. The README exempts attachment
content from scanning ([README.md:510][rm510]) but does not say whether that
covers the display name, which is shown and sent in a response header.

- Input: a NOTE with `attachments: [{"name": "password=synthetic-not-real.txt", "data": "<base64>"}]`.
- Result: 200. The name is stored verbatim, returned raw in SJ and sent in the
  download header as `filename*=UTF-8''password%3Dsynthetic-not-real.txt`.
  CLI output masks it.
- Path: [attachments.py:27][a27] (shape only), [server.py:567][s567].
- Proposed scope, if a gap: scan each name at input and refuse with 422. If
  an exemption: state in the README that names are exempt too. The browser
  refusal panels branch on the returned `field`, so a new value needs UI
  handling too.
- Test: R1. The existing test that pins the raw download name keeps passing for
  clean names.

**F2. In single-user mode, unverified trusted-proxy input is stored as
author.** Confidence: high for the behaviour, low for the impact. The README
expects a proxy to overwrite the header and says to trust it only within the
local host and proxy boundary ([README.md:164][rm164]-[168][rm168]). That
guidance is framed around multiuser access; single-user mode accepts any value.

- Input: a reply or archive request with `X-Dashboard-User: password=synthetic-not-real`.
- Result: 200 for both. `author` is stored verbatim in `replies.jsonl` and in
  the archive receipt. SJ, WEB and OV show it unmasked; only CLI reply output
  masks it.
- Path: [server.py:487][s487], [server.py:412][s412],
  [discussions.py:251][d251], [discussions.py:107][d107].
- Boundary: a browser cannot set this header cross-origin, so the sender is
  same-origin script or a local client that already has write access. The
  README calls authors "server-derived"; in single-user mode they are not.
- Options, not chosen here: ignore the header when multiuser is off and store
  null; bound and scan it; or mask `author` in `presented()` and SJ. Ignoring
  it could break an unverified single-user proxy setup.
- Test: R2.

**F3 (resolved in #17). CLI reply output did not mask `revisitWhen`.**
Confidence: high; impact low. Resolution: `revisitWhen` joined the CLI mask set
(`_reply_output`), masked before truncation like the other fields, with
`redacted: true` also when the match lies past the preview boundary; the
stored log is unchanged (R3 is `test_cli::test_legacy_revisit_when_is_masked_before_truncation_in_pending_wait_watch`).

- Input: a legacy or hand-written `replies.jsonl` line with
  `revisitWhen: "legacy password=synthetic-not-real"`.
- Result: `pending` masks `text` but prints `revisitWhen` raw. New HTTP input
  is scanned, so only older or hand-written lines are affected.
- Path: [cli.py:124][c124] (mask list), [state.py:188][t188] (brief adds it).
- Proposed scope: add `revisitWhen` to the CLI mask set.
- Test: R3.

**F4. state.json masks no reply field.** Confidence: high for the fact; this
is a policy question, not a confirmed gap.

- Input: a legacy reply line with `text: "legacy password=synthetic-not-real"`.
- Result: SJ returns it raw and WEB renders it. CLI masks it. The README
  documents masking only for the CLI, and since #11 the archive note is masked
  on every output.
- Path: [state.py:124][t124], [server.py:112][s112].
- Decision for the Product Owner: whether historical reply fields should be
  masked in SJ as the archive note is.

**Checked, not findings.**

- `option` is never free text. It must equal a published label, and a card
  without options refuses every option.
- `context.id` and `context.label` are both scanned: the check covers all
  three context values.
- `revisitWhen` sent with another interaction is dropped, not stored unscanned.
- The archive note scan runs before the grill-me check and after the repeat
  check, by design ([discussions.py:240][d240]); the tests listed above pin it.

## 5. Proposed regression tests

- **R1**: POST /reply with `attachments[0].name` containing a secret pattern
  returns 422 with a named field, and nothing is written.
- **R2**: in single-user mode, POST /reply with a secret-pattern
  `X-Dashboard-User` either is refused or stores a non-secret author; SJ and
  OV never return the value.
- **R3**: `pending`, `wait` and `watch` on a log whose `revisitWhen` matches a
  pattern print it masked with `redacted: true`. Done in #17.
- **R4**: POST /reply with a secret in `context.id` returns 422, field
  `context`. This pins existing behaviour.
- **R5**: POST /reply with any `interaction` on a non-interview dashboard, or
  with an unknown kind on an interview, returns 400 and appends nothing. This
  pins existing behaviour.

Proposed issues: F1 (R1), F2 (R2), F3 (R3), and F4 as a decision. R4 and R5
can join any of them or a small test-only change.

## 6. Uncertainties and uncovered paths

- A follow-up with `inReplyTo` and no `context` copies the original note's
  context after a shape check only ([server.py:399][s399]). A legacy
  unscanned context would be stored again. Consistency note only.
- Lone surrogates are handled inconsistently, and nothing is written in any
  case. `text` and `option` return a specific 400 ([server.py:262][s262]).
  The archive note fails at encode time and returns 409. `revisitWhen` passes
  [server.py:378][s378], fails to encode at [store.py:81][st81], is caught at
  [server.py:418][s418] and returns 500 "could not store reply" (confirmed
  in-process). Consistency notes only.
- No test pins CLI masking of attachment names. The CLI attachment tests use
  clean names only.
- Single-user setups behind a proxy that sets `X-Dashboard-User` were not
  verified. The frontend does not set the header, and the files under
  `contrib/` and `nix/` do not mention it; the README's Caddy example does.
- The JavaScript renderers were read for the fields above, not audited line
  by line.
- No real stored data was read. Repro data lived in the session scratchpad.

This report authorises no implementation. The Product Owner decides which
findings become issues and in which order.

## 7. Addendum for #3: the `url-embedded-credential` rule

Applies to every `projectInfo` string (title, summary, details, handover,
`context` keys and values, `commands`, `facts`, `instructions`, link URLs,
`verified.of` and `verified.context`), never to replies; the shared patterns
in `redaction.py` are unchanged (`agent_dashboard/validate.py`,
`url_credential`). It finds `scheme://user:password@`: a case-insensitive
scheme `[A-Za-z][A-Za-z0-9+.-]*` starting a run of scheme characters, `://`, a
user part without whitespace, `/`, `?`, `#`, `@` or `:` (it ends at the first
colon, as in RFC 3986; it may be empty), `:`, and a password running to the
next `@` without whitespace. User and password are each at most 512
characters (`validate.USERINFO_PART`): without that bound, `a://:` repeated
made the scan quadratic, because every `a` starts a scheme and every password
ran to the end of the string, and the service repeats the scan per poll. Any
string longer than 8000 characters (`validate.SCAN_LIMIT`, the largest field
limit) is refused before a pattern runs, and `links[].url` is capped at 2000.
The string is refused unless the password is
empty, is wholly one placeholder (`<...>`, `$NAME`, `${NAME}` with NAME
`[A-Za-z_][A-Za-z0-9_]*`), or is digits followed by `/`, `?` or `#` (the colon
was a port and the `@` sits in the path, as in `:8080/@scope/pkg`). Refusal
names the JSON path and `url-embedded-credential`, never the value.

Synthetic regression set (`tests/test_validate.py`,
`test_url_embedded_credentials`):

| Input | Result |
|---|---|
| `https://alice:s3cret@git.example`, `HTTPS://alice:s3cret@git.example` | refused |
| `https://alice:ab/cd+ef@git.example`, `https://alice:pa#ss@git.example` | refused: `/`, `+` and `#` stay in the password |
| `mysql://root:123456@db` | refused: digits-only password |
| `https://:s3cret@git.example` | refused: empty user, real password |
| `https://alice:s3cret:<x>@git.example` | refused: the password starts after the first colon |
| `psql postgres://app:hunter2@db.example.invalid/shop` | refused |
| `https://alice:<token>@git.example` | accepted: placeholder |
| `postgres://$DB_USER:$DB_PASSWORD@db`, `postgres://${DB_USER}:${DB_PASSWORD}@db` | accepted: placeholders |
| `https://alice:@git.example` | accepted: empty password |
| `ssh://alice@git.example`, `ssh deploy@build-01`, `git clone git@git.example.invalid:acme/shop.git` | accepted: no password |
| `https://registry.example:8080/@scope/pkg`, `https://registry.example:8080?ref=@x` | accepted: port, then path or query |

Boundary, recorded rather than patched: only URL authorities are recognised.
A scheme-less `alice:secret@host` and a password that starts with digits
followed by `/` (`https://alice:123/x@host`) are outside this check, as is a
user or password longer than 512 characters. The
shared patterns still apply to `password=`-style text: `--password=hunter2`
is refused and `--password=<db-password>` accepted. They also refuse
`key=$NAME` and `key: $NAME` (for example `--password=$DB_PASSWORD`) as a
credential assignment, so `<name>` is the placeholder for key=value
positions and `$NAME`/`${NAME}` are for URLs and shell text.

The `context.section` value `projectInfo` (section 2) is a fixed-set member,
scanned with the other context values as before.

## 8. Addendum for #15 (2026-10-25, revision `874a240`)

Sections 2 to 6 still describe `266975a`. From revision `874a240` (#15,
branch issue-15-attachment-names), F1 is addressed for new input:

- Each new `attachments[].name` on POST /reply is checked with the shared
  rules in `redaction.PATTERNS`, the same ones that check reply text, note
  context and the revisit trigger. The check runs after `attachments.decode`
  has validated shape, base64, size and PNG/JPEG signatures, and before any
  attachment file or reply line is written.
- One matching name refuses the whole submission with HTTP 422,
  `{"ok": false, "error": ..., "patterns": [...], "field": "attachment"}`.
  The error is fixed text and never echoes the name. Nothing is written.
- A submission that is malformed and also has a matching name keeps its 400.
  Reply text, context and the revisit trigger are checked before the names,
  so a secret there is reported with its own field.
- File contents are still not scanned. Names already stored are not
  rewritten; SJ and WEB show them as before (F4 and #18 cover output
  masking), and CLI output keeps masking them.
- Both reply pages match the returned patterns against the names they hold
  and list the matching files; the server never returns names.

R1 is covered by `tests/test_attachment_workflow.py`:
`test_secret_attachment_names_are_refused_before_any_write`,
`test_malformed_attachments_keep_400_when_a_name_also_matches`,
`test_ordinary_attachment_names_keep_their_original_download_names` and
`test_stored_secret_names_stay_unchanged_and_cli_masks_them`. The last one
pins masking of a stored name in `pending`, `wait` and `watch`, with and
without `--full`, which closes the gap in section 6 that no test pinned CLI
masking of attachment names. The order against the other checks is also
pinned in `tests/test_discussions.py`,
`test_refused_interview_inputs_name_the_field_and_change_nothing`: a secret
trigger with a secret name reports `trigger`, and answer and discussion names
report `attachment`.

## 9. Addendum for #18 (2026-10-25, from base `7ebfc96`, branch issue-18-output-masking)

Sections 2 to 6 still describe `266975a`; where they say SJ masks no reply
field ("No reply field is masked there", the WEB "unmasked" cells, F4), this
section supersedes them for the fields below. The Product Owner's decision on
issue #18 answers F4 for output only. Nothing that is stored changes.

**F4: state.json (SJ) and both pages (WEB).** The service masks a
presentation copy of `view.replies`, built in `server.py` (`App.state_doc`,
helper `_presented_replies`) after `state.derive` and
`discussions.extend_view` have run on the raw files. The overview rows and
the project-info lookup call `state_doc(..., present=False)` and skip it,
because they carry no reply text. The shared
`redaction.mask` rules apply, as on the CLI. This covers active dashboards,
active interviews and archived (retained) interviews alike.

| Field | SJ and WEB since #18 |
|---|---|
| `view.replies[].text` | masked |
| `view.replies[].revisitWhen` | masked |
| `view.replies[].attachments[].name` | masked; `filename`, `sha256`, `size` and `contentType` unchanged, so an image still previews from its hash URL |
| `view.replies[].redacted` | new boolean on every reply: true exactly when masking changed one of the three fields above |
| `option`, `context.section`, `context.id`, `context.label`, `author`, `conflict` | as stored, not masked |
| `rid`, `id`, `v`, `inReplyTo`, `at`, `question`, `replaces`, `reviewReplies`, `interaction`, `staleVersion`, `currentV`, `cardStatus`, `stale`, `state`, `contextState`, `acks`, `latestAck` | as stored or derived, not masked |

A hand-written log line whose `text`, `revisitWhen` or name is a list or
object instead of a string has each string inside it masked, object keys
and string values alike, and keeps its shape. Other value types are shown as stored.
The CLI instead serialises such a value to JSON text and masks that.

Out of scope, recorded as the boundary: acknowledgement `note` and `record`
(in `acks[]` and `latestAck`), the published `status` section, the archive
receipt's `author` (its `note` was already masked by `presented()`, #11), and
artifacts. They are shown as before.

Unchanged by masking: `view.cards` (`awaitingAgent`, `conflict`,
`answeredCurrent`, `replyState`), `pending`, `unacked`, `noackLate`,
`wakeReplies`, `questions`, `contextState` and reply `conflict`, all derived
from the raw values. The snapshot cache (`App.cache`), the derive result and
the stored files are never modified; a later request, and the last good copy
served after a log read fails, are masked the same way. A legacy note whose
context matches a pattern keeps its raw context in SJ, so a follow-up from the
page still gets the documented 422 for the context and never a 409.

The pages keep the `redacted` flag and, for such a reply, show "Some content
in this reply is masked as a possible secret." (`role="note"`) next to the
reply body: the card thread and message list on the dashboard, and the
history, saved answer and review checkpoints on the interview page. There is
no reveal. Copy of a fenced block and Copy all re-split the text from SJ, so
they copy the masked text. Clean replies render exactly as before.

**HDR: download name.** The attachment GET route sends
`Content-Disposition: attachment; filename*=UTF-8''<name>` for
`application/octet-stream` only, as before; the name is now
`redaction.mask(name)` before the existing percent-encoding. File bytes, the
hash path, the MIME type, access checks and the route are unchanged; a clean
name gives the same header as before, and images still get no
`Content-Disposition`. The pages' `download` attribute uses the masked name
from SJ, so both suggest the same name.

**CLI.** Unchanged. `pending`, `wait`, `watch` and `cleanup-seen` run their
own `state.derive` on the files and mask in `_reply_output`; `--full` lifts
truncation only and never reveals masked text.

Tests: `tests/test_server.py` (`OutputMaskingTest`),
`tests/test_attachment_workflow.py`
(`test_legacy_secret_names_are_masked_in_state_json_and_the_download_name`),
`tests/test_discussions.py`
(`test_archived_interview_shows_legacy_reply_fields_masked`) and
`tests/test_pages.py` (`RedactedReplyTest`).

## 10. Addendum for #16 (2026-10-25, from base `bc3c6c0`, branch issue-16-single-user-author)

Sections 2 to 6 still describe `266975a`. This section supersedes the
single-user part of the two `X-Dashboard-User` rows (reply `author` and
archive `author` in section 2) and answers F2 for new rows only.

- In single-user mode (no `[access]` or `multiuser = false`) the service
  ignores `X-Dashboard-User` in `Handler.identity_ok` and uses `None` as the
  request identity, for GET and POST alike. New replies, amendments, ruling
  answers and archive receipts store `"author": null`, and `state.json` and
  `/api/dashboards` report `viewer.user: null`. The handler does not read the
  value, so it is neither stored nor echoed. The `http.server` header-line
  and header-count limits still apply before that and are unchanged.
- Multiuser mode is unchanged: a missing identity gets 401, an unknown one
  403, and a configured user is recorded as the author.
- Historical rows are unchanged. A reply line or receipt written earlier keeps
  the author string it was stored with and is presented as before (#18 left
  `author` unmasked on SJ and WEB; the CLI masks it). Such a value is not
  proof of an authenticated identity, and nothing records which mode wrote it.
- Not ordered here and not tracked in any issue: general header parsing and
  the `http.server` limits. Usernames get no new charset or length rule.
- Tracked separately, not changed here: #35 (the LAN share proxy and the
  identity header), #36 (archive receipt size) and #37 (the CLI
  `discussion archive` author output).
- Since #35 (branch issue-35-share-identity-header) the share helper's Caddy
  config removes any client-supplied `X-Dashboard-User` before forwarding.
- Since #36 (branch issue-36-archive-byte-limit) `discussions.archive`
  serializes the receipt once, under the folder lock, and refuses it before
  writing when it is over `store.MAX_STATUS` (1,048,576 bytes), the limit
  `_read` enforces. The refusal is a `ValueError` naming the size: HTTP 409
  `ok: false`, CLI exit 1. The size counts UTF-8 bytes and JSON escaping of
  every field, including `author`, `note` and `pending`. The oversize path
  was reproduced synthetically. Receipts already stored, readable or not, are
  not changed.
- Since #37 (branch issue-37-cli-archive-author-mask) the CLI's
  `discussion archive` output masks a string `author` with `redaction.mask`,
  on a copy of the receipt it prints: the same secret patterns that `pending`,
  `wait` and `watch` apply to reply authors, but with no `redacted` flag and
  no truncation, so `[REDACTED]` in `author` is the signal. This is CLI-only
  presentation masking: a clean name, `null`,
  a missing key and non-string values are printed as stored, and every other
  field is printed as `presented()` returns it. The receipt file is not
  changed, `discussions.presented()` is unchanged, and SJ and OV still show
  the stored author (#18). The raw author on the CLI output was reproduced
  synthetically with a hand-written legacy receipt.
- Whether any single-user setup behind a proxy sets the header was not
  checked; such a setup loses those names in new rows.

R2 is covered by `tests/test_server.py` (`SingleUserIdentityTest`): no
header, a plain name, a secret-shaped value and obs-folded values (a short
one and one of about 300 KB) each yield a null author in the response,
the new stored line, SJ, OV, the archive receipt and `pending --full`, and
none of the values appears in them. The multiuser amend authorization is
pinned in `tests/test_discussions.py`
(`test_multiuser_writer_cannot_replace_another_authors_answer_but_the_owner_can`).

## 11. Addendum for #71 (2026-11-02, from `main` `0d429a1`)

The Product Owner accepted keeping the existing boundary for trusted publisher
text: no new scan, refusal or masking. This section states the whole boundary
in one place. Line references in sections 2 to 6 still describe `266975a`.

| Text | Refused at write | Masked on output |
|---|---|---|
| Reply `text`, `revisitWhen`, attachment names | Yes, HTTP 422 | CLI and web |
| Reply `context` | Yes, HTTP 422 | CLI only |
| Reply `option` (a published label), `author` | No | CLI only (the web shows them as stored; #16 keeps the historical author question) |
| Archive `note` | Yes, HTTP 422 and CLI exit 1 | CLI and web |
| `projectInfo` in a status document | Yes, `status` and `validate` exit 2. On the reserved `<project>/project-info` dashboard the service checks again and shows only an error; on any other dashboard it does not recheck a hand-edited file | Not masked |
| Other status text | No | No |
| Ack `note` and `record` | No | No |
| Artifacts | No | No |

Registry `title`, `role` and `goal` are the same trust class and are shown as
registered; #71 did not analyse them further.

Formatting is separate from masking. The small text format renders ack notes
and card text, but it never hides or changes a value.

`pending`, `wait` and `watch` carry no ack fields. `ack` echoes its note and
record to the agent's own terminal. On the web, `acks[]` and `latestAck` are as
stored, and they do not set a reply's `redacted` flag
(`tests/test_server.py`, `OutputMaskingTest`).

**Recovery.** If a real secret is published, rotate or revoke it first, then
republish active status without it where the dashboard still accepts writes.
A status publish replaces `status.json` only. `acks.jsonl` is append-only,
`question-history/` keeps each card version, archives are permanent and artifact
revisions are immutable. No command removes those copies, and this boundary
rewrites none of them.

**Revisit if** a real leak is observed, a pilot shows agents actually publishing
secrets, or status text will reach readers the operator would not show agent
output to. Any later change, including one for acks, needs its own decision.

## 12. Addendum for #2 (2026-11-02, from `main` `7cc760f`)

`waitingOnOthers[].taskId` is a new trusted publication field, written by
`status` only, and shown as published (section 11). Like `stuck[].taskId` it must
be a non-empty string, or `status` and `validate` exit 2 and write nothing. A
target that is missing or ambiguous is an advisory warning.

`validate.task_key` and `taskKey` in `web/dashboard.js` apply one rule to both
fields. A task can be a link target only if its `id` is a string, or a number with
an exact integer value of at most 2^53-1 in magnitude, compared as decimal text.
Before this, validation compared exactly and the page compared `str()`, so they
disagreed on `12` and `"12"`, and Python and JavaScript text differs for values
such as `1.0`, `true` and `1e21`. A task whose `id` is any other value still
publishes, but a blocker that used to link to it on the page now shows as missing
or ambiguous.

The link claims nothing about completion. No code reads a linked task's status
to warn about, hide, reorder or close a wait.

[s20]: ../agent_dashboard/server.py
[s265]: ../agent_dashboard/server.py
[s336]: ../agent_dashboard/server.py
[s418]: ../agent_dashboard/server.py
[s610]: ../agent_dashboard/server.py
[a30]: ../agent_dashboard/attachments.py
[st81]: ../agent_dashboard/store.py
[rm164]: ../README.md
[rm168]: ../README.md
[rm510]: ../README.md
[s30]: ../agent_dashboard/server.py
[s52]: ../agent_dashboard/server.py
[s112]: ../agent_dashboard/server.py
[s119]: ../agent_dashboard/server.py
[s186]: ../agent_dashboard/server.py
[s245]: ../agent_dashboard/server.py
[s248]: ../agent_dashboard/server.py
[s251]: ../agent_dashboard/server.py
[s254]: ../agent_dashboard/server.py
[s258]: ../agent_dashboard/server.py
[s262]: ../agent_dashboard/server.py
[s263]: ../agent_dashboard/server.py
[s267]: ../agent_dashboard/server.py
[s274]: ../agent_dashboard/server.py
[s278]: ../agent_dashboard/server.py
[s279]: ../agent_dashboard/server.py
[s300]: ../agent_dashboard/server.py
[s308]: ../agent_dashboard/server.py
[s310]: ../agent_dashboard/server.py
[s312]: ../agent_dashboard/server.py
[s331]: ../agent_dashboard/server.py
[s349]: ../agent_dashboard/server.py
[s352]: ../agent_dashboard/server.py
[s353]: ../agent_dashboard/server.py
[s355]: ../agent_dashboard/server.py
[s371]: ../agent_dashboard/server.py
[s377]: ../agent_dashboard/server.py
[s378]: ../agent_dashboard/server.py
[s380]: ../agent_dashboard/server.py
[s384]: ../agent_dashboard/server.py
[s390]: ../agent_dashboard/server.py
[s393]: ../agent_dashboard/server.py
[s399]: ../agent_dashboard/server.py
[s405]: ../agent_dashboard/server.py
[s412]: ../agent_dashboard/server.py
[s413]: ../agent_dashboard/server.py
[s416]: ../agent_dashboard/server.py
[s417]: ../agent_dashboard/server.py
[s487]: ../agent_dashboard/server.py
[s488]: ../agent_dashboard/server.py
[s494]: ../agent_dashboard/server.py
[s553]: ../agent_dashboard/server.py
[s562]: ../agent_dashboard/server.py
[s567]: ../agent_dashboard/server.py
[s616]: ../agent_dashboard/server.py
[s623]: ../agent_dashboard/server.py
[s631]: ../agent_dashboard/server.py
[d14]: ../agent_dashboard/discussions.py
[d15]: ../agent_dashboard/discussions.py
[d107]: ../agent_dashboard/discussions.py
[d173]: ../agent_dashboard/discussions.py
[d176]: ../agent_dashboard/discussions.py
[d231]: ../agent_dashboard/discussions.py
[d233]: ../agent_dashboard/discussions.py
[d236]: ../agent_dashboard/discussions.py
[d240]: ../agent_dashboard/discussions.py
[d243]: ../agent_dashboard/discussions.py
[d250]: ../agent_dashboard/discussions.py
[d251]: ../agent_dashboard/discussions.py
[d252]: ../agent_dashboard/discussions.py
[d253]: ../agent_dashboard/discussions.py
[a27]: ../agent_dashboard/attachments.py
[a31]: ../agent_dashboard/attachments.py
[a32]: ../agent_dashboard/attachments.py
[a76]: ../agent_dashboard/attachments.py
[a85]: ../agent_dashboard/attachments.py
[a96]: ../agent_dashboard/attachments.py
[a97]: ../agent_dashboard/attachments.py
[a99]: ../agent_dashboard/attachments.py
[a138]: ../agent_dashboard/attachments.py
[t12]: ../agent_dashboard/state.py
[t18]: ../agent_dashboard/state.py
[t20]: ../agent_dashboard/state.py
[t31]: ../agent_dashboard/state.py
[t124]: ../agent_dashboard/state.py
[t188]: ../agent_dashboard/state.py
[st157]: ../agent_dashboard/store.py
[r132]: ../agent_dashboard/redaction.py
[v11]: ../agent_dashboard/validate.py
[c124]: ../agent_dashboard/cli.py
[c136]: ../agent_dashboard/cli.py
[c236]: ../agent_dashboard/cli.py
[c242]: ../agent_dashboard/cli.py
[c437]: ../agent_dashboard/cli.py
[w24]: ../agent_dashboard/web/dashboard.js
[i25]: ../agent_dashboard/web/interview.js
