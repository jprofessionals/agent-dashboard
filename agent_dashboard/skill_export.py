"""Export the bundled dashboard instructions without replacing existing files."""

from importlib import resources
import os
from pathlib import Path
import sys
import tempfile


def bundled():
    return resources.files("agent_dashboard").joinpath("skill", "SKILL.md").read_bytes()


def export(output=None):
    data = bundled()
    if output is None:
        sys.stdout.buffer.write(data)
        return
    path = Path(output)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".dashboard-skill-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            if path.read_bytes() != data:
                raise ValueError(f"{path}: existing file differs; refusing to overwrite") from None
    finally:
        os.unlink(temporary)
