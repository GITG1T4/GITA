(() => {
  'use strict';
  const paths=new Set(['/','/dispatch','/bima-kpro-report']);
  if(!paths.has(location.pathname))return;
  const today=()=>{const parts=Object.fromEntries(new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Jakarta',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date()).map(p=>[p.type,p.value]));return `${parts.year}-${parts.month}-${parts.day}`;};
  let current=today();const url=new URL(location.href),historyMode=url.searchParams.get('date_mode')==='history';
  try {const last=localStorage.getItem('sa.dispatch.lastUrl');if(last){const saved=new URL(last,location.origin);if(saved.searchParams.get('date_mode')!=='history'){saved.searchParams.delete('date');localStorage.setItem('sa.dispatch.lastUrl',saved.pathname+saved.search);}}}catch(_){}
  if(!historyMode&&url.searchParams.has('date')&&url.searchParams.get('date')!==current){url.searchParams.set('date',current);location.replace(url.href);return;}
  function mode(form,value){if(!form)return;let field=form.querySelector('[name="date_mode"]');if(!field){field=document.createElement('input');field.type='hidden';field.name='date_mode';form.append(field);}field.value=value;}
  function initialize(){
    document.querySelectorAll('input[type="date"][name="date"]').forEach(input=>{
      if(input.dataset.operationalDate)return;input.dataset.operationalDate='1';
      if(historyMode)mode(input.form,'history');
      input.addEventListener('change',()=>mode(input.form,input.value===today()?'live':'history'));
      const button=document.createElement('button');button.type='button';button.className='ghost-btn';button.textContent=historyMode?'Kembali ke hari ini':'Hari ini · otomatis WIB';button.title='Tanggal operasional mengikuti waktu WIB';
      button.addEventListener('click',()=>{const next=new URL(location.href);next.searchParams.set('date',today());next.searchParams.delete('date_mode');location.assign(next.href);});
      (input.closest('label')||input).after(button);
    });
    document.querySelectorAll('a[href]').forEach(link=>{const next=new URL(link.href,location.origin);if(next.origin!==location.origin||!paths.has(next.pathname))return;if(historyMode){next.searchParams.set('date_mode','history');}else if(next.searchParams.has('date')){next.searchParams.set('date',current);next.searchParams.delete('date_mode');}link.href=next.href;});
  }
  document.addEventListener('DOMContentLoaded',initialize);
  function rollover(){const next=today();if(next===current)return;current=next;if(historyMode)return;const target=new URL(location.href);target.searchParams.set('date',next);target.searchParams.delete('date_mode');location.replace(target.href);}
  setInterval(rollover,30000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)rollover();});
})();
