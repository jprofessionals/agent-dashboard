// Small, fixed text format for agent-written card and message fields (#25).
// One shared implementation for dashboard.html and interview.html, loaded
// before dashboard.js / interview.js; Node can require() it for tests.
//
// Grammar, applied in one forward pass over the raw text:
// - Fenced blocks come from fenceSegments (#24). Lone CR and CRLF become \n
//   only in the prose between fences, after the split, so the code-block
//   indexes always match fenceSegments(raw) on the Copy path.
// - A whitespace-only line is blank. It ends a paragraph or a list.
// - "- x" / "* x" (0-3 leading spaces or tabs, then space or tab) is a bullet
//   item; "12. x" / "12) x" (1-3 digits) is a numbered item. A marker line
//   starts a list even right after a prose line. No nesting: an indented
//   marker with 0-3 leading spaces is a sibling item.
// - Inside a list, a non-marker line that starts with a space or tab
//   continues the item (its indent is dropped, the newline kept); a line
//   without indent ends the list and starts a paragraph.
// - `code` is a single-backtick pair on one line. Longer backtick runs and an
//   unmatched backtick stay literal.
// - Everything else is literal text: no links, emphasis, headings or HTML.
//
// Output shape (no whitespace between tags; newlines inside <p> and <li>
// are kept, so the container needs white-space: pre-wrap):
//   <p>text</p><ul><li>a</li></ul><ol><li value="3">x</li></ol><p>a <code>b</code></p>
// A fence renders as opts.code(segment, index), where index counts code
// segments only (0-based), or as <pre><code>escaped body</code></pre>.
// Every text piece escapes & < > " ' and backtick here, so the result does
// not depend on the page's own esc().
(function (root) {
"use strict";
// Splits agent text into prose and fenced code blocks. The pages' Copy path
// re-runs this on the raw stored field, so changing it changes copy keys.
// An unclosed fence stays prose, so a stray fence never hides text.
function fenceSegments(text){
  var lines=String(text==null?"":text).replace(/\r\n/g,"\n").split("\n"), out=[], prose=[], i=0, j, open;
  function flush(){var t=prose.join("\n"); if(t!=="") out.push({kind:"text",text:t}); prose=[];}
  while(i<lines.length){
    open=/^```([A-Za-z0-9_+-]*)\s*$/.exec(lines[i]);
    if(open){
      for(j=i+1;j<lines.length&&!/^```\s*$/.test(lines[j]);j++){}
      if(j<lines.length){flush(); out.push({kind:"code",lang:open[1],body:lines.slice(i+1,j).join("\n")}); i=j+1; continue;}
      prose=prose.concat(lines.slice(i)); break;
    }
    prose.push(lines[i]); i++;
  }
  flush();
  return out;
}

var ENTITIES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;", "`": "&#96;" };
function escape(s) {
  return s.replace(/[&<>"'`]/g, function (c) { return ENTITIES[c]; });
}

var BULLET = /^[ \t]{0,3}[-*][ \t]+/;
var NUMBER = /^[ \t]{0,3}(\d{1,3})[.)][ \t]+/;

// Same rule as validate._INLINE_CODE_RE: a newline ends the search for a
// closing backtick, so each line is scanned on its own. The closer is the
// next backtick, as in documents.py:_inline.
function inlineLine(s) {
  var out = [], lit = 0, i = 0, j, e, n = s.length;
  for (;;) {
    i = s.indexOf("`", i);
    if (i < 0) break;
    for (j = i + 1; j < n && s.charCodeAt(j) === 96; j++) {}
    if (j > i + 1) { i = j; continue; }
    e = s.indexOf("`", i + 1);
    if (e < 0) break;
    out.push(escape(s.slice(lit, i)), "<code>", escape(s.slice(i + 1, e)), "</code>");
    lit = i = e + 1;
  }
  out.push(escape(s.slice(lit)));
  return out.join("");
}
function inline(s) {
  return s.split("\n").map(inlineLine).join("\n");
}

function blocks(text) {
  var lines = text.replace(/\r\n?/g, "\n").split("\n"), html = [], kind = "", buf = null, value = "";
  var i, line, m, list;
  function flush() {
    if (buf === null) return;
    var body = inline(buf.join("\n"));
    html.push(kind === "p" ? "<p>" + body + "</p>" : "<li" + (kind === "ol" ? ' value="' + value + '"' : "") + ">" + body + "</li>");
    buf = null;
  }
  function close() {
    flush();
    if (kind === "ul" || kind === "ol") html.push("</" + kind + ">");
    kind = "";
  }
  for (i = 0; i < lines.length; i++) {
    line = lines[i];
    if (line.trim() === "") { close(); continue; }
    list = "ul";
    m = BULLET.exec(line);
    if (!m) { list = "ol"; m = NUMBER.exec(line); }
    if (m) {
      if (kind !== list) { close(); html.push("<" + list + ">"); kind = list; } else flush();
      value = list === "ol" ? String(parseInt(m[1], 10)) : "";
      buf = [line.slice(m[0].length)];
    } else if (kind === "ul" || kind === "ol") {
      if (/^[ \t]/.test(line)) buf.push(line.replace(/^[ \t]+/, ""));
      else { close(); kind = "p"; buf = [line]; }
    } else if (kind === "p") {
      buf.push(line);
    } else {
      kind = "p"; buf = [line];
    }
  }
  close();
  return html.join("");
}

function render(text, opts) {
  var code = opts && typeof opts.code === "function" ? opts.code : null, n = 0;
  return fenceSegments(text).map(function (s) {
    if (s.kind === "text") return blocks(s.text);
    var k = n++;
    if (code) { var h = code(s, k); return h == null ? "" : String(h); }
    return "<pre><code>" + escape(s.body.replace(/\r\n?/g, "\n")) + "</code></pre>";
  }).join("");
}

var TextFormat = { fenceSegments: fenceSegments, render: render };
root.TextFormat = TextFormat;
if (typeof module !== "undefined" && module.exports) module.exports = TextFormat;
})(typeof self !== "undefined" ? self : this);
