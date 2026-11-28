"""Shared secret detection and masking for replies; stored logs are never rewritten.

PATTERNS is the single source of truth. The server sends it to the browser when
it rejects a reply, and web/secret-spans.js compiles the same sources with
JavaScript RegExp to highlight the matching ranges. Sources therefore use only
syntax that means the same in both engines: flags are a subset of "is" (never
inline), Python always adds re.ASCII so \\b, \\w and \\d stay ASCII as in JS,
there is no $, \\A or \\Z, and whitespace is spelled out as [ \\t\\r\\n\\f\\v]
because the two \\s sets differ. tests/test_redaction.py enforces this.

An entry may carry "group", a positive integer: the secret is then that capture
group, which always ends where the whole match ends. Both engines search the
same way; only the reported start moves. A client that ignores "group" still
highlights the secret, plus some context before it.

The JWT rule (#7). The old form O = \\beyJ[C]{10,}\\.[C]{10,}\\.[C]* with
C = [A-Za-z0-9_-] tried a start at every "eyJ" after "-", each scanning to the
end of its run of C, so "eyJ-" * n was quadratic. C excludes ".", so O matches
at p exactly when p is in a run R1 with R1[p:p+3] == "eyJ", a non-word
character (or nothing) before p, at least 13 characters from p to the end of R1,
and R1 is followed by ".", a run R2 of 10 or more, "."; the match ends at the
end of the run R3 after that (possibly empty). The new form N starts only where
the previous character is not in C (the lookbehind), so at a run start; starts
inside a run fail in O(1), and a start at "." cannot reach an "eyJ". At the
start of R1 the lookahead holds exactly when the R2 conditions hold; then the
lazy prefix tries p = start, start + 1, ... and group 1 matches at p exactly
when the R1 conditions hold. The first success is O's leftmost p, group 1 ends
at the end of R3 as O does, and both resume there, so the spans are identical.
Cost: the lookahead is O(|R1| + |R2|), the lazy walk O(|R1|), and a failing
candidate stops within 13 characters (one with 13 or more left succeeds once
the lookahead held). A run is scanned as R1, as R2 from the previous run and at
most once from a "." start: O(n) in total, in both backtracking engines.
"""

import re

# Characters that end an unquoted value. Same as the old [^\s&<>"',;] under re.ASCII.
_STOP = r"""[ \t\r\n\f\v&<>"',;]"""
_END = r"(?![\s\S])"

# The credential-assignment rule needs a key directly before ":" or "=". The
# value is on the same line, or alone on the next line ("Password:" then the
# value): replies.jsonl is append-only and never rewritten, so a value that gets
# through is stored for good, while a false positive is cheap because the UI
# shows the range and offers Copy for terminal. Only one line break is crossed;
# "Token:", a blank line, then a value does not match (documented limit).
# Quoted values are always credentials. An unquoted value is not a credential
# when it is a URL with a scheme and no user:password@ part (a public endpoint
# such as "Access Token: https://.../oauth/token/"), or one of a few status
# words ("Token: pending"). These exceptions apply only inside the key: value
# context; nothing is judged from length or character variety. Query parameters
# inside such a URL (?access_token=..., ?code=...) still match on their own.
# Markdown emphasis or code marks around the value ("**Token:** `pending`") are
# skipped, so an unquoted value never starts with * _ or `; the exceptions then
# see the value itself.
# A public URL is http, https, ws or wss with a real host: a dotted name (which
# covers IPv4), localhost, or a bracketed IPv6 literal, then an optional port.
# The host class has no @ or :, so user:password@ (whose password may contain
# ; , & and ', RFC 3986 sub-delims) never counts as public. The part before
# the first dot excludes dots, so there is one way to split the host.
_HOST_CHAR = r"[^/?#@ \t\r\n\f\v:\[\]"
_PUBLIC_URL = (r"(?!(?:https?|wss?)://(?:" + _HOST_CHAR + r".]*\." + _HOST_CHAR + r"]*|localhost|\[[0-9A-Fa-f:.]*\])"
               r"(?::[0-9]*)?(?:[/?#]|[ \t\r\n\f\v]|" + _END + "))")
_STATUS_WORDS = ("pending", "none", "ok", "required", "expired", "missing", "redacted", "set", "unset",
                 "true", "false", "null", "empty", "unknown", "revoked", "n/a", "tbd")
_STATUS_WORD = (r"(?![(\[]?(?:" + "|".join(_STATUS_WORDS) + r")[)\]*_`]*[.!?:]*(?:"
                + _STOP + "|" + _END + "))")
_MARKUP = r"[*_`]*"
_QUOTED = r"""(?:"[^"\r\n]*"|'[^'\r\n]*')"""
_UNQUOTED = _PUBLIC_URL + _STATUS_WORD + r"""[^ \t\r\n\f\v&<>"',;*_`][^ \t\r\n\f\v&<>"',;]*"""
_ALONE_ON_LINE = r"(?=[ \t]*(?:\r|\n|" + _END + "))"
_ASSIGNMENT = (r"\b(?:access_token|refresh_token|id_token|client_secret|password|passwd|secret|token|api[_-]?key)"
               # Marks may close the key ("**Password**:"). Two mark runs need
               # whitespace between them: adjacent optional runs could split a
               # long *** run in n ways, which is quadratic.
               + _MARKUP + r"""["']?[ \t]*[:=]""" + _MARKUP + r"(?:[ \t]+" + _MARKUP + ")?"
               + "(?:" + _QUOTED + "|" + _UNQUOTED
               # A next-line value may sit in a Markdown list item ("- value").
               + r"|(?:\r\n?|\n)[ \t]*(?:[-*+][ \t]+)?" + _MARKUP
               + "(?:" + _QUOTED + "|" + _UNQUOTED + _ALONE_ON_LINE + "))")
# Prose about the scheme ("a bearer token in the header") is not a credential;
# "Bearer token.abc" or "Bearer tokenXYZ" still is.
_BEARER_PROSE = ("token", "tokens", "auth", "authentication", "authorization", "scheme", "header")
_BEARER = (r"\bBearer[ \t\r\n\f\v]+(?!(?:" + "|".join(_BEARER_PROSE) + r")\.*(?![A-Za-z0-9._~+/=-]))"
           r"[A-Za-z0-9._~+/=-]+")
# A JWT: eyJ, 10+ token characters, ".", 10+, ".", any. Group 1 is exactly what
# \beyJ... matched before #7; this form is linear (see the module docstring):
# start at a run start, check the dot structure once, walk to the leftmost eyJ.
_T = "[A-Za-z0-9_-]"
_JWT = ("(?<!" + _T + ")(?=" + _T + r"*\." + _T + r"{10,}\.)" + _T + "*?(?<![A-Za-z0-9_])"
        "(eyJ" + _T + r"{10,}\." + _T + r"{10,}\." + _T + "*)")

PATTERNS = [
    {"source": r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|" + _END + ")",
     "flags": "s"},
    {"source": r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}", "flags": ""},
    {"source": r"\bglpat-[A-Za-z0-9_-]{20,}", "flags": ""},
    {"source": r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", "flags": ""},
    {"source": r"\bsk-[A-Za-z0-9_-]{20,}", "flags": ""},
    {"source": r"\bxox[abprs]-[A-Za-z0-9-]{10,}", "flags": ""},
    {"source": _JWT, "flags": "", "group": 1},
    # Legacy logs can contain OAuth redirects, Authorization headers, or quoted
    # credentials that bypassed the old HTTP server. Match the whole value.
    {"source": _ASSIGNMENT, "flags": "i"},
    # A bare code= value is ordinary diagnostic output; OAuth codes occur in URLs.
    {"source": r"""(?<=[?&])code=[^ \t\r\n\f\v&<>"',;]+""", "flags": "i"},
    {"source": _BEARER, "flags": "i"},
    # URLs whose path or query is itself the secret, with or without a label.
    {"source": r"\b(?:https?://)?hooks\.slack\.com/services/T[A-Za-z0-9]+/B[A-Za-z0-9]+/[A-Za-z0-9]+",
     "flags": "i"},
    {"source": r"\b(?:https?://)?(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v[0-9]+/)?webhooks/[0-9]+/[A-Za-z0-9_-]+",
     "flags": "i"},
    # Presigned S3 and Cloud Storage URLs: only the signature value.
    {"source": r"""(?:(?<=[?&]X-Amz-Signature=)|(?<=[?&]X-Goog-Signature=))[^ \t\r\n\f\v&<>"',;#]+""",
     "flags": "i"},
    # Azure SAS: sig= counts only in a query that also has sv= or se=. Python
    # lookbehind is fixed-width, so the match runs from just after the ? to the
    # end of the sig value. Segments exclude ? and #, so each scan stops at the
    # end of its own query and the work stays linear.
    {"source": r"""(?<=\?)(?=(?:[^ \t\r\n\f\v&<>"',;#?]*&)*s[ve]=)(?:[^ \t\r\n\f\v&<>"',;#?]*&)*?sig=[^ \t\r\n\f\v&<>"',;#?]+""",
     "flags": "i"},
]
# Do not guess from length or character variety. Nix hashes, build identifiers,
# checksums and diagnostic output often look just as random as credentials.

_FLAGS = {"i": re.I, "s": re.S}
SECRET_RES = [re.compile(p["source"], re.ASCII | sum(_FLAGS[f] for f in p["flags"]))
              for p in PATTERNS]
_GROUPS = [p.get("group", 0) for p in PATTERNS]


def has_secret(text):
    return any(pattern.search(text) for pattern in SECRET_RES)


def spans(text):
    """Sorted, merged (start, end) code-point ranges of every match, overlapping or touching."""
    found = sorted(m.span(group) for pattern, group in zip(SECRET_RES, _GROUPS) for m in pattern.finditer(text))
    merged = []
    for start, end in found:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def mask(text):
    """Mask the union of matching spans, including overlapping secret patterns."""
    parts, end = [], 0
    for start, stop in spans(text):
        parts.extend((text[end:start], "[REDACTED]"))
        end = stop
    parts.append(text[end:])
    return "".join(parts)
