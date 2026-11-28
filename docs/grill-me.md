# Grill-me interviews (protocol 1)

This mode keeps the existing dashboard registration, reply/ack logs, artifact
storage and access rules. It adds a focused interview page, not a second app.
Deploy service, CLI, frontend and shared dashboard skill together. Before use,
compare `agent-dashboard capabilities` with `GET /api/capabilities`: both must
advertise `grillMe: 1`. Otherwise use ordinary cards and manual history; do not
promise prepared answers, retained archives or automatic discussion routing.

Publish `discussion: {"kind":"grill-me","protocol":1}` in a normal status
document. Optional `originId` identifies the originating dashboard; optional
`continues` identifies a previous interview. These links obey destination ACLs.
Each question remains a versioned `needsYou` card. `dependsOn: ["Q1"]` declares
prerequisites; `basis: {"Q1":"r-0001"}` identifies the reviewed answer used to
prepare this question. Missing, changed, unreviewed or conditional prerequisites
keep the question conditional. The publisher decides semantic impact and bumps
affected question versions; the service does not infer dependencies from prose.

When a question includes instructions, background, evidence links or documents,
the page shows a highlighted **Context, evidence and documents** disclosure
before the answer controls. Its summary lists what is available, including link
and document counts. Open it for guidance before answering; questions without
supporting information show no disclosure.

Success criteria:

- Saving independent answers is durable and does not wake a model. Nothing is
  selected by default; saving is not an acknowledgement or approval to act.
- Discuss, amend and Review answers now explicitly request a model turn. One
  review checkpoint includes all currently saved answers; later answers wait
  for another checkpoint. No false acknowledgements suppress notifications.
- Postponement records the operator's reason and revisit trigger without
  inventing an answer. All interactions and competing answers remain readable.
- Publication automatically retains the entire original question under its ID
  and version. A material edit with the same version is refused. Interrupted
  publication may retain an unused history version, never a lost original.
- Archive session is available without an agent. A persistent archive receipt
  makes the session read-only across restarts, stops listeners and blocks stale
  publishers, acknowledgements and rearming. The same URL remains readable.
  Outcome (`completed`, `stopped-early`, `continued`) is separate from lifecycle;
  unresolved and unprocessed input remains visible. Continuing uses a new ID.
- Ordinary dashboards and the existing unregistering `archive` command keep
  their behavior. New retained archives are found in the overview's Archives.
- Verify batch delivery, exact question context, version changes, dependencies,
  permissions, restart, archive/write races and 320/390px keyboard/browser use.

## Drafts and refused input

Drafts stay only in the page's memory. That covers answer, discussion and
postponement text, the selected option, the revisit trigger, chosen
attachments, the archive note and outcome. They survive question navigation,
mode changes, polling, a server outage and failed submissions. Reloading or
leaving the page loses unsaved input, and the composer says so. Nothing typed
is written to `sessionStorage`, `localStorage` or IndexedDB. Earlier versions
autosaved drafts to `sessionStorage`. When the page first loads interview
state it removes that one entry for the current viewer and interview without
reading, showing or sending it, and leaves every other key alone.

The service scans answer, discussion and postponement text and the revisit
trigger, and refuses a possible secret with HTTP 422 before storing anything.
It checks the postpone reason before the trigger. The selected option is
checked against the question's labels and never scanned, so an option-only
answer cannot be refused as a secret. On a refusal the page keeps the draft
and shows **Why it was not saved** under the composer, naming the field:
answer text, discussion text, postpone reason or revisit trigger. The service
sends its patterns, never the value. The page matches them locally and lists
each part by line and character, with an excerpt and **Select in field**. It
re-matches while you edit, but the server stays the gate. If nothing matched
at refusal time, the page says it could not pinpoint the part and gives
general advice instead. Attachment display names are checked last, after the
text and the trigger; file contents are never scanned. A matching name
refuses the whole submission with `field: "attachment"`, and the panel lists
the attached files whose names match, re-matching after you choose files
again. Rename the file or choose your files again without it, then save.

**Copy for terminal** builds the same block as the ordinary dashboard: the
`NOT SENT` line, "No reply was stored and there is no reply ID." and the
draft between `----- BEGIN DRAFT (do not edit) -----` and
`----- END DRAFT -----`. Before the block it adds the dashboard ID, the
question and version (`Discussing question:` for a discussion), the
interaction, `Replaces reply` for a changed answer, the selected option for an
answer, `Revisit trigger` for a postponement, the refused field and attachment
names with a note that files need separate handling. It copies the current
draft; if you edited it after the refusal, a line says the server has not
checked that version. Copying saves, sends, acknowledges, requests review and
archives nothing. If the clipboard is blocked, the page shows the text in a
read-only box, selected for copying by hand.

The archive note is scanned with the same rules. A possible secret is refused
with HTTP 422 and `field: "note"`, and the CLI's `discussion archive --note`
exits 1 without echoing the note. Nothing is archived: the session stays
active and keeps accepting answers, discussion and review requests. The page
keeps the note and shows **Why it was not archived** under **Archive
session**, with the same ranges, excerpts and **Select in field** for the
archive note. The panel stays through polling, navigation and other errors,
and goes away only when an archive succeeds. Its **Copy for terminal** block
has the same first two lines and markers, then the dashboard ID,
`Interaction: archive`, `Proposed outcome:` with the selected outcome and
`Refused field: archive note`, with no question or attachment lines.

Notes in archives made before this check are masked when shown: the dashboard
replaces detected secrets in the note on every output, including the
interview page, the overview's Archives list, the API and the CLI. The receipt
file itself is not changed.

Stored replies are masked the same way when shown, in active and archived
interviews alike: `state.json` and the interview page mask answer and
discussion text, the revisit trigger and attachment names, and mark such a
reply with `redacted: true`. The page then says "Some content in this reply
is masked as a possible secret." in the history, the saved answer and the
review checkpoints, and Copy copies the masked text. Options, question
references, authors and agent notes are shown as stored on the web, including
the archive receipt's author. The CLI's `discussion archive` output masks a
secret-shaped author string in the receipt it prints; a clean name, `null`, a
non-string value and a missing author are printed as stored. Masking never
changes a question's state, and neither the receipt nor the reply log is
rewritten.

An archive whose receipt would exceed 1 MiB (1,048,576 serialized UTF-8
bytes) is refused with HTTP 409 and `ok: false`, or exit 1 from the CLI;
nothing is archived and the session stays active. The receipt holds the note,
the pending reply IDs, the unresolved question IDs and the author, so a
shorter note helps only when the rest of the receipt fits and the note tips
it over. Acknowledging replies is never a way to make the receipt fit.

## Implementation notes

Implementation uses per-folder POSIX locks shared by CLI and HTTP writers, an
immutable question-version directory and an atomic archive receipt. There is
still one status publisher. Active interviews refresh every two seconds; this
does not make model inference faster. Interactive follow-up should acknowledge
`seen` only after reading, respond before unrelated investigation, and use
moderate reasoning when appropriate. No model settings are changed by the app.
