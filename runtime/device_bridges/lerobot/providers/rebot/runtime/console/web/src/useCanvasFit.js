import {useEffect} from 'react';
// Fit when the editor changes size or becomes visible after switching mobile panels.
export default function useCanvasFit(ref,flow,padding=0.25,focus=null) {
 const x=focus?.x;
 const y=focus?.y;
 useEffect(()=>{
  if(!ref.current||!flow)return;
  let timer;
  const observer=new ResizeObserver(entries=>{
   clearTimeout(timer);
   const {width,height}=entries[0].contentRect;
   if(width>0&&height>0)timer=setTimeout(()=>{
    if(x!=null&&y!=null)flow.setCenter(x,y,{zoom:Math.max(flow.getZoom(),0.62),duration:180});
    else flow.fitView({padding,maxZoom:0.8,duration:0});
   },80);
  });
  observer.observe(ref.current);
  return()=>{clearTimeout(timer);observer.disconnect();};
 },[ref,flow,padding,x,y]);
}
