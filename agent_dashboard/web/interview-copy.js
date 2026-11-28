// Builds the "Copy for terminal" text for an interview submission or archive
// note the server refused as a possible secret. Pure: no DOM, no storage, no network, so node
// can load it in a test. The first two lines and the marker lines match
// dashboard.js, because SKILL.md tells agents how to handle that block.
(function (root) {
"use strict";
var HEADER = "Agent dashboard reply NOT SENT: the server refused it as a possible secret.";
var NO_REPLY = "No reply was stored and there is no reply ID.";
var BEGIN = "----- BEGIN DRAFT (do not edit) -----";
var END = "----- END DRAFT -----";

// The refused field as the composer labels it.
function fieldName(field, interaction) {
  if (field === "trigger") return "revisit trigger";
  if (field === "note") return "archive note";
  if (field === "attachment") return "attachment name";
  if (field !== "text") return "submission";
  return interaction === "discuss" ? "discussion text" : interaction === "postpone" ? "postpone reason" : "answer text";
}

// ctx: {dashboardId, questionId, version (the draft's, as submitted),
// currentVersion, interaction (answer|amend|discuss|postpone|archive), replaces,
// option, trigger, outcome (archive only), text, files (names), field, edited}
function terminalText(ctx) {
  var interaction = ctx.interaction, files = Array.isArray(ctx.files) ? ctx.files : [];
  var current = ctx.currentVersion == null ? ctx.version : ctx.currentVersion;
  var L = [HEADER, NO_REPLY];
  if (ctx.edited) L.push("Draft edited after the refusal. The server has not checked this version.");
  L.push("", "Dashboard: " + ctx.dashboardId);
  if (interaction === "archive") {
    // A refused archive note: nothing was archived. There is no question and
    // no attachment, only the outcome the operator chose.
    L.push("Interaction: archive", "Proposed outcome: " + (ctx.outcome || "(none)"),
      "Refused field: " + fieldName(ctx.field, interaction));
  } else {
    // A discussion is stored as NOTE version 0; name the question it is about instead.
    L.push((interaction === "discuss" ? "Discussing question: " : "Question: ") + ctx.questionId + ", version " + ctx.version +
      (ctx.version !== current ? " (the question is now version " + current + ")" : ""));
    L.push("Interaction: " + interaction);
    if (interaction === "amend") L.push("Replaces reply: " + ctx.replaces);
    if ((interaction === "answer" || interaction === "amend") && ctx.option) L.push("Selected option: " + ctx.option);
    if (interaction === "postpone") L.push("Revisit trigger: " + (ctx.trigger || "(empty)"));
    L.push("Refused field: " + fieldName(ctx.field, interaction));
    L.push(files.length ? "Attachments were not copied; handle them separately: " + files.join(", ") : "Attachments: none");
  }
  L.push("");
  if (!ctx.text) L.push("Draft text: (empty)");
  else L.push("Draft text, complete" + (ctx.edited ? "" : " and unchanged") + ", between the marker lines:", BEGIN, ctx.text, END);
  return L.join("\n");
}

var InterviewCopy = { fieldName: fieldName, terminalText: terminalText };
root.InterviewCopy = InterviewCopy;
if (typeof module !== "undefined" && module.exports) module.exports = InterviewCopy;
})(typeof self !== "undefined" ? self : this);
