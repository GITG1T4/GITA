(() => {
  const signed=window.Telegram?.WebApp?.initData || '';
  const status=document.getElementById('mappingStatus'),form=document.getElementById('mappingProposal');
  const button=document.getElementById('createMapping'),dialog=document.getElementById('mappingDecision');
  let hasNext=false,listGeneration=0;
  let master=null,revision='',page=1,selected=null,busy=false,proposalId=crypto.randomUUID(),decisionId=crypto.randomUUID(),readController=null,masterController=null,masterGeneration=0;
  const say=text=>status.textContent=text;
  const dateLabel=value=>value?new Date(value).toLocaleString('id-ID',{timeZone:'Asia/Jakarta'})+' WIB':'—';
  const fieldLabel=value=>({sto:'STO',job_id_real:'Real Job'}[value]||value);
  const statusLabel=value=>({OPEN:'Menunggu review',APPLIED:'Diterapkan',REJECTED:'Ditolak'}[value]||value);
  const uuid=()=>crypto.randomUUID();
  const technicianSearch=document.getElementById('mappingTechnicianSearch'),technicianResults=document.getElementById('mappingTechnicianResults');
  let searchTimer,searchController=null,searchGeneration=0;
  async function api(url,body,signal) {
    const response=await fetch(url,{method:body?'POST':'GET',headers:{'X-Telegram-Init-Data':signed,...(body?{'Content-Type':'application/json'}:{})},body:body?JSON.stringify(body):undefined,cache:'no-store',signal});
    const data=await response.json();if(!response.ok||!data.ok)throw new Error(data.error||'Permintaan gagal.');return data;
  }
  function controls(value) {busy=value;document.querySelectorAll('button').forEach(b=>b.disabled=value);button.disabled=value||!master||!signed;document.getElementById('mappingPrevious').disabled=value||page<=1;document.getElementById('mappingNext').disabled=value||!hasNext;}
  async function list() {
    if(!signed)return;
    const generation=++listGeneration;if(readController)readController.abort();readController=new AbortController();
    try {
      const data=await api('/api/mapping-review?page='+page,null,readController.signal),body=document.getElementById('mappingCases');if(generation!==listGeneration)return;hasNext=data.has_next;body.replaceChildren();
      document.getElementById('mappingIdentity').textContent='Identitas terverifikasi · '+data.role;
      document.getElementById('mappingPage').textContent='Halaman '+data.page;
      document.getElementById('mappingPrevious').disabled=page<=1;document.getElementById('mappingNext').disabled=!data.has_next;
      if(!data.rows.length){const tr=body.insertRow();const td=tr.insertCell();td.colSpan=5;td.textContent='Tidak ada usulan dalam cakupan Anda.';}
      data.rows.forEach(row=>{
        const tr=body.insertRow();[`${row.full_name} · ${row.service_area} / ${row.sto}`,`${fieldLabel(row.field_name)}: ${row.old_value||'Belum mapping'} → ${row.proposed_value}`,statusLabel(row.status),row.pic].forEach(value=>tr.insertCell().textContent=value);
        const cell=tr.insertCell(),open=document.createElement('button');open.className='ghost-btn';open.type='button';open.textContent=row.status==='OPEN'?'Periksa':'Lihat';open.onclick=()=>{
          selected=row;decisionId=uuid();document.getElementById('mappingDecisionForm').reset();
          document.getElementById('mappingDecisionSummary').textContent=`${row.full_name}\n${fieldLabel(row.field_name)}: ${row.old_value||'Belum mapping'} → ${row.proposed_value}\nAlasan: ${row.reason}\nSumber: ${row.evidence}\nStatus: ${statusLabel(row.status)}\nDiusulkan: ${dateLabel(row.created_at)}\nDiputuskan: ${dateLabel(row.decided_at)}\nPemeriksa: ${row.decided_by||'—'}\nKeterangan: ${row.decision_reason||'—'}`;
          dialog.querySelectorAll('[data-decision]').forEach(b=>b.hidden=row.status!=='OPEN');dialog.showModal();
        };cell.append(open);
      });
    }catch(error){if(error.name!=='AbortError')say(error.message);}
  }
  async function load() {
    if(busy||!signed)return;controls(true);master=null;const generation=++masterGeneration;masterController=new AbortController();
    try {
      const id=Number(form.elements.technician_id.value);if(!Number.isSafeInteger(id)||id<=0)throw new Error('ID teknisi tidak valid.');
      const data=await api('/api/mapping-review/master/'+id,null,masterController.signal);if(generation!==masterGeneration)return;master=data.master;revision=data.revision;proposalId=uuid();
      technicianSearch.value=master.full_name;technicianResults.replaceChildren();
      document.getElementById('mappingMaster').textContent=`${master.full_name}\n${master.service_area} · STO ${master.sto||'Belum mapping'}\nReal Job: ${master.job_id_real||'Belum mapping'}`;say('Master terbaca. Periksa sumber sebelum mengirim usulan.');
    }catch(error){if(error.name!=='AbortError')say(error.message);}finally{controls(false);}
  }
  technicianSearch.addEventListener('input',()=>{
    master=null;button.disabled=true;form.elements.technician_id.value='';masterGeneration++;if(masterController)masterController.abort();
    clearTimeout(searchTimer);if(searchController)searchController.abort();const generation=++searchGeneration;technicianResults.replaceChildren();
    searchTimer=setTimeout(async()=>{
      const query=technicianSearch.value.trim();if(query.length<2||!signed)return;searchController=new AbortController();
      try {
        const data=await api('/api/mapping-review/technicians?q='+encodeURIComponent(query),null,searchController.signal);if(generation!==searchGeneration)return;
        technicianResults.replaceChildren();
        if(!data.rows.length){technicianResults.textContent='Tidak ada teknisi dalam cakupan Anda.';return;}
        data.rows.forEach(row=>{const choose=document.createElement('button');choose.type='button';choose.className='ghost-btn';choose.textContent=row.full_name+' · '+(row.sto||'Belum mapping');choose.onclick=()=>{form.elements.technician_id.value=row.id;load();};technicianResults.append(choose);});
      }catch(error){if(error.name!=='AbortError')say(error.message);}
    },250);
  });
  form.addEventListener('input',event=>{proposalId=uuid();if(event.target.name==='technician_id'){masterGeneration++;if(masterController)masterController.abort();master=null;button.disabled=true;}});
  form.addEventListener('submit',async event=>{
    event.preventDefault();if(busy||!master)return;controls(true);
    const payload={...Object.fromEntries(new FormData(form)),technician_id:master.id,revision,request_id:proposalId};
    try{await api('/api/mapping-review',payload);say('Usulan tercatat. Master belum diubah.');proposalId=uuid();await list();}catch(error){say(error.message);}finally{controls(false);}
  });
  document.getElementById('mappingDecisionForm').addEventListener('input',()=>decisionId=uuid());
  document.getElementById('mappingDecisionForm').addEventListener('submit',async event=>{
    event.preventDefault();if(busy||!selected||!event.submitter?.dataset.decision)return;controls(true);
    try {
      const result=await api('/api/mapping-review/'+selected.id+'/decision',{decision:event.submitter.dataset.decision,reason:event.currentTarget.elements.reason.value,revision:selected.master_revision,request_id:decisionId});
      dialog.close();master=null;button.disabled=true;say(result.status==='APPLIED'?'Mapping diterapkan dan audit tercatat.':'Usulan ditolak; master tidak berubah.');await list();
    }catch(error){say(error.message);}finally{controls(false);}
  });
  document.getElementById('loadMappingMaster').onclick=load;document.getElementById('closeMappingDecision').onclick=()=>dialog.close();
  document.getElementById('reloadMapping').onclick=list;document.getElementById('mappingPrevious').onclick=()=>{if(!busy&&page>1){page--;list();}};document.getElementById('mappingNext').onclick=()=>{if(!busy&&hasNext){page++;list();}};
  document.addEventListener('visibilitychange',()=>{if(document.hidden&&readController)readController.abort();});
  const preferred=Number(new URL(location.href).searchParams.get('technician_id'));if(Number.isSafeInteger(preferred)&&preferred>0)form.elements.technician_id.value=preferred;
  if(!signed){document.getElementById('mappingIdentity').textContent='Buka /validasimapping di chat pribadi bot untuk akses HSA/Korlap yang terverifikasi.';document.querySelectorAll('button').forEach(b=>b.disabled=true);return;}
  window.Telegram.WebApp.ready();list();if(preferred>0)load();
})();
