import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
import unittest
import warnings
from pathlib import Path

from agent_dashboard import redaction

FIXTURES = Path(__file__).with_name("fixtures")
SECRET_SPANS_JS = Path(redaction.__file__).with_name("web") / "secret-spans.js"
OK = "(code=exited, status=0/SUCCESS)\n"
GHP = "ghp_" + "a" * 36
JWT = "eyJ" + "a" * 15 + "." + "b" * 20 + ".signature_part"
JWT_NO_SIGNATURE = "eyJ" + "a" * 15 + "." + "b" * 20 + "."
# The JWT pattern before #7, kept here only to prove the rewrite matches the same spans.
OLD_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]*", re.ASCII)
ISSUE_URL = "https://example.invalid/authz/api/oauth/token/"
KEY = "-----BEGIN PRIVATE KEY-----\nprivate-body\n-----END PRIVATE KEY-----"
# Assembled from parts so no source line looks like a live webhook to push scanners.
SLACK = "https://hooks.slack" + ".com/services/" + "T" + "0" * 8 + "/B" + "0" * 8 + "/" + "X" * 24
DISCORD = "https://discord" + ".com/api/webhooks/" + "1" * 18 + "/" + "x" * 60
S3 = ("https://bucket.s3.amazonaws.com/key?X-Amz-Date=20260101T000000Z&X-Amz-Expires=300"
      "&X-Amz-Signature=" + "0a" * 32 + "&X-Amz-SignedHeaders=host")
GCS = "https://storage.googleapis.com/b/o?X-Goog-Algorithm=GOOG4-RSA-SHA256&X-Goog-Signature=" + "ab" * 64
AZURE = "https://acct.blob.core.windows.net/c/b.txt?"
SAS = "sv=2022-11-02&se=2026-01-01T00%3A00%3A00Z&sr=b&sp=r&sig=abcDEF123%2B%3D"
# Residual risk: webhook providers without a pattern here, and URLs whose secret
# is a path segment in no known format, pass when unlabelled or when labelled
# with a public-looking http(s) URL. Only the formats below are recognized.
SECRET_URLS = [
    (SLACK, "[REDACTED]"), (DISCORD, "[REDACTED]"),
    (S3, S3.replace("0a" * 32, "[REDACTED]")), (GCS, GCS.replace("ab" * 64, "[REDACTED]")),
    (AZURE + SAS, AZURE + "[REDACTED]"),
    (AZURE + "sig=abc%3D&sv=2022-11-02", AZURE + "[REDACTED]&sv=2022-11-02"),
]

# (text, expected mask). Expected equal to text means no secret. Every sample from
# the tests below is here too, so has_secret, mask and the browser's
# secret-spans.js are all held to the same outcomes.
CORPUS = [
    # Diagnostic output, hashes, identifiers and public certificates.
    (FIXTURES.joinpath("systemd-status.txt").read_text(),) * 2,
    (FIXTURES.joinpath("nix-lock-update.txt").read_text(),) * 2,
    ("(code=exited, status=1/FAILURE)",) * 2, ("(code=killed, status=15/TERM)",) * 2,
    ("(code=dumped, status=11/SEGV)",) * 2, ("code=exited",) * 2, ("code=1",) * 2,
    ("code=oauth-credential",) * 2, ("Please deploy after the tests pass.",) * 2, ("a" * 100,) * 2,
    ("https://github.com/owner/repo/commit/" + "abcdef0123" * 4,) * 2, ("Ab1" * 12,) * 2,
    ("q8Xz3LmN0pRt7Vw2Yb5Kc9Hd4Jf6Gs1/Ae8Uo3Ti5Ly7",) * 2, ("Http2ServerConnectionHandlerTest",) * 2,
    ("-----BEGIN CERTIFICATE-----\ncertificate-body\n-----END CERTIFICATE-----",) * 2,
    # Issue #1: field labels, public OAuth endpoints and status words are prose.
    ("URL for Access Token:\n" + ISSUE_URL,) * 2, ("URL for Access Token: " + ISSUE_URL,) * 2,
    ("Token: pending",) * 2, ("Access Token: pending",) * 2, ("Password: Required.",) * 2,
    ("client_secret = none, api_key: [unset]",) * 2, ("token=" + ISSUE_URL,) * 2,
    # Credentials that must stay protected.
    (OK + "password=hunter22", OK + "[REDACTED]"),
    (OK + "Authorization: Bearer synthetic-value", OK + "Authorization: [REDACTED]"),
    (OK + "https://example.invalid/cb?code=exited&state=ok", OK + "https://example.invalid/cb?[REDACTED]&state=ok"),
    (GHP, "[REDACTED]"), ("glpat-" + "a" * 24, "[REDACTED]"), ("AKIA" + "A" * 16, "[REDACTED]"),
    ("sk-" + "b" * 24, "[REDACTED]"), ("xoxb-" + "a" * 20, "[REDACTED]"), (JWT, "[REDACTED]"),
    ("password = hunter22", "[REDACTED]"), ("password=hunter22", "[REDACTED]"),
    ("access_token=abc123xyz", "[REDACTED]"), (KEY, "[REDACTED]"),
    ('access_token="secret with spaces"', "[REDACTED]"), ("refresh_token='secret with spaces'", "[REDACTED]"),
    ("Authorization: Bearer bearer-credential.abc", "Authorization: [REDACTED]"),
    ("https://example.invalid/cb?code=synthetic-value&state=ok", "https://example.invalid/cb?[REDACTED]&state=ok"),
    ('{"token": "synthetic value", "ok": true}', '{"[REDACTED], "ok": true}'),
    ("-----BEGIN PRIVATE KEY-----\nunfinished-body", "[REDACTED]"),
    # The exceptions are narrow: quoted values, embedded credentials and words
    # that merely start like a status word are still credentials.
    ('password: "pending"', "[REDACTED]"), ("password=pendingx", "[REDACTED]"),
    ("password=null123", "[REDACTED]"), ("token=https://user:pass@example.invalid/x", "[REDACTED]"),
    ("token=https://example.invalid/cb?access_token=xyz", "token=https://example.invalid/cb?[REDACTED]"),
    # A value alone on the next line is a credential; a sentence there is prose.
    ("Token:\nhunter22", "[REDACTED]"), ("Token:\r\nhunter22", "[REDACTED]"),
    ("Token:\nhunter22   ", "[REDACTED]   "), ("password: hunter22", "[REDACTED]"),
    ("Password:\n  'secret with spaces'\nnext", "[REDACTED]\nnext"),
    ("Password:\nSee the vault.",) * 2, ("Token:\npending",) * 2, ("Token:\n[redacted]",) * 2,
    ("Token:\nhunter22 is the old one",) * 2,
    ("Token:\rhunter22", "[REDACTED]"), ("Token:\n`hunter22`", "[REDACTED]"),
    # A quoted value on the next line is a credential whatever follows it.
    ('"password":\n    "hunter22",', '"[REDACTED],'),
    ("creds = {\n    'password':\n        'hunter22',\n}", "creds = {\n    '[REDACTED],\n}"),
    # Userinfo may contain RFC 3986 sub-delims; any @ in the authority is a credential.
    # The unquoted value still ends at ; & , as before, so the mask keeps the
    # rest of the URL; the reply is refused either way.
    ("token=https://admin:s3cr;et@db.example/", "[REDACTED];et@db.example/"),
    ("token=https://admin:p&ss@db.example/", "[REDACTED]&ss@db.example/"),
    ("token=https://admin:p,ss@db.example/", "[REDACTED],ss@db.example/"),
    ("Token: https://example.invalid,",) * 2, ("Token: https://example.invalid;",) * 2,
    ("Token: https://example.invalid&x",) * 2,
    # Markdown around keys and values.
    ("**Token:** https://example.invalid/oauth/token/",) * 2, ("Token: `pending`",) * 2,
    ("Token: **N/A**",) * 2, ("api_key: tbd",) * 2,
    ("**password:** hunter22", "**[REDACTED]"), ("password: `hunter22`", "[REDACTED]"),
    ("password=_hunter22_", "[REDACTED]"),
    ("**Password**: hunter22", "**[REDACTED]"), ("`password`: hunter22", "`[REDACTED]"),
    ("**Token**: pending",) * 2, ("token_type: Bearer",) * 2,
    # A next-line value in a Markdown list item.
    ("Password:\n- hunter22", "[REDACTED]"), ("Password:\n* hunter22", "[REDACTED]"),
    ("Token:\n- see the vault",) * 2, ("Token:\n- pending",) * 2, ("Token:\n- https://example.invalid/x",) * 2,
    # Bearer in prose is not a credential.
    ("The API expects a bearer token in the header.",) * 2, ("Use Bearer authentication.",) * 2,
    ("Bearer synthetic-value", "[REDACTED]"), ("Authorization: Bearer abc.def", "Authorization: [REDACTED]"),
    ("Bearer tokenXYZ123", "[REDACTED]"), ("Bearer token.abc", "[REDACTED]"),
    # Secret-bearing URL formats, bare and behind a label.
    *SECRET_URLS, *[("Token: " + text, "Token: " + masked) for text, masked in SECRET_URLS],
    ("https://api.slack.com/methods/chat.postMessage",) * 2,
    ("Token: https://api.slack.com/methods/chat.postMessage",) * 2,
    ("Sign it with sig=abc first.",) * 2, (AZURE + "sig=abc&sr=b",) * 2,
    # Only http(s) and ws(s) URLs with a real host are public.
    ("password=a://hunter22", "[REDACTED]"), ("password=https://hunter22", "[REDACTED]"),
    ("token=http://localhost:8080/oauth/token",) * 2, ("token=https://[::1]/x",) * 2,
    ("token=https://10.0.0.5/x",) * 2, ("Token: WSS://example.invalid/socket",) * 2,
    # Documented limit: only one line break is crossed, so a blank line in
    # between hides the value from the rule.
    ("Token:\n\nhunter22",) * 2,
    # Legacy log shapes.
    ('{"access_token": "abc.def", "token_type": "Bearer"}', '{"[REDACTED], "token_type": "Bearer"}'),
    ("https://example.invalid/cb#access_token=abc&state=x", "https://example.invalid/cb#[REDACTED]&state=x"),
    ("GET /cb?state=1&code=abc HTTP/1.1", "GET /cb?state=1&[REDACTED] HTTP/1.1"),
    ("before\n-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----\nafter", "before\n[REDACTED]\nafter"),
    # Unicode around secrets; offsets differ between code points and UTF-16.
    ("Nøkkel: " + GHP, "Nøkkel: [REDACTED]"), ("🔑 " + GHP + " ✅", "🔑 [REDACTED] ✅"),
    ("🔑" + GHP + "🔑", "🔑[REDACTED]🔑"), ("Passord 🔒: password=hunter22 ✅", "Passord 🔒: [REDACTED] ✅"),
    # re.ASCII: æ is not a word character, so \b holds before sk- exactly as in JS.
    ("æsk-" + "b" * 24, "æ[REDACTED]"),
    # re.ASCII with re.I: ſ does not fold to s (as in JS without the u flag).
    ("paſſword=hunter22",) * 2,
    # Several secrets, overlapping and touching matches.
    ("first: " + GHP + "\nsecond: password=hunter22\nend", "first: [REDACTED]\nsecond: [REDACTED]\nend"),
    ("token=" + GHP, "[REDACTED]"), ("Authorization: Bearer " + JWT, "Authorization: [REDACTED]"),
    ('password="x"glpat-' + "a" * 24, "[REDACTED]"),
    # Issue #7: the linear JWT rewrite keeps every boundary as before.
    (JWT + " was issued", "[REDACTED] was issued"), ("id " + JWT, "id [REDACTED]"),
    ('"' + JWT + '"', '"[REDACTED]"'), ("jwt=" + JWT, "jwt=[REDACTED]"), ("v1." + JWT, "v1.[REDACTED]"),
    ("sent " + JWT, "sent [REDACTED]"), ("See " + JWT + ". Then", "See [REDACTED]. Then"),
    ("(" + JWT + "),", "([REDACTED]),"),
    (JWT_NO_SIGNATURE + " next", "[REDACTED] next"), (JWT + "," + JWT, "[REDACTED],[REDACTED]"),
    ("eyJ-" * 50,) * 2, ("_" + JWT,) * 2, ("x" + JWT,) * 2,
    # After "-" a JWT still matches from its own eyJ, inside a longer run of
    # token characters, as in a legacy log line.
    ("foo-" + JWT, "foo-[REDACTED]"), ("INFO request-id-" + JWT + " done", "INFO request-id-[REDACTED] done"),
    ("eyJ-" + JWT, "[REDACTED]"), ("xeyJ-" + JWT, "xeyJ-[REDACTED]"),
]

# Syntax both engines accept but read differently, or only one accepts.
GROUP_OPENERS = ("(?:", "(?=", "(?!", "(?<=", "(?<!")
ESCAPES = set("bBwWdDtrnfv") | set(r".-[](){}*+?|/\^")


def dialect_problems(source):
    problems = []
    if any(ord(c) > 126 or ord(c) < 32 for c in source):
        problems.append("non-printable or non-ASCII character")
    if "$" in source:
        problems.append("$")
    if "{," in source:
        problems.append("{,n}")
    # [\s\S] means "any character" in both engines; any other \s differs.
    text, i, in_class = source.replace(r"[\s\S]", "[x]"), 0, False
    while i < len(text):
        c, nxt = text[i], text[i + 1:i + 2]
        if c == "\\":
            if nxt not in ESCAPES:
                problems.append("\\" + nxt)
            i += 2
            continue
        if in_class:
            if c == "[":
                problems.append("[ inside a class")
            in_class = c != "]"
        elif c == "[":
            # [] and [^] are empty or any-character classes in JS, but Python
            # reads the ] as a literal member.
            if text.startswith(("[]", "[^]"), i):
                problems.append("class starting with ]")
            in_class = True
        elif c == "(" and nxt == "?":
            if not text.startswith(GROUP_OPENERS, i):
                problems.append(text[i:i + 4])
        elif c in "*+?}" and nxt == "+" and text[i - 1:i + 1] != "(?":
            problems.append("possessive " + c + nxt)
        i += 1
    return problems


def utf16(text, offset):
    return len(text[:offset].encode("utf-16-le")) // 2


def jwt_fuzz_samples(count=3000, seed=7):
    """Seeded short strings around the JWT shape: boundaries, runs and segment lengths near 10."""
    rng = random.Random(seed)
    chars = "eyJ-_.aZ09 \n\"=é"
    pieces = ["eyJ", "-", "_", ".", " ", "=", "é", "-eyJ", "_eyJ", "a" * 10, "b" * 10 + "."]

    def run(lo, hi):
        return "".join(rng.choice("aZ09_-eyJ") for _ in range(rng.randint(lo, hi)))
    samples = []
    for _ in range(count):
        samples.append("".join(rng.choice(chars) for _ in range(rng.randint(0, 60))))
        samples.append("".join(rng.choice(pieces + ["a" * rng.randint(1, 12)]) for _ in range(rng.randint(1, 16))))
        samples.append("".join(rng.choice(["", " ", "-", "_", ".", "=", '"', "x", "x-", "é", ","])
                               + rng.choice(["eyJ", "eyJ", "ey", "-eyJ"]) + run(7, 12) + rng.choice([".", ".", "-"])
                               + run(8, 12) + rng.choice([".", ".", ""]) + run(0, 3)
                               for _ in range(rng.randint(1, 3))))
    return samples


# Long single-shape inputs: many possible starts, each able to run to the end
# of a long run of token characters. Before #7 the "eyJ-" line took over a
# minute at 1 MB; every pattern must stay linear on all of them.
LONG_UNITS = ("eyJ-", "sk-", "ghp_", "glpat-", "-----BEGIN PRIVATE KEY-----\n", "-----BEGIN RSA PRIVATE KEY----\n")
LONG_LENGTH = 1024 * 1024
LONG_LIMIT = 5.0


def long_input(unit):
    return (unit * (LONG_LENGTH // len(unit) + 1))[:LONG_LENGTH]


class RedactionTest(unittest.TestCase):
    def test_systemd_status_is_preserved(self):
        output = Path(__file__).with_name("fixtures").joinpath("systemd-status.txt").read_text()
        for sample in (output, "(code=exited, status=1/FAILURE)",
                       "(code=killed, status=15/TERM)", "(code=dumped, status=11/SEGV)"):
            with self.subTest(sample=sample):
                self.assertFalse(redaction.has_secret(sample))
                self.assertEqual(redaction.mask(sample), sample)

    def test_diagnostic_output_does_not_hide_credentials(self):
        for credential in ("password=hunter22",
                           "Authorization: Bearer synthetic-value",
                           "https://example.invalid/cb?code=exited&state=ok"):
            sample = "(code=exited, status=0/SUCCESS)\n" + credential
            with self.subTest(credential=credential):
                self.assertTrue(redaction.has_secret(sample))
                self.assertNotEqual(redaction.mask(sample), sample)
                self.assertTrue(redaction.mask(sample).startswith("(code=exited, status=0/SUCCESS)\n"))

    def test_masks_complete_secrets_including_legacy_formats(self):
        samples = [
            "ghp_" + "a" * 36, "glpat-" + "a" * 24,
            "AKIA" + "A" * 16, "sk-" + "b" * 24,
            "xoxb-" + "a" * 20, "password = hunter22",
            "eyJ" + "a" * 15 + "." + "b" * 20 + ".signature_part",
            "-----BEGIN PRIVATE KEY-----\nprivate-body\n-----END PRIVATE KEY-----",
            'access_token="secret with spaces"', "refresh_token='secret with spaces'",
            "Authorization: Bearer bearer-credential.abc",
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertTrue(redaction.has_secret(sample))
                expected = "Authorization: [REDACTED]" if sample.startswith("Authorization:") else "[REDACTED]"
                self.assertEqual(redaction.mask(sample), expected)

    def test_oauth_url_and_json_keep_surrounding_context(self):
        self.assertEqual(redaction.mask("https://example.invalid/cb?code=synthetic-value&state=ok"),
                         "https://example.invalid/cb?[REDACTED]&state=ok")
        self.assertEqual(redaction.mask('{"token": "synthetic value", "ok": true}'),
                         '{"[REDACTED], "ok": true}')
        self.assertEqual(redaction.mask("-----BEGIN PRIVATE KEY-----\nunfinished-body"), "[REDACTED]")

    def test_plain_text_and_commit_links_are_preserved(self):
        for sample in ("Please deploy after the tests pass.", "a" * 100,
                       "https://github.com/owner/repo/commit/" + "abcdef0123" * 4):
            self.assertEqual(redaction.mask(sample), sample)

    def test_hashes_identifiers_codes_and_public_certificates_are_preserved(self):
        samples = [
            Path(__file__).with_name("fixtures").joinpath("nix-lock-update.txt").read_text(),
            "Ab1" * 12,
            "q8Xz3LmN0pRt7Vw2Yb5Kc9Hd4Jf6Gs1/Ae8Uo3Ti5Ly7",
            "Http2ServerConnectionHandlerTest",
            "code=exited", "code=1", "code=oauth-credential",
            "-----BEGIN CERTIFICATE-----\ncertificate-body\n-----END CERTIFICATE-----",
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertFalse(redaction.has_secret(sample))
                self.assertEqual(redaction.mask(sample), sample)

    def test_corpus(self):
        for text, expected in CORPUS:
            with self.subTest(text=text[:80]):
                self.assertEqual(redaction.mask(text), expected)
                self.assertEqual(redaction.has_secret(text), expected != text)
                self.assertEqual(bool(redaction.spans(text)), expected != text)

    def test_reply_sized_inputs_do_not_backtrack_quadratically(self):
        # Replies are at most 8000 characters. Ambiguous optional runs once made
        # "token:" plus 8000 asterisks take seconds; linear matching takes milliseconds.
        n = 8000
        for text in ("token:" + "*" * n + "\n", "token:" + "*" * (n // 2) + " " + "*" * (n // 2),
                     "token:\n" + "*" * n, "token: pending" + "`" * n + "x", "Bearer token" + "." * n + "x",
                     "token:" + " " * n + "\n\n", "token:\n" + " " * n + "\n", "token: https://" + "a" * n + "@",
                     "token=https://" + "a." * (n // 2) + "@", "?sv=1" + "&x" * (n // 2), "?" + "&se=" * (n // 4),
                     "token" + "*" * n + ":", "token:\n" + "- " * (n // 2), "token:\n-" + " " * n + "*" * n,
                     "eyJ-" * (n // 4)):
            with self.subTest(text=text[:20]):
                start = time.perf_counter()
                redaction.has_secret(text)
                redaction.mask(text)
                self.assertLess(time.perf_counter() - start, 1.0)

    def test_long_log_lines_scan_linearly(self):
        # Issue #7: CLI inbox output masks whole legacy fields of any length.
        # Linear matching takes well under a second at 1 MB; quadratic takes minutes.
        for unit in LONG_UNITS:
            text = long_input(unit)
            with self.subTest(unit=unit):
                start = time.perf_counter()
                redaction.has_secret(text)
                redaction.mask(text)
                self.assertLess(time.perf_counter() - start, LONG_LIMIT)

    def test_jwt_spans(self):
        # Exact ranges for the #7 boundary cases; the corpus checks the masks.
        n = len(JWT)
        self.assertEqual(redaction.spans(JWT + "," + JWT), [(0, n), (n + 1, 2 * n + 1)])
        self.assertEqual(redaction.spans("v1." + JWT), [(3, 3 + n)])
        self.assertEqual(redaction.spans("foo-" + JWT), [(4, 4 + n)])
        self.assertEqual(redaction.spans("xeyJ-" + JWT), [(5, 5 + n)])
        self.assertEqual(redaction.spans(JWT_NO_SIGNATURE + " next"), [(0, len(JWT_NO_SIGNATURE))])
        self.assertEqual(redaction.spans("_" + JWT), [])

    def test_jwt_rewrite_matches_the_old_pattern(self):
        # The pre-#7 regex and the linear rewrite (secret in group 1) must agree span for span.
        index = next(i for i, p in enumerate(redaction.PATTERNS) if "eyJ" in p["source"])
        new, group = redaction.SECRET_RES[index], redaction.PATTERNS[index]["group"]
        matched = 0
        for text in [t for t, _ in CORPUS] + jwt_fuzz_samples():
            old_spans = [m.span() for m in OLD_JWT.finditer(text)]
            matched += bool(old_spans)
            with self.subTest(text=text[:80]):
                self.assertEqual([m.span(group) for m in new.finditer(text)], old_spans)
        self.assertGreater(matched, 500)

    def test_groups_end_where_the_match_ends(self):
        # The browser derives a group's start from the match end, so this must hold.
        for pattern, compiled in zip(redaction.PATTERNS, redaction.SECRET_RES):
            if "group" not in pattern:
                continue
            for text in [t for t, _ in CORPUS] + jwt_fuzz_samples(500):
                for m in compiled.finditer(text):
                    with self.subTest(source=pattern["source"][:40], text=text[:80]):
                        self.assertGreaterEqual(m.start(pattern["group"]), m.start())
                        self.assertEqual(m.end(pattern["group"]), m.end())

    def test_issue_example_is_accepted_and_credentials_are_not(self):
        accepted = ["URL for Access Token:\n" + ISSUE_URL, "URL for Access Token: " + ISSUE_URL,
                    "Token: pending", "Access Token: pending"]
        refused = ["access_token=abc123xyz", "password=hunter22", "password = hunter22",
                   'access_token="secret with spaces"']
        for text in accepted:
            self.assertFalse(redaction.has_secret(text), text)
        for text in refused:
            self.assertTrue(redaction.has_secret(text), text)


class SharedDialectTest(unittest.TestCase):
    """PATTERNS must mean the same in Python re and JavaScript RegExp."""

    def test_sources_avoid_constructs_the_engines_read_differently(self):
        for pattern in redaction.PATTERNS:
            with self.subTest(source=pattern["source"]):
                self.assertLessEqual(set(pattern), {"source", "flags", "group"})
                self.assertIn("source", pattern)
                self.assertIn("flags", pattern)
                self.assertLessEqual(set(pattern["flags"]), set("is"))
                self.assertEqual(dialect_problems(pattern["source"]), [])
                with warnings.catch_warnings():
                    warnings.simplefilter("error")
                    compiled = re.compile(pattern["source"])
                if "group" in pattern:
                    # A positive int naming an existing group; bool is an int in Python, so exclude it.
                    self.assertIs(type(pattern["group"]), int)
                    self.assertTrue(1 <= pattern["group"] <= compiled.groups)

    def test_scanner_finds_forbidden_constructs(self):
        for source in ("(?i)x", "(?P<n>x)", "(?#c)", r"\Ax", r"x\Z", "x$", "(?>x)", "x*+", "x++",
                       "x?+", "x{2}+", "(?(1)x)", r"\N{DASH}", r"\sx", r"[\s]", "x{,2}", "(?<n>x)", "é",
                       "[]x]", "[^]x]"):
            with self.subTest(source=source):
                self.assertNotEqual(dialect_problems(source), [])
        self.assertEqual(dialect_problems(r"(?<=[?&])(?!x)(?:[\s\S]|a+?)"), [])
        # The #7 JWT constructs: lookbehind, lookahead, lazy run, capture group.
        self.assertEqual(dialect_problems(r"(?<![a-z-])(?=[a-z]*\.)[a-z]*?(?<![a-z])(eyJ[a-z]*)"), [])

    def test_compiled_with_ascii_and_declared_flags(self):
        self.assertEqual(len(redaction.SECRET_RES), len(redaction.PATTERNS))
        for pattern, compiled in zip(redaction.PATTERNS, redaction.SECRET_RES):
            self.assertEqual(compiled.pattern, pattern["source"])
            self.assertTrue(compiled.flags & re.ASCII)
            self.assertEqual(bool(compiled.flags & re.I), "i" in pattern["flags"])
            self.assertEqual(bool(compiled.flags & re.S), "s" in pattern["flags"])
        # Without re.ASCII, æ would be a word character and \b would fail.
        self.assertEqual(redaction.mask("æsk-" + "b" * 24), "æ[REDACTED]")

    def test_patterns_are_json_serializable(self):
        self.assertEqual(json.loads(json.dumps(redaction.PATTERNS)), redaction.PATTERNS)


DRIVER = """
const mod = require(process.argv[2]);
let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => { input += chunk; });
process.stdin.on("end", () => {
  const corpus = JSON.parse(input);
  process.stdout.write(JSON.stringify(corpus.texts.map((t) => mod.spans(t, corpus.patterns))));
});
"""


TIMING_DRIVER = """
const mod = require(process.argv[2]);
let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => { input += chunk; });
process.stdin.on("end", () => {
  const job = JSON.parse(input);
  const out = job.units.map((unit) => {
    const text = unit.repeat(Math.ceil(job.length / unit.length)).slice(0, job.length);
    const start = process.hrtime.bigint();
    mod.spans(text, job.patterns);
    return Number(process.hrtime.bigint() - start) / 1e9;
  });
  process.stdout.write(JSON.stringify(out));
});
"""


class BrowserParityTest(unittest.TestCase):
    """web/secret-spans.js must highlight exactly the ranges the server rejects."""

    def run_node(self, driver_source, payload):
        # A missing file is a packaging error, not a reason to skip: the Nix
        # check runs against the installed package, which has no node.
        self.assertTrue(SECRET_SPANS_JS.is_file(), f"{SECRET_SPANS_JS} is missing")
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not on PATH")
        with tempfile.TemporaryDirectory() as tmp:
            driver = os.path.join(tmp, "driver.js")
            Path(driver).write_text(driver_source)
            result = subprocess.run(
                [node, driver, str(SECRET_SPANS_JS.resolve())], cwd=tmp, timeout=120,
                input=json.dumps(payload), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_long_inputs_scan_linearly_in_javascript(self):
        # Issue #7, browser side: the same 1 MB shapes under the same bound.
        times = self.run_node(TIMING_DRIVER, {"units": LONG_UNITS, "length": LONG_LENGTH,
                                              "patterns": redaction.PATTERNS})
        for unit, seconds in zip(LONG_UNITS, times):
            with self.subTest(unit=unit):
                self.assertLess(seconds, LONG_LIMIT)

    def test_javascript_group_must_be_a_positive_integer(self):
        texts = ["xab"]
        for group, expected in ((1, [[2, 3]]), (None, [[1, 3]]), (0, [[1, 3]]), (-1, [[1, 3]]),
                                (1.5, [[1, 3]]), ("1", [[1, 3]]), (True, [[1, 3]])):
            pattern = {"source": "a(b)", "flags": ""}
            if group is not None:
                pattern["group"] = group
            with self.subTest(group=group):
                self.assertEqual(self.run_node(DRIVER, {"texts": texts, "patterns": [pattern]}), [expected])

    def test_javascript_jwt_rewrite_matches_the_old_pattern(self):
        # The same equivalence as in Python, inside the browser's engine.
        jwt = [p for p in redaction.PATTERNS if "eyJ" in p["source"]]
        texts = [text for text, _ in CORPUS] + jwt_fuzz_samples()
        new = self.run_node(DRIVER, {"texts": texts, "patterns": jwt})
        old = self.run_node(DRIVER, {"texts": texts, "patterns": [{"source": OLD_JWT.pattern, "flags": ""}]})
        self.assertEqual(len(new), len(texts))
        self.assertGreater(sum(map(bool, old)), 500)
        for text, new_spans, old_spans in zip(texts, new, old):
            with self.subTest(text=text[:80]):
                self.assertEqual(new_spans, old_spans)

    def test_javascript_spans_match_python(self):
        # The fuzz samples exercise "group" and the JWT boundaries in the browser code.
        texts = [text for text, _ in CORPUS] + jwt_fuzz_samples(1000)
        actual = self.run_node(DRIVER, {"texts": texts, "patterns": redaction.PATTERNS})
        for text, js_spans in zip(texts, actual):
            expected = [[utf16(text, s), utf16(text, e)] for s, e in redaction.spans(text)]
            with self.subTest(text=text[:80]):
                self.assertEqual(js_spans, expected)
        self.assertEqual(len(actual), len(texts))


if __name__ == "__main__":
    unittest.main()
