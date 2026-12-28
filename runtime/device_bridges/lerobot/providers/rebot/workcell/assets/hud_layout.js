// Screen-space callouts. Preserve side assignments when two projected points
// are almost coincident and leave room for multi-line print status labels.
export function placeCallouts(points, width, top, bottom, vertical=false) {
  const edge=width<560?7:14;
  const inset=Math.min(width*.19,195);
  const gap=bottom-top<350?4:10;
  const rank = p=>(vertical?p.y:p.x)+(p.side===0?-12:p.side===1?12:0);
  const sorted=[...points].sort((a,b)=>rank(a)-rank(b));
  const split=points.length===1 ? Number(rank(sorted[0])<=(vertical?(bottom+top):width)/2) : Math.ceil(points.length/2);
  for (const [side,list] of [sorted.slice(0,split),sorted.slice(split)].entries()) {
    const cross=vertical?'x':'y';
    const projected=p=>p.pin?.[cross]??p[cross];
    list.sort((a,b)=>projected(a)-projected(b));
    if(vertical){
      for(const [i,p] of list.entries()){
        p.side=side;
        p.left=width*(i+.5)/list.length-p.width/2;
        p.cy=side?bottom-p.height/2:top+p.height/2;
      }
      continue;
    }
    let cursor=top;
    for (const [i,p] of list.entries()) {
      p.side=side;
      // Pull each tag towards its own projected part, with a little spread
      // to route neighbouring connectors clear of one another.
      const lane=top+(bottom-top)*(i+.5)/list.length;
      const free=(side?width-p.x:p.x)-p.width-inset;
      const margin=Math.max(edge,Math.min(free, width*.235-p.width));
      p.left=side?width-p.width-margin:margin;
      p.cy=Math.max(cursor+p.height/2, projected(p)*.62+lane*.38);
      cursor=p.cy+p.height/2+gap;
    }
    cursor=bottom;
    for(let i=list.length-1;i>=0;--i) {
      const p=list[i];
      p.cy=Math.min(p.cy,cursor-p.height/2);
      cursor=p.cy-p.height/2-gap;
    }
  }
}

// Small CPU visibility buffer. Rasterize the six faces of each opaque part's
// oriented bounds in clip space, never read pixels back from the GPU.
export function visibilityMap(width,height) {
  const step=Math.max(4,Math.ceil(Math.max(width,height)/300));
  const cols=Math.ceil(width/step),rows=Math.ceil(height/step);
  const owners=new Int16Array(cols*rows),depth=new Float32Array(cols*rows);
  const faces=[0,1,3,2,4,6,7,5,0,4,5,1,2,3,7,6,0,2,6,4,1,5,7,3];
  const x=new Float64Array(8),y=new Float64Array(8),z=new Float64Array(8);
  function paint(id,b,m) {
    const {min,max}=b;
    let left=cols,right=0,top=rows,bottom=0;
    for(let i=0;i<8;i++) {
      const a=i&1?max.x:min.x,c=i&2?max.y:min.y,d=i&4?max.z:min.z;
      const w=m[3]*a+m[7]*c+m[11]*d+m[15];
      if(w<=.01)return;
      z[i]=1/w;
      x[i]=(1+(m[0]*a+m[4]*c+m[8]*d+m[12])/w)*width/(2*step)-.5;
      y[i]=(1-(m[1]*a+m[5]*c+m[9]*d+m[13])/w)*height/(2*step)-.5;
      left=Math.min(left,x[i]);right=Math.max(right,x[i]);
      top=Math.min(top,y[i]);bottom=Math.max(bottom,y[i]);
    }
    if(left>=cols || top>=rows || right<0 || bottom<0 || right-left<.6 || bottom-top<.6)return;
    for(let f=0;f<faces.length;f+=4) {
      const a=faces[f],c=faces[f+1],d=faces[f+2],e=faces[f+3];
      const lo=Math.max(0,Math.ceil(Math.min(y[a],y[c],y[d],y[e])));
      const hi=Math.min(rows-1,Math.floor(Math.max(y[a],y[c],y[d],y[e])));
      for(let r=lo;r<=hi;r++) {
        let l=Infinity,h=-Infinity,zl=0,zh=0;
        for(let k=0;k<4;k++) {
          const u=faces[f+k],v=faces[f+(k+1)%4];
          if((y[u]>r)===(y[v]>r))continue;
          const t=(r-y[u])/(y[v]-y[u]),px=x[u]+t*(x[v]-x[u]),pz=z[u]+t*(z[v]-z[u]);
          if(px<l){l=px;zl=pz;}
          if(px>h){h=px;zh=pz;}
        }
        if(h<=l)continue;
        const slope=(zh-zl)/(h-l),end=Math.min(cols-1,Math.floor(h));
        for(let col=Math.max(0,Math.ceil(l));col<=end;col++){
          const p=r*cols+col,inv=zl+(col-l)*slope;
          if(inv>depth[p]){owners[p]=id;depth[p]=inv;}
        }
      }
    }
  }
  const owner=(px,py)=>px<0||py<0||px>=width||py>=height ? 0 :
    owners[Math.floor(py/step)*cols+Math.floor(px/step)];
  // Find the nearest exposed contour facing the label. Prefer the tracked
  // part's height, with a small bias toward the previous edge to avoid jitter.
  function pin(id,from,anchor,used,prev) {
    const vertical=from.vertical, sign=vertical?(from.y<anchor.y?1:-1):from.x<anchor.x?1:-1;
    const lines=vertical?cols:rows,count=vertical?rows:cols;
    let best=null,cost=Infinity;
    for(let r=0;r<lines;r++){
      const across=(r+.5)*step;
      const delta=across-(vertical?anchor.x:anchor.y);
      const drift=across-(vertical?from.x:from.y);
      const base=Math.abs(delta)*.7+Math.abs(drift)*.32;
      if(base>cost)continue;
      const start=Math.floor((vertical?from.y:from.x)/step);
      const stride=vertical?cols:1,offset=vertical?r:r*cols;
      let overlap=0;
      for(let i=Math.min(count-1,Math.max(0,start));i>=0&&i<count;i+=sign){
        const code=owners[offset+i*stride];
        if(code!==id){if(code)overlap+=step;continue;}
        let n=0;
        while(n*step<8 && i+(n+1)*sign>=0 && i+(n+1)*sign<count &&
              owners[offset+(i+(n+1)*sign)*stride]===id)n++;
        const along=(i+.5)*step+Math.min(4,n*step/2)*sign;
        const px=vertical?across:along,py=vertical?along:across;
        if(px<8 || px>width-8 || py<8 || py>height-8)break;
        const distance=Math.hypot(px-anchor.x,py-anchor.y);
        let score=base+distance*.24+overlap*1.45+(n===0?14:0);
        if(prev)score+=Math.min(10,.45*Math.hypot(px-prev.x,py-prev.y));
        for(const p of used){
          score+=Math.max(0,30-Math.hypot(px-p.x,py-p.y))*6;
          if(p.side===from.side)score+=Math.max(0,16-Math.abs(across-(vertical?p.x:p.y)))*3;
        }
        if(score<cost){best={x:px,y:py,side:from.side};cost=score;}
        break;
      }
    }
    return best;
  }
  // Clip the leader at the silhouette. If another device intervenes,
  // draw only the portions in open space, including during camera motion.
  function leader(from,to) {
    const vertical=from.vertical;
    const bend=delta=>Math.sign(delta)*Math.min(45,Math.abs(delta)*.62);
    const elbow=vertical ? {x:to.x,y:from.y+bend(to.y-from.y)} :
      {x:from.x+bend(to.x-from.x),y:to.y};
    let path='';
    for(const [a,b] of [[from,elbow],[elbow,to]]){
      const n=Math.max(1,Math.ceil(Math.hypot(b.x-a.x,b.y-a.y)/2));
      let start=null,last;
      for(let i=0;i<=n;i++){
        const x=Math.round(a.x+(b.x-a.x)*i/n),y=Math.round(a.y+(b.y-a.y)*i/n);
        const blocked=owner(x,y)||owner(x-2,y)||owner(x+2,y)||owner(x,y+2)||owner(x,y-2);
        if(!blocked){last=x+' '+y;start??=last;}
        if((blocked||i===n)&&start){if(start!==last)path+='M'+start+'L'+last;start=null;}
      }
    }
    return path;
  }
  return {clear(){owners.fill(0);depth.fill(0);},paint,owner,pin,leader};
}
