// React Flow re-creates node wrappers on viewport and selection changes.
// Node bodies only consume these props and their own data.
export function sameNodeView(previous,next){
 if(previous.selected!==next.selected||previous.isConnectable!==next.isConnectable)return false;
 const a=previous.data,b=next.data;
 return a===b||Object.keys(a).length===Object.keys(b).length&&Object.keys(a).every(k=>a[k]===b[k]);
}

export function edgeState(status){
 if(status==='RUNNING')return 'route-running';
 if(status==='SUCCESS'||status==='SUCCEEDED')return 'route-complete';
 if(status==='FAILURE'||status==='FAILED')return 'route-error';
 return '';
}
