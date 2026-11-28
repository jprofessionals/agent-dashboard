(function(){
"use strict";
// Drafts, attachments and refusals live only in page memory. Nothing typed here
// is written to Web Storage or any other browser store, so a reload loses it.
var D=null, selected=decodeURIComponent(location.hash.slice(1)), drafts={}, images={}, rejects={}, archiveReject=null, busy=false, polling=false, identity=null, locked=false, notice="", error=false;
var dashId=location.pathname.replace(/^\/d\//,"").replace(/\/$/,""), legacyCleared=false, rendered={};
// Set on load and on hashchange only, so polling never pulls the list back to the selection.
var revealNav=true;
var labels={unanswered:"Unanswered",saved:"Saved · awaiting review",reviewed:"Reviewed",conditional:"Conditional",postponed:"Postponed","needs-clarification":"Needs clarification"};
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];});}
function cards(){return D&&D.status&&D.status.needsYou||[];}
function question(){return cards().filter(function(c){return c.id===selected;})[0];}
function draft(){var q=question();return drafts[selected]||(drafts[selected]={v:q&&q.v||1,mode:"answer",text:"",option:null,trigger:""});}
function writeable(){return !locked&&D&&D.viewer.permission==="write"&&D.read==="ok"&&D.logRead==="ok"&&D.discussion&&!D.discussion.error&&!D.discussion.archive;}
function stamp(at){return esc(at?new Date(at).toLocaleString():"Unknown time");}
function url(id){return "/d/"+id.split("/").map(encodeURIComponent).join("/")+"/";}
function safeLink(value){try{var u=new URL(value,location.href);if(!/^https?:$/.test(u.protocol))return null;if(/^\/(d|p)\//.test(value)||/^(127\.0\.0\.1|localhost|\[::1\])$/.test(u.hostname)&&/^\/(d|p)\//.test(u.pathname))return u.pathname+u.search+u.hash;return u.href;}catch(e){return null;}}
function link(label,value){var href=safeLink(value);return href?'<a href="'+esc(href)+'">'+esc(label||value)+'</a>':esc(label||value);}
function state(q){return D.view.questions[q.id]||{state:"conditional",blockedBy:[]};}
function badge(s){return '<span class="question-state '+esc(s)+'">'+esc(labels[s]||s)+'</span>';}
function rs(q){return (D.view.replies||[]).filter(function(r){return r.id===q.id||r.question&&r.question.id===q.id;});}
function lastAnswer(q){return rs(q).filter(function(r){return r.v===(q.v||1)&&(r.interaction==="answer"||r.interaction==="amend");}).slice(-1)[0];}
function imageLinks(r){return (r.attachments||[]).map(function(a){var href='attachments/'+encodeURIComponent(r.rid)+'/'+encodeURIComponent(a.filename), image=a.contentType==='image/png'||a.contentType==='image/jpeg';return '<a href="'+href+'"'+(image?'':' download="'+esc(a.name)+'"')+'>'+(image?'<img class="reply-image" loading="lazy" alt="'+esc(a.name)+'" src="'+href+'">':esc(a.name))+'</a>';}).join(" ");}
// The service masked possible secrets in this stored reply (#18). There is no
// reveal; the stored log is not changed.
function redactedNote(r){return r.redacted===true?'<p class="redacted-note" role="note">Some content in this reply is masked as a possible secret.</p>':'';}
function threadHistory(q){
  var thread=rs(q), records=(D.discussion.history||[]).filter(function(r){return r.card.id===q.id;}).sort(function(a,b){return a.card.v-b.card.v;});
  var h='<details data-open="thread"><summary>Discussion and answer history ('+thread.length+')</summary>';
  h+=thread.length?thread.map(function(r){var a=r.latestAck;return '<article class="exchange" id="'+esc(r.rid)+'"><header><b>'+esc(r.author===null?"Local user":r.author||"Unknown user")+'</b><span>'+esc(r.interaction||"reply")+' · v'+esc(r.question?r.question.v:r.v)+' · '+stamp(r.at)+'</span></header>'+(r.option?'<p class="choice"><b>'+esc(r.option)+'</b></p>':"")+(r.text?richHtml(r.text,"h","m:"+r.rid):"")+(r.replaces?'<p class="muted">Amends '+esc(r.replaces)+'; original retained.</p>':"")+(r.revisitWhen?'<p><b>Revisit:</b> '+esc(r.revisitWhen)+'</p>':"")+imageLinks(r)+redactedNote(r)+(r.acks||[]).map(function(a,i){return '<div class="agent-response"><div class="muted">Agent · '+esc(a.state)+' · '+stamp(a.at)+'</div>'+(a.note?richHtml(a.note,"h","a:"+r.rid+":"+i):"")+(a.record?link("Decision record",a.record):"")+'</div>';}).join("")+(!a?'<span class="question-state saved">'+(r.interaction==="answer"?"Saved; no review requested automatically":"Awaiting agent")+'</span>':"")+'</article>';}).join(""):'<p class="muted">No replies yet.</p>';
  h+='</details><details data-open="versions"><summary>Original question versions ('+records.length+')</summary>';
  h+=records.map(function(r){var c=r.card;return '<article class="exchange"><b>'+esc(c.id)+' · version '+esc(c.v)+'</b><p>'+esc(c.ask)+'</p>'+(c.why?richHtml(c.why,"v","q:"+c.id+":v"+(c.v||1)+":w"):"")+(c.recommendation?'<p><b>Recommendation:</b> '+esc(c.recommendation)+'</p>':"")+'<ul>'+(c.options||[]).map(function(o){return '<li><b>'+esc(o.label)+'</b> '+esc(o.consequence)+'</li>';}).join("")+'</ul><pre>'+esc(JSON.stringify(c,null,2))+'</pre></article>';}).join("");
  return h+'</details>';
}
function composer(q){
  var d=draft(), s=state(q), prior=lastAnswer(q), blocked=s.blockedBy.length>0, stale=d.v!==(q.v||1);
  if(!writeable())return '<p class="readonly">'+(D.discussion.archive?"Archived session · read-only. History and attachments remain available.":"This interview is read-only.")+'</p>';
  if(q.status&&q.status!=="open")return '<p class="readonly">The publisher closed this question. Discuss its outcome or ask for a reopened version.</p>'+ '<button class="btn" data-action="mode" data-mode="discuss">Discuss outcome</button>'+(d.mode==="discuss"?textComposer(q,d):"");
  var h='<div class="actions" aria-label="Question actions">'+['answer','discuss','postpone'].map(function(m){var text=m==="answer"?(prior?"Change answer":"Answer"):m==="discuss"?"Discuss":"Postpone";return '<button type="button" class="btn mode" data-action="mode" data-focus="mode-'+m+'" data-mode="'+m+'" aria-pressed="'+(d.mode===m)+'"'+(busy?' disabled':'')+'>'+text+'</button>';}).join("")+'</div>';
  if(stale)return h+'<p class="conditional-note">This question changed from version '+esc(d.v)+' to '+esc(q.v||1)+'. Your draft is retained. Read the new question before reusing it.</p><pre>'+esc(d.text)+'</pre><button class="btn" data-action="rebind">Use draft with this version</button>';
  if(d.mode==="answer"&&blocked)return h+'<p class="readonly">Answering is paused until prerequisite review. You can still discuss or postpone this question.</p>';
  if(d.mode==="answer"&&(q.options||[]).length)h+='<fieldset class="choices"><legend>'+(q.freeText===false?"Choose an option":"Choose an option, or write your own answer")+'</legend>'+(q.options||[]).map(function(o,i){return '<label><input type="radio" name="option" data-field="option" data-focus="option-'+i+'" value="'+i+'"'+(d.option===o.label?' checked':'')+(busy?' disabled':'')+'><span><b>'+esc(o.label)+'</b>'+(o.consequence?'<small>'+esc(o.consequence)+'</small>':"")+'</span></label>';}).join("")+'</fieldset>';
  return h+textComposer(q,d);
}
function textComposer(q,d){
  var answer=d.mode==="answer", postpone=d.mode==="postpone", prior=lastAnswer(q), allowedText=!answer||q.freeText!==false;
  var h='<div class="composer">';
  // The parser drops one newline right after <textarea>; the extra one keeps a draft's leading blank line.
  if(allowedText)h+='<label for="answer">'+(postpone?"Why postpone?":answer?"Your answer or reasoning":"What would you like to discuss?")+'</label><textarea id="answer" data-field="text" data-focus="answer"'+(busy?' disabled':'')+'>\n'+esc(d.text)+'</textarea>';
  if(postpone)h+='<label for="trigger">When should we revisit this?</label><input id="trigger" type="text" data-field="trigger" data-focus="trigger" value="'+esc(d.trigger)+'"'+(busy?' disabled':'')+'>';
  if(allowedText&&!postpone)h+='<label for="images">Attach files (optional)</label><input id="images" type="file" multiple'+(busy?' disabled':'')+'><div class="composer-help">Paste screenshots into the text field, or choose files. Up to 5 files, 10 MiB each and 20 MiB total.</div><div class="composer-help">'+esc((images[selected]||[]).map(function(f){return f.name;}).join(", "))+'</div>';
  h+='<div class="actions"><button class="btn pri" data-action="submit" data-focus="submit"'+(busy?' disabled':'')+'>'+(busy?"Saving…":postpone?"Save postponement":answer?(prior?"Save changed answer":"Save answer"):"Send discussion")+'</button><button class="btn" data-action="clear" data-focus="clear"'+(busy?' disabled':'')+'>Clear draft</button></div><p class="composer-help">'+(postpone?"Retains the reason and trigger; asks the agent to review. No answer is assumed.":answer?(prior?"Keeps the original answer and requests impact review before dependent questions advance.":"Saves immediately. Continue to independent questions, then request a review when ready."):"Requests an agent response about this exact question and version. Does not answer the question.")+'</p><p class="composer-help">Drafts stay only in this page’s memory. Reloading or leaving the page loses unsaved input.</p>';
  // Filled by fillReject() after render, so typing refreshes the panel without replacing the field.
  var r=rejects[q.id];
  if(r&&modeOf(r.interaction)===d.mode)h+='<div class="reject-slot" data-reject-slot="'+esc(q.id)+'"></div>';
  return h+'</div>';
}

/* Refused as a possible secret. The server sends only its patterns and the
   refused field, never the value; this page finds the ranges itself. The
   refusal lives in memory like the draft and is never stored or sent. */
function modeOf(interaction){return interaction==="amend"?"answer":interaction;}
function fieldName(r){return window.InterviewCopy.fieldName(r.field,r.interaction);}
function fieldValue(d,field){return field==="trigger"?d.trigger||"":d.text||"";}
function lineCol(text,i){
  var ls=i>0?text.lastIndexOf("\n",i-1)+1:0;
  return {line:text.slice(0,ls).split("\n").length, col:Array.from(text.slice(ls,i)).length+1};
}
function spanLabel(text,s,e){
  var last=Math.max(s,e-1);
  if(last>s&&/[\uDC00-\uDFFF]/.test(text.charAt(last))&&/[\uD800-\uDBFF]/.test(text.charAt(last-1)))last--;
  var a=lineCol(text,s), b=lineCol(text,last);
  if(a.line!==b.line)return "Line "+a.line+", character "+a.col+" to line "+b.line+", character "+b.col;
  return "Line "+a.line+", "+(a.col===b.col?"character "+a.col:"characters "+a.col+"–"+b.col);
}
function excerpt(text,s,e){
  var ls=s>0?text.lastIndexOf("\n",s-1)+1:0, le=text.indexOf("\n",e);if(le<0)le=text.length;
  var before=Array.from(text.slice(ls,s)), mid=Array.from(text.slice(s,e)), after=Array.from(text.slice(e,le));
  function nl(h){return h.replace(/\n/g,'<span class="nl">↵</span>');}
  var b=before.length>24?"…"+before.slice(-24).join(""):before.join("");
  var m=mid.length>64?mid.slice(0,40).join("")+" … "+mid.slice(-16).join(""):mid.join("");
  var a=after.length>24?after.slice(0,24).join("")+"…":after.join("");
  return esc(b)+'<mark>'+nl(esc(m))+'</mark>'+esc(a);
}
// The matched parts and Copy for terminal, shared by the composer's panel and
// the archive panel. ns prefixes their data-action and data-focus names; what
// is "draft" or "note", again is the action to retry ("save" or "archive").
function refusalDetails(r,value,name,what,again,ns){
  var n=r.spans.length, h;
  // located is false when nothing matched at refusal time or the field is not one this page can match.
  if(!r.located)h='<p>This page could not pinpoint the part the server flagged. Look for passwords, tokens, keys, or text such as “password=” or “token:”. Rephrase it, then '+again+' again.'+(r.edited?'':' Your '+what+' is unchanged.')+'</p>';
  else if(!n)h='<p>No part of the current '+esc(name)+' matches the server’s patterns. The server has the final say, so '+again+' again to check.</p>';
  else h='<p>'+(r.edited?(n===1?"1 part still looks":n+" parts still look")+' like a secret.':(n===1?"This part":"These "+n+" parts")+' of the '+esc(name)+(n===1?' looks':' look')+' like a secret.')+' Remove or rephrase '+(n===1?"it":"them")+', then '+again+' again.'+(r.edited?'':' Your '+what+' is unchanged.')+'</p><ul class="reject-spans">'+r.spans.map(function(s,i){
      var where=spanLabel(value,s[0],s[1]);
      return '<li><span class="reject-at">'+esc(where)+'</span><button type="button" class="lnk" data-action="'+ns+'selspan" data-i="'+i+'" data-focus="'+ns+'selspan-'+i+'" aria-label="Select '+esc(where.toLowerCase())+' in the '+esc(name)+'">Select in field</button><code class="reject-ex">'+excerpt(value,s[0],s[1])+'</code></li>';
    }).join("")+'</ul>';
  return h;
}
// The server never names the file, so this page matches the names it holds.
// Choosing files again replaces the list, so match the current names, as an
// edited text is re-matched.
function fileNamesDetails(r,names){
  var flagged=window.SecretSpans?names.filter(function(n){return window.SecretSpans.spans(n,r.patterns).length>0;}):[], n=flagged.length;
  // Without the matcher the page knows nothing about the names, old or new.
  var changed=!!window.SecretSpans&&names.join("\n")!==r.files.join("\n");
  if(n)return '<p>'+(n===1?"The name of this attached file looks":"The names of these "+n+" attached files look")+' like a secret:</p><ul class="reject-spans">'+flagged.map(function(f){return '<li><code class="reject-ex">'+esc(f)+'</code></li>';}).join("")+'</ul><p>Rename '+(n===1?"the file":"these files")+' and choose your files again, or choose them again without '+(n===1?"it":"them")+'. Then save again. Your draft is kept.</p>';
  if(changed)return '<p>No attached file name matches the server’s patterns now. The server has the final say, so save again to check.</p>';
  return '<p>This page could not tell which file the server flagged. Look for names with passwords, tokens or keys in them. Rename that file and choose your files again, or choose them again without it. Then save again. Your draft is kept.</p>';
}
function copyActs(r,ns,help){return '<div class="acts"><button type="button" class="btn" data-action="'+ns+'copyterm" data-focus="'+ns+'copyterm">'+(r.termCopied?"Copied":"Copy for terminal")+'</button><span class="muted">'+help+'</span></div>';}
function rejectHtml(id,r){
  var d=drafts[id]||{}, value=fieldValue(d,r.field), name=fieldName(r);
  var h='<div class="reject" role="group" aria-label="Why it was not saved"><b>Why it was not saved</b><p>The server refused the '+esc(name)+' as a possible secret. Nothing was saved.'+(r.field==="text"&&r.interaction==="postpone"?' The revisit trigger is checked after the reason, so it has not been checked yet.':'')+'</p>';
  h+=r.field==="attachment"?fileNamesDetails(r,heldNames(id,r)):refusalDetails(r,value,name,"draft","save","");
  h+=copyActs(r,"","Copies the full draft and its question reference to paste into the agent’s session. Nothing is saved or sent. Remove a real secret first.");
  // The newline after <textarea> is eaten by the HTML parser, so the text keeps its own first line.
  if(r.manual)h+='<label class="manualcopy">Clipboard blocked. Select all of this text and copy it by hand.<textarea id="manual-copy" readonly rows="8" data-focus="manual-copy">\n'+esc(r.manual)+'</textarea></label>';
  return h+'</div>';
}
function fillReject(){
  var el=document.querySelector('[data-reject-slot]');if(!el)return;
  var id=el.getAttribute('data-reject-slot'), r=rejects[id], h=r?rejectHtml(id,r):"";
  // Cached on the element: a freshly rendered slot refills, an unchanged one keeps its selection.
  if(el._html!==h){el._html=h;el.innerHTML=h;}
}

/* A refused archive note. Kept apart from the per-question refusals: it is
   not tied to a question or version, and only a successful archive drops it. */
function archiveRejectHtml(r){
  var value=drafts._archiveNote||"", name="archive note";
  var h='<div class="reject" role="group" aria-label="Why it was not archived"><b>Why it was not archived</b><p>The server refused the archive note as a possible secret. Nothing was archived: the session is still active and still accepts answers, discussion and review requests.</p>';
  h+=refusalDetails(r,value,name,"note","archive","archive-");
  h+=copyActs(r,"archive-","Copies the full note, the dashboard ID and the proposed outcome to paste into the agent’s session. Nothing is archived, saved or sent. Remove a real secret first.");
  if(r.manual)h+='<label class="manualcopy">Clipboard blocked. Select all of this text and copy it by hand.<textarea id="archive-manual-copy" readonly rows="8" data-focus="archive-manual-copy">\n'+esc(r.manual)+'</textarea></label>';
  return h+'</div>';
}
function fillArchiveReject(){
  var el=document.querySelector('[data-archive-reject-slot]');if(!el)return;
  var h=archiveReject?archiveRejectHtml(archiveReject):"";
  if(el._html!==h){el._html=h;el.innerHTML=h;}
}
function refreshArchiveReject(){
  var r=archiveReject;if(!r)return;
  var note=drafts._archiveNote||"";
  r.edited=note!==r.text;
  if(r.located)r.spans=window.SecretSpans.spans(note,r.patterns);
  r.termCopied=false;r.manual="";fillArchiveReject();
}
// Advisory only: re-match the edited field against the patterns from the refusal.
// The file names a resend of this interaction would carry, as submit() builds them.
function heldNames(id,r){
  var q=cards().filter(function(c){return c.id===id;})[0];
  if(r.interaction==="postpone"||modeOf(r.interaction)==="answer"&&q&&q.freeText===false)return [];
  return (images[id]||[]).map(function(f){return f.name;});
}
function refreshReject(id){
  var r=rejects[id], d=drafts[id];if(!r||!d)return;
  // Choosing files again is an edit too: the copy must never call new names unchanged.
  r.edited=d.text!==r.text||(r.interaction==="postpone"&&d.trigger!==r.trigger)||(modeOf(r.interaction)==="answer"&&(d.option||null)!==r.option)||
    heldNames(id,r).join("\n")!==r.files.join("\n");
  if(r.located)r.spans=window.SecretSpans.spans(fieldValue(d,r.field),r.patterns);
  // The manual-copy text describes the old draft; drop it rather than show stale text.
  r.termCopied=false;r.manual="";fillReject();
}
// Fences, paragraphs, lists and inline code come from the shared
// text-format.js, loaded before this script. Each fenced block gets its own
// Copy button. Block key: "i" (instructions) or "d" (detail) plus the 0-based
// index among that field's code blocks, as on the dashboard page.
var codeCopied=null, codeFailed=null;
function codeSegments(text){return window.TextFormat.fenceSegments(text==null?"":String(text)).filter(function(s){return s.kind==="code";});}
function fencedHtml(text,field){
  var n=0;
  return window.TextFormat.fenceSegments(text==null?"":String(text)).map(function(s){
    if(s.kind==="text")return '<div class="rich">'+window.TextFormat.render(s.text,{})+'</div>';
    var k=field+(n++), key=selected+"|"+k;
    return '<div class="code"><div class="ch"><span class="muted">'+esc(s.lang||"command")+'</span>'+
      '<button type="button" class="btn sm" data-action="copycode" data-k="'+k+'" data-focus="copycode-'+k+'" aria-label="Copy '+(field==="d"?"details ":"")+'command '+n+'">'+
      (codeCopied===key?"Copied":codeFailed===key?"Not copied · text selected":"Copy")+'</button></div>'+
      '<pre><code data-code="'+k+'">'+esc(s.body)+'</code></pre></div>';
  }).join("");
}
// Formatted reply text, acknowledgement note or question reason. key names the
// owner of its fenced blocks: "m:<rid>" (reply), "a:<rid>:<ack index>" or
// "q:<id>:v<n>:w" (why of question version n); block n gets "<key>:<n>". The
// same reply can show in History, the saved answer and review checkpoints, so
// place ("h", "s", "r", "c" current why, "v" older versions) keeps Copy
// feedback, focus and the manual selection with the clicked block.
function richHtml(text,place,key){
  var n=0;
  return '<div class="rich">'+window.TextFormat.render(text==null?"":String(text),{code:function(s){
    var k=key+":"+(n++), full=place+"|"+k;
    return '<div class="code"><div class="ch"><span class="muted">'+esc(s.lang||"command")+'</span>'+
      '<button type="button" class="btn sm" data-action="copycode" data-k="'+esc(k)+'" data-p="'+esc(place)+'" data-focus="copycode-'+esc(full)+'" aria-label="Copy command '+n+'">'+
      (codeCopied===full?"Copied":codeFailed===full?"Not copied · text selected":"Copy")+'</button></div>'+
      '<pre><code data-code="'+esc(full)+'">'+esc(s.body)+'</code></pre></div>';
  }})+'</div>';
}
// The raw block body for a key, re-split from the stored field as cards are.
function rawCode(k){
  var m, t=null, n=0, r;
  function reply(rid){return (D.view.replies||[]).filter(function(x){return x.rid===rid;})[0];}
  if((m=/^m:(.+):([0-9]+)$/.exec(k))){r=reply(m[1]);t=r&&r.text;n=+m[2];}
  else if((m=/^a:(.+):([0-9]+):([0-9]+)$/.exec(k))){r=reply(m[1]);var a=r&&(r.acks||[])[+m[2]];t=a&&a.note;n=+m[3];}
  else if((m=/^q:(.+):v([0-9]+):w:([0-9]+)$/.exec(k))){
    var v=+m[2], same=function(c){return c&&c.id===m[1]&&(c.v||1)===v;};
    var c=cards().filter(same)[0]||(D.discussion.history||[]).map(function(h){return h.card;}).filter(same)[0];
    t=c&&c.why;n=+m[3];
  }
  if(t==null)return null;
  var b=codeSegments(t)[n];
  return b?b.body:null;
}
function copyCode(k,place){
  var q=question(), id=selected, body, key, sel;
  if(place!=null){body=rawCode(String(k||""));key=place+"|"+k;sel=key;}
  else {
    var m=/^([id])([0-9]+)$/.exec(String(k||""));if(!q||!m)return;
    var b=codeSegments(m[1]==="d"?q.detail:q.instructions)[+m[2]];body=b&&b.body;key=id+"|"+k;sel=k;
  }
  if(body==null)return;
  copyText(body).then(function(ok){
    codeFailed=ok?null:key;codeCopied=ok?key:null;render();
    if(ok){setTimeout(function(){if(codeCopied===key){codeCopied=null;render();}},2500);return;}
    // render() replaced the clicked button; its place-qualified key finds the same block.
    var el=document.querySelector('code[data-code="'+sel+'"]');
    if(el&&window.getSelection){var rg=document.createRange();rg.selectNodeContents(el);var s=window.getSelection();s.removeAllRanges();s.addRange(rg);}
  });
}
function copyText(text){
  function legacy(){
    var t=document.createElement("textarea");t.value=text;t.setAttribute("readonly","");
    t.style.position="fixed";t.style.opacity="0";document.body.appendChild(t);t.select();
    var ok=false;try{ok=document.execCommand("copy");}catch(e){}
    document.body.removeChild(t);return ok;
  }
  if(navigator.clipboard&&navigator.clipboard.writeText)return navigator.clipboard.writeText(text).then(function(){return true;},function(){return legacy();});
  return Promise.resolve(legacy());
}
function copyForTerminal(id){
  var r=rejects[id], q=cards().filter(function(c){return c.id===id;})[0], d=drafts[id];if(!r||!q||!d)return;
  var files=heldNames(id,r);
  // The draft's current values, so an edit after the refusal is copied (and flagged as edited).
  var text=window.InterviewCopy.terminalText({dashboardId:dashId,questionId:q.id,version:r.v,currentVersion:q.v||1,interaction:r.interaction,replaces:r.replaces,
    option:d.option,trigger:d.trigger,text:d.text,files:files,field:r.field,edited:r.edited});
  deliverCopy(r,text,function(){return rejects[id]===r;},"manual-copy");
}
function copyArchiveForTerminal(){
  var r=archiveReject;if(!r)return;
  // The select is the source of truth: drafts._outcome is only set once it changes.
  var sel=document.getElementById('outcome');
  var text=window.InterviewCopy.terminalText({dashboardId:dashId,interaction:"archive",outcome:sel?sel.value:drafts._outcome||"stopped-early",
    text:drafts._archiveNote||"",field:"note",edited:r.edited});
  deliverCopy(r,text,function(){return archiveReject===r;},"archive-manual-copy");
}
// Pure client-side: copying never saves, acknowledges, requests review or archives.
function deliverCopy(r,text,current,manualKey){
  copyText(text).then(function(ok){
    if(!current())return;
    if(ok){r.manual="";r.termCopied=true;render();setTimeout(function(){if(r.termCopied){r.termCopied=false;render();}},2500);return;}
    r.manual=text;render();
    var t=document.querySelector('[data-focus="'+manualKey+'"]');if(t){t.focus();t.select();}
  });
}
function replace(id,h){var e=document.getElementById(id);if(rendered[id]!==h){rendered[id]=h;e.innerHTML=h;}}
// Scrolls only the question list, never the window, until the selected entry
// is in view (#43). Not scrollIntoView, which would also move the page.
// Before the aside sticks, the list runs past the bottom of the window, so
// aim at the part of it on screen; if none is, at the list itself. The 4px
// match the list's scroll-padding, which keeps the focus ring unclipped.
function revealEntry(){
  var nav=document.getElementById('questions'), el=nav.querySelector('[aria-current="step"]');if(!el)return;
  var n=nav.getBoundingClientRect(), r=el.getBoundingClientRect(), top=Math.max(n.top,0), bottom=Math.min(n.bottom,innerHeight);
  if(bottom<=top){top=n.top;bottom=n.bottom;}
  top+=4;bottom-=4;
  if(r.top<top)nav.scrollTop-=top-r.top;
  else if(r.bottom>bottom)nav.scrollTop+=Math.min(r.bottom-bottom,r.top-top);
}
// After a question change the window keeps its old offset; if that leaves the
// start of the new question above the viewport, scroll back up to it.
function revealMain(){
  var top=document.getElementById('focus').getBoundingClientRect().top;
  if(top<0)scrollTo(0,Math.max(0,scrollY+top-20));
}
function questionContext(q){
  var contents=[], evidence=q.evidence||[], artifacts=q.artifacts||[];
  if(q.instructions)contents.push('Instructions');
  if(q.detail)contents.push('Background');
  if(evidence.length)contents.push(evidence.length+' evidence '+(evidence.length===1?'link':'links'));
  if(artifacts.length)contents.push(artifacts.length+' '+(artifacts.length===1?'document':'documents'));
  if(!contents.length)return '';
  return '<details data-open="context" class="question-context"><summary data-focus="context"><strong>Context, evidence and documents</strong><span class="context-inventory">'+contents.join(' · ')+'</span><span class="context-prompt">Open for guidance before you answer</span></summary><div class="context-body">'+fencedHtml(q.instructions,"i")+fencedHtml(q.detail,"d")+(evidence.length||artifacts.length?'<ul>'+evidence.map(function(e){return '<li>'+link(e.label,e.url)+'</li>';}).join('')+artifacts.map(function(a){return '<li>'+link(a.title,url(a.dashboardId)+'artifacts/'+a.name+'/'+a.revision+'/')+'</li>';}).join('')+'</ul>':'')+'</div></details>';
}
function render(){
  if(!D||locked)return;
  var focused=document.activeElement, key=focused&&focused.dataset.focus, start=focused&&focused.selectionStart, cursorEnd=focused&&focused.selectionEnd, y=scrollY;
  var nav=document.getElementById('questions'), navTop=nav.scrollTop;
  var opened={};document.querySelectorAll('details[data-open]').forEach(function(el){opened[el.dataset.open]=el.open;});
  document.title=D.title;document.getElementById('title').textContent=D.title;document.getElementById('goal').textContent=D.goal||"Challenge assumptions. Make deliberate decisions. Keep the reasoning.";
  var links=D.discussionLinks||{};
  replace('breadcrumb','<a href="/">All projects</a> / <a href="/p/'+esc(dashId.split('/')[0])+'/">'+esc(D.project.title||D.project.id)+'</a>'+(links.originId?' / '+link("Originating dashboard",url(links.originId)):"")+(links.continues?' / '+link("Previous interview",url(links.continues)):""));
  var archive=D.discussion.archive, pending=(D.view.pending||[]).length;
  replace('session',archive?'<div class="archive-banner"><strong>Archived · '+esc(archive.outcome.replace(/-/g," "))+'</strong><span>'+stamp(archive.at)+' · automatic replies disabled · read-only</span><p>'+esc(archive.note)+'</p><p>'+archive.unresolved.length+' unresolved question(s) · '+archive.pending.length+' unprocessed input(s) retained. Archiving does not resolve them.</p></div>':D.discussion.error?'<p class="conditional-note">'+esc(D.discussion.error)+'</p>':"");
  replace('questions','<div class="eyebrow">QUESTIONS · '+cards().length+'</div>'+cards().map(function(q){var s=state(q);return '<button class="question-link" data-action="select" data-id="'+esc(q.id)+'" data-focus="q-'+esc(q.id)+'" aria-current="'+(q.id===selected?'step':'false')+'"><b>'+esc(q.id)+'</b><span class="question-label">'+esc(q.ask)+'</span>'+badge(s.state)+'</button>';}).join(""));
  var covered=new Set();(D.view.replies||[]).filter(function(r){return r.interaction==='review'&&(r.state==='sent'||r.state==='seen');}).forEach(function(r){(r.reviewReplies||[]).forEach(function(rid){covered.add(rid);});});
  var saved=(D.view.replies||[]).filter(function(r){return (r.state==="sent"||r.state==="seen")&&['answer','amend','postpone'].indexOf(r.interaction)>=0&&!covered.has(r.rid);}).length;
  replace('checkpoint','<span>'+saved+' saved input(s) ready for review.'+(covered.size?' '+covered.size+' already requested.':'')+'</span>'+(writeable()?'<button class="btn pri" data-action="review"'+(!saved||busy?' disabled':'')+'>Review answers now</button><span class="muted">One request reviews the saved batch.</span>':""));
  var q=question(), h='';
  if(q){var s=state(q), prior=lastAnswer(q);h='<div class="question-meta"><b>'+esc(q.id)+' / '+cards().length+'</b><span>Version '+esc(q.v||1)+'</span>'+badge(s.state)+'</div><h2>'+esc(q.ask)+'</h2>'+(q.why?'<h3>Why this matters</h3>'+richHtml(q.why,"c","q:"+q.id+":v"+(q.v||1)+":w"):"")+(q.recommendation?'<div class="recommendation"><b>RECOMMENDATION</b><p>'+esc(q.recommendation)+'</p></div>':"");
    if(s.blockedBy.length)h+='<div class="conditional-note"><b>Conditional on '+esc(s.blockedBy.join(", "))+'</b><p>The agent must review the prerequisite answer and prepare this question against it. Independent questions remain available.</p></div>';
    if(prior)h+='<div class="saved-answer"><b>'+(s.state==="reviewed"?"Reviewed answer":"Saved answer")+'</b>'+(prior.option?'<p class="choice"><b>'+esc(prior.option)+'</b></p>':"")+(prior.text?richHtml(prior.text,"s","m:"+prior.rid):"")+imageLinks(prior)+redactedNote(prior)+'</div>';
    h+=questionContext(q)+composer(q);
    h+=threadHistory(q);
  }else h='<p>No questions published yet.</p>';
  replace('focus',h);fillReject();
  var end=archive?'<p>Archived interviews remain accessible from '+link("Archives",'/p/'+dashId.split('/')[0]+'/#archives')+'. To continue, create a new interview linked to this one; the archived record stays unchanged.</p>':writeable()?'<details data-open="archive"><summary>Finish or archive this interview</summary><h3>Archive session</h3><p>Stops automatic replies and makes this session permanently read-only. '+pending+' unprocessed input(s) and unresolved questions remain visible.</p><label for="outcome">Outcome</label><select id="outcome" data-field="outcome"><option value="stopped-early">Stopped early</option><option value="completed">Completed</option><option value="continued">Continued in another interview</option></select><label for="archive-note">Outcome and remaining issues</label><textarea id="archive-note" data-field="archiveNote" data-focus="archive-note">\n'+esc(drafts._archiveNote||"")+'</textarea><label><input id="archive-confirm" type="checkbox"> I understand this freezes the session and stops its listener.</label><div class="actions"><button class="btn" data-action="archive"'+(busy?' disabled':'')+'>Archive session</button></div>'+(archiveReject?'<div class="reject-slot" data-archive-reject-slot></div>':'')+'</details>':"";
  var requests=(D.view.replies||[]).filter(function(r){return r.interaction==="review";});
  if(requests.length)end+='<details data-open="reviews"><summary>Review checkpoints ('+requests.length+')</summary>'+requests.map(function(r){return '<article class="exchange"><b>'+esc(r.author===null?'Local user':r.author||'Unknown user')+'</b> · '+stamp(r.at)+(r.text?richHtml(r.text,"r","m:"+r.rid):"")+imageLinks(r)+redactedNote(r)+'<p>Saved inputs: '+esc((r.reviewReplies||[]).join(", "))+'</p>'+(r.acks||[]).map(function(a,i){return '<p>Agent · '+esc(a.state)+(a.note?':':'')+'</p>'+(a.note?richHtml(a.note,"r","a:"+r.rid+":"+i):"");}).join("")+(!r.latestAck?'<p>Awaiting agent review.</p>':"")+'</article>';}).join("")+'</details>';
  replace('ending',end);fillArchiveReject();
  document.querySelectorAll('details[data-open]').forEach(function(el){if(Object.prototype.hasOwnProperty.call(opened,el.dataset.open))el.open=opened[el.dataset.open];});
  if(drafts._outcome)document.getElementById('outcome')&&(document.getElementById('outcome').value=drafts._outcome);
  document.getElementById('archive-confirm')&&(document.getElementById('archive-confirm').checked=!!drafts._archiveConfirm);
  document.getElementById('notice').textContent=notice;document.getElementById('notice').className=error?'warn':'';
  if(key&&document.activeElement!==focused){var el=document.querySelector('[data-focus="'+key+'"]');if(el){el.focus({preventScroll:true});if(typeof start==='number'&&el.setSelectionRange)el.setSelectionRange(start,cursorEnd);}}
  if(scrollY!==y)scrollTo(0,y);
  if(nav.scrollTop!==navTop)nav.scrollTop=navTop;
  if(revealNav&&question()){revealNav=false;revealEntry();}
}
function deny(message){locked=true;D=null;images={};document.getElementById('title').textContent='Interview unavailable';document.getElementById('goal').textContent='';['questions','checkpoint','focus','ending','session','breadcrumb'].forEach(function(id){document.getElementById(id).textContent='';});document.getElementById('notice').textContent=message;}
function connection(){
  if(!D)return;
  var delivery=D.delivery||{}, state=delivery.state, t=state==='listening'?'Listening for discussion and review requests':state==='delivered'?'Notification sent; waiting for agent':delivery.reason||'Automatic wake-up not confirmed; prompt the agent after requesting review';
  document.getElementById('connection').textContent='Server live · '+t+' · Viewer: '+(D.viewer.user===null?'Local user':D.viewer.user||'Unknown user');
}
function poll(){
  if(polling||locked)return Promise.resolve();polling=true;
  return fetch('state.json',{cache:'no-store',signal:AbortSignal.timeout(15000)}).then(function(r){if([401,403,404].indexOf(r.status)>=0){deny('Access changed. Reload to check access.');return null;}if(!r.ok)throw Error('State unavailable');return r.json();}).then(function(d){
    if(!d)return;var who=JSON.stringify([d.viewer.user,d.viewer.permission]);if(identity!==null&&identity!==who){deny('Viewer or access changed. Reload to check access.');return;}identity=who;D=d;
    // Earlier versions autosaved drafts under this exact key. Remove only that
    // entry, unread: it is never restored, shown or sent.
    if(!legacyCleared){legacyCleared=true;try{sessionStorage.removeItem('agent-dashboard.interview.'+who+'.'+dashId);}catch(e){}}
    if(!D.discussion){deny('This page requires grill-me protocol 1. Reload after publishing interview status.');return;}
    if(!question()&&cards().length)selected=cards()[0].id;
    connection();render();
  }).catch(function(e){document.getElementById('connection').textContent='Server unavailable · unsaved drafts stay on this page until you reload or leave it; retrying';}).finally(function(){polling=false;});
}
function post(path,body){
  if(busy||!writeable())return Promise.reject(Error('Interview is read-only'));
  busy=true;notice='';render();
  return fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(function(r){return r.text().then(function(t){
    var j=null;try{j=JSON.parse(t);}catch(e){}
    if(!r.ok||!j||!j.ok){
      var err=Error(j&&typeof j.error==='string'?j.error:'Request refused (HTTP '+r.status+')');err.status=r.status;
      // A 422 names the refused field and the patterns, never the value.
      if(r.status===422){err.field=j&&typeof j.field==='string'?j.field:'text';err.patterns=j&&Array.isArray(j.patterns)?j.patterns:[];}
      throw err;
    }
    if(Object.prototype.hasOwnProperty.call(j,'author')&&j.author!==D.viewer.user){deny('Submission identity changed. Reload before continuing.');throw Error('Submission identity changed');}
    return j;});}).finally(function(){busy=false;});
}
function showError(e){notice=e.message;error=true;render();}
async function submit(){
  var q=question(), d=draft(), prior=lastAnswer(q), mode=d.mode;
  if(d.v!==(q.v||1))throw Error('Question changed; read the new version before submitting');
  var body={id:mode==='discuss'?'NOTE':q.id,v:mode==='discuss'?0:d.v,text:d.text,interaction:mode==='answer'?(prior?'amend':'answer'):mode};
  if(mode==='answer'&&d.option)body.option=d.option;
  if(mode==='answer'&&q.freeText===false)body.text='';
  if(mode==='answer'&&prior)body.replaces=prior.rid;
  if(mode==='discuss')body.question={id:q.id,v:d.v};
  if(mode==='postpone')body.revisitWhen=d.trigger;
  if(mode!=='postpone'&&images[selected]&&!(mode==='answer'&&q.freeText===false))body.attachments=images[selected].map(function(f){return {name:f.name,data:f.data};});
  // Untrimmed, exactly as sent: match ranges and Copy for terminal both use it.
  var id=q.id, snap={interaction:body.interaction,v:d.v,replaces:body.replaces||null,text:d.text,option:body.option||null,trigger:mode==='postpone'?d.trigger:null,
    files:body.attachments?body.attachments.map(function(f){return String(f.name);}):[]};
  // Saving disables the fields and button, which drops focus to the body. A
  // refusal hands it back to what had it (render's own restore sees only body).
  // The keys are not tied to a question: restore only while the same one is selected,
  // since Back/Forward during the request changes it without moving focus.
  var fe=document.activeElement, fkey=fe&&fe.dataset&&fe.dataset.focus, fs0=fe&&fe.selectionStart, fs1=fe&&fe.selectionEnd, fsel=selected;
  // Keep any earlier refusal until the server answers: only a new 422 replaces it
  // and only a save drops it, so a network or stale-version error keeps the panel.
  try{await post('reply',body);}catch(e){
    if(e.status!==422)throw e;
    snap.field=e.field;snap.patterns=e.patterns;
    snap.spans=(snap.field==='text'||snap.field==='trigger')&&window.SecretSpans?window.SecretSpans.spans(fieldValue(snap,snap.field),snap.patterns):[];
    // Without a local match at refusal time, later re-matching proves nothing.
    snap.located=snap.spans.length>0;snap.edited=false;snap.termCopied=false;snap.manual="";
    rejects[id]=snap;error=true;notice='Not saved: the server refused the '+fieldName(snap)+' as a possible secret. Your draft is kept; the explanation is below it.';render();
    if(fkey&&selected===fsel&&(!document.activeElement||document.activeElement===document.body)){var fel=document.querySelector('[data-focus="'+fkey+'"]');if(fel){fel.focus({preventScroll:true});if(typeof fs0==='number'&&fel.setSelectionRange)fel.setSelectionRange(fs0,fs1);}}
    return;
  }
  drafts[q.id]={v:q.v||1,mode:'answer',text:'',option:null,trigger:''};delete images[q.id];delete rejects[q.id];error=false;notice=mode==='answer'&&!prior?'Answer saved. Continue to another question, or review the saved batch.':'Saved. Agent review requested; other independent questions remain available.';await poll();render();
}
document.addEventListener('click',function(e){var b=e.target.closest('[data-action]');if(!b||b.disabled)return;var action=b.dataset.action;
  if(action==='select'){selected=b.dataset.id;history.replaceState(null,'','#'+encodeURIComponent(selected));render();var main=document.getElementById('focus');main.focus({preventScroll:true});if(matchMedia('(max-width:760px)').matches)main.scrollIntoView({block:'start'});else revealMain();return;}
  // Copying is read-only: it works on archived and read-only interviews too.
  if(action==='copycode'){copyCode(b.dataset.k,b.dataset.p);return;}
  if(!writeable()||busy)return;
  if(action==='mode'){draft().mode=b.dataset.mode;render();return;}
  if(action==='clear'){drafts[selected]={v:question().v||1,mode:draft().mode,text:'',option:null,trigger:''};delete images[selected];delete rejects[selected];render();return;}
  if(action==='rebind'){draft().v=question().v||1;draft().option=null;delete rejects[selected];render();return;}
  if(action==='copyterm'){copyForTerminal(selected);return;}
  if(action==='selspan'){var r=rejects[selected], sp=r&&r.spans[+b.dataset.i], field=r&&document.getElementById(r.field==='trigger'?'trigger':'answer');if(sp&&field){field.focus();try{field.setSelectionRange(sp[0],sp[1]);}catch(err){}}return;}
  if(action==='submit'){submit().catch(showError);return;}
  if(action==='review'){post('reply',{id:'NOTE',v:0,interaction:'review',text:'Review the saved answers, check contradictions and dependencies, and propose conclusions or worthwhile follow-up questions.'}).then(function(){notice='Review requested for the saved batch. Further answers can be saved independently.';error=false;return poll();}).then(render).catch(showError);return;}
  if(action==='archive-copyterm'){copyArchiveForTerminal();return;}
  if(action==='archive-selspan'){var ar=archiveReject, asp=ar&&ar.spans[+b.dataset.i], note=document.getElementById('archive-note');if(asp&&note){note.focus();try{note.setSelectionRange(asp[0],asp[1]);}catch(err){}}return;}
  if(action==='archive'){if(!document.getElementById('archive-confirm').checked){showError(Error('Confirm that this will freeze the session and stop its listener.'));return;}
    // Untrimmed, exactly as sent, like a refused reply's snapshot.
    var archiveNote=drafts._archiveNote||'', outcome=document.getElementById('outcome').value;
    post('discussion/archive',{outcome:outcome,note:archiveNote}).then(function(){archiveReject=null;notice='Session archived. Its URL and full history remain readable.';error=false;return poll();}).then(render).catch(function(e){
      // Only a new note refusal replaces the panel; other errors keep it, and only a successful archive drops it.
      if(e.status!==422||e.field!=='note'){showError(e);return;}
      var spans=window.SecretSpans?window.SecretSpans.spans(archiveNote,e.patterns):[];
      archiveReject={text:archiveNote,patterns:e.patterns,spans:spans,located:spans.length>0,edited:false,termCopied:false,manual:""};
      error=true;notice='Not archived: the server refused the archive note as a possible secret. The session is still active and your note is kept; the explanation is under Archive session.';render();
    });}
});
document.addEventListener('input',function(e){if(!writeable()||busy)return;var field=e.target.dataset.field;if(field==='text'||field==='trigger'){draft()[field]=e.target.value;refreshReject(selected);}if(field==='archiveNote'){drafts._archiveNote=e.target.value;refreshArchiveReject();}});
function canAttach(){
  var q=question();
  return writeable()&&!busy&&q&&draft().v===(q.v||1)&&draft().mode!=='postpone'&&!(draft().mode==='answer'&&q.freeText===false);
}
async function readFiles(files,append){
  if(!canAttach())return;
  var id=selected, who=identity, version=draft().v, current=append?(images[id]||[]):[], incoming=Array.from(files);
  var total=current.concat(incoming).reduce(function(s,f){return s+f.size;},0);
  if(current.length+incoming.length>5||total>20*1024*1024||incoming.some(function(f){return !f.size||f.size>10*1024*1024;})){showError(Error('Use up to five nonempty files, 10 MiB each and 20 MiB total.'));return;}
  busy=true;render();
  try{var loaded=await Promise.all(incoming.map(function(f){return new Promise(function(resolve,reject){var reader=new FileReader();reader.onload=function(){resolve({name:f.name||'pasted-image.png',size:f.size,data:reader.result.split(',')[1]});};reader.onerror=reject;reader.readAsDataURL(f);});}));if(who!==identity||locked)return;if(drafts[id].v!==version)throw Error('Question draft changed while reading files; select them again');images[id]=current.concat(loaded);refreshReject(id);}catch(err){showError(Error('Files could not be read; select them again.'));}finally{busy=false;render();}
}
document.addEventListener('paste',function(e){
  if(e.target.id!=='answer'||!e.clipboardData||!canAttach())return;
  var files=Array.from(e.clipboardData.files);
  if(files.length){e.preventDefault();readFiles(files,true);}
});
document.addEventListener('change',async function(e){
  if(!writeable()||busy)return;var t=e.target;
  if(t.dataset.field==='option'){draft().option=question().options[+t.value].label;refreshReject(selected);}
  if(t.dataset.field==='outcome')drafts._outcome=t.value;
  if(t.id==='archive-confirm')drafts._archiveConfirm=t.checked;
  if(t.id==='images')await readFiles(t.files,false);
});
// A hash that names no question falls back to the first one now, as a poll
// would, so the reveal is not left pending for an unrelated later poll.
window.addEventListener('hashchange',function(){
  selected=decodeURIComponent(location.hash.slice(1));if(!question()&&cards().length)selected=cards()[0].id;
  revealNav=true;render();if(!D||!question())return;
  if(matchMedia('(max-width:760px)').matches)document.getElementById('focus').scrollIntoView({block:'start'});else revealMain();
});
poll();setInterval(function(){if(document.visibilityState==='visible')poll();},2000);
})();
