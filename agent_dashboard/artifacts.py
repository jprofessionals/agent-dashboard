"""Immutable, explicitly published Markdown and image bundles.

Callers supply a registered dashboard folder; this module never discovers or
serves arbitrary folder contents. Directory-relative descriptors keep symlink
replacement from redirecting reads and writes outside that folder.
"""

import contextlib
import fcntl
import hashlib
import json
import os
import re
import stat
import uuid
from . import store

NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,39}")
REV_RE = re.compile(r"[0-9a-f]{64}")
FILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
BACK_RE = re.compile(
    r"/d/[a-z0-9][a-z0-9._-]{0,39}/[a-z0-9][a-z0-9._-]{0,39}/"
    r"(?:#card-[A-Za-z0-9._-]{1,40})?"
)
MAX_DOCUMENT = 512 * 1024
MAX_IMAGE = 10 * 1024 * 1024
MAX_TOTAL = 30 * 1024 * 1024
MAX_IMAGES = 12
MAX_MANIFEST = 64 * 1024
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _match(pattern, value, label):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"invalid {label}")


def _text(value, label):
    if not isinstance(value, str) or len(value) > 200:
        raise ValueError(f"{label} must be text of at most 200 characters")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError(f"invalid Unicode in {label}") from None


def _metadata(title, status, back_to):
    _text(title, "title")
    if not title or title != title.strip():
        raise ValueError("title must be nonempty and trimmed")
    _text(status, "status")
    if back_to != "":
        _match(BACK_RE, back_to, "backTo")


@contextlib.contextmanager
def _directory(folder, parts=(), create=False):
    """Open each component without following symlinks, including folder itself."""
    path = os.path.abspath(os.fspath(folder))
    fd = os.open(os.path.sep, _DIR_FLAGS)
    try:
        for part in path.split(os.path.sep)[1:]:
            if not part:
                continue
            child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        for part in parts:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _read(fd, filename, limit):
    opened = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                     dir_fd=fd)
    with os.fdopen(opened, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("artifact input must be a regular file")
        if info.st_size > limit:
            raise ValueError("artifact file exceeds size limit")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("artifact file exceeds size limit")
    return data


def _kind(filename, document=False):
    _match(FILE_RE, filename, "filename")
    extension = os.path.splitext(filename)[1]
    if document and extension == ".md":
        return "text/markdown; charset=utf-8", MAX_DOCUMENT
    if not document and extension in (".png", ".jpg", ".jpeg"):
        return ("image/png" if extension == ".png" else "image/jpeg"), MAX_IMAGE
    raise ValueError("document must be Markdown and images must be PNG or JPEG")


def _content(data, content_type):
    if content_type.startswith("text/markdown"):
        try:
            data.decode("utf-8")
        except UnicodeError:
            raise ValueError("Markdown must be UTF-8") from None
    elif content_type == "image/png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("invalid PNG signature")
    elif not data.startswith(b"\xff\xd8\xff"):
        raise ValueError("invalid JPEG signature")


def _canonical(manifest):
    return json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _source(folder, source, document):
    source = os.fspath(source)
    if not isinstance(source, str) or ".." in source.split(os.path.sep):
        raise ValueError("source must stay within dashboard folder; use a source path relative to that folder")
    folder = os.path.abspath(os.fspath(folder))
    source = os.path.abspath(source if os.path.isabs(source) else os.path.join(folder, source))
    if os.path.commonpath((folder, source)) != folder:
        raise ValueError(f"source must stay within dashboard folder {folder}; "
                         "use a source path relative to that folder")
    parts = os.path.relpath(source, folder).split(os.path.sep)
    filename = parts[-1]
    content_type, limit = _kind(filename, document)
    with _directory(folder, parts[:-1]) as fd:
        data = _read(fd, filename, limit)
    _content(data, content_type)
    return filename, data, {"sha256": _digest(data), "size": len(data),
                            "contentType": content_type}


def _validate(manifest, name, revision):
    keys = {"schema", "name", "title", "status", "backTo", "document", "images", "files", "revision"}
    if not isinstance(manifest, dict) or set(manifest) != keys:
        raise ValueError("invalid artifact manifest")
    if type(manifest["schema"]) is not int or manifest["schema"] != 1:
        raise ValueError("unsupported artifact schema")
    if manifest["name"] != name or manifest["revision"] != revision:
        raise ValueError("artifact identity mismatch")
    _metadata(manifest["title"], manifest["status"], manifest["backTo"])
    images, files, document = manifest["images"], manifest["files"], manifest["document"]
    if not isinstance(images, list) or len(images) > MAX_IMAGES or not isinstance(files, dict):
        raise ValueError("invalid artifact file list")
    _kind(document, True)
    for filename in images:
        _kind(filename)
    names = [document] + images
    if len(set(names)) != len(names) or set(files) != set(names):
        raise ValueError("artifact file membership mismatch")
    total = 0
    for filename in names:
        content_type, limit = _kind(filename, filename == document)
        entry = files[filename]
        if not isinstance(entry, dict) or set(entry) != {"sha256", "size", "contentType"}:
            raise ValueError("invalid artifact file metadata")
        _match(REV_RE, entry["sha256"], "file digest")
        if (type(entry["size"]) is not int or not 0 <= entry["size"] <= limit
                or entry["contentType"] != content_type):
            raise ValueError("invalid artifact file size or content type")
        total += entry["size"]
    if total > MAX_TOTAL:
        raise ValueError("artifact exceeds total size limit")
    unsigned = {key: value for key, value in manifest.items() if key != "revision"}
    if _digest(_canonical(unsigned)) != revision:
        raise ValueError("artifact manifest digest mismatch")
    return manifest


def _manifest(fd, name, revision):
    try:
        manifest = json.loads(_read(fd, "manifest.json", MAX_MANIFEST))
    except (UnicodeError, RecursionError) as error:
        raise ValueError("invalid artifact manifest") from error
    return _validate(manifest, name, revision)


def _file(fd, manifest, filename):
    _match(FILE_RE, filename, "filename")
    if filename not in manifest["files"]:
        raise ValueError("file is not published in this artifact")
    entry = manifest["files"][filename]
    files_fd = os.open("files", _DIR_FLAGS, dir_fd=fd)
    try:
        data = _read(files_fd, filename, entry["size"])
    finally:
        os.close(files_fd)
    if len(data) != entry["size"] or _digest(data) != entry["sha256"]:
        raise ValueError("artifact file digest or size mismatch")
    _content(data, entry["contentType"])
    return data, entry["contentType"]


def read_manifest(folder, name, revision):
    _match(NAME_RE, name, "artifact name")
    _match(REV_RE, revision, "artifact revision")
    with _directory(folder, ("artifacts", name, revision)) as fd:
        return _manifest(fd, name, revision)


def read_file(folder, name, revision, filename):
    _match(NAME_RE, name, "artifact name")
    _match(REV_RE, revision, "artifact revision")
    with _directory(folder, ("artifacts", name, revision)) as fd:
        return _file(fd, _manifest(fd, name, revision), filename)


def _write(fd, filename, data):
    opened = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=fd)
    with os.fdopen(opened, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


@store.writable
def publish(folder, name, title, document, images=(), status="", back_to=""):
    _match(NAME_RE, name, "artifact name")
    _metadata(title, status, back_to)
    sources = [_source(folder, document, True)]
    for index, image in enumerate(images):
        if index >= MAX_IMAGES:
            raise ValueError("too many artifact images")
        sources.append(_source(folder, image, False))
        if sum(len(item[1]) for item in sources) > MAX_TOTAL:
            raise ValueError("artifact exceeds total size limit")
    if len({item[0] for item in sources}) != len(sources):
        raise ValueError("duplicate artifact filename")
    if sum(len(item[1]) for item in sources) > MAX_TOTAL:
        raise ValueError("artifact exceeds total size limit")
    manifest = {"schema": 1, "name": name, "title": title, "status": status,
                "backTo": back_to, "document": sources[0][0],
                "images": [item[0] for item in sources[1:]],
                "files": {item[0]: item[2] for item in sources}}
    revision = _digest(_canonical(manifest))
    manifest["revision"] = revision
    with _directory(folder, ("artifacts", name), create=True) as parent:
        # Serializes publishers without adding a persistent lock file.
        fcntl.flock(parent, fcntl.LOCK_EX)
        try:
            os.stat(revision, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            existing = os.open(revision, _DIR_FLAGS, dir_fd=parent)
            try:
                stored = _manifest(existing, name, revision)
                for filename in stored["files"]:
                    _file(existing, stored, filename)
            finally:
                os.close(existing)
            return stored
        temporary = ".tmp-" + uuid.uuid4().hex
        os.mkdir(temporary, 0o700, dir_fd=parent)
        temporary_fd = os.open(temporary, _DIR_FLAGS, dir_fd=parent)
        files_fd = None
        published = False
        try:
            os.mkdir("files", 0o700, dir_fd=temporary_fd)
            files_fd = os.open("files", _DIR_FLAGS, dir_fd=temporary_fd)
            for filename, data, _ in sources:
                _write(files_fd, filename, data)
            os.fsync(files_fd)
            _write(temporary_fd, "manifest.json", _canonical(manifest))
            os.fsync(temporary_fd)
            os.rename(temporary, revision, src_dir_fd=parent, dst_dir_fd=parent)
            published = True
            os.fsync(parent)
        finally:
            # Cleanup uses only the descriptors and explicit filenames we own.
            if files_fd is not None:
                if not published:
                    for filename, _, _ in sources:
                        try:
                            os.unlink(filename, dir_fd=files_fd)
                        except FileNotFoundError:
                            pass
                os.close(files_fd)
            os.close(temporary_fd)
            try:
                cleanup = os.open(temporary, _DIR_FLAGS, dir_fd=parent)
            except FileNotFoundError:
                pass
            else:
                try:
                    try:
                        os.unlink("manifest.json", dir_fd=cleanup)
                    except FileNotFoundError:
                        pass
                    try:
                        os.rmdir("files", dir_fd=cleanup)
                    except FileNotFoundError:
                        pass
                finally:
                    os.close(cleanup)
                os.rmdir(temporary, dir_fd=parent)
    return manifest
