/* Pure run-index projection. No DOM, IO, writes or execution authority. */
(function (root) {
  'use strict';
  const groups = {
    data:'Data', figures:'Charts & images', geometry:'Geometry', fabrication:'Print files',
    reports:'Reports', media:'Recordings', records:'Logs & records', other:'Other files'
  };
  const owner = v => String(v || '').replace(/_agent$/, '');
  const parent = path => String(path || '').split('/').slice(0,-1).join('/');
  const basename = file => String(file.name || String(file.path).split('/').pop()).replace(/^[a-f0-9]{32,64}_/i,'');
  const displayName = file => basename(file).replaceAll('_',' ');
  const suffix = f => (f.suffix || basename(f).match(/\.[^.]+$/)?.[0] || '').toLowerCase();
  const decode = v => {try{return decodeURIComponent(v);}catch{return v;}};
  const compare = new Intl.Collator(undefined,{numeric:true,sensitivity:'base'}).compare;

  // The service owns classification. Only old indices and chat links need this fallback.
  function groupOf(file) {
    if(Object.hasOwn(groups,file.output_group)) return file.output_group;
    const name=basename(file).toLowerCase();
    if(/\.(?:gcode(?:\.3mf)?|bgcode|gco)$/.test(name))return 'fabrication';
    if(/^(?:manifest|events|input|result|session|index)\.json$/.test(name))return 'records';
    if(/\.(?:jsonl|log|yaml|yml|txt|ini|toml)$/.test(name))return 'records';
    if(/\.(?:pdf|docx?|html?|md|pptx)$/.test(name))return 'reports';
    if(/\.(?:mp4|webm|avi|mov|mkv|wav|m4v)$/.test(name))return 'media';
    if(/\.(?:stl|obj|step|stp|3mf|ply|glb|gltf|iges)$/.test(name))return 'geometry';
    if(file.preview_kind==='image'||/\.(?:svg|png|jpe?g|webp|gif)$/.test(name))return 'figures';
    if(/\.(?:json|csv|tsv|parquet|npy|npz|h5|hdf5|xlsx?)$/.test(name))return 'data';
    return 'other';
  }
  function filterFiles(files, scope) {
    return files.filter(f => f.run_id === scope.run
      && (scope.loop === 'all' || f.loop_index != null && String(f.loop_index) === String(scope.loop))
      && (scope.agent === 'all' || owner(f.agent) === owner(scope.agent)));
  }
  function results(files, {folder='',group='all',query='',attempt='all',sort='cycle'}={}) {
    const words=query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const rows=files.filter(f=>{
      if(folder && !f.path.startsWith(folder+'/'))return false;
      if(group!=='all' && groupOf(f)!==group)return false;
      if(attempt!=='all' && String(f.attempt_index)!==String(attempt))return false;
      if(!words.length)return true;
      const haystack=[displayName(f), f.path, f.agent, f.specimen_id, f.execution_id].join(' ').toLowerCase();
      return words.every(word=>haystack.includes(word));
    });
    const recent=(a,b)=>(b.modified_at || 0)-(a.modified_at || 0);
    const byName=(a,b)=>compare(basename(a),basename(b));
    const byCycle=(a,b)=>(b.loop_index??-1)-(a.loop_index??-1)
      || (b.attempt_index??0)-(a.attempt_index??0)
      || Number(groupOf(a)==='records')-Number(groupOf(b)==='records');
    const order=({name:byName,size:(a,b)=>(b.size_bytes??-1)-(a.size_bytes??-1),modified:recent})[sort] || byCycle;
    return rows.sort((a,b)=>order(a,b)||byCycle(a,b)||recent(a,b)||byName(a,b)||compare(a.path,b.path));
  }
  function folders(files) {
    const nodes=new Map([['',{path:'',label:'Run folder',depth:0,count:files.length,children:false}]]);
    for(const file of files){
      let path='';
      for(const label of parent(file.path).split('/').filter(Boolean)){
        const node=nodes.get(path);
        node.children=true;
        path=path?path+'/'+label:label;
        if(!nodes.has(path))nodes.set(path,{path,label,depth:node.depth+1,count:0,children:false});
        nodes.get(path).count++;
      }
    }
    return [...nodes.values()].sort((a,b)=>compare(a.path,b.path));
  }
  function safeUrl(value, run='', replay=false) {
    const url=String(value || '');
    if(/[\\\x00-\x1f#]/.test(url))return '';
    const pathname=url.split('?')[0];
    let decoded;
    try{decoded=decodeURIComponent(pathname);}catch{return '';}
    if(/[\\\x00-\x1f]/.test(decoded)||decoded.split('/').some(s=>s==='..'||s==='.'))return '';
    const review=pathname.match(/^\/api\/review\/([^/]+)\/(?:files|assets)\/.+/);
    if(replay && !review)return '';
    const match=review || pathname.match(/^\/api\/runs\/([^/]+)\/artifact-file\/.+/)
      || pathname.match(/^\/api\/planning\/artifacts\/([^/]+)\/.+/);
    if(match)return !run||decode(match[1])===run?url:'';
    if(!/^\/api\/artifacts\/.+/.test(pathname))return '';
    const id=decoded.slice('/api/artifacts/'.length);
    return !run||!id.includes('::')||id.startsWith(run+'::')?url:'';
  }
  function mergeReferences(indexed, messages) {
    const result=[...indexed],seen=new Set(indexed.map(f=>String(f.url||'').split('?')[0]));
    messages.forEach((msg,i)=>{
      const agent=owner(String(msg.role||'unknown').replace(/_ai$/,''));
      const loop=msg.loop_index ?? (Number(msg.cycle_index)>0?Number(msg.cycle_index)-1:null);
      const base={run_id:msg.run_id || '',agent,loop_index:loop,source_kind:'reference',archive_status:'Conversation reference',size_bytes:null};
      const visit=(value,prefix)=>{
        if(!value||typeof value!=='object')return;
        Object.entries(value).forEach(([key,v])=>{
          const url=typeof v==='string' && /url$/.test(key)?safeUrl(v,base.run_id):'';
          if(url&&!seen.has(url.split('?')[0])){
            seen.add(url.split('?')[0]);const name=decode(url.split('?')[0].split('/').pop()),suffix='.'+name.split('.').pop().toLowerCase();
            result.push({...base,run_id:base.run_id||decode(url.split('/')[url.startsWith('/api/planning/')?4:3]||''),name,path:`Linked references/${agent}/${i}/${prefix}/${name}`,url,download_url:url,suffix,
              preview_kind:/\.(png|svg|jpg|jpeg|webp|gif)$/.test(suffix)?'image':/\.(json|jsonl|csv|txt|log|md)$/.test(suffix)?'text':'download'});
          }else if(v&&typeof v==='object')visit(v,`${prefix}/${key}`);
        });
      };
      ['artifacts','artifact_pair','fem_artifacts','bo_result'].forEach(key=>visit(msg[key],key));
      if(msg.bo_result && Object.keys(msg.bo_result).length)result.push({...base,path:`Linked references/${agent}/${i}/BO results.json`,name:'BO results.json',suffix:'.json',inline_data:msg.bo_result,preview_kind:'text'});
    });
    return result;
  }
  function csvRows(text, limit=101) {
    const rows=[];let row=[],cell='',quoted=false;
    for(let i=0;i<text.length && rows.length<limit;i++) {
      const c=text[i];
      if(c==='"') {if(quoted && text[i+1]==='"'){cell+='"';i++;}else quoted=!quoted;}
      else if(c===',' && !quoted){row.push(cell);cell='';}
      else if((c==='\n'||c==='\r')&&!quoted){row.push(cell);rows.push(row);row=[];cell='';if(c==='\r'&&text[i+1]==='\n')i++;}
      else cell+=c;
    }
    if((cell || row.length) && rows.length<limit){row.push(cell);rows.push(row);}
    return rows;
  }
  const api={groups,owner,parent,displayName,suffix,groupOf,filterFiles,results,folders,safeUrl,mergeReferences,csvRows};
  if(typeof module!=='undefined')module.exports=api;else root.AX4LABArtifactCatalog=api;
})(typeof window!=='undefined'?window:this);
