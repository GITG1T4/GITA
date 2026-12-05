/* Voluntarily shared Telegram locations only; never accesses device geolocation. */
(() => {
 'use strict';
 const runtime=window.WOMapRuntime;if(!runtime)return;
 const $=id=>document.getElementById(id),layer=L.layerGroup().addTo(runtime.getState().map);
 let latest=[],refreshing=false,automatic=true,last=null;
 const distance=(a,b)=>{const rad=Math.PI/180,dx=(a[1]-b[1])*rad*Math.cos((a[0]+b[0])*rad/2),dy=(a[0]-b[0])*rad;return Math.sqrt(dx*dx+dy*dy)*6371000;};
 function mark(){
  layer.clearLayers();for(const item of latest){
   const fresh=item.fresh&&Date.now()-Date.parse(item.observed_at)<=180000;
   const icon=L.divIcon({className:'wm-live-person '+(fresh?'fresh':'stale'),html:'●',iconSize:[30,30],iconAnchor:[15,15]});
   const marker=L.marker([item.latitude,item.longitude],{icon}).addTo(layer);
   const box=document.createElement('div'),name=document.createElement('strong'),info=document.createElement('p');name.textContent=item.full_name;
   info.textContent=(fresh?'Live':'Lokasi terakhir')+' · '+new Date(item.observed_at).toLocaleTimeString('id-ID',{timeZone:'Asia/Jakarta'})+' WIB'+(item.accuracy_m!=null?' · akurasi ±'+Math.round(item.accuracy_m)+' m':'');box.append(name,info);marker.bindPopup(box);marker.bindTooltip(item.full_name+' · '+(fresh?'Live':'Lokasi terakhir'));
  }
 }
 function autoRoute(){
  const state=runtime.getState(),wo=state.selected;if(!state.data||!wo||state.busy||!wo.coordinates||!automatic||$('wmMode').value!=='active')return;
  const item=latest.find(r=>r.fresh&&wo.technician_niks.includes(r.nik));if(!item)return;
  const changed=$('wmOrigin').value!==item.key;
  if(changed){$('wmOrigin').value=item.key;runtime.clearRoute();}
  const coords=[item.latitude,item.longitude],now=Date.now();
  if(last&&last.wo===wo.id&&last.key===item.key&&!changed){
   if(now-last.time<90000||distance(coords,last.coords)<100)return;
  }
  last={wo:wo.id,key:item.key,time:now,coords};runtime.calculate();
 }
 async function refresh(){
  if(refreshing||document.hidden||!runtime.getState().data)return;refreshing=true;
  try{
   const response=await fetch('/api/wo-map/live',{credentials:'same-origin',cache:'no-store'});
   if(!response.ok)throw Error();const body=await response.json();if(!body.ok)throw Error();
   latest=body.locations||[];runtime.setLiveOrigins(latest);mark();
   $('wmLiveStatus').textContent=latest.length?`${latest.filter(r=>r.fresh).length} teknisi live · ${latest.filter(r=>!r.fresh).length} lokasi terakhir · pembaruan peta 30 detik`:'Belum ada teknisi yang membagikan Live Location untuk WO aktif.';
   autoRoute();
  }catch{
   latest=latest.map(r=>({...r,fresh:false}));runtime.setLiveOrigins([]);mark();$('wmLiveStatus').textContent='Pembaruan lokasi belum dapat diverifikasi. Titik yang tersisa adalah lokasi terakhir.';
  }finally{refreshing=false;}
 }
 $('wmOrigin').addEventListener('change',()=>{automatic=false;});
 window.addEventListener('womap:choose',()=>{automatic=true;last=null;autoRoute();});
 window.addEventListener('womap:data',()=>{automatic=true;last=null;refresh();});
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
 setInterval(refresh,30000);refresh();
})();
