"""T3 webhook transport using the existing detached reply-watcher lifecycle.

The private binding file is provisioned from T3 schedule_task, not inferred from
CODEX_THREAD_ID. Only notification metadata leaves the dashboard machine.
"""

import http.client
import ipaddress
import json
import os
import stat
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .delivery import BridgeError, RPC_TIMEOUT


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class T3Webhook:
    def __init__(self, binding_file, dashboard_id):
        self.dashboard_id = dashboard_id
        try:
            with open(binding_file, encoding="utf-8") as source:
                info = os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                    raise BridgeError("T3 binding must be a private regular file (chmod 600)")
                raw = source.read(8193)
                if len(raw) > 8192:
                    raise ValueError
                data = json.loads(raw)
            self.url = data["url"]
            self.thread = data["threadId"]
            parts = urllib.parse.urlsplit(self.url)
            loopback = parts.hostname == "localhost"
            try:
                loopback = loopback or ipaddress.ip_address(parts.hostname).is_loopback
            except ValueError:
                pass
            if (not parts.hostname or parts.username or parts.password or parts.fragment
                    or not (parts.scheme == "https" or parts.scheme == "http" and loopback)):
                raise ValueError
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            # urllib errors and JSON diagnostics can contain the secret URL.
            raise BridgeError("Cannot read T3 binding; expected private JSON with url and threadId (HTTPS or loopback HTTP)") from None

    def initialize(self):
        pass  # Never probe a webhook: a probe would start model work.

    def check_thread(self, thread):
        if thread != self.thread:
            raise BridgeError("T3 thread does not match the webhook binding")

    def call(self, method, params):
        self.check_thread(params["threadId"])
        ident = params["clientUserMessageId"]
        body = json.dumps({"dashboardId": self.dashboard_id, "notificationId": ident}).encode()
        try:
            request = urllib.request.Request(self.url, data=body, headers={
                "Content-Type": "application/json", "User-Agent": f"agent-dashboard/{__version__}"})
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=RPC_TIMEOUT) as response:
                if not 200 <= response.status < 300:
                    raise BridgeError("T3 webhook did not accept the notification")
        except urllib.error.HTTPError as e:
            raise BridgeError(f"T3 webhook returned HTTP {e.code}; check pending before re-arming") from None
        except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
            raise BridgeError("T3 webhook delivery failed; acceptance is unknown, check pending before re-arming") from None
        return {"queuedSubmission": {"id": ident}}

    def close(self):
        pass
