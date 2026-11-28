# Projects, access and sharing

Reference for registration details, the operator's configuration file, multiuser access, sharing and rollout. A single user on one laptop needs
none of this to get started: see the [README](../README.md) first.

## Projects, registration and shared access

IDs stay `<project>/<dashboard>`; both segments retain the slug rules and
40-character limit. URLs have no user prefix. New CLI registrations require
nonempty, trimmed role (up to 80 characters) and goal (up to 2000 characters):

```sh
python3 -m agent_dashboard register --id myproject/orchestrator --title "Delivery" \
  --role orchestrator --goal "Deliver the agreed MVP"
python3 -m agent_dashboard register --id myproject/product-owner --title "Product Owner" \
  --role product-owner --goal "Clarify priorities and acceptance criteria"
```

Create the Product Owner dashboard only when its responsible session starts.
It uses ordinary notes, versioned cards and acknowledgements; the agent role
is distinct from the human project owner. One session publishes/acknowledges
each dashboard. Give each decision one authoritative dashboard and link from
others. Legacy registry entries remain usable with advisory missing-metadata
warnings. Existing-ID updates in the same directory may omit role or goal;
omitted metadata and registration time are preserved. If a checkout is renamed
and its old path left as a symlink, re-register with the new path: the registry
then stores the canonical new path, so the symlink can be removed without
hiding the dashboard. A `watch` or Codex watcher running at that moment stops
once with exit 1 and must be re-armed.

If a registered folder is gone, for example a checkout renamed or moved
without a symlink, the dashboard is hidden and `list` marks it
`(folder missing, hidden)`. Point the registration at the folder's canonical
new path with `python3 -m agent_dashboard relocate --id <id> --dir <folder>`.
Only `dir` changes: ID, URL, registration time and every other field stay, and
nothing in the folder is read or written, so a retained archive stays
byte-identical. The command refuses while the old folder still exists or
cannot be checked (a dangling symlink, an unreadable parent), when the target
path contains a symlink (it names the canonical path to use), lies inside the
registry or is registered to another dashboard, and while the registry has an
unreadable entry. An unmounted volume looks like a missing folder; mount it
first. `register` updates, `relocate` and `archive` serialize on a per-project
lock, so a racing `archive` is never undone by a later write; `relocate` also
holds the registry-wide lock, so two relocations never land on one folder.
This version has no rollback for a relocation; treat the target as final.

| Route | Content |
| --- | --- |
| `/` | Visible projects and dashboards with attention summaries |
| `/p/<project>/` | Visible project dashboards, including Product Owner when registered, and project information when its reserved dashboard is registered and readable |
| `/d/<project>/<dashboard>/` | Dashboard, project breadcrumb, role, goal and viewer access |
| `/api/dashboards` | Authorized dashboard/project summaries and viewer identity |
| `/api/dashboards?project=<project>` | Same response shape restricted to an accessible project, plus a server-produced `projectInfo` object when the project's reserved dashboard is readable |

The overview's **Needs you** count means input is still needed from the human.
Sending a published answer option for the current card version removes it from
that count immediately, without waiting for an agent acknowledgement. The open
card stays on its dashboard, marked **Answered · agent follow-through**. Asking
for clarification in free text without selecting an option keeps the count;
text is never classified as an answer by its wording. Explicit grill-me answers,
changes and postponements also remove attention; Discuss does not.

An agent's `needs-clarification` or `rejected` acknowledgement restores attention;
a new concrete answer removes it again. A new card version needs a new answer.
Answering does not close the card or complete agent follow-through: `pending`,
`unacked` and retained reply/acknowledgement history keep their existing meanings.

### Operator configuration

Configuration lives at `$XDG_CONFIG_HOME/agent-dashboard/config.toml` (default
`~/.config/agent-dashboard/config.toml`) and is loaded at service startup.
Restart after changes. With no access configuration, or `multiuser = false`,
local access retains full read/write behavior. User rules require an explicit
`multiuser` setting; invalid configuration fails rather than opening access.

```toml
[projects.myproject]
title = "My Project"
owning_user = "owner"

[access]
multiuser = true

[access.users.owner]
default = "write"

[access.users.collaborator]
default = "none"
projects = { myproject = "read" }

[access.users.collaborator.dashboards]
"myproject/product-owner" = "write"
"myproject/example" = "none"
```

Permissions are `none`, `read` (history and panels), or `write` (also ordinary
replies/answers). Exact dashboard override wins over project grant, then user
default; omitted defaults are `none`. Project and default grants cover future
dashboards for read only: anyone but the project owner writes only to
dashboards listed for them under `dashboards`, so a new registration never
becomes writable for a colleague by itself. An inherited `write` grant still
loads, but gives non-owners `read`. At startup the service prints, on stderr,
which registered dashboards each user lost write to, with the exact TOML and
Home Manager lines that restore it; `agent-dashboard doctor` prints the same as
`[warn]` lines. Nothing changes the configuration for you.
Usernames are case-sensitive and must exactly match authenticated identities.
Multiuser mode requires a known identity and a configured owner for every
configured project. Owners must be configured users with project-wide write
access; dashboard overrides cannot reduce it, even for future registrations.
Unlisted registered projects are web-denied to everyone, including global
writers. Local publication and acknowledgements remain trusted file operations.
Agents must not write ACLs or select the human project owner during registration.
`register` and `status` warn when the local multiuser configuration has no owner
for their project; successful registration/publication still exits 0. The global
overview explains these hidden projects only to users with `default = "write"`
and no project/dashboard overrides that reduce access. Restricted viewers receive
neither their names nor counts. This visibility of configuration names is
unchanged for a global writer who is not the project owner: such a user still
learns the hidden projects' names, even though their own writes are capped to
read except on listed dashboards. Apply the service configuration to enable access;
CLI warnings inspect the local file, while the server uses its startup configuration.

Home Manager exposes the same nested configuration through
`services.agent-dashboard.settings`, for example:

```nix
services.agent-dashboard.settings = {
  projects.myproject = { title = "My Project"; owning_user = "owner"; };
  access = {
    multiuser = true;
    users.owner.default = "write";
    users.collaborator = {
      default = "none";
      projects.myproject = "read";
      dashboards."myproject/product-owner" = "write";
      dashboards."myproject/example" = "none";
    };
  };
};
```

The module keeps loopback host and `services.agent-dashboard.port`
authoritative and restarts on generated TOML changes.

### Authentication and owner rulings

The backend stays loopback-only. In the existing authenticated Caddy
`reverse_proxy` route, the operator must overwrite the identity header:

```caddyfile
header_up X-Dashboard-User {http.auth.user.id}
```

Keep existing TLS, external POST Origin validation, upstream Host/Origin
rewriting and Authorization removal. Trust the header only within the local
host/proxy boundary; identity never comes from URL or reply body. Caddy
credentials remain separate per person, with passwords/hashes in its existing
secret mechanism, never this repository. NetBird connectivity, policy and DNS
are independent of application authorization. Multiuser local browsers must
use the authenticated proxy. Missing identity returns 401, unknown identity
403, inaccessible projects/dashboards 404, and forbidden writes or nonowner
rulings on readable dashboards 403.

Reply and archive authors depend on the mode. In multiuser mode the service
records the authenticated identity from the proxy. In single-user mode it
ignores `X-Dashboard-User`, so new replies and archive receipts record
`author: null` (Local user). There, anyone with local or shared write access
may reply, amend any interview answer and answer owner rulings. A named,
authenticated author needs multiuser mode behind the authenticated proxy
above. Compatibility cost: a single-user setup whose proxy sets the header
loses those names in new rows. Whether any existing setup does so is unknown
and was not checked. Rows written by earlier versions keep whatever author
string was stored and are presented as before (see
[Replies and validation](replies.md#replies-and-validation)). A stored author is never proof of
an authenticated identity, and the current mode does not tell which mode wrote
it. A legacy missing author means Unknown user. Agents surface incompatible human
feedback, pause affected work and publish a required owner-ruling card with
at least two distinct valid same-dashboard `conflict.replyIds`. Only the
configured owner may answer it in multiuser mode. A NOTE is discussion, not a
ruling; stale ruling versions get 409. See the complete
[agent protocol](../agent_dashboard/skill/SKILL.md#conflicting-human-feedback-and-owner-rulings).
Owner submission alone leaves the card open, awaiting agent follow-through;
it neither acknowledges disputed replies nor performs work. The agent must
record each instruction's disposition and publish an answered outcome with
evidence. After changing ownership, restart the service **immediately before
agents act**; CLI configuration does not prove which owner the service loaded.

### Share a dashboard with a colleague

A colleague needs an entry in **two explicit user lists**, under the same
name: Caddy's `basic_auth` credentials, which authenticate the login, and
the dashboard's `access.users`, which authorize it. Caddy passes the login
name on unchanged as `X-Dashboard-User`, so the two names must match exactly,
including case.

Print the lines for an exact dashboard grant:

```sh
agent-dashboard access snippet --dashboard myproject/orchestrator \
  --user colleague --grant write --new-user
```

```text
[access.users.colleague]
default = "read"

[access.users.colleague.dashboards]
"myproject/orchestrator" = "write"
...
basic_auth {
	colleague <hash from: caddy hash-password>
}
# Its reverse_proxy must overwrite the identity header:
header_up X-Dashboard-User {http.auth.user.id}
```

The full output also has the Home Manager form. Without `--new-user` it
prints only the exact dashboard rule, for a user both lists already have.
`--new-user` adds the user with `default = "read"`: the colleague can then
read every dashboard of every configured project, but writes only where a
dashboard rule says `write`. For a narrower start, replace it with
`default = "none"` plus project rules. The command only prints. It reads no
configuration or registry, writes no files, calls no service and never asks
for a password; invalid user or dashboard names exit 2. Agents may run it and
hand you the output, but only you apply access configuration.

The operator then:

1. Runs `caddy hash-password` and puts the hash in place of the placeholder,
   through Caddy's existing secret mechanism. The directive is `basic_auth`;
   the older `basicauth` spelling still worked in the pinned Caddy (2.11.4
   when checked) but logs a deprecation warning. A name containing `:`, `\` or `{$` cannot be used:
   basic auth splits at the colon, and Caddy changes the other two, so the
   command prints no Caddy line for it. Check any other unusual name with
   `caddy adapt`.
2. Keeps `header_up X-Dashboard-User {http.auth.user.id}` in that route's
   `reverse_proxy`, with the TLS and Origin guards described above.
3. Adds the dashboard lines to `config.toml` or Home Manager, applies them and
   restarts the dashboard service (Home Manager restarts it on a change), then
   reloads Caddy.

To verify, the project owner opens the dashboard: its **Access** section lists
every configured user with their permission and its source (exact dashboard
rule, project rule, user default, or inherited write limited to read) as the
running service loaded it. Then the colleague logs in through the
authenticated route, sees the dashboard, and can reply only with `write`.
The section is the owner's alone; other viewers get no `viewer.access` list in
`state.json` and learn no other user names.

### Rollout and rollback handoff

Deployment belongs to the operator; this checkout changes no live
configuration or client data.

1. Update your deployment package pin to the reviewed revision and deploy CLI,
   service and both clients' shared skill with multiuser disabled. Stop any
   `dashboard-share` share first: the helper has no login, so it must never
   front a multiuser service (see [Temporary LAN sharing](#temporary-lan-sharing)).
2. Configure titles, owners and ACLs through Home Manager. List every existing
   project that should stay visible; unlisted projects are denied when enabled.
   `agent-dashboard access snippet` prints the exact dashboard grants to add
   (see [Share a dashboard with a colleague](#share-a-dashboard-with-a-colleague)).
3. Add each person's separate Caddy password hash through its existing secret
   mechanism and overwrite the identity header. Preserve TLS/Origin guards.
4. Before enabling, each responsible publishing session increments `v` on every
   still-open ruling card and republishes it, so the ruling needs a fresh
   current-version response. Earlier responses stay as history and are stale, so
   do not treat them as a fresh owner decision: a stored name does not prove who
   wrote it. This is a manual step. Nothing migrates versions for you, and
   archived discussions stay as they are.
   Enable multiuser, apply/restart and verify both accounts over HTTPS:
   the owner sees all configured projects; the collaborator sees only granted
   projects, future dashboards are readable, and the collaborator writes only
   where listed. Check the startup log or `doctor` for capped-grant warnings
   and add any exact rules you want to keep; the owner's **Access** section
   shows each user's permission and its source as the service loaded them. Verify read-only writes are
   denied, authors cannot be forged, nonowners cannot rule, and owner answers
   remain open until agent acknowledgement/outcome publication. Check network
   reachability, policy and DNS separately.
5. Responsible sessions re-read the shared skill, re-register role/goal and
   create Product Owner dashboards as they start, following the project's role
   file (adapted from the [Product Owner template](roles/product-owner.md)).
   Any agent profile is yours to apply; agent-dashboard cannot enforce it (see
   the guides for [Claude Code](profiles/claude-code.md) and
   [Codex](profiles/codex.md)). Replace old session watchers according to
   the skill.

For rollback, restore the previous reviewed application/configuration or
restrict shared network access first. Do not casually disable multiuser while
the shared proxy remains reachable: that grants every visitor full access,
and new replies and archive receipts are then recorded as Local user,
whatever the proxy sends.

### Synthetic verification

Isolate both configuration and state for every development command, including
registration. Use only invented project folders and users, with no real
credentials or client data:

```sh
task_tmp=$(mktemp -d /tmp/agent-dashboard-multiuser.XXXXXX)
mkdir -p "$task_tmp/config/agent-dashboard" "$task_tmp/state"
export XDG_CONFIG_HOME="$task_tmp/config" XDG_STATE_HOME="$task_tmp/state"
# Put the synthetic TOML above in "$XDG_CONFIG_HOME/agent-dashboard/config.toml".
python3 -m agent_dashboard register --id myproject/orchestrator --title "Synthetic delivery" \
  --dir "$task_tmp/delivery" --role orchestrator --goal "Exercise permissions"
python3 -m agent_dashboard serve --port 8767
```

Use a temporary proxy that overwrites identity for synthetic personas, or
browser request-header tooling, to verify desktop/mobile and light/dark
navigation, read-only keyboard controls, attributable discussion, owner rulings,
drafts/focus and access revocation. Do not edit live Caddy or use real logins.
Stop owned temporary servers/proxies after checking. Automated CLI/HTTP flow:

```sh
python3 -m unittest tests.test_multiuser_workflow -v
python3 -m unittest discover -s tests -t . -v
nix build .#checks.x86_64-linux.default
nix build .#checks.x86_64-linux.hm-module
```

Nix requires tracked source; a coordinator may use a temporary source copy
with named reviewed new files. Synthetic identity-header tests verify the
application contract, not real Caddy login or NetBird reachability.

## Temporary LAN sharing

The installed package includes `dashboard-share`, a small Caddy/systemd helper:

```sh
dashboard-share start --bind 192.168.1.50 --duration 3h
dashboard-share status
dashboard-share stop
```

Replace the example address with this computer's LAN IPv4 address (`ip -4 addr`
lists them). The helper prints the URL, expiry and stop command. By default it
listens on that address at port **8768** and forwards to **127.0.0.1:8765**.
Use `--port` or `--upstream-port` to change either port. Durations accept whole
seconds, minutes or hours (`30m`, `3h`), default to three hours and are capped
at 24 hours. One share per user can run at a time; stop it before changing it.

With multiuser disabled, sharing exposes all dashboards and their reply
controls over plain HTTP, without a login. The helper provides no authenticated
identity and is not a multiuser login proxy. It removes any client-supplied
`X-Dashboard-User` header before forwarding. When the local configuration
enables multiuser, `dashboard-share start` exits 1 before creating a unit and
names the authenticated proxy. If the local file differs from what the running
service loaded, the upstream check still refuses: the service answers HTTP 401
and `start` prints the same hint. A share already running when multiuser is
switched on answers HTTP 401 to everyone. An unreadable configuration also
stops `start`. For multiuser access, use the authenticated proxy described in
[Authentication and owner rulings](#authentication-and-owner-rulings).
Use the printed IP URL; hostname aliases are not configured.
The proxy checks that submitted messages came from that URL before translating
the Host and Origin headers expected by the local dashboard. The underlying
service, registry and data remain unchanged. This starts no agent sessions.

The transient systemd user service owns the proxy after the command exits,
stops it on expiry, and does not restart it after failure or reboot. It may
also stop on logout if the user manager exits. Caddy's admin endpoint, automatic
HTTPS and configuration autosave are disabled. `status` shows the deadline;
after expiry it reports `Not sharing.` Logs are available with:

```sh
journalctl --user -u agent-dashboard-share.service
```

The helper verifies local connectivity, but only a check from another computer
can confirm LAN reachability. If it cannot connect, check the
host firewall for the selected TCP port and check for Wi-Fi client isolation.
The helper never changes firewall rules. For Nix deployments, update the
package input and apply Home Manager. The helper is installed alongside the CLI.

From this checkout, use `python3 -m agent_dashboard.share ...`; Caddy,
`systemd-run` and `systemctl` must be on PATH. The Nix package supplies them
for the installed helper. The Codex bridge also uses the Python `websockets` package.
