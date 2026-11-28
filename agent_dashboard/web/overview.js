(function(){
"use strict";
var POLL_MS=10000, TICK_MS=5000, last="", polling=false, repoll=false, viewerKey=null, locked=false;
var match=location.pathname.match(/^\/p\/([^/]+)\/?$/), projectId=match?decodeURIComponent(match[1]):null;
function count(n){return Number.isInteger(n)&&n>=0?n:0;}
function conflicts(d){return count(d.conflictCount)+" conflicts · "+count(d.awaitingOwner)+" awaiting owner · "+count(d.awaitingAgent)+" awaiting agent";}
function dashboardUrl(id){return "/d/"+String(id).split("/").map(encodeURIComponent).join("/")+"/";}
/* Small helpers, kept in step with dashboard.js by hand (no build step). */
function esc(v){return String(v==null?"":v).replace(/[&<>"'`]/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;","`":"&#96;"}[c];});}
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
function absT(s){var d=parseT(s);return d?d.toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"}):String(s||"");}
function tm(s){return s?'<time data-t="'+esc(s)+'" title="'+esc(absT(s))+'"></time>':"";}
function fillTimes(root){var els=root.querySelectorAll("time[data-t]");for(var i=0;i<els.length;i++){var t=rel(els[i].getAttribute("data-t"));if(els[i].textContent!==t)els[i].textContent=t;}}

function num(n,cls){return n?'<span class="tag '+cls+'">'+esc(n)+'</span>':'<span class="muted">0</span>';}
function row(d){
  var read=d.read==="ok"&&d.logRead==="ok"?'<span class="tag ok">ok</span>'
    :'<span class="tag bad">'+esc(d.read!=="ok"?"status "+d.read:"reply log unreadable")+'</span>';
  return '<tr><td><a href="/d/'+esc(String(d.id).split('/').map(encodeURIComponent).join('/'))+'/">'+esc(d.title)+'</a>'+(d.discussion?' <span class="tag">Interview</span>':'')+'<div class="sub">'+esc(d.id)+'</div>'+(d.agentRole?'<div class="sub">Role: '+esc(d.agentRole)+'</div>':'')+(d.goal?'<div class="sub goal">'+esc(d.goal)+'</div>':'')+'<div class="sub">'+esc(d.permission==='write'?'Write access':'Read-only')+'</div></td>'+
    '<td>'+(d.updated?tm(d.updated):'<span class="muted">never</span>')+(d.stale?' <span class="tag warn">stale</span>':"")+'</td>'+
    '<td><a href="'+esc(dashboardUrl(d.id))+'#q">'+num(d.openCards,"warn")+'</a>'+(d.optionalCards?'<div class="sub">'+esc(d.optionalCards)+' optional</div>':"")+'</td><td>'+num(d.irreversibleOpen,"bad")+'</td>'+
    '<td>'+(d.blocked?'<span class="tag bad">blocked</span>':'<span class="muted">no</span>')+'</td>'+
    '<td><a href="'+esc(dashboardUrl(d.id))+'#q">'+esc(conflicts(d))+'</a></td><td>'+num(d.unacked,"warn")+'</td><td>'+read+'</td></tr>';
}
function view(data){
  var ds=Array.isArray(data.dashboards)?data.dashboards:[], ps=Array.isArray(data.projects)?data.projects:[], archives=Array.isArray(data.archives)?data.archives:[], h="";
  var current=ps.filter(function(p){return p.id===projectId;})[0], title=projectId?(current&&current.title||projectId):"Projects";
  document.getElementById("h-title").textContent=title;document.title=title;
  document.getElementById("breadcrumb").innerHTML=projectId?'<a href="/">All projects</a> / '+esc(title):"";
  var viewer=data.viewer||{};
  document.getElementById("viewer").textContent="Viewer: "+(viewer.user===null?"Local user":viewer.user||"Unknown user")+(current?" · Project owner: "+(current.owningUser||"Local user"):"");
  if(!projectId&&ps.length)h+='<div class="projects">'+ps.map(function(p){return '<article class="project"><h2><a href="/p/'+esc(encodeURIComponent(p.id))+'/">'+esc(p.title||p.id)+'</a></h2><div class="muted">Owner: '+esc(p.owningUser||"Local user")+'</div><p>'+count(p.dashboardCount)+' active dashboards · Needs you: '+count(p.openCards)+(p.archiveCount?' · '+count(p.archiveCount)+' archived':'')+'</p><p class="warn">'+esc(conflicts(p))+'</p></article>';}).join("")+'</div>';
  var po=projectId?ds.filter(function(d){return d.id===projectId+"/product-owner"||typeof d.agentRole==="string"&&/^product[ -]owner$/i.test(d.agentRole.trim());}):[];
  if(po.length)h+='<div class="po-link"><b>Product Owner:</b> '+po.map(function(d){return '<a href="'+esc(dashboardUrl(d.id))+'">'+esc(d.title)+'</a>';}).join(" · ")+'</div>';

  if(!ds.length) h+='<div class="empty">No active dashboards available to this viewer. Agents add one with <code>agent-dashboard register</code>.</div>';
  else h+='<div class="tblwrap"><table class="ov"><thead><tr><th>Dashboard</th><th>Updated</th><th>Needs you</th><th>Irreversible</th><th>Blocked</th><th>Owner rulings</th><th>Unacked</th><th>Read</th></tr></thead><tbody>'+
    ds.map(row).join("")+'</tbody></table></div>';
  // Project information renders between the table and the archives, into its
  // own element so its composer never loses a draft when the table changes.
  var main=h; h="";
  h+='<details id="archives"'+(location.hash==='#archives'?' open':'')+'><summary>Archived interviews ('+archives.length+')</summary>';
  h+=archives.length?'<ul class="l">'+archives.map(function(d){var a=d.archive;return '<li><a href="'+esc(dashboardUrl(d.id))+'">'+esc(d.title)+'</a> <span class="tag">'+esc(a.outcome)+'</span><div class="sub">'+tm(a.at)+' · '+count((a.unresolved||[]).length)+' unresolved · '+count((a.pending||[]).length)+' replies pending at archive</div></li>';}).join('')+'</ul>':'<p class="empty">No archived interviews.</p>';
  h+='</details>';
  if(data.hidden) h+='<p class="muted">'+esc(data.hidden)+' registered dashboard(s) hidden: their folder is gone. <code>agent-dashboard list</code> shows them.</p>';
  if(data.problems&&data.problems.length) h+='<ul class="l">'+data.problems.map(function(p){return '<li class="warn">'+esc(p)+'</li>';}).join("")+'</ul>';
  return {main:main, tail:h};
}
function renderProjectInfo(info){
  var el=document.getElementById("project-info");
  // Absent key: no reserved dashboard, or the viewer may not read it. No hint either way.
  var show=!locked&&!!projectId&&info&&typeof info==="object";
  el.hidden=!show;
  if(!window.ProjectInfo) return;
  // A renderer error must not reach poll's catch, which would report the server as down.
  try{
    window.ProjectInfo.render(el,show?info:null,show?{agentState:true, canAsk:info.permission==="write",
      requestsHref:dashboardUrl(info.dashboardId), onStored:poll}:{});
  }catch(e){console.error(e);}
}
function setSrv(up){
  var s=document.getElementById("srv"), t=up?"server live":"not answering, retrying";
  if(s.textContent!==t) s.textContent=t;
  s.className="srv "+(up?"server live":"down");
}
function poll(){
  // One request at a time, so a slow answer can't overwrite a newer one.
  // A poll asked for while one is in flight (after storing a request) runs
  // when it finishes, so the new count is never answered by a stale request.
  if(polling){repoll=true; return;} polling=true;
  // A hung request would keep polling=true forever; abort it after 15 s so the
  // catch path below clears polling and marks the server down.
  var opts={cache:"no-store"}, timer=null;
  if(window.AbortController){var ac=new AbortController(); opts.signal=ac.signal; timer=setTimeout(function(){ac.abort();},15000);}
  fetch("/api/dashboards"+(projectId?"?project="+encodeURIComponent(projectId):""),opts).then(function(r){
    if(r.status===401||r.status===403||r.status===404)return {denied:true};
    if(!r.ok) throw new Error("HTTP "+r.status); return r.json();
  }).then(function(data){
    if(timer){clearTimeout(timer); timer=null;}
    polling=false; setSrv(true);
    var el=document.getElementById("rows"), key=JSON.stringify(data.viewer&&data.viewer.user);
    if(data.denied||viewerKey!==null&&key!==viewerKey){locked=true;last="";el.innerHTML='<p class="access-note">Access or viewer identity changed. <a href="">Reload to check access</a>.</p>';document.getElementById("rows-tail").innerHTML="";renderProjectInfo(null);document.getElementById("viewer").textContent="Access disabled";document.getElementById("h-title").textContent="Projects";document.getElementById("breadcrumb").innerHTML="";document.title="Projects";return;}
    if(locked)return;viewerKey=key;
    var v=view(data), tail=document.getElementById("rows-tail");
    if(v.main+"\u0000"+v.tail!==last){last=v.main+"\u0000"+v.tail; el.innerHTML=v.main; tail.innerHTML=v.tail;}
    renderProjectInfo(data.projectInfo);
    fillTimes(el); fillTimes(tail);
  }).catch(function(){
    if(timer){clearTimeout(timer); timer=null;}
    polling=false; setSrv(false);
  }).then(function(){if(repoll){repoll=false; poll();}});
}
poll();
window.addEventListener("pageshow",poll);
window.addEventListener("focus",poll);
setInterval(poll,POLL_MS);
setInterval(function(){fillTimes(document);},TICK_MS);
})();
