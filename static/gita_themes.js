/* Shared theme preferences only. No API calls, business rules or page rerenders. */
(() => {
 'use strict';
 const root=document.documentElement, key='gita-appearance-v2';
 const themes=[['executive','Executive','Terang korporat','#f2f5f9','#ffffff','#d51e35'],['command','Command','Navy operasional','#0d1622','#172536','#e94b50'],['graphite','Graphite','Gelap netral','#121212','#202020','#ef4444'],['arctic','Arctic','Terang biru','#edf5ff','#ffffff','#2563eb'],['heritage','Heritage','Identitas Kalimantan','#f5f0e5','#fffcf5','#b52330'],['oled','OLED','Hitam pekat','#000000','#101010','#ff4559'],['classic','Classic','Tampilan sebelumnya','#f1ebe0','#fffdf9','#c8202a']];
 const defaults={theme:'executive',density:'comfortable',system:false,classicMode:'light',roaming:false};
 let prefs={...defaults};
 try {
  const legacy=localStorage.getItem('gita-theme');
  prefs.theme=legacy==='dark'?'command':'executive';prefs.classicMode=legacy==='dark'?'dark':'light';
  const saved=JSON.parse(localStorage.getItem(key)||'null');
  if(saved&&typeof saved==='object') {
   if(themes.some(t=>t[0]===saved.theme))prefs.theme=saved.theme;
   if(['compact','comfortable'].includes(saved.density))prefs.density=saved.density;
   if(['light','dark'].includes(saved.classicMode))prefs.classicMode=saved.classicMode;
   prefs.system=saved.system===true;prefs.roaming=saved.roaming===true;
  }
 }catch(_){}
 const system=matchMedia('(prefers-color-scheme: dark)');
 let dialog,launcherHome;
 function positionLauncher(){
  const launcher=document.querySelector('.gita-ai-launcher');
  const target=document.querySelector(document.body?.classList.contains('psre-redesign')?'.gita-theme-toolbar':'.topbar-meta');
  if(launcher&&target){
   if(!launcherHome){launcherHome=document.createComment('gita-launcher-home');launcher.before(launcherHome);}
   if(root.dataset.design==='classic')launcherHome.after(launcher);else target.prepend(launcher);
  }
 }
 function apply(save=false) {
  const design=prefs.system?(system.matches?'command':'executive'):prefs.theme;
  const mode=design==='classic'?prefs.classicMode:(['executive','arctic','heritage'].includes(design)?'light':'dark');
  root.dataset.design=design;root.dataset.theme=mode;root.dataset.density=prefs.density;
  root.dataset.gitaRoaming=prefs.roaming?'on':'off';
  if(document.body)document.body.classList.toggle('light',mode==='light');
  if(save)try{localStorage.setItem(key,JSON.stringify(prefs));localStorage.setItem('gita-theme',mode);}catch(_){}
  if(dialog) {
   dialog.querySelectorAll('[data-gita-theme]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.gitaTheme===design)));
   dialog.querySelector('#gitaDensity').value=prefs.density;
   dialog.querySelector('#gitaSystemTheme').checked=prefs.system;
   dialog.querySelector('#gitaClassicMode').value=prefs.classicMode;
   dialog.querySelector('#gitaClassicField').hidden=design!=='classic';
   dialog.querySelector('#gitaRoaming').checked=prefs.roaming;
  }
  positionLauncher();
  document.dispatchEvent(new CustomEvent('gita:themechange',{detail:{design,mode,density:prefs.density}}));
 }
 apply();
 system.addEventListener('change',()=>{if(prefs.system)apply(true);});
 document.addEventListener('visibilitychange',()=>{root.dataset.gitaHidden=String(document.hidden);});
 function open(){if(dialog&&!dialog.open)dialog.showModal();}
 window.GitaAppearance={open,apply,get theme(){return root.dataset.design;}};
 function init(){
  const sidebarButton=document.getElementById('themeToggle');
  const topButton=document.querySelector('.gita-theme-open');
  const login=document.body.classList.contains('gx-login');
  if(!sidebarButton&&!topButton&&!login){apply();return;}
  dialog=document.createElement('dialog');dialog.id='gitaThemeStudio';dialog.className='gita-theme-studio';dialog.setAttribute('aria-labelledby','gitaThemeTitle');dialog.dataset.native='';
  dialog.innerHTML=`<header class="gita-studio-head"><div><small>TAMPILAN GITA</small><h2 id="gitaThemeTitle">Tema & tampilan</h2></div><button type="button" data-gita-close aria-label="Tutup pengaturan tema">×</button></header><p>Pilih tema tanpa memuat ulang halaman.</p><div class="gita-theme-grid">${themes.map(t=>`<button type="button" data-gita-theme="${t[0]}" aria-pressed="false"><strong>GITA ${t[1]}</strong><span class="gita-swatches">${t.slice(3).map(c=>`<i style="background:${c}"></i>`).join('')}</span><small>${t[2]}</small></button>`).join('')}</div><div class="gita-preferences"><label>Kepadatan<select id="gitaDensity" data-native><option value="comfortable">Comfortable</option><option value="compact">Compact</option></select></label><label id="gitaClassicField">Classic<select id="gitaClassicMode" data-native><option value="light">Terang</option><option value="dark">Gelap</option></select></label><label class="gita-check"><input type="checkbox" id="gitaSystemTheme">Ikuti tema sistem</label><label class="gita-check"><input type="checkbox" id="gitaRoaming">Aktifkan maskot bebas bergerak</label><button type="button" id="gitaResetAppearance">Reset tampilan</button></div>`;
  document.body.append(dialog);
  dialog.addEventListener('click',e=>{
   const b=e.target.closest('[data-gita-theme]');
   if(b){prefs.theme=b.dataset.gitaTheme;prefs.system=false;apply(true);}
   if(e.target.closest('[data-gita-close]'))dialog.close();
  });
  const bind=(id,fn)=>dialog.querySelector('#'+id).addEventListener('change',e=>{fn(e.target);apply(true);});
  bind('gitaDensity',e=>{prefs.density=e.value;});bind('gitaClassicMode',e=>{prefs.classicMode=e.value;});
  bind('gitaSystemTheme',e=>{prefs.system=e.checked;});bind('gitaRoaming',e=>{prefs.roaming=e.checked;});
  dialog.querySelector('#gitaResetAppearance').addEventListener('click',()=>{prefs={...defaults};apply(true);});
  for(const button of [sidebarButton,topButton].filter(Boolean)){
   button.title='Tema & tampilan';button.setAttribute('aria-label','Tema & tampilan');button.setAttribute('aria-haspopup','dialog');button.setAttribute('aria-controls',dialog.id);button.addEventListener('click',open);
  }
  if(login){const b=document.createElement('button');b.type='button';b.className='gita-login-theme';b.textContent='◐ Tema & tampilan';b.setAttribute('aria-haspopup','dialog');b.setAttribute('aria-controls',dialog.id);b.addEventListener('click',open);document.body.append(b);}
  const main=document.querySelector('.main-content');
  if(main){const tools=document.createElement('div');tools.className='gita-theme-toolbar';const b=document.createElement('button');b.type='button';b.textContent='◐ Tema & tampilan';b.className='ghost-btn';b.setAttribute('aria-haspopup','dialog');b.addEventListener('click',open);tools.append(b);main.prepend(tools);new MutationObserver(positionLauncher).observe(document.body,{attributes:true,attributeFilter:['class']});}
  apply();
 }
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init,{once:true});else init();
})();
