function rankEvaluationRows(rows, filters={}) {
 const query=String(filters.search||'').trim().toLocaleLowerCase('id-ID');
 const visible=rows.filter(r=>(!filters.sa||r.sa===filters.sa)&&(!filters.sto||r.sto===filters.sto)&&
   (String(r.name)+' '+String(r.nik)).toLocaleLowerCase('id-ID').includes(query)).map(r=>({...r}));
 const punctuality=r=>r.punctuality_score==null?-1:Number(r.punctuality_score);
 visible.sort((a,b)=>Number(b.final)-Number(a.final)||Number(b.attainment)-Number(a.attainment)||punctuality(b)-punctuality(a)||String(a.name).localeCompare(String(b.name),'id-ID'));
 let previous=null,rank=0;
 visible.forEach((row,index)=>{const key=JSON.stringify([Number(row.final),Number(row.attainment),punctuality(row)]);if(key!==previous)rank=index+1;row.rank=rank;previous=key;});
 return visible;
}
function filterActivityRows(rows,status=''){
 return rows.filter(row=>{const a=row.activity_summary||{};return !status||(status==='no_required'?!(a.required>0):Number(a[status]||0)>0);});
}
function rankActivityRows(rows){
 const sorted=rows.map(r=>({...r})).sort((a,b)=>Number((b.activity_summary||{}).required>0)-Number((a.activity_summary||{}).required>0)||Number(b.activity_summary?.present||0)-Number(a.activity_summary?.present||0)||String(a.name).localeCompare(String(b.name),'id-ID'));
 let previous=null,rank=0,index=0;
 for(const row of sorted){const stats=row.activity_summary||{};if(!stats.required){row.activity_rank=null;continue;}index++;if(stats.present!==previous)rank=index;row.activity_rank=rank;previous=stats.present;}
 return sorted;
}
if(typeof module!=='undefined'&&module.exports&&typeof document==='undefined'){module.exports={rankEvaluationRows,rankActivityRows,filterActivityRows};}else
(()=>{'use strict';
const $=id=>document.getElementById(id),tg=window.Telegram?.WebApp,auth=tg?.initData||'',headers=auth?{'X-Telegram-Init-Data':auth}:{};
let data=null,selected=null,editing=null;
const text=(tag,value,cls)=>{const el=document.createElement(tag);el.textContent=value;if(cls)el.className=cls;return el;};
const number=v=>v==null?'N/A':Number(v).toLocaleString('id-ID',{maximumFractionDigits:2});
const button=(label,fn)=>{const b=text('button',label);b.type='button';b.onclick=fn;return b;};
async function api(path,options={}){const res=await fetch(path,{...options,headers:{...headers,...options.headers}});const body=await res.json();if(!res.ok)throw Error(body.error||'Permintaan gagal');return body;}
const monthNow=()=>{const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Jakarta',year:'numeric',month:'2-digit'}).formatToParts(new Date());return parts.find(p=>p.type==='year').value+'-'+parts.find(p=>p.type==='month').value;};
$('month').value=monthNow();
function writable(){return ['HSA','KORLAP'].includes(data?.role);}
async function load(){try{$('status').textContent='Memuat data…';data=await api('/api/ranking-teknisi?month='+encodeURIComponent($('month').value));$('note').textContent=data.note+' Target periode: '+number(data.target)+' PS.';$('status').textContent=data.rows.length+' teknisi · Hak akses '+data.role;$('counselingLink').hidden=!['HSA','KORLAP'].includes(data.review_role||data.role);
 for(const [id,key] of [['sa','sa'],['sto','sto']]){const el=$(id),value=el.value;el.replaceChildren(new Option('Semua '+id.toUpperCase(),''));[...new Set(data.rows.map(r=>r[key]))].sort().forEach(v=>el.add(new Option(v,v)));el.value=[...el.options].some(o=>o.value===value)?value:'';}render();
 }catch(e){$('status').textContent=e.message;$('rows').replaceChildren();$('activityRows').replaceChildren();}}
function render(){if($('counselingLink'))$('counselingLink').href='/konseling?'+new URLSearchParams({month:data.month,sa:$('sa').value,sto:$('sto').value});const visible=rankEvaluationRows(data.rows,{sa:$('sa').value,sto:$('sto').value,search:$('search').value});$('status').textContent=visible.length+' dari '+data.rows.length+' teknisi · Hak akses '+data.role;$('rows').replaceChildren();for(const row of visible){
 const tr=document.createElement('tr');tr.append(text('td',row.rank??'—'));const name=text('td',row.name);name.append(text('small','NIK '+row.nik));tr.append(name,text('td',row.sa+' / '+row.sto),text('td',number(row.ps)+' / '+number(row.target)));
 for(const key of ['attendance_score','punctuality_score','activity_score','base','korlap','hsa','final']){const td=document.createElement('td');td.append(button(number(row[key]),()=>show(row)));tr.append(td);}const td=document.createElement('td');td.append(text('span',row.category,'badge '+(row.final>=80?'good':row.final>=60?'warn':'bad')));td.append(text('small',row.incomplete?'Sementara · Data belum lengkap':row.provisional?'Sementara':'Data lengkap'));tr.append(td);$('rows').append(tr);}
 renderActivities(visible);}
function renderActivities(visible){
 $('activityRows').replaceChildren();$('activityPeriod').textContent='Periode '+data.start+' s.d. '+data.end+' · mengikuti filter di atas';
 const filtered=filterActivityRows(visible,$('activityFilter').value);$('activityCount').textContent=filtered.length+' dari '+visible.length+' teknisi';
 for(const row of rankActivityRows(filtered)){const a=row.activity_summary||{},tr=document.createElement('tr');tr.append(text('td',row.activity_rank??'—'));const name=text('td',row.name+' · '+row.sto);name.append(text('small','NIK '+row.nik+' · '+row.sa));tr.append(name);
 for(const key of ['present','absent','urgent'])tr.append(text('td',(a[key]||0)+'×'));
 const td=document.createElement('td');td.append(button('Lihat',()=>showActivity(row)));if(a.pending)td.append(text('small','⏳ '+a.pending+' alasan'));tr.append(td);$('activityRows').append(tr);}
 if(!filtered.length){const tr=document.createElement('tr'),td=text('td','Tidak ada teknisi sesuai filter kegiatan.');td.colSpan=6;tr.append(td);$('activityRows').append(tr);}
}
function showActivity(row){
 $('activityTitle').textContent='Kegiatan · '+row.name;$('activityDays').replaceChildren();$('activityError').textContent='';
 const a=row.activity_summary||{};$('activityDays').append(text('p','Terjadwal '+(a.required||0)+' · Hadir '+(a.present||0)+' (Briefing '+(a.briefing||0)+', DOW '+(a.dow||0)+', LMB '+(a.lmb||0)+') · Tidak hadir '+(a.absent||0)+' · Izin urgent '+(a.urgent||0)+' · Menunggu verifikasi '+(a.pending||0)+' · Belum ditutup '+(a.waiting||0)));$('activityDays').append(text('p','Evidence valid '+(a.evidence_valid||0)+' · Terlambat '+(a.evidence_late||0)+' · Belum evidence '+(a.evidence_missing||0)));
 const allowed=['HSA','KORLAP'].includes(data.review_role||data.role),labels={HADIR:'Hadir',TIDAK_HADIR:'Tidak hadir tanpa pengecualian',IZIN_WO_URGENT:'Izin WO urgent disetujui',MENUNGGU_VERIFIKASI:'Menunggu verifikasi',MENUNGGU_BATAS:'Kegiatan belum ditutup'};
 for(const day of row.activity_summary?.days||[]){const item=text('div','', 'item');item.append(text('strong',day.date+' · '+day.activity+' · '+(labels[day.status]||day.status)),text('p','Keterangan teknisi: '+(day.note||'Tidak ada keterangan')));
 item.append(text('small','Evidence: '+(day.evidence_valid?(day.evidence_late?'Valid · terlambat':'Valid'):'Belum valid / belum diunggah')));
 if(day.reviewed_by)item.append(text('p','Verifikasi: '+day.reviewed_by+' · '+(day.review_note||'')+(day.wo_reference?' · WO '+day.wo_reference:'')));
 if(day.stale)item.append(text('p','Keterangan teknisi berubah. Keputusan lama tidak berlaku sampai diverifikasi ulang.','error'));
 if(day.can_review&&allowed){const wo=document.createElement('input');wo.placeholder='WONUM / canonical order urgent';wo.value=day.wo_reference||'';wo.setAttribute('aria-label','Nomor WO '+day.date);wo.maxLength=180;
 const note=document.createElement('textarea');note.placeholder='Catatan keputusan HSA/Korlap (wajib)';note.value=day.stale?'':day.review_note||'';note.setAttribute('aria-label','Catatan verifikasi '+day.date);note.maxLength=2000;item.append(wo,note);
 const actions=text('div','','actions');
 for(const [label,decision] of [['Setujui izin WO urgent','APPROVED_URGENT'],['Tidak disetujui','REJECTED'],['Tinjau ulang','PENDING']]){const b=button(label,async()=>{const buttons=[...actions.querySelectorAll('button')];buttons.forEach(x=>x.disabled=true);try{await api('/api/ranking-teknisi/verifikasi-kegiatan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({technician_id:row.id,date:day.date,source_hash:day.source_hash,revision:day.revision,decision,wo_reference:wo.value,review_note:note.value})});await load();const updated=data.rows.find(r=>r.id===row.id);if(updated)showActivity(updated);}catch(e){$('activityError').textContent=e.message;}finally{buttons.forEach(x=>x.disabled=false);}});actions.append(b);}item.append(actions);}
 else if(day.can_review)item.append(text('small','Verifikasi oleh HSA/Korlap melalui /penilaian atau akun pengelola utama web.'));
 $('activityDays').append(item);}
 if(!row.activity_summary?.days?.length)$('activityDays').append(text('p','Tidak ada kewajiban kegiatan pada periode/filter ini.'));
 if(!$('activityDetail').open)$('activityDetail').showModal();
}
$('closeActivity').onclick=()=>$('activityDetail').close();
$('activityFilter').onchange=()=>data&&render();$('resetActivityFilter').onclick=()=>{$('activityFilter').value='';if(data)render();};
function show(row){selected=row;$('detailTitle').textContent=row.name;$('breakdown').textContent='PS '+row.ps+' / '+row.target+' · Capaian '+number(row.attainment)+'%\nHari wajib masuk '+row.scheduled+' · Terverifikasi '+row.verified+' · Hadir '+row.present+' · Tidak hadir terverifikasi '+(row.absent_confirmed||0)+' · Belum terverifikasi '+(row.attendance_unverified||0)+'\nWaktu absen tersedia '+row.timestamps+' hari · Terlambat '+row.late+' hari\nHadir kegiatan '+row.activities+'/'+row.activity_required+' · Nilai evidence '+row.evidence_value+'/'+row.evidence_required+'\nSkor otomatis '+number(row.base)+' + Korlap '+number(row.korlap)+' + HSA '+number(row.hsa)+' = '+number(row.final)+(row.incomplete?'\nSkor dinormalisasi dari komponen yang tersedia; ranking sementara sesuai filter.':'');$('add').hidden=!writable();$('entries').replaceChildren();
 for(const entry of row.adjustments){const item=text('div','', 'item'+(entry.voided?' muted':''));item.append(text('strong',entry.role+' '+number(entry.points)+' · '+entry.indicator+(entry.voided?' · DIBATALKAN':'')),text('p',entry.event_date+' · Penilai '+entry.actor+'\n'+entry.note));if(entry.evidence_url){const a=text('a','Lihat evidence');a.href=entry.evidence_url;a.target='_blank';a.rel='noopener noreferrer';item.append(a);}if(!entry.voided&&writable()&&(entry.actor===data.actor||data.role==='HSA')){item.append(button('Ubah',()=>edit(entry)),button('Batalkan',()=>voidEntry(entry)));}$('entries').append(item);}
 $('audit').replaceChildren();for(const entry of row.audit)$('audit').append(text('p',entry.created_at+' · '+entry.actor+' · '+entry.action+' · '+entry.reason));if(!$('detail').open)$('detail').showModal();}
function edit(entry=null){editing=entry;$('form').reset();$('formError').textContent='';$('editorTitle').textContent=entry?'Ubah penilaian '+entry.role:'Tambah penilaian '+data.role;$('event').value=entry?.event_date||data.end;$('event').min=data.start;$('event').max=data.end;$('indicator').value=entry?.indicator||'';$('points').value=entry?.points||'';$('reason').value=entry?.note||'';$('url').value=entry?.evidence_url||'';$('changeLabel').hidden=!entry;$('change').required=!!entry;$('editor').showModal();}
async function voidEntry(entry){const reason=await SADialog.prompt('Alasan pembatalan (wajib)');if(!reason)return;try{await api('/api/ranking-teknisi/penilaian',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'void',id:entry.id,revision:entry.revision,technician_id:selected.id,month:data.month,change_reason:reason})});await refreshSelected();}catch(e){SADialog.alert(e.message,'error');}}
async function refreshSelected(){const id=selected.id;await load();const updated=data.rows.find(r=>r.id===id);if(updated)show(updated);}
$('form').onsubmit=async event=>{event.preventDefault();$('save').disabled=true;try{await api('/api/ranking-teknisi/penilaian',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'save',technician_id:selected.id,month:data.month,id:editing?.id,revision:editing?.revision,event_date:$('event').value,indicator:$('indicator').value,points:$('points').value,note:$('reason').value,evidence_url:$('url').value,confirm_unique:$('confirm').checked,change_reason:$('change').value})});$('editor').close();await refreshSelected();}catch(e){$('formError').textContent=e.message;}finally{$('save').disabled=false;}};
$('closeDetail').onclick=()=>$('detail').close();$('cancelEdit').onclick=()=>$('editor').close();$('add').onclick=()=>edit();$('reload').onclick=load;for(const id of ['sa','sto','search'])$(id).addEventListener('input',()=>data&&render());
if(tg&&auth){tg.ready();tg.expand();}if(window.EVALUATION_MINIAPP&&!auth){$('status').textContent='Buka halaman ini melalui /penilaian di chat pribadi bot.';}else load();
})();
