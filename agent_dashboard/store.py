"""One dashboard's files: status.json, replies.jsonl and acks.jsonl."""

import json
import os
import tempfile
import contextlib
import fcntl
import functools
import threading
from datetime import datetime, timezone

STATUS = "status.json"
REPLIES = "replies.jsonl"
ACKS = "acks.jsonl"
INBOX = "inbox.json"
MAX_STATUS = 1024 * 1024
_held = threading.local()


@contextlib.contextmanager
def folder_lock(folder):
    """Serialize HTTP, CLI and watcher mutations, including nested store calls."""
    path = os.path.realpath(folder)
    held = getattr(_held, "paths", None)
    if held is None:
        held = _held.paths = set()
    if path in held:
        yield
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        held.add(path)
        try:
            yield
        finally:
            held.remove(path)
    finally:
        os.close(fd)


def writable(func):
    @functools.wraps(func)
    def guarded(folder, *args, **kwargs):
        from . import discussions
        with folder_lock(folder):
            discussions.require_active(folder)
            return func(folder, *args, **kwargs)
    return guarded


class CorruptLog(ValueError):
    """A JSONL log has a line that is not a JSON object. Such lines are never skipped."""


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_jsonl(path):
    try:
        with open(path, "rb") as f:
            lines = f.readlines()
    except FileNotFoundError:
        return []
    items = []
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line.decode("utf-8"))
        except ValueError:
            raise CorruptLog(f"{os.path.basename(path)} line {n}: not JSON") from None
        if not isinstance(item, dict):
            raise CorruptLog(f"{os.path.basename(path)} line {n}: not an object")
        items.append(item)
    return items


def append_jsonl(path, item):
    line = (json.dumps(item, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        if os.write(fd, line) != len(line):
            raise OSError("short write")
        os.fsync(fd)
    finally:
        os.close(fd)


def write_atomic(path, data):
    """Replace path with data: temp file, fsync, rename, fsync the folder."""
    folder = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    dfd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def read_status(folder):
    """The parsed status document. FileNotFoundError when absent, ValueError when unusable."""
    with open(os.path.join(folder, STATUS), "rb") as f:
        data = f.read(MAX_STATUS + 1)
    if len(data) > MAX_STATUS:
        raise ValueError(f"{STATUS} is over {MAX_STATUS} bytes")
    try:
        doc = json.loads(data)
    except (ValueError, RecursionError) as e:
        raise ValueError(f"{STATUS} is not valid JSON: {e}") from None
    if not isinstance(doc, dict):
        raise ValueError(f"{STATUS} is not a JSON object")
    return doc


def check_status_size(doc):
    """Return doc as status.json bytes. ValueError when the result would be over
    MAX_STATUS: indenting can push a compact input past it, and read_status would
    then reject the file the server has to serve."""
    data = json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8")
    if len(data) > MAX_STATUS:
        raise ValueError(f"{STATUS} would be {len(data)} bytes once written, over {MAX_STATUS}")
    return data


@writable
def write_status(folder, doc):
    """Pretty-print and replace status.json; ValueError, before writing, when too big."""
    from . import discussions
    data = check_status_size(doc)
    discussions.prepare_publish(folder, doc)
    write_atomic(os.path.join(folder, STATUS), data)


def read_replies(folder):
    return read_jsonl(os.path.join(folder, REPLIES))


def read_acks(folder):
    return read_jsonl(os.path.join(folder, ACKS))


@writable
def append_reply(folder, item):
    append_jsonl(os.path.join(folder, REPLIES), item)


@writable
def append_ack(folder, item):
    append_jsonl(os.path.join(folder, ACKS), item)


def checked_inbox(folder, via):
    """Record a successful CLI check, not acknowledgement or session liveness."""
    from . import discussions
    with folder_lock(folder):
        if not discussions.lifecycle(folder):
            write_atomic(os.path.join(folder, INBOX), json.dumps({"checkedAt": now_iso(), "via": via}).encode())


def read_inbox(folder):
    from .state import parse_time

    try:
        with open(os.path.join(folder, INBOX), "rb") as f:
            doc = json.loads(f.read(4096))
    except FileNotFoundError:
        return None
    except RecursionError:
        raise ValueError("invalid inbox check record") from None
    if (not isinstance(doc, dict) or parse_time(doc.get("checkedAt")) is None
            or doc.get("via") not in ("pending", "wait", "watch")):
        raise ValueError("invalid inbox check record")
    return {"checkedAt": doc["checkedAt"], "via": doc["via"]}
