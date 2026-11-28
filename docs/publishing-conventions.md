# Publishing conventions and agent roles

Keep dashboard identity stable across sessions, models and implementation
changes. Agent-to-agent communication is configured separately; naming a
role does not itself route messages or start agents.

## Dashboard identity

Use `project/name`. The name may describe a continuing responsibility or a
bounded piece of work. Keep the responsible role, current session, and model
separate from the dashboard ID.

| Dashboard ID | Display title | Responsible role |
| --- | --- | --- |
| `myproject/product-owner` | Product Owner | `product-owner` |
| `myproject/orchestrator` | Delivery — currently Sprint 7 | Orchestrator |
| `myproject/sprint-7` | Sprint 7 — onboarding improvements | Orchestrator |
| `myproject/customer-demo` | Goal: a testable customer demo | Orchestrator |

Keep IDs stable and allow titles to evolve. Do not put model names or session
IDs into dashboard IDs. Use lowercase hyphenated names by convention; each
segment must satisfy the existing CLI rules and fit within 40 characters.
Register the responsible role and natural-language goal with `--role` and
`--goal`; these registry fields are independent of status and web permissions.

Default the project slug to the repository name. When one product spans
several repositories, explicitly choose a shared project slug and distinct
dashboard names. Reusing an ID from another worktree does not relocate its
registered folder: keep a stable data directory for continuing dashboards.

## Published designs

Publish a design when the operator needs to inspect a proposal before answering
a card. Keep the Markdown document and selected PNG/JPEG previews inside the
registered dashboard folder. Select only the intended content explicitly:

```sh
python3 -m agent_dashboard artifact publish --id myproject/product-owner \
  --name my-items --title "My items design" \
  --document /path/to/dashboard/design/my-items.md \
  --image /path/to/dashboard/design/my-items-list-v1.png \
  --status "Conceptual — not implemented" \
  --back-to /d/myproject/product-owner/
```

`--image` may repeat; `--status` and `--back-to` are optional. Markdown has a
512 KiB limit. PNG/JPEG images have a 10 MiB per-file limit, at most 12 images
and 30 MiB total. Publication copies selected inputs into a managed immutable
`artifacts/<name>/<revision>/` bundle; changed content creates a new revision
while old links remain valid. Unpublished source files are not served.

The command returns JSON with `url`, `revision` and `artifact`. Put `artifact`
in the decision card's `artifacts` list (at most eight) and publish status.
The optional `preview` basename identifies a selected image for the card;
the card links the image and **Read full design** to the full document. Keep
the actual returned 64-character revision, rather than substituting a mutable
latest link. See [the complete field contract](cards-and-format.md#published-designs-and-card-previews).

Use root-relative `/d/<dashboardId>/artifacts/<name>/<revision>/` URLs for
documents; their selected images live under `files/<basename>`. These links
preserve the viewer's current host. The destination dashboard's effective ACL
protects both document and images, including dashboard-specific overrides.
An attachment on a more widely visible card does not expand that access.
Card validation checks reference structure; it does not check existence or ACL.

Label proposals and mockups **Conceptual — not implemented**. Label something
implemented only after verifying the corresponding implementation, with
evidence. Rendering a mockup or publishing a bundle never approves a card.
When a revised document or preview materially changes the approval reference,
bump the decision card's `v` and attach the new immutable revision so old
answers are marked stale. Preserve the final decision in the specification or
backlog along with its approved revision.

## Responsibilities

### Image feedback from the operator

The operator can attach PNG/JPEG images to notes and free-text card replies,
including an image-only message. Each reply allows five images, at most
10 MiB each and 20 MiB total. An image alone does not approve a design or
authorize an action; option-only cards retain their option requirement.

The dashboard preserves the reply's author, version, item reference and thread
history alongside image metadata. The owning agent uses the local paths from
`pending`, `wait` or `watch` to open relevant images with an image-viewing tool
before claiming inspection. Metadata and a successful watcher notification
alone do not establish that the image was read. Record the interpretation and
follow-through in the existing conversation and durable decision record where
appropriate. Successor sessions read relevant image history before acting.

Images inherit the dashboard's current read/write permissions and overrides.
PNG/JPEG validation is not secret scanning; review screenshots before sending.
Activate uploads by deploying the frontend, backend, CLI and shared skill
together through your deployment configuration, then have existing sessions re-read the skill.
See [reply image details](replies.md#images-in-operator-replies).

### Product owner

The product owner clarifies outcomes, challenges feature requests, maintains
priorities, defines acceptance criteria, and discusses tradeoffs with the
operator. Both the operator and orchestrator can consult this role.

Record product decisions in the project's backlog or specification and link
to that record from the dashboard. Escalate commitments and scope decisions
beyond the authority delegated by the operator.

For a dashboard colleagues can reply on, start from the
[Product Owner role template](roles/product-owner.md): copy it into the
project, adapt it through the project's review process, and have the
responsible session read it at startup. It also covers network use and the
`Requested-by:` trailer for issues and commits a reply leads to.

### Orchestrator

The orchestrator owns delivery of a sprint, goal, or set of tasks. It assesses
whether tasks are ready for development, returns unresolved product questions
to the product owner, breaks down work, assigns agents, coordinates
dependencies, and arranges review and verification. Completion claims need
supporting evidence.

Delegate bounded implementation work to suitable workers. Keep model choice
in project policy: use stronger reasoning capacity for orchestration and
complex decisions, and less expensive workers where task scope and observed
results justify them. Model selection may change without changing the role
or dashboard identity.

Review uses a fresh context and explicit criteria. A different model can
provide another perspective, but model diversity alone does not establish
independence or correctness.

Implementation, review, testing, and architecture begin as assignment roles.
Create separate dashboards for them only when the operator benefits from
following or addressing their work directly.

## When to create a work dashboard

Start with `project/product-owner` for continuing product discussion and
`project/orchestrator` for current delivery. Create each when a responsible
session starts; a role name does not imply a running agent.

Create a named work dashboard when an effort has its own lifecycle, runs
concurrently with other work, or needs a distinct conversation history.
If Sprint 7 is the only delivery effort, show it on `project/orchestrator`.
If Sprint 7 and a demo run concurrently, each can have a separate dashboard
and responsible orchestrator session. An overall orchestrator dashboard is
useful only when someone actually coordinates across those efforts.

Every task, decision, and operator request has one authoritative dashboard.
Other dashboards link to it instead of presenting another actionable copy.

## Publishing contract

Make these facts easy to find on every dashboard:

- **Purpose:** intended outcome and current scope.
- **Ownership:** responsible role, current agent/session, and model when known.
- **Next action:** what happens next and who owns it.
- **Attention:** required operator decisions, separate from optional discussion.
- **Evidence:** work items, reviews, verification results, and deliverables.
- **Availability:** whether replies can currently reach the responsible session.

Use registry role/goal metadata and existing status sections and built-in
key/value panels for session ownership and scope. Model or session
details that are unknown should remain unknown. Keep service connectivity,
watcher availability, inbox checks, and actual acknowledgements distinct.

One session owns publication and reply acknowledgement for each dashboard.
Workers report to that owner. Publication replaces the whole status document,
so concurrent publishers can overwrite each other's updates. This is an
ownership convention, not an enforced ownership lock.

Publish after meaningful state changes, handle operator replies, and follow
the [dashboard skill](../agent_dashboard/skill/SKILL.md) for validation,
acknowledgements, and supported session watchers.

## Handover and completion

At handover, the successor reads outstanding replies and relevant decisions,
takes ownership explicitly, and replaces the previous session's watcher.
Avoid overlapping writers or competing reply handlers.

A continuing role dashboard keeps its identity across sessions. A completed
work dashboard receives a final outcome, settles outstanding requests, and
is archived. Archiving removes it from the registry while retaining its data
folder. A visible dashboard does not guarantee that its owner is available;
closed sessions are not automatically restarted.

## Agent communication

Agent-to-agent communication is outside agent-dashboard. Naming a dashboard `product-owner` or `orchestrator` does not
route messages or start agents. Do not assume that consultation or task
delivery occurred merely because a dashboard mentions another role.

When agents communicate through another tool, record consultation outcomes in the
appropriate durable project record and link them from the authoritative
dashboard. Transport choice should preserve these publishing conventions.

## Registration and Product Owner example

These commands are for an installed, matching CLI. During repository work use
`python3 -m agent_dashboard` instead, with isolated XDG configuration and state.
New registrations require both metadata values; updating the same ID in its
existing directory preserves omitted values and its original registration time.

```sh
agent-dashboard register --id myproject/product-owner --title "Product Owner" \
  --role product-owner --goal "Clarify priorities and acceptance criteria"
agent-dashboard register --id myproject/orchestrator --title "Delivery" \
  --role orchestrator --goal "Deliver the agreed MVP with verified evidence"
```

Publish a Product Owner status using existing sections, for example:

```json
{
  "schema": 1,
  "title": "Product Owner",
  "tasks": [{"id": "PRIORITIES", "title": "Agree MVP priorities", "status": "doing",
             "note": "Next: discuss acceptance criteria with the project owner"}],
  "needsYou": [{"id": "SCOPE", "v": 1, "type": "question", "status": "open",
                "ask": "Which outcome should the MVP prove first?",
                "why": "The answer determines backlog order", "freeText": true}],
  "panels": [{"type": "kv", "title": "Ownership and purpose", "data": [
    {"key": "Responsible role", "value": "product-owner"},
    {"key": "Session", "value": "Current responsible session"},
    {"key": "Purpose", "value": "Priorities and acceptance criteria"}]}]
}
```

The normal NOTE composer supports discussion. Decisions and required answers
use versioned cards; preserve outcomes in the backlog/specification and link
them from card evidence or deliverables. Create no placeholder dashboard for
an absent agent. One human can own the project while a separate Product Owner
agent advises on it.

## Conflicting instructions

Compare full attributable reply and acknowledgement history before acting,
including instructions already acknowledged. When instructions are incompatible,
pause affected work and publish the required owner-ruling card described in
[the skill](../agent_dashboard/skill/SKILL.md#conflicting-human-feedback-and-owner-rulings).
Its `conflict.replyIds` names at least two distinct, uniquely retained local
reply records. Keep the original replies and ack history; reply IDs are not
unique across dashboards. Acknowledge disputed instructions as
`needs-clarification` with the ruling-card reference. Say what already happened
if either instruction was performed; do not silently undo it.

The human project owner comes from operator configuration, never an agent role
or status document. Only their current, nonstale card answer qualifies in
multiuser mode; a NOTE does not rule. Recheck other feedback and reconcile
materially changed instructions before acting within existing authority.
Owner changes require immediate service restart before agents act; CLI-loaded
configuration does not prove the running service uses it.

Owner submission leaves the ruling open and shows that the agent must follow
through. After applying the ruling, acknowledge the owner answer and record
the disposition of each competing instruction, then publish `status: "answered"`
with a nonempty `answer` covering decision, action, per-instruction disposition
and evidence. Retain the conflict references and answered card. The pause and
follow-through are agent obligations, not an automated execution lock.

Evaluate adoption by whether the operator can quickly identify ownership,
next action, required input and the outcome of their instruction.
