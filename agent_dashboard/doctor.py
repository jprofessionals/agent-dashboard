"""Read-only diagnostics for the installed CLI and configured local service."""

import http.client
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

from . import __version__, access, config, redaction, registry, setup_checks


def run(user=None):
    failed = False

    def report(level, message):
        nonlocal failed
        failed |= level == "fail"
        home = os.path.expanduser("~")
        message = re.sub(re.escape(home) + r"(?=/|\s|$|[);,])", "~", redaction.mask(str(message)))
        print(f"[{level}] " + message)

    report("ok", f"Python {platform.python_version()}; agent-dashboard {__version__}; executable {sys.executable}")
    for label, path in (("Config", config.config_path()), ("Registry", registry.default_root())):
        report("ok" if os.path.exists(path) else "warn", f"{label}: {path} ({'exists' if os.path.exists(path) else 'missing'})")
    try:
        cfg = config.load()
    except (ValueError, OSError) as error:
        report("fail", f"Config could not be loaded: {error}")
        return 1
    try:
        found = registry.entries(registry.default_root())[0]
    except OSError as error:
        report("warn", f"Registry could not be read for access warnings: {error}")
        found = []
    for group in access.capped_grants(cfg, found):
        report("warn", access.capped_warning(*group))
    host, port = cfg["server"]["host"], cfg["server"]["port"]
    report("ok", f"Configured URL: http://{host}:{port}/")
    connection = None
    try:
        if host not in ("127.0.0.1", "localhost"):
            raise ValueError("configured service host must be 127.0.0.1 or localhost")
        if not 1 <= port <= 65535:
            raise ValueError("configured service port must be between 1 and 65535")
        connection = http.client.HTTPConnection(host, port, timeout=2)
        headers = {"X-Dashboard-User": user} if user else {}
        connection.request("GET", "/api/capabilities", headers=headers)
        response = connection.getresponse()
        if response.status == 401:
            raise ValueError("HTTP 401; service requires an identity: use doctor --user NAME with your configured dashboard user")
        if response.status == 403:
            raise ValueError("HTTP 403; dashboard user is not recognized by the running service")
        if response.status != 200:
            raise ValueError(f"HTTP {response.status}")
        body = response.read(65537)
        if len(body) > 65536:
            raise ValueError("capabilities response exceeds 64 KiB")
        capabilities = json.loads(body)
        version = capabilities.get("serviceVersion") if isinstance(capabilities, dict) else None
        if not isinstance(version, str) or not version:
            report("fail", "Service version unknown; upgrade and restart the service")
        elif version != __version__:
            report("fail", f"Service version {version} differs from installed {__version__}; restart the service")
        else:
            report("ok", f"Service reachable; version {version} matches installed CLI")
    except (OSError, ValueError, http.client.HTTPException) as error:
        report("fail", f"Configured service unavailable: {error}")
    finally:
        if connection:
            connection.close()

    for client in ("codex", "claude"):
        path = shutil.which(client)
        if not path:
            report("warn", f"{client}: not on PATH")
            continue
        try:
            result = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=5)
            version = result.stdout.strip().splitlines()
            if result.returncode or not version:
                report("warn", f"{client}: {path}; --version failed (exit {result.returncode})")
            else:
                report("ok", f"{client}: {path}; {version[0][:200]}")
        except (OSError, subprocess.SubprocessError, UnicodeError) as error:
            report("warn", f"{client}: {path}; --version unavailable ({type(error).__name__})")

    path = shutil.which("agent-dashboard")
    current = Path(sys.argv[0]).resolve()
    if not path:
        report("warn", "agent-dashboard: not on PATH; automatic replies require this command")
    elif current.name not in ("agent-dashboard", ".agent-dashboard-wrapped"):
        report("warn", f"agent-dashboard on PATH: {path}; invoke that entry point to compare installs")
    else:
        resolved = Path(path).resolve()
        same = resolved == current or (current.name == ".agent-dashboard-wrapped" and resolved.parent == current.parent)
        report("ok" if same else "fail", f"agent-dashboard on PATH: {path}; "
               + ("matches this install" if same else f"differs from this CLI ({current})"))

    codex_home = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
    socket = os.path.join(codex_home, "app-server-control", "app-server-control.sock")
    size = len(os.fsencode(socket))
    report("fail" if size > 103 else "ok" if os.path.exists(socket) else "warn",
           f"Codex socket: {socket} ({'exists' if os.path.exists(socket) else 'missing'}; {size} bytes)"
           + ("; exceeds the portable 103-byte limit" if size > 103 else ""))
    from . import codex_watch

    if codex_watch.scope_available():
        report("ok", "Reply watchers: start in their own systemd user scope")
    elif "/t3code-" in codex_watch.cgroup():
        report("warn", "Reply watchers: no systemd user manager; a watcher started here "
                       "stops when T3 Code stops this agent session")
    else:
        report("ok", "Reply watchers: start as detached processes")
    sharing = sys.platform == "linux" and bool(shutil.which("systemctl") and shutil.which("caddy"))
    report("ok" if sharing else "warn", "Sharing: " + ("available" if sharing else "unavailable (requires Linux, systemctl and Caddy)"))
    _report_setup(report)
    return int(failed)


def _report_setup(report):
    """Advisory only: these lines are never `fail`, so they cannot change the exit status."""
    top = setup_checks.toplevel(".")
    check = setup_checks.check_data(top, ".dashboard") if top else None
    if check is None:
        report("ok", "Git ignore check skipped: no Git repository here, or Git could not answer")
    else:
        concerns = setup_checks.data_concerns(check)
        for concern in concerns:
            report("warn", f"Git: {concern}")
        if not concerns:
            report("ok", f"Git: dashboard data in {check.folder} is ignored and none is tracked")

    copies = setup_checks.skill_copies(top)
    report("ok", "Skill copies: examined only " + ", ".join(copy.path for copy in copies)
           + (". Project locations were not examined: no repository here" if not top else "")
           + ". This checks files, not whether agents load or use them: a matching file does not prove "
             "a client loaded it, and a missing file does not prove that no plugin or managed installation "
             "provides the skill. To ask agents to use the dashboard, see Use it in the README.")
    for copy in copies:
        label = f"Skill for {copy.client}, {copy.scope}: {copy.path}"
        if copy.state == "matches":
            report("ok", f"{label} matches this version")
        elif copy.state == "differs":
            report("warn", f"{label} differs from this version and may be customized. Compare it with the "
                           "output of agent-dashboard skill export before deciding; nothing replaces it for you.")
        elif copy.state == "unreadable":
            report("warn", f"{label} could not be read")
    missing = [copy.path for copy in copies if copy.state == "missing"]
    if missing:
        report("warn" if len(missing) == len(copies) else "ok",
               "No skill copy at: " + ", ".join(missing) + ". Add one only where that client and scope "
               "need it, and avoid duplicates: create the folder, then run "
               "agent-dashboard skill export --output <that folder>/SKILL.md")
