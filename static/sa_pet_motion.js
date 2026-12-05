(function(){'use strict';
window.SAPetMotion=function(host,{small=false}={}){
 const reduced=matchMedia('(prefers-reduced-motion: reduce)'),events=new AbortController(),signal=events.signal;
 host.classList.add('sa-pet-playground');host.classList.toggle('is-small',small);host.setAttribute('aria-label','Area bermain maskot. Klik, seret, atau gunakan tombol panah.');
 const floor=document.createElement('div');floor.className='sa-pet-floor';const shadow=document.createElement('div');shadow.className='sa-pet-shadow';
 const actor=document.createElement('div');actor.className='sa-pet-actor';actor.tabIndex=0;actor.setAttribute('role','button');actor.setAttribute('aria-label','Teknisi interaktif. Klik untuk menyapa, seret untuk memindahkan, panah untuk berjalan, Enter untuk melambaikan tangan.');actor.innerHTML=window.SAMascotAssets.pet();
 const hint=document.createElement('span');hint.className='sa-pet-bubble';hint.setAttribute('role','status');hint.setAttribute('aria-live','polite');
 host.append(floor,shadow,actor,hint);let width=1,height=1,aw=1,ah=1,x=0,y=0,ground=0,target=0,direction=1,action='idle',hold=0,nextWalk=0,last=0,raf=0,enabled=true,visible=false,drag=null,disposed=false,headX=0,headY=0,lastGreeting=0;
 const clamp=(v,a,b)=>Math.max(a,Math.min(b,v));const now=()=>performance.now();
 function bounds(){width=host.clientWidth;height=host.clientHeight;aw=actor.offsetWidth;ah=actor.offsetHeight;ground=Math.max(0,height-ah-16);x=clamp(x,0,Math.max(0,width-aw));y=ground;target=clamp(target,0,Math.max(0,width-aw));draw();}
 function pose(value){if(action===value)return;action=value;actor.dataset.action=value;host.dataset.action=value;}
 function say(text){hint.textContent=text;hint.classList.add('shown');host.dataset.lastInteraction=text;}
 function draw(){actor.style.transform=`translate3d(${x}px,${y}px,0)`;actor.style.setProperty('--gaze-x',headX+'px');actor.style.setProperty('--gaze-y',headY+'px');actor.style.setProperty('--head-angle',(headX*.75)+'deg');shadow.style.transform=`translate3d(${x+aw*.25}px,${ground+ah-2}px,0)`;shadow.style.width=aw*.5+'px';hint.style.left=clamp(x+aw/2,55,width-55)+'px';hint.style.top=Math.max(3,y-24)+'px';}
 function alive(){return enabled&&visible&&!document.hidden&&!disposed&&!reduced.matches;}
 function tick(t){raf=0;if(!alive())return;const dt=Math.min(.05,(t-(last||t))/1000);last=t;
  if(!drag){if(t<hold){if(action==='landing'){y=ground-Math.sin(Math.min(1,(hold-t)/500)*Math.PI)*8;}else y=ground;}
   else if(action==='wave'||action==='happy'||action==='landing'){pose('idle');hint.classList.remove('shown');nextWalk=t+1400;}
   else if(Math.abs(target-x)>2){pose('walk');direction=target>x?1:-1;x+=direction*Math.min(Math.abs(target-x),(small?27:48)*dt);actor.dataset.direction=direction>0?'right':'left';}
   else{pose('idle');if(t>nextWalk){const limit=Math.max(0,width-aw);target=x<limit/2?limit*.85:limit*.12;nextWalk=t+5500;}}
  }draw();raf=requestAnimationFrame(tick);
 }
 function sync(){host.classList.toggle('is-motion-paused',!alive());if(alive()&&!raf){last=0;raf=requestAnimationFrame(tick);}if(!alive()&&raf){cancelAnimationFrame(raf);raf=0;}}
 function react(kind='wave'){if(!enabled)return;pose(kind);hold=now()+(kind==='happy'?1800:2200);target=x;nextWalk=hold+1800;say(kind==='happy'?'Siap bekerja!':'Halo!');if(reduced.matches){pose('idle');say('Halo! Animasi dikurangi.');}sync();}
 function point(e){const r=actor.getBoundingClientRect();headX=clamp((e.clientX-r.x-r.width/2)/24,-4,4);headY=clamp((e.clientY-r.y-r.height*.26)/30,-2,3);if(reduced.matches){headX=0;headY=0;}draw();}
 host.addEventListener('pointermove',e=>{if(drag){const r=host.getBoundingClientRect();const distance=Math.hypot(e.clientX-drag.cx,e.clientY-drag.cy);drag.moved=drag.moved||distance>5;if(drag.moved){pose('drag');x=clamp(e.clientX-r.x-drag.dx,0,Math.max(0,width-aw));y=clamp(e.clientY-r.y-drag.dy,0,ground);hint.classList.remove('shown');draw();}}else point(e)},{signal});
 host.addEventListener('pointerleave',()=>{if(!drag){headX=0;headY=0;draw()}},{signal});
 actor.addEventListener('pointerenter',()=>{if(action==='walk'&&!drag){target=x;pose('idle');hold=now()+800;nextWalk=hold+1500;}},{signal});
 actor.addEventListener('pointerdown',e=>{if(e.button!==0||!enabled)return;const r=actor.getBoundingClientRect();drag={dx:e.clientX-r.x,dy:e.clientY-r.y,cx:e.clientX,cy:e.clientY,moved:false};actor.setPointerCapture(e.pointerId);target=x;e.preventDefault();},{signal});
 function release(e){if(!drag)return;const moved=drag.moved;drag=null;if(actor.hasPointerCapture(e.pointerId))actor.releasePointerCapture(e.pointerId);if(moved){pose('landing');hold=now()+500;target=x;nextWalk=hold+2000;say('Mendarat!');}else{const t=now();react(t-lastGreeting<400?'happy':'wave');lastGreeting=t;}sync();}
 actor.addEventListener('pointerup',release,{signal});actor.addEventListener('pointercancel',e=>{drag=null;pose('idle');y=ground;draw();},{signal});
 actor.addEventListener('keydown',e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();react('wave')}if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();target=clamp(x+(e.key==='ArrowLeft'?-65:65),0,Math.max(0,width-aw));hold=0;nextWalk=now()+6000;if(reduced.matches){x=target;draw();}sync();}},{signal});
 const resize=new ResizeObserver(bounds);resize.observe(host);const intersection=new IntersectionObserver(entries=>{visible=entries[0].isIntersecting;sync();});intersection.observe(host);document.addEventListener('visibilitychange',sync,{signal});reduced.addEventListener('change',()=>{y=ground;pose('idle');sync()},{signal});
 bounds();x=Math.max(0,(width-aw)/2);target=x;nextWalk=now()+1100;actor.dataset.action='idle';draw();sync();
 return{setEnabled(value){enabled=value;if(!value){drag=null;y=ground;draw();}sync();},react,get action(){return action},destroy(){disposed=true;events.abort();intersection.disconnect();resize.disconnect();if(raf)cancelAnimationFrame(raf);host.replaceChildren();}};
};
})();