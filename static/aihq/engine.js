"use strict";
window.OfficeMap=class {
  constructor(canvas,select){
    this.canvas=canvas; this.ctx=canvas.getContext("2d"); this.select=select; this.selected="ATLAS";
    this.reduce=matchMedia("(prefers-reduced-motion: reduce)");
    this.rooms=[["COMMANDER",0,0,"#3b5368"],["ATLAS",5,0,"#65553c"],["SENTINEL",10,0,"#285d58"],["ORION",15,0,"#4c4269"],
      ["PULSE",0,5,"#2d5572"],["FORGE",5,5,"#485064"],["GUARDIAN",10,5,"#465161"],["SCRIBE",15,5,"#59485c"],
      ["SAGE LIBRARY",0,10,"#435448"],["MEETING",5,10,"#495469"],["SERVER ROOM",10,10,"#324659"],["RECEPTION",15,10,"#4d5a60"]];
    this.agents={ATLAS:{home:[6,3],color:"#ffc761",hair:"#613d2a"},SENTINEL:{home:[11,3],color:"#41e2b1",hair:"#2d203e"},
      ORION:{home:[16,3],color:"#b793ff",hair:"#34254d"},PULSE:{home:[1,8],color:"#5bb9ff",hair:"#44372f"}};
    Object.values(this.agents).forEach(a=>{a.pos=[...a.home];a.state="IDLE";a.path=[];});
    canvas.addEventListener("click",e=>{
      const b=canvas.getBoundingClientRect(),x=(e.clientX-b.left)*900/b.width,y=(e.clientY-b.top)*535/b.height;
      const hit=Object.entries(this.agents).find(([,a])=>{const [px,py]=this.xy(...a.pos);return Math.hypot(x-px,y-(py-11))<27;});
      if(hit)select(hit[0]);
    });
    this.draw=this.draw.bind(this); requestAnimationFrame(this.draw);
  }
  xy(x,y,z=0){return [374+(x-y)*22,74+(x+y)*12-z];}
  polygon(points,fill){const c=this.ctx;c.fillStyle=fill;c.beginPath();points.forEach(([x,y],i)=>i?c.lineTo(x,y):c.moveTo(x,y));c.closePath();c.fill();}
  tile(x,y,w,d,z,fill){this.polygon([this.xy(x,y,z),this.xy(x+w,y,z),this.xy(x+w,y+d,z),this.xy(x,y+d,z)],fill);}
  block(x,y,w,d,h,top,left,right,z=0){
    this.polygon([this.xy(x,y+d,z),this.xy(x+w,y+d,z),this.xy(x+w,y+d,z+h),this.xy(x,y+d,z+h)],left);
    this.polygon([this.xy(x+w,y,z),this.xy(x+w,y+d,z),this.xy(x+w,y+d,z+h),this.xy(x+w,y,z+h)],right);
    this.tile(x,y,w,d,z+h,top);
  }
  label(s,x,y,color="#e9f5ff",font="bold 10px monospace"){
    const c=this.ctx;c.font=font;c.textAlign="center";c.fillStyle=color;c.fillText(s,x,y);
  }
  desk(x,y,accent){
    this.block(x,y,1.8,.76,12,"#c49d72","#694f45","#8f6e57");
    this.block(x+.2,y+.1,.74,.22,9,"#4f7486","#162b3d","#344e62",12);
    this.block(x+.26,y+.31,.62,.18,1,accent,"#24364c","#263950",15);
    this.block(x+.7,y+1.04,.52,.48,6,"#587381","#283b50","#3e5268");
  }
  plant(x,y){
    this.block(x,y,.34,.35,5,"#d49a75","#865e51","#a17058");
    this.block(x-.06,y-.08,.45,.43,9,"#8eb881","#3d7a62","#559777",5);
  }
  update(profiles){
    for(const [name,a] of Object.entries(this.agents)){
      const signal=profiles[name]; if(!signal||signal.id===a.event)continue;
      a.event=signal.id;a.state=signal.state;a.signalAt=performance.now();
      const [x,y]=a.home;
      if(signal.state==="COLLABORATING"){
        a.path=[[x,y+1],[x-1,y+1],[x,y+1],[x,y]];
      }else if(["TASK_ASSIGNED","RUNNING","VALIDATING","ANALYZING"].includes(signal.state)){
        a.path=[[x,y+1],[x,y]];
      }else a.path=[[x,y]];
      // All routes are inside the room's open aisle. Furniture ends at y+2.6.
      if(this.reduce.matches){a.pos=[...a.home];a.path=[];}
    }
  }
  draw(t){
    const c=this.ctx;c.clearRect(0,0,900,535);
    const bg=c.createRadialGradient(460,226,60,460,226,490);bg.addColorStop(0,"#223951");bg.addColorStop(1,"#0a1424");
    c.fillStyle=bg;c.fillRect(0,0,900,535);
    this.block(0,0,19,14,5,"#273d52","#142135","#1c3046",-7);
    for(let y=0;y<14;y++)for(let x=0;x<19;x++)this.tile(x,y,1,1,0,(x+y)%2?"#31475b":"#344c61");
    for(const [name,x,y,color] of this.rooms){
      this.tile(x,y,4,4,1,color);
      this.tile(x+.18,y+.18,3.64,3.64,2,color);
      this.block(x,y,4,.14,25,"#7992a5","#263a55","#4b6881");
      this.block(x,y,.13,3.98,19,"#68849a","#2c425a","#405872");
      if(name==="SERVER ROOM"){
        for(let i=0;i<3;i++)this.block(x+.5+i*.9,y+.65,.58,.55,25,"#668ba5","#1d354f","#354e67");
      }else if(name==="MEETING"){
        this.block(x+.7,y+.62,2.25,1.2,10,"#a88770","#694f48","#8c7161");
        for(let i=0;i<3;i++)this.block(x+.8+i*.7,y+2,.4,.4,5,"#7294a3","#30485e","#405c70");
      }else if(name==="SAGE LIBRARY"){
        this.block(x+.4,y+.25,2.8,.42,19,"#bb8e63","#603f30","#8c6749");
        this.desk(x+.65,y+.95,"#e4ca77");
      }else this.desk(x+.72,y+.66,["ATLAS","ORION"].includes(name)?"#f8bc75":"#65ddd7");
      this.plant(x+3.14,y+.42);
      this.tile(x+.15,y+3.79,3.62,.1,2,"#6e92a9");
      const [lx,ly]=this.xy(x+1.96,y+3.63);
      this.label(name,lx,ly+9);
      if(["FORGE","GUARDIAN","SCRIBE","SAGE LIBRARY"].includes(name))this.label("RESERVED",lx,ly+19,"#a7becd","8px monospace");
    }
    // Avatar sprites are original pixel clusters, with a facing marker and walk frame.
    for(const [name,a] of Object.entries(this.agents)){
      if(a.signalAt!=null){this.lastPaintMs=Math.max(0,performance.now()-a.signalAt);a.signalAt=null;}
      let walking=false;
      if(a.path.length&&!this.reduce.matches){const p=a.path[0];const dx=p[0]-a.pos[0],dy=p[1]-a.pos[1];
        if(Math.hypot(dx,dy)<.06){a.pos=[...p];a.path.shift();}else{a.pos[0]+=dx*.09;a.pos[1]+=dy*.09;a.face=dx-dy>=0?1:-1;walking=true;}
      }
      const p=this.xy(...a.pos),x=Math.round(p[0]),y=Math.round(p[1]);
      this.tile(a.pos[0]-.25,a.pos[1]-.22,.52,.48,2,name===this.selected?"#effaff":a.color);
      const frame=this.reduce.matches?0:Math.floor(t/130)%2,dy=walking?frame:(!this.reduce.matches&&a.state==="IDLE"?Math.floor(t/650)%2:0);
      c.fillStyle="#0a1624";c.fillRect(x-7,y-19-dy,14,19);
      c.fillStyle="#243854";c.fillRect(x-6,y-6,5,5+frame*(walking?2:0));c.fillRect(x+2,y-6,5,5);
      c.fillStyle=a.color;c.fillRect(x-6,y-15-dy,13,9);
      c.fillStyle="#e9aa82";c.fillRect(x-4,y-22-dy,9,8);
      c.fillStyle=a.hair;c.fillRect(x-5,y-25-dy,10,5);c.fillRect(x-6,y-23-dy,3,5);
      c.fillStyle="#233347";c.fillRect(x+(a.face===-1?-3:2),y-19-dy,2,2);
      c.fillStyle=a.color;c.fillRect(x-2,y-29-dy,4,3);
      if(["RUNNING","ANALYZING","VALIDATING","VERIFYING"].includes(a.state)){
        c.fillStyle=frame?"#bdf6e2":"#4d9189";c.fillRect(x+8,y-17,3,3);
      }
      const tag=name===this.selected?"#102133":"#182538";
      c.fillStyle=tag;c.fillRect(x-32,y-43,64,12);
      this.label(name,x,y-34,a.color,"bold 9px monospace");
    }
    requestAnimationFrame(this.draw);
  }
};

