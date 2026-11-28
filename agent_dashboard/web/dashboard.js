(function(){
"use strict";
/* ---------- constants and state ---------- */
var POLL_MS=10000, TICK_MS=5000, STALE_MS=15*60e3, NOACK_MS=15*60e3;
var DASH_ID=decodeURIComponent(location.pathname.replace(/^\/d\//,"").replace(/\/$/,""));
var LV_KEY=null, viewer=null, viewerKey=null, accessLocked=false, accessEpoch=0;
var project=null, agentRole=null, goal=null, cardViews=Object.create(null), discussions=[];
var TYPES=["ruling","permission","secret","verification","question"];
var KNOWN=["schema","title","updated","needsYou","waitingOnOthers","stuck","tasks","deliverables","events","panels","projectInfo"];

var S=null, readState="init", readError="", logRead="ok", logError="", replies=[], acks=[], local=[];
var server={up:null, downSince:null};
var ui=Object.create(null), drafts=Object.create(null), cache=Object.create(null), gui={answered:false, allEvents:false, allNotes:false, other:Object.create(null)}, polling=false;
var imageDrafts=Object.create(null), imageSerial=0, feedbackTarget=new URLSearchParams(location.search).get("feedback");
var prevVisit=null;
var noteContext=null, noteReplyTo=null, inbox=null, inboxError="", delivery=null, projectInfo=null;
var CONTEXT_FIELDS={tasks:"title",stuck:"what",waitingOnOthers:"what",projectInfo:"title"};

/* ---------- helpers ---------- */
function lvGet(){if(!LV_KEY)return null;try{var v=localStorage.getItem(LV_KEY);var n=v?Date.parse(v):NaN;return isNaN(n)?null:n;}catch(e){return null;}}
function lvSet(t){if(!LV_KEY)return;try{localStorage.setItem(LV_KEY,new Date(t).toISOString());}catch(e){}}
function canWrite(it){return !accessLocked&&viewer&&viewer.permission==="write"&&(!it||!hasConflict(it)||viewer.canResolveConflicts===true);}
function hasConflict(it){return !!it&&(Object.prototype.hasOwnProperty.call(it,"conflict")||!!cardViews[str(it.id)]&&Object.prototype.hasOwnProperty.call(cardViews[str(it.id)],"conflict"));}
function author(r){return !r||!Object.prototype.hasOwnProperty.call(r,"author")?"Unknown user":r.author===null?"Local user":str(r.author);}
function clearProtected(reason){
  imageDrafts=Object.create(null); imageSerial++;
  accessLocked=true; accessEpoch++; viewer=null; LV_KEY=null; prevVisit=null; S=null; replies=[]; acks=[]; local=[]; inbox=null; delivery=null; projectInfo=null; project=null; agentRole=null; goal=null; cardViews=Object.create(null);
  readState="denied"; readError=reason; logError=""; logRead="ok"; noteContext=null; noteReplyTo=null; ui=Object.create(null);
  cache=Object.create(null); panelKeys=null;
  discussions=[]; document.getElementById("p-discussions").hidden=true;
  ["panels","p-tasks-b","p-deliv-b","p-events-b","p-other-b","p-stuck-b","p-waiting-b","p-access-b"].forEach(function(id){var el=document.getElementById(id);if(el)el.innerHTML="";});
}
function esc(v){return String(v==null?"":v).replace(/[&<>"'`]/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;","`":"&#96;"}[c];});}
function arr(v){return Array.isArray(v)?v:[];}
function obj(v){return v&&typeof v==="object"&&!Array.isArray(v)?v:null;}
function str(v){return v==null?"":String(v);}
function clip(s,n){s=str(s).replace(/\s+/g," ").trim();return s.length>n?s.slice(0,n-1)+"…":s;}
function parseT(s){if(!s)return null;var d=new Date(s);return isNaN(d)?null:d;}
function ms(s){var d=parseT(s);return d?d.getTime():0;}
function rel(s){
  var d=parseT(s); if(!d) return "";
  var diff=Date.now()-d.getTime(), a=Math.abs(diff), fut=diff<0, t;
  if(a<45e3) return fut?"in under a minute":"just now";
  if(a<3600e3) t=Math.round(a/60e3)+" min";
  else if(a<48*3600e3) t=Math.round(a/3600e3)+" h";
  else t=Math.round(a/86400e3)+" d";
  return fut?"in "+t:t+" ago";
}
function absT(s){var d=parseT(s);return d?d.toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"}):str(s);}
function tm(s){return s?'<time data-t="'+esc(s)+'" title="'+esc(absT(s))+'"></time>':"";}
function fillTimes(root){var els=root.querySelectorAll("time[data-t]");for(var i=0;i<els.length;i++){var t=rel(els[i].getAttribute("data-t"));if(els[i].textContent!==t)els[i].textContent=t;}}
function empty(t){return '<div class="empty">'+esc(t)+'</div>';}
function tagCls(s){
  s=str(s).toLowerCase();
  if(/block|fail|red|refus|not.approved|reject|missing|down|err/.test(s)) return "bad";
  if(/wait|pending|open|paused|asked|sent|running|unknown|todo|doing|clarif/.test(s)) return "warn";
  if(/done|answer|ok|green|approved|resolved|merged|promoted|ready|live|acted|closed|verified/.test(s)) return "ok";
  return "";
}
function tagEl(s,extra){return s?'<span class="tag '+(extra?extra+' ':'')+tagCls(s)+'">'+esc(str(s).replace(/_/g," "))+'</span>':"";}
function byNewest(k){return function(a,b){return ms(b[k])-ms(a[k]);};}
function U(id){return ui[id]||(ui[id]={});}
function isNew(t){return prevVisit!=null&&ms(t)>prevVisit;}
function setBlock(el,html){
  if(cache[el.id]===html) return false;
  cache[el.id]=html; el.innerHTML=html; fillTimes(el); return true;
}
function setPanel(id,html,count,opts){
  var sec=document.getElementById(id), body=sec.querySelector(".body");
  body.id=body.id||id+"-b";
  setBlock(body,html);
  var n=sec.querySelector("h2 .n"); if(n){var c=count==null?"":String(count); if(n.textContent!==c) n.textContent=c;}
  sec.classList.toggle("alert",!!(opts&&opts.alert));
  sec.classList.toggle("hot",!!(opts&&opts.hot));
}
function linkUrl(value){
  var s=str(value), internal=/^\/(?:d|p)\//.test(s);
  if(!internal&&!/^https?:\/\//i.test(s)) return null;
  try {
    var u=new URL(s,location.href);
    if(!/^https?:$/.test(u.protocol)) return null;
    if(internal&&(u.origin!==location.origin||!/^\/(?:d|p)\//.test(u.pathname))) return null;
    // Published links often use the agent's loopback listener. Keep dashboard
    // navigation on the viewer's proxy/tunnel, including old status documents.
    if(internal||(!u.username&&!u.password&&/^(localhost|127\.0\.0\.1|\[::1\])$/.test(u.hostname)&&/^\/(?:d|p)\//.test(u.pathname)))
      return u.pathname+u.search+u.hash;
    return s;
  } catch(e) { return null; }
}
function linkOrText(label,url){
  var href=linkUrl(url);
  if(href!==null) return '<a href="'+esc(href)+'" target="_blank" rel="noopener noreferrer">'+esc(label||url)+'</a>';
  if(label&&url&&label!==url) return esc(label)+' <span class="muted">('+esc(url)+')</span>';
  return esc(label||url);
}
// The validation is the guard against path injection: build artifact URLs only
// from objects that pass artifactOk.
function artifactOk(a){
  var part=/^[a-z0-9][a-z0-9._-]{0,39}$/, revision=/^[0-9a-f]{64}$/;
  if(!obj(a)||typeof a.dashboardId!=="string"||typeof a.name!=="string"||typeof a.revision!=="string"||typeof a.title!=="string") return false;
  var parts=a.dashboardId.split("/");
  if(parts.length!==2||!parts.every(function(p){return part.test(p)&&p===p.trim();})||!part.test(a.name)||a.name!==a.name.trim()||!revision.test(a.revision)||a.revision.length!==64||!a.title.trim()||a.title!==a.title.trim()||Array.from(a.title).length>200) return false;
  if(Object.prototype.hasOwnProperty.call(a,"status")&&(typeof a.status!=="string"||Array.from(a.status).length>200)) return false;
  if(Object.prototype.hasOwnProperty.call(a,"preview")&&(typeof a.preview!=="string"||! /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/.test(a.preview)||a.preview!==a.preview.trim()||! /\.(png|jpg|jpeg)$/.test(a.preview))) return false;
  return true;
}
function artifactUrl(a){return "/d/"+a.dashboardId+"/artifacts/"+a.name+"/"+a.revision+"/";}
function artifactsHtml(value){
  return arr(value).slice(0,8).map(function(a){
    if(!artifactOk(a)) return "";
    var hasPreview=Object.prototype.hasOwnProperty.call(a,"preview");
    var url=artifactUrl(a);
    return '<figure class="artifact">'+(hasPreview?'<a href="'+esc(url)+'"><img src="'+esc(url+"files/"+a.preview)+'" alt="'+esc(a.title)+'" loading="lazy"></a>':"")+
      '<figcaption><b>'+esc(a.title)+'</b>'+(a.status?'<span class="artifact-status">'+esc(a.status)+'</span>':"")+
      '<a href="'+esc(url)+'">Read full design</a> <span class="muted" title="'+esc(a.revision)+'">revision '+esc(a.revision.slice(0,12))+'</span></figcaption></figure>';
  }).join("");
}
// Fences, paragraphs, lists and inline code come from the shared
// text-format.js, loaded before this script. An unclosed fence stays prose.
function codeSegments(text){return window.TextFormat.fenceSegments(str(text)).filter(function(s){return s.kind==="code";});}
// Each fenced block gets its own Copy button. Block key: "i" (instructions),
// "d" (detail), "w" (why) or "n" (decision on a closed card) plus the block's
// 0-based index among that field's
// code blocks, so data-f="cc|<card id>|i0" stays stable whether or not details
// are open. Prose segments are formatted text, never block markup in a <pre>.
function fencedHtml(text,id,field,st,a,cls){
  var n=0;
  return window.TextFormat.fenceSegments(text).map(function(s){
    if(s.kind==="text") return '<div class="rich'+(cls?" "+cls:"")+'">'+window.TextFormat.render(s.text,{})+'</div>';
    var k=field+(n++);
    return '<div class="code"><div class="ch"><span class="muted">'+esc(s.lang||"command")+'</span>'+
      '<button type="button" class="btn sm" data-act="copycode" data-k="'+k+'" data-f="cc|'+esc(id)+'|'+k+'"'+a+' aria-label="Copy '+(field==="d"?"details ":field==="w"?"reason ":field==="n"?"decision ":"")+'command '+n+'">'+
      (st.codeCopied===k?"Copied":st.codeFailed===k?"Not copied · text selected":"Copy")+'</button></div>'+
      '<pre><code data-f="cx|'+esc(id)+'|'+k+'">'+esc(s.body)+'</code></pre></div>';
  }).join("");
}
function codeBlock(it,k){
  var m=/^([idwn])([0-9]+)$/.exec(str(k)); if(!it||!m) return null;
  var b=codeSegments(m[1]==="d"?it.detail:m[1]==="w"?it.why:m[1]==="n"?it.answer:it.instructions)[+m[2]];
  return b?b.body:null;
}
// Formatted reply text or acknowledgement note. key names the owner of its
// fenced blocks: "m:<rid>" (reply) or "a:<rid>:<ack index>" (acknowledgement);
// block n gets "<key>:<n>". One reply renders in up to three places (message
// list, its History, a card thread), so each place passes its own name and
// Copy feedback, focus and the manual selection stay with the clicked block.
function richHtml(text,cls,place,key){
  var n=0, opts=key?{code:function(s){
    var k=key+":"+(n++), f=esc(place)+"|"+esc(k), full=place+"|"+k;
    return '<div class="code"><div class="ch"><span class="muted">'+esc(s.lang||"command")+'</span>'+
      '<button type="button" class="btn sm" data-act="copycode" data-k="'+esc(k)+'" data-p="'+esc(place)+'" data-f="cc|'+f+'" aria-label="Copy command '+n+'">'+
      (gui.codeCopied===full?"Copied":gui.codeFailed===full?"Not copied · text selected":"Copy")+'</button></div>'+
      '<pre><code data-f="cx|'+f+'">'+esc(s.body)+'</code></pre></div>';
  }}:{};
  return '<div class="rich'+(cls?" "+cls:"")+'">'+window.TextFormat.render(str(text),opts)+'</div>';
}
// The raw block body for a reply or acknowledgement key, from the stored field.
function msgCode(k){
  var m=/^m:(.+):([0-9]+)$/.exec(str(k)), t=null, n=0;
  if(m){var r=allReplies().filter(function(x){return x.rid===m[1];})[0]; if(r) t=r.text; n=+m[2];}
  else if((m=/^a:(.+):([0-9]+):([0-9]+)$/.exec(str(k)))){
    var a=acks.filter(function(x){return x.rid===m[1]&&x.ai===+m[2];})[0]; if(a) t=a.note; n=+m[3];
  }
  if(t==null) return null;
  var b=codeSegments(t)[n];
  return b?b.body:null;
}
// Permission and secret cards repeat their evidence and artifact links above
// the instructions, so the operator reads them before acting.
function requiredReading(it){
  var links=arr(it.evidence).filter(obj).map(function(e){return '<span>'+linkOrText(str(e.label),str(e.url))+'</span>';})
    .concat(arr(it.artifacts).slice(0,8).filter(artifactOk).map(function(x){return '<span><a href="'+esc(artifactUrl(x))+'" title="Read full design">'+esc(x.title)+'</a></span>';}));
  return links.length?'<div class="reqread"><span class="lbl">Required reading:</span>'+links.join("")+'</div>':"";
}
function anchor(kind,id){return kind+"-"+encodeURIComponent(str(id));}
function jumpLink(kind,id,label){return '<a href="#'+esc(encodeURIComponent(anchor(kind,id)))+'">'+esc(label)+'</a>';}
// The text a taskId must equal to refer to a task with this id, or null if it
// cannot be linked. Same rule as task_key in validate.py; change both together.
function taskKey(id){return typeof id==="string"?id:Number.isSafeInteger(id)?String(id):null;}
function findTask(id){
  var key=taskKey(id);
  var found=key===null?[]:arr(S&&S.tasks).filter(function(t){return obj(t)&&taskKey(t.id)===key;});
  return found.length===1?found[0]:null;
}
function activityHtml(task,compact){
  var a=obj(task&&task.activity);
  if(!a) return '<div class="activity"><span class="tag warn">Progress unknown</span> <span class="muted">No activity reported.</span></div>';
  var labels={fixing:"Fixing review feedback", "awaiting-review":"Fix reported ready · awaiting review", idle:"No active work reported", unknown:"Progress unknown"};
  var label=Object.prototype.hasOwnProperty.call(labels,a.state)?labels[a.state]:labels.unknown;
  var h='<div class="activity"><div class="activity-head"><span class="tag '+(a.state==="idle"||label===labels.unknown?"warn":"")+'">'+esc(label)+'</span>'+
    '<span class="muted">Agent report · owner: '+esc(a.owner||"not reported")+'</span></div>';
  if(a.summary) h+='<p>'+esc(a.summary)+'</p>';
  var checked='<div class="def">Progress checked '+(a.checkedAt?tm(a.checkedAt):"at an unknown time")+
    ' <span class="activity-age" data-checked="'+esc(a.checkedAt||"")+'"></span></div>';
  if(compact) return h+checked+'</div>';
  h+='<div><b>Next:</b> '+esc(a.nextAction||"Not reported")+' <span class="muted">— '+esc(a.nextOwner||"owner not reported")+'</span></div>';
  var need=a.needsYouId&&a.needsYouId!=="NOTE"&&findItem(str(a.needsYouId));
  h+='<div class="activity-action"><b>Your action:</b> '+(need&&isOpen(need)?jumpLink("card",need.id,need.ask):a.needsYouId?'<span class="warn">Request unavailable; agent must update it.</span>':"None requested")+'</div>';
  h+=checked;
  if(a.revision) h+='<div class="def">Pushed revision checked: <code>'+esc(a.revision)+'</code></div>';
  var evidence=arr(a.evidence).filter(obj);
  if(evidence.length) h+='<ul class="activity-evidence">'+evidence.map(function(e){
    var revision=e.revision?'<span class="def">revision '+esc(e.revision)+'</span>':"";
    var older=e.revision&&a.revision&&e.revision!==a.revision;
    return '<li>'+linkOrText(str(e.label),str(e.url))+' '+tm(e.at)+
      (older?' <span class="tag warn">Different revision</span>':"")+' '+revision+'</li>';
  }).join("")+'</ul>';
  return h+'</div>';
}
function refreshActivityAge(){
  document.querySelectorAll(".activity-age").forEach(function(el){
    var at=ms(el.getAttribute("data-checked")), stale=!at||Date.now()-at>STALE_MS;
    el.textContent=stale?"· may be out of date; activity is not confirmed":"";
    el.classList.toggle("warn",stale);
  });
}

/* ---------- replies and acks ---------- */
function allReplies(){
  var seen=Object.create(null); replies.forEach(function(r){seen[r.rid]=1;});
  return replies.concat(local.filter(function(l){return !seen[l.rid];}));
}
function repliesFor(id){return allReplies().filter(function(r){return str(r.id)===str(id);}).sort(function(a,b){return ms(a.at)-ms(b.at);});}
function acksFor(rid){
  return acks.map(function(a,i){return {a:a,i:i};}).filter(function(x){return str(x.a.rid)===str(rid);})
    .sort(function(x,y){return (ms(x.a.at)-ms(y.a.at))||(x.i-y.i);}).map(function(x){return x.a;});
}
function stateOf(r){var t=acksFor(r.rid), a=t[t.length-1]; return {state:a?str(a.state):"sent", ack:a||null};}
function stClass(state){return state==="acted"?"acted":state==="needs-clarification"?"nc":state==="rejected"?"rej":state==="seen"?"seen":"sent";}
function trail(state){
  var s=stClass(state), fin=s==="acted"?"on":s==="nc"?"w":s==="rej"?"b":"";
  return '<span class="trail" aria-hidden="true"><i class="on"></i><i class="'+(s!=="sent"?"on":"")+'"></i><i class="'+fin+'"></i></span>';
}
function stateChip(r,ns,short){
  var note=!short&&ns.ack&&ns.ack.note?str(ns.ack.note):"", cls="", txt;
  switch(ns.state){
    case "sent": txt="sent · waiting for the agent"; cls=Date.now()-ms(r.at)>NOACK_MS?"warn":""; break;
    case "seen": txt="seen"; cls="ok"; break;
    case "acted": txt="acted"+(note?": "+note:""); cls="ok"; break;
    case "needs-clarification": txt="needs clarification"+(note?": "+note:""); cls="warn"; break;
    case "rejected": txt="rejected"+(note?": "+note:""); cls="bad"; break;
    default: txt=ns.state||"unknown";
  }
  return '<span class="st '+cls+'" title="'+esc(r.rid+": "+txt)+'">'+trail(ns.state)+'<span class="sttx">'+esc(clip(txt,110))+'</span></span>';
}
function unacked(){
  return allReplies().filter(function(r){return !acksFor(r.rid).length&&Date.now()-ms(r.at)>NOACK_MS;});
}

/* ---------- context in the shared composer ---------- */
function sameContext(a,b){return !a&&!b||!!a&&!!b&&a.section===b.section&&a.id===b.id;}
function contextLabel(c){return c?str(c.id)+" · "+str(c.label):"General message";}
// Project-information cards come from the server-produced object, which the
// service re-validated; an invalid section cannot vouch for any reference.
function contextRows(c){
  if(c.section!=="projectInfo") return arr(S[c.section]);
  return projectInfo&&!projectInfo.error?arr(projectInfo.cards):null;
}
function contextState(c){
  if(!c||!S) return "unknown";
  var rows=contextRows(c); if(!rows) return "unknown";
  var found=rows.filter(function(x){return obj(x)&&x.id===c.id;});
  if(!found.length) return "missing";
  if(found.length!==1) return "ambiguous";
  return Array.from(str(found[0][CONTEXT_FIELDS[c.section]])).slice(0,500).join("")===c.label?"current":"changed";
}
function contextNotice(c){
  var state=contextState(c);
  return state==="current"?"":'<span class="context-warning warn">'+esc(state==="changed"?"Item description changed; showing the original reference.":state==="missing"?"Item no longer listed; reference retained.":"Current item cannot be verified.")+'</span>';
}
function contextButton(c,label,act,rid){
  if(!canWrite()) return '<span class="muted">'+esc(label)+'</span>';
  return '<button type="button" class="lnk" data-act="'+(act||"context")+'" data-context="'+esc(JSON.stringify(c))+'"'+(rid?' data-rid="'+esc(rid)+'"':"")+'>'+esc(label)+'</button>';
}
function itemMessages(section,item){
  if(typeof item.id!=="string"||!item.id.trim()||Array.from(item.id).length>200) return "";
  if(arr(S[section]).filter(function(x){return obj(x)&&x.id===item.id;}).length!==1) return "";
  var label=Array.from(str(item[CONTEXT_FIELDS[section]])).slice(0,500).join(""); if(!label.trim()) return "";
  var c={section:section,id:item.id,label:label};
  var rs=repliesFor("NOTE").filter(function(r){return sameContext(c,r.context);});
  var unacked=rs.filter(function(r){return stateOf(r).state==="sent";}).length;
  var seen=rs.filter(function(r){return stateOf(r).state==="seen";}).length;
  var clarifying=rs.filter(function(r){return stateOf(r).state==="needs-clarification";}).length;
  return '<div class="item-messages">'+contextButton(c,"Ask / comment")+(rs.length?' · '+contextButton(c,rs.length+" message"+(rs.length===1?"":"s")):'')+
    (unacked?' <span class="tag warn">'+unacked+' awaiting acknowledgement</span>':seen?' <span class="tag">'+seen+' seen · awaiting follow-through</span>':clarifying?' <span class="tag warn">Agent asks for clarification</span>':rs.length?' <span class="tag ok">Agent responded</span>':"")+'</div>';
}
function selectContext(c,parent){
  var st=U("NOTE"); if(st.sending||st.reading||!canWrite()) return;
  if(((drafts.NOTE||"").trim()||hasImages("NOTE"))&&(noteContext||noteReplyTo)&&(JSON.stringify(c)!==JSON.stringify(noteContext)||parent!==noteReplyTo)){
    st.err="You have an unsent draft. Send or clear it before switching the reference.";
  } else {noteContext=c; noteReplyTo=parent||null; st.err=""; st.sentRid=""; dropReject(st);}
  render(); var ta=findF("ta|NOTE"); if(ta){ta.focus(); ta.scrollIntoView({block:"center"});}
}
function messageLabel(r){return r.context?"Regarding "+contextLabel(r.context):str(r.id);}
function inboxHtml(){
  var stale=inbox&&Date.now()-ms(inbox.checkedAt)>STALE_MS;
  return '<div class="inbox-status '+(stale?'warn':'muted')+'">'+(inboxError?esc(inboxError):inbox?'Inbox checked '+tm(inbox.checkedAt)+(stale?' · no recent check; agent availability unknown.':' · acknowledgements shown below.'):'No inbox check recorded · agent availability unknown.')+'</div>';
}

/* ---------- needs-you cards ---------- */
function items(){return arr(S&&S.needsYou).filter(function(x){return obj(x)&&x.id!=null;});}
function findItem(id){
  if(id==="NOTE") return {id:"NOTE",v:0,freeText:true};
  var f=items().filter(function(x){return str(x.id)===id;}); return f[0]||null;
}
function curV(it){return it.v==null?1:it.v;}
function sortQueue(a,b){
  return ((b.irreversible?1:0)-(a.irreversible?1:0))||(arr(b.unblocks).length-arr(a.unblocks).length)||((ms(a.since)||Infinity)-(ms(b.since)||Infinity));
}
function sendFeedback(id,st){
  var h="";
  if(st.err) h+='<div class="hint err">'+esc(st.err)+'</div>';
  if(st.failText) h+='<div class="failbox"><button type="button" class="btn" data-act="copyfail" data-f="cf|'+esc(id)+'" data-id="'+esc(id)+'">'+(st.failCopied?"Copied":"Copy reply")+'</button><span>Server did not accept it; paste this into the agent session.</span></div>';
  // Filled by fillRejects() after render, so edits to the panel never change this markup.
  if(st.reject) h+='<div class="reject-slot" data-reject="'+esc(id)+'"></div>';
  // The newline after <textarea> is eaten by the HTML parser, so the text keeps its own first line.
  if(st.manual) h+='<label class="manualcopy">Clipboard blocked. Select all of this text and copy it by hand.<textarea readonly rows="8" data-f="mc|'+esc(id)+'">\n'+esc(st.manual)+'</textarea></label>';
  if(st.sentRid&&!st.err) h+='<div class="hint okmsg">Sent as '+esc(st.sentRid)+'.</div>';
  return h;
}

/* ---------- reply refused as a possible secret ---------- */
// st.reject lives only in page memory, like the draft itself; it is never stored or sent.
function dropReject(st){st.reject=null; st.manual=""; st.termCopied=false;}
function lineCol(text,i){
  var ls=i>0?text.lastIndexOf("\n",i-1)+1:0;
  return {line:text.slice(0,ls).split("\n").length, col:Array.from(text.slice(ls,i)).length+1};
}
function spanLabel(text,s,e){
  var last=Math.max(s,e-1);
  if(last>s&&/[\uDC00-\uDFFF]/.test(text.charAt(last))&&/[\uD800-\uDBFF]/.test(text.charAt(last-1))) last--;
  var a=lineCol(text,s), b=lineCol(text,last);
  if(a.line!==b.line) return "Line "+a.line+", character "+a.col+" to line "+b.line+", character "+b.col;
  return "Line "+a.line+", "+(a.col===b.col?"character "+a.col:"characters "+a.col+"–"+b.col);
}
function excerpt(text,s,e){
  var ls=s>0?text.lastIndexOf("\n",s-1)+1:0, le=text.indexOf("\n",e); if(le<0) le=text.length;
  var before=Array.from(text.slice(ls,s)), mid=Array.from(text.slice(s,e)), after=Array.from(text.slice(e,le));
  function nl(h){return h.replace(/\n/g,'<span class="nl">↵</span>');}
  var b=before.length>24?"…"+before.slice(-24).join(""):before.join("");
  var m=mid.length>64?mid.slice(0,40).join("")+" … "+mid.slice(-16).join(""):mid.join("");
  var a=after.length>24?after.slice(0,24).join("")+"…":after.join("");
  return esc(b)+'<mark>'+nl(esc(m))+'</mark>'+esc(a);
}
// The server never names the file. Every way to change the files drops the
// panel, so the names matched at refusal time are still the attached ones.
function fileNamesHtml(flagged){
  var n=flagged.length;
  if(!n) return '<p>The server refused the name of an attached file as a possible secret. This page could not tell which file. Look for names with passwords, tokens or keys in them. Rename that file or remove it, then send again. Your draft and files are kept.</p>';
  return '<p>'+(n===1?"The name of this attached file looks":"The names of these "+n+" attached files look")+' like a secret, so nothing was sent:</p><ul class="reject-spans">'+flagged.map(function(f){return '<li><code class="reject-ex">'+esc(f)+'</code></li>';}).join("")+'</ul><p>Rename '+(n===1?"the file or remove it":"these files or remove them")+', then send again. Your draft and files are kept.</p>';
}
function rejectHtml(id,st){
  var r=st.reject; if(!r) return "";
  var h='<div class="reject" role="group" aria-label="Why it was rejected"><b>Why it was rejected</b>', n=r.spans.length;
  if(r.field==="context") h+='<p>The reference attached to this message, '+esc(contextLabel(r.context))+', looked like a secret. The server stopped there, so your text has not been checked yet. It will be checked when you remove the reference and send again.</p>';
  else if(r.field==="attachment") h+=fileNamesHtml(r.flagged);
  else if(r.field!=="text"||!r.located) h+='<p>This page could not pinpoint the part the server flagged. Look for passwords, tokens, keys, or text such as “password=” or “token:”. Rephrase it, then send again.'+(r.edited?'':' Your draft is unchanged.')+'</p>';
  else if(!n) h+='<p>No part of the current draft matches the server’s patterns. The server has the final say, so send again to check.</p>';
  else h+='<p>'+(r.edited?(n===1?"1 part still looks":n+" parts still look")+' like a secret.':(n===1?"This part":"These "+n+" parts")+' of your draft look like a secret.')+' Remove or rephrase '+(n===1?"it":"them")+', then send again.'+(r.edited?'':' Your draft is unchanged.')+'</p><ul class="reject-spans">'+r.spans.map(function(s,i){
      var where=spanLabel(r.text,s[0],s[1]);
      return '<li><span class="reject-at">'+esc(where)+'</span><button type="button" class="lnk" data-act="selspan" data-id="'+esc(id)+'" data-i="'+i+'" data-f="ss|'+esc(id)+'|'+i+'" aria-label="Select '+esc(where.toLowerCase())+' in the draft">Select in draft</button><code class="reject-ex">'+excerpt(r.text,s[0],s[1])+'</code></li>';
    }).join("")+'</ul>';
  h+='<div class="acts"><button type="button" class="btn" data-act="copyterm" data-id="'+esc(id)+'" data-f="ct|'+esc(id)+'">'+(st.termCopied?"Copied":"Copy for terminal")+'</button><span class="muted">Copies the full draft and its reference to paste into the agent’s session. Nothing is sent. Remove a real secret first.</span></div>';
  return h+'</div>';
}
function terminalText(r){
  var L=["Agent dashboard reply NOT SENT: the server refused it as a possible secret.","No reply was stored and there is no reply ID."];
  if(r.edited) L.push("Draft edited after the refusal. The server has not checked this version.");
  L.push("","Dashboard: "+DASH_ID);
  if(r.id==="NOTE"){
    L.push("Message: "+(r.context?"note regarding "+r.context.section+" item "+contextLabel(r.context):"general note to the agent"));
    if(r.inReplyTo) L.push("Follow-up to reply: "+r.inReplyTo);
  } else {
    L.push("Card: "+r.id+", version "+r.v+(r.v!==r.cv?" (the card is now version "+r.cv+")":""));
    L.push("Selected option: "+(r.option||"none"));
  }
  // Same label as the grill-me block, so SKILL.md's rule for it applies to both.
  if(r.field==="attachment") L.push("Refused field: attachment name");
  L.push(r.files.length?"Attachments were not copied; handle them separately: "+r.files.join(", "):"Attachments: none");
  L.push("");
  if(!r.text) L.push("Draft text: (empty)");
  else L.push("Draft text, complete"+(r.edited?"":" and unchanged")+", between the marker lines:","----- BEGIN DRAFT (do not edit) -----",r.text,"----- END DRAFT -----");
  return L.join("\n");
}
function fillRejects(){
  var els=document.querySelectorAll("[data-reject]");
  for(var i=0;i<els.length;i++){var id=els[i].getAttribute("data-reject"); setHtml(els[i],rejectHtml(id,U(id)));}
}
// Advisory only: re-match the edited draft against the patterns from the last
// refusal. Only the panel's slot is refilled, so the textarea is never replaced
// while someone types (that would lose its scroll position and break IME input).
function refreshReject(id){
  var st=U(id), r=st.reject; if(!r) return;
  r.text=drafts[id]||""; st.termCopied=false;
  // Edited means "differs from what the server refused", in every panel variant.
  r.edited=r.text!==r.refused;
  if(r.field==="text"&&r.located) r.spans=window.SecretSpans.spans(r.text,r.patterns);
  // The manual-copy text describes the old draft; drop it rather than show stale text.
  if(st.manual){st.manual=""; render();} else fillRejects();
}

/* ---------- since strip, sections ---------- */
function renderSince(){
  var el=document.getElementById("since");
  if(prevVisit==null||!S&&!acks.length){el.hidden=true;setBlock(el,"");return;}
  var list=[], byRid=Object.create(null);
  allReplies().forEach(function(r){byRid[r.rid]=r;});
  items().forEach(function(it){
    if(it.status!=="answered"&&it.status!=="closed"&&isNew(it.since)) list.push({at:it.since,k:"need",t:it.id+(it.attention==="optional"?" invites feedback: ":" needs you: ")+clip(it.ask,160)});
  });
  acks.forEach(function(a){
    if(!isNew(a.at)) return;
    var r=byRid[a.rid], s=str(a.state), k=s==="needs-clarification"?"nc":s==="rejected"?"rej":"ack";
    list.push({at:a.at,k:k,t:author(r)+"’s reply "+a.rid+(r?" to "+r.id:"")+": "+s+(a.note?", "+clip(a.note,140):"")+(a.record?" ("+a.record+")":"")});
  });
  arr(S&&S.events).filter(obj).forEach(function(e){
    if(isNew(e.at)) list.push({at:e.at,k:e.kind==="err"?"err":e.kind==="warn"?"warn":"ev",t:str(e.text)});
  });
  if(!list.length){el.hidden=true;setBlock(el,"");return;}
  list.sort(byNewest("at"));
  el.hidden=false;
  setBlock(el,'<h2>Since your last visit <span class="muted" style="font-weight:400;font-size:12px">'+tm(new Date(prevVisit).toISOString())+', '+list.length+' new</span>'+
    '<button type="button" class="btn sm" data-act="seen" data-f="seen">Mark all seen</button></h2><ul>'+
    list.map(function(x){return '<li class="k-'+x.k+'">'+tm(x.at)+'<span>'+esc(x.t)+'</span></li>';}).join("")+'</ul>');
}
function renderStuck(){
  var s=arr(S.stuck).filter(obj);
  if(!s.length) return setPanel("p-stuck",empty("Nothing stuck."),0);
  setPanel("p-stuck",'<ul class="l">'+s.map(function(x){
    var task=x.taskId?findTask(x.taskId):null;
    var h='<li'+(x.id?' id="'+esc(anchor("blocker",x.id))+'"':"")+'><div class="row"><span class="grow">'+(x.id?"<b>"+esc(x.id)+"</b> ":"")+esc(x.what)+'</span></div><div class="def">Waiting on <b>'+esc(x.waitingOn||"unknown")+'</b>'+(x.since?" since "+tm(x.since):"")+'</div>';
    if(task) h+='<div class="blocking-task">Current task: '+jumpLink("task",task.id,str(task.id)+" · "+str(task.title))+'</div>';
    else if(x.taskId) h+='<div class="warn">Linked task '+esc(x.taskId)+' is missing or ambiguous.</div>';
    return h+activityHtml(task)+itemMessages("stuck",x)+'</li>';
  }).join("")+"</ul>",s.length,{alert:true});
}
function renderTasks(){
  var ts=arr(S.tasks).filter(obj);
  if(!ts.length) return setPanel("p-tasks",empty("No tasks listed."),0);
  var done=ts.filter(function(t){return t.status==="done";}).length;
  setPanel("p-tasks",'<ul class="l">'+ts.map(function(t){
    // A blocker without taskId may still name its task by its own id. An explicit taskId always decides.
    var blockers=arr(S.stuck).filter(function(b){return obj(b)&&b.id&&findTask(b.taskId!=null?b.taskId:b.id)===t;});
    var shared=blockers.some(function(b){return findTask(b.taskId)===t;});
    return '<li'+((t.id||t.id===0)&&findTask(t.id)===t?' id="'+esc(anchor("task",t.id))+'"':"")+'><div class="row task-row"><span class="grow">'+(t.id||t.id===0?"<b>"+esc(t.id)+"</b> ":"")+esc(t.title)+'</span>'+tagEl(t.status,"wrap")+'</div>'+(t.note?'<div class="def">'+esc(t.note)+'</div>':"")+
      (blockers.length?'<div class="blocking-task">'+blockers.map(function(b){return jumpLink("blocker",b.id,"Blocker details: "+str(b.id));}).join(" · "):"")+(blockers.length?'</div>':"")+
      (t.activity?activityHtml(t,shared):"")+itemMessages("tasks",t)+'</li>';
  }).join("")+"</ul>",done+" of "+ts.length+" done");
}
function renderDeliv(){
  var ds=arr(S.deliverables).filter(obj).slice().sort(byNewest("at"));
  if(!ds.length) return setPanel("p-deliv",empty("Nothing delivered yet."),0);
  setPanel("p-deliv",'<ul class="l">'+ds.slice(0,10).map(function(x){
    return '<li><div class="row"><span class="grow">'+esc(x.title)+'</span><span class="muted">'+tm(x.at)+'</span></div>'+(x.where?'<div class="def">'+linkOrText(str(x.where),str(x.where))+'</div>':"")+'</li>';
  }).join("")+"</ul>",ds.length);
}

/* ---------- render helpers and clipboard ---------- */
function findF(k){var els=document.querySelectorAll("[data-f]");for(var i=0;i<els.length;i++) if(els[i].getAttribute("data-f")===k) return els[i];return null;}
function tick(){fillTimes(document); refreshActivityAge(); renderHeader(); renderAlert();}
function copyText(text){
  function legacy(){
    var t=document.createElement("textarea"); t.value=text; t.setAttribute("readonly","");
    t.style.position="fixed"; t.style.opacity="0"; document.body.appendChild(t); t.select();
    var ok=false; try{ok=document.execCommand("copy");}catch(e){}
    document.body.removeChild(t); return ok;
  }
  if(navigator.clipboard&&navigator.clipboard.writeText) return navigator.clipboard.writeText(text).then(function(){return true;},function(){return legacy();});
  return Promise.resolve(legacy());
}
function flash(st,key){st[key]=true; render(); setTimeout(function(){st[key]=false; render();},2500);}
// Copy a fenced block from a reply or acknowledgement. The state names the
// place as well as the key, so only the clicked rendering says Copied, and a
// blocked clipboard selects that rendering's <code>. The lookup runs after
// render(), which replaced the clicked button; place|key identifies its block.
function copyMsgCode(place,k){
  var body=msgCode(k), full=place+"|"+k; if(body==null) return;
  copyText(body).then(function(ok){
    gui.codeFailed=ok?null:full; gui.codeCopied=ok?full:null; render();
    if(ok){setTimeout(function(){if(gui.codeCopied===full){gui.codeCopied=null; render();}},2500); return;}
    var ce=findF("cx|"+full);
    if(ce&&window.getSelection){var rg=document.createRange(); rg.selectNodeContents(ce); var sel=window.getSelection(); sel.removeAllRanges(); sel.addRange(rg);}
  });
}
function showManual(id,st,text){
  st.manual=text; render();
  var t=findF("mc|"+id); if(t){t.focus(); t.select();}
}

/* ---------- alert and waiting ---------- */
function renderAlert(){
  var el=document.getElementById("alert"), u=unacked();
  el.hidden=!u.length;
  if(!u.length){setBlock(el,"");return;}
  var lines=u.map(function(r){return messageLabel(r)+": "+replyText(r);}).join("\n");
  setBlock(el,'<div class="row"><span class="grow"><b>Agent alert.</b> '+u.length+' repl'+(u.length===1?"y":"ies")+' without acknowledgement for &gt;'+Math.round(NOACK_MS/60e3)+' min. Agent availability is unconfirmed. Contact the agent in its session if urgent.</span>'+
    '<button type="button" class="btn" data-act="copyall" data-f="copyall">'+(gui.allCopied?"Copied":"Copy all")+'</button></div><pre>'+esc(lines)+'</pre>');
}
function renderWaiting(){
  var ws=arr(S.waitingOnOthers).filter(obj);
  if(!ws.length) return setPanel("p-waiting",empty("Nothing waiting on anyone else."),0);
  // One stacked block per item: a head line (id, what, wrapping status label),
  // then one .def line per fact, each with its own wait-* class. Missing facts
  // say so explicitly; nothing is derived from since or updated.
  setPanel("p-waiting",'<ul class="l">'+ws.map(function(w){
    var dep=obj(w.dependency), est=obj(w.estimate);
    return '<li class="wait"><div class="wait-head"><span class="wait-what">'+(w.id?"<b>"+esc(w.id)+"</b> ":"")+esc(w.what)+'</span>'+tagEl(w.phase==="upcoming"?"Upcoming · not needed yet":w.status,"wrap")+'</div>'+
      '<div class="def wait-who">Waiting for: <b>'+esc(w.who||"other")+'</b>'+(dep&&typeof dep.label==="string"&&typeof dep.url==="string"?' · '+linkOrText(dep.label,dep.url):"")+'</div>'+
      waitingTaskLine(w)+
      (w.nextAction?'<div class="def wait-next"><b>Next:</b> '+esc(w.nextAction)+' — '+esc(w.nextOwner||"owner not reported")+'</div>':'<div class="def wait-next">Next action: not published</div>')+
      '<div class="def wait-speed">'+(typeof w.accelerate==="string"&&w.accelerate.trim()?'<b>Speed up:</b> '+esc(w.accelerate):'Speed up: nothing published')+'</div>'+
      '<div class="def wait-estimate">'+(est?estimateText(est):'Delivery estimate: not published')+'</div>'+
      '<div class="def wait-since">'+(w.since?'Waiting since '+tm(w.since)+' · facts checked':'Facts checked')+(timeOk(w.checkedAt)?' '+tm(w.checkedAt):': unknown')+'</div>'+
      itemMessages("waitingOnOthers",w)+'</li>';
  }).join("")+"</ul>",ws.length);
}
// Names the task and shows its status as published. A done task says nothing
// about the wait, so it changes neither this item nor its place.
function waitingTaskLine(w){
  if(!w.taskId) return "";
  var task=findTask(w.taskId);
  if(!task) return '<div class="warn wait-task">Linked task '+esc(w.taskId)+' is missing or ambiguous.</div>';
  return '<div class="def wait-task">Linked task: '+jumpLink("task",task.id,str(task.id)+(task.title?" · "+str(task.title):""))+' '+tagEl(task.status,"wrap")+'</div>';
}
function timeOk(s){return typeof s==="string"&&!!parseT(s);}
// Fact times render plainly with tm(); #2 defers any age threshold for them.
function estimateText(e){
  var at=timeOk(e.at)?e.at:null, per=' · per '+esc(e.source||"source not reported")+', checked'+(timeOk(e.checkedAt)?' '+tm(e.checkedAt):': unknown');
  if(at&&ms(at)<Date.now()) return '<b>Estimate passed:</b> was '+tm(at)+per;
  return '<b>Estimate:</b> '+(at?tm(at):typeof e.text==="string"&&e.text.trim()?esc(e.text):"not stated")+per;
}

/* ---------- file attachments ---------- */
function imagesFor(id){return imageDrafts[id]||[];}
function hasImages(id){return imagesFor(id).length>0;}
function imageComposer(id,st){
  return '<div class="image-composer" data-images="'+esc(id)+'"><label class="btn image-picker">Attach files<input type="file" multiple data-image-picker="'+esc(id)+'" data-f="im|'+esc(id)+'"'+(st.sending||st.reading?' disabled':'')+'></label><span class="muted">Images and files · up to 5 · 10 MiB each · 20 MiB total. Paste images or drop files here.</span><div class="image-previews">'+imagesFor(id).map(function(f,i){return '<figure>'+(f.preview?'<img src="'+esc(f.url)+'" alt="'+esc(f.name)+'">':'')+'<figcaption>'+esc(f.name)+'</figcaption><button type="button" class="lnk" data-act="removeimage" data-id="'+esc(id)+'" data-i="'+i+'" aria-label="Remove '+esc(f.name)+'"'+(st.sending||st.reading?' disabled':'')+'>Remove</button></figure>';}).join('')+'</div>'+(st.reading?'<span role="status">Reading files…</span>':'')+'</div>';
}
function addImages(id,files){
  var st=U(id), it=findItem(id);
  if(!it||!canWrite(it)||st.sending||st.reading||(it.freeText===false&&(st.draftV==null||st.draftV===curV(it))))return;
  var incoming=Array.from(files), current=imagesFor(id), total=current.reduce(function(n,f){return n+f.size;},0);
  var error='';
  if(current.length+incoming.length>5)error='Attach at most 5 files.';
  incoming.forEach(function(f){total+=f.size;if(!f.size||f.size>10*1024*1024)error='Each file must be nonempty and 10 MiB or smaller.';});
  if(total>20*1024*1024)error='Files must total 20 MiB or less.';
  if(error){st.err=error;render();return;}
  if(!incoming.length)return;
  var epoch=accessEpoch, serial=imageSerial;
  st.reading=true;st.err='';dropReject(st);bind(id);render();
  Promise.all(incoming.map(function(f){return new Promise(function(resolve,reject){var reader=new FileReader();reader.onload=function(){resolve({name:f.name||'pasted-image.png',size:f.size,preview:/\.(png|jpe?g)$/i.test(f.name)&&(f.type==='image/png'||f.type==='image/jpeg'),url:String(reader.result)});};reader.onerror=reject;reader.onabort=reject;reader.readAsDataURL(f);});})).then(function(result){
    if(epoch!==accessEpoch||serial!==imageSerial)return;
    imageDrafts[id]=current.concat(result);st.reading=false;st.hasDraft=!!drafts[id]||hasImages(id);render();
  },function(){if(epoch!==accessEpoch||serial!==imageSerial)return;st.reading=false;st.err='Could not read these files. Try selecting them again.';render();});
}
function replyImages(r){
  if(!/^r-[0-9]+$/.test(str(r.rid)))return '';
  var valid=arr(r.attachments).filter(function(f){return obj(f)&&typeof f.name==='string'&&typeof f.sha256==='string'&&/^[a-f0-9]{64}$/.test(f.sha256)&&f.filename===f.sha256+(f.contentType==='image/png'?'.png':f.contentType==='image/jpeg'?'.jpg':f.contentType==='application/octet-stream'?'.bin':'!')&&Number.isInteger(f.size)&&f.size>0&&f.size<=10*1024*1024;}).slice(0,5);
  return valid.length?'<div class="reply-images">'+valid.map(function(f){var url=location.pathname+'attachments/'+encodeURIComponent(r.rid)+'/'+encodeURIComponent(f.filename);return '<a href="'+esc(url)+'" target="_blank" rel="noopener"'+(f.contentType==='application/octet-stream'?' download="'+esc(f.name)+'"':'')+'>'+(f.contentType==='application/octet-stream'?'':'<img loading="lazy" src="'+esc(url)+'" alt="'+esc(f.name)+'">')+'<span>'+esc(f.name)+'</span></a>';}).join('')+'</div>':'';
}
// The service masked possible secrets in this stored reply (#18). There is no
// reveal; the stored log is not changed.
function redactedNote(r){return r.redacted===true?'<p class="redacted-note" role="note">Some content in this reply is masked as a possible secret.</p>':'';}
function focusDesignFeedback(){
  if(!feedbackTarget||!S)return;
  var id=feedbackTarget, it=findItem(id);feedbackTarget=null;
  if(!it||!isOpen(it)||!canWrite(it))return;
  U(id).again=true;if(it.attention==='optional')gui.optional=true;render();
  var el=findF('ta|'+id)||findF('op|'+id+'|0')||findF('sd|'+id);
  if(el){el.scrollIntoView({block:'center'});el.focus({preventScroll:true});}
}

/* ---------- drafts and cards ---------- */
function isOpen(it){return it.status==null||it.status==="open";}
function replyText(r){return (r.option?"["+str(r.option)+"] ":"")+str(r.text);}
// Bind a draft to the version it answers, once, when the operator starts it.
function bind(id){
  var st=U(id); if(id==="NOTE"||st.draftV!=null) return;
  var it=findItem(id); if(it) st.draftV=curV(it);
}
function labelsOf(it){return arr(it.options).filter(obj).map(function(o){return str(o.label);});}
// place names where this thread renders ("h" message History, "t:<card>" card
// thread, "x:<card>" competing and "o:<card>" owner replies of a conflict).
function thread(rs,curV,place){
  return '<ol class="thread">'+rs.map(function(r){
    var t=acksFor(r.rid), h='<li><div class="tq"><span class="sha">'+esc(r.rid)+'</span><b>'+esc(author(r))+'</b>'+
      (curV!=null&&str(r.v)!==str(curV)?'<span class="muted">answered version '+esc(r.v)+'</span>':"")+
      '<blockquote>'+(r.option?'<span class="opttag">'+esc(r.option)+'</span>':"")+(str(r.text)?richHtml(r.text,"",place,"m:"+r.rid):"")+replyImages(r)+redactedNote(r)+'</blockquote></div><ul class="steps"><li class="s-sent"><b>sent</b>'+tm(r.at)+'</li>';
    t.forEach(function(a){
      h+='<li class="s-'+stClass(a.state)+'"><b>'+esc(str(a.state)||"unknown")+'</b>'+tm(a.at)+
        (a.record?'<span class="tag">'+linkOrText(str(a.record),str(a.record))+'</span>':"")+
        (a.note?richHtml(a.note,"nt",place,"a:"+r.rid+":"+a.ai):"")+'</li>';
    });
    if(!t.length) h+='<li class="s-wait'+(Date.now()-ms(r.at)>NOACK_MS?" late":"")+'">no acknowledgement from the agent yet</li>';
    return h+'</ul></li>';
  }).join("")+'</ol>';
}
function conflictHtml(it,mode){
  if(!hasConflict(it))return "";
  // A local viewer means single-user mode, where any current reply qualifies, so it names no owner.
  var localViewer=!!viewer&&viewer.user===null;
  var c=obj(cardViews[str(it.id)]&&cardViews[str(it.id)].conflict)||obj(it.conflict)||{}, owner=localViewer?null:c.owningUser||(project&&project.owningUser), ids=arr(c.replyIds), ownerIds=arr(c.ownerReplyIds);
  var h='<div class="conflict"><b>Owner ruling required</b><p>'+esc(mode!=="open"?"Recorded outcome":ownerIds.length?(localViewer?"Reply recorded; awaiting agent":"Owner replied; awaiting agent"):owner?"Awaiting "+owner+"’s decision":"Awaiting the local user’s decision")+'</p>';
  h+='<p class="muted">'+esc(owner?"Only "+owner+" can answer this ruling.":"A local user can answer this ruling.")+' The agent must record the outcome and disposition of the competing instructions.</p>';
  var referenced=ids.map(function(rid){return allReplies().filter(function(r){return r.rid===rid;})[0]||{rid:rid,text:"Referenced reply unavailable."};});
  if(referenced.length)h+='<b>Competing replies</b>'+thread(referenced,null,"x:"+str(it.id));
  if(ownerIds.length)h+='<b>'+(localViewer?"Current replies":"Owner replies")+'</b>'+thread(repliesFor(str(it.id)).filter(function(r){return ownerIds.indexOf(r.rid)>=0;}),curV(it),"o:"+str(it.id));
  return h+'</div>';
}
function card(it,mode){
  var id=str(it.id), st=U(id), rs=repliesFor(id), newest=rs[rs.length-1], ns=newest?stateOf(newest):null;
  var known=TYPES.indexOf(it.type)>=0, type=known?it.type:(it.type?str(it.type):"question");
  var sens=type==="secret"||type==="permission";
  var cv=curV(it), awaiting=mode==="open"&&(!!(cardViews[id]&&cardViews[id].awaitingAgent)||local.some(function(r){
    return r.id===id&&r.v===cv&&!r.staleVersion&&r.option&&labelsOf(it).indexOf(r.option)>=0;
  }));
  var showBox=canWrite(it)&&mode==="open"&&(!awaiting||st.again||st.draftV!=null);
  var fresh=mode==="open"&&!awaiting&&isNew(it.since);
  var a=' data-id="'+esc(id)+'"';
  var h='<article id="'+esc(anchor("card",id))+'" class="card'+(it.irreversible?" irrev":"")+(fresh?" new":"")+(awaiting?" processing":"")+(mode!=="open"?" done":"")+'" data-card="'+esc(id)+'">';
  h+='<div class="chead"><span class="type t-'+(known?type:"other")+'">'+esc(type)+'</span><b class="cid">'+esc(id)+'</b>'+
    '<span>for '+esc(it.owner||"you")+'</span>'+tm(it.since)+
    (cv>1?'<span class="tag">version '+esc(cv)+'</span>':"")+
    (it.irreversible?'<span class="tag bad">irreversible</span>':"")+
    (it.attention==="optional"?'<span class="tag">Optional feedback</span>':"")+
    (awaiting?'<span class="tag">Answered · agent follow-through</span>':"")+
    (fresh?'<span class="tag ok">new</span>':"")+
    ((mode!=="open"||(it.status&&it.status!=="open"))?tagEl(it.status):"")+
    '<span class="grow"></span>'+(newest?stateChip(newest,ns):"")+'</div>';
  h+='<p class="ask">'+esc(it.ask||"(no question text)")+'</p>';
  h+=conflictHtml(it,mode);
  if(mode==="open"&&!canWrite(it)) h+='<p class="access-note">'+esc(!canWrite()?"Read-only access · answers are disabled.":"Only the project owner can answer this ruling.")+'</p>';
  if(it.why) h+=fencedHtml(str(it.why),id,"w",st,a,"why");
  var m="", ub=arr(it.unblocks);
  if(ub.length) m+='<div class="ub"><span class="lbl">Unblocks:</span>'+ub.map(function(u){return '<span class="mini">'+esc(u)+'</span>';}).join("")+'</div>';
  if(it.recommendation) m+='<div class="rec"><b>Recommended:</b> '+esc(it.recommendation)+'</div>';
  if(it.ifUnanswered) m+='<div class="ifun"><span class="lbl">If unanswered:</span> <b>'+esc(it.ifUnanswered)+'</b></div>';
  var ev=arr(it.evidence).filter(obj);
  // On open permission and secret cards, Required reading lists these links instead.
  if(ev.length&&!(sens&&mode==="open")) m+='<div class="evl"><span class="lbl">Evidence:</span>'+ev.map(function(e){return '<span>'+linkOrText(str(e.label),str(e.url))+'</span>';}).join("")+'</div>';
  if(m) h+='<div class="meta">'+m+'</div>';
  h+=artifactsHtml(it.artifacts);
  if(it.answer&&mode!=="open") h+='<div class="rec"><b>Decision:</b>'+fencedHtml(str(it.answer),id,"n",st,a,"")+'</div>';
  if(sens&&mode==="open") h+=requiredReading(it);
  if(it.instructions&&mode==="open"){
    h+='<div class="instr'+(sens?" sens":"")+'"><div class="ih"><span class="grow">'+(sens?"Do this yourself, outside the dashboard":"Instructions")+'</span>'+
      '<button type="button" class="btn sm" data-act="copyinstr" data-f="ci|'+esc(id)+'"'+a+'>'+(st.instrCopied?"Copied":"Copy")+'</button></div>'+fencedHtml(str(it.instructions),id,"i",st,a,"")+'</div>';
  }
  if(sens&&mode==="open") h+='<p class="secwarn">Never include passwords, tokens or keys in text or attachments. Text is checked for likely secrets; attachments are not scanned.</p>';
  if(it.detail&&st.details) h+=fencedHtml(str(it.detail),id,"d",st,a,"detail");
  var acts="";
  if(it.detail) acts+='<button type="button" class="lnk" data-act="details" data-f="dt|'+esc(id)+'"'+a+' aria-expanded="'+(st.details?"true":"false")+'">'+(st.details?"Hide details":"Details")+'</button>';
  if(rs.length) acts+='<button type="button" class="lnk" data-act="thread" data-f="th|'+esc(id)+'"'+a+' aria-expanded="'+(st.thread?"true":"false")+'">'+(st.thread?"Hide thread":"Thread ("+rs.length+")")+'</button>';
  if(mode==="open"&&!showBox&&canWrite(it)) acts+='<button type="button" class="lnk" data-act="again" data-f="ag|'+esc(id)+'"'+a+'>Send another answer</button>';
  if(acts) h+='<div class="itemacts">'+acts+'</div>';
  if(showBox) h+=answerBox(it,id,st);
  if(rs.length&&st.thread) h+=thread(rs,cv,"t:"+id);
  return h+'</article>';
}
function answerBox(it,id,st){
  var cv=curV(it), changed=st.draftV!=null&&st.draftV!==cv;
  // A draft started on an older version keeps its text box, even if the new
  // version turned free text off: the typed text must stay visible and sendable.
  var a=' data-id="'+esc(id)+'"', free=it.freeText!==false||(changed&&(!!drafts[id]||hasImages(id))), opts=arr(it.options).filter(obj);
  var h='<div class="box" data-composer="'+esc(id)+'">';
  if(changed) h+='<div class="changed" role="alert"><b>Question changed since you started.</b> Your draft answers version '+esc(st.draftV)+'; the card above is now version '+esc(cv)+'.'+
    '<div class="acts">'+(hasConflict(it)?'':'<button type="button" class="btn" data-act="sendold" data-f="so|'+esc(id)+'"'+a+(st.sending?" disabled":"")+'>Send anyway (as version '+esc(st.draftV)+')</button>')+
    '<button type="button" class="btn pri" data-act="rebind" data-f="rb|'+esc(id)+'"'+a+(st.sending||st.reading?' disabled':'')+'>Answer the new version</button></div></div>';
  if(opts.length) h+='<div class="opts" role="group" aria-label="Options for '+esc(id)+'">'+opts.map(function(o,i){
    var sel=st.chip===str(o.label);
    return '<button type="button" class="opt" data-act="opt" data-i="'+i+'" data-f="op|'+esc(id)+'|'+i+'"'+a+(st.sending?' disabled':'')+' aria-pressed="'+(sel?"true":"false")+'"><span>'+esc(o.label)+'</span>'+(o.consequence?'<small>'+esc(o.consequence)+'</small>':"")+'</button>';
  }).join("")+'</div>';
  if(free) h+='<textarea data-draft="'+esc(id)+'" data-f="ta|'+esc(id)+'"'+a+(st.sending?' disabled':'')+' aria-label="Answer to '+esc(id)+'" placeholder="'+(opts.length?"Pick an option, add a comment, or write your own answer":"Write your answer")+'"></textarea>';
  if(free)h+=imageComposer(id,st);
  var canSend=free||!!st.chip;
  h+='<div class="acts">'+(changed?"":'<button type="button" class="btn pri" data-act="send" data-f="sd|'+esc(id)+'"'+a+(st.sending||st.reading||!canSend?" disabled":"")+'>'+(st.sending?"Sending…":"Send answer")+'</button>')+
    ((st.chip||st.hasDraft||hasImages(id))?'<button type="button" class="lnk" data-act="clear" data-f="cl|'+esc(id)+'"'+a+(st.sending||st.reading?' disabled':'')+'>Clear</button>':"")+
    '<span class="keys">Ctrl+Enter sends, Esc clears</span></div>';
  h+=sendFeedback(id,st);
  return h+'</div>';
}

/* ---------- queue, note, header, events ---------- */
function renderQueue(){
  var q=document.getElementById("q"), body=q.querySelector(".body"); body.id="q-b";
  var badge=document.getElementById("q-n");
  if(!S){
    var msg=readState==="missing"?"Waiting for the first status. Checking every 10 seconds."
      :readState==="failed"?"status.json is unreadable ("+readError+"). Checking every 10 seconds."
      :readState==="denied"?readError
      :readState==="gone"?"This dashboard is not registered any more."
      :server.up===false?"The dashboard service is not answering. Retrying every 10 seconds."
      :"Loading status…";
    badge.textContent="0"; badge.className="badge zero";
    setBlock(body,'<div class="waiting">'+esc(msg)+'</div>');
    return;
  }
  var all=items(), open=all.filter(function(x){return isOpen(x)&&x.attention!=="optional";}).sort(sortQueue);
  var optional=all.filter(function(x){return isOpen(x)&&x.attention==="optional";}).sort(sortQueue);
  var done=all.filter(function(x){return !isOpen(x);}).sort(function(a,b){return ms(b.since)-ms(a.since);});
  badge.textContent=String(open.length); badge.className="badge"+(open.length?"":" zero");
  var h=open.length?'<div class="cards">'+open.map(function(it){return card(it,"open");}).join("")+'</div>'
    :'<div class="empty">No action requested from you.'+(arr(S.stuck).filter(obj).length?' <a href="#p-stuck">'+arr(S.stuck).filter(obj).length+' '+(arr(S.stuck).filter(obj).length===1?'blocker':'blockers')+' — view progress</a>':"")+'</div>';
  if(optional.length){
    h+='<div class="optional-input"><button type="button" class="lnk" data-act="optional" aria-expanded="'+!!gui.optional+'">Optional feedback ('+optional.length+') · work can continue</button>'+(gui.optional?optional.map(function(it){return card(it,"open");}).join(""):"")+'</div>';
  }
  if(done.length){
    h+='<div class="answered"><button type="button" class="lnk" data-act="answered" data-f="answered" aria-expanded="'+(gui.answered?"true":"false")+'">'+
      (gui.answered?"Hide answered":"Answered ("+done.length+")")+'</button>';
    if(gui.answered) h+='<div class="cards">'+done.map(function(it){return card(it,"answered");}).join("")+'</div>';
    h+='</div>';
  }
  setBlock(body,h);
}
function renderNote(){
  var body=document.querySelector("#note .body"); body.id="note-b";
  var st=U("NOTE"), all=repliesFor("NOTE").slice().reverse();
  if(noteContext) all=all.filter(function(r){return sameContext(r.context,noteContext);});
  var active=all.filter(function(r){var s=stateOf(r).state; return s!=="acted"&&s!=="rejected";});
  var rs=noteContext||gui.allNotes?all:active, completed=all.length-active.length;
  var h=accessLocked?'<p class="access-note">'+esc(readError)+' <a href="">Reload to check access</a>.</p>':inboxHtml();
  if(noteContext||noteReplyTo) h+='<div class="context-chip"><span><b>'+(noteContext?'Regarding '+esc(contextLabel(noteContext)):'General message')+'</b>'+(noteReplyTo?' · following up '+esc(noteReplyTo):'')+'</span><button type="button" class="lnk" data-act="uncontext"'+(st.sending?' disabled':'')+'>Remove reference / show all</button></div>'+(noteContext?contextNotice(noteContext):'');
  if(canWrite()) h+='<textarea data-draft="NOTE" data-f="ta|NOTE" data-id="NOTE" aria-label="Message the agent" placeholder="Ask a question or give instructions"'+(st.sending?' disabled':'')+'></textarea>'+imageComposer('NOTE',st)+
    '<div class="acts"><button type="button" class="btn pri" data-act="send" data-f="sd|NOTE" data-id="NOTE"'+(st.sending?" disabled":"")+'>'+(st.sending?"Sending…":"Send to the agent")+'</button>'+
    ((st.hasDraft||hasImages("NOTE"))?'<button type="button" class="lnk" data-act="clear" data-id="NOTE"'+(st.sending?' disabled':'')+'>Clear draft</button>':'')+
    '<span class="keys">Ctrl+Enter sends, Esc clears</span></div>'+sendFeedback("NOTE",st);
  if(!canWrite()&&!accessLocked)h+='<p class="access-note">Read-only access · messaging is disabled.</p>';
  if(rs.length) h+='<ul class="recent">'+rs.map(function(r){
    var k="note:"+str(r.rid), open=U(k).thread;
    var ns=stateOf(r), c=obj(r.context);
    return '<li><div class="note-content">'+(c?'<div class="message-context">'+contextButton(c,'Regarding '+contextLabel(c))+contextNotice(c)+'</div>':'')+
      (r.inReplyTo?'<div class="muted">Follow-up to '+esc(r.inReplyTo)+'</div>':'')+
      '<b>'+esc(author(r))+'</b>'+(str(r.text)?richHtml(r.text,"tx","n","m:"+r.rid):"")+replyImages(r)+redactedNote(r)+'</div><span class="muted">'+tm(r.at)+'</span>'+stateChip(r,ns,true)+
      contextButton(c,'Follow up','followup',r.rid)+
      '<button type="button" class="lnk" data-act="thread" data-id="'+esc(k)+'" data-f="th|'+esc(k)+'" aria-expanded="'+(open?"true":"false")+'">History</button>'+
      (ns.ack&&ns.ack.note?'<div class="agent-response"><b>Agent:</b>'+richHtml(ns.ack.note,"","n","a:"+r.rid+":"+ns.ack.ai)+'</div>':'')+
      (open?thread([r],null,"h"):"")+'</li>';
  }).join("")+'</ul>';
  else if(noteContext) h+=empty("No messages about this item yet.");
  if(completed&&!noteContext) h+='<button type="button" class="lnk" data-act="allnotes" data-f="an|NOTE" aria-expanded="'+gui.allNotes+'">'+(gui.allNotes?"Hide completed notes":"Show "+completed+" completed "+(completed===1?"note":"notes"))+'</button>';
  setBlock(body,h);
}
// Only the reserved <project>/project-info dashboard carries projectInfo; the
// shared module renders it, and "Ask" reuses this page's NOTE composer.
function renderProjectInfo(){
  var el=document.getElementById("project-info"), show=!!projectInfo&&!accessLocked&&!!window.ProjectInfo;
  el.hidden=!show;
  if(!window.ProjectInfo) return;
  window.ProjectInfo.render(el,show?projectInfo:null,{agentState:true, canAsk:canWrite(), requestsHref:"#note",
    onAsk:function(c){selectContext(c,null);},
    cardExtra:function(card){
      var c={section:"projectInfo",id:str(card.id)}, rs=repliesFor("NOTE").filter(function(r){return sameContext(c,r.context);});
      if(!rs.length) return "";
      // Same reading of ack states as itemMessages: seen and needs-clarification are not done.
      var n=function(s){return rs.filter(function(r){return stateOf(r).state===s;}).length;}, open=n("sent"), seen=n("seen");
      return '<span class="muted">'+esc(rs.length+(rs.length===1?" request":" requests"))+'</span>'+
        (open?' <span class="tag warn">'+esc(open+" awaiting acknowledgement")+'</span>':seen?' <span class="tag">'+esc(seen+" seen · awaiting follow-through")+'</span>'
        :n("needs-clarification")?' <span class="tag warn">Agent asks for clarification</span>':' <span class="tag ok">Agent responded</span>');
    }});
}
function renderHeader(){
  var meta=document.getElementById("dashboard-meta"), crumb=document.getElementById("breadcrumb");
  setBlock(crumb,'<a href="/">All projects</a>'+(project?' / <a href="/p/'+esc(encodeURIComponent(project.id))+'/">'+esc(project.title||project.id)+'</a>':""));
  setBlock(meta,(project?'<span>Project owner: <b>'+esc(project.owningUser||"Local user")+'</b></span>':"")+(agentRole?'<span>Role: <b>'+esc(agentRole)+'</b></span>':"")+(goal?'<span class="goal">Goal: '+esc(goal)+'</span>':"")+'<span>Viewer: <b>'+esc(viewer?author({author:viewer.user}):"Checking identity")+'</b> · '+esc(accessLocked?"access disabled":viewer&&viewer.permission==="write"?"write":"read-only")+'</span>');
  var title=(S&&str(S.title))||DASH_ID;
  var t=document.getElementById("h-title"); if(t.textContent!==title){t.textContent=title; document.title=title;}
  var upd=document.getElementById("feed-upd"), stale=false, h;
  if(S&&S.updated){stale=Date.now()-ms(S.updated)>STALE_MS; h='<span class="'+(stale?"late":"")+'">Updated '+tm(S.updated)+(stale?", over "+Math.round(STALE_MS/60e3)+" min old":"")+'</span>';}
  else h=S?"No update time in the status":"Waiting for the first status";
  setBlock(upd,h);
  var srv=document.getElementById("srv");
  var sTxt=server.up===true?"server live":server.up===false?"not answering, retrying":"connecting";
  if(srv.textContent!==sTxt) srv.textContent=sTxt;
  srv.className="srv"+(server.up===true?" live":server.up===false?" down":"");
  srv.title=server.up===false&&server.downSince?"Not answering since "+absT(new Date(server.downSince).toISOString())+". Showing the last good copy.":"";
  var m="";
  if(readState==="denied") m=readError;
  else if(readState==="gone") m="This dashboard is not registered any more.";
  else if(readState==="failed") m=(S?"status.json unreadable, showing the last good copy: ":"status.json unreadable: ")+readError;
  else if(readState==="missing"&&S) m="status.json is missing. Showing the last good copy.";
  if(logRead==="failed") m+=(m?" ":"")+"Reply log unreadable, showing the last good copy: "+logError;
  var fm=document.getElementById("feed-msg"); if(fm.textContent!==m) fm.textContent=m;
  document.body.classList.toggle("is-stale",stale);
  renderDelivery();
}
// The server sends viewer.access to the project owner only (#47). "capped" does
// not say whether a project or a default rule granted the write, so neither is named.
var ACCESS_SOURCES={dashboard:"Exact dashboard rule",project:"Project rule",default:"User default",
  capped:"Inherited write, limited to read",denied:"Denied"};
function renderAccess(){
  var sec=document.getElementById("p-access"), rows=!accessLocked&&viewer&&Array.isArray(viewer.access)?viewer.access.filter(obj):null;
  sec.hidden=!rows;
  if(!rows) return;
  var capped=false;
  var h='<p class="access-note">Visible to you as project owner. The operator changes access in the service configuration.</p>'+
    '<div class="tblwrap"><table class="access"><thead><tr><th>User</th><th>Permission</th><th>Source</th></tr></thead><tbody>'+
    rows.map(function(r){
      var p=str(r.permission), s=str(r.source);
      if(s==="capped") capped=true;
      return '<tr><td>'+esc(r.user)+(viewer.user===r.user?' <span class="sub">(you)</span>':"")+'</td>'+
        '<td><span class="tag'+(p==="write"?" ok":"")+'">'+esc(p)+'</span></td>'+
        '<td>'+esc(Object.prototype.hasOwnProperty.call(ACCESS_SOURCES,s)?ACCESS_SOURCES[s]:s)+'</td></tr>';
    }).join("")+'</tbody></table></div>';
  if(capped) h+='<p class="access-note">Inherited write, limited to read: a project or user-default rule grants write, but only the project owner writes without an exact dashboard rule.</p>';
  setPanel("p-access",h,rows.length);
}
function renderDelivery(){
  var ds=document.getElementById("delivery-status"), d=delivery, label="unknown", reason="No watcher has reported. Resume the agent in chat if a reply is not picked up.", warning=false;
  if(d){
    label=str(d.state); reason=str(d.reason);
    if(["starting","listening","delivering"].indexOf(label)>=0){
      if(server.up!==true){label="unknown"; reason="The server is not answering; reply delivery cannot be confirmed.";}
      else if(d.expiresAt&&Date.now()>=ms(d.expiresAt)){label="expired"; reason="The watcher reached its time limit. Resume the agent in chat.";}
      else if(Date.now()-ms(d.checkedAt)>30000){label="unavailable"; reason="The watcher stopped responding. Resume the agent in chat.";}
    }
    if(label==="listening") reason=(d.expiresAt?"Until "+absT(d.expiresAt):"No time limit; stops when the session or watcher ends.")+" Waiting does not use model tokens.";
    if(label==="starting") reason="Checking the connection to the agent.";
    if(label==="delivered") label="notification sent";
    warning=label==="expired"||label==="unavailable";
  }
  ds.className="inbox-status "+(warning?"warn":"muted");
  setBlock(ds,'<b>Automatic replies: '+esc(label)+'</b> · '+esc(reason));
}
function renderEvents(){
  var all=arr(S.events).filter(obj).slice().sort(byNewest("at")), es=gui.allEvents?all:all.slice(0,20);
  if(!all.length) return setPanel("p-events",empty("No events logged yet."),0);
  var h=es.map(function(e){
    var k=e.kind==="ok"||e.kind==="warn"||e.kind==="err"?e.kind:"";
    return '<div class="ev '+k+(isNew(e.at)?" new":"")+'">'+tm(e.at)+'<span>'+esc(e.text)+'</span></div>';
  }).join("");
  if(all.length>20) h+='<button type="button" class="lnk" data-act="allevents" data-f="allevents">'+(gui.allEvents?"Show the latest 20":"Show all "+all.length)+'</button>';
  setPanel("p-events",h,all.length);
}

/* ---------- panels ---------- */
var PANEL_RE=/^[a-z0-9][a-z0-9-]{0,39}$/;
var panelTypes=Object.create(null), panelLoad=Object.create(null), panelKeys=null;
var CTX={esc:esc, relTime:rel, link:linkOrText};
window.Dashboard={panel:function(type,fn){
  if(typeof type!=="string"||typeof fn!=="function") return;
  panelTypes[type]=fn;
  if(S) renderPanels();
}};
// A column named "constructor" must read the row's own value, not Object.prototype's.
function own(o,k){return Object.prototype.hasOwnProperty.call(o,k)?o[k]:undefined;}
function setHtml(el,html){if(el.__html!==html){el.__html=html; el.innerHTML=html; fillTimes(el);}}
function cell(v){
  if(v==null) return "";
  if(typeof v==="object") return '<code class="json">'+esc(JSON.stringify(v))+'</code>';
  var s=str(v); return linkOrText(s,s);
}
Dashboard.panel("table",function(el,data){
  var d=obj(data)||{}, rows=arr(d.rows).filter(obj), cols=arr(d.columns).filter(obj);
  if(!cols.length&&rows.length) cols=Object.keys(rows[0]).map(function(k){return {key:k,label:k};});
  if(!rows.length) return setHtml(el,empty("No rows."));
  setHtml(el,'<div class="tblwrap"><table><thead><tr>'+cols.map(function(c){return '<th>'+esc(c.label||c.key)+'</th>';}).join("")+'</tr></thead><tbody>'+
    rows.map(function(r){return '<tr>'+cols.map(function(c){return '<td>'+cell(own(r,str(c.key)))+'</td>';}).join("")+'</tr>';}).join("")+'</tbody></table></div>');
});
Dashboard.panel("kv",function(el,data){
  var d=arr(data).filter(obj);
  if(!d.length) return setHtml(el,empty("Nothing to show."));
  setHtml(el,'<dl class="kv">'+d.map(function(p){return '<dt>'+esc(p.key)+'</dt><dd>'+cell(p.value)+'</dd>';}).join("")+'</dl>');
});
Dashboard.panel("list",function(el,data){
  var d=arr(data);
  if(!d.length) return setHtml(el,empty("Nothing listed."));
  setHtml(el,'<ul class="l">'+d.map(function(x){
    var o=obj(x); return '<li><div class="row"><span class="grow">'+esc(o?o.text:x)+'</span>'+(o?tagEl(o.status):"")+'</div></li>';
  }).join("")+'</ul>');
});
Dashboard.panel("timeline",function(el,data){
  var d=arr(data).filter(obj).slice().sort(byNewest("at"));
  if(!d.length) return setHtml(el,empty("Nothing yet."));
  setHtml(el,d.map(function(e){return '<div class="ev">'+tm(e.at)+'<span>'+esc(e.text)+'</span></div>';}).join(""));
});
function loadPanel(type){
  if(panelLoad[type]) return;
  panelLoad[type]="loading";
  var s=document.createElement("script");
  s.src="panels/"+type+".js";
  s.onload=function(){panelLoad[type]=panelTypes[type]?"ok":"silent"; renderPanels();};
  s.onerror=function(){panelLoad[type]="failed"; renderPanels();};
  document.head.appendChild(s);
}
// A failing panel shows its error in its own box; nothing else is affected.
function panelNotice(sec,msg,cls){
  var n=sec.querySelector(".perr"), body=sec.querySelector(".pbody");
  n.hidden=!msg; body.hidden=!!msg; n.className="perr"+(cls?" "+cls:"");
  if(n.textContent!==msg) n.textContent=msg;
}
function renderPanels(){
  var host=document.getElementById("panels"), ps=arr(S&&S.panels).filter(obj);
  var keys=JSON.stringify(ps.map(function(p){return str(p.type);}));
  if(keys!==panelKeys){
    panelKeys=keys;
    host.innerHTML=ps.map(function(p,i){
      return '<section class="p" data-panel="'+i+'"><h2></h2><div class="perr" hidden></div><div class="pbody"></div></section>';
    }).join("");
  }
  // Direct children only: a panel may render its own section[data-panel] inside its body.
  var secs=host.children;
  ps.forEach(function(p,i){
    var sec=secs[i], type=str(p.type), h2=sec.querySelector("h2"), body=sec.querySelector(".pbody");
    var title=str(p.title)||type; if(h2.textContent!==title) h2.textContent=title;
    if(!PANEL_RE.test(type)) return panelNotice(sec,'Panel type "'+type+'" is not a valid name.');
    var fn=panelTypes[type];
    if(!fn){
      loadPanel(type);
      var ls=panelLoad[type];
      if(ls==="failed") return panelNotice(sec,"panels/"+type+".js is missing or failed to load. Reload the page after fixing it.");
      if(ls==="silent") return panelNotice(sec,'panels/'+type+'.js loaded but never called Dashboard.panel("'+type+'"), or threw while loading (see the browser console). Reload the page after fixing it.');
      return panelNotice(sec,"Loading panel…","loading");
    }
    try{fn(body,p.data,CTX); fillTimes(body); panelNotice(sec,"");}
    catch(e){panelNotice(sec,'Panel "'+type+'" failed: '+(e&&e.message||e));}
  });
}

/* ---------- other data: unknown top-level sections, collapsed ---------- */
function otherView(v){
  if(Array.isArray(v)&&v.length&&v.every(function(x){return !!obj(x);})){
    var cols=[]; v.forEach(function(r){Object.keys(r).forEach(function(k){if(cols.indexOf(k)<0) cols.push(k);});});
    return '<div class="tblwrap"><table><thead><tr>'+cols.map(function(c){return '<th>'+esc(c)+'</th>';}).join("")+'</tr></thead><tbody>'+
      v.map(function(r){return '<tr>'+cols.map(function(c){return '<td>'+cell(own(r,c))+'</td>';}).join("")+'</tr>';}).join("")+'</tbody></table></div>';
  }
  if(obj(v)) return '<dl class="kv">'+Object.keys(v).map(function(k){return '<dt>'+esc(k)+'</dt><dd>'+cell(v[k])+'</dd>';}).join("")+'</dl>';
  return '<pre class="detail">'+esc(JSON.stringify(v,null,2))+'</pre>';
}
function renderOther(){
  var sec=document.getElementById("p-other"), keys=Object.keys(S).filter(function(k){return KNOWN.indexOf(k)<0;});
  sec.hidden=!keys.length;
  if(!keys.length) return;
  setPanel("p-other",keys.map(function(k){
    return '<details data-k="'+esc(k)+'"'+(gui.other[k]?" open":"")+'><summary>'+esc(k)+'</summary>'+otherView(S[k])+'</details>';
  }).join(""),keys.length);
}

/* ---------- render ---------- */
function renderDiscussions(){
  document.getElementById("p-discussions").hidden=!discussions.length;
  if(!discussions.length)return;
  setPanel("p-discussions",'<ul class="l">'+discussions.map(function(d){return '<li><a href="/d/'+esc(str(d.id).split('/').map(encodeURIComponent).join('/'))+'/">'+esc(d.title)+'</a> <span class="tag">'+esc(d.archive?'Archived · '+d.archive.outcome:'Interview')+'</span></li>';}).join('')+'</ul>',discussions.length);
}
var SECTIONS=[renderStuck,renderWaiting,renderTasks,renderPanels,renderDeliv,renderEvents,renderDiscussions,renderOther];
function render(){
  var ae=document.activeElement, fk=ae&&ae.getAttribute?ae.getAttribute("data-f"):null, s0=0, s1=0, y=window.scrollY;
  if(fk&&ae.tagName==="TEXTAREA"){s0=ae.selectionStart; s1=ae.selectionEnd;}
  [renderHeader,renderAlert,renderSince,renderProjectInfo,renderQueue,renderNote,renderAccess].forEach(function(f){try{f();}catch(e){console.error(e);}});
  document.getElementById("grid").hidden=!S;
  document.getElementById("blockers").hidden=!S;
  // With nothing stuck, Waiting on others takes the full width and the empty
  // Stuck panel moves below it. The DOM is reordered (no CSS order) so reading
  // and tab order match what is shown. Only Stuck ever moves, so focus inside
  // Waiting survives a flip, and only when the order is wrong for the state.
  var bl=document.getElementById("blockers"), solo=!!S&&!arr(S.stuck).filter(obj).length;
  bl.classList.toggle("solo",solo);
  var first=bl.firstElementChild, pst=document.getElementById("p-stuck");
  if(first&&solo&&first===pst) bl.appendChild(pst);
  else if(first&&!solo&&first!==pst) bl.insertBefore(pst,first);
  if(S) SECTIONS.forEach(function(f){try{f();}catch(e){console.error(e);}});
  fillRejects();
  refreshActivityAge();
  var tas=document.querySelectorAll("textarea[data-draft]");
  for(var i=0;i<tas.length;i++){var v=drafts[tas[i].getAttribute("data-draft")]||""; if(tas[i].value!==v) tas[i].value=v;}
  if(fk&&document.activeElement!==ae){
    var el=findF(fk);
    if(el){el.focus({preventScroll:true}); if(el.tagName==="TEXTAREA"){try{el.setSelectionRange(s0,s1);}catch(e){}}}
  }
  if(Math.abs(window.scrollY-y)>1) window.scrollTo(0,y);
}

/* ---------- transport ---------- */
function poll(){
  if(!window.fetch||polling) return; polling=true;
  // A hung request would keep polling=true forever; abort it after 15 s so the
  // catch path below clears polling and marks the server down.
  var opts={cache:"no-store"}, timer=null;
  if(window.AbortController){var ac=new AbortController(); opts.signal=ac.signal; timer=setTimeout(function(){ac.abort();},15000);}
  fetch("state.json?t="+Date.now(),opts).then(function(r){
    if(r.status===401||r.status===403||r.status===404) return {denied:true};
    if(!r.ok) throw new Error("HTTP "+r.status);
    return r.json();
  }).then(function(d){
    if(timer){clearTimeout(timer); timer=null;}
    polling=false; server.up=true; server.downSince=null;
    if(d.denied){clearProtected("Access is unavailable. Your text drafts remain in this page’s memory; image drafts were cleared."); render(); return;}
    var nextViewer=obj(d.viewer), nextKey=JSON.stringify(nextViewer?nextViewer.user:null);
    if(viewerKey!==null&&nextKey!==viewerKey){clearProtected("Viewer identity changed. Reload to check the new account’s access. Your text drafts remain in this page’s memory; image drafts were cleared."); render(); return;}
    if(viewer&&viewer.permission==="write"&&nextViewer&&nextViewer.permission!=="write"){clearProtected("Write access was revoked. Reload to check your permissions. Your text drafts remain in this page’s memory; image drafts were cleared.");render();return;}
    if(accessLocked){render();return;}
    viewer=nextViewer||{user:null,permission:"write",canResolveConflicts:true};
    if(viewerKey===null){viewerKey=nextKey;LV_KEY="agent-dashboard.lastVisit."+encodeURIComponent(nextKey)+"."+DASH_ID;prevVisit=lvGet();}
    project=obj(d.project);agentRole=d.agentRole;goal=d.goal;
    discussions=arr(d.discussions).filter(obj);
    cardViews=obj(d.view&&d.view.cards)||Object.create(null);
    if(obj(d.status)) S=d.status;
    readState=str(d.read); readError=str(d.error); logRead=str(d.logRead); logError=str(d.logError);
    inbox=obj(d.inbox); inboxError=str(d.inboxError);
    delivery=obj(d.delivery); projectInfo=obj(d.projectInfo);
    var cfg=obj(d.config)||{};
    if(cfg.staleMinutes>0) STALE_MS=cfg.staleMinutes*60e3;
    if(cfg.noackMinutes>0) NOACK_MS=cfg.noackMinutes*60e3;
    var vr=arr(d.view&&d.view.replies).filter(function(x){return obj(x)&&x.rid!=null&&x.id!=null;});
    replies=vr.map(function(x){var r={rid:str(x.rid),id:str(x.id),v:x.v,option:x.option==null?null:str(x.option),text:str(x.text),at:x.at,stale:!!x.stale,context:obj(x.context),inReplyTo:x.inReplyTo,attachments:arr(x.attachments),redacted:x.redacted===true};if(Object.prototype.hasOwnProperty.call(x,"author"))r.author=x.author;return r;});
    acks=[];
    // ai: the ack's position in its reply's full, append-only ack list; it keys
    // the note's code blocks, so it must not depend on sorting or filtering.
    vr.forEach(function(x){arr(x.acks).forEach(function(a,ai){if(obj(a)) acks.push({rid:str(x.rid),state:str(a.state),note:a.note,record:a.record,at:a.at,ai:ai});});});
    var known=Object.create(null); replies.forEach(function(x){known[x.rid]=1;});
    local=local.filter(function(l){return !known[l.rid];});
    render();focusDesignFeedback();
  }).catch(function(){
    if(timer){clearTimeout(timer); timer=null;}
    polling=false;
    if(server.up!==false) server.downSince=Date.now();
    server.up=false; render();
  });
}

/* ---------- sending ---------- */
// Sends with the version the draft was started on, never the one current at send time.
function send(id,anyway){
  var it=findItem(id), st=U(id);
  if(!it){st.err="This card is no longer in the list."; render(); return;}
  if(st.sending||st.reading) return;
  if(!canWrite(it)){st.err="You cannot send a reply with the current access.";render();return;}
  var epoch=accessEpoch, sentViewerKey=viewerKey;
  var note=id==="NOTE", cv=note?0:curV(it), v=note?0:(st.draftV!=null?st.draftV:cv);
  if(!note&&v!==cv&&(!anyway||hasConflict(it))){st.err=hasConflict(it)?"The ruling changed. Answer the new version before sending.":"The question changed. Choose Send anyway or Answer the new version."; render(); return;}
  // An old-version draft keeps its text even if the new version has freeText:false.
  var textOff=it.freeText===false&&v===cv;
  var text=textOff?"":(drafts[id]||"").trim(), opt=note?null:(st.chip||null);
  if(!text&&!opt&&(textOff||!hasImages(id))){st.err=textOff?"Pick an option first.":"Write an answer or pick an option first."; render(); return;}
  if(opt&&labelsOf(it).indexOf(opt)<0){
    // The option was dropped in the newer version: keep the choice as text.
    text=(text?text+"\n":"")+'(picked "'+opt+'" on version '+v+')'; opt=null;
  }
  var body={id:id,v:v,text:text}; if(!textOff&&hasImages(id))body.attachments=imagesFor(id).map(function(f){return {name:f.name,data:f.url.slice(f.url.indexOf(',')+1)};}); if(opt) body.option=opt;
  if(note&&noteContext) body.context=noteContext;
  if(note&&noteReplyTo) body.inReplyTo=noteReplyTo;
  var fail=(body.context?"Regarding "+contextLabel(body.context):id)+" (version "+v+"): "+(opt?"["+opt+"] ":"")+text;
  // Untrimmed, as in the textarea: match ranges and Copy for terminal both use it.
  var snap={id:id,v:v,cv:cv,text:textOff?"":(drafts[id]||""),option:note?null:(st.chip||null),context:body.context||null,inReplyTo:body.inReplyTo||null,
    files:body.attachments?body.attachments.map(function(f){return str(f.name);}):[]};
  // Sending disables the box and button, which drops focus to the body. A
  // refusal hands it back to what had it (render's own restore sees only body).
  var fe=document.activeElement, fk=fe&&fe.getAttribute?fe.getAttribute("data-f"):null, fs0=0, fs1=0;
  if(fk&&fe.tagName==="TEXTAREA"){fs0=fe.selectionStart; fs1=fe.selectionEnd;}
  st.sending=true; st.err=""; st.failText=""; st.sentRid=""; dropReject(st); render();
  fetch("reply",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})
    .then(function(r){return r.text().then(function(t){var j=null; try{j=JSON.parse(t);}catch(e){} return {r:r,j:j};});})
    .then(function(x){
      if(epoch!==accessEpoch||sentViewerKey!==viewerKey)return;
      st.sending=false;
      if(x.r.status===401||x.r.status===403||x.r.status===404){clearProtected("Dashboard access is unavailable or has changed. Reload to check your permissions. Your text drafts remain in this page’s memory; image drafts were cleared.");render();return;}
      if(x.j&&x.j.ok===true&&x.j.rid!=null){
        var hasAuthor=Object.prototype.hasOwnProperty.call(x.j,"author");
        if(hasAuthor&&x.j.author!==viewer.user){clearProtected("Your submission was accepted under a changed viewer identity. Reload to check access and its recorded author. Your text draft remains in this page’s memory; image drafts were cleared. Do not send it again.");render();return;}
        var saved={rid:str(x.j.rid),id:id,v:v,option:opt,text:text,staleVersion:!!x.j.staleVersion,context:body.context,inReplyTo:body.inReplyTo,at:x.j.at||new Date().toISOString(),attachments:arr(x.j.attachments)};
        if(hasAuthor)saved.author=x.j.author;
        local.push(saved);
        drafts[id]=""; delete imageDrafts[id]; st.hasDraft=false; st.chip=null; st.again=false; st.draftV=null; dropReject(st);
        st.sentRid=str(x.j.rid)+(x.j.staleVersion?" (marked stale: the agent will ask again)":"");
      } else {
        st.err=(x.j&&x.j.error)?"Not sent: "+str(x.j.error):"Not sent: the service answered HTTP "+x.r.status+".";
        // Offer the paste-into-chat fallback only when the service is broken.
        // A 4xx is a deliberate refusal; after a 422 the text may be a secret.
        if(!x.j||x.r.status>=500) st.failText=fail;
        // The server is the only gate; local matching only explains its refusal.
        if(x.r.status===422){
          snap.field=x.j&&typeof x.j.field==="string"?x.j.field:"text";
          snap.patterns=arr(x.j&&x.j.patterns);
          snap.spans=snap.field==="text"&&window.SecretSpans?window.SecretSpans.spans(snap.text,snap.patterns):[];
          // The refusal names no file: match the names this page sent.
          snap.flagged=snap.field==="attachment"&&window.SecretSpans?snap.files.filter(function(n){return window.SecretSpans.spans(n,snap.patterns).length>0;}):[];
          // Without a local match at refusal time, later re-matching proves nothing.
          snap.located=snap.spans.length>0; snap.edited=false; snap.refused=snap.text;
          st.reject=snap;
        }
      }
      render();
      if(x.r.status===422&&fk&&(!document.activeElement||document.activeElement===document.body)){
        var fel=findF(fk);
        if(fel){fel.focus({preventScroll:true}); if(fel.tagName==="TEXTAREA"){try{fel.setSelectionRange(fs0,fs1);}catch(e){}}}
      }
    },function(){
      if(epoch!==accessEpoch||sentViewerKey!==viewerKey)return;
      st.sending=false; st.err="Not sent: the service is unreachable."; st.failText=fail; render();
    });
}
function rebind(id){
  var it=findItem(id), st=U(id); if(!it||st.sending||st.reading) return;
  // Rebinding to an options-only version would hide the typed text and never
  // send it. Refuse and keep the box; the person chooses Send anyway or Clear.
  var typed=(drafts[id]||"").trim();
  if(it.freeText===false&&(typed||hasImages(id))){
    st.err='The new version takes options only, so this draft would not be sent. Use Send anyway to send it against the old version, or Clear to drop it.';
    render(); return;
  }
  st.draftV=curV(it);
  if(st.chip&&labelsOf(it).indexOf(st.chip)<0) st.chip=null;
  // Dropping a chip can leave nothing to send; do not keep an empty draft bound.
  if(!st.chip&&!typed&&!hasImages(id)) st.draftV=null;
  st.err=""; dropReject(st); render();
}
function clearBox(id){var st=U(id); if(st.sending||st.reading) return; drafts[id]=""; delete imageDrafts[id]; st.hasDraft=false; st.chip=null; st.draftV=null; st.err=""; st.failText=""; dropReject(st); render();}

/* ---------- events and boot ---------- */
document.addEventListener("click",function(e){
  var b=e.target.closest&&e.target.closest("[data-act]"); if(!b) return;
  var act=b.getAttribute("data-act"), id=b.getAttribute("data-id"), st=id!=null?U(id):null;
  if(b.disabled)return;
  if(["context","followup","uncontext","again","opt","send","sendold","rebind","clear"].indexOf(act)>=0&&!canWrite(id?findItem(id):null))return;
  switch(act){
    case "context": selectContext(JSON.parse(b.getAttribute("data-context")),null); break;
    case "followup": selectContext(JSON.parse(b.getAttribute("data-context")),b.getAttribute("data-rid")); break;
    case "uncontext": if(!U("NOTE").sending&&!U("NOTE").reading){noteContext=null; noteReplyTo=null; U("NOTE").err=""; dropReject(U("NOTE")); render();} break;
    case "optional": gui.optional=!gui.optional; render(); break;
    case "details": st.details=!st.details; render(); break;
    case "thread": st.thread=!st.thread; render(); break;
    case "again": st.again=true; st.sentRid=""; render(); var t0=findF("ta|"+id); if(t0) t0.focus({preventScroll:true}); break;
    case "answered": gui.answered=!gui.answered; render(); break;
    case "allevents": gui.allEvents=!gui.allEvents; render(); break;
    case "allnotes": gui.allNotes=!gui.allNotes; render(); break;
    case "opt":
      var it=findItem(id), o=it&&arr(it.options)[+b.getAttribute("data-i")]; if(!o) return;
      var lbl=str(o.label);
      if(st.sending||st.reading)return;
      if(st.chip===lbl){st.chip=null; if(!st.hasDraft) st.draftV=null;}
      else {bind(id); st.chip=lbl;}
      st.err=""; dropReject(st); render();
      break;
    case "removeimage": if(st.sending||st.reading||!canWrite(findItem(id)))return;imagesFor(id).splice(+b.getAttribute("data-i"),1);st.hasDraft=!!drafts[id]||hasImages(id);if(!st.hasDraft&&!st.chip)st.draftV=null;dropReject(st);render();break;
    case "send": send(id,false); break;
    case "sendold": send(id,true); break;
    case "rebind": rebind(id); break;
    case "clear": clearBox(id); break;
    case "copyfail": copyText(st.failText).then(function(ok){if(ok) flash(st,"failCopied"); else showManual(id,st,st.failText);}); break;
    case "copyterm":
      // Pure client-side: copying never sends, acknowledges or stores the draft.
      if(!st.reject) return;
      var term=terminalText(st.reject);
      copyText(term).then(function(ok){if(ok){st.manual=""; flash(st,"termCopied");} else showManual(id,st,term);});
      break;
    case "selspan":
      var sp=st.reject&&st.reject.spans[+b.getAttribute("data-i")], sta=findF("ta|"+id);
      if(sp&&sta){sta.focus(); try{sta.setSelectionRange(sp[0],sp[1]);}catch(e){}}
      break;
    case "copyinstr": var ci=findItem(id); if(ci) copyText(str(ci.instructions)).then(function(ok){if(ok) flash(st,"instrCopied");}); break;
    case "copycode":
      // Copying is read-only, so it works for viewers without write access too.
      var ck=b.getAttribute("data-k"), cp=b.getAttribute("data-p");
      if(cp!=null){copyMsgCode(cp,ck); break;}
      var cbody=codeBlock(findItem(id),ck); if(cbody==null) return;
      copyText(cbody).then(function(ok){
        st.codeFailed=ok?null:ck; st.codeCopied=ok?ck:null; render();
        if(ok){setTimeout(function(){if(st.codeCopied===ck){st.codeCopied=null; render();}},2500); return;}
        // No answer box may be on screen for the manual-copy panel; select the block instead.
        var ce=findF("cx|"+id+"|"+ck);
        if(ce&&window.getSelection){var rg=document.createRange(); rg.selectNodeContents(ce); var sel=window.getSelection(); sel.removeAllRanges(); sel.addRange(rg);}
      });
      break;
    case "copyall": copyText(unacked().map(function(r){return messageLabel(r)+": "+replyText(r);}).join("\n")).then(function(ok){if(ok) flash(gui,"allCopied");}); break;
    case "seen": prevVisit=Date.now(); lvSet(prevVisit); render(); break;
  }
});
function imageTarget(t){var el=t.closest&&t.closest('[data-composer],#note');return el?(el.id==='note'?'NOTE':el.getAttribute('data-composer')):null;}
document.addEventListener('change',function(e){var id=e.target.getAttribute&&e.target.getAttribute('data-image-picker');if(id!==null&&id!==undefined)addImages(id,e.target.files);});
document.addEventListener('paste',function(e){var id=imageTarget(e.target);if(!id||!e.clipboardData)return;var files=Array.from(e.clipboardData.files);if(files.length){e.preventDefault();addImages(id,files);}});
document.addEventListener('dragover',function(e){if(imageTarget(e.target)&&e.dataTransfer&&Array.from(e.dataTransfer.types).indexOf('Files')>=0)e.preventDefault();});
document.addEventListener('drop',function(e){var id=imageTarget(e.target);if(id&&e.dataTransfer&&e.dataTransfer.files.length){e.preventDefault();addImages(id,e.dataTransfer.files);}});
document.addEventListener("input",function(e){
  var t=e.target; if(t.tagName!=="TEXTAREA"||!t.hasAttribute("data-draft")) return;
  var id=t.getAttribute("data-draft");if(!canWrite(findItem(id))||U(id).sending)return;
  var st=U(id), had=!!st.hasDraft, hadV=st.draftV;
  drafts[id]=t.value; st.hasDraft=t.value!==""||hasImages(id)||st.reading;
  if(st.hasDraft) bind(id); else if(!st.chip) st.draftV=null;
  // Keep the refusal panel while editing and show which parts still match.
  if(st.reject) refreshReject(id);
  if(had!==st.hasDraft||hadV!==st.draftV||st.err&&!st.failText&&!st.reject){st.err=st.failText||st.reject?st.err:""; render();}
});
document.addEventListener("keydown",function(e){
  var t=e.target, id=t.getAttribute&&t.getAttribute("data-id");
  if(id==null||!canWrite(findItem(id))) return;
  var inBox=t.closest&&(t.closest(".box")||t.closest(".notebox"));
  // Keys on the rejection help must neither clear the kept draft nor resend it.
  if(!inBox||t.closest(".reject,.manualcopy")) return;
  if(e.key==="Enter"&&(e.ctrlKey||e.metaKey)){e.preventDefault(); send(id,false);}
  else if(e.key==="Escape"){e.preventDefault(); clearBox(id);}
});
document.addEventListener("visibilitychange",function(){
  if(document.visibilityState==="hidden") lvSet(Date.now());
  else {var p=lvGet(); if(p!=null) prevVisit=p; render();}
});
document.addEventListener("toggle",function(e){
  var d=e.target; if(!d.matches||!d.matches("#p-other details[data-k]")) return;
  gui.other[d.getAttribute("data-k")]=d.open;
},true);
window.addEventListener("pagehide",function(){lvSet(Date.now());});

render();
poll();
setInterval(poll,POLL_MS);
setInterval(tick,TICK_MS);
})();
