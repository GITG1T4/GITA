(function(root){
  function describe(values, digits=0){
    if(!values.length)return {mean:null,modes:[],frequency:0,count:0};
    const counts=new Map();for(const value of values){const key=Number(value.toFixed(digits));counts.set(key,(counts.get(key)||0)+1);}
    const frequency=Math.max(...counts.values());
    return {mean:values.reduce((a,b)=>a+b,0)/values.length,
      modes:frequency>1?[...counts].filter(([,n])=>n===frequency).map(([v])=>v).sort((a,b)=>a-b):[],frequency,count:values.length};
  }
  function daily(totals){return {re:describe(totals.map(v=>v.re)),ps:describe(totals.map(v=>v.ps)),ratio:describe(totals.filter(v=>v.re>0).map(v=>v.ps/v.re*100),1)};}
  function ratioClass(ps,re){return !re?'re-rate-neutral':ps*100>=re*85?'re-rate-good':'re-rate-bad';}
  const api={describe,daily,ratioClass};if(typeof module==='object'&&module.exports)module.exports=api;else root.SAReTrendStats=api;
})(typeof globalThis!=='undefined'?globalThis:this);
