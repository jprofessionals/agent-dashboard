"""#25: the shared text formatter in agent_dashboard/web/text-format.js."""

import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from html import unescape
from pathlib import Path

from agent_dashboard import server

# The installed package, as test_pages does: nix flake check runs the tests
# against the built package, where the repo path does not exist.
WEB = Path(server.__file__).with_name("web")
MODULE = WEB / "text-format.js"

# One Node process per call. Input on stdin: {"mode": ..., ...}. Modes:
# render: [{text, callback}] -> [{html, calls}] or [{error}]
# fences: [text] -> [segments]
# fuzz: [text] -> [[htmlWithCallback, htmlDefault, calls, codeCount]] or [{error}]
# perf: builds the 1 MB inputs here and times render() on each.
# shape: loads the file as a browser script and reports what it exposes.
DRIVER = r"""
const fs = require("fs"), vm = require("vm");
const modulePath = process.argv[2];
const TF = require(modulePath);
const ENT = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;", "`": "&#96;"};
const esc = (s) => s.replace(/[&<>"'`]/g, (c) => ENT[c]);
// Re-emits the whole fence as text, so the only characters render() may drop
// are list markers and the backticks of inline code.
function withCallback(text) {
  const calls = [];
  const html = TF.render(text, {code(seg, i) {
    calls.push([seg.lang, seg.body, i]);
    return '<div class="code" data-k="c' + i + '">' + esc("```" + seg.lang + "\n" + seg.body + "\n```") + "</div>";
  }});
  return {html, calls};
}
const input = JSON.parse(fs.readFileSync(0, "utf8"));
let out;
if (input.mode === "render") {
  out = input.cases.map((c) => {
    try { return c.callback ? withCallback(c.text) : {html: TF.render(c.text), calls: []}; }
    catch (e) { return {error: String(e && e.stack || e)}; }
  });
} else if (input.mode === "fences") {
  out = input.cases.map((t) => TF.fenceSegments(t));
} else if (input.mode === "fuzz") {
  out = input.cases.map((t) => {
    try {
      const a = withCallback(t);
      const codes = TF.fenceSegments(t).filter((s) => s.kind === "code").length;
      return [a.html, TF.render(t), a.calls.map((c) => c[2]), codes];
    } catch (e) { return {error: String(e && e.stack || e), text: t}; }
  });
} else if (input.mode === "perf") {
  const MB = 1 << 20;
  const fill = (unit) => unit.repeat(Math.ceil(MB / unit.length));
  const patterns = {
    "unmatched backtick, one line": "`" + "x".repeat(MB),
    "unmatched backtick per line": fill("x`\n"),
    "backtick runs": fill("``x`"),
    "unmatched fences": fill("```sh\n"),
    "unmatched fence then text": fill("```sh\nx\n"),
    "matched fences": fill("```\nx\n```\n"),
    "50k bullet lines": ("- " + "x".repeat(17) + "\n").repeat(50000),
    "50k numbered lines": ("1. " + "x".repeat(16) + "\n").repeat(50000),
    "list/continuation": fill("- item\n  more\n"),
    "list/paragraph": fill("- a\nb\n"),
    "escapes": fill("<&>\"'`"),
    "spaces then text": " ".repeat(MB) + "x",
    "marker then spaces": "- " + " ".repeat(MB) + "x",
  };
  out = {};
  for (const [name, text] of Object.entries(patterns)) {
    const t0 = process.hrtime.bigint();
    const html = TF.render(text);
    const ms = Number(process.hrtime.bigint() - t0) / 1e6;
    out[name] = {ms, bytes: text.length, li: (html.match(/<li[ >]/g) || []).length};
  }
} else if (input.mode === "shape") {
  const src = fs.readFileSync(modulePath, "utf8");
  const sandbox = {self: {}};
  vm.runInNewContext(src, sandbox);
  const tf = sandbox.self.TextFormat;
  out = {browserKeys: Object.keys(tf || {}).sort(), nodeKeys: Object.keys(TF).sort(),
         types: [typeof (tf && tf.render), typeof (tf && tf.fenceSegments)]};
}
process.stdout.write(JSON.stringify(out));
"""


def node_or_skip(test):
    node = shutil.which("node")
    if node is None:
        test.skipTest("node is not on PATH")
    return node


def run_driver(test, payload, timeout=120):
    node = node_or_skip(test)
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "driver.js").write_text(DRIVER)
        result = subprocess.run([node, "driver.js", str(MODULE.resolve())], cwd=tmp, timeout=timeout,
                                capture_output=True, text=True, input=json.dumps(payload))
    test.assertEqual(result.returncode, 0, result.stderr)
    return json.loads(result.stdout)


def render_many(test, texts, callback=False):
    out = run_driver(test, {"mode": "render", "cases": [{"text": t, "callback": callback} for t in texts]})
    for text, r in zip(texts, out):
        test.assertNotIn("error", r, f"render({text!r}) threw: {r.get('error')}")
    return out


# Tags render() may emit, the attributes each may carry, and where each may sit.
# "div" with class/data-k is the test callback's stand-in for a page's code block.
TAG = re.compile(r'<(/?)([a-z]+)((?: [a-z-]+="[^"<>]*")*)>')
ATTR = re.compile(r' ([a-z-]+)="([^"<>]*)"')
TOP_LEVEL = {"p", "ul", "ol", "pre", "div"}
PARENTS = {"li": {"ul", "ol"}, "code": {"p", "li", "pre"}}
ATTRS = {"li": {"value": re.compile(r"^\d{1,3}$")},
         "div": {"class": re.compile(r"^code$"), "data-k": re.compile(r"^c\d+$")}}


def check_markup(html):
    """T1: allowed tags and attributes, proper nesting, no text between block tags."""
    stack, pos = [], 0
    for m in TAG.finditer(html):
        between = html[pos:m.start()]
        if between and (not stack or stack[-1] in ("ul", "ol")):
            return f"text {between!r} outside a text container"
        pos = m.end()
        closing, name, attrs = m.group(1), m.group(2), m.group(3)
        if closing:
            if attrs or not stack or stack[-1] != name:
                return f"unbalanced </{name}>"
            stack.pop()
            continue
        parent = stack[-1] if stack else None
        if name in TOP_LEVEL:
            if parent is not None:
                return f"<{name}> nested in <{parent}>"
        elif name in PARENTS:
            if parent not in PARENTS[name]:
                return f"<{name}> inside <{parent}>"
        else:
            return f"tag <{name}> not allowed"
        allowed = ATTRS.get(name, {})
        for a, v in ATTR.findall(attrs):
            if a not in allowed or not allowed[a].match(v):
                return f"attribute {a}={v!r} on <{name}>"
            if name == "li" and a == "value" and parent != "ol":
                return "value on a bullet item"
        if name == "li" and parent == "ol" and "value=" not in attrs:
            return "numbered item without value"
        stack.append(name)
    if stack:
        return f"unclosed {stack}"
    if html[pos:]:
        return f"trailing text {html[pos:]!r}"
    if "<" in TAG.sub("", html) or ">" in TAG.sub("", html):
        return "stray < or > after removing allowed tags"
    return None


# Contract markers, ASCII digits only (JavaScript's \d is ASCII, Python's is not).
MARKER = re.compile(r"[ \t]{0,3}(?:[-*]|[0-9]{1,3}[.)])[ \t]+")
FENCE_OPEN = re.compile(r"```([A-Za-z0-9_+-]*)\s*\Z")
FENCE_CLOSE = re.compile(r"```\s*\Z")
BLOCK_END = re.compile(r"</(?:p|li|div|pre)>")


def expected_lines(text):
    """The input's displayed lines, from the contract alone: fences split as
    in #24 and re-emitted whole by the test callback (strict), prose split on
    any line ending, blank prose lines dropped, one leading marker stripped."""
    lines, out, prose, i = text.replace("\r\n", "\n").split("\n"), [], [], 0

    def flush():
        for line in re.sub(r"\r\n?", "\n", "\n".join(prose)).split("\n") if prose else []:
            if line.strip():
                m = MARKER.match(line)
                out.append((line[m.end():] if m else line, False))
        prose.clear()

    while i < len(lines):
        opened = FENCE_OPEN.match(lines[i])
        if opened:
            j = next((j for j in range(i + 1, len(lines)) if FENCE_CLOSE.match(lines[j])), None)
            if j is not None:
                flush()
                out.extend((line, True) for line in ["```" + opened.group(1), *lines[i + 1:j], "```"])
                i = j + 1
                continue
            prose.extend(lines[i:])
            break
        prose.append(lines[i])
        i += 1
    flush()
    return out


def rendered_lines(html):
    """Each closed block ends a line; newlines inside a block are kept."""
    text = unescape(TAG.sub("", BLOCK_END.sub("\n", html)))
    return text.split("\n")[:-1] if text else []


def check_no_loss(text, html):
    """T2: with fences re-emitted by the callback, every displayed line keeps
    all its non-whitespace characters in order. The only losses allowed are
    the list marker at the start of a prose line and an even number of
    backticks on a prose line (matched inline code)."""
    want, got = expected_lines(text), rendered_lines(html)
    if len(want) != len(got):
        return f"{len(want)} lines expected, {len(got)} rendered"
    for n, ((src, strict), out) in enumerate(zip(want, got)):
        src = [c for c in src if not c.isspace()]
        out = [c for c in out if not c.isspace()]
        if strict:
            if src != out:
                return f"fence line {n} changed"
            continue
        k = 0
        for c in src:
            if k < len(out) and out[k] == c:
                k += 1
            elif c != "`":
                return f"line {n} lost {c!r}"
        if k != len(out):
            return f"line {n} has characters the input lacks"
        if (len(src) - len(out)) % 2:
            return f"line {n} lost an odd number of backticks"
    return None


TWO_LINE = 'gh api -X PUT "repos/acme/x/branches/main/protection" \\\n  -f \'required_status_checks[strict]=true\' | jq \'.url\' # $HOME'
R0003 = ("Bugreport:\nThe board gets hard to read when many tasks sit under \"waiting for others\". "
         "Each needs a clear explanation:\n* who / what are we waiting for?\n* can we speed it up?\n* when is it expected?")


class CheckerTest(unittest.TestCase):
    """The T1/T2 checkers reject what they exist to catch."""

    def test_markup_checker(self):
        self.assertIsNone(check_markup('<p>a <code>b</code></p><ol><li value="3">x</li></ol>'))
        for bad in ('<a href="x">y</a>', "<p>a</p>\n<p>b</p>", "<ul> <li>a</li></ul>", "<p><p>a</p></p>",
                    "<li>a</li>", '<ul><li value="2">a</li></ul>', "<ol><li>a</li></ol>", '<p class="x">a</p>',
                    '<ol><li value="1234">a</li></ol>', "<p>a<b</p>", "<p>a", "<p onclick=\"x\">a</p>"):
            with self.subTest(html=bad):
                self.assertIsNotNone(check_markup(bad))

    def test_no_loss_checker(self):
        self.assertIsNone(check_no_loss("- a `b`", "<ul><li>a <code>b</code></li></ul>"))
        self.assertIsNotNone(check_no_loss("a b", "<p>a</p>"))
        self.assertIsNotNone(check_no_loss("ab", "<p>ba</p>"))
        self.assertIsNotNone(check_no_loss("<x>", "<p>x</p>"))
        self.assertIsNotNone(check_no_loss("a`", "<p>a</p>"))
        # Marker characters may vanish only as the leading marker of a line.
        self.assertIsNotNone(check_no_loss("a-b", "<p>ab</p>"))
        self.assertIsNotNone(check_no_loss("1.5", "<p>15</p>"))
        self.assertIsNotNone(check_no_loss("x\n- a-b", "<p>x</p><ul><li>ab</li></ul>"))
        self.assertIsNone(check_no_loss("- a", "<ul><li>a</li></ul>"))
        self.assertIsNone(check_no_loss("3) b", '<ol><li value="3">b</li></ol>'))
        self.assertIsNone(check_no_loss("intro\n  - a\n\n12. b", '<p>intro</p><ul><li>a</li></ul><ol><li value="12">b</li></ol>'))
        # Backticks vanish only in even numbers per line, never across lines.
        self.assertIsNotNone(check_no_loss("`a\nb`", "<p>a\nb</p>"))
        self.assertIsNone(check_no_loss("`a``b`", "<p><code>a</code><code>b</code></p>"))
        # Line structure and fences are checked too.
        self.assertIsNotNone(check_no_loss("a\nb", "<p>ab</p>"))
        self.assertIsNone(check_no_loss("```sh\n- x\n```", '<div class="code" data-k="c0">```sh\n- x\n```</div>'))
        self.assertIsNotNone(check_no_loss("```sh\n- x\n```", '<div class="code" data-k="c0">```sh\nx\n```</div>'))


class ModuleShapeTest(unittest.TestCase):
    def test_exposes_fence_segments_and_render(self):
        out = run_driver(self, {"mode": "shape"})
        self.assertEqual(out["browserKeys"], ["fenceSegments", "render"])
        self.assertEqual(out["nodeKeys"], ["fenceSegments", "render"])
        self.assertEqual(out["types"], ["function", "function"])

    def test_source_is_csp_safe(self):
        src = MODULE.read_text(encoding="utf-8")
        for pattern in (r"\beval\s*\(", r"new\s+Function", r"innerHTML", r"document\.", r"\bon[a-z]+\s*=\s*['\"]"):
            self.assertNotRegex(src, pattern)
        # The pages' fenceSegments test locates the function the same way.
        self.assertRegex(src, re.compile(r"^function fenceSegments\(text\)\{\n.*?\n\}$", re.S | re.M))


class FenceSegmentsTest(unittest.TestCase):
    """The #24 fixtures from tests/test_pages.py FencedCodeTest, copied rather
    than imported: the pages tests are being rewritten in parallel and the
    expected values live inside a test method."""

    def test_matches_issue_24_expectations(self):
        text = lambda t: {"kind": "text", "text": t}
        code = lambda lang, body: {"kind": "code", "lang": lang, "body": body}
        expected = {
            "plain text\nsecond line": [text("plain text\nsecond line")],
            "Run:\n```sh\necho hi\n```\nthen check.": [text("Run:"), code("sh", "echo hi"), text("then check.")],
            "```\nno info string\n```": [code("", "no info string")],
            "a\n```bash\none\n```\nbetween\n```\ntwo\n```\nz":
                [text("a"), code("bash", "one"), text("between"), code("", "two"), text("z")],
            "before\n```sh\nnever closed\nstill prose": [text("before\n```sh\nnever closed\nstill prose")],
            "```sh\nbody\n\n```\n": [code("sh", "body\n")],
            "```sh\n" + TWO_LINE + "\n```": [code("sh", TWO_LINE)],
            "x\r\n```sh \r\nline1\r\nline2\r\n```\r\ny": [text("x"), code("sh", "line1\nline2"), text("y")],
            "````\nfour backticks\n````": [text("````\nfour backticks\n````")],
            "```sh\nbody\n``` not a close\n```": [code("sh", "body\n``` not a close")],
            "": [],
        }
        fixtures = list(expected)
        got = dict(zip(fixtures, run_driver(self, {"mode": "fences", "cases": fixtures})))
        for fixture, segs in expected.items():
            with self.subTest(fixture=fixture):
                self.assertEqual(got[fixture], segs)


class RenderShapeTest(unittest.TestCase):
    """T7 and the exact markup the pages build on."""

    CASES = {
        # r-0003: an intro paragraph, then a list that starts with no blank line.
        R0003: "<p>Bugreport:\nThe board gets hard to read when many tasks sit under &quot;waiting for others&quot;. "
               "Each needs a clear explanation:</p><ul><li>who / what are we waiting for?</li>"
               "<li>can we speed it up?</li><li>when is it expected?</li></ul>",
        "3. a\n5. b": '<ol><li value="3">a</li><li value="5">b</li></ol>',
        "1) a\n2) b": '<ol><li value="1">a</li><li value="2">b</li></ol>',
        "007. x": '<ol><li value="7">x</li></ol>',
        "1. a\n\n2. b": '<ol><li value="1">a</li></ol><ol><li value="2">b</li></ol>',
        # Hard-wrapped bullet: the indented line continues the item.
        "- first line\n  wraps here\n- second": "<ul><li>first line\nwraps here</li><li>second</li></ul>",
        "- a\n\tb": "<ul><li>a\nb</li></ul>",
        # Legacy indented plain text keeps its leading spaces.
        "Steps:\n    run it\n  then this": "<p>Steps:\n    run it\n  then this</p>",
        "  indented first": "<p>  indented first</p>",
        "para one\n\npara two": "<p>para one</p><p>para two</p>",
        "- a\nnext": "<ul><li>a</li></ul><p>next</p>",
        "- a\n\n- b": "<ul><li>a</li></ul><ul><li>b</li></ul>",
        "1. a\n- b": '<ol><li value="1">a</li></ol><ul><li>b</li></ul>',
        "- a\n  - sub": "<ul><li>a</li><li>sub</li></ul>",
        "- a\n    - deep": "<ul><li>a\n- deep</li></ul>",
        "* * *": "<ul><li>* *</li></ul>",
        "-\tx": "<ul><li>x</li></ul>",
        "\t- x": "<ul><li>x</li></ul>",
        "- ": "<ul><li></li></ul>",
        "-": "<p>-</p>",
        "-foo": "<p>-foo</p>",
        "*bold* text": "<p>*bold* text</p>",
        "- a": "<p>- a</p>",
        "2024. x": "<p>2024. x</p>",
        # CRLF and lone CR are newlines for display.
        "intro\r\n- a\r\n- b\r\n\r\nend": "<p>intro</p><ul><li>a</li><li>b</li></ul><p>end</p>",
        "a\rb": "<p>a\nb</p>",
        " \n\t\n ": "",
        "": "",
        # Inline code: single backticks on one line.
        "x `y` z": "<p>x <code>y</code> z</p>",
        "run `ls now": "<p>run &#96;ls now</p>",
        "``a``": "<p>&#96;&#96;a&#96;&#96;</p>",
        "`a\nb`": "<p>&#96;a\nb&#96;</p>",
        "`a```b`": "<p><code>a</code>&#96;&#96;b&#96;</p>",
        "- run `rm -rf \"$x\" <y>`": "<ul><li>run <code>rm -rf &quot;$x&quot; &lt;y&gt;</code></li></ul>",
        # Unmatched fence stays prose.
        "before\n```sh\nnever closed": "<p>before\n&#96;&#96;&#96;sh\nnever closed</p>",
        # Fences without a callback.
        "Run:\n```sh\necho <hi>\n```\nthen": "<p>Run:</p><pre><code>echo &lt;hi&gt;</code></pre><p>then</p>",
        # Everything else is literal.
        "- <img src=x onerror=alert(1)>\n- <script>alert(1)</script>":
            "<ul><li>&lt;img src=x onerror=alert(1)&gt;</li><li>&lt;script&gt;alert(1)&lt;/script&gt;</li></ul>",
        "token: [REDACTED]": "<p>token: [REDACTED]</p>",
        "- token: [REDACTED]": "<ul><li>token: [REDACTED]</li></ul>",
        "&lt;script&gt;": "<p>&amp;lt;script&amp;gt;</p>",
        "javascript:alert(1)": "<p>javascript:alert(1)</p>",
        "[x](javascript:alert(1)) https://example.org": "<p>[x](javascript:alert(1)) https://example.org</p>",
        "# Heading\n> quote\n**b** _e_": "<p># Heading\n&gt; quote\n**b** _e_</p>",
        "it's \"quoted\" & `x`y": "<p>it&#39;s &quot;quoted&quot; &amp; <code>x</code>y</p>",
    }

    def test_exact_markup(self):
        texts = list(self.CASES)
        for text, r in zip(texts, render_many(self, texts)):
            with self.subTest(text=text):
                self.assertEqual(r["html"], self.CASES[text])
                self.assertIsNone(check_markup(r["html"]))
                self.assertNotIn("<a", r["html"])

    def test_null_and_non_string_input(self):
        out = run_driver(self, {"mode": "render", "cases": [{"text": None, "callback": False},
                                                            {"text": 5, "callback": False}]})
        self.assertEqual([r["html"] for r in out], ["", "<p>5</p>"])

    def test_code_callback_gets_segment_and_index(self):
        text = "a\n```sh\none\n```\nb\n```\ntwo\n```"
        (r,) = render_many(self, [text], callback=True)
        self.assertEqual(r["calls"], [["sh", "one", 0], ["", "two", 1]])
        self.assertEqual(r["html"], '<p>a</p><div class="code" data-k="c0">&#96;&#96;&#96;sh\none\n&#96;&#96;&#96;</div>'
                                    '<p>b</p><div class="code" data-k="c1">&#96;&#96;&#96;\ntwo\n&#96;&#96;&#96;</div>')

    def test_lone_cr_does_not_shift_code_indexes(self):
        # A lone CR is not a line break for fenceSegments, which the Copy path
        # runs on the raw field; render() must find the same blocks.
        text = "```sh\recho\r```\n```\nx\n```"
        (r,) = render_many(self, [text], callback=True)
        self.assertEqual(r["calls"], [["", "x", 0]])
        self.assertTrue(r["html"].startswith("<p>&#96;&#96;&#96;sh\necho\n&#96;&#96;&#96;</p>"))

    def test_unmatched_fence_inside_message_keeps_text(self):
        text = "Please run:\n- step one\n```sh\nmake <all>\n- still here"
        (r,) = render_many(self, [text], callback=True)
        self.assertEqual(r["calls"], [])
        self.assertIsNone(check_markup(r["html"]))
        self.assertIsNone(check_no_loss(text, r["html"]))
        self.assertEqual(r["html"], "<p>Please run:</p><ul><li>step one</li></ul>"
                                    "<p>&#96;&#96;&#96;sh\nmake &lt;all&gt;</p><ul><li>still here</li></ul>")


class FuzzTest(unittest.TestCase):
    """T1, T2 and T3: deterministic fuzz, one Node process for all cases."""

    SEED = 25
    COUNT = 20000
    CHARS = ["-", "*", "1", "2", ".", ")", "`", " ", "\t", "\n", "\r", "<", ">", "&", '"', "'", " ", "a", "b"]
    TOKENS = CHARS + ["```", "```sh", "``", "- ", "* ", "1. ", "12) ", "  ", "\r\n", "\n\n", "<b>", "&lt;",
                      "[REDACTED]", "javascript:", "    "]

    def cases(self):
        rng = random.Random(self.SEED)
        out = []
        for n in range(self.COUNT):
            pool = self.CHARS if n % 2 else self.TOKENS
            out.append("".join(rng.choice(pool) for _ in range(rng.randint(0, 40))))
        return out

    def test_fuzz(self):
        cases = self.cases()
        results = run_driver(self, {"mode": "fuzz", "cases": cases}, timeout=300)
        self.assertEqual(len(results), len(cases))
        failures = []
        for text, r in zip(cases, results):
            if isinstance(r, dict):
                failures.append((text, "threw: " + r["error"]))
                continue
            with_cb, default, indexes, codes = r
            problem = (check_markup(with_cb) or check_markup(default) or check_no_loss(text, with_cb)
                       or (None if indexes == list(range(codes)) else f"code indexes {indexes} for {codes} blocks"))
            if problem:
                failures.append((text, problem))
        self.assertEqual(failures[:5], [], f"{len(failures)} of {len(cases)} fuzz cases failed")


class TimeBoundTest(unittest.TestCase):
    """T4: 1 MB hostile input renders in under 5 s, each pattern on its own."""

    def test_one_megabyte_patterns(self):
        out = run_driver(self, {"mode": "perf"}, timeout=300)
        width = max(map(len, out))
        lines = [f"  {name.ljust(width)}  {r['ms']:8.1f} ms  {r['bytes']:>8} bytes" for name, r in out.items()]
        print("\ntext-format.js render() timings:\n" + "\n".join(lines), file=sys.stderr)
        for name, r in out.items():
            with self.subTest(pattern=name):
                self.assertGreaterEqual(r["bytes"], 1_000_000)
                self.assertLess(r["ms"], 5000)
        self.assertEqual(out["50k bullet lines"]["li"], 50000)
        self.assertEqual(out["50k numbered lines"]["li"], 50000)


if __name__ == "__main__":
    unittest.main()
