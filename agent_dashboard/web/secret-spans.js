// Locates the parts of a rejected draft that matched the server's secret
// patterns. Advisory only: the server decides what is refused.
(function (root) {
"use strict";
function compile(patterns) {
  var out = [];
  (Array.isArray(patterns) ? patterns : []).forEach(function (p) {
    if (!p || typeof p.source !== "string") return;
    var flags = typeof p.flags === "string" ? p.flags : "";
    // No "u" flag: Unicode mode changes case folding and escapes, and the
    // indices must stay in UTF-16 code units, as a textarea counts them.
    var f = "g" + (flags.indexOf("i") >= 0 ? "i" : "") + (flags.indexOf("s") >= 0 ? "s" : "");
    // "group": the secret is that capture group, which ends where the match
    // ends. Anything but a positive integer means the whole match.
    var group = Number.isInteger(p.group) && p.group > 0 ? p.group : 0;
    try { out.push({ re: new RegExp(p.source, f), group: group }); } catch (e) { /* skip; the server stays the gate */ }
  });
  return out;
}
function spans(text, patterns) {
  text = String(text == null ? "" : text);
  var found = [];
  compile(patterns).forEach(function (c) {
    var m, re = c.re;
    re.lastIndex = 0;
    while ((m = re.exec(text)) !== null) {
      // Without the "d" flag there are no group indices; the group's start is
      // its end (the match end) minus its length.
      var end = m.index + m[0].length;
      found.push([c.group ? end - (m[c.group] || "").length : m.index, end]);
      if (m[0] === "") re.lastIndex++;
    }
  });
  // Same merge as redaction.mask(): sort by (start, end), join when start <= previous end.
  found.sort(function (a, b) { return a[0] - b[0] || a[1] - b[1]; });
  var merged = [];
  found.forEach(function (s) {
    var last = merged[merged.length - 1];
    if (last && s[0] <= last[1]) last[1] = Math.max(last[1], s[1]);
    else merged.push([s[0], s[1]]);
  });
  return merged;
}
var SecretSpans = { compile: compile, spans: spans };
root.SecretSpans = SecretSpans;
if (typeof module !== "undefined" && module.exports) module.exports = SecretSpans;
})(typeof self !== "undefined" ? self : this);
