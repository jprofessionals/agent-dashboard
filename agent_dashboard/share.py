"""Temporary LAN access through Caddy, supervised by the user's systemd."""
import argparse
from datetime import datetime, timedelta
import http.client
import ipaddress
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from . import config

UNIT = "agent-dashboard-share.service"
MULTIUSER_HINT = ("multiuser is enabled; this helper has no login. "
                  "Use the authenticated proxy (docs/multiuser.md: Authentication and owner rulings).")


def address(value):
    try:
        ip = ipaddress.IPv4Address(value)
        if ip.is_unspecified or ip.is_multicast or ip == ipaddress.IPv4Address("255.255.255.255"):
            raise ValueError()
        return str(ip)
    except ValueError:
        raise argparse.ArgumentTypeError("use a specific local IPv4 address") from None


def port(value):
    try:
        result = int(value)
        if 1024 <= result <= 65535:
            return result
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("port must be between 1024 and 65535")


def duration(value):
    match = re.fullmatch(r"([1-9][0-9]*)(s|m|h)", value)
    if match:
        seconds = int(match[1]) * {"s": 1, "m": 60, "h": 3600}[match[2]]
        if seconds <= 86400:
            return seconds
    raise argparse.ArgumentTypeError("use a positive duration up to 24h, e.g. 30m or 3h")


def caddy_config(bind, listen_port, upstream_port):
    origin = f"http://{bind}:{listen_port}"
    return f"""{{
    admin off
    auto_https off
    persist_config off
    grace_period 1s
}}
{origin} {{
    bind {bind}
    @foreign {{
        method POST
        not header Origin {origin}
    }}
    respond @foreign "unexpected Origin" 403
    reverse_proxy 127.0.0.1:{upstream_port} {{
        header_up Host 127.0.0.1:{upstream_port}
        header_up Origin http://127.0.0.1:{upstream_port}
        header_up -X-Dashboard-User
    }}
}}
"""


def run(*args, check=True):
    result = subprocess.run(args, capture_output=True, text=True, timeout=20)
    if check and result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "command failed")
    return result


def unit_state():
    result = run("systemctl", "--user", "show", UNIT,
                 "--property=LoadState,ActiveState,Description", check=False)
    if result.returncode and not result.stdout.strip():
        raise RuntimeError(result.stderr.strip() or "cannot contact the systemd user manager")
    return dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)


def probe(host, listen_port):
    conn = http.client.HTTPConnection(host, listen_port, timeout=1)
    try:
        conn.request("GET", "/")
        response = conn.getresponse()
        response.read()
        if response.status == 401:
            raise RuntimeError(f"http://{host}:{listen_port}/ returned HTTP 401; {MULTIUSER_HINT}")
        if response.status != 200:
            raise RuntimeError(f"http://{host}:{listen_port}/ returned HTTP {response.status}")
    finally:
        conn.close()


def start(args):
    # The service decides from the config it loaded, so the probe below stays
    # as a backstop when this file differs from what is running.
    try:
        multiuser = config.load()["access"]["multiuser"]
    except ValueError as e:
        raise RuntimeError(f"cannot read configuration: {e}") from None
    if multiuser:
        raise RuntimeError(MULTIUSER_HINT)
    caddy = shutil.which("caddy")
    if not caddy:
        raise RuntimeError("Caddy is missing; install the Nix package or put caddy on PATH")
    state = unit_state()
    if state.get("LoadState") != "not-found":
        raise RuntimeError("a sharing unit already exists; use dashboard-share status or stop first")
    probe("127.0.0.1", args.upstream_port)
    # Catch a wrong address or occupied port before creating a unit.
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((args.bind, args.port))
    expires = datetime.now().astimezone() + timedelta(seconds=args.duration)
    description = f"Dashboard sharing: http://{args.bind}:{args.port}/ — expires {expires.isoformat(timespec='seconds')}"
    with tempfile.TemporaryDirectory(prefix="dashboard-share-") as tmp:
        caddyfile = Path(tmp) / "Caddyfile"
        caddyfile.write_text(caddy_config(args.bind, args.port, args.upstream_port))
        run("systemd-run", "--user", "--collect", f"--unit={UNIT}",
            f"--description={description}", "--property=Type=exec",
            f"--property=RuntimeMaxSec={args.duration}s", "--property=Restart=no",
            "--property=KillMode=control-group", "--property=TimeoutStopSec=2s",
            caddy, "run", "--config", str(caddyfile), "--adapter", "caddyfile")
        # Keep the file until Caddy has read it. No persistent config or daemon
        # survives expiry; systemd owns the process after this command exits.
        try:
            deadline = time.monotonic() + 5
            while True:
                if unit_state().get("ActiveState") != "active":
                    raise RuntimeError(f"proxy exited; inspect journalctl --user -u {UNIT}")
                try:
                    probe(args.bind, args.port)
                    break
                except (OSError, RuntimeError, http.client.HTTPException):
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"proxy did not become ready; inspect journalctl --user -u {UNIT}") from None
                    time.sleep(0.1)
        except BaseException:
            run("systemctl", "--user", "stop", UNIT, check=False)
            raise
    print(description)
    print("Stop early: dashboard-share stop")
    print("All dashboards and replies are shared. No login or TLS.")
    print("If another computer cannot connect, check the host firewall and LAN isolation; no firewall rules were changed.")


def main(argv=None):
    if sys.platform != "linux":
        print("dashboard-share is Linux-only (needs a systemd user manager and Caddy)", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    begin = commands.add_parser("start", help="share on a selected local IPv4 address")
    begin.add_argument("--bind", required=True, type=address)
    begin.add_argument("--port", type=port, default=8768)
    begin.add_argument("--upstream-port", type=port, default=8765)
    begin.add_argument("--duration", type=duration, default="3h")
    commands.add_parser("status", help="show the URL and expiry of the current share")
    commands.add_parser("stop", help="stop sharing without stopping the dashboard")
    args = parser.parse_args(argv)
    try:
        if args.command == "start":
            start(args)
        else:
            state = unit_state()
            if state.get("LoadState") == "not-found":
                print("Not sharing.")
            elif args.command == "stop":
                run("systemctl", "--user", "stop", UNIT)
                run("systemctl", "--user", "reset-failed", UNIT, check=False)
                print("Sharing stopped. The local dashboard is unchanged.")
            else:
                print(f"State: {state.get('ActiveState', 'unknown')}")
                print(state.get("Description", UNIT))
                print("Stop early: dashboard-share stop")
    except (OSError, RuntimeError, subprocess.SubprocessError, http.client.HTTPException) as exc:
        print(f"dashboard-share: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
