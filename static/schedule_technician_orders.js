(()=>{
const modal=document.createElement('dialog');modal.className='schedule-dialog';modal.style.width='min(1250px,95vw)';
modal.innerHTML='<header style="display:flex;justify-content:space-between;gap:16px"><h3 id="technician-orders-title"></h3><button type="button" data-close aria-label="Tutup popup">Tutup</button></header><p data-summary></p><p><span data-period></span></p><div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:12px"><select data-view aria-label="Versi tampilan"><option value="workload">Beban kerja · Data Detail Progress Individual</option><option value="summary">Riwayat seluruh order</option></select><select data-status aria-label="Filter status order"><option value="ALL">Semua status</option><option value="STARTWORK">STARTWORK</option><option value="COMPWORK">PS / COMPWORK</option><option value="OTHER">Status lainnya</option></select><input data-search placeholder="Cari WO, order atau pelanggan" aria-label="Cari order"><button type="button" data-find>Cari</button></div><p data-state role="status"></p><div style="overflow:auto;max-height:58vh"><table style="width:100%;white-space:nowrap"><thead><tr><th>WO / Order</th><th>Pelanggan</th><th>STO</th><th>Produk</th><th>Status</th><th>Tanggal RE</th><th>Tanggal PS</th><th>Keterkaitan</th><th>Detail</th></tr></thead><tbody></tbody></table></div><footer style="display:flex;justify-content:space-between;align-items:center;margin-top:14px"><button type="button" data-prev>Sebelumnya</button><span data-page></span><button type="button" data-next>Berikutnya</button></footer>';
modal.setAttribute('aria-labelledby','technician-orders-title');document.body.append(modal);
let id=null,page=1,controller=null,serial=0,reference="",schedule="";
const get=q=>modal.querySelector(q);
get('[data-close]').onclick=()=>modal.close();modal.addEventListener('close',()=>controller?.abort());
async function load(){
const sequence=++serial;controller?.abort();controller=new AbortController();get('[data-state]').textContent='Memuat order…';get('tbody').replaceChildren();get('[data-prev]').disabled=true;get('[data-next]').disabled=true;
try{
const workload=get('[data-view]').value==='workload';const detail=workload;
get('[data-status]').hidden=workload;get('[data-search]').hidden=workload;get('[data-find]').hidden=workload;
const params=new URLSearchParams({view:workload?'workload':'summary',date:reference,page:String(page),status:get('[data-status]').value,search:get('[data-search]').value});
const response=await fetch('/api/jadwal/technician/'+id+'/orders?'+params,{signal:controller.signal,headers:{Accept:'application/json'}});
if(response.redirected)throw Error('Sesi web berakhir. Muat ulang halaman dan masuk kembali.');
const data=await response.json();if(!response.ok||!data.ok)throw Error(data.error||'Gagal memuat order');if(sequence!==serial)return;
get('[data-summary]').textContent=workload?data.technician.name+' · NIK '+data.technician.nik+' · Jadwal '+(schedule||'Belum diisi')+' · '+(data.workload.idle?'IDLE — belum ada WO aktif':data.startwork+' WO aktif')+' · '+data.workload.due+' jatuh tempo/lewat manja · '+data.workload.kendala+' kendala · '+data.ps+' PS':data.technician.name+' · NIK '+data.technician.nik+' · Total '+data.total+' · STARTWORK '+data.startwork+' · PS '+data.ps;
get('[data-period]').textContent=workload?'Sumber: Detail Progress Individual Teknisi · WO aktif saat ini + PS tanggal '+data.date+(data.workload.partners.length?' · Pendamping: '+data.workload.partners.join(', '):''):'Riwayat seluruh periode data tersimpan';
get('[data-state]').textContent=workload?(data.workload.idle?'Tidak ada tanggungan WO aktif pada snapshot dispatch.':'Tanggungan aktif di bawah memakai daftar yang sama dengan tabel dispatch.'):(data.filtered?data.filtered+' order sesuai filter.':'Tidak ada order yang sesuai.');
const headers=detail?['Order / Pelanggan','Flag','STO / Area','Date Create','Manja','Status Real','Final Status','Update / Durasi','Prioritas','Aksi']:['WO / Order','Pelanggan','STO','Produk','Status','Tanggal RE','Tanggal PS','Keterkaitan','Detail'];
get('thead tr').replaceChildren();for(const title of headers){const th=document.createElement('th');th.textContent=title;get('thead tr').append(th);}
for(const row of data.rows){
 const tr=document.createElement('tr');const order=(row.wonum||'-')+' / '+(row.order_code||'-');
 const values=detail?[order+'\n'+(row.customer||'-')+(row.latest_update?'\n'+row.latest_update:''),row.flag,(row.sto||'-')+' / '+(row.area||'-'),row.date_created,(row.manja||'-')+'\n'+(row.manja_label||''),row.real_status,row.status==='COMPWORK'?'PS / COMPWORK':row.status,(row.update_display||'-')+'\n'+(row.duration||'-'),row.priority]:[order,row.customer,row.sto,row.product,row.status==='COMPWORK'?'PS / COMPWORK':row.status,row.re_at,row.ps_at,row.relation];
 for(const value of values){const td=document.createElement('td');td.textContent=value||'-';td.style.whiteSpace='pre-line';if(value==='PS / COMPWORK')td.style.color='#32d583';if(value==='STARTWORK')td.style.color='#c393ff';if(value==='BLOCKED'||value==='QUEUE')td.style.color='#fb7185';tr.append(td);}
 const td=document.createElement('td');if(row.work_order_id){const a=document.createElement('a');a.href='/work-orders/'+Number(row.work_order_id);a.target='_blank';a.rel='noopener';a.textContent=detail?'Detail / Aksi':'Buka';a.title='Buka detail dan tindakan order';td.append(a);}else td.textContent='—';tr.append(td);get('tbody').append(tr);
}
const pages=Math.max(1,Math.ceil(data.filtered/data.page_size));get('[data-page]').textContent='Halaman '+page+' / '+pages;get('[data-prev]').disabled=page<=1;get('[data-next]').disabled=page>=pages;
}catch(error){if(error.name!=='AbortError'&&sequence===serial)get('[data-state]').textContent=error.message||'Order belum dapat dibaca';}
}
document.addEventListener('click',event=>{const button=event.target.closest('.schedule-technician-orders');if(!button)return;id=button.dataset.id;reference=button.dataset.reference;schedule=button.dataset.schedule;page=1;get('[data-view]').value='workload';get('h3').textContent='Detail Progress Individual · '+button.dataset.name;get('[data-summary]').textContent='';get('[data-status]').value='ALL';get('[data-search]').value='';get('[data-page]').textContent='';modal.showModal();load();});
get('[data-view]').onchange=()=>{page=1;load();};
get('[data-find]').onclick=()=>{page=1;load();};get('[data-status]').onchange=()=>{page=1;load();};get('[data-search]').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();page=1;load();}});get('[data-prev]').onclick=()=>{page--;load();};get('[data-next]').onclick=()=>{page++;load();};
})();
