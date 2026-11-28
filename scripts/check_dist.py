#!/usr/bin/env python3
"""Check wheel and sdist contents and both installed runtimes. Requires uv.

Run from a source checkout: python scripts/check_dist.py WHEEL SDIST.
All installs and tests run in fresh temporary directories outside the checkout.
Source regression fixtures and source-only/opt-in tests never enter the test bundle.
The bundle holds the committed test modules, two tests/fixtures files and the
committed docs files those tests read (DOC_FIXTURES), all copied from git HEAD.
"""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

REPO = Path(__file__).resolve().parents[1]
FORBIDDEN = {".dashboard", ".agent-mail", ".serena", "reference", "__pycache__"}
EXCLUDED_TESTS = {"test_fixture.py", "test_release.py", "test_client_wake.py", "test_snapshot.py"}
# Bundled tests read these relative to the repository root.
DOC_FIXTURES = ("docs/examples/project-info.json", "docs/multiuser.md", "docs/project-info.md")
SKILL = "agent_dashboard/skill/SKILL.md"


def run(command, cwd, env):
    print("+", " ".join(map(str, command)), flush=True)
    subprocess.run(list(map(str, command)), cwd=cwd, env=env, check=True, timeout=300)


def contents(path, required, sdist=False):
    if sdist:
        with tarfile.open(path) as archive:
            members = archive.getmembers()
        names = [m.name for m in members]
        if any(m.issym() or m.islnk() or not (m.isfile() or m.isdir()) for m in members):
            raise ValueError(f"{path.name}: unexpected archive member type")
    else:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
    if len(names) != len(set(names)):
        raise ValueError(f"{path.name}: duplicate archive paths")
    for name in names:
        parts = PurePosixPath(name).parts
        if (name.startswith("/") or ".." in parts or "\\" in name
                or any(p in FORBIDDEN or p.startswith(".agent-mail") for p in parts)):
            raise ValueError(f"{path.name}: forbidden archive path {name!r}")
    if sdist:
        roots = {PurePosixPath(n).parts[0] for n in names}
        if len(roots) != 1:
            raise ValueError("sdist must have one top-level directory")
        present = {"/".join(PurePosixPath(n).parts[1:]) for n in names}
    else:
        present = set(names)
    missing = required - present
    if missing:
        raise ValueError(f"{path.name}: missing packaged files: {sorted(missing)}")
    print(f"PASS contents: {path.name} ({len(names)} entries)", flush=True)


PROBE = r'''
import hashlib, http.client, importlib.metadata, json, os
from importlib import resources
from pathlib import Path
import sys, threading
import agent_dashboard
from agent_dashboard import config, registry, server
expected = json.loads(Path(sys.argv[1]).read_text())
assert Path(agent_dashboard.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert importlib.metadata.version("agent-dashboard") == agent_dashboard.__version__
import websockets.sync.client
entrypoints = {e.name: e.value for e in importlib.metadata.distribution("agent-dashboard").entry_points}
assert entrypoints["agent-dashboard"] == "agent_dashboard.cli:main"
assert entrypoints["dashboard-share"] == "agent_dashboard.share:main"
for name, digest in expected.items():
    actual = resources.files("agent_dashboard").joinpath(*name.split("/")[1:]).read_bytes()
    assert hashlib.sha256(actual).hexdigest() == digest, name
srv = server.make_server("127.0.0.1", 0, registry.default_root(), config.load())
thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": .05})
thread.start()
try:
    for name in server.STATIC:
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
        conn.request("GET", "/static/" + name)
        response = conn.getresponse()
        assert response.status == 200, name
        assert hashlib.sha256(response.read()).hexdigest() == expected["agent_dashboard/web/" + name], name
        conn.close()
finally:
    srv.shutdown(); thread.join(); srv.server_close()
print("PASS installed imports, entry points, resource bytes and HTTP assets", flush=True)
'''


def installed_runtime(wheel, folder, expected, env, uv):
    folder.mkdir()
    venv = folder / "venv"
    run([uv, "venv", "--python", sys.executable, venv], folder, env)
    python = venv / "bin" / "python"
    cli = venv / "bin" / "agent-dashboard"
    run([uv, "pip", "install", "--python", python, wheel], folder, env)
    runtime_env = dict(env, XDG_STATE_HOME=str(folder / "state"),
                       XDG_CONFIG_HOME=str(folder / "config"),
                       AGENT_DASHBOARD_INSTALLED_CLI=str(cli))
    manifest = folder / "expected.json"
    manifest.write_text(json.dumps(expected))
    run([python, "-c", PROBE, manifest], folder, runtime_env)
    run([cli, "--help"], folder, runtime_env)
    share_help = subprocess.run([venv / "bin" / "dashboard-share", "--help"],
                                cwd=folder, env=runtime_env, capture_output=True,
                                text=True, timeout=10)
    if sys.platform == "linux":
        share_help.check_returncode()
    elif share_help.returncode != 2 or "Linux" not in share_help.stderr:
        raise ValueError("dashboard-share must explain its Linux-only support")
    exported = subprocess.run([cli, "skill", "export"], cwd=folder, env=runtime_env,
                              capture_output=True, check=True, timeout=10).stdout
    if hashlib.sha256(exported).hexdigest() != expected[SKILL]:
        raise ValueError("installed skill export differs from committed source")
    tests = folder / "tests"
    tests.mkdir()
    tracked = subprocess.check_output(["git", "ls-tree", "-r", "-z", "--name-only", "HEAD", "--", "tests"], cwd=REPO)
    modules = sorted(Path(p.decode()) for p in tracked.split(b"\0") if p
                     and Path(p.decode()).parent == Path("tests")
                     and Path(p.decode()).name.startswith("test_") and p.endswith(b".py")
                     and Path(p.decode()).name not in EXCLUDED_TESTS)
    def copy_committed(source, destination):
        destination.write_bytes(subprocess.check_output(["git", "show", f"HEAD:{source}"], cwd=REPO))
    copy_committed("tests/__init__.py", tests / "__init__.py")
    for source in modules:
        copy_committed(source, tests / source.name)
    (tests / "fixtures").mkdir()
    for name in ("nix-lock-update.txt", "systemd-status.txt"):
        copy_committed("tests/fixtures/" + name, tests / "fixtures" / name)
    for name in DOC_FIXTURES:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        copy_committed(name, folder / name)
    print(f"Installed-runtime coverage: {len(modules)} test modules; excluded: "
          + ", ".join(sorted(EXCLUDED_TESTS)) + "; docs fixtures: " + ", ".join(DOC_FIXTURES)
          + ". This is a reduced suite.", flush=True)
    run([python, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-v"], folder, runtime_env)
    print(f"PASS installed-runtime gates: {wheel.name}", flush=True)


def main():
    if len(sys.argv) != 3:
        raise ValueError("usage: python scripts/check_dist.py WHEEL SDIST")
    wheel, sdist = (Path(p).resolve(strict=True) for p in sys.argv[1:])
    uv = shutil.which("uv")
    if not uv:
        raise ValueError("uv is required to create isolated environments and rebuild the sdist")
    tracked = subprocess.check_output(["git", "ls-tree", "-r", "-z", "--name-only", "HEAD", "--",
                                       "agent_dashboard/web"], cwd=REPO)
    required = {p.decode() for p in tracked.split(b"\0") if p} | {SKILL}
    if len(required) < 2:
        raise ValueError("no tracked web resources found; run from a Git source checkout")
    contents(wheel, required)
    contents(sdist, required, sdist=True)
    expected = {name: hashlib.sha256(subprocess.check_output(["git", "show", f"HEAD:{name}"], cwd=REPO)).hexdigest()
                for name in required}
    env = dict(os.environ)
    for name in ("PYTHONPATH", "PYTHONHOME", "PYTHONOPTIMIZE", "VIRTUAL_ENV", "AGENT_DASHBOARD_CLIENT_TESTS",
                 "AGENT_DASHBOARD_UPGRADE_WHEEL"):
        env.pop(name, None)
    with tempfile.TemporaryDirectory(prefix="dashboard-dist-") as temp:
        root = Path(temp).resolve()
        if root.is_relative_to(REPO):
            raise ValueError("temporary directory must be outside the source checkout")
        installed_runtime(wheel, root / "wheel", expected, env, uv)
        output = root / "rebuilt"
        run([uv, "build", "--wheel", "--out-dir", output, sdist], root, env)
        rebuilt, = output.glob("*.whl")
        contents(rebuilt, required)
        installed_runtime(rebuilt, root / "sdist-wheel", expected, env, uv)
    print("PASS wheel + sdist-rebuilt wheel: all distribution gates", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"check_dist: {error}", file=sys.stderr)
        sys.exit(1)
