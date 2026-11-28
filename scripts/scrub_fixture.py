"""Make a test fixture from an example-project dashboard folder with all free text replaced.

Keeps every key, the structure, and the fields the reply join depends on.
Every other string becomes "<key> <n>", and URLs become example.invalid links,
so no client text reaches git history.

Nothing is guessed. Every dict key must be in KNOWN_KEYS and every value under
status, state, type and kind must be in ENUMS; anything new stops the run
before a single file is written, so the operator can look at it and decide.
The one exception: a value under an enum key that contains whitespace is a
sentence, never a schema word, so it is replaced like any other text.
Ids that are not short codes are renamed; timestamps that are not ISO times
and owners outside OWNER_ROLES are replaced.

Usage: python3 scripts/scrub_fixture.py SRC_DIR DEST_DIR
"""

import json
import os
import re
import sys

KEEP = {"id", "rid", "v", "status", "type", "state", "at", "since", "updated",
        "updatedAt", "owner", "kind", "schema"}

# Every key the example-project dashboard has used so far. A new one may be client text
# (a name used as a key), so it stops the run until someone adds it here.
KNOWN_KEYS = {
    "answer", "ask", "at", "blockers", "ci", "consequence", "deliverables",
    "deploy", "detail", "events", "evidence", "freeText", "host", "id",
    "ifUnanswered", "instructions", "irreversible", "kind", "label",
    "lastVerdict", "needsYou", "note", "options", "outstanding", "owner",
    "packages", "pr", "questions", "recommendation", "record", "rev", "review",
    "rid", "round", "sha", "since", "stage", "state", "status", "story",
    "stuck", "tasks", "text", "title", "type", "unblocks", "updated",
    "updatedAt", "url", "v", "waitingOnOthers", "what", "where", "who", "why",
}

# Every enum word seen so far under each key. A new word stops the run.
ENUMS = {
    "status": {"answered", "done", "implementing", "in-progress", "merged",
               "open", "queued"},
    "state": {"acted", "needs-clarification", "ready", "seen"},
    "type": {"decision", "permission", "ruling", "verification"},
    "kind": {"", "deploy", "info", "merge", "ok", "package", "review"},
}

TIME_KEYS = {"at", "since", "updated", "updatedAt"}
TIME_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:\d\d)?$")
# A kept id is a short code: letters (up to 4) with optional digits, or digits,
# then short -/. segments. PR-198, R6-A, WS-A, 3.14-5-7, NOTE. Never an underscore.
ID_KEEP_RE = re.compile(r"^([A-Za-z]{1,4}[0-9]*|[0-9]+)([-.][0-9A-Za-z]{1,3})*$")
RID_KEEP_RE = re.compile(r"^r-[0-9]{4}$")
# Renamed ids carry an underscore, which ID_KEEP_RE and RID_KEEP_RE cannot
# produce, so a rename never collides with a kept id. CARD_ID_RE accepts it.
OWNER_ROLES = {"operator", "orchestrator", "package agent"}


class Scrubber:
    def __init__(self):
        self.n = 0
        self.ids = {}
        self.unknown = []

    def _next(self):
        self.n += 1
        return self.n

    def _keep_id(self, key, v):
        return bool(ID_KEEP_RE.fullmatch(v) or (key == "rid" and RID_KEEP_RE.fullmatch(v)))

    def kept(self, key, v, path):
        """v under a KEEP key, or its replacement if it carries text."""
        if key in TIME_KEYS:
            return v if TIME_RE.fullmatch(v) else f"{key} {self._next()}"
        if key in ENUMS:
            if v in ENUMS[key]:
                return v
            if any(c.isspace() for c in v):
                return f"{key} {self._next()}"
            self.unknown.append(f"{path}: {key} value not in ENUMS[{key!r}]")
            return v
        if key in ("id", "rid"):
            if self._keep_id(key, v):
                return v
            if (key, v) not in self.ids:
                self.ids[(key, v)] = f"x_{key}_{self._next()}"
            return self.ids[(key, v)]
        if key == "owner":
            return v if v in OWNER_ROLES else f"owner {self._next()}"
        return f"{key} {self._next()}"  # v, schema: a string here is unexpected

    def value(self, key, v, path="$"):
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                sub = f"{path}.{k}"
                if k not in KNOWN_KEYS:
                    self.unknown.append(f"{sub}: key not in KNOWN_KEYS")
                out[k] = self.value(k, x, sub)
            return out
        if isinstance(v, list):
            return [self.value(key, x, f"{path}[{i}]") for i, x in enumerate(v)]
        if not isinstance(v, str):
            return v
        if key in KEEP:
            return self.kept(key, v, path)
        n = self._next()
        if v.startswith(("http://", "https://")):
            return f"https://example.invalid/{n}"
        return f"{key or 'text'} {n}"


def main(src, dest):
    s = Scrubber()
    with open(os.path.join(src, "status.json"), encoding="utf-8") as f:
        status = s.value("", json.load(f), "status.json:$")
    logs = {}
    for name in ("replies.jsonl", "acks.jsonl"):
        with open(os.path.join(src, name), encoding="utf-8") as f:
            items = [json.loads(line) for line in f if line.strip()]
        logs[name] = [s.value("", x, f"{name}:{i + 1}:$") for i, x in enumerate(items)]
    if s.unknown:
        for p in s.unknown:
            print(p, file=sys.stderr)
        print(f"{len(s.unknown)} unknown keys or enum values; nothing written to {dest}. "
              "Look at each one: if it is a schema word, extend KNOWN_KEYS or ENUMS; "
              "if it is client text, add a mapping that replaces it.", file=sys.stderr)
        sys.exit(1)
    os.makedirs(dest, exist_ok=True)
    with open(os.path.join(dest, "status.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=1)
        f.write("\n")
    for name, items in logs.items():
        with open(os.path.join(dest, name), "w", encoding="utf-8") as f:
            for item in items:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
    print(f"wrote {dest}: {s.n} strings replaced")


if __name__ == "__main__":
    main(*sys.argv[1:3])
