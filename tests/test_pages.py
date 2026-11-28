import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from html import unescape
from pathlib import Path

from agent_dashboard import config, redaction, server, validate
from tests import test_server

WEB = Path(server.__file__).with_name("web")
SKILL_MD = Path(server.__file__).with_name("skill") / "SKILL.md"

COPY_DRIVER = """
const copy = require(process.argv[2]);
let input = "";
process.stdin.on("data", (c) => { input += c; });
process.stdin.on("end", () => {
  process.stdout.write(JSON.stringify(JSON.parse(input).map((ctx) => copy.terminalText(ctx))));
});
"""


PI_DRIVER = """
// Load project-info.js against a minimal DOM stub and print rendered HTML per case.
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const listeners = {};
global.window = global;
global.document = {activeElement: null, addEventListener(t, f) { (listeners[t] = listeners[t] || []).push(f); }};
global.scrollY = 0;
global.scrollTo = () => {};
eval(src);
const ta = {value: "", selectionStart: 0, selectionEnd: 0, focus() {}, setSelectionRange() {}, scrollIntoView() {}};
function el() {
  return {innerHTML: "", querySelectorAll: () => [], contains: () => true,
          querySelector(sel) { return sel.indexOf('data-pi-f="ta"') >= 0 && this.innerHTML.indexOf('data-pi-f="ta"') >= 0 ? ta : null; }};
}
const out = {};
function show(name, info, opts) { const e = el(); window.ProjectInfo.render(e, info, opts); out[name] = e.innerHTML; }
function fire(type, target) { (listeners[type] || []).forEach(f => f({target, preventDefault() {}})); }
function button(act, card) {
  const b = {disabled: false, getAttribute(k) { return {"data-pi-act": act, "data-pi-card": card, "data-pi-i": "0"}[k]; }};
  return {closest: () => b};
}
const base = {dashboardId: "acme/project-info", role: "orch<b>", goal: "g", permission: "write", unacked: 0};
show("none", null, {});
show("unpublished", Object.assign({}, base, {cards: null}), {});
show("invalid", Object.assign({}, base, {error: "bad <x>"}), {});
show("deliv-null", Object.assign({}, base, {cards: [], delivery: null}), {agentState: true});
show("deliv-delivered-unacked", Object.assign({}, base, {cards: [], unacked: 2, delivery: {state: "delivered", reason: ""}}), {agentState: true});
show("deliv-starting", Object.assign({}, base, {cards: [], delivery: {state: "starting", reason: ""}}), {agentState: true});
show("deliv-proto", Object.assign({}, base, {cards: [], delivery: {state: "constructor", reason: ""}}), {agentState: true});
const card = {
  id: "constructor", title: "T\\"><img src=x onerror=alert(1)>", summary: "s",
  context: {"k\\"<": "v<script>"},
  links: [{label: "L", url: "javascript:alert(1)"}, {label: "R", url: "//evil.example/x"},
          {label: "ok", url: "https://a.example/p?q=\\"x"}, {label: "rel", url: "/d/x/"}],
  commands: [{label: "c", command: "toString"}, {label: "d", command: "echo </code><script>"}],
  verified: {at: "2026-10-20T14:02:00+02:00", scope: "s", of: ["toString"], context: {}},
  artifacts: [{dashboardId: "acme/project-info", name: "n", revision: "a".repeat(64), title: "A"}],
};
const info = Object.assign({}, base, {cards: [card], coverage: {constructor: {toString: {state: "verified", reason: null}}}});
show("card", info, {agentState: true, canAsk: true});
show("card-reader", Object.assign({}, info, {permission: "read"}), {canAsk: false});
// Draft flow on the overview composer.
const two = Object.assign({}, base, {cards: [{id: "a", title: "Card A", summary: "s"}, {id: "b", title: "Card B", summary: "s"}], coverage: {}});
const host = el();
window.ProjectInfo.render(host, two, {canAsk: true});
fire("click", button("ask", "a"));
ta.value = "question about A";
fire("input", Object.assign({}, ta, {getAttribute: () => "ta"}));
window.ProjectInfo.render(host, null, {});
out["gap"] = host.innerHTML;
ta.value = "";
window.ProjectInfo.render(host, two, {canAsk: true});
out["after-gap"] = host.innerHTML;
out["draft-after-gap"] = ta.value;
fire("click", button("ask", "b"));
out["after-ask-b"] = host.innerHTML;
const m = /Regarding <b>([a-z]+) ·/.exec(host.innerHTML);
out["ctx-after-ask-b"] = m ? m[1] : null;
process.stdout.write(JSON.stringify(out));
"""


FENCE_DRIVER = """
// Run the shared fenceSegments (text-format.js) on the fixtures.
const tf = require(process.argv[2]);
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(input.fixtures.map((t) => tf.fenceSegments(t))));
"""

# Loads the whole page script against a stub DOM with fetch, the clipboard and
# timers stubbed, so the real render and click paths run. Shared by both pages.
# text-format.js runs first in the same context, as the pages' script tags do.
# PAGE_LAST_VISIT sets the stored last visit; a POST answers 422 (a refusal).
PAGE_STUB = """
const fs = require("fs"), vm = require("vm");
const src = fs.readFileSync(process.argv[2], "utf8");
const state = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const refusal = {status: 422, ok: false, text: () => Promise.resolve(JSON.stringify({error: "looks like a secret", field: "text", patterns: []}))};
const listeners = {}, els = {}, copied = [], selected = [], intervals = [], focused = [];
let clipboardOk = true;
function stub(id) {
  return {id: id || "", innerHTML: "", textContent: "", className: "", hidden: false, style: {}, value: "",
    dataset: {}, classList: {toggle() {}, add() {}, remove() {}, contains() { return false; }}, children: {},
    querySelector(sel) { return this.children[sel] || (this.children[sel] = stub()); },
    querySelectorAll() { return []; }, getAttribute() { return null; }, setAttribute() {},
    appendChild() {}, removeChild() {}, focus() {}, select() {}, scrollIntoView() {},
    scrollTop: 0, getBoundingClientRect() { return {top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0}; }};
}
function byId(id) { return els[id] || (els[id] = stub(id)); }
// Nodes for every value of one attribute in the HTML rendered so far, so a
// lookup finds an element only if the page really rendered it.
function rendered(attr) {
  const html = [], out = [];
  const walk = (e) => { html.push(e.innerHTML); Object.values(e.children).forEach(walk); };
  Object.values(els).forEach(walk);
  html.join("").replace(new RegExp(" " + attr + '="([^"]*)"', "g"), (_, v) => {
    out.push({id: attr + "=" + v, tagName: "", getAttribute: (k) => (k === attr ? v : null), focus() { focused.push(this.id); }});
  });
  return out;
}
const ctx = {
  console, URL, URLSearchParams, AbortSignal,
  // Long timers (copy-state reset, request abort) never fire during the test.
  // Intervals never fire on their own; a driver may call one (such as poll) by hand.
  setTimeout: (f, ms) => (ms >= 1000 ? 0 : setTimeout(f, ms)), clearTimeout, setInterval: (f, ms) => { intervals.push({f, ms}); return 0; },
  location: {pathname: process.argv[4], search: "", hash: state.hash || "", href: "http://127.0.0.1:1" + process.argv[4], origin: "http://127.0.0.1:1"},
  localStorage: {getItem() { return process.env.PAGE_LAST_VISIT || null; }, setItem() {}}, sessionStorage: {removeItem() {}},
  history: {replaceState() {}}, matchMedia: () => ({matches: false}), scrollY: 0, scrollTo() {}, innerHeight: 720,
  navigator: {clipboard: {writeText(t) { copied.push(t); return clipboardOk ? Promise.resolve() : Promise.reject(new Error("blocked")); }}},
  getSelection: () => ({removeAllRanges() {}, addRange(r) { selected.push(r.node); }}),
  document: {activeElement: null, head: stub(), body: stub(), title: "",
    getElementById: byId,
    querySelector(sel) {
      const m = /^code\\[data-code="([^"]*)"\\]$/.exec(sel);
      if (m) return rendered("data-code").find((n) => n.getAttribute("data-code") === m[1]) || null;
      return byId("qs:" + sel);
    },
    querySelectorAll(sel) { return sel === "[data-f]" ? rendered("data-f") : []; },
    createElement() { return stub(); }, execCommand() { return false; },
    createRange() { return {selectNodeContents(n) { this.node = n.id; }}; },
    addEventListener(t, f) { (listeners[t] = listeners[t] || []).push(f); }},
  fetch(url, opts) {
    if (opts && opts.method === "POST") return Promise.resolve(refusal);
    return Promise.resolve({status: 200, ok: true, json: () => Promise.resolve(state)});
  },
};
// Window listeners (hashchange) are kept apart from document ones.
ctx.window = ctx; ctx.addEventListener = (t, f) => { (listeners["window:" + t] = listeners["window:" + t] || []).push(f); };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[5], "utf8"), ctx);
vm.runInContext(src, ctx);
const tick = () => new Promise((r) => setTimeout(r, 20));
function click(attrs, dataset) {
  const b = {disabled: false, dataset: dataset || {}, getAttribute: (k) => (k in attrs ? attrs[k] : null)};
  (listeners.click || []).forEach((f) => f({target: {closest: () => b}}));
}
"""

DASHBOARD_DRIVER = PAGE_STUB + """
const queue = () => byId("q").children[".body"].innerHTML;
(async () => {
  const out = {};
  await tick();
  out.initial = queue();
  click({"data-act": "copycode", "data-id": "P1", "data-k": "i1"});
  await tick();
  out.afterCopy = queue();
  click({"data-act": "copyinstr", "data-id": "P1"});
  click({"data-act": "details", "data-id": "P1"});
  await tick();
  out.details = queue();
  click({"data-act": "copycode", "data-id": "P1", "data-k": "d0"});
  click({"data-act": "copycode", "data-id": "P1", "data-k": "i9"});
  await tick();
  clipboardOk = false;
  click({"data-act": "copycode", "data-id": "P1", "data-k": "i0"});
  await tick();
  out.afterFail = queue();
  clipboardOk = true;
  click({"data-act": "copycode", "data-id": "L1", "data-k": "i0"});
  await tick();
  out.copied = copied;
  out.selected = selected;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""

INTERVIEW_DRIVER = PAGE_STUB + """
(async () => {
  const out = {};
  await tick();
  out.initial = byId("focus").innerHTML;
  click({}, {action: "copycode", k: "i0"});
  await tick();
  out.afterCopy = byId("focus").innerHTML;
  out.selectedAfterCopy = selected.slice();
  clipboardOk = false;
  click({}, {action: "copycode", k: "i0"});
  await tick();
  out.afterFail = byId("focus").innerHTML;
  out.copied = copied;
  out.selected = selected;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""

# The stub's classList is a no-op; record the classes #blockers gets instead.
BLOCKERS_STUB = PAGE_STUB + """
const blockerClasses = new Set(), blockers = byId("blockers"), panelOrder = [byId("p-stuck"), byId("p-waiting")];
const moved = [];
let moves = 0, renders = 0;
blockers.classList = {
  toggle(c, on) { if (c === "solo") renders++; if (on === undefined ? !blockerClasses.has(c) : on) blockerClasses.add(c); else blockerClasses.delete(c); },
  add(c) { blockerClasses.add(c); }, remove(c) { blockerClasses.delete(c); }, contains(c) { return blockerClasses.has(c); }};
// Child order as in dashboard.html, so DOM reordering is observable. The stub
// has no real focus; recording which node moves shows whether a panel (and
// any focus inside it) was ever detached.
Object.defineProperty(blockers, "firstElementChild", {get: () => panelOrder[0]});
function place(n, ref) {
  moves++; moved.push(n.id); panelOrder.splice(panelOrder.indexOf(n), 1);
  panelOrder.splice(ref ? panelOrder.indexOf(ref) : panelOrder.length, 0, n);
}
blockers.insertBefore = place;
blockers.appendChild = (n) => place(n, null);
const snap = () => ({order: panelOrder.map((e) => e.id), blockers: Array.from(blockerClasses).sort(), moves, moved: moved.slice()});
"""

WAITING_DRIVER = BLOCKERS_STUB + """
(async () => {
  await tick();
  const sec = byId("p-waiting"), loadMoves = moves, loadRenders = renders;
  // Two more renders with the stuck state unchanged (as polling would do).
  click({"data-act": "allevents"});
  click({"data-act": "allevents"});
  await tick();
  process.stdout.write(JSON.stringify({html: sec.children[".body"].innerHTML, count: sec.children["h2 .n"].textContent,
                                       blockers: Array.from(blockerClasses).sort(), order: panelOrder.map((e) => e.id),
                                       moves: loadMoves, rerenderMoves: moves - loadMoves, rerenders: renders - loadRenders,
                                       moved}));
})().catch((e) => { console.error(e); process.exit(1); });
"""

# One page session: the served state changes between real poll() calls.
FLIP_DRIVER = BLOCKERS_STUB + """
(async () => {
  const out = [];
  await tick();
  out.push(snap());
  const poll = intervals.find((i) => i.ms === 10000).f, base = state.status;
  for (const stuck of [[{id: "B1", what: "CI is red", waitingOn: "infra"}], "same", []]) {
    if (stuck !== "same") state.status = Object.assign({}, base, {stuck});
    poll();
    await tick();
    out.push(snap());
  }
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""

TWO_LINE = 'gh api -X PUT "repos/acme/x/branches/main/protection" \\\n  -f \'required_status_checks[strict]=true\' | jq \'.url\' # $HOME'
HOSTILE = "<img src=x onerror=alert(1)>"
# Far taller than the 22em on-screen cap of a code block.
LONG = "\n".join(f"echo line {i} | tee -a /tmp/out.log" for i in range(1, 61))
REVISION = "a" * 64


def node_or_skip(test):
    node = shutil.which("node")
    if node is None:
        test.skipTest("node is not on PATH")
    return node


def run_page(test, page, state, path, driver, last_visit=None):
    node = node_or_skip(test)
    env = dict(os.environ)
    env.pop("PAGE_LAST_VISIT", None)
    if last_visit:
        env["PAGE_LAST_VISIT"] = last_visit
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "driver.js").write_text(driver)
        Path(tmp, "state.json").write_text(json.dumps(state))
        result = subprocess.run([node, "driver.js", str((WEB / page).resolve()), "state.json", path,
                                 str((WEB / "text-format.js").resolve())],
                                cwd=tmp, timeout=60, capture_output=True, text=True, env=env)
    test.assertEqual(result.returncode, 0, result.stderr)
    return json.loads(result.stdout)


def article(html, card_id):
    m = re.search(r'<article [^>]*data-card="' + re.escape(card_id) + r'">.*?</article>', html, re.S)
    assert m, f"card {card_id} not rendered"
    return m.group(0)


def code_texts(html):
    return [unescape(m) for m in re.findall(r"<pre><code[^>]*>(.*?)</code></pre>", html, re.S)]


class FencedCodeTest(unittest.TestCase):
    """#24: fenced commands in instructions and detail get their own Copy button."""

    FIXTURES = [
        "plain text\nsecond line",
        "Run:\n```sh\necho hi\n```\nthen check.",
        "```\nno info string\n```",
        "a\n```bash\none\n```\nbetween\n```\ntwo\n```\nz",
        "before\n```sh\nnever closed\nstill prose",
        "```sh\nbody\n\n```\n",
        "```sh\n" + TWO_LINE + "\n```",
        "x\r\n```sh \r\nline1\r\nline2\r\n```\r\ny",
        "````\nfour backticks\n````",
        "```sh\nbody\n``` not a close\n```",
        "",
    ]

    def segments(self):
        node = node_or_skip(self)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "driver.js").write_text(FENCE_DRIVER)
            result = subprocess.run([node, "driver.js", str((WEB / "text-format.js").resolve())], cwd=tmp,
                                    timeout=60, capture_output=True, text=True,
                                    input=json.dumps({"fixtures": self.FIXTURES}))
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_both_pages_load_the_single_source(self):
        # #25: fenceSegments lives only in text-format.js, loaded before each page script.
        for page, script in (("dashboard.html", "dashboard.js"), ("interview.html", "interview.js")):
            with self.subTest(page=page):
                html = (WEB / page).read_text(encoding="utf-8")
                self.assertEqual(html.count('<script src="/static/text-format.js"></script>'), 1)
                self.assertLess(html.index("/static/text-format.js"), html.index("/static/" + script))
                src = (WEB / script).read_text(encoding="utf-8")
                self.assertNotRegex(src, r"function\s+fenceSegments\b")
                self.assertIn("window.TextFormat.fenceSegments(", src)
                self.assertIn("window.TextFormat.render(", src)
        self.assertIn("text-format.js", server.STATIC)

    def test_parser_parity_and_semantics(self):
        got = dict(zip(self.FIXTURES, self.segments()))
        text = lambda t: {"kind": "text", "text": t}
        code = lambda lang, body: {"kind": "code", "lang": lang, "body": body}
        expected = {
            "plain text\nsecond line": [text("plain text\nsecond line")],
            "Run:\n```sh\necho hi\n```\nthen check.": [text("Run:"), code("sh", "echo hi"), text("then check.")],
            "```\nno info string\n```": [code("", "no info string")],
            "a\n```bash\none\n```\nbetween\n```\ntwo\n```\nz":
                [text("a"), code("bash", "one"), text("between"), code("", "two"), text("z")],
            # An unclosed fence is prose, including the fence line itself.
            "before\n```sh\nnever closed\nstill prose": [text("before\n```sh\nnever closed\nstill prose")],
            # The body keeps inner blank lines but no newline before the closing
            # fence; the empty text after the final newline is dropped.
            "```sh\nbody\n\n```\n": [code("sh", "body\n")],
            # Quotes, $, pipes, backslashes and # pass through verbatim.
            "```sh\n" + TWO_LINE + "\n```": [code("sh", TWO_LINE)],
            # CRLF is normalised, so no \\r reaches the copied command.
            "x\r\n```sh \r\nline1\r\nline2\r\n```\r\ny": [text("x"), code("sh", "line1\nline2"), text("y")],
            "````\nfour backticks\n````": [text("````\nfour backticks\n````")],
            "```sh\nbody\n``` not a close\n```": [code("sh", "body\n``` not a close")],
            "": [],
        }
        for fixture, segs in expected.items():
            with self.subTest(fixture=fixture):
                self.assertEqual(got[fixture], segs)

    def dashboard_state(self):
        evidence = [{"label": "Design " + HOSTILE, "url": "/d/acme/x/doc"}, {"label": "Runbook", "url": "https://example.org/rb"}]
        artifacts = [{"dashboardId": "acme/x", "name": "design", "revision": REVISION, "title": "Branch rules"},
                     {"dashboardId": "../evil", "name": "design", "revision": REVISION, "title": "Bad"}]
        return {"viewer": {"user": None, "permission": "read"}, "read": "ok", "logRead": "ok", "view": {"replies": []},
                "status": {"title": "T", "needsYou": [
                    {"id": "P1", "type": "permission", "ask": "Protect main?",
                     "instructions": "Run this yourself " + HOSTILE + ":\n```sh\n" + TWO_LINE + "\n```\nThen:\n```\necho done\n```",
                     "detail": "Why:\n```json\n{\"strict\": true}\n```", "evidence": evidence, "artifacts": artifacts},
                    {"id": "Q1", "type": "question", "ask": "Plain?", "instructions": "line one\n  line two",
                     "evidence": evidence},
                    {"id": "S1", "type": "secret", "ask": "Token?", "instructions": "```\necho " + HOSTILE + "\n```"},
                    {"id": "L1", "type": "permission", "ask": "Long script?", "instructions": "```sh\n" + LONG + "\n```"},
                ]}}

    def test_dashboard_renders_and_copies_fenced_blocks(self):
        out = run_page(self, "dashboard.js", self.dashboard_state(), "/d/acme/x/", DASHBOARD_DRIVER)
        p1 = article(out["initial"], "P1")
        # Per-block buttons, numbered per field, and the full-text Copy kept.
        self.assertIn('data-act="copycode" data-k="i0" data-f="cc|P1|i0" data-id="P1" aria-label="Copy command 1">Copy</button>', p1)
        self.assertIn('aria-label="Copy command 2"', p1)
        self.assertIn('data-act="copyinstr" data-f="ci|P1" data-id="P1">Copy</button>', p1)
        self.assertEqual(code_texts(p1), [TWO_LINE, "echo done"])
        self.assertIn('<span class="muted">sh</span>', p1)
        self.assertIn('<span class="muted">command</span>', p1)
        # Prose between fences is formatted text in its own div, not a <pre>.
        self.assertIn('<div class="rich"><p>Then:</p></div>', p1)
        self.assertEqual(re.findall(r"<pre>(?!<code)", p1), [])
        self.assertNotIn("```", p1)
        self.assertNotIn("<img", out["initial"])
        self.assertIn("Run this yourself &lt;img src=x onerror=alert(1)&gt;:", p1)
        # Required reading repeats the evidence and validated artifact links above the instructions.
        rr = re.search(r'<div class="reqread">.*?</div>', p1, re.S)
        self.assertIsNotNone(rr)
        self.assertLess(p1.index('class="reqread"'), p1.index('class="instr'))
        self.assertIn('<a href="/d/acme/x/doc" target="_blank" rel="noopener noreferrer">Design &lt;img', rr.group(0))
        self.assertIn('href="https://example.org/rb"', rr.group(0))
        self.assertIn(f'<a href="/d/acme/x/artifacts/design/{REVISION}/" title="Read full design">Branch rules</a>', rr.group(0))
        self.assertNotIn("evil", rr.group(0))
        # Required reading replaces the plain Evidence line here; the artifact
        # figure stays, since it carries the preview and status.
        self.assertNotIn('class="evl"', p1)
        self.assertEqual(p1.count("Design &lt;img"), 1)
        self.assertEqual(p1.count('<figure class="artifact">'), 1)
        # A plain-text card: one paragraph keeping its newline and indent, no code blocks, no Required reading.
        q1 = article(out["initial"], "Q1")
        self.assertIn('<div class="rich"><p>line one\n  line two</p></div>', q1)
        self.assertEqual(q1.count("<pre"), 0)
        self.assertNotIn('class="code"', q1)
        self.assertNotIn("Required reading", q1)
        # Other card types keep the plain Evidence line.
        self.assertIn('<div class="evl"><span class="lbl">Evidence:</span>', q1)
        # Hostile text inside a fence is escaped too.
        s1 = article(out["initial"], "S1")
        self.assertEqual(code_texts(s1), ["echo " + HOSTILE])
        self.assertIn("echo &lt;img src=x onerror=alert(1)&gt;</code>", s1)
        self.assertNotIn("Required reading", s1)
        # Copy puts exactly the block body on the clipboard and flags only that block.
        self.assertEqual(out["copied"][0], "echo done")
        after = article(out["afterCopy"], "P1")
        self.assertIn('aria-label="Copy command 2">Copied</button>', after)
        self.assertIn('aria-label="Copy command 1">Copy</button>', after)
        # The header Copy still copies the raw instructions, fences included.
        self.assertEqual(out["copied"][1], self.dashboard_state()["status"]["needsYou"][0]["instructions"])
        details = article(out["details"], "P1")
        self.assertIn('data-k="d0" data-f="cc|P1|d0" data-id="P1" aria-label="Copy details command 1"', details)
        self.assertIn('<div class="rich detail"><p>Why:</p></div>', details)
        self.assertEqual(out["copied"][2], '{"strict": true}')
        # A key with no block copies nothing; a blocked clipboard selects the block instead.
        self.assertEqual(out["copied"][3], TWO_LINE)
        # The block is height-capped on screen, but Copy takes the whole body.
        self.assertEqual(out["copied"][4:], [LONG])
        self.assertEqual(len(out["copied"][4].split("\n")), 60)
        self.assertIn('aria-label="Copy command 1">Not copied · text selected</button>', article(out["afterFail"], "P1"))
        # Only the failed copy selects, and it selects exactly that block's <code>.
        self.assertEqual(out["selected"], ["data-f=cx|P1|i0"])

    def test_interview_keeps_newlines_and_copies_blocks(self):
        prose = "Run on the host:\nsudo systemctl restart x \\\n  --now"
        q = {"id": "Q1", "v": 1, "ask": "Restart?", "why": "w",
             "instructions": prose + "\n```sh\n" + TWO_LINE + "\n```\n" + HOSTILE,
             "detail": "plain detail\nsecond line"}
        state = {"title": "I", "goal": "g", "project": {"id": "acme", "title": "Acme"}, "discussionLinks": {},
                 "discussion": {"history": [], "archive": None},
                 "view": {"questions": {}, "replies": [], "pending": []},
                 "viewer": {"user": None, "permission": "read"}, "read": "ok", "logRead": "ok",
                 "status": {"needsYou": [q]}, "delivery": {}}
        out = run_page(self, "interview.js", state, "/d/acme/interview/", INTERVIEW_DRIVER)
        ctx = re.search(r'<details data-open="context"[^>]*>.*?</details>', out["initial"], re.S)
        self.assertIsNotNone(ctx)
        html = ctx.group(0)
        prose_blocks = [unescape(m) for m in re.findall(r'<div class="rich"><p>(.*?)</p></div>', html, re.S)]
        # Multiline prose keeps its newlines and indentation inside one paragraph.
        self.assertEqual(prose_blocks, [prose, HOSTILE, "plain detail\nsecond line"])
        self.assertEqual(re.findall(r"<pre>(?!<code)", html), [])
        self.assertNotIn("<img", html)
        self.assertEqual(code_texts(html), [TWO_LINE])
        self.assertIn('data-action="copycode" data-k="i0" data-focus="copycode-i0" aria-label="Copy command 1">Copy</button>', html)
        self.assertNotIn("copyinstr", out["initial"])
        # Copy works for a read-only viewer and copies the block body only.
        self.assertEqual(out["copied"], [TWO_LINE, TWO_LINE])
        self.assertIn('aria-label="Copy command 1">Copied</button>', out["afterCopy"])
        self.assertEqual(out["selectedAfterCopy"], [])
        # A blocked clipboard flags the block and selects exactly its <code>.
        self.assertIn('aria-label="Copy command 1">Not copied · text selected</button>', out["afterFail"])
        self.assertEqual(out["selected"], ["data-code=i0"])


# #25: the shape of the real r-0003 message, with synthetic words.
R3 = ("Bugreport:\nThe board gets hard to read when many tasks sit under \"waiting for others\". "
      "Each needs a clear explanation:\n* who / what are we waiting for?\n* can we speed it up?\n* when is it expected?")
R3_HTML = ("<p>Bugreport:\nThe board gets hard to read when many tasks sit under &quot;waiting for others&quot;. "
           "Each needs a clear explanation:</p><ul><li>who / what are we waiting for?</li>"
           "<li>can we speed it up?</li><li>when is it expected?</li></ul>")
# Quotes, $(...), backslashes and a trailing space must reach the clipboard as stored.
MSG_BODY = 'echo "a b" \'c\' $(date +%s) \\\\ done \nprintf \'%s\\n\' "$HOME"'
# Stored with CRLF line ends; as on cards (#24), the copied body has \n only.
MSG = "Please run:\r\n```sh\r\n" + MSG_BODY.replace("\n", "\r\n") + "\r\n```\r\nthen report."
ACK_BODY = "git log --format='%H \"%s\"' | grep -F 'a\\b' "
ACK = "Done. Check with:\n```bash\n" + ACK_BODY + "\n```"
# Context label: raw text that would format as a list if it were formatted.
LABEL = 'Build <the> board & "lists"\n  * not a list'
HOSTILE_ESC = "&lt;img src=x onerror=alert(1)&gt;"


def clip(s, n):
    """dashboard.js clip(): collapse whitespace, trim, cut with an ellipsis."""
    s = re.sub(r"\s+", " ", s).strip()
    return s[:n - 1] + "…" if len(s) > n else s


DASHBOARD_MESSAGES_DRIVER = PAGE_STUB + """
const noteBody = () => byId("qs:#note .body").innerHTML;
(async () => {
  const out = {};
  await tick();
  out.alert = byId("alert").innerHTML;
  out.since = byId("since").innerHTML;
  click({"data-act": "thread", "data-id": "note:r-0003"});
  click({"data-act": "thread", "data-id": "note:r-0005"});
  click({"data-act": "thread", "data-id": "Q1"});
  click({"data-act": "answered"});
  await tick();
  out.list = noteBody();
  out.queue = byId("q").children[".body"].innerHTML;
  click({"data-act": "copycode", "data-k": "m:r-0005:0", "data-p": "n"});
  await tick();
  out.afterMsgCopy = noteBody();
  click({"data-act": "copycode", "data-k": "a:r-0005:0:0", "data-p": "h"});
  click({"data-act": "copycode", "data-k": "a:r-0006:0:0", "data-p": "n"});
  click({"data-act": "copycode", "data-k": "w0", "data-id": "Q1"});
  // No such block, and an ack without a note: nothing is copied.
  click({"data-act": "copycode", "data-k": "m:r-0005:1", "data-p": "n"});
  click({"data-act": "copycode", "data-k": "a:r-0005:1:0", "data-p": "h"});
  await tick();
  clipboardOk = false;
  click({"data-act": "copycode", "data-k": "m:r-0005:0", "data-p": "h"});
  await tick();
  out.afterFail = noteBody();
  out.selected = selected.slice();
  clipboardOk = true;
  click({"data-act": "copyall"});
  await tick();
  // A draft holding the fixture, refused by the stub's 422, then Copy for terminal.
  (listeners.input || []).forEach((f) => f({target: {tagName: "TEXTAREA", value: state.draft,
    hasAttribute: () => true, getAttribute: () => "NOTE"}}));
  click({"data-act": "send", "data-id": "NOTE"});
  await tick();
  click({"data-act": "copyterm", "data-id": "NOTE"});
  await tick();
  out.copied = copied;
  // Polls with unchanged data must not rewrite the message list.
  const body = byId("qs:#note .body");
  let html = body.innerHTML, writes = 0;
  Object.defineProperty(body, "innerHTML", {get: () => html, set: (v) => { writes++; html = v; }});
  const poll = intervals.find((i) => i.ms === 10000).f;
  poll(); await tick(); poll(); await tick();
  out.pollWrites = writes;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""

INTERVIEW_MESSAGES_DRIVER = PAGE_STUB + """
(async () => {
  const out = {};
  await tick();
  out.focus = byId("focus").innerHTML;
  out.ending = byId("ending").innerHTML;
  click({}, {action: "copycode", k: "a:r-0003:0:0", p: "h"});
  click({}, {action: "copycode", k: "q:Q1:v1:w:0", p: "v"});
  click({}, {action: "copycode", k: "q:Q1:v2:w:0", p: "c"});
  click({}, {action: "copycode", k: "m:r-0004:0", p: "r"});
  await tick();
  out.afterCopy = byId("focus").innerHTML + byId("ending").innerHTML;
  clipboardOk = false;
  click({}, {action: "copycode", k: "a:r-0003:0:0", p: "h"});
  await tick();
  out.afterFail = byId("focus").innerHTML;
  out.copied = copied;
  out.selected = selected;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


DASHBOARD_BLOCKS_DRIVER = PAGE_STUB + """
const noteBody = () => byId("qs:#note .body").innerHTML;
const queue = () => byId("q").children[".body"].innerHTML;
(async () => {
  const out = {};
  await tick();
  click({"data-act": "answered"});
  click({"data-act": "thread", "data-id": "C1"});
  click({"data-act": "thread", "data-id": "note:r-0031"});
  await tick();
  out.queue = queue();
  out.list = noteBody();
  click({"data-act": "copycode", "data-id": "A2", "data-k": "n0"});
  await tick();
  out.afterDecision = queue();
  click({"data-act": "copycode", "data-k": "m:r-0022:0", "data-p": "o:C1"});
  await tick();
  out.afterOwner = queue();
  click({"data-act": "copycode", "data-k": "m:r-0021:0", "data-p": "x:C1"});
  await tick();
  out.afterCompeting = queue();
  click({"data-act": "copycode", "data-k": "m:r-0032:0", "data-p": "n"});
  await tick();
  // Focus is on that Copy button when a poll brings changed data. Rewriting the
  // list detaches the button, so the document's active element becomes body.
  const doc = ctx.document, body = byId("qs:#note .body");
  let active = {tagName: "BUTTON", getAttribute: (k) => (k === "data-f" ? "cc|n|m:r-0032:0" : null)};
  Object.defineProperty(doc, "activeElement", {get: () => active, configurable: true});
  let html = body.innerHTML, writes = 0;
  Object.defineProperty(body, "innerHTML", {get: () => html, set: (v) => { writes++; html = v; active = doc.body; }});
  focused.length = 0;
  state.view.replies.push({rid: "r-0033", id: "NOTE", v: 0, text: "New message", at: "2026-10-24T13:00:00Z", author: null, acks: []});
  intervals.find((i) => i.ms === 10000).f();
  await tick();
  out.pollWrites = writes;
  out.focused = focused.slice();
  out.afterPoll = html;
  out.copied = copied;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""

INTERVIEW_PLACES_DRIVER = PAGE_STUB + """
(async () => {
  const out = {};
  await tick();
  out.initial = byId("focus").innerHTML;
  click({}, {action: "copycode", k: "m:r-0003:0", p: "s"});
  await tick();
  out.afterCopy = byId("focus").innerHTML;
  clipboardOk = false;
  click({}, {action: "copycode", k: "m:r-0003:0", p: "h"});
  await tick();
  out.afterFail = byId("focus").innerHTML;
  out.copied = copied;
  out.selected = selected;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""

# Fenced bodies for the conflict, decision and focus cases.
OWNER_BODY = "gh pr merge 28 --squash --subject \"fix: 'quoted' $(x)\" "
COMPETING_BODY = "git revert --no-edit HEAD~1 \\\n  && git push"
DECISION_BODY = "echo 'decided' \"$X\" \\\\"
UNCLOSED = "Run:\n```sh\necho \"never closed\" 'q' $(x) \\\\ \n<b>still</b> & more"


class FormattedTextTest(unittest.TestCase):
    """#25: reply text, acknowledgement notes and reasons render as paragraphs and lists."""

    OLD, T1, T2, T3 = "2026-01-01T00:00:00Z", "2026-10-24T10:00:00Z", "2026-10-24T11:00:00Z", "2026-10-24T12:00:00Z"
    CONTEXT = {"section": "tasks", "id": "T1", "label": LABEL}

    def dashboard(self):
        replies = [
            {"rid": "r-0003", "id": "NOTE", "v": 0, "text": R3, "at": self.T1, "author": None, "context": self.CONTEXT,
             "acks": [{"state": "seen", "note": R3, "at": self.T2}]},
            # The fence is in ack 0; the newer ack 1 has no note, so it shows only in History.
            {"rid": "r-0005", "id": "NOTE", "v": 0, "text": MSG, "at": self.T1, "author": None,
             "acks": [{"state": "seen", "note": ACK, "at": self.T2}, {"state": "needs-clarification", "at": self.T3}]},
            {"rid": "r-0006", "id": "NOTE", "v": 0, "text": "Status?", "at": self.T1, "author": None,
             "acks": [{"state": "seen", "note": ACK, "at": self.T2}]},
            {"rid": "r-0007", "id": "Q1", "v": 1, "text": HOSTILE + "\n- item " + HOSTILE, "at": self.T1, "author": None,
             "acks": [{"state": "seen", "note": HOSTILE, "at": self.T2},
                      {"state": "needs-clarification", "note": R3, "at": self.T3}]},
            {"rid": "r-0009", "id": "NOTE", "v": 0, "text": HOSTILE, "at": self.T1, "author": None,
             "acks": [{"state": "seen", "note": HOSTILE + "\n1. " + HOSTILE, "at": self.T2}]},
            # Old and unacknowledged: the agent alert lists it.
            {"rid": "r-0011", "id": "NOTE", "v": 0, "text": R3, "at": self.OLD, "author": None, "context": self.CONTEXT,
             "acks": []},
        ]
        state = {"viewer": {"user": None, "permission": "write"}, "read": "ok", "logRead": "ok",
                 "view": {"replies": replies}, "draft": R3,
                 "status": {"title": "T", "tasks": [{"id": "T1", "title": LABEL, "status": "doing"}], "needsYou": [
                     {"id": "Q1", "type": "question", "ask": "Which?", "since": self.OLD,
                      "why": HOSTILE + "\n* " + HOSTILE + "\n```sh\necho why\n```"},
                     {"id": "A1", "type": "question", "ask": "Done?", "status": "answered", "since": self.OLD,
                      "answer": HOSTILE + "\n1. " + HOSTILE}]}}
        return run_page(self, "dashboard.js", state, "/d/acme/x/", DASHBOARD_MESSAGES_DRIVER,
                        last_visit="2026-10-01T00:00:00.000Z")

    @staticmethod
    def note_item(html, rid):
        # Every message has a History button, whatever the viewer's access.
        items = [i for i in html.split('<li><div class="note-content">') if f'data-id="note:{rid}"' in i]
        assert len(items) == 1, rid
        return items[0]

    def test_dashboard_messages_and_acks_are_formatted(self):
        out = self.dashboard()
        lst, queue = out["list"], out["queue"]
        # r-0003: one paragraph plus a three-item list in the message list, the
        # agent response and the History thread, identical in each place.
        r3 = self.note_item(lst, "r-0003")
        self.assertIn('<b>Local user</b><div class="rich tx">' + R3_HTML + "</div>", r3)
        self.assertIn('<div class="agent-response"><b>Agent:</b><div class="rich">' + R3_HTML + "</div></div>", r3)
        self.assertIn('<blockquote><div class="rich">' + R3_HTML + "</div></blockquote>", r3)
        self.assertIn('<div class="rich nt">' + R3_HTML + "</div>", r3)
        self.assertEqual(r3.count(R3_HTML), 4)
        # Card thread: reply text in the blockquote, every note in its .nt block.
        q1 = article(queue, "Q1")
        self.assertIn('<blockquote><div class="rich"><p>' + HOSTILE_ESC + "</p><ul><li>item " + HOSTILE_ESC +
                      "</li></ul></div></blockquote>", q1)
        self.assertIn('<div class="rich nt"><p>' + HOSTILE_ESC + "</p></div>", q1)
        self.assertIn('<div class="rich nt">' + R3_HTML + "</div>", q1)
        # Why: formatted prose, with its fenced block under the card's own key.
        self.assertIn('<div class="rich why"><p>' + HOSTILE_ESC + "</p><ul><li>" + HOSTILE_ESC + "</li></ul></div>", q1)
        self.assertIn('data-act="copycode" data-k="w0" data-f="cc|Q1|w0" data-id="Q1" aria-label="Copy reason command 1">', q1)
        a1 = article(queue, "A1")
        self.assertIn('<div class="rec"><b>Decision:</b><div class="rich"><p>' + HOSTILE_ESC + '</p><ol><li value="1">' +
                      HOSTILE_ESC + "</li></ol></div></div>", a1)
        r9 = self.note_item(lst, "r-0009")
        self.assertIn('<div class="rich tx"><p>' + HOSTILE_ESC + "</p></div>", r9)
        self.assertIn('<b>Agent:</b><div class="rich"><p>' + HOSTILE_ESC + '</p><ol><li value="1">' + HOSTILE_ESC +
                      "</li></ol></div>", r9)
        for html in (lst, queue):
            self.assertNotIn("<img", html)
            self.assertNotIn("<pre>" + HOSTILE_ESC, html)
        # No whitespace between tags inside formatted text.
        for block in re.findall(r'<div class="rich[^"]*">(.*?)</div>', lst + queue, re.S):
            self.assertNotRegex(block, r">\s+<")

    def test_fenced_blocks_in_messages_and_acks_copy_raw_text(self):
        # T5 and the copy keys: m:<rid>:<n> and a:<rid>:<ack index>:<n>, per place.
        out = self.dashboard()
        lst = out["list"]
        r5 = self.note_item(lst, "r-0005")
        for place in ("n", "h"):
            self.assertIn(f'<button type="button" class="btn sm" data-act="copycode" data-k="m:r-0005:0" data-p="{place}" '
                          f'data-f="cc|{place}|m:r-0005:0" aria-label="Copy command 1">Copy</button>', r5)
            self.assertIn(f'<pre><code data-f="cx|{place}|m:r-0005:0">', r5)
        self.assertIn('<div class="rich tx"><p>Please run:</p><div class="code">', r5)
        self.assertEqual(code_texts(r5).count(MSG_BODY), 2)
        # The ack key is its position in the full ack list. Ack 0 is not the
        # latest, so its block renders in History only.
        self.assertIn('data-k="a:r-0005:0:0" data-p="h" data-f="cc|h|a:r-0005:0:0"', r5)
        self.assertNotIn("cc|n|a:r-0005", r5)
        self.assertNotIn("agent-response", r5)
        self.assertIn('data-k="a:r-0006:0:0" data-p="n" data-f="cc|n|a:r-0006:0:0"', self.note_item(lst, "r-0006"))
        # Copy puts the stored block on the clipboard byte for byte.
        copied = out["copied"]
        self.assertEqual(copied[:5], [MSG_BODY, ACK_BODY, ACK_BODY, "echo why", MSG_BODY])
        self.assertTrue(copied[0].endswith('"$HOME"') and " done \n" in copied[0] and "\r" not in copied[0])
        self.assertTrue(copied[1].endswith("'a\\b' "))
        # Feedback belongs to the clicked place only, though the key is the same.
        after = self.note_item(out["afterMsgCopy"], "r-0005")
        self.assertIn('data-f="cc|n|m:r-0005:0" aria-label="Copy command 1">Copied</button>', after)
        self.assertIn('data-f="cc|h|m:r-0005:0" aria-label="Copy command 1">Copy</button>', after)
        failed = self.note_item(out["afterFail"], "r-0005")
        self.assertIn('data-f="cc|h|m:r-0005:0" aria-label="Copy command 1">Not copied · text selected</button>', failed)
        self.assertIn('data-f="cc|n|m:r-0005:0" aria-label="Copy command 1">Copy</button>', failed)
        self.assertEqual(out["selected"], ["data-f=cx|h|m:r-0005:0"])
        self.assertEqual(out["pollWrites"], 0)

    def test_raw_text_paths_are_unchanged(self):
        # T6: everything that reads the raw text gets it unformatted.
        out = self.dashboard()
        label = "Regarding T1 · " + LABEL
        alert = re.search(r"<pre>(.*?)</pre>", out["alert"], re.S)
        self.assertIsNotNone(alert)
        self.assertEqual(unescape(alert.group(1)), label + ": " + R3)
        # Copy all and Copy for terminal: replyText and terminalText.
        self.assertEqual(out["copied"][5], label + ": " + R3)
        self.assertEqual(out["copied"][6], "\n".join([
            "Agent dashboard reply NOT SENT: the server refused it as a possible secret.",
            "No reply was stored and there is no reply ID.", "", "Dashboard: acme/x",
            "Message: general note to the agent", "Attachments: none", "",
            "Draft text, complete and unchanged, between the marker lines:",
            "----- BEGIN DRAFT (do not edit) -----", R3, "----- END DRAFT -----"]))
        # Context label and the contextState input: raw label, still current.
        r3 = self.note_item(out["list"], "r-0003")
        ctx = re.search(r'data-act="context" data-context="([^"]*)">([^<]*)</button>', r3)
        self.assertIsNotNone(ctx)
        self.assertEqual(json.loads(unescape(ctx.group(1))), self.CONTEXT)
        self.assertEqual(unescape(ctx.group(2)), label)
        self.assertNotIn("context-warning", out["list"])
        # State chip: full note in the title, clipped preview.
        chip = re.search(r'<span class="st [^"]*" title="([^"]*)">.*?<span class="sttx">([^<]*)</span>',
                         article(out["queue"], "Q1"), re.S)
        self.assertIsNotNone(chip)
        self.assertEqual(unescape(chip.group(1)), "r-0007: needs clarification: " + R3)
        self.assertEqual(unescape(chip.group(2)), clip("needs clarification: " + R3, 110))
        # Since-last-visit previews.
        since = [unescape(s) for s in re.findall(r"<span>(.*?)</span>", out["since"], re.S)]
        self.assertIn("Local user’s reply r-0003 to NOTE: seen, " + clip(R3, 140), since)
        self.assertIn("Local user’s reply r-0007 to Q1: needs-clarification, " + clip(R3, 140), since)

    def test_interview_fields_are_formatted(self):
        q = {"id": "Q1", "v": 2, "ask": "Host where?", "options": [{"label": "Hosted"}, {"label": "Home"}],
             "why": "Current reason:\n- one `x`\n```sh\necho current\n```"}
        old = {"id": "Q1", "v": 1, "ask": "Old ask", "options": [],
               "why": "Old reason " + HOSTILE + "\n```sh\necho old \"v1\"\n```"}
        replies = [
            {"rid": "r-0003", "id": "Q1", "v": 2, "interaction": "answer", "option": "Hosted", "text": R3,
             "at": self.T1, "author": None, "acks": [{"state": "acted", "note": ACK, "at": self.T2}],
             "latestAck": {"state": "acted"}},
            {"rid": "r-0004", "id": "NOTE", "v": 0, "interaction": "review", "text": R3 + "\n```sh\n" + MSG_BODY + "\n```",
             "at": self.T2, "author": None, "reviewReplies": ["r-0003"],
             "acks": [{"state": "seen", "note": HOSTILE, "at": self.T3}], "latestAck": {"state": "seen"}},
            {"rid": "r-0005", "id": "NOTE", "v": 0, "interaction": "discuss", "question": {"id": "Q1", "v": 2},
             "text": HOSTILE, "at": self.T2, "author": None,
             "acks": [{"state": "seen", "note": HOSTILE + "\n* " + HOSTILE, "at": self.T3}], "latestAck": {"state": "seen"}},
        ]
        state = {"title": "I", "goal": "g", "project": {"id": "acme", "title": "Acme"}, "discussionLinks": {},
                 "discussion": {"history": [{"card": old}], "archive": None},
                 "view": {"questions": {"Q1": {"state": "saved", "blockedBy": []}}, "replies": replies, "pending": []},
                 "viewer": {"user": None, "permission": "read"}, "read": "ok", "logRead": "ok",
                 "status": {"needsYou": [q]}, "delivery": {}}
        out = run_page(self, "interview.js", state, "/d/acme/interview/", INTERVIEW_MESSAGES_DRIVER)
        focus, ending = out["focus"], out["ending"]
        # The option label is its own element; the reply renders as p + ul in History and the saved answer.
        choice_r3 = '<p class="choice"><b>Hosted</b></p><div class="rich">' + R3_HTML + "</div>"
        history = re.search(r'<article class="exchange" id="r-0003">.*?</article>', focus, re.S).group(0)
        self.assertIn(choice_r3, history)
        self.assertIn('<b>Saved answer</b>' + choice_r3, focus)
        # Ack notes, with fenced blocks keyed by the ack's index.
        self.assertIn('</div><div class="rich"><p>Done. Check with:</p><div class="code">', history)
        self.assertIn('data-k="a:r-0003:0:0" data-p="h" data-focus="copycode-h|a:r-0003:0:0"', history)
        discuss = re.search(r'<article class="exchange" id="r-0005">.*?</article>', focus, re.S).group(0)
        self.assertIn('<div class="rich"><p>' + HOSTILE_ESC + "</p></div>", discuss)
        self.assertIn('<div class="rich"><p>' + HOSTILE_ESC + "</p><ul><li>" + HOSTILE_ESC + "</li></ul></div>", discuss)
        # Why, current and older versions.
        self.assertIn('<h3>Why this matters</h3><div class="rich"><p>Current reason:</p><ul><li>one <code>x</code></li></ul>'
                      '<div class="code">', focus)
        self.assertIn('data-k="q:Q1:v2:w:0" data-p="c"', focus)
        self.assertIn('<p>Old ask</p><div class="rich"><p>Old reason ' + HOSTILE_ESC + '</p><div class="code">', focus)
        self.assertIn('data-k="q:Q1:v1:w:0" data-p="v"', focus)
        # Review checkpoints: reply text and the "Agent · state:" label as its own element.
        self.assertIn('<div class="rich">' + R3_HTML + '<div class="code">', ending)
        self.assertIn('<p>Agent · seen:</p><div class="rich"><p>' + HOSTILE_ESC + "</p></div>", ending)
        for html in (focus, ending):
            self.assertNotIn("<img", html)
        # Copy takes the stored text; feedback and selection stay with the clicked place.
        self.assertEqual(out["copied"], [ACK_BODY, 'echo old "v1"', "echo current", MSG_BODY, ACK_BODY])
        self.assertIn('data-focus="copycode-r|m:r-0004:0" aria-label="Copy command 1">Copied</button>', out["afterCopy"])
        self.assertEqual(out["afterCopy"].count(">Copied</button>"), 1)
        self.assertIn('data-focus="copycode-h|a:r-0003:0:0" aria-label="Copy command 1">Not copied · text selected</button>',
                      out["afterFail"])
        self.assertEqual(out["selected"], ["data-code=h|a:r-0003:0:0"])

    def blocks_dashboard(self):
        replies = [
            # Competing reply: it answers another card, the ruling C1 references it.
            {"rid": "r-0021", "id": "Q9", "v": 1, "text": "Revert instead:\n```sh\n" + COMPETING_BODY + "\n```",
             "at": self.T1, "author": None, "acks": []},
            # Owner reply on C1: it shows in the conflict's owner list and the card thread.
            {"rid": "r-0022", "id": "C1", "v": 1, "text": "Merge it:\n```sh\n" + OWNER_BODY + "\n```",
             "at": self.T2, "author": None, "acks": []},
            {"rid": "r-0031", "id": "NOTE", "v": 0, "text": UNCLOSED, "at": self.T1, "author": None,
             "acks": [{"state": "seen", "at": self.T2}]},
            {"rid": "r-0032", "id": "NOTE", "v": 0, "text": "Try:\n```\nmake check\n```", "at": self.T1,
             "author": None, "acks": [{"state": "seen", "at": self.T2}]},
        ]
        state = {"viewer": {"user": None, "permission": "read"}, "read": "ok", "logRead": "ok",
                 "view": {"replies": replies},
                 "status": {"title": "T", "needsYou": [
                     {"id": "C1", "type": "ruling", "ask": "Merge or revert?", "since": self.OLD,
                      "conflict": {"replyIds": ["r-0021"], "ownerReplyIds": ["r-0022"]}},
                     {"id": "A2", "type": "question", "ask": "Deploy how?", "status": "closed", "since": self.OLD,
                      "answer": "Chosen:\n```sh\n" + DECISION_BODY + "\n```\nas agreed."}]}}
        return run_page(self, "dashboard.js", state, "/d/acme/x/", DASHBOARD_BLOCKS_DRIVER)

    def test_decision_fence_copies_raw_body(self):
        out = self.blocks_dashboard()
        a2 = article(out["queue"], "A2")
        self.assertIn('<div class="rec"><b>Decision:</b><div class="rich"><p>Chosen:</p></div><div class="code">', a2)
        self.assertIn('<div class="rich"><p>as agreed.</p></div></div>', a2)
        self.assertIn('data-act="copycode" data-k="n0" data-f="cc|A2|n0" data-id="A2" aria-label="Copy decision command 1">'
                      "Copy</button>", a2)
        self.assertEqual(out["copied"][0], DECISION_BODY)
        self.assertIn('aria-label="Copy decision command 1">Copied</button>', article(out["afterDecision"], "A2"))

    def test_conflict_threads_have_their_own_copy_places(self):
        out = self.blocks_dashboard()
        c1 = article(out["queue"], "C1")
        competing, owner = c1.index("<b>Competing replies</b>"), c1.index("<b>Current replies</b>")
        self.assertIn('data-f="cc|x:C1|m:r-0021:0"', c1[competing:owner])
        self.assertIn('data-f="cc|o:C1|m:r-0022:0"', c1[owner:])
        # The owner reply also shows in the card thread, under its own key.
        self.assertIn('data-f="cc|t:C1|m:r-0022:0"', c1)
        self.assertEqual(c1.count('data-k="m:r-0022:0"'), 2)
        self.assertEqual(out["copied"][1:3], [OWNER_BODY, COMPETING_BODY])
        # Copying from the owner list marks only that rendering.
        after = article(out["afterOwner"], "C1")
        self.assertIn('data-f="cc|o:C1|m:r-0022:0" aria-label="Copy command 1">Copied</button>', after)
        self.assertIn('data-f="cc|t:C1|m:r-0022:0" aria-label="Copy command 1">Copy</button>', after)
        self.assertIn('data-f="cc|x:C1|m:r-0021:0" aria-label="Copy command 1">Copy</button>', after)
        after = article(out["afterCompeting"], "C1")
        self.assertIn('data-f="cc|x:C1|m:r-0021:0" aria-label="Copy command 1">Copied</button>', after)
        self.assertEqual(after.count(">Copied</button>"), 1)

    def test_unmatched_fence_in_a_message_stays_text(self):
        out = self.blocks_dashboard()
        item = self.note_item(out["list"], "r-0031")
        self.assertNotIn('class="code"', item)
        self.assertNotIn("<pre", item)
        tx = re.search(r'<div class="rich tx">(.*?)</div>', item, re.S).group(1)
        history = re.search(r'<blockquote><div class="rich">(.*?)</div></blockquote>', item, re.S).group(1)
        self.assertEqual(tx, history)
        self.assertTrue(tx.startswith("<p>") and tx.endswith("</p>"), tx)
        # Every character is kept, the fence line and the hostile tag included.
        self.assertEqual(unescape(re.sub(r"</?p>", "", tx)), UNCLOSED)
        self.assertNotIn("<b>still", item)

    def test_focus_stays_on_a_message_copy_button_across_a_poll(self):
        # render() restores focus by the data-f key; message Copy buttons carry one.
        out = self.blocks_dashboard()
        self.assertEqual(out["copied"][3], "make check")
        self.assertGreater(out["pollWrites"], 0)
        self.assertIn("New message", out["afterPoll"])
        self.assertIn('data-f="cc|n|m:r-0032:0" aria-label="Copy command 1">Copied</button>', out["afterPoll"])
        self.assertEqual(out["focused"], ["data-f=cc|n|m:r-0032:0"])

    def test_interview_copy_marks_only_the_clicked_place(self):
        body = "systemctl restart \"x\" $(id -u) \\\\ "
        q = {"id": "Q1", "v": 1, "ask": "Restart?", "why": "w"}
        replies = [{"rid": "r-0003", "id": "Q1", "v": 1, "interaction": "answer", "text": "Use:\n```sh\n" + body + "\n```",
                    "at": self.T1, "author": None, "acks": []}]
        state = {"title": "I", "goal": "g", "project": {"id": "acme", "title": "Acme"}, "discussionLinks": {},
                 "discussion": {"history": [], "archive": None},
                 "view": {"questions": {"Q1": {"state": "saved", "blockedBy": []}}, "replies": replies, "pending": []},
                 "viewer": {"user": None, "permission": "read"}, "read": "ok", "logRead": "ok",
                 "status": {"needsYou": [q]}, "delivery": {}}
        out = run_page(self, "interview.js", state, "/d/acme/interview/", INTERVIEW_PLACES_DRIVER)
        button = '<button type="button" class="btn sm" data-action="copycode" data-k="m:r-0003:0" data-p="{p}" ' \
                 'data-focus="copycode-{p}|m:r-0003:0" aria-label="Copy command 1">{label}</button>'
        # The saved answer and History both render the reply, each under its own place.
        for place in ("s", "h"):
            self.assertIn(button.format(p=place, label="Copy"), out["initial"])
            self.assertIn(f'<code data-code="{place}|m:r-0003:0">', out["initial"])
        self.assertLess(out["initial"].index('data-p="s"'), out["initial"].index('data-p="h"'))
        self.assertIn(button.format(p="s", label="Copied"), out["afterCopy"])
        self.assertIn(button.format(p="h", label="Copy"), out["afterCopy"])
        self.assertIn(button.format(p="h", label="Not copied · text selected"), out["afterFail"])
        self.assertIn(button.format(p="s", label="Copy"), out["afterFail"])
        self.assertEqual(out["copied"], [body, body])
        self.assertEqual(out["selected"], ["data-code=h|m:r-0003:0"])

    def test_formatted_text_styles(self):
        css = (WEB / "app.css").read_text(encoding="utf-8")
        for rule in (".rich p,.rich li{white-space:pre-wrap}", ".rich code{overflow-wrap:anywhere}",
                     ".notebox .recent .tx{flex:1 1 240px;min-width:0;",
                     "div.code>pre{box-sizing:border-box;width:0;min-width:100%;margin:0;padding:6px 8px;"
                     "font:12px/1.5 var(--mono);white-space:pre;overflow-wrap:normal;overflow:auto;max-height:22em}"):
            self.assertIn(rule, css)
        self.assertRegex(css, r"\.rich\{overflow-wrap:anywhere")
        self.assertRegex(css, r"\.rich ul,\.rich ol\{[^}]*padding-left:")
        # Converted wrappers no longer carry the pre-wrap or monospace prose rules.
        self.assertNotIn(".instr pre{", css)
        for selector in (".tq blockquote{", ".agent-response{"):
            rule = css[css.index(selector):].split("}", 1)[0]
            self.assertNotIn("pre-wrap", rule)
        # Row rules apply to the rows only: a descendant selector would turn the
        # <li> of a formatted list inside a message, History entry or ack note
        # into a flex row and drop its bullet or number (found in browser evidence).
        self.assertNotRegex(css, r"\.notebox \.recent li[{.: ]")
        self.assertNotRegex(css, r"ul\.steps li[{.: ]")
        self.assertIn(".notebox .recent>li{display:flex", css)
        self.assertIn("ul.steps>li{display:flex", css)
        self.assertIn("ul.steps>li::before{", css)


LONG_STATUS = ("Blocked on the vendor security review of the token scope; "
               "they asked for the audit log export first and a call next week")
assert len(LONG_STATUS) == 120
LONG_ID = "R-vendor-security-review-of-the-deploy-token-scope-000000001"
assert len(LONG_ID) == 60
LONG_WHO = "Platform security team (on-call rotation, escalation through the vendor account manager)"
SPACELESS_WHAT = "https://vendor.example/tickets/" + "x" * 49
assert len(SPACELESS_WHAT) == 80
SPACELESS_STATUS = "awaiting-" + "y" * 51

SECRETISH = "token=synthetic-not-real-abcdefghijklmnop"
FUTURE = "2099-01-01T00:00:00Z"
PAST = "2026-10-01T00:00:00Z"
CHECKED = "2026-10-23T12:00:00Z"

# #2: eleven items covering the cases the operator screenshot squeezed, plus
# the optional fact fields (checkedAt, estimate, accelerate, dependency).
WAITING_ITEMS = [
    {"id": "W01", "who": "vendor", "what": "Deploy token with repo scope", "status": LONG_STATUS,
     "nextAction": "Send the audit log export", "nextOwner": "agent", "since": "2026-10-20T09:00:00Z",
     "checkedAt": CHECKED, "accelerate": "Ask the vendor account manager to escalate the review",
     "estimate": {"at": FUTURE, "source": "vendor email", "checkedAt": CHECKED},
     "dependency": {"label": "Vendor ticket 4411", "url": "https://vendor.example/t/4411"}},
    {"id": LONG_ID, "who": "security", "what": "Review the token scope", "status": "pending"},
    {"id": "W03", "who": LONG_WHO, "what": "Approve the firewall change", "status": "asked",
     "nextAction": "Follow up in the security channel", "nextOwner": LONG_WHO,
     "estimate": {"at": PAST, "source": "security lead", "checkedAt": CHECKED}},
    {"id": "W04", "who": "ops", "what": SPACELESS_WHAT, "status": SPACELESS_STATUS,
     "dependency": {"label": "local notes", "url": "/home/x"}},
    {"who": "legal", "what": "Sign the data processing agreement"},
    {"who": "finance", "what": "Approve the budget line"},
    {"id": "W07", "who": "vendor", "what": "Rotate the shared secret", "phase": "upcoming",
     "nextAction": "Prepare the rotation script", "nextOwner": "agent"},
    {"id": "W08", "what": "Escaped " + HOSTILE, "status": "open", "since": "2026-10-21T10:00:00Z"},
    {"id": "W09", "who": "design", "what": "Final icon set", "status": "waiting",
     "nextAction": "Check the shared folder", "accelerate": HOSTILE,
     "estimate": {"text": "after the design review", "source": "design lead", "checkedAt": CHECKED}},
    {"id": "W10", "who": "qa", "what": "Regression run on staging", "status": "running", "checkedAt": CHECKED},
    {"id": "W11", "who": "release", "what": "Change freeze window", "status": "sent", "since": "2026-10-22T08:30:00Z"},
]


REDACTED_DASHBOARD_DRIVER = PAGE_STUB + """
const noteBody = () => byId("qs:#note .body").innerHTML;
(async () => {
  const out = {};
  await tick();
  click({"data-act": "thread", "data-id": "R1"});
  click({"data-act": "thread", "data-id": "note:r-0003"});
  await tick();
  out.list = noteBody();
  out.queue = byId("q").children[".body"].innerHTML;
  click({"data-act": "copycode", "data-k": "m:r-0003:0", "data-p": "n"});
  click({"data-act": "copycode", "data-k": "m:r-0001:0", "data-p": "t:R1"});
  await tick();
  click({"data-act": "copyall"});
  await tick();
  out.copied = copied;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""

REDACTED_INTERVIEW_DRIVER = PAGE_STUB + """
(async () => {
  const out = {};
  await tick();
  out.focus = byId("focus").innerHTML;
  out.ending = byId("ending").innerHTML;
  click({}, {action: "copycode", k: "m:r-0001:0", p: "s"});
  click({}, {action: "copycode", k: "m:r-0001:0", p: "h"});
  click({}, {action: "copycode", k: "m:r-0003:0", p: "r"});
  await tick();
  out.copied = copied;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


class RedactedReplyTest(unittest.TestCase):
    """#18: both pages show replies masked by the service, with a notice, and copy the masked text."""

    T1 = "2026-10-24T10:00:00Z"
    NOTICE = '<p class="redacted-note" role="note">Some content in this reply is masked as a possible secret.</p>'
    DIGEST = "b" * 64
    IMAGE = {"name": test_server.SECRET_PNG, "filename": DIGEST + ".png", "sha256": DIGEST, "size": 67,
             "contentType": "image/png"}

    def presented(self, replies):
        # The pages get exactly what the service builds for state.json.
        return server._presented_replies([dict(r, at=self.T1, author=None, acks=[], latestAck=None, stale=False)
                                          for r in replies])

    def dashboard(self, strip_clean_flags=False):
        replies = self.presented([
            {"rid": "r-0001", "id": "R1", "v": 1, "option": "Yes", "text": test_server.SECRET_TEXT,
             "attachments": [self.IMAGE]},
            {"rid": "r-0002", "id": "NOTE", "v": 0, "context": test_server.LEGACY_CONTEXT,
             "text": "Is this still blocked?"},
            {"rid": "r-0003", "id": "NOTE", "v": 0, "text": test_server.SECRET_TEXT},
            {"rid": "r-0004", "id": "NOTE", "v": 0, "text": "Status?"},
        ])
        if strip_clean_flags:
            replies = [r if r["redacted"] else {k: v for k, v in r.items() if k != "redacted"} for r in replies]
        state = {"viewer": {"user": None, "permission": "write"}, "read": "ok", "logRead": "ok",
                 "view": {"replies": replies},
                 "status": {"title": "T", "tasks": [{"id": "T1", "title": test_server.LEGACY_CONTEXT["label"],
                                                     "status": "doing"}],
                            "needsYou": [{"id": "R1", "type": "question", "ask": "Ship?", "since": self.T1,
                                          "options": [{"label": "Yes"}, {"label": "No"}]}]}}
        return run_page(self, "dashboard.js", state, "/d/acme/x/", REDACTED_DASHBOARD_DRIVER)

    def test_dashboard_marks_masked_replies_and_copies_the_masked_text(self):
        out = self.dashboard()
        lst, queue = out["list"], out["queue"]
        for html in (lst, queue, json.dumps(out["copied"])):
            for leak in ("synthetic-text-not-real", "png-not-real"):
                self.assertNotIn(leak, html)
        r1 = article(queue, "R1")
        self.assertIn('<blockquote><span class="opttag">Yes</span><div class="rich"><p>Ship it after this:</p>', r1)
        # The image still previews from its hash URL; only the shown name is masked.
        self.assertIn('<img loading="lazy" src="/d/acme/x/attachments/r-0001/' + self.DIGEST + '.png" alt="[REDACTED]">'
                      '<span>[REDACTED]</span></a></div>' + self.NOTICE + "</blockquote>", r1)
        self.assertEqual(r1.count(self.NOTICE), 1)
        r3 = FormattedTextTest.note_item(lst, "r-0003")
        # Next to the body in the message list, and again in the opened History.
        self.assertEqual(r3.count(self.NOTICE), 2)
        self.assertIn(self.NOTICE + '</div><span class="muted">', r3)
        self.assertEqual(code_texts(r3), ["export [REDACTED]", "export [REDACTED]"])
        for rid in ("r-0002", "r-0004"):
            self.assertNotIn("redacted-note", FormattedTextTest.note_item(lst, rid))
        # The context reference is not masked, so Regarding and Follow up keep the stored value.
        r2 = FormattedTextTest.note_item(lst, "r-0002")
        ctx = re.search(r'data-act="context" data-context="([^"]*)">([^<]*)</button>', r2)
        self.assertEqual(json.loads(unescape(ctx.group(1))), test_server.LEGACY_CONTEXT)
        self.assertEqual(unescape(ctx.group(2)), "Regarding T1 · " + test_server.LEGACY_CONTEXT["label"])
        self.assertNotIn("context-warning", lst)
        # Copy of a fenced block and Copy all take the displayed, masked text.
        self.assertEqual(out["copied"][:2], ["export [REDACTED]", "export [REDACTED]"])
        self.assertIn(test_server.MASKED_TEXT, out["copied"][2])
        # A clean reply renders the same with redacted: false as with no redacted key.
        before = self.dashboard(strip_clean_flags=True)["list"]
        for rid in ("r-0002", "r-0004"):
            self.assertEqual(FormattedTextTest.note_item(lst, rid), FormattedTextTest.note_item(before, rid))

    def test_interview_marks_masked_replies_and_copies_the_masked_text(self):
        q = {"id": "Q1", "v": 1, "ask": "Host where?", "options": [{"label": "Hosted"}, {"label": "Home"}]}
        replies = self.presented([
            {"rid": "r-0001", "id": "Q1", "v": 1, "interaction": "answer", "option": "Home",
             "text": test_server.SECRET_TEXT, "attachments": [self.IMAGE]},
            {"rid": "r-0002", "id": "NOTE", "v": 0, "interaction": "discuss", "question": {"id": "Q1", "v": 1},
             "text": "Clean question"},
            {"rid": "r-0003", "id": "NOTE", "v": 0, "interaction": "review", "reviewReplies": ["r-0001"],
             "text": "Review this:\n```sh\nexport token=review-not-real\n```"},
            {"rid": "r-0004", "id": "Q1", "v": 1, "interaction": "postpone", "text": "Not yet",
             "revisitWhen": "when password=trigger-not-real expires"},
        ])
        archive = {"lifecycle": "archived", "outcome": "stopped-early", "at": self.T1, "author": None,
                   "note": "", "pending": [], "unresolved": ["Q1"]}
        state = {"title": "I", "goal": "g", "project": {"id": "acme", "title": "Acme"}, "discussionLinks": {},
                 "discussion": {"history": [], "archive": archive},
                 "view": {"questions": {"Q1": {"state": "saved", "blockedBy": []}}, "replies": replies, "pending": []},
                 "viewer": {"user": None, "permission": "write"}, "read": "ok", "logRead": "ok",
                 "status": {"needsYou": [q]}, "delivery": {}}
        out = run_page(self, "interview.js", state, "/d/acme/interview/", REDACTED_INTERVIEW_DRIVER)
        focus, ending = out["focus"], out["ending"]
        for html in (focus, ending, json.dumps(out["copied"])):
            for leak in ("synthetic-text-not-real", "png-not-real", "review-not-real", "trigger-not-real"):
                self.assertNotIn(leak, html)
        image = '<img class="reply-image" loading="lazy" alt="[REDACTED]" src="attachments/r-0001/' + self.DIGEST + '.png">'
        history = re.search(r'<article class="exchange" id="r-0001">.*?</article>', focus, re.S).group(0)
        self.assertIn('<p class="choice"><b>Home</b></p><div class="rich"><p>Ship it after this:</p>', history)
        self.assertIn(image + "</a>" + self.NOTICE, history)
        saved = re.search(r'<div class="saved-answer">.*?' + re.escape(self.NOTICE) + "</div>", focus, re.S)
        self.assertIsNotNone(saved)
        self.assertIn('<p class="choice"><b>Home</b></p>', saved.group(0))
        self.assertIn(image, saved.group(0))
        postpone = re.search(r'<article class="exchange" id="r-0004">.*?</article>', focus, re.S).group(0)
        self.assertIn("<p><b>Revisit:</b> when [REDACTED] expires</p>" + self.NOTICE, postpone)
        clean = re.search(r'<article class="exchange" id="r-0002">.*?</article>', focus, re.S).group(0)
        self.assertNotIn("redacted-note", clean)
        self.assertEqual(ending.count(self.NOTICE), 1)
        self.assertIn(self.NOTICE + "<p>Saved inputs: r-0001</p>", ending)
        self.assertEqual(out["copied"], ["export [REDACTED]", "export [REDACTED]", "export [REDACTED]"])


RULING_DRIVER = PAGE_STUB + """
(async () => {
  await tick();
  click({"data-act": "answered"});
  await tick();
  process.stdout.write(JSON.stringify({queue: byId("q").children[".body"].innerHTML}));
})().catch((e) => { console.error(e); process.exit(1); });
"""


class LocalRulingWordingTest(unittest.TestCase):
    """#16: without multiuser the viewer is the local user, so a ruling names no owner even when one is configured."""

    T1 = "2026-10-24T10:00:00Z"
    LOCAL = {"user": None, "permission": "write", "canResolveConflicts": True}
    OWNER = {"user": "owner-synthetic", "permission": "write", "canResolveConflicts": True}

    def ruling(self, viewer, answer=None, recorded=False):
        rows = [("r-0001", "NOTE", 0, "Deploy now", None), ("r-0002", "NOTE", 0, "Wait for review", None)]
        if answer:
            rows.append(("r-0003", "C1", 1, "Wait, then deploy", answer["author"]))
        replies = [{"rid": rid, "id": cid, "v": v, "text": text, "at": self.T1, "author": author, "acks": [],
                    "latestAck": None, "stale": False, "redacted": False} for rid, cid, v, text, author in rows]
        conflict = {"replyIds": ["r-0001", "r-0002"], "owningUser": "owner-synthetic",
                    "ownerReplyIds": ["r-0003"] if answer else []}
        card = {"id": "C1", "v": 1, "type": "ruling", "ask": "Which instruction wins?", "since": self.T1,
                "freeText": True, "conflict": {"replyIds": ["r-0001", "r-0002"]}}
        if recorded:
            card.update(status="answered", answer="Wait, then deploy.")
        state = {"viewer": viewer, "read": "ok", "logRead": "ok",
                 "project": {"id": "acme", "title": "Acme", "owningUser": "owner-synthetic"},
                 "view": {"replies": replies, "cards": {"C1": {"conflict": conflict}}},
                 "status": {"title": "T", "needsYou": [card]}}
        return article(run_page(self, "dashboard.js", state, "/d/acme/x/", RULING_DRIVER)["queue"], "C1")

    def test_a_local_reply_is_not_called_an_owner_reply(self):
        for author, shown in ((None, "Local user"), ("legacy-name", "legacy-name")):
            with self.subTest(author=author):
                c1 = self.ruling(self.LOCAL, {"author": author})
                self.assertIn("<p>Reply recorded; awaiting agent</p>", c1)
                self.assertIn("<b>Current replies</b>", c1)
                self.assertNotIn("Owner replied", c1)
                self.assertNotIn("Owner replies", c1)
                # The card still asks for a ruling, and the stored name displays as before.
                self.assertIn("<b>Owner ruling required</b>", c1)
                self.assertIn(f"<b>{shown}</b>", c1[c1.index("Current replies"):])

    def test_a_multiuser_reply_keeps_the_owner_wording(self):
        c1 = self.ruling(self.OWNER, {"author": "owner-synthetic"})
        self.assertIn("<p>Owner replied; awaiting agent</p>", c1)
        self.assertIn("<b>Owner replies</b>", c1)
        self.assertNotIn("Reply recorded", c1)
        self.assertNotIn("Current replies", c1)

    def test_a_recorded_outcome_stays_recorded_in_both_modes(self):
        for viewer, heading in ((self.LOCAL, "Current replies"), (self.OWNER, "Owner replies")):
            with self.subTest(user=viewer["user"]):
                c1 = self.ruling(viewer, {"author": viewer["user"]}, recorded=True)
                self.assertIn("<p>Recorded outcome</p>", c1)
                self.assertNotIn("awaiting agent", c1)
                self.assertIn(f"<b>{heading}</b>", c1)

    def test_rollout_and_skill_say_to_bump_open_rulings_before_multiuser(self):
        rollout = re.sub(r"\s+", " ", (Path(__file__).resolve().parent.parent / "docs" / "multiuser.md").read_text(encoding="utf-8"))
        skill = re.sub(r"\s+", " ", SKILL_MD.read_text(encoding="utf-8"))
        self.assertIn("Before enabling, each responsible publishing session increments `v` on every still-open ruling card", rollout)
        self.assertIn("Before multiuser is enabled, increment `v` on every ruling card of yours that is still open", skill)

    def test_local_viewer_sees_the_local_contract_not_the_configured_owner(self):
        c1 = self.ruling({"user": None, "permission": "write", "canResolveConflicts": True})
        self.assertIn("Awaiting the local user’s decision", c1)
        self.assertIn("A local user can answer this ruling.", c1)
        self.assertNotIn("owner-synthetic", c1)
        self.assertNotIn("Only the project owner can answer this ruling.", c1)

    def test_multiuser_viewer_still_sees_the_configured_owner(self):
        c1 = self.ruling({"user": "writer-synthetic", "permission": "write", "canResolveConflicts": False})
        self.assertIn("Only owner-synthetic can answer this ruling.", c1)
        self.assertIn("Only the project owner can answer this ruling.", c1)


class WaitingLayoutTest(unittest.TestCase):
    """#2: each waiting item is a stacked block whose lines wrap instead of squeezing."""

    def render(self, stuck, items=WAITING_ITEMS):
        state = {"viewer": {"user": None, "permission": "read"}, "read": "ok", "logRead": "ok", "view": {"replies": []},
                 "status": {"title": "T", "needsYou": [], "stuck": stuck, "waitingOnOthers": items}}
        return run_page(self, "dashboard.js", state, "/d/acme/x/", WAITING_DRIVER)

    def blocks(self, html):
        return re.findall(r'<li class="wait">.*?</li>', html, re.S)

    def line(self, block, name):
        m = re.search(r'<div class="def wait-' + name + r'">(.*?)</div>', block, re.S)
        self.assertIsNotNone(m, f"wait-{name} missing in {block}")
        return m.group(1)

    def test_each_item_is_a_stacked_block(self):
        out = self.render([])
        self.assertEqual(out["count"], "11")
        blocks = self.blocks(out["html"])
        self.assertEqual(len(blocks), 11)
        self.assertEqual(out["html"].count("<li"), 11)
        for item, block in zip(WAITING_ITEMS, blocks):
            with self.subTest(item=item.get("id") or item["what"]):
                head = re.search(r'<div class="wait-head"><span class="wait-what">(.*?)</span>', block, re.S)
                self.assertIsNotNone(head)
                expected_what = (f"<b>{item['id']}</b> " if "id" in item else "") + item["what"].replace("<", "&lt;").replace(">", "&gt;")
                self.assertEqual(head.group(1), expected_what)
                self.assertTrue(self.line(block, "who").startswith(f'Waiting for: <b>{item.get("who", "other")}</b>'))
                if "nextAction" in item:
                    self.assertEqual(self.line(block, "next"), f'<b>Next:</b> {item["nextAction"]} — '
                                                              f'{item.get("nextOwner", "owner not reported")}')
                else:
                    self.assertEqual(self.line(block, "next"), "Next action: not published")
                since = self.line(block, "since")
                if "since" in item:
                    self.assertTrue(since.startswith(f'Waiting since <time data-t="{item["since"]}"'), since)
                else:
                    self.assertTrue(since.startswith("Facts checked"), since)
                # Line order: head, who, next, speed up, estimate, since/facts, messages.
                marks = ["wait-head", "wait-who", "wait-next", "wait-speed", "wait-estimate", "wait-since"]
                if "id" in item:
                    marks.append("item-messages")
                positions = [block.index(m) for m in marks]
                self.assertEqual(positions, sorted(positions))
                # itemMessages needs a unique string id; legacy items without one get none.
                if "id" in item:
                    self.assertIn('<div class="item-messages"><span class="muted">Ask / comment</span></div>', block)
                else:
                    self.assertNotIn("item-messages", block)
        self.assertNotIn("<img", out["html"])

    def test_status_is_a_wrapping_label(self):
        blocks = self.blocks(self.render([])["html"])
        for item, block in zip(WAITING_ITEMS, blocks):
            label = "Upcoming · not needed yet" if item.get("phase") == "upcoming" else item.get("status")
            with self.subTest(item=item.get("id") or item["what"]):
                spans = re.findall(r'<span class="([^"]*)">([^<]*)</span>', block)
                if label is None:
                    self.assertFalse([c for c, _ in spans if c.split()[0] == "tag"])
                    continue
                classes = [c for c, text in spans if text == label]
                self.assertEqual(len(classes), 1, block)
                self.assertEqual(classes[0].split()[:2], ["tag", "wrap"])
                # The label closes the head line, after the description.
                self.assertLess(block.index("wait-what"), block.index(label), block)
                self.assertLess(block.index(label), block.index("wait-who"))
        self.assertIn(f'<span class="tag wrap bad">{LONG_STATUS}</span>', blocks[0])
        self.assertIn('<span class="tag wrap ">Upcoming · not needed yet</span>', blocks[6])
        css = (WEB / "app.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"\.tag\.wrap\{[^}]*white-space:normal")
        self.assertRegex(css, r"\.wait-what\{[^}]*min-width:0")
        self.assertRegex(css, r"li\.wait\{[^}]*overflow-wrap:anywhere")

    def test_legacy_item_renders_explicit_unknowns(self):
        blocks = self.blocks(self.render([])["html"])
        legal = blocks[4]
        self.assertEqual(self.line(legal, "who"), "Waiting for: <b>legal</b>")
        self.assertEqual(self.line(legal, "next"), "Next action: not published")
        self.assertEqual(self.line(legal, "speed"), "Speed up: nothing published")
        self.assertEqual(self.line(legal, "estimate"), "Delivery estimate: not published")
        self.assertEqual(self.line(legal, "since"), "Facts checked: unknown")
        # With since but no checkedAt, the since part stays and facts are unknown.
        self.assertRegex(self.line(blocks[7], "since"),
                         r'^Waiting since <time data-t="2026-10-21T10:00:00Z" title="[^"]*"></time> · facts checked: unknown$')
        # checkedAt without since keeps only the facts part.
        self.assertRegex(self.line(blocks[9], "since"), rf'^Facts checked <time data-t="{CHECKED}" title="[^"]*"></time>$')
        self.assertRegex(self.line(blocks[0], "since"),
                         rf'^Waiting since <time data-t="2026-10-20T09:00:00Z"[^>]*></time> · facts checked <time data-t="{CHECKED}"')

    def test_estimates(self):
        blocks = self.blocks(self.render([])["html"])
        checked = rf'checked <time data-t="{CHECKED}" title="[^"]*"></time>$'
        # Future time: Estimate with source and checked time.
        self.assertRegex(self.line(blocks[0], "estimate"),
                         rf'^<b>Estimate:</b> <time data-t="{FUTURE}"[^>]*></time> · per vendor email, ' + checked)
        # Past time: Estimate passed.
        self.assertRegex(self.line(blocks[2], "estimate"),
                         rf'^<b>Estimate passed:</b> was <time data-t="{PAST}"[^>]*></time> · per security lead, ' + checked)
        # Text-only estimate.
        self.assertRegex(self.line(blocks[8], "estimate"), r"^<b>Estimate:</b> after the design review · per design lead, " + checked)
        # Fact times carry no age warning (#2 defers thresholds).
        html = "".join(blocks)
        self.assertNotIn("activity-age", html)
        self.assertNotIn("data-checked", html)
        self.assertNotIn("out of date", html)

    def test_dependency_links_only_safe_urls(self):
        blocks = self.blocks(self.render([])["html"])
        self.assertEqual(self.line(blocks[0], "who"), 'Waiting for: <b>vendor</b> · <a href="https://vendor.example/t/4411" '
                                                      'target="_blank" rel="noopener noreferrer">Vendor ticket 4411</a>')
        who = self.line(blocks[3], "who")
        self.assertEqual(who, 'Waiting for: <b>ops</b> · local notes <span class="muted">(/home/x)</span>')
        self.assertNotIn("<a", who)

    def test_accelerate_is_verbatim_and_escaped(self):
        blocks = self.blocks(self.render([])["html"])
        self.assertEqual(self.line(blocks[0], "speed"), "<b>Speed up:</b> Ask the vendor account manager to escalate the review")
        self.assertEqual(self.line(blocks[8], "speed"), "<b>Speed up:</b> &lt;img src=x onerror=alert(1)&gt;")
        self.assertNotIn("<img", "".join(blocks))

    def test_new_fields_take_the_same_text_path_as_what(self):
        # Whatever the page does to secret-looking text in `what`, it does to
        # the new fields too.
        items = [{"id": "M1", "what": SECRETISH},
                 {"id": "M2", "what": "x", "accelerate": SECRETISH, "dependency": {"label": SECRETISH, "url": "/home/x"},
                  "estimate": {"text": SECRETISH, "source": SECRETISH, "checkedAt": CHECKED}}]
        a, b = self.blocks(self.render([], items)["html"])
        as_what = re.search(r'<span class="wait-what"><b>M1</b> (.*?)</span>', a).group(1)
        self.assertEqual(self.line(b, "speed"), "<b>Speed up:</b> " + as_what)
        self.assertEqual(self.line(b, "who"), 'Waiting for: <b>other</b> · ' + as_what + ' <span class="muted">(/home/x)</span>')
        self.assertTrue(self.line(b, "estimate").startswith(f"<b>Estimate:</b> {as_what} · per {as_what}, checked"))

    def test_waiting_gets_full_width_only_without_blockers(self):
        solo = self.render([])
        self.assertEqual(solo["blockers"], ["solo"])
        # Stuck stays rendered, below Waiting, by DOM order (no CSS order).
        self.assertEqual(solo["order"], ["p-waiting", "p-stuck"])
        self.assertEqual(solo["moves"], 1)
        # Only Stuck moves; Waiting (and focus inside it) is never detached.
        self.assertEqual(solo["moved"], ["p-stuck"])
        # Re-rendering in the same state never re-inserts a panel.
        self.assertGreaterEqual(solo["rerenders"], 2)
        self.assertEqual(solo["rerenderMoves"], 0)
        blocker = [{"id": "B1", "what": "CI is red", "waitingOn": "infra"}]
        pair = self.render(blocker)
        self.assertEqual(pair["blockers"], [])
        self.assertEqual(pair["order"], ["p-stuck", "p-waiting"])
        self.assertEqual(pair["moves"], 0)
        self.assertEqual(pair["rerenderMoves"], 0)
        # A non-object entry is not a blocker.
        self.assertEqual(self.render(["junk", None])["blockers"], ["solo"])
        css = (WEB / "app.css").read_text(encoding="utf-8")
        self.assertIn(".pair.solo{grid-template-columns:minmax(0,1fr)}", css)
        self.assertNotRegex(css, r"(?<![-\w])order:")

    def test_flips_within_one_session_move_only_stuck(self):
        state = {"viewer": {"user": None, "permission": "read"}, "read": "ok", "logRead": "ok", "view": {"replies": []},
                 "status": {"title": "T", "needsYou": [], "stuck": [], "waitingOnOthers": WAITING_ITEMS}}
        start, blocked, same, cleared = run_page(self, "dashboard.js", state, "/d/acme/x/", FLIP_DRIVER)
        self.assertEqual(start, {"order": ["p-waiting", "p-stuck"], "blockers": ["solo"], "moves": 1, "moved": ["p-stuck"]})
        # A blocker appears: Stuck returns to the front, solo is removed, one move.
        self.assertEqual(blocked, {"order": ["p-stuck", "p-waiting"], "blockers": [], "moves": 2, "moved": ["p-stuck"] * 2})
        # Another poll in the same state moves nothing.
        self.assertEqual(same, blocked)
        # Stuck empties again: Stuck goes below Waiting, solo is back, one more move.
        self.assertEqual(cleared, {"order": ["p-waiting", "p-stuck"], "blockers": ["solo"], "moves": 3, "moved": ["p-stuck"] * 3})


# #15: a POST answers the attachment-name refusal with the real patterns from
# state.json, until `answer` is set to a success body. FileReader reads a stub
# file's body as a data URL. secret-spans.js loads from the page's directory.
TASK_LINK_DRIVER = BLOCKERS_STUB + """
(async () => {
  await tick();
  const body = (id) => byId(id).children[".body"].innerHTML;
  process.stdout.write(JSON.stringify({waiting: body("p-waiting"), stuck: body("p-stuck"), tasks: body("p-tasks")}));
})().catch((e) => { console.error(e); process.exit(1); });
"""

MAX_SAFE = 2 ** 53 - 1
# Task ids, the reference, and whether it resolves. Python and the page must agree on each.
TASK_REFERENCES = [
    (["T1"], "T1", True), ([12], "12", True), ([12.0], "12", True), (["12"], "12", True), ([0], "0", True), ([-12], "-12", True),
    ([MAX_SAFE], str(MAX_SAFE), True), ([-MAX_SAFE], str(-MAX_SAFE), True), ([float(MAX_SAFE)], str(MAX_SAFE), True),
    ([12, "12"], "12", False), ([12, 12.0], "12", False), (["T1", "T1"], "T1", False), ([], "T1", False), (["T2"], "T1", False),
    ([12], "12.0", False), ([12], "012", False), ([12], " 12", False), (["12"], "12 ", False), ([12.0], "12.0", False),
    ([True], "true", False), ([True], "True", False), ([False], "false", False), ([None], "null", False), ([None], "None", False),
    ([None], "undefined", False), ([1.5], "1.5", False), ([1e21], "1e+21", False), ([1e21], "1000000000000000000000", False),
    ([[1]], "1", False), ([[1]], "[1]", False), ([{}], "[object Object]", False), ([MAX_SAFE + 1], str(MAX_SAFE + 1), False),
    ([-MAX_SAFE - 1], str(-MAX_SAFE - 1), False),
]


class WaitingTaskLinkTest(unittest.TestCase):
    """#2: one link from a wait to a local task, resolved as validate.py does."""

    def render(self, tasks, waiting=(), stuck=()):
        state = {"viewer": {"user": None, "permission": "read"}, "read": "ok", "logRead": "ok", "view": {"replies": []},
                 "status": {"title": "T", "needsYou": [], "tasks": list(tasks), "stuck": list(stuck), "waitingOnOthers": list(waiting)}}
        return run_page(self, "dashboard.js", state, "/d/acme/x/", TASK_LINK_DRIVER)

    def test_page_and_validate_resolve_every_reference_the_same_way(self):
        for ids, ref, resolves in TASK_REFERENCES:
            tasks = [{"id": i, "title": "Work"} for i in ids]
            doc = {"tasks": tasks, "stuck": [{"id": "B1", "what": "b", "taskId": ref}], "waitingOnOthers": [{"what": "w", "taskId": ref}]}
            with self.subTest(ids=ids, ref=ref):
                self.assertEqual(validate.validate(doc), [])
                self.assertEqual(len(validate.warnings(doc)), 0 if resolves else 2)
                out = self.render(tasks, doc["waitingOnOthers"], doc["stuck"])
                self.assertEqual("Linked task:" in out["waiting"], resolves, out["waiting"])
                self.assertEqual("is missing or ambiguous." in out["waiting"], not resolves, out["waiting"])
                self.assertEqual("Current task:" in out["stuck"], resolves, out["stuck"])
                self.assertEqual("is missing or ambiguous." in out["stuck"], not resolves, out["stuck"])
                # The link has its target, and only the one task resolved links back to the blocker.
                self.assertEqual(out["tasks"].count("Blocker details: B1"), 1 if resolves else 0, out["tasks"])
                if resolves:
                    target = re.search(r'<a href="#(task-[^"]*)">', out["waiting"]).group(1)
                    self.assertEqual(out["tasks"].count(f'id="{target}"'), 1, out["tasks"])

    def test_only_tasks_that_can_be_linked_get_an_anchor(self):
        for ids, anchors in (([12, "12"], 0), (["T1", "T1"], 0), ([True], 0), ([None], 0), ([1.5], 0), ([[1]], 0), ([{}], 0),
                             ([MAX_SAFE + 1], 0), ([12], 1), (["T1"], 1), ([0], 1), ([MAX_SAFE], 1), (["T1", 12, True], 2)):
            with self.subTest(ids=ids):
                tasks = self.render([{"id": i, "title": "Work"} for i in ids])["tasks"]
                self.assertEqual(tasks.count('id="task-'), anchors, tasks)

    def test_linked_line_names_the_task_and_links_to_it(self):
        out = self.render([{"id": "T1", "title": "Fix <bug>", "status": "doing"}], [{"what": "w", "who": "ops", "taskId": "T1"}])
        self.assertIn('<div class="def wait-task">Linked task: <a href="#task-T1">T1 · Fix &lt;bug&gt;</a> '
                      '<span class="tag wrap', out["waiting"])
        self.assertIn(">doing</span></div>", out["waiting"])
        self.assertIn('id="task-T1"', out["tasks"])
        positions = [out["waiting"].index(m) for m in ("wait-who", "wait-task", "wait-next")]
        self.assertEqual(positions, sorted(positions))
        numeric = self.render([{"id": 0, "title": "Zero"}], [{"what": "w", "taskId": "0"}])
        self.assertIn('<a href="#task-0">0 · Zero</a>', numeric["waiting"])
        self.assertIn('id="task-0"', numeric["tasks"])
        untitled = self.render([{"id": "T1"}], [{"what": "w", "taskId": "T1"}])
        self.assertIn('<a href="#task-T1">T1</a>', untitled["waiting"])

    def test_broken_line_is_explicit_and_escaped(self):
        out = self.render([], [{"what": "w", "taskId": "<gone>"}])
        self.assertIn('<div class="warn wait-task">Linked task &lt;gone&gt; is missing or ambiguous.</div>', out["waiting"])
        self.assertNotIn("<a ", out["waiting"])

    def test_a_done_task_changes_nothing_about_the_wait(self):
        items = [{"id": "W1", "what": "first", "taskId": "T1"}, {"id": "W2", "what": "second"}]
        done = self.render([{"id": "T1", "title": "t", "status": "done"}], items)["waiting"]
        doing = self.render([{"id": "T1", "title": "t", "status": "doing"}], items)["waiting"]
        self.assertEqual(len(re.findall(r'<li class="wait">', done)), 2)
        self.assertLess(done.index("first"), done.index("second"))
        self.assertIn(">done</span></div>", done)
        self.assertEqual(re.sub(r'<span class="tag[^>]*>[^<]*</span></div>', "", done),
                         re.sub(r'<span class="tag[^>]*>[^<]*</span></div>', "", doing))
        for absent in ("activity-age", "data-checked", "out of date", "activity"):
            self.assertNotIn(absent, done)

    def test_a_long_task_row_wraps_instead_of_widening_the_page(self):
        tasks = self.render([{"id": "T1", "title": SPACELESS_WHAT, "status": SPACELESS_STATUS}])["tasks"]
        self.assertIn('<div class="row task-row"><span class="grow">', tasks)
        self.assertIn(f'<span class="tag wrap warn">{SPACELESS_STATUS}</span>', tasks)
        css = (WEB / "app.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"\.grow\{[^}]*overflow-wrap:anywhere")
        # The status moves to its own line; a zero flex basis would squeeze the title to nothing.
        self.assertRegex(css, r"\.task-row\{[^}]*flex-wrap:wrap")
        self.assertRegex(css, r"\.task-row>\.grow\{flex:1 1 14em")

    def test_a_blocker_backlink_follows_resolution_and_its_explicit_task(self):
        def rows(tasks, blocker):
            html = self.render(tasks, stuck=[blocker])["tasks"]
            return [row.count("Blocker details:") for row in html.split("<li")[1:]]

        work = lambda *ids: [{"id": i, "title": "Work"} for i in ids]
        for tasks, blocker, expected in (
            (work(12, "12"), {"id": "12", "what": "b", "taskId": "12"}, [0, 0]),
            (work(12, "12"), {"id": "12", "what": "b"}, [0, 0]),
            (work("T1", "T1"), {"id": "T1", "what": "b"}, [0, 0]),
            (work(1.5), {"id": "1.5", "what": "b", "taskId": "1.5"}, [0]),
            (work(1.5), {"id": "1.5", "what": "b"}, [0]),
            (work("T1"), {"id": "T1", "what": "b"}, [1]),
            (work(12), {"id": "12", "what": "b"}, [1]),
            (work("T1", "T2"), {"id": "T1", "what": "b", "taskId": "T2"}, [0, 1]),
            (work("T1"), {"id": "T1", "what": "b", "taskId": "gone"}, [0]),
        ):
            with self.subTest(tasks=[t["id"] for t in tasks], blocker=blocker):
                self.assertEqual(rows(tasks, blocker), expected)

    def test_a_zero_id_shows_on_the_row_the_link_lands_on(self):
        self.assertIn("<b>0</b> Zero", self.render([{"id": 0, "title": "Zero"}])["tasks"])

    def test_no_field_and_no_task_panel_backlink(self):
        task = {"id": "T1", "title": "t", "status": "doing"}
        linked = self.render([task], [{"id": "W1", "what": "w", "taskId": "T1"}])
        plain = self.render([task], [{"id": "W1", "what": "w"}])
        self.assertNotIn("wait-task", plain["waiting"])
        self.assertNotIn("Linked task", plain["waiting"])
        self.assertEqual(linked["tasks"], plain["tasks"])
        self.assertEqual(re.sub(r'<div class="def wait-task">.*?</div>', "", linked["waiting"]), plain["waiting"])


ATTACH_STUB = PAGE_STUB + """
const path = require("path");
// state.noSpans: the matcher failed to load, so the page cannot tell which file.
for (const shared of state.noSpans ? ["interview-copy.js"] : ["secret-spans.js", "interview-copy.js"]) {
  vm.runInContext(fs.readFileSync(path.join(path.dirname(process.argv[2]), shared), "utf8"), ctx);
}
ctx.FileReader = function () {};
ctx.FileReader.prototype.readAsDataURL = function (f) {
  this.result = "data:application/octet-stream;base64," + Buffer.from(f.body).toString("base64");
  setTimeout(() => this.onload(), 0);
};
const posted = [], pageFetch = ctx.fetch;
let answer = null;
ctx.fetch = (url, opts) => {
  if (opts && opts.method === "POST") {
    posted.push(JSON.parse(opts.body));
    if (answer) return Promise.resolve({status: 200, ok: true, text: () => Promise.resolve(JSON.stringify(answer))});
  }
  return pageFetch(url, opts);
};
refusal.text = () => Promise.resolve(JSON.stringify({ok: false, field: "attachment", patterns: state.patterns,
  error: "attachment name looks like a secret: not stored. Rename or remove the file."}));
const file = (name) => ({name, size: 5, type: "", body: "hello"});
const names = (body) => (body.attachments || []).map((a) => a.name);
// Every rendered HTML except the refusal slot, which the drivers keep apart.
const allHtml = () => { const h = []; const walk = (e) => { h.push(e.innerHTML); Object.values(e.children).forEach(walk); };
  Object.values(els).forEach(walk); return h.join(""); };
"""

DASHBOARD_ATTACH_DRIVER = ATTACH_STUB + """
// state.target: the composer (NOTE or a card ID); state.pick: an option index to select first.
const target = state.target;
const slot = stub("slot");
slot.getAttribute = (k) => (k === "data-reject" ? target : null);
const pageQsa = ctx.document.querySelectorAll;
ctx.document.querySelectorAll = (sel) => (sel === "[data-reject]" ? [slot] : pageQsa(sel));
const choose = (files) => (listeners.change || []).forEach((f) => f({target: {getAttribute: (k) => (k === "data-image-picker" ? target : null), files}}));
(async () => {
  const out = {};
  await tick();
  if (state.pick != null) click({"data-act": "opt", "data-id": target, "data-i": String(state.pick)});
  (listeners.input || []).forEach((f) => f({target: {tagName: "TEXTAREA", value: "See the files", hasAttribute: () => true, getAttribute: () => target}}));
  choose([file("notes.md"), file(state.secretName), file(state.tokenName)]);
  await tick();
  // state.focusOn: the data-f key that has focus when sending (box or button).
  // Disabling them while sending drops focus to the body, as in a browser.
  ctx.document.activeElement = {tagName: state.focusOn.startsWith("ta|") ? "TEXTAREA" : "BUTTON", selectionStart: 2, selectionEnd: 5,
    getAttribute: (k) => (k === "data-f" ? state.focusOn : null)};
  click({"data-act": "send", "data-id": target});
  ctx.document.activeElement = ctx.document.body;
  await tick();
  out.focusedAfterRefusal = focused.slice();
  out.panel = slot.innerHTML;
  out.page = allHtml();
  intervals.find((i) => i.ms === 10000).f();
  await tick();
  out.afterPoll = slot.innerHTML;
  out.pageAfterPoll = allHtml();
  click({"data-act": "copyterm", "data-id": target});
  await tick();
  out.copied = copied.slice();
  // Removing a file changes the submission, so the panel goes; draft and other files stay.
  click({"data-act": "removeimage", "data-id": target, "data-i": "2"});
  click({"data-act": "removeimage", "data-id": target, "data-i": "1"});
  await tick();
  out.afterRemove = slot.innerHTML;
  out.pageAfterRemove = allHtml();
  answer = {ok: true, rid: "r-0001", at: "2026-10-25T10:00:00Z", author: null};
  // A successful send restores nothing: focus handling there is unchanged.
  focused.length = 0;
  ctx.document.activeElement = {tagName: "BUTTON", getAttribute: (k) => (k === "data-f" ? "sd|" + target : null)};
  click({"data-act": "send", "data-id": target});
  ctx.document.activeElement = ctx.document.body;
  await tick();
  out.focusedAfterSave = focused.slice();
  out.posted = posted.map((b) => ({text: b.text, option: b.option || null, names: names(b)}));
  out.afterSave = slot.innerHTML;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""

INTERVIEW_ATTACH_DRIVER = ATTACH_STUB + """
const slot = byId("qs:[data-reject-slot]");
slot.getAttribute = (k) => (k === "data-reject-slot" ? "Q1" : null);
const choose = (files) => (listeners.change || []).forEach((f) => f({target: {id: "images", dataset: {}, files}}));
const focusHtml = () => byId("focus").innerHTML;
(async () => {
  const out = {};
  await tick();
  (listeners.change || []).forEach((f) => f({target: {dataset: {field: "option"}, value: "0"}}));
  (listeners.input || []).forEach((f) => f({target: {dataset: {field: "text"}, value: "My answer"}}));
  choose([file("notes.md"), file(state.secretName)]);
  await tick();
  // Focus is in the answer box with a selection; saving disables it, so the
  // browser moves focus to the body. The refusal must hand it back.
  const calls = [], answerBox = byId('qs:[data-focus="answer"]');
  answerBox.focus = () => calls.push("focus");
  answerBox.setSelectionRange = (a, b) => calls.push([a, b]);
  ctx.document.activeElement = {dataset: {focus: "answer"}, selectionStart: 2, selectionEnd: 5};
  click({}, {action: "submit"});
  ctx.document.activeElement = ctx.document.body;
  await tick();
  out.focusCalls = calls.slice();
  out.panel = slot.innerHTML;
  out.notice = byId("notice").textContent;
  out.focus = focusHtml();
  ctx.document.visibilityState = "visible";
  intervals.find((i) => i.ms === 2000).f();
  await tick();
  out.afterPoll = slot.innerHTML;
  out.focusAfterPoll = focusHtml();
  click({}, {action: "copyterm"});
  await tick();
  out.copiedBefore = copied[copied.length - 1];
  // A blocked clipboard shows the copy in a manual-copy box holding the old names.
  clipboardOk = false;
  click({}, {action: "copyterm"});
  await tick();
  out.manualPanel = slot.innerHTML;
  clipboardOk = true;
  // Choosing the files again re-matches the names the page now holds, drops
  // the stale manual copy and makes the next copy say the draft was edited.
  choose([file("notes.md"), file("renamed.txt")]);
  await tick();
  out.afterRename = slot.innerHTML;
  click({}, {action: "copyterm"});
  await tick();
  out.copiedAfter = copied[copied.length - 1];
  answer = {ok: true, rid: "r-0001", at: "2026-10-25T10:00:00Z", author: null};
  // A successful save restores nothing: focus handling there is unchanged.
  calls.length = 0;
  ctx.document.activeElement = {dataset: {focus: "answer"}, selectionStart: 1, selectionEnd: 1};
  click({}, {action: "submit"});
  ctx.document.activeElement = ctx.document.body;
  await tick();
  out.focusCallsAfterSave = calls.slice();
  out.afterSave = slot.innerHTML;
  out.posted = posted.map((b) => ({text: b.text, option: b.option, names: names(b)}));
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


INTERVIEW_PASTE_DRIVER = ATTACH_STUB + """
const choose = (files) => (listeners.change || []).forEach((f) => f({target: {id: "images", dataset: {}, files}}));
const paste = (files, id = "answer") => {
  let prevented = false;
  (listeners.paste || []).forEach((f) => f({target: {id}, clipboardData: {files}, preventDefault() { prevented = true; }}));
  return prevented;
};
(async () => {
  await tick();
  click({}, {action: "mode", mode: state.mode === "amend" ? "answer" : state.mode || "discuss"});
  (listeners.input || []).forEach((f) => f({target: {dataset: {field: "text"}, value: "See screenshot"}}));
  choose([file("notes.md")]); await tick();
  const textPaste = paste([]), unrelatedPaste = paste([file("wrong.png")], "archive-note");
  const imagePaste = paste([file("screen.png")]); await tick();
  const snapshot = byId("focus").innerHTML;
  const overflowPaste = paste(state.overflow || Array.from({length: 4}, () => file("extra.png"))); await tick();
  const limitNotice = byId("notice").textContent;
  answer = {ok: true, rid: "r-0001", author: null};
  click({}, {action: "submit"}); await tick();
  process.stdout.write(JSON.stringify({textPaste, unrelatedPaste, imagePaste, overflowPaste, snapshot, limitNotice, posted}));
})().catch((e) => { console.error(e); process.exit(1); });
"""


class InterviewPasteTest(unittest.TestCase):
    def state(self, mode="discuss"):
        return {"title": "I", "goal": "g", "project": {"id": "acme", "title": "Acme"},
                "discussionLinks": {}, "discussion": {"history": [], "archive": None},
                "view": {"questions": {}, "replies": ([{"id": "Q1", "v": 1, "rid": "r-0000", "interaction": "answer"}]
                                                       if mode == "amend" else []), "pending": []},
                "viewer": {"user": None, "permission": "write"}, "read": "ok", "logRead": "ok",
                "status": {"needsYou": [{"id": "Q1", "v": 1, "ask": "What happened?"}]},
                "delivery": {}, "mode": mode}

    def test_pasted_screenshot_keeps_files_text_and_question_context(self):
        for mode in ("discuss", "answer", "amend"):
            with self.subTest(mode=mode):
                out = run_page(self, "interview.js", self.state(mode), "/d/acme/interview/", INTERVIEW_PASTE_DRIVER)
                self.assertTrue(out["imagePaste"])
                self.assertFalse(out["textPaste"])
                self.assertFalse(out["unrelatedPaste"])
                self.assertIn("notes.md, screen.png", out["snapshot"])
                self.assertIn("See screenshot", out["snapshot"])
                self.assertIn("five", out["limitNotice"])
                self.assertEqual(len(out["posted"]), 1)
                body = out["posted"][0]
                self.assertEqual(body["text"], "See screenshot")
                self.assertEqual(body["interaction"], mode)
                self.assertEqual([f["name"] for f in body["attachments"]], ["notes.md", "screen.png"])
                self.assertEqual([f["data"] for f in body["attachments"]], ["aGVsbG8=", "aGVsbG8="])
                if mode == "discuss":
                    self.assertEqual(body["question"], {"id": "Q1", "v": 1})
                    self.assertEqual(body["id"], "NOTE")
                else:
                    self.assertEqual(body["id"], "Q1")
                    self.assertEqual(body["v"], 1)
                    if mode == "amend":
                        self.assertEqual(body["replaces"], "r-0000")

    def test_paste_limits_include_files_already_selected(self):
        for sizes in ([11 * 1024 * 1024], [10 * 1024 * 1024] * 2):
            with self.subTest(sizes=sizes):
                state = self.state()
                state["overflow"] = [{"name": "large.png", "size": size, "body": "hello"} for size in sizes]
                out = run_page(self, "interview.js", state, "/d/acme/interview/", INTERVIEW_PASTE_DRIVER)
                self.assertIn("10 MiB each and 20 MiB total", out["limitNotice"])
                self.assertEqual([f["name"] for f in out["posted"][0]["attachments"]], ["notes.md", "screen.png"])


class AttachmentNameRefusalTest(unittest.TestCase):
    """#15: both composers name the refused file from the names they hold."""

    # Quoted assignment value: matches in both engines and needs escaping.
    SECRET = 'password="se<b>cret".txt'
    SECRET_HTML = '<code class="reject-ex">password=&quot;se&lt;b&gt;cret&quot;.txt</code>'
    TOKEN = "ghp_" + "a" * 36 + ".pdf"

    def common(self, state, no_spans=False):
        self.assertTrue(redaction.has_secret(self.SECRET))
        self.assertTrue(redaction.has_secret(self.TOKEN))
        return dict(state, patterns=redaction.PATTERNS, secretName=self.SECRET, tokenName=self.TOKEN, noSpans=no_spans)

    def dashboard(self, target="NOTE", pick=None, no_spans=False, focus_on=None):
        card = {"id": "C1", "type": "question", "ask": "Ship it?", "since": "2026-10-24T10:00:00Z",
                "options": [{"label": "Yes"}, {"label": "No"}]}
        state = self.common({"viewer": {"user": None, "permission": "write"}, "read": "ok", "logRead": "ok",
                             "view": {"replies": []}, "status": {"title": "T", "needsYou": [card]},
                             "target": target, "pick": pick, "focusOn": focus_on or "ta|" + target}, no_spans)
        return run_page(self, "dashboard.js", state, "/d/acme/x/", DASHBOARD_ATTACH_DRIVER)

    def interview(self, no_spans=False):
        q = {"id": "Q1", "v": 1, "ask": "Host where?", "why": "w", "options": [{"label": "Hosted"}, {"label": "Home"}]}
        state = self.common({"title": "I", "goal": "g", "project": {"id": "acme", "title": "Acme"}, "discussionLinks": {},
                             "discussion": {"history": [], "archive": None},
                             "view": {"questions": {}, "replies": [], "pending": []},
                             "viewer": {"user": None, "permission": "write"}, "read": "ok", "logRead": "ok",
                             "status": {"needsYou": [q]}, "delivery": {}}, no_spans)
        return run_page(self, "interview.js", state, "/d/acme/interview/", INTERVIEW_ATTACH_DRIVER)

    def test_dashboard_card_reply_keeps_its_option_through_the_refusal(self):
        # Sent with the Send button focused: the refusal focuses that button again.
        out = self.dashboard("C1", pick=0, focus_on="sd|C1")
        self.assertEqual(out["focusedAfterRefusal"], ["data-f=sd|C1"])
        self.assertIn("The names of these 2 attached files look like a secret", out["panel"])
        chip = r'data-f="op\|C1\|0"[^>]*aria-pressed="true"'
        for page in (out["page"], out["pageAfterPoll"], out["pageAfterRemove"]):
            self.assertRegex(page, chip)
        self.assertIn("Selected option: Yes", out["copied"][0].split("\n"))
        self.assertIn("Refused field: attachment name", out["copied"][0].split("\n"))
        self.assertEqual(out["posted"], [
            {"text": "See the files", "option": "Yes", "names": ["notes.md", self.SECRET, self.TOKEN]},
            {"text": "See the files", "option": "Yes", "names": ["notes.md"]}])

    def test_without_the_matcher_both_pages_say_they_cannot_tell_which_file(self):
        out = self.dashboard(no_spans=True)
        self.assertIn("This page could not tell which file. Look for names with passwords, tokens or keys in them.",
                      out["panel"])
        self.assertNotIn("reject-ex", out["panel"])
        self.assertIn("Refused field: attachment name", out["copied"][0].split("\n"))
        out = self.interview(no_spans=True)
        fallback = "This page could not tell which file the server flagged."
        self.assertIn(fallback, out["panel"])
        self.assertNotIn("reject-ex", out["panel"])
        # Without the matcher, new names prove nothing either: still the fallback.
        self.assertIn(fallback, out["afterRename"])
        self.assertNotIn("matches the server’s patterns now", out["afterRename"])

    def test_dashboard_panel_lists_the_matching_files(self):
        out = self.dashboard()
        # Sent from the text box: the refusal focuses it again; a later save does not.
        # The stub's nodes carry no tagName, so the caret is left to browser evidence here.
        self.assertEqual(out["focusedAfterRefusal"], ["data-f=ta|NOTE"])
        self.assertEqual(out["focusedAfterSave"], [])
        panel = out["panel"]
        self.assertIn("The names of these 2 attached files look like a secret, so nothing was sent:", panel)
        self.assertIn(self.SECRET_HTML, panel)
        self.assertIn(f'<code class="reject-ex">{self.TOKEN}</code>', panel)
        self.assertNotIn("notes.md", panel)
        self.assertNotIn("<b>cret", panel)
        self.assertNotIn("could not pinpoint", panel)
        self.assertIn("Rename these files or remove them, then send again. Your draft and files are kept.", panel)
        self.assertIn("Copy for terminal", panel)
        # A poll keeps the panel and every attached file; the second POST shows the draft text kept.
        self.assertEqual(out["afterPoll"], panel)
        for page in (out["page"], out["pageAfterPoll"]):
            self.assertIn("<figcaption>notes.md</figcaption>", page)
            self.assertIn("<figcaption>password=&quot;se&lt;b&gt;cret&quot;.txt</figcaption>", page)
        copied = out["copied"][0].split("\n")
        # Labelled like the grill-me block, so SKILL.md's rule applies to both.
        self.assertIn("Refused field: attachment name", copied)
        self.assertIn("Attachments were not copied; handle them separately: notes.md, " + self.SECRET + ", " + self.TOKEN,
                      copied)
        self.assertEqual(out["afterRemove"], "")
        self.assertEqual(out["posted"], [
            {"text": "See the files", "option": None, "names": ["notes.md", self.SECRET, self.TOKEN]},
            {"text": "See the files", "option": None, "names": ["notes.md"]}])
        self.assertEqual(out["afterSave"], "")

    def test_interview_panel_lists_matching_files_and_follows_new_choices(self):
        out = self.interview()
        # Focus and the selection return to the answer box after the refusal, not after a save.
        self.assertEqual(out["focusCalls"], ["focus", [2, 5]])
        self.assertEqual(out["focusCallsAfterSave"], [])
        panel = out["panel"]
        self.assertIn("The server refused the attachment name as a possible secret. Nothing was saved.", panel)
        self.assertIn("The name of this attached file looks like a secret:", panel)
        self.assertIn(self.SECRET_HTML, panel)
        self.assertNotIn("notes.md", panel)
        self.assertNotIn("<b>cret", panel)
        self.assertNotIn("could not pinpoint", panel)
        self.assertIn("Rename the file and choose your files again, or choose them again without it. "
                      "Then save again. Your draft is kept.", panel)
        self.assertIn("Not saved: the server refused the attachment name as a possible secret.", out["notice"])
        # The slot, the draft, the chosen option and the file list survive the refusal and a poll.
        for focus in (out["focus"], out["focusAfterPoll"]):
            self.assertIn('data-reject-slot="Q1"', focus)
            self.assertIn(">\nMy answer</textarea>", focus)
            self.assertIn('value="0" checked', focus)
            self.assertIn("notes.md, password=&quot;se&lt;b&gt;cret&quot;.txt", focus)
        self.assertEqual(out["afterPoll"], panel)
        before = out["copiedBefore"].split("\n")
        self.assertIn("Refused field: attachment name", before)
        self.assertIn("Attachments were not copied; handle them separately: notes.md, " + self.SECRET, before)
        self.assertIn("Draft text, complete and unchanged, between the marker lines:", before)
        self.assertIn('data-focus="manual-copy"', out["manualPanel"])
        self.assertIn("se&lt;b&gt;cret", out["manualPanel"])
        # New files: re-matched, the stale manual copy is gone, the next copy says edited.
        self.assertIn("No attached file name matches the server’s patterns now.", out["afterRename"])
        self.assertNotIn("reject-ex", out["afterRename"])
        self.assertNotIn("manual-copy", out["afterRename"])
        self.assertNotIn("se&lt;b", out["afterRename"])
        after = out["copiedAfter"].split("\n")
        self.assertIn("Draft edited after the refusal. The server has not checked this version.", after)
        self.assertIn("Draft text, complete, between the marker lines:", after)
        self.assertIn("Attachments were not copied; handle them separately: notes.md, renamed.txt", after)
        self.assertNotIn(self.SECRET, out["copiedAfter"])
        self.assertEqual(out["afterSave"], "")
        self.assertEqual(out["posted"], [
            {"text": "My answer", "option": "Hosted", "names": ["notes.md", self.SECRET]},
            {"text": "My answer", "option": "Hosted", "names": ["notes.md", "renamed.txt"]}])


# #43: a layout model in client pixels. The question list box spans y=200 to
# 600 with 4px padding, each entry is 100px tall, and the question pane starts
# 300px down the document. state.innerHeight sets the window height (800, the
# whole list on screen, unless given). Window scrolls, scrollIntoView calls and
# focus calls are recorded.
INTERVIEW_NAV_DRIVER = PAGE_STUB + """
const ENTRY = 100, NAV_TOP = 200, NAV_BOTTOM = 600, PAD = 4, MAIN_TOP = 300;
const nav = byId("questions"), main = byId("focus"), doc = ctx.document, box = byId('qs:[data-focus="answer"]');
const scrolls = [], intoView = [], mainFocus = [], restored = [], entryFocus = [];
let navHtml = "", navWrites = 0, navScroll = 0, focusHtml = "", narrow = false, active = doc.body;
ctx.innerHeight = state.innerHeight || 800;
// A browser clamps the offset at 0 and may drop it when the list is rewritten;
// model the worst case. Rewriting also detaches a focused entry.
Object.defineProperty(nav, "scrollTop", {get: () => navScroll, set: (v) => { navScroll = Math.max(0, v); }});
Object.defineProperty(nav, "innerHTML", {get: () => navHtml, set: (v) => {
  navHtml = v; navWrites++; nav.scrollTop = 0; if (active.inNav) active = doc.body; }});
nav.getBoundingClientRect = () => ({top: NAV_TOP, bottom: NAV_BOTTOM});
const ids = () => Array.from(navHtml.matchAll(/data-id="([^"]*)"/g), (m) => m[1]);
const current = () => (/data-id="([^"]*)" data-focus="[^"]*" aria-current="step"/.exec(navHtml) || [])[1];
const entryRect = () => { const top = NAV_TOP + PAD + ids().indexOf(current()) * ENTRY - nav.scrollTop; return {top, bottom: top + ENTRY}; };
nav.children['[aria-current="step"]'] = {getBoundingClientRect: entryRect};
// Rewriting the pane detaches the focused answer box, so focus drops to the body.
const typing = {dataset: {focus: "answer"}, selectionStart: 3, selectionEnd: 7};
Object.defineProperty(doc, "activeElement", {get: () => active, configurable: true});
Object.defineProperty(main, "innerHTML", {get: () => focusHtml, set: (v) => { focusHtml = v; if (active === typing) active = doc.body; }});
box.focus = (o) => { restored.push(o); active = typing; };
box.setSelectionRange = (a, b) => restored.push([a, b]);
main.getBoundingClientRect = () => ({top: MAIN_TOP - ctx.scrollY});
main.focus = (o) => { mainFocus.push(o); active = main; };
main.scrollIntoView = (o) => intoView.push(o);
ctx.scrollTo = (x, y) => { scrolls.push(y); ctx.scrollY = y; };
ctx.matchMedia = () => ({matches: narrow});
const poll = () => { doc.visibilityState = "visible"; intervals.find((i) => i.ms === 2000).f(); return tick(); };
const draftKept = () => focusHtml.includes(">\\nDraft for Q25</textarea>");
(async () => {
  const out = {};
  await tick();
  out.load = {selected: current(), navTop: nav.scrollTop, entry: entryRect(), scrolls: scrolls.slice(), intoView: intoView.length};
  if (!state.full) { process.stdout.write(JSON.stringify(out)); return; }
  // The operator types in the late question, then scrolls the list away from it.
  (listeners.input || []).forEach((f) => f({target: {dataset: {field: "text"}, value: "Draft for Q25"}}));
  active = typing;
  nav.scrollTop = 800;
  // Polls bring a new state for that question, so both the list and the pane are rewritten.
  state.view.questions.Q25 = {state: "saved", blockedBy: []};
  const writes = navWrites;
  await poll();
  await poll();
  out.polls = {navWrites: navWrites - writes, navTop: nav.scrollTop, selected: current(), scrolls: scrolls.slice(),
               intoView: intoView.length, restored: restored.slice(), draftKept: draftKept(), saved: navHtml.includes("Saved · awaiting review")};
  // Selecting a late question while the window is far below the pane's start.
  ctx.scrollY = 1500;
  click({}, {action: "select", id: "Q28"});
  out.select = {selected: current(), navTop: nav.scrollTop, scrolls: scrolls.slice(), mainTop: main.getBoundingClientRect().top,
                mainFocus: mainFocus.slice(), intoView: intoView.length};
  // The pane's start is already visible: the window stays put.
  ctx.scrollY = 100; scrolls.length = 0;
  click({}, {action: "select", id: "Q2"});
  out.selectVisible = {selected: current(), navTop: nav.scrollTop, scrolls: scrolls.slice()};
  click({}, {action: "select", id: "Q25"});
  out.roundTrip = {selected: current(), navTop: nav.scrollTop, draftKept: draftKept()};
  // One column: the existing scrollIntoView path, no window arithmetic.
  narrow = true; ctx.scrollY = 1500; scrolls.length = 0;
  click({}, {action: "select", id: "Q29"});
  out.narrow = {selected: current(), navTop: nav.scrollTop, scrolls: scrolls.slice(), intoView: intoView.slice()};
  narrow = false;
  // A #Q30 link: select it, reveal its entry in the list and the question's start.
  ctx.scrollY = 2000; nav.scrollTop = 0; scrolls.length = 0;
  ctx.location.hash = "#Q30";
  listeners["window:hashchange"].forEach((f) => f());
  out.hash = {selected: current(), navTop: nav.scrollTop, scrolls: scrolls.slice(), shown: focusHtml.includes("<b>Q30 / 30</b>")};
  // Browsing after the link: later polls never pull the list back.
  nav.scrollTop = 50; scrolls.length = 0;
  state.view.questions.Q30 = {state: "postponed", blockedBy: []};
  await poll();
  await poll();
  out.afterHashPolls = {navTop: nav.scrollTop, scrolls: scrolls.slice(), selected: current()};
  // Keyboard focus on a list entry survives a poll that rewrites the list.
  const entry = byId('qs:[data-focus="q-Q3"]');
  entry.focus = (o) => { entryFocus.push(o); active = {dataset: {focus: "q-Q3"}, inNav: true}; };
  active = {dataset: {focus: "q-Q3"}, inNav: true};
  state.view.questions.Q3 = {state: "saved", blockedBy: []};
  const before = navWrites;
  await poll();
  out.entryFocus = {navWrites: navWrites - before, focus: entryFocus.slice(), active: active.dataset.focus, navTop: nav.scrollTop,
                    scrolls: scrolls.slice(), marked: navHtml.includes('data-id="Q3" data-focus="q-Q3"')};
  // One column: a link shows the question's start the way a selection does.
  narrow = true; ctx.scrollY = 2000; nav.scrollTop = 0; scrolls.length = 0; intoView.length = 0;
  ctx.location.hash = "#Q20";
  listeners["window:hashchange"].forEach((f) => f());
  out.narrowHash = {selected: current(), navTop: nav.scrollTop, scrolls: scrolls.slice(), intoView: intoView.slice()};
  narrow = false;
  // A hash naming no question selects the first one at once; a later poll reveals nothing.
  ctx.scrollY = 2000; nav.scrollTop = 900; scrolls.length = 0;
  ctx.location.hash = "#r-3";
  listeners["window:hashchange"].forEach((f) => f());
  out.otherHash = {selected: current(), navTop: nav.scrollTop, scrolls: scrolls.slice()};
  nav.scrollTop = 300; scrolls.length = 0;
  state.view.questions.Q1 = {state: "saved", blockedBy: []};
  await poll();
  out.afterOtherHashPoll = {selected: current(), navTop: nav.scrollTop, scrolls: scrolls.slice()};
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


class InterviewContextTest(unittest.TestCase):
    def render_context(self, fields, permission="write", archive=None):
        question = {"id": "Q1", "v": 1, "ask": "Can you validate the plan?", **fields}
        state = {"title": "I", "goal": "g", "project": {"id": "acme", "title": "Acme"},
                 "discussionLinks": {}, "discussion": {"history": [], "archive": archive},
                 "view": {"questions": {"Q1": {"state": "unanswered", "blockedBy": []}},
                          "replies": [], "pending": []},
                 "viewer": {"user": None, "permission": permission}, "read": "ok", "logRead": "ok",
                 "status": {"needsYou": [question]}, "delivery": {}}
        driver = PAGE_STUB + '(async () => { await tick(); process.stdout.write(JSON.stringify({html: byId("focus").innerHTML})); })();'
        return run_page(self, "interview.js", state, "/d/acme/interview/", driver)["html"]

    def test_collapsed_context_advertises_only_available_material_before_answering(self):
        evidence = [{"label": "Runbook", "url": "https://example.org/runbook"}]
        artifacts = [{"dashboardId": "acme/interview", "name": "plan", "revision": "a" * 64,
                      "title": "Deployment plan"}]
        cases = [
            ({"instructions": "Try the plan"}, "Instructions"),
            ({"detail": "What the operator needs to know"}, "Background"),
            ({"evidence": evidence}, "1 evidence link"),
            ({"artifacts": artifacts}, "1 document"),
            ({"instructions": "Try the plan", "detail": "Background text", "evidence": evidence * 2,
              "artifacts": artifacts * 2}, "Instructions · Background · 2 evidence links · 2 documents"),
        ]
        for fields, inventory in cases:
            with self.subTest(fields=fields):
                html = self.render_context(fields)
                summary = re.search(r'<summary[^>]*>(.*?)</summary>', html, re.S).group(1)
                self.assertIn(f'<span class="context-inventory">{inventory}</span>', summary)
                self.assertIn("Open for guidance before you answer", summary)
                self.assertLess(html.index('data-open="context"'), html.index('aria-label="Question actions"'))
                self.assertNotRegex(html, r'<details[^>]*\sopen(?:[\s=>])')
                self.assertIn('data-focus="context"', html)

    def test_no_supporting_material_has_no_context_prompt(self):
        for fields in ({}, {"instructions": "", "detail": "", "evidence": [], "artifacts": []}):
            with self.subTest(fields=fields):
                html = self.render_context(fields)
                self.assertNotIn('data-open="context"', html)
                self.assertNotIn("Open for guidance", html)

    def test_readonly_and_archived_context_remains_available(self):
        fields = {"detail": "Retained guidance", "evidence": [{"label": "Evidence <title>", "url": "https://example.org/"}]}
        for permission, archive in (("read", None), ("write", {"outcome": "completed", "at": "2026-11-10T10:00:00Z",
                                                             "note": "Done", "unresolved": [], "pending": []})):
            with self.subTest(permission=permission, archive=archive):
                html = self.render_context(fields, permission, archive)
                self.assertIn("Background · 1 evidence link", html)
                self.assertIn("Retained guidance", html)
                self.assertIn("Evidence &lt;title&gt;", html)
                self.assertNotIn('aria-label="Question actions"', html)


class InterviewNavigationTest(unittest.TestCase):
    """#43: the question list scrolls on its own and selection shows the question's start."""

    def run_nav(self, hash_="", full=False, inner_height=None):
        qs = [{"id": f"Q{i}", "v": 1, "ask": f"Question {i}: " + "a longer label " * (i % 4)} for i in range(1, 31)]
        state = {"title": "I", "goal": "g", "project": {"id": "acme", "title": "Acme"}, "discussionLinks": {},
                 "discussion": {"history": [], "archive": None},
                 "view": {"questions": {}, "replies": [], "pending": []},
                 "viewer": {"user": None, "permission": "write"}, "read": "ok", "logRead": "ok",
                 "status": {"needsYou": qs}, "delivery": {}, "hash": "#" + hash_ if hash_ else "", "full": full,
                 "innerHeight": inner_height}
        return run_page(self, "interview.js", state, "/d/acme/interview/", INTERVIEW_NAV_DRIVER)

    def test_direct_link_reveals_its_entry_in_the_list_only(self):
        # Q25's entry spans 2,604-2,704. With the whole list on screen, the list
        # scrolls just enough to end it 4px above the list's bottom edge (600);
        # the window does not move.
        self.assertEqual(self.run_nav("Q25")["load"], {"selected": "Q25", "navTop": 2108, "entry": {"top": 496, "bottom": 596},
                                                       "scrolls": [], "intoView": 0})
        # Before the aside sticks, the list runs past a 500px window: the entry
        # ends 4px above the window's bottom instead, where it can be seen.
        load = self.run_nav("Q25", inner_height=500)["load"]
        self.assertEqual(load, {"selected": "Q25", "navTop": 2208, "entry": {"top": 396, "bottom": 496}, "scrolls": [], "intoView": 0})
        self.assertLessEqual(load["entry"]["bottom"], 500)
        # An entry already in view, no hash, or an unknown ID moves nothing.
        for hash_, selected, top in (("Q3", "Q3", 404), ("", "Q1", 204), ("Q99", "Q1", 204)):
            with self.subTest(hash=hash_):
                self.assertEqual(self.run_nav(hash_)["load"], {"selected": selected, "navTop": 0, "entry": {"top": top, "bottom": top + 100},
                                                               "scrolls": [], "intoView": 0})

    def test_polls_selection_and_hash_changes_keep_or_reveal_the_right_place(self):
        out = self.run_nav("Q25", full=True)
        # Polls rewrite the list, yet its offset, the selection, the draft, focus
        # and caret all survive; nothing scrolls the window or pulls the list back.
        self.assertEqual(out["polls"], {"navWrites": 1, "navTop": 800, "selected": "Q25", "scrolls": [], "intoView": 0,
                                        "restored": [{"preventScroll": True}, [3, 7]], "draftKept": True, "saved": True})
        # A late selection from far down the page brings the question's start to
        # 20px below the top (1500 + (300 - 1500) - 20); the list stays where it was.
        self.assertEqual(out["select"], {"selected": "Q28", "navTop": 800, "scrolls": [280], "mainTop": 20,
                                         "mainFocus": [{"preventScroll": True}], "intoView": 0})
        self.assertEqual(out["selectVisible"], {"selected": "Q2", "navTop": 800, "scrolls": []})
        self.assertEqual(out["roundTrip"], {"selected": "Q25", "navTop": 800, "draftKept": True})
        self.assertEqual(out["narrow"], {"selected": "Q29", "navTop": 800, "scrolls": [], "intoView": [{"block": "start"}]})
        # A hash change selects Q30, scrolls only the list to its entry (3,204 - 596)
        # and brings the question's start into view (2000 + (300 - 2000) - 20).
        self.assertEqual(out["hash"], {"selected": "Q30", "navTop": 2608, "scrolls": [280], "shown": True})
        self.assertEqual(out["afterHashPolls"], {"navTop": 50, "scrolls": [], "selected": "Q30"})
        # A focused list entry is focused again, without scrolling, after a poll rewrites the list.
        self.assertEqual(out["entryFocus"], {"navWrites": 1, "focus": [{"preventScroll": True}], "active": "q-Q3", "navTop": 50,
                                             "scrolls": [], "marked": True})
        # One column: the link reveals its entry (2,204 - 596) and the question's start, as selection does.
        self.assertEqual(out["narrowHash"], {"selected": "Q20", "navTop": 1608, "scrolls": [], "intoView": [{"block": "start"}]})
        # #r-3 names no question: Q1 is selected and revealed at once, and the next poll moves nothing.
        self.assertEqual(out["otherHash"], {"selected": "Q1", "navTop": 0, "scrolls": [280]})
        self.assertEqual(out["afterOtherHashPoll"], {"selected": "Q1", "navTop": 300, "scrolls": []})

    def test_layout_bounds_the_list_on_desktop_and_narrow_screens(self):
        # Complements the behaviour tests above: the real geometry is checked in a browser.
        css = (WEB / "interview.css").read_text(encoding="utf-8")
        desktop, narrow = css.split("@media(max-width:760px)", 1)
        aside = re.search(r"\.interview-layout aside\{([^}]*)\}", desktop).group(1)
        self.assertIn("position:sticky;top:20px", aside)
        self.assertIn("max-height:calc(100vh - 40px)", aside)
        nav = re.search(r"#questions\{([^}]*)\}", desktop).group(1)
        for rule in ("min-height:0", "overflow-y:auto", "padding:4px", "scroll-padding:4px"):
            self.assertIn(rule, nav)
        # Wheel and touch past the list's ends, or over a list too short to
        # scroll, must reach the page: contain blocked that in Chromium.
        self.assertNotIn("overscroll-behavior", css)
        self.assertIn("flex:none", re.search(r"#checkpoint\{([^}]*)\}", desktop).group(1))
        self.assertIn(".interview-layout aside{position:static;display:block;max-height:none}", narrow)
        self.assertRegex(narrow, r"#questions\{[^}]*max-height:max\(12rem,40vh\)")
        # The whole one-column range lists one entry per row in the desktop flow
        # (ID line, label, status), so a long label is not squeezed into a third
        # of the width and an ID is not squeezed into a fixed 25px column.
        narrow_block, phone = narrow.split("@media(max-width:390px)", 1)
        self.assertRegex(narrow_block, r"#questions\{grid-template-columns:1fr;")
        self.assertIn(".question-link{padding:8px}", narrow_block)
        self.assertNotIn("grid-template-columns:25px", css)
        self.assertNotIn("repeat(", narrow_block)
        self.assertNotIn("#questions", phone)
        self.assertNotIn(".question-link", phone)
        # No label is clamped or hidden to make it fit.
        self.assertNotRegex(css, r"line-clamp|text-overflow")


PI_REJECT_DRIVER = """
// Overview composer: a draft refused as a possible secret, then edited.
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const listeners = {};
global.window = global;
global.SecretSpans = require(process.argv[3]);
global.document = {activeElement: null, addEventListener(t, f) { (listeners[t] = listeners[t] || []).push(f); }};
global.scrollY = 0;
global.scrollTo = () => {};
global.fetch = () => Promise.resolve({ok: false, status: 422, text: () => Promise.resolve(JSON.stringify(
  {error: "looks like a secret", field: "text", patterns: [{source: "token=(\\\\S+)", flags: "i", group: 1}]}))});
eval(src);
let selected = null;
const ta = {value: "", selectionStart: 0, selectionEnd: 0, focus() {}, scrollIntoView() {},
            setSelectionRange(a, b) { selected = this.value.slice(a, b); }};
const slot = {innerHTML: ""};
const host = {innerHTML: "", querySelectorAll: () => [], contains: () => true,
  querySelector(sel) {
    if (sel.indexOf('data-pi-f="ta"') >= 0) return this.innerHTML.indexOf('data-pi-f="ta"') >= 0 ? ta : null;
    if (sel === "[data-pi-reject]") return this.innerHTML.indexOf("data-pi-reject") >= 0 ? slot : null;
    return null;
  }};
function fire(type, target) { (listeners[type] || []).forEach(f => f({target, preventDefault() {}})); }
function button(act, card) {
  const b = {disabled: false, getAttribute(k) { return {"data-pi-act": act, "data-pi-card": card, "data-pi-i": "0"}[k]; }};
  return {closest: () => b};
}
function type(text) { ta.value = text; fire("input", Object.assign({}, ta, {getAttribute: () => "ta"})); }
function select() { selected = null; fire("click", button("sel")); return selected; }
const info = {dashboardId: "acme/project-info", role: "orch", permission: "write", unacked: 0,
              cards: [{id: "a", title: "Card A", summary: "s"}], coverage: {}};
const out = {};
(async () => {
  window.ProjectInfo.render(host, info, {canAsk: true});
  fire("click", button("ask", "a"));
  type("see token=abc123 ok");
  fire("click", button("send"));
  await new Promise(r => setImmediate(r));
  out.refused = host.innerHTML;
  out.selRefused = select();
  // Text typed before the match moves it; Select must follow, not reuse old offsets.
  type("more text first, see token=abc123 ok");
  out.moved = slot.innerHTML;
  out.selMoved = select();
  out.cache = host.__piHtml;
  // The secret removed: nothing left to select.
  type("see ok");
  out.cleared = slot.innerHTML;
  out.selCleared = select();
  // Back to exactly the refused text: the panel reads as at refusal time.
  type("see token=abc123 ok");
  out.restored = slot.innerHTML;
  out.host = host.innerHTML;
  type("more text first, see token=abc123 ok");
  // A poll with unchanged data must not rewrite the section (and the textarea).
  window.ProjectInfo.render(host, info, {canAsk: true});
  out.afterPoll = host.innerHTML;
  process.stdout.write(JSON.stringify(out));
})();
"""


class PagesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.srv = server.make_server("127.0.0.1", 0, os.path.join(self.tmp.name, "r"), config.DEFAULTS)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", path, headers={"Host": f"127.0.0.1:{self.port}"})
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp.status, resp.getheader("Content-Type"), body

    def test_assets_served(self):
        for name, ctype, needle in (("app.css", "text/css", b"prefers-color-scheme: light"),
                                    ("dashboard.js", "text/javascript", b"state.json"),
                                    ("overview.js", "text/javascript", b"/api/dashboards"),
                                    ("interview-copy.js", "text/javascript", b"InterviewCopy"),
                                    ("project-info.js", "text/javascript", b"ProjectInfo"),
                                    ("text-format.js", "text/javascript", b"TextFormat")):
            status, got, body = self.get(f"/static/{name}")
            self.assertEqual(status, 200, name)
            self.assertTrue(got.startswith(ctype), got)
            self.assertIn(needle, body)

    def test_project_info_script_shared_by_both_pages(self):
        # #3: one renderer for the overview and the reserved dashboard page,
        # loaded before the page script that calls it.
        for page, script in (("overview.html", "/static/overview.js"), ("dashboard.html", "/static/dashboard.js")):
            html = (WEB / page).read_text(encoding="utf-8")
            with self.subTest(page=page):
                self.assertIn('<script src="/static/project-info.js"></script>', html)
                self.assertLess(html.index("/static/project-info.js"), html.index(script))
                self.assertLess(html.index("/static/secret-spans.js"), html.index("/static/project-info.js"))
                self.assertIn('id="project-info"', html)
        # On the overview the section sits between the dashboards table and the archives.
        overview = (WEB / "overview.html").read_text(encoding="utf-8")
        self.assertLess(overview.index('id="rows"'), overview.index('id="project-info"'))
        self.assertLess(overview.index('id="project-info"'), overview.index('id="rows-tail"'))

    def test_project_info_markers(self):
        script = (WEB / "project-info.js").read_text(encoding="utf-8")
        contract = (Path(__file__).parent.parent / "docs" / "project-info.md").read_text(encoding="utf-8")
        # The page renders only the server-produced object, never the raw status section.
        self.assertNotIn("status.projectInfo", script.replace("never status.projectInfo", ""))
        for needle in ("No watcher armed; the agent is not listening.", "Agent listening", "Watcher expired",
                       "Agent unavailable", "Watcher starting", "not covered: context changed",
                       "Last watcher delivered a wake-up and exited; no watcher is listening now.", "not covered: command changed",
                       "Project information enabled; nothing published yet. Maintained by ",
                       'rel="noopener noreferrer"', '"projectInfo"', "Requests and history",
                       "Nothing is read or done until the agent acknowledges it"):
            self.assertIn(needle, script)
        self.assertIn("no watcher armed; the agent is not listening", contract.lower())
        self.assertIn("Project information enabled; nothing published yet. Maintained by", contract.replace("*", ""))
        self.assertNotIn("sent to agent", script.lower())
        # The request is an ordinary contextual NOTE on the reserved dashboard.
        self.assertIn('{id:"NOTE",v:0,text:text,context:{section:c.section,id:c.id,label:c.label}}', script)
        # No inline handlers (CSP) and no external resources.
        self.assertNotRegex(script, r"\son[a-z]+=")
        self.assertNotRegex(script, r"https?://(?!\[)[a-z]")
        dashboard = (WEB / "dashboard.js").read_text(encoding="utf-8")
        known = re.search(r"var KNOWN=\[([^\]]*)\]", dashboard)
        self.assertIsNotNone(known)
        self.assertIn('"projectInfo"', known.group(1))
        self.assertIn('projectInfo:"title"', dashboard)

    def test_project_info_renders_with_a_stub_dom(self):
        # Behaviour the marker test cannot see: wording per delivery state, escaping,
        # Ask gated on permission, inert links, and the draft keeping its card reference
        # across a poll that carries no section.
        script = WEB / "project-info.js"
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not on PATH")
        with tempfile.TemporaryDirectory() as tmp:
            driver = os.path.join(tmp, "driver.js")
            Path(driver).write_text(PI_DRIVER)
            result = subprocess.run([node, driver, str(script.resolve())], cwd=tmp, timeout=60,
                                    capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        self.assertEqual(out["none"], "")
        self.assertIn("Project information enabled; nothing published yet. Maintained by <b>orch&lt;b&gt;</b>", out["unpublished"])
        self.assertIn("is invalid and not shown: bad &lt;x&gt;", out["invalid"])
        self.assertNotIn("pi-card", out["invalid"])
        self.assertIn("No watcher armed; the agent is not listening.", out["deliv-null"])
        delivered = out["deliv-delivered-unacked"]
        self.assertIn("Last watcher delivered a wake-up and exited; no watcher is listening now.", delivered)
        self.assertNotIn("acknowledgement pending", delivered)
        self.assertIn("2 requests not yet acknowledged", delivered)
        self.assertIn("Watcher starting", out["deliv-starting"])
        self.assertIn("Watcher state: constructor", out["deliv-proto"])
        card = out["card"]
        self.assertNotIn("<img", card)
        self.assertIn("T&quot;&gt;&lt;img src=x onerror=alert(1)&gt;", card)
        self.assertNotIn("<script>", card)
        self.assertNotIn('href="javascript:', card)
        self.assertNotIn('href="//evil', card)
        self.assertIn('href="https://a.example/p?q=&quot;x" target="_blank" rel="noopener noreferrer"', card)
        self.assertIn('href="/d/x/"', card)
        self.assertIn('<span class="tag ok">verified', card)
        self.assertIn("not verified", card)
        self.assertIn('data-pi-act="ask"', card)
        self.assertNotIn(' open>', card)
        self.assertNotIn('data-pi-act="ask"', out["card-reader"])
        # Ask on card A, a poll without the section, the section back: the composer
        # still says A and holds the draft; Ask on B is refused while it is unsent.
        self.assertIn("Regarding <b>a · Card A</b>", out["after-gap"])
        self.assertEqual(out["draft-after-gap"], "question about A")
        self.assertEqual(out["ctx-after-ask-b"], "a")
        self.assertIn("You have an unsent request about Card A", out["after-ask-b"])

    def test_project_info_refusal_follows_draft_edits(self):
        # PR #22 review: Select in draft used the ranges from the refused text after
        # the draft was edited. Like the dashboard page's reply panel, the overview
        # composer re-matches the current draft on every edit.
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not on PATH")
        with tempfile.TemporaryDirectory() as tmp:
            driver = os.path.join(tmp, "driver.js")
            Path(driver).write_text(PI_REJECT_DRIVER)
            result = subprocess.run([node, driver, str((WEB / "project-info.js").resolve()),
                                     str((WEB / "secret-spans.js").resolve())],
                                    cwd=tmp, timeout=60, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = json.loads(result.stdout)
        refused = out["refused"]
        self.assertIn('<p role="alert"><b>Not stored.</b> looks like a secret</p>', refused)
        self.assertIn("This part of your draft looks like a secret.", refused)
        self.assertIn("Your draft is unchanged.", refused)
        self.assertIn("At line 1, column 11", refused)
        self.assertEqual(out["selRefused"], "abc123")
        # Edited: the match moved, Select follows it, and the wording says "still".
        moved = out["moved"]
        self.assertIn("1 part still looks like a secret.", moved)
        self.assertNotIn("Your draft is unchanged.", moved)
        self.assertIn("At line 1, column 28", moved)
        self.assertEqual(out["selMoved"], "abc123")
        self.assertIn("1 part still looks like a secret.", out["cache"])
        # Secret removed: no ranges and no Select; the panel says nothing matches.
        cleared = out["cleared"]
        self.assertNotIn("Select in draft", cleared)
        self.assertNotIn("like a secret", cleared)
        self.assertIn("No part of the current draft matches the server’s patterns.", cleared)
        self.assertIsNone(out["selCleared"])
        # Back to the refused text: unchanged again, as on the dashboard page.
        self.assertIn("This part of your draft looks like a secret.", out["restored"])
        self.assertIn("Your draft is unchanged.", out["restored"])
        # The textarea was never re-rendered while typing, nor by the next poll.
        self.assertEqual(out["host"], refused)
        self.assertEqual(out["afterPoll"], refused)

    def test_interview_drafts_stay_in_memory(self):
        # #6: interview drafts may hold a refused secret, so the page writes no
        # browser storage at all; it only removes the legacy autosave entry.
        status, _, body = self.get("/static/interview.js")
        self.assertEqual(status, 200)
        for needle in (b"setItem", b"localStorage", b"indexedDB", b"getItem"):
            self.assertNotIn(needle, body)
        self.assertEqual(body.count(b"sessionStorage"), 1)
        self.assertIn(b"sessionStorage.removeItem('agent-dashboard.interview.'+who+'.'+dashId)", body)
        self.assertIn(b"InterviewCopy.terminalText", body)
        # post() must keep the 422 metadata the refusal panel needs.
        for needle in (b"r.status===422", b"err.field=", b"err.patterns=", b"err.status=r.status"):
            self.assertIn(needle, body)
        # A textarea drops one leading newline when parsed, so each emits one first.
        for field in (b'data-focus="answer"', b'data-focus="archive-note"', b'data-focus="manual-copy"',
                      b'data-focus="archive-manual-copy"'):
            self.assertRegex(body, re.escape(field) + rb"[^>]*>\\n'\+esc\(")
        # #11: a refused archive note gets its own panel, kept apart from the
        # per-question refusals, with its own select and copy actions.
        for needle in (b"e.status!==422||e.field!=='note'", b"archiveReject={text:archiveNote",
                       b"data-archive-reject-slot", b"action==='archive-copyterm'",
                       b"action==='archive-selspan'", b'interaction:"archive"',
                       b"archiveReject=null;notice='Session archived."):
            self.assertIn(needle, body)
        # The copy builder is pure: no DOM, storage or network.
        status, _, copy = self.get("/static/interview-copy.js")
        self.assertEqual(status, 200)
        for needle in (b"document", b"window", b"Storage", b"indexedDB", b"fetch", b"XMLHttpRequest"):
            self.assertNotIn(needle, copy)
        status, _, spans = self.get("/static/secret-spans.js")
        self.assertEqual(status, 200)
        self.assertIn(b"SecretSpans", spans)

    def test_interview_copy_matches_dashboard_and_skill_markers(self):
        # A missing file is a packaging error, not a reason to skip.
        script = WEB / "interview-copy.js"
        self.assertTrue(script.is_file(), f"{script} is missing")
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not on PATH")
        # The literals SKILL.md teaches agents to recognise, taken from the
        # ordinary composer's source rather than repeated here.
        dashboard = (WEB / "dashboard.js").read_text(encoding="utf-8")
        def literal(prefix):
            found = re.findall(r'"(' + re.escape(prefix) + r'[^"]*)"', dashboard)
            self.assertEqual(len(found), 1, prefix)
            return found[0]
        header = literal("Agent dashboard reply NOT SENT")
        no_reply = literal("No reply was stored")
        begin, end = literal("----- BEGIN DRAFT"), literal("----- END DRAFT")
        self.assertEqual(no_reply, "No reply was stored and there is no reply ID.")
        skill = SKILL_MD.read_text(encoding="utf-8")
        self.assertIn("starting `Agent dashboard reply NOT SENT`", skill)
        self.assertTrue(header.startswith("Agent dashboard reply NOT SENT"))
        self.assertIn(f"`{begin}`", skill)
        self.assertIn(f"`{end}`", skill)

        text = "Første linje 🚀\npassword=hunter22\n  indented last line  "
        base = {"dashboardId": "proj/interview", "questionId": "Q3", "version": 1, "currentVersion": 1,
                "text": text, "files": [], "field": "text", "edited": False}
        cases = [
            dict(base, interaction="answer", option="Hosted"),
            dict(base, interaction="amend", replaces="r-0001", option="Home", files=["notes.md"]),
            dict(base, interaction="discuss", option="Hosted"),
            dict(base, interaction="postpone", trigger="after password=hunter22 rotates", field="trigger"),
            dict(base, interaction="answer", edited=True, version=1, currentVersion=2),
            # The sample the tech lead named: amend with option, attachment and the edited flag.
            dict(base, interaction="amend", replaces="r-0007", option="Hosted", files=["plan.pdf", "notes.md"],
                 edited=True),
            # #11: a refused archive note has no question, version or attachments.
            {"dashboardId": "proj/interview", "interaction": "archive", "outcome": "stopped-early",
             "text": text, "field": "note", "edited": False},
            {"dashboardId": "proj/interview", "interaction": "archive", "outcome": "completed",
             "text": text, "field": "note", "edited": True},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            driver = os.path.join(tmp, "driver.js")
            Path(driver).write_text(COPY_DRIVER)
            result = subprocess.run([node, driver, str(script.resolve())], cwd=tmp, timeout=60,
                                    input=json.dumps(cases), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        outputs = json.loads(result.stdout)
        expected = {
            "answer": ["Question: Q3, version 1", "Interaction: answer", "Selected option: Hosted",
                       "Refused field: answer text", "Attachments: none"],
            "amend": ["Interaction: amend", "Replaces reply: r-0001", "Selected option: Home",
                      "Attachments were not copied; handle them separately: notes.md"],
            "discuss": ["Discussing question: Q3, version 1", "Interaction: discuss", "Refused field: discussion text"],
            "postpone": ["Interaction: postpone", "Revisit trigger: after password=hunter22 rotates",
                         "Refused field: revisit trigger"],
        }
        for ctx, out in zip(cases, outputs):
            with self.subTest(interaction=ctx["interaction"], edited=ctx["edited"]):
                lines = out.split("\n")
                self.assertEqual(lines[:2], [header, no_reply])
                self.assertEqual(lines.count(begin), 1)
                self.assertEqual(lines[-1], end)
                b = lines.index(begin)
                # The complete draft, unchanged and untrimmed, sits between the markers.
                self.assertEqual("\n".join(lines[b + 1:-1]), text)
                context = lines[:b]
                self.assertIn("Dashboard: proj/interview", context)
                for line in expected.get(ctx["interaction"], []) if not ctx["edited"] else []:
                    self.assertIn(line, context)
                if ctx["interaction"] == "amend" and ctx["edited"]:
                    for line in ("Question: Q3, version 1", "Interaction: amend", "Replaces reply: r-0007",
                                 "Selected option: Hosted", "Refused field: answer text",
                                 "Attachments were not copied; handle them separately: plan.pdf, notes.md"):
                        self.assertIn(line, context)
                if ctx["interaction"] == "discuss":
                    # The discussion is stored as NOTE/0; the copy names the question instead.
                    self.assertNotIn("NOTE", out.replace(text, ""))
                    self.assertFalse(any(l.startswith("Selected option") for l in context))
                if ctx["edited"]:
                    self.assertEqual(lines[2], "Draft edited after the refusal. The server has not checked this version.")
                    self.assertIn("Draft text, complete, between the marker lines:", context)
                else:
                    self.assertIn("Draft text, complete and unchanged, between the marker lines:", context)
                if ctx["interaction"] == "archive":
                    start = 3 if ctx["edited"] else 2
                    self.assertEqual(context[start:start + 5], [
                        "", "Dashboard: proj/interview", "Interaction: archive",
                        "Proposed outcome: " + ctx["outcome"], "Refused field: archive note"])
                    self.assertFalse(any(l.startswith(("Question:", "Discussing question:")) for l in context))
                    self.assertFalse(any("Attachments" in l for l in context))
                    self.assertFalse(any(l.startswith(("Selected option", "Revisit trigger", "Replaces reply"))
                                         for l in context))
                    continue
                if ctx["currentVersion"] != ctx["version"]:
                    self.assertIn("Question: Q3, version 1 (the question is now version 2)", context)

    def test_interview_copy_labels_an_attachment_name_refusal(self):
        # #15: field "attachment" is the attachment name, not a generic "submission".
        script = WEB / "interview-copy.js"
        node = node_or_skip(self)
        cases = [{"dashboardId": "proj/interview", "questionId": "Q3", "version": 1, "currentVersion": 1,
                  "interaction": interaction, "text": "Draft", "files": ["notes.md", "token: x.txt"],
                  "field": "attachment", "edited": False} for interaction in ("answer", "amend", "discuss")]
        with tempfile.TemporaryDirectory() as tmp:
            driver = os.path.join(tmp, "driver.js")
            Path(driver).write_text(COPY_DRIVER)
            result = subprocess.run([node, driver, str(script.resolve())], cwd=tmp, timeout=60,
                                    input=json.dumps(cases), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        for out in json.loads(result.stdout):
            lines = out.split("\n")
            self.assertIn("Refused field: attachment name", lines)
            self.assertIn("Attachments were not copied; handle them separately: notes.md, token: x.txt", lines)


ACCESS_DRIVER = PAGE_STUB + """
(async () => {
  await tick();
  const sec = byId("p-access");
  process.stdout.write(JSON.stringify({hidden: sec.hidden, html: sec.querySelector(".body").innerHTML,
                                       count: sec.querySelector("h2 .n").textContent}));
})().catch((e) => { console.error(e); process.exit(1); });
"""


class AccessSectionTest(unittest.TestCase):
    """#47: the owner-only Access section, from viewer.access exactly as the server sends it."""

    def run_access(self, viewer):
        state = {"viewer": viewer, "read": "ok", "logRead": "ok", "view": {"replies": []},
                 "status": {"title": "T"}}
        return run_page(self, "dashboard.js", state, "/d/acme/x/", ACCESS_DRIVER)

    def test_owner_sees_escaped_users_with_plain_source_labels(self):
        rows = [{"user": "owner", "permission": "write", "source": "default"},
                {"user": HOSTILE, "permission": "read", "source": "capped"},
                {"user": "listed", "permission": "write", "source": "dashboard"},
                {"user": "reader", "permission": "read", "source": "project"},
                {"user": "nobody", "permission": "none", "source": "default"},
                {"user": "odd", "permission": "none", "source": "<b>new-source</b>"}]
        out = self.run_access({"user": "owner", "permission": "write", "canResolveConflicts": True, "access": rows})
        self.assertFalse(out["hidden"])
        self.assertEqual(out["count"], "6")
        html = out["html"]
        self.assertNotIn(HOSTILE, html)
        self.assertIn(HOSTILE_ESC, html)
        self.assertNotIn("<b>new-source</b>", html)
        cells = [[unescape(re.sub(r"<[^>]+>", "", c)) for c in re.findall(r"<td>(.*?)</td>", row)]
                 for row in re.findall(r"<tr><td>.*?</tr>", html)]
        self.assertEqual(cells, [
            ["owner (you)", "write", "User default"],
            [HOSTILE, "read", "Inherited write, limited to read"],
            ["listed", "write", "Exact dashboard rule"],
            ["reader", "read", "Project rule"],
            ["nobody", "none", "User default"],
            ["odd", "none", "<b>new-source</b>"]])
        # A capped grant never claims which inheritance path applied.
        note = unescape(re.sub(r"<[^>]+>", "", html.split("</table>")[1]))
        self.assertIn("a project or user-default rule grants write", note)

    def test_section_stays_hidden_without_the_key(self):
        for viewer in ({"user": "reader", "permission": "read", "canResolveConflicts": False},
                       {"user": None, "permission": "write", "canResolveConflicts": True},
                       {"user": "x", "permission": "read", "access": "not a list"}):
            with self.subTest(viewer=viewer):
                out = self.run_access(viewer)
                self.assertTrue(out["hidden"])
                self.assertEqual(out["html"], "")


if __name__ == "__main__":
    unittest.main()
