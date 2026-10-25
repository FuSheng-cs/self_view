'use strict';
window.addEventListener('message',event=>{
  if(event.origin!==location.origin||event.source!==window.parent)return;
  const el=document.getElementById('frame-map');
  if(event.data?.type==='selfview-map-data')SelfViewMap.render(el,event.data.data,{...event.data.options,onPick:(lat,lon)=>window.parent.postMessage({type:'selfview-map-pick',lat,lon},location.origin)});
  if(event.data?.type==='selfview-map-action')SelfViewMap.action(el,event.data.command);
});
window.parent.postMessage({type:'selfview-map-ready'},location.origin);
