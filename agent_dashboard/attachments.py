"""Bounded file attachments belonging to an explicitly retained reply."""

import base64
import binascii
import fcntl
import hashlib
import os
import re
import unicodedata
import uuid

from .artifacts import _content, _directory, _read, _write

MAX_IMAGES = 5
MAX_IMAGE = 10 * 1024 * 1024
MAX_TOTAL = 20 * 1024 * 1024
RID_RE = re.compile(r"r-[0-9]+")
DIGEST_RE = re.compile(r"[0-9a-f]{64}")
ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,39}/[a-z0-9][a-z0-9._-]{0,39}")


def _match(pattern, value, label):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"invalid {label}")


def _name(name):
    if (not isinstance(name, str) or not 1 <= len(name) <= 120
            or name in (".", "..") or "/" in name or "\\" in name
            or any(unicodedata.category(c).startswith("C") for c in name)):
        raise ValueError("attachment name must be a safe filename of at most 120 characters")
    extension = os.path.splitext(name)[1].lower()
    return {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(
        extension, "application/octet-stream")


def _extension(content_type):
    return {"image/png": ".png", "image/jpeg": ".jpg"}.get(content_type, ".bin")


def _validate_content(data, content_type):
    # Other formats are opaque downloads, never interpreted by the server/browser.
    if content_type != "application/octet-stream":
        _content(data, content_type)


def validate_metadata(items):
    """Validate persisted references without trusting any filesystem paths."""
    if not isinstance(items, list) or len(items) > MAX_IMAGES:
        raise ValueError("attachments must be a list of at most 5 files")
    total = 0
    files = {}
    for item in items:
        if not isinstance(item, dict) or set(item) != {"name", "filename", "sha256", "size", "contentType"}:
            raise ValueError("invalid attachment metadata")
        content_type = _name(item["name"])
        _match(DIGEST_RE, item["sha256"], "attachment digest")
        extension = _extension(content_type)
        if (item["filename"] != item["sha256"] + extension
                or item["contentType"] != content_type
                or type(item["size"]) is not int or not 0 < item["size"] <= MAX_IMAGE):
            raise ValueError("invalid attachment filename, size or content type")
        total += item["size"]
        if item["filename"] in files and files[item["filename"]] != item["size"]:
            raise ValueError("conflicting attachment metadata")
        files[item["filename"]] = item["size"]
    if total > MAX_TOTAL:
        raise ValueError("attachments exceed 20 MiB total")
    return [dict(item) for item in items]


def decode(value):
    """Validate the complete request before callers write any bytes."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_IMAGES:
        raise ValueError("attachments must be a list of at most 5 files")
    decoded = []
    total = 0
    for item in value:
        if not isinstance(item, dict) or set(item) != {"name", "data"}:
            raise ValueError("attachment requires name and base64 data")
        content_type = _name(item["name"])
        encoded = item["data"]
        if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_IMAGE + 2) // 3):
            raise ValueError("attachment exceeds 10 MiB or has invalid base64 data")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("attachment has invalid base64 data") from None
        if not data or len(data) > MAX_IMAGE:
            raise ValueError("attachment exceeds 10 MiB or is empty")
        total += len(data)
        if total > MAX_TOTAL:
            raise ValueError("attachments exceed 20 MiB total")
        _validate_content(data, content_type)
        digest = hashlib.sha256(data).hexdigest()
        metadata = {"name": item["name"], "filename": digest + _extension(content_type),
                    "sha256": digest, "size": len(data), "contentType": content_type}
        decoded.append((metadata, data))
    return decoded


def _verify(data, item):
    if len(data) != item["size"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
        raise ValueError("attachment digest or size mismatch")
    _validate_content(data, item["contentType"])


def write(folder, rid, decoded):
    """Publish a new reply directory; never overwrite an existing reply."""
    _match(RID_RE, rid, "reply id")
    metadata = validate_metadata([item for item, _ in decoded])
    for item, data in decoded:
        _verify(data, item)
    if not decoded:
        return []
    with _directory(folder, ("attachments",), create=True) as parent:
        fcntl.flock(parent, fcntl.LOCK_EX)
        try:
            os.stat(rid, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise ValueError("attachment reply directory already exists")
        temporary = ".tmp-" + uuid.uuid4().hex
        os.mkdir(temporary, 0o700, dir_fd=parent)
        with _directory(folder, ("attachments", temporary)) as fd:
            published = False
            directory_name = temporary
            written = set()
            try:
                for item, data in decoded:
                    filename = item["filename"]
                    if filename not in written:
                        # Include partial writes in failure cleanup.
                        written.add(filename)
                        _write(fd, filename, data)
                os.fsync(fd)
                os.rename(temporary, rid, src_dir_fd=parent, dst_dir_fd=parent)
                directory_name = rid
                os.fsync(parent)
                published = True
            finally:
                if not published:
                    for filename in written:
                        try:
                            os.unlink(filename, dir_fd=fd)
                        except FileNotFoundError:
                            pass
                    os.rmdir(directory_name, dir_fd=parent)
    return metadata


def remove(folder, rid, metadata):
    """Remove verified owned files if appending their reply to the log fails."""
    _match(RID_RE, rid, "reply id")
    metadata = validate_metadata(metadata)
    if not metadata:
        return
    with _directory(folder, ("attachments",)) as parent:
        fcntl.flock(parent, fcntl.LOCK_EX)
        with _directory(folder, ("attachments", rid)) as fd:
            files = {item["filename"]: item for item in metadata}
            # Check every file before removing any; never follow replaced links.
            for filename, item in files.items():
                _verify(_read(fd, filename, item["size"]), item)
            for filename in files:
                os.unlink(filename, dir_fd=fd)
        os.rmdir(rid, dir_fd=parent)
        os.fsync(parent)


def read(folder, rid, filename, metadata):
    """Read only a listed reply attachment and verify its bounded contents."""
    _match(RID_RE, rid, "reply id")
    metadata = validate_metadata(metadata)
    matches = [item for item in metadata if item["filename"] == filename]
    if not matches:
        raise ValueError("file is not attached to this reply")
    item = matches[0]
    with _directory(folder, ("attachments", rid)) as fd:
        data = _read(fd, filename, item["size"])
    _verify(data, item)
    return data, item["contentType"]


def local_refs(folder, dashboard_id, reply):
    """Return validated local paths and same-origin URLs for CLI consumers."""
    _match(ID_RE, dashboard_id, "dashboard id")
    if not isinstance(reply, dict):
        raise ValueError("invalid reply")
    _match(RID_RE, reply.get("rid"), "reply id")
    items = validate_metadata(reply.get("attachments", []))
    rid = reply["rid"]
    return [dict(item, path=os.path.join(os.path.abspath(folder), "attachments", rid, item["filename"]),
                 url=f"/d/{dashboard_id}/attachments/{rid}/{item['filename']}") for item in items]
