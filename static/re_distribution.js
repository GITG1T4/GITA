(() => {
  const root=document.getElementById('reDistribution');if(!root||root.dataset.ready)return;root.dataset.ready='1';
  const $=id=>document.getElementById(id),start=$('reTrendStart'),end=$('reTrendEnd'),sa=$('reTrendSA'),sto=$('reTrendSTO'),flag=$('reTrendFlag'),status=$('reTrendStatus'),results=$('reTrendResults');
  const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Jakarta',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  const storageKey='sa.reDistribution.v1';let data=null,loadedKey='',requestId=0;
  start.value=today.slice(0,8)+'01';end.value=today;start.max=end.max=today;
  let saved={};try{saved=JSON.parse(localStorage.getItem(storageKey)||'{}');if(/^\d{4}-\d{2}-\d{2}$/.test(saved.start))start.value=saved.start;if(/^\d{4}-\d{2}-\d{2}$/.test(saved.end)&&saved.end<=today)end.value=saved.end;sa.value=saved.sa||'';flag.value=saved.flag||'';}catch(_){}
  const number=n=>Number(n||0).toLocaleString('id-ID'),pct=(n,d)=>d?`${(n/d*100).toLocaleString('id-ID',{maximumFractionDigits:1})}%`:'—';
  const keys=['morning','noon','afternoon','night','night_same','ps','kendala'];
  function sum(rows){const v=Object.fromEntries(keys.map(k=>[k,0]));rows.forEach(r=>keys.forEach(k=>v[k]+=Number(r[k]||0)));v.re=v.morning+v.noon+v.afternoon+v.night;return v;}
  function node(tag,text,cls){const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;return el;}
  function save(){try{localStorage.setItem(storageKey,JSON.stringify({start:start.value,end:end.value,sa:sa.value,sto:sto.value,flag:flag.value}))}catch(_){}}
  function refreshSTO(wanted=sto.value){sto.replaceChildren(new Option('Semua STO',''));const options=[...new Set((data?.rows||[]).filter(r=>!sa.value||r.sa===sa.value).map(r=>r.sto))].sort();options.forEach(v=>sto.add(new Option(v,v)));sto.value=options.includes(wanted)?wanted:'';}
  function card(label,value,detail,metric,ratioValues){const el=node('button',undefined,'re-trend-card');el.type='button';el.dataset.detailMetric=metric;el.append(node('span',label),node('strong',value),node('small',detail+' · Klik untuk rincian'));if(ratioValues)el.querySelector('strong').classList.add(window.SAReTrendStats.ratioClass(...ratioValues));el.onclick=()=>openDetail(metric,sa.value,sto.value,label);return el;}
  const timeColors=['#22c6df','#6486ef','#f7b84b','#bb7fdd'],psColor='#4ade80';
  const flagColors={INDIHOME:'#48baff',INDIBIZ:'#b38aff',ORBIT:'#54d6b0',MO:'#ffb454',PDA:'#42ddd0','PERLU VALIDASI':'#aab6c4'};
  function renderStatistics(totals){
    const stats=window.SAReTrendStats.daily(totals),tbody=$('reTrendStatistics');tbody.replaceChildren();
    for(const [key,label,isRatio] of [['re','RE',false],['ps','PS',false],['ratio','PS/RE',true]]){
      const value=stats[key],format=n=>n.toLocaleString('id-ID',{maximumFractionDigits:isRatio?1:2})+(isRatio?'%':'');
      const row=node('tr'),mode=value.modes.length?value.modes.slice(0,5).map(format).join(' / ')+(value.modes.length>5?` (+${value.modes.length-5} nilai)`:'')+` · ${value.frequency} kali`:'Tidak ada';
      [label,value.mean===null?'—':format(value.mean),mode,`${value.count} hari`].forEach(text=>row.append(node('td',text)));
      if(key==='ratio'&&value.mean!==null)row.children[1].classList.add(window.SAReTrendStats.ratioClass(value.mean,100));
      if(value.modes.length)row.children[2].title=value.modes.map(format).join(' / ');
      tbody.append(row);
    }
  }
  const legend=$('reTrendLegend');
  [['Dini + pagi 00:00–10:00',timeColors[0]],['Siang 10:00–15:00',timeColors[1]],['Sore 15:00–17:00',timeColors[2]],['Malam 17:00–24:00',timeColors[3]],['PS harian',psColor]].forEach(([text,color],i)=>{
    const label=node('span'),swatch=node('i',undefined,i===4?'re-swatch re-swatch-line':'re-swatch');swatch.style.background=color;label.append(swatch,document.createTextNode(text));legend.append(label);
  });
  function drawChart(rows){
    const chart=$('reTrendChart');chart.replaceChildren();const days=[];for(let day=new Date(start.value+'T00:00:00Z');day<=new Date(end.value+'T00:00:00Z');day.setUTCDate(day.getUTCDate()+1))days.push(day.toISOString().slice(0,10));
    const totals=days.map(day=>sum(rows.filter(r=>r.day===day))),width=Math.max(680,days.length*40),height=290,max=Math.max(4,Math.ceil(Math.max(1,...totals.map(v=>Math.max(v.re,v.ps)))/4)*4);chart.setAttribute('viewBox',`0 0 ${width} ${height}`);chart.style.minWidth=width+'px';
    const colors=timeColors,ns='http://www.w3.org/2000/svg';
    function svg(tag,attrs,text){const el=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,v])=>el.setAttribute(k,v));if(text!==undefined)el.textContent=text;chart.append(el);return el;}
    for(let i=0;i<=4;i++){const val=max*i/4,y=245-i*52;svg('line',{x1:36,x2:width-10,y1:y,y2:y,stroke:'#294158'});svg('text',{x:30,y:y+4,'text-anchor':'end',fill:'#a9bfd0','font-size':10},Math.round(val));}
    totals.forEach((v,i)=>{const step=(width-50)/days.length,x=40+i*step,w=Math.max(2,step*.66);let bottom=245;
      keys.slice(0,4).forEach((k,j)=>{const h=v[k]/max*208;const rect=svg('rect',{x,y:bottom-h,width:w,height:h,fill:colors[j]});const title=document.createElementNS(ns,'title');title.textContent=`${days[i]} · ${['Dini + pagi','Siang','Sore','Malam'][j]}: ${v[k]} RE`;rect.append(title);bottom-=h;});
      svg('text',{x:x+w/2,y:bottom-7,'text-anchor':'middle',fill:'#e7f1fb','font-size':10},v.re);
      const label=days.length<=31?days[i].slice(8)+(days[i]===today?'*':''):days[i].slice(5);
      if(days.length<=45||i%Math.ceil(days.length/35)===0)svg('text',{x:x+w/2,y:267,'text-anchor':'middle',fill:'#a9bfd0','font-size':10},label);
    });
    const step=(width-50)/days.length,barWidth=Math.max(2,step*.66);
    const points=totals.map((v,i)=>[40+i*step+barWidth/2,245-v.ps/max*208]);
    svg('polyline',{points:points.map(p=>p.join(',')).join(' '),fill:'none',stroke:psColor,'stroke-width':3,'stroke-linejoin':'round','data-ps-line':'true'});
    points.forEach(([x,y],i)=>{const point=svg('circle',{cx:x,cy:y,r:4,fill:psColor,stroke:'#082019','stroke-width':1,'data-ps-value':totals[i].ps});const title=document.createElementNS(ns,'title');title.textContent=`${days[i]} · PS ${totals[i].ps} · RE ${totals[i].re} · PS/RE ${pct(totals[i].ps,totals[i].re)}`;point.append(title);});
    renderStatistics(totals);
  }
  function render(){
    if(!data)return;
    const rows=data.rows.filter(r=>(!sa.value||r.sa===sa.value)&&(!sto.value||r.sto===sto.value)&&(!flag.value||r.flag===flag.value)),v=sum(rows);
    $('reTrendCards').replaceChildren(card('Total RE',number(v.re),'Tanggal/jam RE dalam rentang','RE'),card('Total PS',number(v.ps),'Tanggal PS dalam rentang','PS'),card('PS/RE aktual',pct(v.ps,v.re),'PS ÷ RE · lintas umur WO','RE',[v.ps,v.re]),card('RE malam ≥17:00',number(v.night),`${pct(v.night,v.re)} dari RE`,'NIGHT'),card('Kendala WFM dari RE',number(v.kendala),`${pct(v.kendala,v.re)} dari RE · status akhir saat ini`,'KENDALA'));
    drawChart(rows);
    const composition=$('reTrendComposition');composition.replaceChildren();
    ['INDIHOME','INDIBIZ','ORBIT','MO','PDA','PERLU VALIDASI'].forEach(f=>{const a=sum(rows.filter(r=>r.flag===f));if(flag.value&&flag.value!==f)return;const item=node('div',undefined,'re-composition-item'),label=node('div',undefined,'re-composition-label'),track=node('div',undefined,'re-composition-track'),bar=node('div',undefined,'re-composition-fill');label.append(node('span',f),node('strong',`${number(a.re)} RE · ${pct(a.re,v.re)}`));bar.style.width=(v.re?a.re/v.re*100:0)+'%';bar.style.background=flagColors[f];label.firstChild.style.color=flagColors[f];track.append(bar);item.append(label,track);composition.append(item);});
    const simulatedDen=v.re-v.night,simulatedPS=v.ps-v.night_same,nightBox=node('div',undefined,'re-trend-night-values');
    for(const text of [`${number(v.night)} RE malam · ${pct(v.night,v.re)} dari RE`,`${number(v.night_same)} PS pada hari RE yang sama`,`${number(v.night-v.night_same)} tidak PS pada hari RE`,`Simulasi tanpa malam: ${pct(simulatedPS,simulatedDen)}`])nightBox.append(node('strong',text));
    $('reTrendNight').replaceChildren(nightBox,node('p','Rumus simulasi: (PS periode − PS dari RE malam pada hari yang sama) ÷ (RE periode − RE malam). “Tidak PS hari RE” bukan jumlah outstanding saat ini.'));
    const tbody=$('reTrendTable');tbody.replaceChildren();
    function tableRow(label,items,subtotal,scopeSA,scopeSTO){
      const a=sum(items),tr=node('tr',undefined,subtotal?'subtotal':'');
      const texts=[label,number(a.morning),number(a.noon),number(a.afternoon),number(a.night),number(a.re),number(a.ps),pct(a.ps,a.re),number(a.kendala),pct(a.kendala,a.re),pct(a.night,a.re),number(a.night-a.night_same)];
      const metrics=['','MORNING','NOON','AFTERNOON','NIGHT','RE','PS','RE','KENDALA','KENDALA','NIGHT','NIGHT_NOT_SAME'];
      texts.forEach((text,i)=>{const td=node('td');if(!i)td.textContent=text;else{const button=node('button',text,'re-metric-link');button.type='button';button.dataset.detailMetric=metrics[i];if(i===7)button.classList.add(window.SAReTrendStats.ratioClass(a.ps,a.re));button.onclick=()=>openDetail(metrics[i],scopeSA,scopeSTO,`${label} · ${i===7?'PS/RE':metrics[i]}`);td.append(button);}tr.append(td);});tbody.append(tr);
    }
    tableRow(sa.value||'BRANCH PALANGKARAYA',rows,true,sa.value,sto.value);
    for(const area of ['SA PALANGKARAYA','SA MUARA TEWEH']){const items=rows.filter(r=>r.sa===area);if(sa.value&&sa.value!==area)continue;if(!sa.value)tableRow(area,items,true,area,sto.value);for(const code of [...new Set(items.map(r=>r.sto))].sort())tableRow('↳ '+code,items.filter(r=>r.sto===code),false,area,code);}
    const notes=$('reTrendInsights');notes.replaceChildren();const add=text=>notes.append(node('li',text));
    if(!v.re){add('Tidak ada RE pada rentang dan filter ini. PS dapat berasal dari WO yang masuk sebelum rentang tersebut.');}
    else{
      const groups=[...new Set(rows.map(r=>r.flag))].map(f=>({f,v:sum(rows.filter(r=>r.flag===f))})).sort((a,b)=>b.v.re-a.v.re);
      if(groups[0])add(`Flagging dominan: ${groups[0].f}, ${number(groups[0].v.re)} RE (${pct(groups[0].v.re,v.re)}).`);
      add(`Kendala WFM dari RE: ${number(v.kendala)} WO (${pct(v.kendala,v.re)}), berstatus akhir WORKFAIL/CANCLWORK saat ini. Evaluasi penyebab dan tindak lanjut; bukan seluruh WO yang belum PS.`);
      const gap=Math.max(0,Math.ceil(v.re*.85)-v.ps);add(gap?`Target 85%: perlu ${number(gap)} PS tambahan jika RE tetap. PS/RE aktual ${pct(v.ps,v.re)}.`:`Target 85% tercapai pada filter ini. PS/RE aktual ${pct(v.ps,v.re)}.`);
      add(`RE malam ${pct(v.night,v.re)} dari RE. ${number(v.night_same)} WO sudah PS pada hari masuk; ${number(v.night-v.night_same)} tidak PS pada hari masuk. Evaluasi kesiapan pelanggan dan rencana assignment H+1, bukan menganggap semuanya masih tertunda.`);
      const regions=[...new Set(rows.map(r=>r.sto))].map(code=>({code,v:sum(rows.filter(r=>r.sto===code))})).filter(x=>x.v.re>=5).sort((a,b)=>b.v.night/b.v.re-a.v.night/a.v.re);
      if(regions[0]?.v.night)add(`Fokus waktu masuk: STO ${regions[0].code} memiliki porsi malam tertinggi (${pct(regions[0].v.night,regions[0].v.re)}, ${number(regions[0].v.night)} RE malam; pembanding minimal 5 RE). Siapkan kapasitas tim pagi berikutnya.`);
      if(v.ps>v.re)add('PS melebihi RE dapat terjadi karena penyelesaian WO dari hari/periode sebelumnya.');
    }
    status.textContent=`${start.value} s.d. ${end.value} · ${sa.value||'Branch Palangkaraya'} · ${sto.value||'Semua STO'} · ${flag.value||'Semua flagging'} · Data diambil ${new Date(data.observed_at).toLocaleString('id-ID',{timeZone:'Asia/Jakarta'})} WIB${end.value===today?' · Hari ini belum penuh':''}`;
    results.hidden=false;save();
  }
  const detailDialog=$('reTrendDetailDialog');let detailState=null,detailRequest=0;
  function openDetail(metric,area,code,title){
    detailState={metric,sa:area||'',sto:code||'',flag:flag.value,start:start.value,end:end.value,page:1,q:''};
    $('reTrendDetailTitle').textContent='Rincian WO · '+title;
    $('reTrendDetailScope').textContent=`${start.value} s.d. ${end.value} · ${area||'Branch Palangkaraya'} · ${code||'Semua STO'} · ${flag.value||'Semua flagging'}`;
    $('reTrendDetailMetric').value=metric;$('reTrendDetailSearch').value='';
    if(!detailDialog.matches(':modal'))detailDialog.showModal();loadDetails();
  }
  async function loadDetails(){
    if(!detailState)return;const token=++detailRequest;
    $('reTrendDetailRows').replaceChildren();$('reTrendDetailStatus').textContent='Memuat rincian WO…';
    $('reTrendDetailPrevious').disabled=$('reTrendDetailNext').disabled=true;
    try{
      const response=await fetch('/api/bima-kpro-report/re-distribution/details?'+new URLSearchParams(detailState),{headers:{Accept:'application/json'}});
      if(!(response.headers.get('content-type')||'').includes('application/json'))throw Error('Sesi login berakhir. Muat ulang halaman dan login.');
      const payload=await response.json();if(!response.ok)throw Error(payload.error||'Gagal memuat rincian.');if(token!==detailRequest)return;
      const body=$('reTrendDetailRows');
      payload.rows.forEach(r=>{const tr=node('tr'),first=node('td');first.append(node('strong',r.canonical_order_id),node('small',r.work_order_no||'—'));tr.append(first);
        for(const value of [`${r.service_area} / ${r.sto}`,r.order_category,r.re_at,r.ps_at,r.final_status,r.technician,r.field_status])tr.append(node('td',value||'—'));
        const action=node('td');if(r.work_order_id){const link=node('a','Buka detail');link.href='/work-orders/'+encodeURIComponent(r.work_order_id);link.target='_blank';link.rel='noopener';action.append(link);}else action.textContent='—';tr.append(action);body.append(tr);
      });
      $('reTrendDetailStatus').textContent=`${number(payload.total)} WO sesuai filter · Data saat popup dibuka${payload.total===0?' · Tidak ada WO':''}`;
      $('reTrendDetailPage').textContent=`Halaman ${payload.page} / ${Math.max(1,Math.ceil(payload.total/payload.per_page))}`;
      $('reTrendDetailPrevious').disabled=payload.page<=1;$('reTrendDetailNext').disabled=payload.page*payload.per_page>=payload.total;
    }catch(error){if(token===detailRequest)$('reTrendDetailStatus').textContent=error.message;}
  }
  $('reTrendDetailClose').onclick=()=>detailDialog.close();detailDialog.onclose=()=>{detailRequest++;};
  $('reTrendDetailForm').onsubmit=e=>{e.preventDefault();detailState.q=$('reTrendDetailSearch').value;detailState.page=1;loadDetails();};
  $('reTrendDetailMetric').onchange=()=>{detailState.metric=$('reTrendDetailMetric').value;detailState.page=1;loadDetails();};
  $('reTrendDetailPrevious').onclick=()=>{detailState.page--;loadDetails();};$('reTrendDetailNext').onclick=()=>{detailState.page++;loadDetails();};
  async function load(){
    if(!start.value||!end.value||start.value>end.value||end.value>today){status.textContent='Periksa rentang tanggal. Tanggal akhir maksimal hari ini.';results.hidden=true;return;}
    const key=start.value+'|'+end.value;if(key===loadedKey&&data){render();return;}
    const id=++requestId;status.textContent='Memuat agregat distribusi RE…';results.hidden=true;
    try{const r=await fetch('/api/bima-kpro-report/re-distribution?'+new URLSearchParams({start:start.value,end:end.value}),{headers:{Accept:'application/json'}});const type=r.headers.get('content-type')||'';if(!type.includes('application/json'))throw Error('Sesi login berakhir. Silakan muat ulang dan login.');const payload=await r.json();if(!r.ok)throw Error(payload.error||'Data belum tersedia. Coba lagi.');if(id!==requestId)return;data=payload;loadedKey=key;refreshSTO(sto.value||saved.sto||'');render();}catch(error){if(id===requestId){status.textContent=error.message;results.hidden=true;}}
  }
  $('reTrendForm').onsubmit=e=>{e.preventDefault();load()};
  [sa,sto,flag].forEach(control=>control.onchange=()=>{if(control===sa)refreshSTO('');if(loadedKey!==start.value+'|'+end.value){status.textContent='Rentang berubah. Tekan Terapkan untuk memuat data.';results.hidden=true;}else render();});
  [start,end].forEach(control=>control.onchange=()=>{requestId++;results.hidden=true;status.textContent='Rentang berubah. Tekan Terapkan untuk memuat data.';});
  document.querySelectorAll('[data-re-preset]').forEach(button=>button.onclick=()=>{const day=new Date(today+'T00:00:00Z'),kind=button.dataset.rePreset;end.value=today;if(kind==='yesterday'){day.setUTCDate(day.getUTCDate()-1);start.value=end.value=day.toISOString().slice(0,10);}else if(kind==='week'){day.setUTCDate(day.getUTCDate()-6);start.value=day.toISOString().slice(0,10);}else start.value=kind==='today'?today:today.slice(0,8)+'01';load();});
  if('IntersectionObserver' in window){const observer=new IntersectionObserver(entries=>{if(entries.some(x=>x.isIntersecting)){observer.disconnect();load();}},{rootMargin:'150px'});observer.observe(root);}else load();
})();
