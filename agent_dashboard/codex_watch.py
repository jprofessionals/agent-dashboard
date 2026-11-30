"""Detached reply watcher for Codex App Server and explicit T3 webhook bindings.

Only thread/queue/add or a webhook POST can trigger inference. File checks and
metadata RPCs do not. WebSocket framing is handled by websockets.
"""

import contextlib
import fcntl
import hashlib
import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from websockets.exceptions import WebSocketException
from websockets.sync.client import unix_connect

from . import __version__, delivery, discussions, redaction, registry, store
from .delivery import BridgeError, RPC_TIMEOUT

MAX_MESSAGE_BYTES = 16 * 1024 * 1024


class AppServer:
    def __init__(self, socket_path=None):
        if not socket_path:
            home = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
            socket_path = os.path.join(home, "app-server-control", "app-server-control.sock")
        # App Server events can include large tool results. Keep a finite size
        # limit and a small receive queue rather than the 1 MiB default.
        self.context = unix_connect(socket_path, open_timeout=RPC_TIMEOUT, close_timeout=1,
                                    max_size=MAX_MESSAGE_BYTES, max_queue=1)
        self.connection = self.context.__enter__()
        self.sequence = 0

    def call(self, method, params):
        self.sequence += 1
        ident = self.sequence
        self.connection.send(json.dumps({"id": ident, "method": method, "params": params}))
        deadline = time.monotonic() + RPC_TIMEOUT
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise BridgeError(f"App Server timed out during {method}")
            message = json.loads(self.connection.recv(timeout=left))
            if message.get("id") != ident:
                continue
            if "error" in message:
                raise BridgeError(f"App Server {method}: {message['error'].get('message', 'error')}")
            return message["result"]

    def initialize(self):
        self.call("initialize", {"clientInfo": {"name": "agent-dashboard", "version": __version__},
                                 "capabilities": {"experimentalApi": True}})

    def check_thread(self, thread):
        info = self.call("thread/read", {"threadId": thread, "includeTurns": False})["thread"]
        if info.get("ephemeral"):
            raise BridgeError("Codex queued delivery requires a persistent thread")
        if info.get("canAcceptDirectInput") is False:
            raise BridgeError("Codex thread does not accept direct input")
        if info.get("status", {}).get("type") not in ("idle", "active"):
            raise BridgeError("Codex thread is not loaded; resume it before arming a watcher")
        return info

    def close(self):
        self.context.__exit__(None, None, None)


def paths(dash_id, thread, transport="codex"):
    registry.parse_id(dash_id)
    try:
        thread = str(uuid.UUID(thread))
    except (ValueError, TypeError, AttributeError):
        hint = "T3 conversation UUID" if transport == "t3" else "session UUID (or set CODEX_THREAD_ID)"
        raise BridgeError(f"--thread must be the {hint}") from None
    identity = f"{dash_id}\n{thread}"
    if transport != "codex":
        identity = f"{transport}\n{identity}"
    key = hashlib.sha256(identity.encode()).hexdigest()
    folder = os.path.join(os.path.dirname(registry.default_root()), "watchers")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    return os.path.join(folder, key), thread


def read_status(base):
    try:
        with open(base + ".json", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"state": "not-started"}


def save(base, record):
    store.write_atomic(base + ".json", json.dumps(record).encode())


def running(lock):
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    fcntl.flock(lock, fcntl.LOCK_UN)
    return False


def worker_environment():
    # Nix scripts inject site dirs into sys.path, not PYTHONPATH. A bare child
    # otherwise loses this package and its dependencies outside the checkout.
    env = os.environ.copy()
    roots = [os.path.dirname(os.path.dirname(os.path.abspath(__file__)))]
    roots.extend(os.path.abspath(p) for p in sys.path if p)
    env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(roots))
    return env


def cgroup():
    try:
        with open("/proc/self/cgroup", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def scope_available():
    # A user manager owns our cgroup, so it can give the worker a scope of its own.
    return sys.platform == "linux" and bool(shutil.which("systemd-run")) and "/user@" in cgroup()


def startup_result(reader, process, errors):
    deadline = time.monotonic() + RPC_TIMEOUT * 3
    data = b""
    while b"\n" not in data:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([reader], [], [], left)[0]:
            raise BridgeError("Watcher startup timed out")
        chunk = os.read(reader, 65536)
        if not chunk:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                raise BridgeError("Watcher closed its startup channel without a readiness result") from None
            errors.seek(0)
            lines = errors.read(8192).decode("utf-8", "replace").strip().splitlines()
            detail = redaction.mask(lines[-1])[:1000] if lines else f"exit {process.returncode}, no readiness result"
            raise BridgeError(f"Watcher exited before startup: {detail}")
        data += chunk
        if len(data) > 65536:
            raise BridgeError("Watcher returned an oversized startup result")
    try:
        result = json.loads(data)
        if not isinstance(result, dict) or not ("state" in result or "error" in result):
            raise ValueError
    except ValueError:
        raise BridgeError("Watcher returned an invalid startup result") from None
    return result


def command(args):
    from . import cli

    transport = getattr(args, "transport", "codex")
    base, thread = paths(args.id, args.thread, transport)
    with open(base + ".lock", "a") as lock:
        active = running(lock)
    if args.action == "status":
        record = read_status(base)
        if not active and record.get("state") in ("watching", "delivering"):
            record = dict(record, state="interrupted", error="Worker exited without a final result; check pending")
        if record.get("state") != "not-started" and (reason := delivery.worker_version_reason(record)):
            record = dict(record, workerState=record.get("state"), workerError=record.get("error", ""),
                          state="error", error=reason)
        print(json.dumps(dict(record, running=active)))
        return 0
    if args.action == "stop":
        if active:
            with open(base + ".stop", "w"):
                pass
        print("Stop requested." if active else "Not watching.")
        return 0
    entry = cli._entry(args.id)
    discussions.require_active(entry["dir"])
    if active:
        print("Already watching; deadline unchanged.")
        return 0
    # -P: `-m` would otherwise put cwd first on sys.path, so an older checkout
    # in the invocation directory would shadow this installation (#73).
    command = [sys.executable, "-P", "-m", "agent_dashboard.codex_watch", args.id, thread,
               str(args.max) if args.max is not None else "session", args.socket or ""]
    # A new session leaves the caller's process group, not its cgroup. T3 Code
    # stops the scope of the agent session that armed us, which would kill the
    # worker too (#1). `systemd-run --scope` execs in place, so the pid and the
    # startup pipe stay the same.
    if scope_available():
        command[:0] = ["systemd-run", "--user", "--scope", "--collect", "--quiet",
                       f"--unit=agent-dashboard-watch-{os.path.basename(base)[:16]}"]
    elif "/t3code-" in cgroup():
        print("Warning: no systemd user manager to give this watcher its own scope; "
              "it stops when T3 Code stops this agent session.", file=sys.stderr)
    # A startup pipe reports readiness/errors; no model polls the detached worker.
    reader, writer = os.pipe()
    process = None
    errors = tempfile.TemporaryFile()
    try:
        process = subprocess.Popen(command + [str(writer), transport], pass_fds=(writer,), start_new_session=True,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=errors, env=worker_environment())
        os.close(writer)
        writer = None
        result = startup_result(reader, process, errors)
        if "error" in result:
            raise BridgeError(result["error"])
        print(json.dumps(result))
        return 0
    except BaseException as e:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if not isinstance(e, (KeyboardInterrupt, SystemExit)):
            with contextlib.suppress(OSError, ValueError):
                delivery.Watcher(entry, transport, args.max).failed(e)
        raise
    finally:
        os.close(reader)
        if writer is not None:
            os.close(writer)
        errors.close()


def work(dash_id, thread, seconds, socket_path, ready, transport="codex"):
    from . import cli

    base, thread = paths(dash_id, thread, transport)
    record = {"id": dash_id, "thread": thread, "state": "watching", "startedAt": store.now_iso(),
              "maxSeconds": seconds, "pid": os.getpid(), "workerVersion": __version__}
    server = None
    watcher = None
    locked = False
    with open(base + ".lock", "a") as lock:
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                ready({"state": "already-watching"})
                return 0
            locked = True
            entry = cli._entry(dash_id)
            discussions.require_active(entry["dir"])
            watcher = delivery.Watcher(entry, transport, seconds)
            previous = read_status(base)
            unacked = set(cli._view(entry)["wakeReplies"])
            if unacked.intersection(previous.get("rids", [])):
                record["rids"] = previous["rids"]
                raise BridgeError("Previous delivery is still unacknowledged; check pending before re-arming")
            with contextlib.suppress(FileNotFoundError):
                os.unlink(base + ".stop")
            if transport == "t3":
                from .t3_watch import T3Webhook
                server = T3Webhook(socket_path, dash_id)
            else:
                server = AppServer(socket_path)
            server.initialize()
            server.check_thread(thread)
            save(base, record)
            watcher.update()
            ready(record)
            deadline = time.monotonic() + seconds if seconds is not None else None
            while True:
                if os.path.exists(base + ".stop"):
                    record["state"] = "stopped"
                    watcher.update("unavailable", "Reply watcher cancelled. Resume the agent in chat.")
                    return 1
                current = registry.get(registry.default_root(), dash_id)
                if current is None or current["dir"] != entry["dir"] or not os.path.isdir(entry["dir"]):
                    raise BridgeError("Dashboard archived, replaced, or folder missing")
                discussions.require_active(entry["dir"])
                server.check_thread(thread)
                view = cli._view(entry)
                store.checked_inbox(entry["dir"], "watch")
                watcher.update()
                if view["wakeReplies"]:
                    # Persist intent before sending: on an ambiguous disconnect, never
                    # automatically retry a wake-up that might already be queued.
                    record.update(state="delivering", rids=view["wakeReplies"])
                    save(base, record)
                    watcher.update("delivering", "Submitting a reply notification to the agent.")
                    message = (f"Dashboard {dash_id} has unacknowledged operator replies. "
                               f"Run agent-dashboard pending --id {dash_id} --full, handle and ack each "
                               "reply following dashboard skill section 5, then publish status. "
                               "Re-arm one watcher before ending your turn if work or open cards remain. "
                               "First check whether the session is archived; archived sessions are read-only. "
                               "This notification is not an acknowledgement or approval.")
                    with store.folder_lock(entry["dir"]):
                        discussions.require_active(entry["dir"])
                        result = server.call("thread/queue/add", {"threadId": thread,
                                "clientUserMessageId": str(uuid.uuid4()),
                                "input": [{"type": "text", "text": message, "text_elements": []}]})
                    record["state"] = "delivered"
                    record["submissionId"] = result["queuedSubmission"]["id"]
                    watcher.update("delivered", "Reply notification queued; waiting for the agent to handle it.")
                    return 0
                left = deadline - time.monotonic() if deadline is not None else cli.POLL_SECONDS
                if left <= 0:
                    record["state"] = "timed-out"
                    watcher.update("expired", "The reply watcher reached its time limit. Resume the agent in chat.")
                    return 3
                time.sleep(min(cli.POLL_SECONDS, left))
        except (BridgeError, cli.CliError, registry.RegistryError, OSError, ValueError, KeyError,
                ImportError, AttributeError, WebSocketException, KeyboardInterrupt) as e:
            record.update(state="error", error=str(e) or "interrupted")
            if watcher:
                watcher.failed(e)
            ready({"error": record["error"]})
            return 1
        finally:
            try:
                if server:
                    server.close()
            finally:
                if locked:
                    record["finishedAt"] = store.now_iso()
                    save(base, record)


def main():
    import signal

    dash_id, thread, seconds, socket_path, fd, *extra = sys.argv[1:]
    transport = extra[0] if extra else "codex"
    output = os.fdopen(int(fd), "w")

    def ready(message):
        if not output.closed:
            output.write(json.dumps(message) + "\n")
            output.close()

    def interrupted(signum, frame):
        raise KeyboardInterrupt

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, interrupted)
    try:
        return work(dash_id, thread, None if seconds == "session" else int(seconds), socket_path or None, ready,
                    transport)
    finally:
        output.close()


if __name__ == "__main__":
    sys.exit(main())
