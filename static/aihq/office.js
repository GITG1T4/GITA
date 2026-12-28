"use strict";
const $=id=>document.getElementById(id);
const text=(tag,value,cls)=>{const node=document.createElement(tag);node.textContent=value;if(cls)node.className=cls;return node;};
const button=(label,func,cls)=>{const node=text("button",label,cls);node.type="button";node.onclick=func;return node;};
const cols=["QUEUED","ASSIGNED","RUNNING","VERIFYING","WAITING_APPROVAL","BLOCKED","COMPLETED","FAILED","CANCELLED"];
let model,cursor=0,selected="ATLAS",picked=null,source,poll,csrf=null;
let map=new OfficeMap($("floor"),select);
let streamErrors=0;
const gatewayApi=document.querySelector("[data-aihq-api]")?.dataset.aihqApi||"";
function request(path,method="GET",payload){
  if(gatewayApi)return new Promise(resolve=>window.jQuery.ajax({url:gatewayApi+path,method,dataType:"json",
    contentType:payload?"application/json":undefined,data:payload?JSON.stringify(payload):undefined})
    .done(body=>resolve({ok:true,status:200,body})).fail(xhr=>resolve({ok:false,status:xhr.status,body:xhr.responseJSON||{}})));
  const headers=payload?{"Content-Type":"application/json","X-CSRF":csrf}:{};
  return fetch("/api"+path,{method,headers,body:payload?JSON.stringify(payload):undefined}).then(async response=>
    ({ok:response.ok,status:response.status,body:response.headers.get("content-type")?.includes("json")?await response.json():{}}));
}
function select(name){selected=name;map.selected=name;render();}
function notice(message){$("notice").textContent=message;}
function connected(s){$("connection").textContent=s;}
function apply(event){
  if(event.id<=cursor)return;
  const began=performance.now();
  cursor=event.id;
  if(event.kind==="reset"){model.tasks={};model.agents={};model.recent=[];model.incidents={};model.mode="RUNNING";picked=null;map.resetPending=true;}
  if(event.kind==="mode")model.mode=event.mode;
  if(event.kind==="task"){
    const previous=model.tasks[event.task];
    model.tasks[event.task]={...event,inference_stages:previous?.inference_stages||[]};
  }
  if(event.kind==="provider_gateway"&&model.tasks[event.task]){
    const task=model.tasks[event.task];
    task.inference_stages=[...(task.inference_stages||[]),event];
  }
  if(event.kind==="agent")model.agents[event.agent]=event;
  if(event.kind==="incident")model.incidents[event.task]=event;
  model.recent=[...model.recent.slice(-39),event];
  render();
  window.officeMeasures={renderMs:performance.now()-began,deliveryMs:Date.now()-event.ts*1000};
}
function stream(){
  if(gatewayApi){fallback();return;}
  source=new EventSource("/api/stream?after="+cursor);
  source.onopen=()=>{streamErrors=0;connected("Live · SSE");};
  source.onmessage=e=>{try{apply(JSON.parse(e.data));}catch{connected("Data stream gagal");}};
  source.onerror=()=>{connected("Menyambung ulang");if(++streamErrors>=2){source.close();fallback();}};
}
function fallback(){
  if(poll)return;
  connected(gatewayApi?"Live · GITA":"Fallback · polling");
  poll=setInterval(async()=>{if(document.hidden)return;const reply=await request("/events?after="+cursor);if(!reply.ok){connected("Terputus");return;}connected(gatewayApi?"Live · GITA":"Fallback · polling");reply.body.forEach(apply);},gatewayApi?2000:1500);
  if(!gatewayApi)setTimeout(()=>{clearInterval(poll);poll=null;streamErrors=0;stream();},15000);
}
async function send(action,extra={}){
  if(!csrf){notice("Buka akses Commander menggunakan kode lokal.");$("access").open=true;return;}
  try{
    const reply=await request("/command","POST",{action,id:crypto.randomUUID(),...extra});
    const body=reply.body;
    if(!reply.ok){notice(body.error||"Perintah ditolak. Periksa akses Commander.");return;}
    if(body.task)picked=body.task;
    notice(action==="create"?"Tugas diterima dan dicatat.":"Perintah diterapkan.");
    render();
  }catch{notice("Koneksi lokal tidak tersedia.");}
}
async function unlock(code){
  try{
    const reply=await fetch("/api/session",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({code})});
    if(!reply.ok){notice("Kode lokal tidak valid.");return;}
    csrf=(await reply.json()).csrf;
    $("code").value="";$("access").open=false;notice("Akses Commander aktif.");if(!model)await loadState();else render();
  }catch{notice("Autentikasi lokal gagal.");}
}
function render(){
  if(!model)return;
  if(map.resetPending){Object.values(map.agents).forEach(a=>{a.state="IDLE";a.path=[];a.pos=[...a.home];});map.resetPending=false;}
  map.update(model.agents);
  const p=model.profiles[selected],agent=model.agents[selected],task=agent&&model.tasks[agent.task];
  $("agentname").textContent=selected;
  $("agentstate").textContent=agent?.state||"IDLE";
  const crew=Object.entries(model.profiles).map(([name,profile])=>{
    const b=button(name,()=>select(name));b.setAttribute("aria-pressed",String(name===selected));b.title=profile[0];return b;});
  $("crew").replaceChildren(...crew);
  const history=model.recent.filter(e=>e.kind==="agent"&&e.agent===selected);
  const realData=model.provider.data==="GITA_REAL_READ";
  $("envbadge").textContent=realData?"DATA GITA · READ-ONLY · AI INTERNAL":"SYNTHETIC ENVIRONMENT";
  $("datahint").textContent=realData?"Pilih skenario R untuk snapshot PS/RE GITA hari ini; skenario lain tetap sintetis.":"Masukkan tujuan dengan data sintetis.";
  $("profile").replaceChildren(text("h3",p[0]),text("small",model.provider.mode+(realData?" · DATA GITA READ-ONLY":" · DATA SINTETIS")),
    text("p",agent?.activity||"Menunggu tugas"),text("p","Tugas · "+(agent?.task||"—"),"muted"),
    text("p","Tools · "+p[2].join(" · "),"muted"),text("p",realData?"Izin · baca agregat snapshot GITA dan draf lokal":"Izin · baca data sintetis dan draf lokal","muted"),
    text("p","Bukti · "+(task?.evidence?.id||"—")+" / "+(task?.evidence?.verified?"VERIFIED":"—"),"muted"),
    text("p","Approval · "+(task?.review||"—")+" · "+(task?.blocker||"Tanpa blocker tercatat"),"muted"),
    text("p","Aktivitas terbaru · "+history.slice(-3).map(x=>x.state).join(" → "),"muted"),
    text("p","Tugas selesai "+new Set(history.filter(e=>e.state==="COMPLETED").map(e=>e.task)).size+" · gagal "+new Set(history.filter(e=>e.state==="FAILED").map(e=>e.task)).size,"muted"));
  $("provider").textContent=model.provider.name+" · "+model.provider.mode+" · "+model.provider.model;
  $("mode").textContent=model.mode;
  $("create").disabled=model.mode!=="RUNNING";
  const modeFilter=$("history-mode").value;
  const entries=Object.values(model.tasks).reverse().filter(t=>!modeFilter||
    (modeFilter==="real")===(t.mode==="PERSISTENT_LLM"));
  if(picked&&!entries.some(t=>t.task===picked))picked=null;
  $("board").replaceChildren(...cols.map(col=>{
    const node=text("div","","column");node.append(text("h3",col.replaceAll("_"," ")));
    entries.filter(t=>t.state===col||(col==="VERIFYING"&&["EVIDENCE_EXPIRED","REVALIDATION_REQUIRED","REVALIDATING","PLANNING","AWAIT_MODEL_REPORT","MODEL_REPORT_RUNNING"].includes(t.state))).forEach(t=>node.append(button(t.task+" · "+t.agent+" · "+t.priority+" · "+(t.evidence?.id||"—")+" "+(t.blocker||""),()=>{picked=t.task;render();},"task")));
    return node;}));
  const shown=model.tasks[picked]||entries[0];
  $("reviews").replaceChildren();
  if(shown){
    const proof=shown.evidence;
    $("reviews").append(text("p",shown.task+" · "+shown.state+" · "+(shown.blocker||shown.review||"—")));
    const metric=Object.entries(shown.dataset?.metrics||{}).find(([key])=>key===shown.dataset?.scope||key.endsWith("/"+shown.dataset?.scope))?.[1];
    if(proof)$("reviews").append(text("p","Bukti "+proof.id+" · "+(metric?.ps_re==null||!shown.children?.ORION?.output?.calculate_kpi?"PS/RE —":"PS/RE "+metric.ps_re.toFixed(1)+"%")+" · "+(proof.verified&&Date.now()/1000<proof.expires?"Berlaku":"Tidak berlaku"),"muted"));
    if(shown.state==="WAITING_APPROVAL")$("reviews").append(
      button("Setujui draf",()=>send("approve",{task:shown.task,generation:String(shown.generation)})),button("Tolak draf",()=>send("reject",{task:shown.task,generation:String(shown.generation)})));
    if(["QUEUED","ASSIGNED","RUNNING","VERIFYING","WAITING_APPROVAL"].includes(shown.state))
      $("reviews").append(button("Batalkan tugas",()=>send("cancel",{task:shown.task})));
  }
  const artifact=$("artifact");artifact.replaceChildren();
  if(shown){
    const node=text("article","");
    node.append(text("h3","Rencana dan bukti"));
    if(shown.structured)node.append(text("p","Scope "+shown.structured.scope+" · "+shown.structured.business_date+" · "+(shown.structured.source.join(", ")||"Semua sumber")));
    if(shown.lineage)node.append(text("p","Lineage · "+shown.lineage.chain.join(" → ")+" · "+shown.lineage.source_dataset_digest,"muted"));
    if(shown.mode==="PERSISTENT_LLM"){
      const stages=shown.inference_stages||[];
      const requests=stages.filter(stage=>stage.request_attempted||stage.http_status||
        stage.input_tokens!=null||stage.output_tokens!=null).length;
      const validity=shown.report_validity||(shown.report?
        (shown.state==="COMPLETED"?"VALIDATED_FINAL":shown.state==="WAITING_APPROVAL"?"READY_FOR_REVIEW":"PARTIAL/DRAFT"):
        "UNAVAILABLE");
      node.append(text("p","Skenario "+shown.scenario+" · "+shown.mode+" · "+validity+
        " · Request tercatat "+requests+" · Anggaran berbayar Rp0"));
      stages.forEach(stage=>node.append(text("p",stage.stage+" · "+stage.provider+" · "+stage.status+
        " · HTTP "+(stage.http_status??"UNKNOWN")+" · "+(stage.input_tokens??"UNKNOWN")+
        "/"+(stage.output_tokens??"UNKNOWN")+" token","muted")));
      stages.filter(stage=>stage.business_rule).forEach(stage=>node.append(text("p",
        stage.business_rule.rule_id+" · "+stage.business_rule.field_path,"muted")));
      const tools=Object.entries(shown.children||{}).map(([agent,child])=>agent+" "+child.state);
      if(tools.length)node.append(text("p","Operasi deterministik · "+tools.join(" · "),"muted"));
    }
    if(shown.mode!=="PERSISTENT_LLM"&&shown.model_usage?.length)node.append(text("p",shown.model_usage.map(use=>use.stage+" "+use.status+" · "+(use.input_tokens??"—")+"/"+(use.output_tokens??"—")+" token").join(" | "),"muted"));
    if(shown.plan)node.append(text("p",shown.plan.intent+" · "+shown.plan.steps.map(s=>s.agent+" "+(shown.children?.[s.agent]?.state||"QUEUED")).join(" → ")));
    if(shown.mode!=="PERSISTENT_LLM")node.append(text("p","Provider "+shown.provider+" · model calls "+shown.calls+"/"+shown.budget.model_calls+
       " · anggaran berbayar "+(shown.usage?.cost_micros??0)+" · "+Math.floor((shown.ts-shown.created)*10)/10+" detik","muted"));
    if(shown.report){
      node.append(text("h3","Executive report"));
      Object.entries(shown.report).forEach(([head,body])=>node.append(text("h4",head),text("p",body)));
      for(const fmt of gatewayApi?["md"]:["md","json"]){const a=text("a",fmt==="md"?"Unduh Markdown":"Lihat JSON");a.href=gatewayApi?"/virtual-office/report/"+encodeURIComponent(shown.task)+".md":"/api/report/"+encodeURIComponent(shown.task)+"?format="+fmt;node.append(a);}
    }
    artifact.append(node);
  }
  $("conversation").replaceChildren(...model.recent.filter(e=>["message","tool"].includes(e.kind)).slice(-14).reverse()
    .map(e=>text("div",(e.sender||e.agent)+" · "+(e.message_type||e.tool)+" · "+(e.content||e.status||e.decision),"line")));
  const old=Object.entries(model.historical).map(([id,entry])=>text("div",id+" · HISTORICAL / UNRESOLVED / NOT LIVE · "+entry.join(" · "),"line"));
  const fresh=Object.values(model.incidents).map(e=>text("div","SANDBOX · "+e.task+" · "+e.severity+" · "+e.service+" · "+e.detail+" · "+e.status+" · "+e.owner+" · "+e.evidence+" · "+e.next_action,"line"));
  $("incident-list").replaceChildren(...old,...fresh);
  $("timeline").replaceChildren(...model.recent.slice(-10).reverse().map(e=>text("div",
    new Date(e.ts*1000).toLocaleTimeString("id-ID",{timeZone:"Asia/Jakarta"})+" · "+e.kind+" · "+(e.agent||e.task||"")+" · "+(e.state||e.mode||""),"line")));
}
async function loadState(){
  const reply=await request("/state");
  if(reply.status===403||reply.status===401){connected("Akses diperlukan");if($("access"))$("access").open=true;return;}
  if(!reply.ok)throw Error();
  model=reply.body;cursor=model.cursor;csrf=model.csrf;
  $("scenario").replaceChildren();
  for(const [k,v] of Object.entries(model.scenarios)){const opt=text("option",k+" · "+v);opt.value=k;$("scenario").append(opt);}
  render();stream();
}
async function start(){
  try{
    const fragment=new URLSearchParams(location.hash.slice(1)).get("unlock");
    picked=new URLSearchParams(location.hash.slice(1)).get("task")||null;
    if(fragment&&!gatewayApi){history.replaceState(null,"",location.pathname);await unlock(fragment);}
    else await loadState();
  }catch{connected("Gagal memuat");}
}
if(window.GitaAppearance){
  if($("theme"))$("theme").onclick=()=>window.GitaAppearance.open();
  document.body.classList.toggle("light",document.documentElement.dataset.theme==="light");
}else{
  if($("theme"))$("theme").onclick=()=>{document.body.classList.toggle("light");try{localStorage.setItem("office-theme",document.body.classList.contains("light")?"light":"dark");}catch(_){}};
  try{if(localStorage.getItem("office-theme")==="light")document.body.classList.add("light");}catch(_){}
}
$("history-mode").onchange=render;
$("create").onclick=()=>send("create",{scenario:$("scenario").value,objective:$("objective").value.trim()});
document.querySelectorAll("[data-cmd]").forEach(b=>b.onclick=()=>send(b.dataset.cmd));
if($("reset"))$("reset").onclick=()=>{if(confirm("Reset tampilan dan daftar aktif sandbox? Riwayat tetap di ledger."))send("reset",{confirmation:"RESET"});};
if($("unlock"))$("unlock").onsubmit=e=>{e.preventDefault();unlock($("code").value);};
start();









