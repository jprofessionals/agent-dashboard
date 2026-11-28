"""The agent-dashboard command never calls the dashboard HTTP service.

Data commands work on files; reply delivery helpers connect to Codex or T3.
"""

import argparse
import contextlib
from importlib import resources
import json
import os
import re
import signal
import subprocess
import sys
import time

from . import __version__, access, artifacts, attachments, config, delivery, discussions, redaction, registry, setup_checks, state, store, validate

POLL_SECONDS = 2
MAX_WAIT = 600
DEFAULT_WATCH = 2 * 60 * 60
MAX_WATCH = 8 * 60 * 60
EXIT_INVALID = 2
REPLY_PREVIEW_CHARS = 1000
EXIT_TIMEOUT = 3


class CliError(Exception):
    """Printed on stderr; exit 1."""


def parse_duration(text):
    m = re.fullmatch(r"(\d+)([sm]?)", text.strip())
    if not m:
        raise argparse.ArgumentTypeError(f"bad duration {text!r}: use 90s, 10m or 600")
    seconds = int(m.group(1)) * (60 if m.group(2) == "m" else 1)
    return min(seconds, MAX_WAIT)


def parse_watch_duration(text):
    if text.strip() == "session":
        return None
    m = re.fullmatch(r"(\d+)([smh]?)", text.strip())
    if not m:
        raise argparse.ArgumentTypeError(f"bad duration {text!r}: use 90s, 30m, 2h, 7200 or session")
    seconds = int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600}[m.group(2)]
    return min(seconds, MAX_WATCH)


def _entry(dash_id):
    entry = registry.get(registry.default_root(), dash_id)
    if entry is None:
        raise CliError(f"{dash_id} is not registered; run agent-dashboard register first")
    return entry


def _url(dash_id):
    return f"http://127.0.0.1:{config.load()['server']['port']}/d/{dash_id}/"


def cmd_artifact_publish(args):
    entry = _entry(args.id)
    manifest = artifacts.publish(entry["dir"], args.name, args.title, args.document,
                                 args.image, args.status, args.back_to)
    reference = {"dashboardId": entry["id"], "name": manifest["name"],
                 "revision": manifest["revision"], "title": manifest["title"]}
    if manifest["status"]:
        reference["status"] = manifest["status"]
    if manifest["images"]:
        reference["preview"] = manifest["images"][0]
    print(json.dumps({"url": f"/d/{entry['id']}/artifacts/{manifest['name']}/{manifest['revision']}/",
                      "revision": manifest["revision"], "artifact": reference,
                      "files": manifest["files"]}, indent=2))
    return 0


def _read_input(path):
    if path in (None, "-"):
        return sys.stdin.buffer.read()
    with open(path, "rb") as f:
        return f.read()


def _git_toplevel():
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        raise CliError("not inside a git repository; pass --dir") from None
    return out.stdout.strip()


def _view(entry):
    folder = entry["dir"]
    try:
        status = store.read_status(folder)
    except FileNotFoundError:
        status = None
    except ValueError as e:
        raise CliError(f"{entry['id']}: {e}") from None
    try:
        replies, acks = store.read_replies(folder), store.read_acks(folder)
    except store.CorruptLog as e:
        raise CliError(f"{entry['id']}: {e}; nothing was skipped, fix or move that line") from None
    cfg = config.load()
    return state.derive(status, replies, acks, noack_minutes=cfg["ui"]["noack_minutes"],
                        owning_user=access.owning_user(cfg, entry["id"].split("/")[0]),
                        multiuser=access.is_multiuser(cfg))


def _reply_output(reply, full=False, entry=None):
    item = state.brief(reply)
    item.update(redacted=False, truncated=False)
    def safe(value):
        if value is None:
            return None
        # Old, hand-written logs need not have the HTTP endpoint's types.
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        masked = redaction.mask(text)
        item["redacted"] |= masked != text
        if not full and len(masked) > REPLY_PREVIEW_CHARS:
            masked = masked[:REPLY_PREVIEW_CHARS] + "… [truncated; use --full]"
            item["truncated"] = True
        return masked
    # revisitWhen (#17): the service scans new postpone triggers, but legacy or
    # hand-written log lines reach this output unscanned like every other field.
    for key in ("text", "option", "context", "inReplyTo", "author", "conflict", "revisitWhen"):
        if key in item:
            if key == "conflict" and isinstance(item[key], dict):
                item[key] = {k: [safe(rid) for rid in v] if k == "replyIds" and isinstance(v, list) else safe(v)
                             for k, v in item[key].items()}
            else:
                item[key] = ({k: safe(v) for k, v in item[key].items()}
                             if key == "context" and state.valid_context(item[key]) else safe(item[key]))
    if "attachments" in item:
        try:
            refs = (attachments.local_refs(entry["dir"], entry["id"], reply) if entry
                    else attachments.validate_metadata(item["attachments"]))
            item["attachments"] = [dict(ref, name=safe(ref["name"])) for ref in refs]
        except (OSError, ValueError):
            item["attachments"] = []
            item["attachmentError"] = "Invalid attachment references; inspect the original reply before acting."
    return item


def _print_briefs(view, rids, full=False, entry=None):
    wanted = set(rids)
    for r in view["replies"]:
        if r["rid"] in wanted:
            print(json.dumps(_reply_output(r, full, entry), ensure_ascii=False))


def _print_warnings(doc):
    for warning in validate.warnings(doc):
        print(f"warning: {warning}", file=sys.stderr)


def cmd_serve(args):
    from . import server

    cfg = config.load()
    port = args.port if args.port is not None else cfg["server"]["port"]
    if port != cfg["server"]["port"]:
        print(f"warning: --port {port} overrides the service port, but CLI links use "
              f"port {cfg['server']['port']} from {config.config_path()}", file=sys.stderr)
    # The narrowed access is reported, never applied silently or fixed here.
    try:
        found = registry.entries(registry.default_root())[0]
    except OSError as error:
        print(f"warning: registry could not be read for access warnings: {error}", file=sys.stderr)
        found = []
    for group in access.capped_grants(cfg, found):
        print(access.capped_warning(*group), file=sys.stderr)
    srv = server.make_server(cfg["server"]["host"], port, registry.default_root(), cfg)
    print(f"agent-dashboard: serving http://127.0.0.1:{srv.server_address[1]}/", file=sys.stderr, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def cmd_register(args):
    project, name = registry.parse_id(args.id)
    root = registry.default_root()
    if registry.get(root, args.id) is None and (args.role is None or args.goal is None):
        raise CliError("new registrations require --role and --goal")
    if args.dir:
        folder = args.dir
    elif name == validate.PROJECT_INFO_DASHBOARD:
        # Outside every checkout, so a successor anywhere re-registers the same
        # folder and the guide outlives work dashboards and clones.
        folder = os.path.join(os.path.dirname(root), "projects", project, name)
    else:
        folder = os.path.join(_git_toplevel(), ".dashboard", name)
    try:
        entry, how = registry.register(root, args.id, args.title, folder,
                                       agent_role=args.role, goal=args.goal)
    except registry.RegistryError as e:
        old = registry.get(root, args.id)
        if (args.dir or name != validate.PROJECT_INFO_DASHBOARD or old is None
                or os.path.realpath(old["dir"]) == os.path.realpath(folder)):
            raise
        # A guide registered before the reserved default lives in a checkout; the
        # successor keeps publishing there or moves the whole folder (status,
        # replies, acks, artifacts) explicitly.
        raise CliError(f"{e}. {args.id} was registered before the reserved default folder: pass "
                       f"--dir {old['dir']} to keep publishing there, or archive it, move that folder to "
                       f"{folder} and register again") from None
    # Outside the registry lock (#5, accepted): a relocate that lands between
    # register() and this makedirs leaves an empty folder here while the entry
    # names the relocated one. Nothing is lost: the next register with this path
    # is refused as another folder, and a running watch stops with "registered
    # folder changed". Moving makedirs under the lock is outside #5's scope.
    os.makedirs(entry["dir"], exist_ok=True)
    _warn_missing_metadata(entry)
    _warn_unconfigured_project(entry)
    _warn_data_in_git(entry)
    print(f"{how} {args.id} -> {entry['dir']}")
    print(_url(args.id))
    return 0


def _warn_data_in_git(entry):
    check = setup_checks.check_data(entry["dir"])
    for concern in setup_checks.data_concerns(check) if check else ():
        print(f"warning: {entry['id']}: {concern}", file=sys.stderr)


def _warn_missing_metadata(entry):
    missing = [flag for key, flag in (("agentRole", "--role"), ("goal", "--goal"))
               if key not in entry]
    if missing:
        print(f"warning: {entry['id']}: metadata not specified; re-register with {' and '.join(missing)}",
              file=sys.stderr)


def _warn_unconfigured_project(entry):
    cfg = config.load()
    project_id = entry["id"].split("/")[0]
    if access.is_multiuser(cfg) and access.owning_user(cfg, project_id) is None:
        print(f"warning: {entry['id']}: web access is disabled by local multiuser configuration "
              f"({config.config_path()}): project {project_id} has no owning_user. "
              f"Ask the operator to configure projects.{project_id}.owning_user and apply the "
              "service configuration. Dashboard data is saved; CLI commands still work.", file=sys.stderr)


def cmd_relocate(args):
    entry = registry.relocate(registry.default_root(), args.id, args.dir)
    print(f"relocated {args.id} -> {entry['dir']}")
    print(_url(args.id))
    return 0


def cmd_archive(args):
    entry = registry.get(registry.default_root(), args.id)
    if entry is None or not registry.archive(registry.default_root(), args.id):
        raise CliError(f"{args.id} is not registered")
    print(f"archived {args.id} (folder kept: {entry['dir']})")
    return 0


def cmd_list(args):
    found, problems = registry.entries(registry.default_root())
    for e in found:
        _warn_missing_metadata(e)
        mark = "" if os.path.isdir(e["dir"]) else "  (folder missing, hidden)"
        print(f"{e['id']}\t{e['title']}\t{e['dir']}{mark}")
    for p in problems:
        print(f"problem: {p}", file=sys.stderr)
    return 0


def cmd_capabilities(args):
    print(json.dumps(discussions.CAPABILITIES))
    return 0


def _archive_output(record):
    """CLI-only view of an archive receipt: presented(), plus a masked string author.

    pending, wait and watch mask reply authors, and a receipt written before
    #16 may hold any author string, so this command masks it the same way
    (#37). Only a string author is masked; null, a missing key and every other
    field are printed as presented() returns them, and the receipt file is
    not changed. The web (state.json, the overview) keeps the stored author,
    as #18 decided, so this stays here and not in discussions.presented().
    """
    shown = discussions.presented(record)
    if isinstance(shown.get("author"), str):
        shown["author"] = redaction.mask(shown["author"])
    return shown


def cmd_discussion_archive(args):
    entry = _entry(args.id)
    try:
        record = discussions.archive(entry["dir"], args.outcome, note=args.note)
    except discussions.SecretNote:
        raise CliError(f"{args.id}: archive note refused as a possible secret; nothing was archived") from None
    print(json.dumps(_archive_output(record)))
    return 0


def cmd_status(args):
    entry = _entry(args.id)
    doc, errs = validate.validate_bytes(_read_input(args.file))
    if errs:
        for e in errs:
            print(e, file=sys.stderr)
        return EXIT_INVALID
    if any("conflict" in c for c in doc.get("needsYou", [])):
        try:
            errs = validate.conflict_references(doc, store.read_replies(entry["dir"]))
        except (OSError, store.CorruptLog) as e:
            errs = [f"reply log unreadable: {e}"]
        if errs:
            for e in errs:
                print(e, file=sys.stderr)
            return EXIT_INVALID
    doc.setdefault("schema", 1)
    doc["updated"] = store.now_iso()
    try:
        store.write_status(entry["dir"], doc)
    except ValueError as e:
        print(e, file=sys.stderr)
        return EXIT_INVALID
    _print_warnings(doc)
    open_cards = sum(1 for c in doc.get("needsYou", []) if c.get("status", "open") == "open")
    print(f"published {args.id}: {open_cards} open card(s), updated {doc['updated']}")
    try:
        _warn_unconfigured_project(entry)
        view = _view(entry)
        if view["pending"]:
            print(f"warning: {len(view['unacked'])} unacknowledged, {len(view['pending'])} awaiting follow-through; "
                  f"run agent-dashboard pending --id {args.id} --full", file=sys.stderr)
    except (CliError, OSError, ValueError) as e:
        print(f"warning: published, but could not check replies: {e}", file=sys.stderr)
    return 0


def cmd_validate(args):
    doc, errs = validate.validate_bytes(_read_input(args.file))
    if not errs:
        # Same size rule as `status`, which stamps and pretty-prints the document.
        doc.setdefault("schema", 1)
        doc["updated"] = store.now_iso()
        try:
            store.check_status_size(doc)
        except ValueError as e:
            errs = [str(e)]
    for e in errs:
        print(e, file=sys.stderr)
    if errs:
        return EXIT_INVALID
    _print_warnings(doc)
    print("ok")
    return 0


def cmd_pending(args):
    entry = _entry(args.id)
    view = _view(entry)
    _print_briefs(view, view["pending"], args.full, entry)
    sys.stdout.flush()
    store.checked_inbox(entry["dir"], "pending")
    return 0


def cmd_wait(args):
    return _wait_for_replies(args, args.timeout, "wait")


@contextlib.contextmanager
def _watch_signals():
    def interrupted(signum, frame):
        raise KeyboardInterrupt

    previous = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def cmd_watch(args):
    with _watch_signals():
        return _wait_for_replies(args, args.max, "watch")


def cmd_codex_watch(args):
    from . import codex_watch

    try:
        with _watch_signals():
            return codex_watch.command(args)
    except codex_watch.BridgeError as e:
        raise CliError(str(e)) from None


def cmd_t3_watch(args):
    if args.action == "start" and not args.webhook_file:
        raise CliError("t3-watch start requires --webhook-file (private T3 binding JSON)")
    args.transport = "t3"
    args.socket = os.path.abspath(args.webhook_file) if args.webhook_file else None
    return cmd_codex_watch(args)


def _wait_for_replies(args, timeout, via):
    entry = _entry(args.id)
    watcher = delivery.Watcher(entry, "claude", timeout) if via == "watch" else None
    try:
        return _poll_replies(args, timeout, via, entry, watcher)
    except BaseException as e:
        if watcher:
            watcher.failed(e)
        raise


def _poll_replies(args, timeout, via, entry, watcher):
    deadline = time.monotonic() + timeout if timeout is not None else None
    while True:
        if discussions.lifecycle(entry["dir"]):
            raise CliError(f"{args.id}: session archived; watch stopped")
        if via == "watch":
            current = registry.get(registry.default_root(), args.id)
            if current is None:
                raise CliError(f"{args.id}: dashboard archived or registration removed; watch stopped")
            if current["dir"] != entry["dir"]:
                raise CliError(f"{args.id}: registered folder changed; watch stopped")
            if not os.path.isdir(entry["dir"]):
                raise CliError(f"{args.id}: data folder missing: {entry['dir']}; watch stopped")
        view = _view(entry)
        if view["wakeReplies"]:
            _print_briefs(view, view["pending"] if "questions" in view else view["unacked"], args.full, entry)
            sys.stdout.flush()
            store.checked_inbox(entry["dir"], via)
            if watcher:
                watcher.update("delivered", "Replies returned to the client; waiting for the agent to handle them.")
            return 0
        store.checked_inbox(entry["dir"], via)
        if watcher:
            watcher.update()
        left = deadline - time.monotonic() if deadline is not None else POLL_SECONDS
        if left <= 0:
            if watcher:
                watcher.update("expired", "The reply watcher reached its time limit. Resume the agent in chat.")
            print(f"no new reply within {timeout}s; open cards stay on {_url(args.id)}", file=sys.stderr)
            return EXIT_TIMEOUT
        time.sleep(min(POLL_SECONDS, left))


def _cleanup_candidates(entry):
    # A missing/unusable status must not make every card look withdrawn.
    doc = store.read_status(entry["dir"])
    if validate.validate(doc):
        raise CliError("status.json is invalid; repair it before cleaning up replies")
    view = state.derive(doc, store.read_replies(entry["dir"]), store.read_acks(entry["dir"]))
    candidates = []
    for reply in view["replies"]:
        if reply["id"] == state.NOTE or reply["state"] != "seen" or not reply["stale"]:
            continue
        rid = reply["rid"]
        if rid == "None" or not rid or sum(r["rid"] == rid for r in view["replies"]) != 1:
            raise CliError("stale seen reply has a missing or ambiguous rid; repair the log first")
        if reply["currentV"] is None:
            reason = "card is no longer present"
        elif reply["cardStatus"] != "open":
            reason = "card is no longer open"
        else:
            reason = "card version changed"
        candidates.append((reply, f"Stale seen reply: {reason}; needs clarification before acting."))
    return candidates


def cmd_cleanup_seen(args):
    entry = _entry(args.id)
    candidates = _cleanup_candidates(entry)
    count = 0
    for reply, note in candidates:
        if args.apply:
            # Recheck before each append: another command may have settled the
            # reply or updated the card since the initial scan.
            current = {r["rid"]: (r, n) for r, n in _cleanup_candidates(entry)}
            if reply["rid"] not in current:
                continue
            reply, note = current[reply["rid"]]
            store.append_ack(entry["dir"], {
                "rid": reply["rid"], "state": "needs-clarification", "note": note, "at": store.now_iso(),
            })
        item = _reply_output(reply, entry=entry)
        item.update(cleanupReason=note, applied=args.apply)
        print(json.dumps(item, ensure_ascii=False))
        count += 1
    action = "Acknowledged" if args.apply else "Would acknowledge"
    print(f"{action} {count} stale seen reply/replies as needs-clarification."
          + ("" if args.apply else " Use --apply to append acknowledgements."), file=sys.stderr)
    return 0


def cmd_ack(args):
    entry = _entry(args.id)
    try:
        replies = store.read_replies(entry["dir"])
    except store.CorruptLog as e:
        raise CliError(f"{args.id}: {e}") from None
    if args.rid not in {str(r.get("rid")) for r in replies}:
        raise CliError(f"unknown reply {args.rid}")
    item = {"rid": args.rid, "state": args.state, "note": args.note, "at": store.now_iso()}
    if args.record:
        item["record"] = args.record
    store.append_ack(entry["dir"], item)
    print(json.dumps(item, ensure_ascii=False))
    return 0


def cmd_skill_export(args):
    from . import skill_export
    skill_export.export(args.output)
    return 0


def cmd_access_snippet(args):
    # Print only: no configuration, registry or service is read or written (#47).
    try:
        text = access.snippet(args.dashboard, args.user, args.grant, new_user=args.new_user)
    except (ValueError, registry.RegistryError) as e:
        print(f"agent-dashboard: {e}", file=sys.stderr)
        return EXIT_INVALID
    print(text)
    return 0


def cmd_doctor(args):
    from . import doctor
    return doctor.run(user=args.user)


def version_text():
    """The package version, plus the source commit when the build stamped one.

    Only the Nix flake writes SOURCE_REVISION, from the flake's own clean
    revision. Wheels and sdists carry none; never guess from a Git checkout.
    """
    text = f"agent-dashboard {__version__}"
    try:
        revision = resources.files(__package__).joinpath("SOURCE_REVISION").read_text().strip()
    except OSError:
        return text
    return f"{text} (source {revision})" if re.fullmatch(r"[0-9a-f]{40}", revision) else text


def build_parser():
    p = argparse.ArgumentParser(prog="agent-dashboard",
                                description="Live local dashboards for long agent sessions.")
    p.add_argument("--version", action="version", version=version_text())
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("doctor", help="check the local installation and configured service")
    s.add_argument("--user", help="your configured dashboard user for multiuser service diagnostics")
    s.set_defaults(func=cmd_doctor)

    s = sub.add_parser("skill", help="bundled agent instructions")
    actions = s.add_subparsers(dest="skill_action", required=True)
    a = actions.add_parser("export", help="export instructions without overwriting different files")
    a.add_argument("--output", help="create this file; default: stdout")
    a.set_defaults(func=cmd_skill_export)

    s = sub.add_parser("access", help="operator access configuration help (prints only)")
    actions = s.add_subparsers(dest="access_action", required=True)
    a = actions.add_parser("snippet", help="print TOML, Home Manager and Caddy lines for an exact dashboard "
                                           "grant; reads and writes nothing")
    a.add_argument("--dashboard", required=True, help="<project>/<name>")
    a.add_argument("--user", required=True, help="dashboard user name, exactly as Caddy authenticates it")
    a.add_argument("--grant", required=True, choices=("read", "write", "none"))
    a.add_argument("--new-user", action="store_true",
                   help='also add the user with default = "read" and print the Caddy credential placeholder')
    a.set_defaults(func=cmd_access_snippet)

    s = sub.add_parser("capabilities", help="documented interaction protocol versions as JSON")
    s.set_defaults(func=cmd_capabilities)

    s = sub.add_parser("discussion", help="retained interview lifecycle (keeps registration and URL)")
    actions = s.add_subparsers(dest="discussion_action", required=True)
    a = actions.add_parser("archive", help="freeze an interview and stop automatic replies")
    a.add_argument("--id", required=True)
    a.add_argument("--outcome", required=True, choices=discussions.OUTCOMES)
    a.add_argument("--note", default="")
    a.set_defaults(func=cmd_discussion_archive)

    s = sub.add_parser("serve", help="run the service")
    s.add_argument("--port", type=int)
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser("register", help="add a dashboard to the registry")
    s.add_argument("--id", required=True, help="<project>/<name>")
    s.add_argument("--title", required=True)
    s.add_argument("--role", help="responsible agent role (required for a new ID; max 80 characters)")
    s.add_argument("--goal", help="dashboard goal (required for a new ID; max 2000 characters)")
    s.add_argument("--dir", help="data folder (default <git toplevel>/.dashboard/<name>; for <project>/project-info "
                                 "$XDG_STATE_HOME/agent-dashboard/projects/<project>/project-info)")
    s.set_defaults(func=cmd_register)

    s = sub.add_parser("relocate", help="point a registration whose folder is gone at the folder's new "
                                        "place; ID, URL, registration time and metadata stay")
    s.add_argument("--id", required=True, help="<project>/<name>")
    s.add_argument("--dir", required=True, help="the existing folder by its canonical path (no symlinks)")
    s.set_defaults(func=cmd_relocate)

    s = sub.add_parser("archive", help="remove a dashboard from the registry; the folder stays")
    s.add_argument("--id", required=True)
    s.set_defaults(func=cmd_archive)

    s = sub.add_parser("list", help="list registered dashboards")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("status", help="validate and publish a status document")
    s.add_argument("--id", required=True)
    s.add_argument("file", nargs="?", help="JSON file; stdin when absent or -")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("validate", help="validate a status document without publishing")
    s.add_argument("file", nargs="?")
    s.set_defaults(func=cmd_validate)

    s = sub.add_parser("artifact", help="publish selected design documents and images")
    a = s.add_subparsers(dest="artifact_command", required=True)
    publish = a.add_parser("publish", help="copy a Markdown design and images into an immutable revision")
    publish.add_argument("--id", required=True, help="owning dashboard ID")
    publish.add_argument("--name", required=True, help="stable bundle name")
    publish.add_argument("--title", required=True)
    publish.add_argument("--document", required=True, help="Markdown file inside the dashboard folder")
    publish.add_argument("--image", action="append", default=[], help="selected PNG/JPEG file (repeatable)")
    publish.add_argument("--status", default="", help="e.g. Conceptual — not implemented")
    publish.add_argument("--back-to", default="", help="origin-relative dashboard/card URL")
    publish.set_defaults(func=cmd_artifact_publish)

    s = sub.add_parser("pending", help="replies whose latest ack is missing or seen, as JSON lines")
    s.add_argument("--id", required=True)
    s.add_argument("--full", action="store_true", help="print complete reply text and options (still masked)")
    s.set_defaults(func=cmd_pending)

    s = sub.add_parser("wait", help="block until a reply with no ack exists")
    s.add_argument("--id", required=True)
    s.add_argument("--timeout", type=parse_duration, default=MAX_WAIT, help="e.g. 90s, 10m (max 10m)")
    s.add_argument("--full", action="store_true", help="print complete reply text and options (still masked)")
    s.set_defaults(func=cmd_wait)

    s = sub.add_parser("watch", help="watch for a reply (default 2h, or --max session)",
                       description="Long-running wait using file polling every 2s. Exit 0: unacked replies as JSON lines; "
                                   "3: timeout; 1: interruption, archived/missing dashboard or read/write error; "
                                   "2: invalid arguments.")
    s.add_argument("--id", required=True)
    s.add_argument("--max", type=parse_watch_duration, default=DEFAULT_WATCH,
                   help="whole seconds, minutes or hours (90s, 30m, 2h); bare numbers are seconds; "
                        "default 2h, values above 8h are clamped; 0 checks once; session waits until "
                        "reply, cancellation, archive or folder removal (use a client-managed background task)")
    s.add_argument("--full", action="store_true", help="print complete reply text and options (still masked)")
    s.set_defaults(func=cmd_watch)

    s = sub.add_parser("codex-watch", help="start/status/stop an App Server reply watcher")
    s.add_argument("action", choices=("start", "status", "stop"))
    s.add_argument("--id", required=True)
    s.add_argument("--thread", default=os.environ.get("CODEX_THREAD_ID"),
                   help="Codex session UUID (default CODEX_THREAD_ID)")
    s.add_argument("--max", type=parse_watch_duration, default=DEFAULT_WATCH,
                   help="default 2h, cap 8h; session waits until reply, cancellation or client disconnect; "
                        "timeout never sends a model message")
    s.add_argument("--socket", help="local Codex App Server control socket (default: CODEX_HOME/app-server-control/app-server-control.sock)")
    s.set_defaults(func=cmd_codex_watch)

    s = sub.add_parser("t3-watch", help="start/status/stop a T3 webhook reply watcher")
    s.add_argument("action", choices=("start", "status", "stop"))
    s.add_argument("--id", required=True)
    s.add_argument("--thread", required=True, help="T3 conversation UUID, not CODEX_THREAD_ID")
    s.add_argument("--webhook-file", help="private JSON binding with url and threadId; required for start")
    s.add_argument("--max", type=parse_watch_duration, default=DEFAULT_WATCH,
                   help="default 2h, cap 8h; session waits until reply, stop or dashboard archive")
    s.set_defaults(func=cmd_t3_watch)

    s = sub.add_parser("cleanup-seen", help="preview stale seen replies; --apply acks them needs-clarification")
    s.add_argument("--id", required=True)
    s.add_argument("--apply", action="store_true", help="append acknowledgements for currently eligible replies")
    s.set_defaults(func=cmd_cleanup_seen)

    s = sub.add_parser("ack", help="acknowledge a reply")
    s.add_argument("--id", required=True)
    s.add_argument("rid")
    s.add_argument("state", choices=state.ACK_STATES)
    s.add_argument("note")
    s.add_argument("--record", help="where the decision is recorded")
    s.set_defaults(func=cmd_ack)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (CliError, registry.RegistryError, ValueError, OSError) as e:
        print(f"agent-dashboard: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("agent-dashboard: interrupted", file=sys.stderr)
        return 1
