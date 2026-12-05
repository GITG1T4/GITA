/* One lightweight status request at a time. A complete view swaps atomically. */
(() => {
  'use strict';
  let banner=document.getElementById('reportSnapshotBanner');
  if(!banner||window.SAReportSnapshot)return;
  let timer=null,flight=null,sequence=0,polls=0;
  const api=window.SAReportSnapshot={token:banner.dataset.token||'',refresh:()=>check(true)};
  function message(text){const node=banner.querySelector('[data-snapshot-state]');if(node)node.textContent=text;}
  function stamp(){const at=Number(banner.dataset.published);const node=banner.querySelector('[data-snapshot-time]');if(node&&at)node.textContent=new Intl.DateTimeFormat('id-ID',{dateStyle:'medium',timeStyle:'medium',timeZone:'Asia/Jakarta'}).format(new Date(at*1000))+' WIB';}
  function plan(ms){clearTimeout(timer);if(!document.hidden)timer=setTimeout(()=>check(false),ms);}
  async function apply(token,signal,id){
    if(window.SAReportUI&&!window.SAReportUI.canRefresh()){message('Data baru tersedia; pembaruan menunggu filter/detail selesai.');return false;}
    const url=new URL(location.href);url.searchParams.delete('report_snapshot');url.searchParams.delete('source_generation');
    const response=await fetch(url,{signal,headers:{Accept:'text/html'}});
    if(!response.ok)throw new Error('Report not ready');
    const doc=new DOMParser().parseFromString(await response.text(),'text/html');
    const fresh=doc.getElementById('reportReadMount'),marker=doc.getElementById('reportSnapshotBanner');
    if(id!==sequence||signal.aborted)return false;
    if(!fresh||!marker||marker.dataset.token!==token)throw new Error('Snapshot changed while loading');
    const mount=document.getElementById('reportReadMount');
    if(!mount){location.replace(url.href);return true;} // first complete view, once
    const scroll=[window.scrollX,window.scrollY];
    const trees=[...mount.querySelectorAll('[data-tree-toggle],[data-branch-toggle]')].map(x=>[x.dataset.treeToggle||x.dataset.branchToggle,x.getAttribute('aria-expanded')]);
    const topbar=document.querySelector('.topbar');
    for(const selector of ['.topbar-navigation-controls','.refresh-controls','#autoRefreshStatus']){
      const control=mount.querySelector(selector);if(control&&topbar)topbar.append(control);
    }
    window.SAReportLifecycle?.abort();
    window.SAReportLifecycle=new AbortController();
    mount.replaceWith(document.importNode(fresh,true));
    api.token=token;banner=document.getElementById('reportSnapshotBanner');
    window.SAReportDetailInit();window.SAInitializePSRE();
    for(const [key,expanded] of trees){
      const node=[...document.querySelectorAll('[data-tree-toggle],[data-branch-toggle]')].find(x=>(x.dataset.treeToggle||x.dataset.branchToggle)===key);
      if(node&&expanded&&node.getAttribute('aria-expanded')!==expanded)node.click();
    }
    stamp();window.scrollTo(...scroll);return true;
  }
  async function check(retry){
    if(document.hidden||flight)return;
    clearTimeout(timer);const controller=new AbortController();flight=controller;const id=++sequence;
    const timeout=setTimeout(()=>controller.abort(),12000);
    try{
      const url=new URL('/api/report-snapshot/status',location.origin);url.search=location.search;
      if(retry){url.searchParams.set('retry','1');polls=0;}
      const response=await fetch(url,{signal:controller.signal,headers:{Accept:'application/json'}});
      if(!response.ok)throw new Error('Status unavailable');
      const status=await response.json();if(id!==sequence)return;
      if(status.token&&status.token!==api.token){if(!await apply(status.token,controller.signal,id)){plan(20000);return;}}
      if(status.state==='READY'){message('Snapshot lengkap · pembaruan selesai.');polls=0;plan(120000);}
      else if(status.state==='ERROR'){message('Pembaruan gagal/tertunda. Snapshot terakhir tetap ditampilkan; gunakan Periksa pembaruan.');}
      else{message(api.token?'Pembaruan berjalan · menampilkan snapshot lengkap terakhir.':'Menunggu snapshot lengkap pertama.');if(++polls<=30)plan(20000);else message('Pembaruan masih berjalan. Gunakan Periksa pembaruan untuk mengecek lagi.');}
    }catch(error){if(!document.hidden)message('Status belum dapat diperiksa. Snapshot terakhir tetap ditampilkan.');}
    finally{clearTimeout(timeout);if(flight===controller)flight=null;}
  }
  document.addEventListener('click',event=>{if(event.target.closest('[data-snapshot-retry],#manualRefreshBtn')){event.preventDefault();event.stopImmediatePropagation();check(true);}},true);
  document.addEventListener('visibilitychange',()=>{clearTimeout(timer);if(document.hidden){sequence++;flight?.abort();flight=null;}else check(false);});
  stamp();check(false);
})();
