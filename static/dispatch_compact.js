(() => {
  const root=document.querySelector('.dispatch-page'), panel=document.getElementById('compactDispatch');
  if(!root||!panel)return;
  const sourceTables=[...root.querySelectorAll('.individual-table')].filter(t=>!t.closest('#compactOrderDialog'));
  const sourceTable=sourceTables.find(t=>t.querySelector('.technician-row'))||sourceTables.at(-1);
  if(!sourceTable)return;
  const sourceSection=sourceTable.closest('.surface-card'); sourceSection.classList.add('dispatch-source-tech');
  const unassigned=[...root.querySelectorAll('.surface-card')].find(s=>s.querySelector('h3')?.textContent.includes('BELUM ASSIGN'));
  const region=[...root.querySelectorAll('.surface-card')].find(s=>s.textContent.includes('RINGKASAN BRANCH CANONICAL'));
  if(unassigned)unassigned.classList.add('dispatch-source-panel');
  if(region)region.classList.add('dispatch-source-panel');
  root.insertBefore(panel,region||unassigned||sourceSection);panel.hidden=false;root.classList.add('compact-ready');
  const params=new URLSearchParams(location.search), scope=document.getElementById('compactScope'),form=document.getElementById('dispatchFilterForm');
  const storeKey='sa.dispatch.compact.v1'; let saved={};try{saved=JSON.parse(localStorage.getItem(storeKey)||'{}')}catch(_){}
  try{
    const last=localStorage.getItem('sa.dispatch.lastUrl');
    if(params.has('reset')){localStorage.removeItem('sa.dispatch.lastUrl');localStorage.removeItem(storeKey);saved={};}
    else if(!location.search&&last){const target=new URL(last,location.origin);if(target.origin===location.origin&&target.pathname===location.pathname&&target.search){location.replace(target.href);return;}}
  }catch(_){}
  if(scope){scope.value=params.get('service_area')||'';scope.addEventListener('change',()=>{const url=new URL(location.href);url.searchParams.delete('sto2');url.searchParams.delete('page');if(scope.value)url.searchParams.set('service_area',scope.value);else url.searchParams.delete('service_area');url.searchParams.delete('reset');try{localStorage.removeItem('sa.dispatch.lastUrl');if(url.search)localStorage.setItem('sa.dispatch.lastUrl',url.pathname+url.search)}catch(_){}location.href=url.href})}
  const previousSA=form?.querySelector('select[name=service_area]');if(previousSA){previousSA.value=scope?.value||'';previousSA.closest('label').hidden=true;}
  const stoControl=form?.querySelector('select[name=sto2]');
  if(stoControl){const label=stoControl.closest('label');document.querySelector('.dispatch-scope-control').append(label);stoControl.setAttribute('form','dispatchFilterForm');
    const allowed={'SA PALANGKARAYA':['PLK','PYM','KKN','KRI','KSO'],'SA MUARA TEWEH':['AMP','BNT','PPS','MTW','KKP','PRC','TML']}[scope?.value];
    [...stoControl.options].forEach(o=>{if(o.value&&allowed&&!allowed.includes(o.value)){o.disabled=true;o.hidden=true}});
    stoControl.addEventListener('change',()=>{const url=new URL(location.href);url.searchParams.delete('page');if(stoControl.value)url.searchParams.set('sto2',stoControl.value);else url.searchParams.delete('sto2');url.searchParams.delete('reset');try{localStorage.removeItem('sa.dispatch.lastUrl');if(url.search)localStorage.setItem('sa.dispatch.lastUrl',url.pathname+url.search)}catch(_){}location.href=url.href});}
  root.querySelectorAll('.individual-filters').forEach(el=>el.hidden=true);
  const resetLink=form?.querySelector('a.ghost-btn');if(resetLink)resetLink.href='/dispatch?reset=1';
  const orderSearch=form?.querySelector('input[name=q]');
  if(orderSearch){
    const field=orderSearch.closest('label');document.getElementById('compactGlobalSearchField').append(field);
    orderSearch.id='compactGlobalOrderSearch';orderSearch.type='search';orderSearch.setAttribute('form','dispatchFilterForm');orderSearch.placeholder='Canonical / WONUM / pelanggan / teknisi';
    if(params.get('date')&&!form.querySelector('input[name=date]')){const date=document.createElement('input');date.type='hidden';date.name='date';date.value=params.get('date');form.append(date);}
    form.addEventListener('submit',()=>{search.value='';schedule.value='';save();});
    document.getElementById('compactClearOrderSearch').onclick=()=>{orderSearch.value='';form.requestSubmit();};
  }

  // Persist only display preferences. URL filters remain authoritative for shared links.
  const search=document.getElementById('compactTechSearch'),schedule=document.getElementById('compactScheduleFilter');
  search.value=saved.search||'';schedule.value=saved.schedule||'';
  function save(){try{localStorage.setItem(storeKey,JSON.stringify({search:search.value,schedule:schedule.value,tab:currentTab}))}catch(_){}}
  function filterTech(){const term=search.value.trim().toUpperCase();document.querySelectorAll('[data-compact-tech]').forEach(r=>r.hidden=!!((term&&!`${r.dataset.name} ${r.dataset.nik} ${r.dataset.sto}`.toUpperCase().includes(term))||(schedule.value&&r.dataset.schedule!==schedule.value)));save()}
  let currentTab='technicians';
  function tab(kind){currentTab=kind;document.getElementById('compactTechnicians').hidden=kind!=='technicians';if(unassigned)unassigned.hidden=kind!=='unassigned';if(region)region.hidden=kind!=='region';document.querySelectorAll('[data-compact-tab]').forEach(b=>b.setAttribute('aria-selected',String(b.dataset.compactTab===kind)));save()}
  document.querySelectorAll('[data-compact-tab]').forEach(b=>b.onclick=()=>tab(b.dataset.compactTab));
  const advanced=document.getElementById('dispatchFilter');if(advanced)advanced.hidden=true;
  document.getElementById('compactAdvanced').onclick=()=>{advanced.hidden=!advanced.hidden;if(!advanced.hidden)advanced.scrollIntoView({block:'nearest'})};
  document.querySelector('[onclick*="dispatchFilter"]')?.addEventListener('click',()=>{advanced.hidden=false});
  search.oninput=filterTech;schedule.onchange=filterTech;filterTech();tab(['technicians','unassigned','region'].includes(saved.tab)?saved.tab:'technicians');
  const dialog=document.getElementById('compactOrderDialog'),body=document.getElementById('compactOrderBody'),popupSearch=document.getElementById('compactOrderSearch');
  document.getElementById('compactOrderHead').innerHTML=sourceTable.tHead.innerHTML;
  document.getElementById('compactOrderClose').onclick=()=>dialog.close();
  let kind='active',subset='', originals=[];
  function matches(row){const status=row.dataset.status,ps=status==='PS';if(kind==='ps'&&!ps)return false;if(kind==='active'&&ps)return false;if(subset==='progress'&&!['PROGRESS','OTW','ON_SITE','CONFIG'].includes(status))return false;if(subset==='blocked'&&!['BLOCKED','QUEUE','REJECTED'].includes(status))return false;if(subset==='no_update'&&!['ASSIGNED','ACCEPTED','REASSIGNED'].includes(status))return false;return !popupSearch.value.trim()||row.textContent.toUpperCase().includes(popupSearch.value.trim().toUpperCase())}
  function render(){body.replaceChildren();let count=0;originals.forEach(source=>{if(!matches(source))return;const clone=source.cloneNode(true);clone.style.display='table-row';clone.querySelectorAll('button.assign-trigger').forEach((b,i)=>b.onclick=()=>source.querySelectorAll('button.assign-trigger')[i].click());body.append(clone);count++});document.getElementById('compactOrderCount').textContent=count+' WO sesuai filter. Tombol pensil membuka Assign / Reassign; tombol lainnya membuka detail dan riwayat.';}
  document.querySelectorAll('[data-compact-open]').forEach(button=>button.onclick=()=>{const key=button.dataset.compactOpen,row=document.querySelector(`[data-compact-tech="${key}"]`);originals=[...sourceTable.querySelectorAll('.order-row.'+key)];document.getElementById('compactOrderTitle').textContent='Detail WO · '+row.dataset.name;document.getElementById('compactOrderSubtitle').textContent=`${row.dataset.sa} · STO ${row.dataset.sto} · ${row.dataset.schedule}`;subset=button.dataset.orderMetric||'';kind=subset==='ps'?'ps':subset?'active':'all';popupSearch.value='';render();dialog.showModal()});
  document.querySelectorAll('[data-popup-kind]').forEach(b=>b.onclick=()=>{kind=b.dataset.popupKind;subset='';render()});popupSearch.oninput=render;
  const peopleDialog=document.getElementById('dispatchTechnicianKPIDialog');
  let peopleData={available:false};try{peopleData=JSON.parse(document.getElementById('dispatchTechnicianKPIData').textContent)}catch(_){}
  document.getElementById('dispatchTechnicianKPIClose').onclick=()=>peopleDialog.close();
  const rosterDialog=document.createElement('dialog');rosterDialog.className='compact-order-dialog';rosterDialog.id='dispatchRosterOrders';
  const rosterHead=document.createElement('header'),rosterTitle=document.createElement('h3'),rosterClose=document.createElement('button');rosterClose.type='button';rosterClose.className='ghost-btn';rosterClose.textContent='Kembali';rosterClose.onclick=()=>rosterDialog.close();rosterHead.append(rosterTitle,rosterClose);
  const rosterBody=document.createElement('div');rosterBody.className='compact-body';rosterDialog.append(rosterHead,rosterBody);document.body.append(rosterDialog);
  function openRosterOrders(person,metric){
    const orders=person[metric==='active'?'active_orders':'ps_orders']||[];rosterTitle.textContent=`${person.name} · ${metric==='active'?'WO aktif':'PS tanggal terpilih'} · ${orders.length} WO`;rosterBody.replaceChildren();
    const wrap=document.createElement('div');wrap.className='table-wrap';const table=document.createElement('table');table.className='individual-table';const head=document.createElement('thead'),hr=document.createElement('tr');
    for(const title of ['Order / WO','STO','Peran','Status lapangan','Status akhir','Catatan','Detail']){const th=document.createElement('th');th.textContent=title;hr.append(th)}head.append(hr);table.append(head);const tbody=document.createElement('tbody');
    for(const order of orders){const tr=document.createElement('tr');for(const value of [order.order+' / '+order.wonum,order.sto,order.role,order.status,order.final_status,order.note||'—']){const td=document.createElement('td');td.textContent=value;tr.append(td)}const td=document.createElement('td');if(Number.isInteger(Number(order.id))&&Number(order.id)>0){const link=document.createElement('a');link.href='/work-orders/'+Number(order.id);link.textContent='Detail WO';link.className='text-link';td.append(link)}tr.append(td);tbody.append(tr)}
    table.append(tbody);wrap.append(table);rosterBody.append(wrap);if(!orders.length){const note=document.createElement('p');note.textContent='Tidak ada WO pada kondisi ini.';rosterBody.append(note)}rosterDialog.showModal();
  }
  function openPeople(metric,title){
    document.getElementById('dispatchTechnicianKPITitle').textContent=title;
    document.getElementById('dispatchTechnicianKPISubtitle').textContent=`${peopleData.date||''} · ${scope?.selectedOptions[0]?.textContent||'Branch Palangkaraya'} · ${stoControl?.value||'Semua STO'}`;
    const rows=peopleData[metric]||[],body=document.getElementById('dispatchTechnicianKPIBody');body.replaceChildren();
    rows.forEach(p=>{const tr=document.createElement('tr');for(const text of [p.name+' · NIK '+p.nik,p.service_area+' / '+p.sto,'MASUK']){const td=document.createElement('td');td.textContent=text;tr.append(td)}
      for(const [metric,count] of [['active',p.active_count],['ps',p.ps]]){const td=document.createElement('td'),button=document.createElement('button');button.type='button';button.className='compact-tech-name';button.textContent=count;button.setAttribute('aria-label',`${count} ${metric==='active'?'WO aktif':'PS'} ${p.name}`);button.onclick=()=>openRosterOrders(p,metric);td.append(button);tr.append(td)}body.append(tr)});
    document.getElementById('dispatchTechnicianKPIStatus').textContent=peopleData.available?`${rows.length} dari ${peopleData.scheduled} teknisi terjadwal MASUK${rows.length?'':' · Tidak ada teknisi pada kondisi ini'}`:'Data jadwal/beban WO belum tersedia. Muat ulang beberapa saat lagi.';
    peopleDialog.showModal();
  }
  const metricMap=['due','stale','blocked','ahr','no_wo','no_ps'];document.querySelectorAll('.dispatch-kpi').forEach((card,i)=>{card.dataset.compactMetric=metricMap[i];card.tabIndex=0;card.setAttribute('role','button');const open=()=>{const metric=metricMap[i];if(metric==='no_wo'||metric==='no_ps'){openPeople(metric,card.querySelector('span').textContent);return;}document.getElementById('compactOrderTitle').textContent=card.querySelector('span').textContent;document.getElementById('compactOrderSubtitle').textContent=(scope?.selectedOptions[0]?.textContent||'Branch Palangkaraya')+' · sesuai filter aktif';originals=[...document.querySelectorAll('.dispatch-source-tech .order-row'),...(unassigned?.querySelectorAll('.order-row')||[])];originals=originals.filter(r=>{const ps=r.dataset.status==='PS',status=r.dataset.status;if(metric==='ps')return ps;if(ps)return false;if(metric==='due')return status==='UNASSIGNED'&&['H-','HI'].includes(r.dataset.manja);if(metric==='stale')return r.dataset.stale==='true';if(metric==='blocked')return ['BLOCKED','QUEUE','REJECTED'].includes(status);if(metric==='ahr')return status==='AHR_DONE';return status!=='UNASSIGNED'});kind=metric==='ps'?'ps':'active';subset='';popupSearch.value='';render();dialog.showModal()};card.onclick=open;card.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();open()}}});
  // Save the current URL filters without overriding explicit query strings.
  try{if(location.search&&!params.has('reset'))localStorage.setItem('sa.dispatch.lastUrl',location.pathname+location.search)}catch(_){}
})();
