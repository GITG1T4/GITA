(() => {
 'use strict';
 const tg=window.Telegram?.WebApp,auth=tg?.initData||'',headers=auth?{'X-Telegram-Init-Data':auth}:{},$=id=>document.getElementById(id);
 tg?.ready();tg?.expand();
 const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Jakarta',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
 const params=new URLSearchParams(location.search);$('start').value=params.get('start_date')||today.slice(0,8)+'01';$('end').value=params.get('end_date')||today;
 const form=$('manualForm');form.work_date.value=today;form.work_date.max=today;let requestId=crypto.randomUUID(),busy=false;
 let technicians=[];
 const search=$('technicianSearch'),options=$('technicianOptions');
 search.addEventListener('input',()=>{
  const selected=technicians.find(t=>search.value===t.name+' · '+t.nik);
  form.technician_id.value=selected?selected.id:'';
  search.setCustomValidity(selected?'':'Pilih teknisi dari hasil pencarian nama atau NIK.');
 });
 async function api(url,body){const response=await fetch(url,{method:body?'POST':'GET',headers:{...headers,...(body?{'Content-Type':'application/json'}:{})},body:body?JSON.stringify(body):undefined});const data=await response.json();if(!response.ok)throw new Error(data.error||'Gagal membaca data');return data;}
 async function load(){
  try{
   const query=new URLSearchParams({start_date:$('start').value,end_date:$('end').value});if(params.get('technician_nik'))query.set('technician_nik',params.get('technician_nik'));
   const data=await api('/api/pekerjaan-manual?'+query);const canWrite=['HSA','KORLAP'].includes(data.role);
   form.hidden=!canWrite;if(!canWrite)$('message').textContent='Untuk input/pengesahan HSA atau Korlap, buka /pekerjaanmanual di chat pribadi bot.';
   if(canWrite){technicians=data.technicians;options.replaceChildren();for(const tech of technicians){const option=document.createElement('option');option.value=tech.name+' · '+tech.nik;options.append(option);}}
   $('jobs').replaceChildren();for(const job of data.rows){const tr=document.createElement('tr');for(const value of [String(job.work_date).slice(0,10),job.technician_name,job.kind+' · '+job.reference,job.description,job.voided_at?'Dibatalkan':job.already_ps?'Sudah PS otomatis · manual tidak ditambah':'1 poin']){const td=document.createElement('td');td.textContent=value;tr.append(td);}const td=document.createElement('td');if(canWrite&&!job.voided_at){const b=document.createElement('button');b.textContent='Batalkan';b.onclick=async()=>{const reason=await SADialog.prompt('Alasan pembatalan (riwayat tetap tersimpan)');if(!reason)return;b.disabled=true;try{await api('/api/pekerjaan-manual/'+job.id+'/batalkan',{reason});await load();}catch(e){$('message').textContent=e.message;b.disabled=false;}};td.append(b);}tr.append(td);$('jobs').append(tr);}
  }catch(e){$('message').textContent=e.message;}
 }
 form.addEventListener('submit',async event=>{event.preventDefault();if(busy)return;if(!form.technician_id.value){search.setCustomValidity('Pilih teknisi dari hasil pencarian nama atau NIK.');search.reportValidity();return;}busy=true;const button=form.querySelector('button[type=submit]');button.disabled=true;try{const values=Object.fromEntries(new FormData(form));await api('/api/pekerjaan-manual',{...values,request_id:requestId});requestId=crypto.randomUUID();form.kind.value='';form.reference.value='';form.description.value='';form.querySelector('input[type=checkbox]').checked=false;$('message').textContent='Pekerjaan disahkan: 1 poin produktivitas. Buka kembali produktivitas untuk melihat ranking terbaru.';await load();}catch(e){$('message').textContent=e.message;}finally{busy=false;button.disabled=false;}});
 $('show').onclick=load;load();
})();
