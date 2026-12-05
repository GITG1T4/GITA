(() => {
  function initialize(){
    for(const id of ['assignDialog','popupAssignDialog']){
      const dialog=document.getElementById(id);if(!dialog||dialog.dataset.releaseReady)continue;dialog.dataset.releaseReady='1';
      const host=document.createElement('div');host.className='release-assignment-widget';host.hidden=true;
      const mount=dialog.querySelector('.assign-body')||dialog;mount.append(host);
      let generation=0,busy=false;
      function element(tag,text){const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el;}
      function reset(){host.hidden=true;host.replaceChildren();}
      function render(workId,data){
        if(!dialog.open||busy)return;reset();
        const assignment=data.assignment||{};if(!assignment.id)return;
        host.hidden=false;
        if(!data.can_release){host.append(element('p','Assignment pada WO selesai/PS atau dibatalkan tidak dapat dilepas.'));return;}
        const details=element('details'),summary=element('summary','Lepas assignment');summary.className='ghost-btn';details.append(summary);
        const form=element('form');form.className='assign-form';form.method='post';form.action=`/api/bima-kpro-report/${workId}/release`;
        for(const [name,value] of Object.entries({assignment_id:assignment.id,csrf_token:data.release_csrf,confirm_release:'1'})){const input=element('input');input.type='hidden';input.name=name;input.value=value;form.append(input);}
        form.append(element('p','Teknisi utama dan pendamping akan dilepas. Riwayat serta status BIMA/KPRO tetap disimpan.'));
        const label=element('label');label.append(element('span','Alasan pelepasan (wajib)'));const reason=element('textarea');reason.name='reason';reason.required=true;reason.maxLength=1000;reason.rows=3;label.append(reason);form.append(label);
        const confirmLabel=element('label');const confirm=element('input');confirm.type='checkbox';confirm.required=true;confirmLabel.append(confirm,document.createTextNode(' Saya mengonfirmasi pelepasan teknisi utama dan pendamping.'));confirmLabel.className='release-confirm';form.append(confirmLabel);
        const submit=element('button','Konfirmasi lepas assignment');submit.type='submit';submit.className='ghost-btn release-confirm-button';form.append(submit);
        const status=element('p');status.setAttribute('role','status');form.append(status);details.append(form);host.append(details);
        form.onsubmit=async event=>{
          event.preventDefault();if(busy||!form.reportValidity())return;
          if(!reason.value.trim()){reason.focus();status.textContent='Alasan pelepasan wajib diisi.';return;}
          const payload=new FormData(form),saved=[...dialog.querySelectorAll('button,input,select,textarea')].map(el=>[el,el.disabled]);
          busy=true;saved.forEach(([el])=>el.disabled=true);status.textContent='Melepas assignment…';
          let released=false;
          try{
            const response=await fetch(form.action,{method:'POST',body:payload,headers:{Accept:'application/json'}});
            if(!(response.headers.get('content-type')||'').includes('application/json'))throw Error(response.status===403?'Akses atau konfirmasi keamanan tidak valid. Tutup dan buka kembali form.':'Sesi berakhir atau server belum tersedia. Muat ulang halaman.');
            const result=await response.json();if(!response.ok||!result.ok)throw Error(result.error||'Assignment belum dapat dilepas.');
            released=true;status.textContent='Assignment dilepas. Order kembali Belum Assign.';
          }catch(error){status.textContent=error.message;}
          finally{busy=false;saved.forEach(([el,disabled])=>el.disabled=disabled);}
          if(released){
            reset();
            if(id==='popupAssignDialog')dialog.dispatchEvent(new CustomEvent('sa-assignment-released'));
            else window.location.reload();
          }
        };
      }
      dialog.addEventListener('cancel',event=>{if(busy)event.preventDefault();});
      dialog.addEventListener('sa-assignment-context',event=>render(event.detail.workId,event.detail.data));
      new MutationObserver(async()=>{
        const token=++generation;reset();if(!dialog.open||id==='popupAssignDialog')return;
        const action=dialog.querySelector('#assignForm')?.action||'',match=action.match(/\/work-orders\/(\d+)\/assign(?:$|\?)/);if(!match)return;
        try{
          const response=await fetch(`/api/bima-kpro-report/${match[1]}/assignment-context`,{cache:'no-store'});
          const data=await response.json();if(!response.ok||!data.ok)throw Error();
          if(token===generation&&dialog.open)render(Number(match[1]),data);
        }catch(_){if(token===generation&&dialog.open){host.hidden=false;host.append(element('p','Data pelepasan belum tersedia. Tutup dan buka kembali form.'));}}
      }).observe(dialog,{attributes:true,attributeFilter:['open']});
    }
  }
  window.SAReleaseAssignmentInit=initialize;
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',initialize,{once:true});else initialize();
})();
