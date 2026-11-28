// Project information section (issue #3), shared by the project overview and
// the reserved <project>/project-info dashboard page. It renders only the
// server-produced projectInfo object, never status.projectInfo, because the
// service re-validates the stored section and drops it when it is invalid.
// No page globals: both pages load this before their own script.
(function(root){
"use strict";
var NO_WATCHER="No watcher armed; the agent is not listening.";
var DELIVERED_IDLE="Last watcher delivered a wake-up and exited; no watcher is listening now.";
// delivery.read() downgrades stale starting/delivering records, so a live one means a watcher is active.
var DELIVERY={listening:["ok","Agent listening"],starting:["ok","Watcher starting"],delivering:["ok","Delivering a wake-up"],
  expired:["warn","Watcher expired"],unavailable:["bad","Agent unavailable"]};
var REASONS={"context-changed":"not covered: context changed","command-changed":"not covered: command changed"};
var STORED="Stored. Nothing is read or done until the agent acknowledges it; see Requests and history.";

function esc(v){return String(v==null?"":v).replace(/[&<>"'`]/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;","`":"&#96;"}[c];});}
function arr(v){return Array.isArray(v)?v:[];}
function obj(v){return v&&typeof v==="object"&&!Array.isArray(v)?v:null;}
function str(v){return v==null?"":String(v);}
// Card ids and command strings come from the agent; "constructor" must not hit Object.prototype.
function own(o,k){return o&&Object.prototype.hasOwnProperty.call(o,k)?o[k]:undefined;}
function parseT(s){if(!s)return null;var d=new Date(s);return isNaN(d)?null:d;}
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
function fillTimes(el){var els=el.querySelectorAll("time[data-t]");for(var i=0;i<els.length;i++){var t=rel(els[i].getAttribute("data-t"));if(els[i].textContent!==t)els[i].textContent=t;}}
function dashUrl(id){return "/d/"+str(id).split("/").map(encodeURIComponent).join("/")+"/";}
function plural(n,one,many){return n+" "+(n===1?one:many);}

// http(s) opens a new tab; a root-relative path stays on this service. The
// validator already refuses everything else; this is the page's own check.
function link(l){
  var url=str(l.url), label=str(l.label)||url, kind=l.kind?' <span class="tag">'+esc(l.kind)+'</span>':"";
  if(/^https?:\/\/[^\s\\]+$/i.test(url)) return '<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">'+esc(label)+'</a>'+kind;
  if(/^\/(?![\/\\])[^\s\\]*$/.test(url)) return '<a href="'+esc(url)+'">'+esc(label)+'</a>'+kind;
  return esc(label)+' <span class="muted">('+esc(url)+')</span>'+kind;
}
function ctxLine(c,cls){
  var keys=c?Object.keys(c):[];
  if(!keys.length) return "";
  return '<p class="'+cls+'">'+keys.map(function(k){return '<span><span class="muted">'+esc(k)+':</span> '+esc(c[k])+'</span>';}).join("")+'</p>';
}
function artifacts(list){
  var part=/^[a-z0-9][a-z0-9._-]{0,39}$/, revision=/^[0-9a-f]{64}$/;
  var items=arr(list).slice(0,8).map(function(a){
    if(!obj(a)||typeof a.dashboardId!=="string"||typeof a.name!=="string"||typeof a.revision!=="string"||typeof a.title!=="string") return "";
    var parts=a.dashboardId.split("/");
    if(parts.length!==2||!parts.every(function(p){return part.test(p);})||!part.test(a.name)||!revision.test(a.revision)||!a.title.trim()) return "";
    var url="/d/"+a.dashboardId+"/artifacts/"+a.name+"/"+a.revision+"/";
    return '<li><a href="'+esc(url)+'">'+esc(a.title)+'</a>'+(typeof a.status==="string"&&a.status?' <span class="muted">'+esc(a.status)+'</span>':"")+
      ' <span class="muted" title="'+esc(a.revision)+'">revision '+esc(a.revision.slice(0,12))+'</span></li>';
  }).filter(Boolean);
  return items.length?'<h4>Artifacts</h4><ul class="pi-list">'+items.join("")+'</ul>':"";
}
function badge(card,cov,command){
  var c=obj(own(cov,command));
  if(c&&c.state==="verified"){
    var at=obj(card.verified)&&card.verified.at;
    return '<span class="tag ok">verified'+(at?" "+tm(at):"")+'</span>';
  }
  var reason=c&&own(REASONS,str(c.reason));
  return '<span class="tag warn">'+esc(reason||"not verified")+'</span>';
}
function sourced(title,items,note){
  items=arr(items).filter(obj);
  if(!items.length) return "";
  return '<h4>'+esc(title)+(note?' <span class="muted">'+esc(note)+'</span>':"")+'</h4><ul class="pi-list">'+items.map(function(x){
    return '<li><span class="pi-text">'+esc(x.text)+'</span>'+(x.source?'<span class="pi-source">Source: '+esc(x.source)+'</span>':"")+'</li>';
  }).join("")+'</ul>';
}
function commandsHtml(card,cov,cid){
  var cmds=arr(card.commands).filter(obj);
  if(!cmds.length) return "";
  return '<h4>Commands <span class="muted">shown verbatim; nothing runs them</span></h4>'+cmds.map(function(c,i){
    var command=str(c.command);
    return '<div class="pi-cmd"><div class="pi-cmd-head"><b>'+esc(c.label)+'</b>'+badge(card,cov,command)+
      '<button type="button" class="btn sm" data-pi-act="copy" data-pi-card="'+esc(cid)+'" data-pi-i="'+i+'">Copy</button></div>'+
      '<pre class="pi-code"><code>'+esc(command)+'</code></pre>'+
      (c.interpretation?'<p><span class="muted">Reading the result:</span> '+esc(c.interpretation)+'</p>':"")+
      (c.limits?'<p><span class="muted">Limits:</span> '+esc(c.limits)+'</p>':"")+'</div>';
  }).join("");
}
function verifiedHtml(card,cov){
  var v=obj(card.verified), moved=Object.keys(cov).some(function(k){var x=obj(cov[k]);return x&&x.reason==="context-changed";});
  if(!v) return '<h4>Verification</h4><p class="muted">Not verified: no check of these commands is recorded.</p>';
  return '<h4>Verification</h4><p>Checked '+tm(v.at)+' <span class="muted">('+esc(absT(v.at))+')</span></p>'+
    (v.scope?'<p><span class="muted">Scope:</span> '+esc(v.scope)+'</p>':"")+
    (moved?'<p class="warn">The card\u2019s context changed since this check, so none of its commands count as verified.</p>':"")+
    (Object.keys(obj(v.context)||{}).length?'<p class="muted">Bound to this context:</p>'+ctxLine(v.context,"pi-ctx"):'<p class="muted">Bound to no context (the card had none).</p>');
}
function coverageSummary(card,cov){
  var cmds=arr(card.commands).filter(obj), ok=0;
  cmds.forEach(function(c){var x=obj(own(cov,str(c.command)));if(x&&x.state==="verified")ok++;});
  return cmds.length?' <span class="muted">· '+plural(cmds.length,"command","commands")+', '+ok+' verified</span>':"";
}
function cardHtml(card,info,opts){
  var cid=str(card.id), cov=obj(own(obj(info.coverage)||{},cid))||{}, links=arr(card.links).filter(obj);
  var h='<article class="pi-card" id="pi-card-'+esc(encodeURIComponent(cid))+'"><h3>'+esc(card.title)+'</h3><p class="pi-summary">'+esc(card.summary)+'</p>'+
    ctxLine(obj(card.context),"pi-ctx");
  if(links.length) h+='<ul class="pi-links">'+links.map(function(l){return '<li>'+link(l)+'</li>';}).join("")+'</ul>';
  h+='<details data-pi-card="'+esc(cid)+'"><summary>Details'+coverageSummary(card,cov)+'</summary><div class="pi-details">'+
    (card.details?'<p class="pi-pre">'+esc(card.details)+'</p>':"")+
    sourced("Facts",card.facts,"observed")+
    sourced("Instructions",card.instructions,"derived from configuration or documentation, not observed")+
    commandsHtml(card,cov,cid)+
    (card.uncertainty?'<h4>Uncertainty</h4><p>'+esc(card.uncertainty)+'</p>':"")+
    verifiedHtml(card,cov)+artifacts(card.artifacts)+'</div></details>';
  if(opts.canAsk||opts.cardExtra){
    h+='<div class="pi-acts">'+(opts.canAsk?'<button type="button" class="lnk" data-pi-act="ask" data-pi-card="'+esc(cid)+'">Ask the responsible agent</button>':"")+
      (opts.cardExtra?opts.cardExtra(card):"")+'</div>';
  }
  return h+'</article>';
}
function agentHtml(info){
  var d=obj(info.delivery), u=Number.isInteger(info.unacked)&&info.unacked>0?info.unacked:0, line;
  if(!d) line='<span class="tag warn">'+esc(NO_WATCHER)+'</span>';
  else {
    var s=str(d.state), r=str(d.reason), m=own(DELIVERY,s);
    // "delivered" persists after the watcher exits and after acks, and the
    // record does not say which request it was for: a later request may have
    // had no wake-up at all. Say only what is certain; the count stands beside it.
    if(s==="delivered") line='<span class="tag warn">'+esc(DELIVERED_IDLE)+'</span>';
    // listening carries no useful reason; the others say why or what to do next.
    else line=m?'<span class="tag '+m[0]+'">'+esc(m[1]+(s!=="listening"&&r?": "+r:""))+'</span>'
      :'<span class="tag">'+esc("Watcher state: "+(s||"unknown")+(r?" · "+r:""))+'</span>';
  }
  return '<p class="pi-agent">'+line+' <span class="'+(u?"warn":"muted")+'">'+esc(u?plural(u,"request","requests")+" not yet acknowledged":"No unacknowledged requests")+'</span></p>';
}
function sectionHtml(info,opts){
  var head='<h2 id="pi-h">Project information</h2>', role='<b>'+esc(info.role||"no role registered")+'</b>';
  if(typeof info.error==="string") return '<section class="pi" aria-labelledby="pi-h">'+head+'<p class="pi-line bad">Project information maintained by '+role+' is invalid and not shown: '+esc(info.error)+'</p></section>';
  if(!Array.isArray(info.cards)) return '<section class="pi" aria-labelledby="pi-h">'+head+'<p class="pi-line muted">Project information enabled; nothing published yet. Maintained by '+role+'.</p></section>';
  var h='<section class="pi" aria-labelledby="pi-h">'+head+'<p class="pi-line">Maintained by '+role+(info.goal?' <span class="muted">· '+esc(info.goal)+'</span>':"")+
    (info.updated?' · updated '+tm(info.updated):"")+(opts.requestsHref?' · <a href="'+esc(opts.requestsHref)+'">Requests and history</a>':"")+'</p>';
  if(opts.agentState) h+=agentHtml(info);
  if(info.handover) h+='<div class="pi-handover"><b>Handover:</b> '+esc(info.handover)+'</div>';
  h+='<div class="pi-cards">'+info.cards.filter(obj).map(function(c){return cardHtml(c,info,opts);}).join("")+'</div>';
  if(opts.canAsk&&!opts.onAsk) h+=composerHtml(info,opts);
  return h+'</section>';
}

/* ---------- built-in composer (overview only; the dashboard page reuses its own) ---------- */
// One composer per page. The draft lives here, not in the DOM, so a re-render
// or a recreated container never loses it.
var state={open:Object.create(null), ctx:null, draft:"", sending:false, err:"", done:"", reject:null, focus:null, s0:0, s1:0};
var cur={el:null, info:null, opts:{}};
function findCard(id){var f=arr(cur.info&&cur.info.cards).filter(function(c){return obj(c)&&str(c.id)===id;});return f.length===1?f[0]:null;}
function lineCol(text,i){var before=text.slice(0,i).split("\n");return "line "+before.length+", column "+(before[before.length-1].length+1);}
// Only the alert line is a live region: the body below it is refilled while
// someone types, and a live region would re-announce it on every keystroke.
function rejectHtml(){
  return '<div class="reject"><p role="alert"><b>Not stored.</b> '+esc(state.reject.error)+'</p><div data-pi-reject>'+rejectBody()+'</div></div>';
}
// Same wording rules as the dashboard page's refusal panel (dashboard.js rejectHtml).
function rejectBody(){
  var r=state.reject, n=r.spans.length, same=r.edited?'':' Your draft is unchanged.';
  if(r.field==="context") return '<p>The card reference attached to this request was refused, so your text has not been checked yet. Cancel and ask from the card again, or tell the maintainer.</p>';
  if(r.field!=="text"||!r.located) return '<p>This page could not pinpoint the part the server flagged. Look for passwords, tokens, keys, or text such as “password=” or “token:”.'+same+'</p>';
  if(!n) return '<p>No part of the current draft matches the server’s patterns. The server has the final say, so send again to check.</p>';
  return '<p>'+(r.edited?(n===1?"1 part still looks":n+" parts still look")+' like a secret.':(n===1?"This part of your draft looks":"These "+n+" parts of your draft look")+' like a secret.')+' Remove or rephrase, then send again.'+same+'</p><ul class="reject-spans">'+r.spans.map(function(s,i){
    return '<li><span class="reject-at">At '+esc(lineCol(r.text,s[0]))+'</span><button type="button" class="lnk" data-pi-act="sel" data-pi-i="'+i+'">Select in draft</button></li>';
  }).join("")+'</ul>';
}
// Advisory only, as on the dashboard page (dashboard.js refreshReject): re-match
// the edited draft against the patterns from the last refusal, so Select in draft
// never uses offsets into text that is gone. Only the panel body is refilled; the
// textarea is never replaced while someone types (scroll position, IME input).
function refreshReject(){
  var r=state.reject; if(!r) return;
  r.text=state.draft;
  r.edited=r.text!==r.refused;
  if(r.field==="text"&&r.located) r.spans=root.SecretSpans.spans(r.text,r.patterns);
  var slot=cur.el&&cur.el.querySelector("[data-pi-reject]");
  if(!slot){redraw(); return;}
  slot.innerHTML=rejectBody();
  // Keep render()'s cache in step so the next poll does not rewrite the textarea.
  cur.el.__piHtml=pageHtml(cur.info,cur.opts);
}
function composerHtml(info,opts){
  if(!state.ctx) return state.done?'<div class="pi-compose" id="pi-compose"><p class="hint okmsg" role="status">'+esc(state.done)+' <a href="'+esc(opts.requestsHref||dashUrl(info.dashboardId))+'">Requests and history</a></p></div>':"";
  var c=state.ctx, gone=!findCard(c.id);
  return '<div class="pi-compose notebox" id="pi-compose" role="group" aria-labelledby="pi-compose-h"><h3 id="pi-compose-h">Ask the responsible agent</h3>'+
    '<p class="pi-chip">Regarding <b>'+esc(c.id+" · "+c.label)+'</b>'+(gone?' <span class="warn">This card is no longer listed; the reference is kept.</span>':"")+'</p>'+
    '<textarea data-pi-f="ta" aria-label="Request about '+esc(c.label)+'" placeholder="Ask a question or describe what you need"'+(state.sending?" disabled":"")+'></textarea>'+
    '<div class="acts"><button type="button" class="btn pri" data-pi-act="send" data-pi-f="send"'+(state.sending?" disabled":"")+'>'+(state.sending?"Storing…":"Send")+'</button>'+
    '<button type="button" class="btn" data-pi-act="cancel" data-pi-f="cancel"'+(state.sending?" disabled":"")+'>Cancel</button><span class="keys">Ctrl+Enter sends</span></div>'+
    '<p class="muted pi-note">Stored on '+esc(info.dashboardId)+' for '+esc(info.role||"the registered role")+'. Nothing starts an agent or runs a command.</p>'+
    (state.err?'<p class="hint err" role="alert">'+esc(state.err)+'</p>':"")+(state.reject?rejectHtml():"")+'</div>';
}
function redraw(){if(cur.el) render(cur.el,cur.info,cur.opts);}
function focusTa(){var ta=cur.el&&cur.el.querySelector('[data-pi-f="ta"]');if(ta){ta.focus();if(ta.scrollIntoView)ta.scrollIntoView({block:"center"});}}
function ask(id){
  var card=findCard(id); if(!card) return;
  var c={section:"projectInfo",id:str(card.id),label:Array.from(str(card.title)).slice(0,500).join("")};
  if(cur.opts.onAsk){cur.opts.onAsk(c);return;}
  if(state.sending) return;
  if(state.ctx&&state.draft.trim()&&state.ctx.id!==c.id){state.err="You have an unsent request about "+state.ctx.label+". Send or cancel it first."; redraw(); focusTa(); return;}
  state.ctx=c; state.err=""; state.done=""; state.reject=null; redraw(); focusTa();
}
function cancel(){
  if(state.sending) return;
  var id=state.ctx&&state.ctx.id;
  state.ctx=null; state.draft=""; state.err=""; state.reject=null; redraw();
  // Return keyboard focus to the card the request was about.
  var b=id&&cur.el&&cur.el.querySelector('[data-pi-act="ask"][data-pi-card="'+cssEsc(id)+'"]'); if(b) b.focus();
}
function cssEsc(s){return window.CSS&&CSS.escape?CSS.escape(s):str(s).replace(/["\\]/g,"\\$&");}
function send(){
  var info=cur.info, c=state.ctx; if(!info||!c||state.sending) return;
  var raw=state.draft, text=raw.trim();
  if(!text){state.err="Write a request first."; redraw(); focusTa(); return;}
  state.sending=true; state.err=""; state.reject=null; redraw();
  var body={id:"NOTE",v:0,text:text,context:{section:c.section,id:c.id,label:c.label}};
  fetch(dashUrl(info.dashboardId)+"reply",{method:"POST",headers:{"Content-Type":"application/json"},credentials:"same-origin",body:JSON.stringify(body)})
    .then(function(r){return r.text().then(function(t){var j=null;try{j=JSON.parse(t);}catch(e){}return {r:r,j:j};});})
    .then(function(x){
      state.sending=false;
      var error=x.j&&typeof x.j.error==="string"?x.j.error:"";
      if(x.r.ok&&x.j&&x.j.ok===true){
        state.ctx=null; state.draft=""; state.done=STORED+(x.j.rid!=null?" Request "+str(x.j.rid)+".":"");
        redraw(); if(cur.opts.onStored) cur.opts.onStored(); return;
      }
      if(x.r.status===422&&x.j&&Array.isArray(x.j.patterns)){
        var field=typeof x.j.field==="string"?x.j.field:"text";
        var patterns=arr(x.j.patterns), spans=field==="text"&&root.SecretSpans?root.SecretSpans.spans(raw,patterns):[];
        // Without a local match at refusal time, later re-matching proves nothing.
        state.reject={error:error,field:field,text:raw,refused:raw,patterns:patterns,spans:spans,located:spans.length>0,edited:false};
      } else if(x.r.status===404) state.err="Not stored: requests are unavailable. The project-information dashboard is disabled or no longer visible to you. Your draft is kept.";
      else if(x.r.status===401||x.r.status===403) state.err="Not stored: you no longer have write access"+(error?" ("+error+")":"")+". Reload to check your access. Your draft is kept.";
      else state.err="Not stored: "+(error||"the service answered HTTP "+x.r.status)+". Your draft is kept.";
      redraw();
    },function(){state.sending=false; state.err="Not stored: the service is unreachable. Your draft is kept."; redraw();});
}
function copy(cid,i){
  var card=findCard(cid), c=card&&arr(card.commands).filter(obj)[i]; if(!obj(c)) return;
  var btn=cur.el.querySelector('[data-pi-act="copy"][data-pi-card="'+cssEsc(cid)+'"][data-pi-i="'+i+'"]');
  function done(t){if(btn){btn.textContent=t; setTimeout(function(){btn.textContent="Copy";},2000);}}
  // Without clipboard access, select the command so Ctrl+C works.
  function fallback(){var code=btn&&btn.parentNode.parentNode.querySelector("code");if(code){var r=document.createRange();r.selectNodeContents(code);var s=getSelection();s.removeAllRanges();s.addRange(r);}done("Selected");}
  if(navigator.clipboard&&navigator.clipboard.writeText) navigator.clipboard.writeText(str(c.command)).then(function(){done("Copied");},fallback);
  else fallback();
}

function pageHtml(info,opts){return info&&typeof info.dashboardId==="string"?sectionHtml(info,opts):"";}
function render(el,info,opts){
  opts=opts||{};
  info=obj(info);
  cur={el:el,info:info,opts:opts};
  if(!el) return;
  // A poll without the section (archive and re-register, a folder briefly
  // missing) hides the composer but keeps the card reference with the draft,
  // so the text can never be sent under another card's reference.
  var html=pageHtml(info,opts);
  if(el.__piHtml===html){fillTimes(el); return;}
  var ae=document.activeElement, inside=!!ae&&ae!==el&&el.contains(ae), key=inside?ae.getAttribute("data-pi-f"):null, s0=0, s1=0, y=window.scrollY;
  // A keyboard user on a summary, link or button keeps focus across a poll
  // that rewrites the section: find the same spot again by position, and
  // accept it only when the tag and card still match.
  var path=inside&&!key?pathTo(el,ae):null, tag=inside?ae.tagName:"", owner=inside?cardOf(ae):null;
  if(key==="ta"){s0=ae.selectionStart; s1=ae.selectionEnd;}
  el.__piHtml=html; el.innerHTML=html; fillTimes(el);
  // Open state is applied after the write, not baked into the markup, so
  // toggling a card does not force a rewrite (and a lost selection) next poll.
  var ds=el.querySelectorAll("details[data-pi-card]");
  for(var i=0;i<ds.length;i++) ds[i].open=!!own(state.open,ds[i].getAttribute("data-pi-card"));
  var ta=el.querySelector('[data-pi-f="ta"]');
  if(ta){
    ta.value=state.draft;
    if(key==="ta"||state.focus==="ta"){ta.focus({preventScroll:true}); try{ta.setSelectionRange(key==="ta"?s0:state.s0,key==="ta"?s1:state.s1);}catch(e){}}
  }
  if(key&&key!=="ta"){var f=el.querySelector('[data-pi-f="'+key+'"]'); if(f) f.focus({preventScroll:true});}
  if(path){var n=follow(el,path); if(n&&n.tagName===tag&&cardOf(n)===owner) n.focus({preventScroll:true});}
  if(Math.abs(window.scrollY-y)>1) window.scrollTo(0,y);
}
function pathTo(el,node){
  var p=[];
  for(;node&&node!==el;node=node.parentElement){var i=0,s=node; while((s=s.previousElementSibling)) i++; p.unshift(i);}
  return node===el?p:null;
}
function follow(el,p){var n=el; for(var i=0;i<p.length&&n;i++) n=n.children[p[i]]; return n||null;}
function cardOf(node){var c=node.closest&&node.closest(".pi-card"); return c?c.id:null;}

document.addEventListener("click",function(e){
  var b=e.target.closest&&e.target.closest("[data-pi-act]"); if(!b||b.disabled||!cur.el||!cur.el.contains(b)) return;
  var act=b.getAttribute("data-pi-act"), cid=b.getAttribute("data-pi-card");
  if(act==="ask") ask(cid);
  else if(act==="send") send();
  else if(act==="cancel") cancel();
  else if(act==="copy") copy(cid,+b.getAttribute("data-pi-i"));
  else if(act==="sel"){var r=state.reject, sp=r&&r.spans[+b.getAttribute("data-pi-i")], ta=cur.el.querySelector('[data-pi-f="ta"]'); if(sp&&ta){ta.focus(); try{ta.setSelectionRange(sp[0],sp[1]);}catch(x){}}}
});
document.addEventListener("input",function(e){
  var t=e.target; if(!t.getAttribute||t.getAttribute("data-pi-f")!=="ta") return;
  state.draft=t.value; state.s0=t.selectionStart; state.s1=t.selectionEnd;
  // Keep the refusal panel while editing and show which parts still match.
  if(state.reject) refreshReject();
  else if(state.err){state.err=""; redraw();}
});
// Remember focus and caret so the textarea gets them back after a re-render
// that recreates it, including the one that disables it while a send runs.
document.addEventListener("focusin",function(e){var t=e.target; if(t.getAttribute&&t.getAttribute("data-pi-f")==="ta") state.focus="ta";});
document.addEventListener("focusout",function(e){
  var t=e.target; if(!t.getAttribute||t.getAttribute("data-pi-f")!=="ta") return;
  state.s0=t.selectionStart; state.s1=t.selectionEnd;
  // A removed element also loses focus; only a real move elsewhere clears it.
  setTimeout(function(){if(t.isConnected) state.focus=null;},0);
});
document.addEventListener("keydown",function(e){
  var t=e.target; if(!t.getAttribute||t.getAttribute("data-pi-f")!=="ta") return;
  if(e.key==="Enter"&&(e.ctrlKey||e.metaKey)){e.preventDefault(); send();}
  else if(e.key==="Escape"&&!t.value.trim()){e.preventDefault(); cancel();}
});
document.addEventListener("toggle",function(e){
  var d=e.target; if(!d.matches||!d.matches("details[data-pi-card]")) return;
  state.open[d.getAttribute("data-pi-card")]=d.open;
},true);

root.ProjectInfo={render:render};
})(window);
