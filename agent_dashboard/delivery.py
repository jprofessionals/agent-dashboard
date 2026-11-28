"""Local watcher availability, separate from inbox checks and acknowledgements."""

import contextlib
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
import uuid

from . import __version__, redaction, registry, store

STALE_SECONDS = 30
ACTIVE = ("starting", "listening", "delivering")
RPC_TIMEOUT = 10


class BridgeError(Exception):
    """Delivery failure shared by transports and detached module entry points."""



def worker_version_reason(record, *, reader="installed CLI"):
    version = record.get("workerVersion")
    if version == __version__:
        return ""
    return (f"Worker version {version or 'unknown'} differs from {reader} {__version__}; "
            "restart the service or stop and re-arm the watcher")


def path(dash_id, root=None):
    registry.parse_id(dash_id)
    key = hashlib.sha256(dash_id.encode()).hexdigest()
    return os.path.join(os.path.dirname(root or registry.default_root()), "delivery", key + ".json")


def read(entry, root=None):
    try:
        with open(path(entry["id"], root), encoding="utf-8") as f:
            record = json.loads(f.read(8192))
        if record["folder"] != entry["dir"]:
            return None
        if record["state"] in ACTIVE:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(record["checkedAt"])).total_seconds()
            expired = record.get("expiresAt") and datetime.now(timezone.utc) >= datetime.fromisoformat(record["expiresAt"])
            if expired:
                record.update(state="expired", reason="The reply watcher reached its time limit. Resume the agent in chat.")
            elif age > STALE_SECONDS or not alive(record["pid"]):
                record.update(state="unavailable", reason="The reply watcher stopped responding. Resume the agent in chat.")
        if reason := worker_version_reason(record, reader="service"):
            record.update(workerState=record["state"], workerReason=record.get("reason", ""),
                          state="unavailable", reason=reason)
        return record
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError):
        return {"state": "unavailable", "reason": "Reply delivery status could not be read. Resume the agent in chat."}


def alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class Watcher:
    def __init__(self, entry, client, seconds):
        self.path = path(entry["id"])
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        now = datetime.now(timezone.utc)
        self.record = {"id": entry["id"], "folder": entry["dir"], "client": client,
                       "workerVersion": __version__,
                       "instance": str(uuid.uuid4()), "pid": os.getpid(),
                       "startedAt": now.isoformat(), "checkedAt": now.isoformat(),
                       "expiresAt": (now + timedelta(seconds=seconds)).isoformat() if seconds is not None else None,
                       "state": "starting", "reason": ""}
        self.update("starting", first=True)

    def update(self, state="listening", reason="", first=False):
        # Only this small receipt is locked; status, ack and HTTP writes remain free.
        # A replaced watcher must not overwrite the newer watcher's result.
        with open(self.path + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not first:
                try:
                    with open(self.path, encoding="utf-8") as f:
                        if json.load(f).get("instance") != self.record["instance"]:
                            return
                except FileNotFoundError:
                    return
            self.record.update(state=state, reason=redaction.mask(reason)[:1500], checkedAt=store.now_iso())
            store.write_atomic(self.path, json.dumps(self.record).encode())

    def failed(self, error):
        # Preserve the original operational error if even the receipt cannot be saved.
        with contextlib.suppress(OSError, ValueError):
            self.update("unavailable", str(error) or "Reply watcher interrupted. Resume the agent in chat.")
