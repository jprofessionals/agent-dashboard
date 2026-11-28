# Project information and operator guidance

Optional, per-project operator guidance on the project overview `/p/<project>/`.
An experienced technical operator who does not know the project,
and who may have no agent available, finds environment, access, check and log
commands, how to read a result, and the known limits, from one durable place.

This page is the data contract. The agent routine (when to publish, maintain
and take over) is in [SKILL.md](../agent_dashboard/skill/SKILL.md#project-information);
the synthetic example is [docs/examples/project-info.json](examples/project-info.json).

## 1. One authoritative publication point

Project information lives in **one reserved dashboard per project**,
`<project>/project-info`. It is an ordinary registered dashboard, so every
existing mechanism applies unchanged: operator-configured access
(`access.permission` per dashboard ID), `store.folder_lock`, atomic status
publication, append-only `replies.jsonl` and `acks.jsonl`, `pending`/`ack`,
`watch`/`codex-watch`, delivery availability, and `artifact publish`.

| Operation | Command | Effect |
| --- | --- | --- |
| Enable (once per project) | `agent-dashboard register --id <project>/project-info --title "Project information" --role <role> --goal <goal>` | Creates the publication point and names the responsible role. Until a status with `projectInfo` is published the overview shows one line naming that role (section 4). |
| Publish or update | `agent-dashboard status --id <project>/project-info status.json` | Validates (section 3), stamps `updated`, swaps the file atomically. |
| Take over | Same `register` with the same `--id`, the successor's `--role`/`--goal` | Updates the entry in place from any checkout; data, history and URL stay. |
| Disable | `agent-dashboard archive --id <project>/project-info` | Removes the registry entry; the folder and its history stay. Requests get 404 while disabled. Re-registering restores everything. |

**Folder.** For the reserved name only, `register` defaults the data folder
to `$XDG_STATE_HOME/agent-dashboard/projects/<project>/project-info` (the
same base as the registry; no git checkout needed) instead of
`<git toplevel>/.dashboard/project-info`. An explicit `--dir` still wins.
With that default, a successor in any checkout re-registers the same folder,
which the same-folder rule accepts, and the entry outlives every work
dashboard and checkout. A dashboard whose folder is missing is hidden, not
deleted; restoring the folder restores it.

**Responsibility has one source**: the registry entry's role and goal, which
takeover updates. The guide carries no maintainer role of its own; it may
carry a free-text `handover` note. Work dashboards never carry a copy of the
guide. They may link to `/p/<project>/` or to `/d/<project>/project-info/`.

## 2. Access and integrity

- Readers of the reserved dashboard see the guide; writers may also send
  requests (section 5). A viewer with permission `none` gets no section and
  no hint that one exists. The overview reads `projectInfo` only from the
  reserved entry and ignores that key on every other dashboard, so a hidden
  or restricted dashboard never becomes project information.
- Publication is trusted local data work. It needs no ACL change and must not
  make one; owners and access rules remain operator configuration.
- The validator refuses a `projectInfo` document that contains anything
  `redaction.has_secret` recognises (passwords, tokens, private keys), naming
  the JSON path and the matched patterns, never the value (exit 2). Write
  placeholders as `<name>` everywhere; `$NAME` and `${NAME}` also pass inside
  URLs and plain shell text, but the shared patterns treat `password=$NAME`
  or `token: $NAME` as a credential assignment and refuse it, so use
  `--password=<db-password>` in key=value positions. Put secrets in the
  operator's secret store and describe where, not what.
- In addition, every `projectInfo` string (including `context` values,
  `commands`, `facts`, `verified.of` and link URLs) is checked for a URL
  authority with an embedded password, `scheme://user:password@host`, by a
  rule that belongs to this contract only (not to the shared reply patterns).
  Refused with the path and the name `url-embedded-credential`, never the
  value. Accepted: an empty password (`https://alice:@host`), a placeholder
  password (`https://alice:<token>@host`, `postgres://$DB_USER:$DB_PASSWORD@db`,
  `${NAME}` form), `user@host` without a password, and a port followed by a
  path that contains `@` (`https://registry.example:8080/@scope/pkg`). A
  digits-only password (`mysql://root:123456@db`), one containing `/`, `#` or
  `+`, and an empty user with a password (`https://:s3cret@host`) are refused.
  Boundary: only URL authorities are recognised; scheme-less `alice:secret@host`,
  a password of digits followed by `/`, and a user or password longer than
  512 characters fall outside this check, while the shared patterns still
  catch `password=`-style text. No string may exceed 8000 characters (the
  largest field limit) and a link URL 2000; longer strings are refused before
  any pattern runs, so validation cost stays bounded by the document size.
- The service does not trust the file either: before attaching the section it
  runs the same structural and secret validation again. On failure it attaches
  `{"error": …}` plus the registry role and never the raw data. The raw
  `projectInfo` section is removed from the `status` that the reserved
  dashboard's `state.json` exposes, so no page can render it by accident.

## 3. Data contract: `projectInfo` in `status.json`

A validated top-level section of the reserved dashboard's status document.
Validation errors refuse publication (exit 2); advisory warnings go to stderr.
All strings are trimmed, non-empty unless marked optional, and UTF-8.

```json
{
  "schema": 1,
  "title": "Project information",
  "projectInfo": {
    "handover": "Register this ID with your role and goal; read the cards, then update what changed.",
    "cards": [
      {
        "id": "runtime",
        "title": "Where it runs",
        "summary": "One user service on the build host; logs via the system journal.",
        "context": {"host": "build-01", "account": "deploy", "workdir": "/srv/shop/current", "connection": "shell on the host"},
        "details": "Optional longer text, plain lines.",
        "links": [{"label": "Repository", "url": "https://git.example.invalid/acme/shop", "kind": "repo"}],
        "facts": [{"text": "Service unit shop-api.service", "source": "deploy/shop-api.service"}],
        "instructions": [{"text": "Check the unit with the command below", "source": "derived from the unit file; not tried"}],
        "commands": [{"label": "Service state", "command": "systemctl --user status shop-api.service",
                      "interpretation": "active (running) means the service manager has the process up; it does not show that the API answers",
                      "limits": "Process state only; use the HTTP probe below for reachability and the proxy is out of scope"},
                     {"label": "Local HTTP probe", "command": "curl -sS http://127.0.0.1:8080/healthz",
                      "interpretation": "{\"status\":\"ok\"} means the API answers on the host itself",
                      "limits": "Loopback only; says nothing about the reverse proxy or TLS"}],
        "uncertainty": "Port may differ on the staging host.",
        "verified": {"at": "2026-10-20T14:02:00+02:00", "scope": "Ran both commands on the build host as the deploy user",
                     "of": ["systemctl --user status shop-api.service", "curl -sS http://127.0.0.1:8080/healthz"],
                     "context": {"host": "build-01", "account": "deploy", "workdir": "/srv/shop/current", "connection": "shell on the host"}},
        "artifacts": []
      }
    ]
  }
}
```

| Field | Rule |
| --- | --- |
| `projectInfo` | Object with `cards` (list, 1 to 50) and optional `handover` (string ≤ 2000). Any other key is an error. |
| `cards[].id` | `CARD_ID_RE` (letters, digits, `.`, `_`, `-`, ≤ 40), unique within the section. Stable for the card's life; requests reference it. |
| `cards[].title` | ≤ 120. `summary`: ≤ 500. `details`: optional, ≤ 8000 (longer text goes to an artifact). `uncertainty`: optional, ≤ 2000. |
| `cards[].context` | Optional object, 1 to 8 entries, keys ≤ 40, values ≤ 200: where and as whom the card's commands run (host, account, working directory, connection method, service, …). Shown on the card. Commands that run in different contexts belong on separate cards. |
| `cards[].links[]` | Optional, ≤ 20 items of `{label ≤ 120, url ≤ 2000, kind?}`. `url` is `http://` or `https://` with a host and **no userinfo** (`@` in the authority is refused), or root-relative starting with `/`. Anything else, including `git@host:…` and `ssh://…`, is an error; such references belong in `facts` or `commands`. `kind` is a free label ≤ 40 (`repo`, `issues`, `docs`, `model`, `dashboard`, …). Link only what exists. |
| `cards[].facts[]`, `cards[].instructions[]` | Optional, ≤ 40 items each of `{text ≤ 2000, source ≤ 500}`. Facts were observed; instructions are derived from configuration or documentation and say so in `source`. |
| `cards[].commands[]` | Optional, ≤ 20 items of `{label ≤ 120, command ≤ 2000, interpretation? ≤ 2000, limits? ≤ 2000}`. Shown verbatim with a copy action; nothing executes it. |
| `cards[].verified` | Optional `{at, scope ≤ 2000, of, context}`. `at` is ISO 8601 with offset. `of` lists 1 to 20 exact command strings that were tried. `context` is required: a verbatim copy of the card's `context` at verification time (`{}` when the card has none). Absent `verified` means untried. |
| `cards[].artifacts` | Optional; same fragment and limit (8) as card artifacts, published with `artifact publish --id <project>/project-info`. |

**Verification binds to command and context.** `state.py` is the only place
coverage is computed; the service attaches the result and the page renders it
without recomputing. A command is *verified* only when its exact string is in
`verified.of` **and** `verified.context` equals the card's current `context`
(exact dictionary equality, no trimming or case folding; a card without
`context` compares as `{}`). A context difference marks every command on the
card *uncovered (context changed)* and takes precedence; otherwise a command
missing from `verified.of` is *uncovered (command changed)*. `validate`/`status`
warn on both mismatches. So an unchanged `curl "$SERVICE_URL"/health` loses its
badge when the host, account, working directory or connection method in
`context` changes, and adding a context entry later invalidates until the
check is run again. The CLI never sets or touches `verified`: republishing does
not refresh verification; only an agent that ran the check again republishes
`verified` with the current context. When a service name, connection method,
context or command changes, update the text and drop or replace `verified` in
the same publication. No comparison with the previous document is made.

Other sections (`tasks`, `needsYou`, `events`, …) are allowed on the reserved
dashboard and keep their normal meaning on `/d/<project>/project-info/`.
`projectInfo` is a known key, not "Other data".

## 4. What the project overview shows

`GET /api/dashboards?project=<project>` carries a server-produced
`projectInfo` object when the reserved dashboard is registered, visible and
readable by the viewer:

```json
{"dashboardId": "acme-shop/project-info", "role": "orchestrator", "goal": "…",
 "updated": "…", "handover": "…", "cards": [...], "coverage": {"<card id>": {"<command>": {"state": "verified"|"uncovered", "reason": null|"context-changed"|"command-changed"}}},
 "delivery": {"state": "listening"|"expired"|"unavailable", "reason": "…"} | null,
 "unacked": 2, "permission": "read"|"write"}
```

On a status that fails validation the object carries `error` and `role`
instead of `cards`. The reserved dashboard is left out of the dashboards table
and the project counts, like archives are today, but the project summary for
the requested project is created even when it has no work dashboards. Both the
overview and the reserved dashboard's own page render this server-produced
object, never `status.projectInfo` directly. The section renders:

- Nothing when the project has no reserved dashboard, it is hidden, or the
  viewer may not read it. No empty section.
- One line, *Project information enabled; nothing published yet. Maintained by
  `<role>`*, when the dashboard exists but has no `projectInfo` or no status.
- One line naming the role and the validation problem when the stored section
  is invalid.
- Otherwise a card per entry: title, summary, the execution `context` (as a
  compact line, so the operator sees where and as whom the commands run
  without expanding) and links visible; a native `<details>` for facts,
  instructions, commands (with per-command verification coverage and reason),
  uncertainty, verification time, scope and the context the verification was
  bound to, and artifacts, so
  keyboard and narrow screens work. The maintainer line names the registry
  role and links to `/d/<project>/project-info/`.
- The responsible agent's delivery state and the number of unacknowledged
  requests. `delivery` is the dashboard's record (`starting`, `listening`,
  `delivering`, `delivered` after a wake-up was handed to the agent's session,
  `expired`, `unavailable`) or `null` when no watcher was ever armed; the page
  renders `null` as *no watcher armed; the agent is not listening* and an
  unknown state by its name. Active work
  dashboards stay above the section.

## 5. Ask the responsible agent

A request is an ordinary contextual note on the reserved dashboard: the
overview posts `POST /d/<project>/project-info/reply` with `id: "NOTE"`,
`v: 0`, `text`, and `context: {"section": "projectInfo", "id": <card id>,
"label": <card title>}`. Write permission is required, as for any reply;
readers see no composer. `projectInfo` is a new `context.section` value;
`state.context_state` finds the card by `id` in `projectInfo.cards` and
compares `label` with the card's current `title`, like the other sections
(`current`, `changed`, `missing`, `ambiguous`). While the dashboard is
archived the route answers 404, so there are no requests while disabled.

A stored request is only stored. The page shows what is true: the request
exists, whether a watcher is listening, and whether the agent has acknowledged
it (`pending`/`ack` as for any note). `watch` and `codex-watch` take one `--id`,
so the responsible agent runs a second watcher,
`watch --id <project>/project-info --max session`, while active, and checks
`pending --id <project>/project-info` at session start. Without a watcher the
overview shows *no watcher armed* (or the record's `expired`/`unavailable`
state), the request stays pending under the normal protocol and the guide
stays readable. Nothing starts an agent, runs a command
or polls on the operator's behalf.

## 6. Field inventory

New persisted fields: every `projectInfo` string above (trusted CLI
publication, scanned at validation with the shared patterns plus the
`url-embedded-credential` rule of section 2, and validated again by the
service before exposure), and the `context.section` value `projectInfo` on the
HTTP reply path (fixed set, scanned with the other context values). The exact
boundary of the credential rule and its synthetic regression set are recorded
in [persisted-fields.md](persisted-fields.md).

## 7. Acceptance criteria

| # | Criterion | Where it is met |
| --- | --- | --- |
| 1 | Optional; no empty section; documented data contract | Sections 1, 3, 4 |
| 2 | Durable after session end and archiving; maintainer and takeover described | Section 1, SKILL.md |
| 3 | Summary cards, keyboard/narrow expandable details, host-independent links | Sections 3, 4 |
| 4 | Synthetic example usable without history; no SSH/Podman/platform assumption | `docs/examples/project-info.json` |
| 5 | Sources, uncertainty, verification time/scope; changed setup invalidates old verification | Section 3 |
| 6 | Request to a clear responsible agent; real state; preserved when unavailable | Section 5 |
| 7 | SKILL/README/example/CHANGELOG; one authoritative write point | Section 1, section 8, SKILL.md |
| 8 | Existing permissions; no hidden-data leak; no secrets; locks and atomic writes | Section 2 |

## 8. Operator overview

A project can carry an optional guide for operators on `/p/<project>/`: where
the system runs, which account and working directory to use, prerequisites,
check and log commands with how to read the result and its limits, and links to
the repository, issues, docs and models. It lives on one reserved dashboard,
`<project>/project-info`, which the responsible agent registers and publishes
like any other dashboard:

```sh
python3 -m agent_dashboard register --id myproject/project-info --title "Project information" \
  --role orchestrator --goal "Keep operator guidance current"
python3 -m agent_dashboard status --id myproject/project-info status.json
```

For this reserved name, `register` defaults the folder to
`$XDG_STATE_HOME/agent-dashboard/projects/<project>/project-info` instead of
the checkout, so the guide survives finished sessions, removed worktrees and
archived work dashboards. A successor takes over by re-registering the same ID
with its own role and goal; the registry role is the maintainer the page shows.
`archive` disables the guide and keeps its folder; re-registering restores it.
Work dashboards link to the guide instead of copying it.

| State | Project overview |
| --- | --- |
| No reserved dashboard, or the viewer may not read it | Nothing |
| Registered, nothing published | One line naming the maintainer role |
| Stored guide fails validation | One line naming the role and the problem |
| Published | Cards, maintainer, agent availability and unacknowledged requests |

Each card shows its title, summary, links and a compact line with its
execution context: where its commands run, such as host, account, working
directory, connection method and service. Its expandable details hold facts
with sources, instructions derived from configuration, commands with their
interpretation and limits, uncertainty, verification time, scope and context,
and artifacts. Each command is marked verified at a given time only while both
the command and the card's context exactly match what was verified; otherwise
it is marked not covered, with the
reason (command changed or context changed). A context change uncovers every
command on the card until the agent runs the checks again. Republishing
unchanged guidance never refreshes a verification. Active work dashboards
stay above the section; the reserved dashboard is not listed or counted among
them.

Readers of the reserved dashboard see the guide. Writers may also send a
request about a card to the responsible agent. The request is stored as an
ordinary note on the reserved dashboard and nothing more: the page shows the
agent's delivery state and how many requests are unacknowledged. Nothing starts
an agent, runs a command or polls for the operator. Without a watcher the
request stays pending until the agent's next `pending` check, and the guide
stays readable.

The section follows the existing per-dashboard permissions. The overview reads
`projectInfo` only from the reserved dashboard, so data from a hidden or
restricted dashboard never becomes project information. Publishing changes no
access configuration. The validator refuses recognisable passwords, tokens and
keys, and URLs with a password in them (`scheme://user:password@host`)
anywhere in the guide, with exit 2. A `<name>` placeholder such as `<token>`
passes everywhere, and so does plain `user@host`. `$NAME` passes in URLs and
shell text but not in an assignment such as `password=$NAME`. The service
validates the stored guide again before showing anything; a guide that fails
shows only an error line. See the
data contract above, the
[synthetic example](examples/project-info.json) and the
[agent routine](../agent_dashboard/skill/SKILL.md#project-information).
