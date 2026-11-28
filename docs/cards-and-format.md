# Designs, progress, waiting and text format

Reference for what the dashboard page shows beyond plain cards: published designs, blocker progress,
waiting items, contextual messages and the text format.

## Published designs and card previews

Publish selected Markdown and PNG/JPEG files from inside the registered
dashboard folder as an immutable design bundle. Source files remain private
until explicitly published; the service does not browse arbitrary repository
files. For example, with selected sources under that dashboard folder:

```sh
python3 -m agent_dashboard artifact publish --id project/product-owner \
  --name my-items --title "My items design" \
  --document /path/to/dashboard/design/my-items.md \
  --image /path/to/dashboard/design/my-items-list-v1.png \
  --status "Conceptual — not implemented" \
  --back-to /d/project/product-owner/
```

`--image` is repeatable; `--status` and `--back-to` are optional. The command
prints JSON containing `url`, the content `revision`, and an `artifact` card
fragment. Add that fragment to `needsYou[].artifacts` in your working status
document and publish it with `status`. A card supports up to eight attachments:

```json
{
  "dashboardId": "project/product-owner",
  "name": "my-items",
  "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "title": "My items design",
  "status": "Conceptual — not implemented",
  "preview": "my-items-list-v1.png"
}
```

Use the actual returned revision. `dashboardId` follows registry ID syntax;
`name` matches `[a-z0-9][a-z0-9._-]{0,39}`. `revision` is 64 lowercase hex
characters. `title` is required, trimmed, nonempty and at most 200 characters;
optional `status` is a string of at most 200 characters. Optional `preview`
is an ASCII basename starting with an alphanumeric character, containing only
alphanumerics, dots, underscores and hyphens, at most 100 characters, ending
in `.png`, `.jpg` or `.jpeg`. Omitting it gives a document-only attachment.
The card shows a linked preview and **Read full design**. Label mockups
“Conceptual — not implemented”; rendered images do not establish working UI.

Publication copies selected files into
`<dashboard-folder>/artifacts/<name>/<revision>/`; later revisions retain old
bundles and links. Markdown is limited to 512 KiB; each image to 10 MiB, with
at most 12 images and 30 MiB total. Files must reside inside the registered
dashboard folder and be selected explicitly. Only selected published content
becomes available to authorized readers.

The document view supports a small Markdown subset: headings, paragraphs,
lists, tables, fenced code, emphasis, links and single-backtick inline code.
Raw HTML is escaped. Markdown images become alt text; selected published
images appear once below the text. PNG/JPEG signatures are checked during
publication; the browser decodes the images. This subset belongs to the
document view only; cards and messages use the smaller
[text format](#text-format-in-cards-and-messages).

Links use `/d/<dashboardId>/artifacts/<name>/<revision>/` and previews use its
`files/<preview>` path, keeping navigation on the viewer's current host.
The destination dashboard's effective ACL applies to both document and images,
including dashboard overrides, even when another dashboard links to it.
Validation checks the card reference structure, not destination existence or
the viewer's permission. Publication does not approve a card. Bump the card's
`v` when a changed artifact materially changes the design being approved, so
older replies remain distinguishable. See the
[publishing workflow](publishing-conventions.md#published-designs).

## Blocker progress

Link `stuck[].taskId` to the task currently resolving a blocker, and publish
`tasks[].activity` with a reported state (`fixing`, `awaiting-review`, `idle`,
or `unknown`), owner, summary, next action/owner and check time. Evidence links
can carry their own timestamp and revision. The blocker and task display the
same facts; stale activity and evidence for a different revision are marked.
An explicit `needsYouId` links to an operator request without inventing one.
`taskId`, here and on waiting items, is a non-empty string that matches a task
whose `id` is that string or a whole number written the same way, so `"12"`
matches `12`, and both together are ambiguous. `validate` and the page use the
same rule. A task whose `id` is any other value, such as `1.5` or `true`, or a
whole number beyond 2^53-1, still publishes but cannot be linked to.
See [the agent skill](../agent_dashboard/skill/SKILL.md#make-blockers-actionable) for
the small JSON contract and how to gather the evidence.

Exercise all four states using synthetic data:

    python3 scripts/make_demo.py /tmp/demo --activity fixing
    python3 scripts/make_demo.py /tmp/demo --activity awaiting-review
    python3 scripts/make_demo.py /tmp/demo --activity idle
    python3 scripts/make_demo.py /tmp/demo --activity unknown

### Waiting on others

Each `waitingOnOthers` item renders as a stacked block whose status wraps
instead of squeezing the description. Below the description it shows:

- **Waiting for:** who, with the item's `dependency` link when published;
  without one, no link or label is shown. The link's `url` must start with
  lowercase `http://` or `https://` and a host without `user:password@`, or
  with `/d/` or `/p/`; `validate` refuses anything else.
- **Linked task:** only when the item sets `taskId`: the ID, title and status of
  one task in the same status document, with a link to it. A target that is
  missing or ambiguous shows "Linked task X is missing or ambiguous." A wrong
  type or an empty value exits 2 and writes nothing; a missing or ambiguous
  target is an advisory warning and publication succeeds. A `done` task does not
  end the wait: the item stays listed, unchanged and in its place.
- **Next:** the next action and its owner, or "Next action: not published".
  A next action without an owner shows "owner not reported".
- **Speed up:** what could accelerate it, or "Speed up: nothing published".
- **Estimate:** the reported time or text, its source and when it was
  checked. When both are given, the page shows the time; `text` appears only
  without `at`. An estimate whose time has passed shows "Estimate passed: was
  …" with the time only; without one the line reads "Delivery estimate: not
  published".
- **Waiting since** the start of the wait, with when the facts were last
  checked. Without a check time the line ends "facts checked: unknown", or
  reads "Facts checked: unknown" when the start is missing too.

Check times show as plain facts, with their age and the exact time on hover.
Unlike task activity, a waiting item carries no "may be out of date" warning.

An estimate is what someone reported, tied to its source and check time. The
page never derives one from the wait start or the publication time, and never
presents it as a promise. Items published before these fields existed stay
valid and show the same explicit unknowns.

When the Stuck panel is empty, the Waiting on others panel takes the full
width and the empty Stuck panel sits below it. Waiting items are never
grouped, hidden, merged or closed automatically, and there is no age
threshold. `validate` and `status` print an advisory warning on stderr for a
duplicate waiting item ID; publication still succeeds. See
[the agent skill](../agent_dashboard/skill/SKILL.md#waiting-on-others) for the
fields.

Only the publishing agent removes a wait, by leaving it out of the next
status document. The wait's age, similar text, a shared dependency link or a
`done` local task do not show that a wait is finished; an outside review can
still be open after the local task is done. The agent first reviews what it
waited for, what actually arrived and what work remains, and handles any
replies about the item. It then publishes the removal together with an event
that names the old waiting ID and where the evidence is, and moves remaining
local work to `tasks`. Messages about a removed item keep their reference and
show "Item no longer listed; reference retained." That is not an
acknowledgement, and no reply or acknowledgement history is deleted. See
[Review and remove a wait](../agent_dashboard/skill/SKILL.md#review-and-remove-a-wait)
for the routine and a before and after example.

### Contextual messages and operator attention

Use **Ask / comment** on tasks, blockers or waiting items to attach a
reference to the shared message composer. The same history shows full agent
responses and Follow up; references survive item changes/removal. These
messages never count as card approvals.

Agents can publish optional `needsYou[].attention: "optional"` with an
`ifUnanswered` default, or future `waitingOnOthers[].phase: "upcoming"` with
`nextOwner`/`nextAction`. Existing data keeps its current required/waiting
semantics. The updated [agent skill](../agent_dashboard/skill/SKILL.md) documents the
fields and active-session reply checks.

`pending`, `wait` and `watch` record the last successful inbox check in
`inbox.json`. The page distinguishes this from server connectivity and
acknowledgement. `status` warns about outstanding replies. The owning agent
must adopt the checks and acknowledgements; the dashboard does not wake a
closed session automatically.

### Text format in cards and messages

The dashboard and the grill-me page render a small text format, not Markdown,
in card `why`, `instructions`, `detail` and a closed card's decision, in
operator messages and agent ack notes (message list, card threads and grill-me
History), and in grill-me saved answers and review checkpoints.

- A blank line separates paragraphs. Newlines and leading spaces inside a
  paragraph stay as written.
- Lines starting with `-` or `*` and a space form a flat bullet list. Lines
  starting with a number of up to three digits and `.` or `)` form a numbered
  list that keeps each item's number (`3.` stays 3, `1)` shows as `1.`). A list
  may follow a prose line directly. There is no nesting: a marker indented up
  to three spaces is a sibling item, and a line indented further, marker or
  not, continues the item above.
- A pair of single backticks on one line marks inline code; the closing
  backtick is the next one on the line, so a lone opener may close on the
  first backtick of a longer run.
- Fenced blocks render as code with their own **Copy** button, now also
  inside messages and ack notes. Copy returns the unformatted block body as
  shown, so a masked secret in a stored reply copies as `[REDACTED]`.
  Formatting is separate from masking: an ack note or card text shows
  [as published](replies.md#replies-and-validation).

Everything else shows literally: no headings, tables, images, emphasis,
blockquotes, links or HTML, and URLs do not become links. Unknown or
unterminated syntax, such as an unmatched backtick or an unclosed fence, stays
readable text. The question, options, labels, IDs, context labels,
recommendation, if-unanswered default, task notes, events, waiting items and
project information keep their plain presentation. Stored text never changes:
CLI output, previews and every Copy action use the unformatted text, subject
only to the secret masking described under
[Replies and validation](replies.md#replies-and-validation); the exact stored value
lives in the on-disk log.

The Markdown subset of the document view (see
[Published designs and card previews](#published-designs-and-card-previews))
is that view's own renderer for published documents. It is not a second
parser for cards and messages.

For example, an operator sends this message:

```text
Bugreport:
The board gets hard to read when many tasks sit under "waiting for others". Each needs a clear explanation:
* who / what are we waiting for?
* can we speed it up?
* when is it expected?
```

Before, the message list ran it together on one line with the asterisks
inline, while the card thread and History kept the line breaks but showed the
asterisks as typed. Now every view shows the first two lines as one paragraph
with its line break, followed by a bulleted list of three items:

```text
Bugreport:
The board gets hard to read when many tasks sit under "waiting for others". Each needs a clear explanation:

  • who / what are we waiting for?
  • can we speed it up?
  • when is it expected?
```
