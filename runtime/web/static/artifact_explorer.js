/* Read-only Live / Replay browser. Selection is scoped to one run-relative path. */
(function(root) {
  'use strict';
  const catalog = typeof module !== 'undefined' ? require('./artifact_catalog.js') : root.AX4LABArtifactCatalog;
  if(!catalog)return;
  const {groups,owner,parent,displayName,suffix,groupOf,filterFiles,results,folders,safeUrl,mergeReferences,csvRows}=catalog;
  const PAGE_SIZE=80;
  const esc = v => String(v ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const bytes = n => {
    if(n==null||!Number.isFinite(+n))return '—';
    const unit=n>=2**30?3:n>=2**20?2:n>=1024?1:0;
    return (n/1024**unit).toFixed(unit?1:0)+' '+['B','KB','MB','GB'][unit];
  };
  const paths={
    search:'M18 18l4 4M20 11a9 9 0 1 1-18 0 9 9 0 0 1 18 0',
    folder:'M3 5h7l2 3h9v12H3Z M3 11h18',refresh:'M21 4v6h-6M3 20v-6h6M4 9a8.5 8.5 0 0 1 16-1M20 15a8.5 8.5 0 0 1-16 1',
    close:'M6 6l12 12M6 18L18 6',all:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
    reports:'M5 3h9l5 5v13H5zM14 3v6h5M9 13h6M9 17h5',geometry:'M12 2l9 5v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10',
    figures:'M3 3h18v18H3zM3 17l6-6 4 4 3-3 5 5M16 7h.1',
    data:'M3 4h18v16H3zM3 9h18M3 14h18M10 9v11',
    records:'M4 5h2m4 0h10M4 12h2m4 0h10M4 19h2m4 0h10',
    media:'M3 5h18v14H3zM10 9l5 3-5 3z',fabrication:'M3 8l9-5 9 5-9 5zM3 12l9 5 9-5M3 16l9 5 9-5',
    export:'M12 3v12m-5-5 5 5 5-5M3 16v5h18v-5',next:'M9 5l7 7-7 7',prev:'M15 5l-7 7 7 7',
  };
  const icon=k=>`<svg aria-hidden="true" viewBox="0 0 24 24"><path d="${paths[k]||paths.reports}"/></svg>`;
  const options=(values,selected,label)=>values.map(v=>`<option value="${esc(v)}" ${v===selected?'selected':''}>${esc(label(v))}</option>`).join('');
  const button=(id,label,glyph,disabled=false)=>`<button type="button" data-ae-action="${id}" aria-label="${label}" title="${label}" ${disabled?'disabled':''}>${icon(glyph)}</button>`;
  const signature=f=>[f.path,f.url,f.download_url,f.size_bytes,f.modified_at,f.archive_status,f.execution_status,
    f.agent,f.loop_index,f.attempt_index,f.specimen_id,f.output_group,f.inline_data];
  const cycle=f=>f.loop_index==null?'Unassigned':'Cycle '+(Number(f.loop_index)+1);
  const sources={run:'Run file',invocation:'Invocation',derived:'Derived',snapshot:'Snapshot',stream:'Stream',reference:'Linked'};
  const modified=new Intl.DateTimeFormat(undefined,{year:'numeric',month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});

  class Explorer {
    constructor(host){
      this.host=host;
      this.files=[];
      this.scope={run:'',loop:'all',agent:'all'};
      this.ticket=0;
      this.reset();
      host.addEventListener('change',e=>this.change(e));
      host.addEventListener('click',e=>this.click(e));
      host.addEventListener('input',e=>{
        if(!e.target.matches('[data-ae-search]'))return;
        this.query=e.target.value;this.page=0;
        this.renderList();
      });
      host.addEventListener('keydown',e=>this.keys(e));
    }
    reset(){
      this.mode='outputs';this.group='all';this.folder=null;this.openFolders=new Set(['']);
      this.attempt='all';this.query='';this.sort='cycle';this.selected=null;this.page=0;
      this.previewRequest?.abort();
    }
    label(id){
      if(!id)return 'Unassigned';
      return (this.context.label?.(owner(id)) || id).replace(/ (?:Agent|Supervisor)(?: Module)?$/,'');
    }
    visible(){
      const scoped=filterFiles(this.files,this.scope);
      // Keep internal locks inspectable in Folders without counting them as results.
      return this.context.preferAgentOutputs && this.mode==='outputs'
        ? scoped.filter(file=>suffix(file)!=='.lock') : scoped;
    }
    update(context){
      this.context=context;
      const key=JSON.stringify([context.run,context.includeHistory?'all':context.loop,context.agent,!!context.readOnlyReplay]);
      if(key!==this.contextKey){
        this.contextKey=key;this.reset();this.error='';this.ticket++;this.indexRequest?.abort();
        this.scope={run:context.run,loop:context.includeHistory?'all':String(context.loop??'all'),agent:owner(context.agent)||'all'};
        this.signature=null;
        this.initialScope=!!context.preferAgentOutputs;
      }
      if(this.scope.run!==context.run)return;
      const files=context.files || [];
      const next=JSON.stringify([this.scope.run,context.artifactError,context.runs,files.map(signature)]);
      if(next===this.signature)return;
      this.signature=next;
      this.files=files;
      // Resolve the default once. Polls must not replace an operator's filter.
      if(this.initialScope && files.some(f=>f.run_id===context.run && suffix(f)!=='.lock')){
        if(!this.visible().length)this.scope.agent='all';
        this.initialScope=false;
      }
      this.render();
    }
    render(){
      const {scope,context,host}=this;
      const replay=context.readOnlyReplay;
      const runs=replay?[scope.run]:[...new Set([context.run,scope.run,...(context.runs||[])].filter(Boolean))];
      const items=this.files.filter(f=>f.run_id===scope.run);
      const values=(field,current,convert=String)=>{
        const set=new Set(items.filter(f=>f[field]!=null).map(f=>convert(f[field])));
        if(current!=='all')set.add(current);
        return [...set].sort((a,b)=>a.localeCompare(b,undefined,{numeric:true}));
      };
      const select=(field,label,content)=>`<label>${label}<select data-ae-scope="${field}">${content}</select></label>`;
      const attempts=values('attempt_index',this.attempt);
      const oldScroll=host.querySelector('.ae-table-scroll')?.scrollTop || 0;
      const oldNav=host.querySelector('.ae-nav-list')?.scrollTop || 0;
      const focus=host.contains(document.activeElement)?document.activeElement:null;
      const oldPreview=host.querySelector('.ae-preview');
      const previous=items.find(f=>f.path===this.selected);
      const retain=previous && oldPreview && this.previewKey===JSON.stringify(signature(previous));
      const notice=this.error || (replay && (context.artifactError || 'Replay · Session files can include later cycles.'));
      host.innerHTML=`<section class="artifact-explorer">
        <header class="ae-toolbar">
          ${select('run','Session',options(runs,scope.run,v=>v))}
          ${select('loop','Cycle','<option value="all">All cycles</option>'+options(values('loop_index',scope.loop),scope.loop,v=>'Cycle '+(Number(v)+1)))}
          ${select('agent','Agent','<option value="all">All agents</option>'+options(values('agent',scope.agent,owner),scope.agent,v=>this.label(v)))}
          ${attempts.some(v=>v!=='1')||this.attempt!=='all'?select('attempt','Attempt','<option value="all">All attempts</option>'+options(attempts,this.attempt,v=>'Attempt '+v)):''}
          <button type="button" data-ae-action="current" title="Restore current session and agent">Reset</button>
          ${replay?'':button('refresh','Refresh files','refresh',!scope.run)}
        </header>
        ${notice?`<div class="ae-status" role="status">${esc(notice)}</div>`:''}
        <div class="ae-layout">
          <nav class="ae-sidebar" aria-label="Browse files">
            <div class="ae-modes">${['outputs','folders'].map(mode=>`<button type="button" data-ae-mode="${mode}" aria-pressed="${this.mode===mode}">${mode==='outputs'?'Outputs':'Folders'}</button>`).join('')}</div>
            <div class="ae-nav-list"></div>
          </nav>
          <section class="ae-files" aria-label="Artifact files">
            <div class="ae-tools"><label class="ae-search">${icon('search')}<input type="search" data-ae-search aria-label="Search files" placeholder="Search files, paths or specimens" value="${esc(this.query)}"></label>
            <select data-ae-scope="sort" aria-label="Sort files">${options(['cycle','modified','name','size'],this.sort,v=>({cycle:'Latest cycle',modified:'Last modified',name:'File name',size:'Largest first'})[v])}</select>
            ${replay?'':button('export','Export filtered index (JSON)','export')}</div>
            <div class="ae-summary"></div><div class="ae-table-scroll"></div><div class="ae-pages"></div>
          </section>
          <section class="ae-preview" hidden aria-label="Artifact preview"></section>
        </div>
      </section>`;
      if(retain)host.querySelector('.ae-preview').replaceWith(oldPreview);
      this.renderList();
      host.querySelector('.ae-table-scroll').scrollTop=oldScroll;
      host.querySelector('.ae-nav-list').scrollTop=oldNav;
      if(focus&&!focus.isConnected){
        const target=[...host.querySelectorAll('input,select,button')].find(el=>JSON.stringify(el.dataset)===JSON.stringify(focus.dataset));
        target?.focus({preventScroll:true});
        if(target?.type==='search')target.setSelectionRange(focus.selectionStart,focus.selectionEnd);
      }
    }
    renderList(){
      const {host}=this;
      const filtered=results(this.visible(),{attempt:this.attempt,query:this.query,sort:this.sort});
      const counts=new Map();
      for(const f of filtered)counts.set(groupOf(f),(counts.get(groupOf(f))||0)+1);
      const nav=host.querySelector('.ae-nav-list');
      let title;
      if(this.mode==='outputs'){
        title=groups[this.group]||'All outputs';
        nav.innerHTML=Object.entries({all:'All outputs',...groups}).map(([k,label])=>{
          const count=k==='all'?filtered.length:counts.get(k)||0;
          if(!count && k!=='all' && k!==this.group)return '';
          return `<button type="button" data-ae-group="${k}" aria-pressed="${k===this.group}">${icon(k)}<span>${label}</span><small>${count}</small></button>`;
        }).join('');
        this.list=this.group==='all'?filtered:filtered.filter(f=>groupOf(f)===this.group);
      }else{
        const folder=this.folder||'';
        title=folder||'Run folder';
        const tree=folders(filtered);
        const expanded=new Set(['']);
        nav.innerHTML=tree.map(f=>{
          if(f.path && !expanded.has(parent(f.path)))return '';
          const open=this.openFolders.has(f.path);
          if(!open)expanded.delete(f.path);else expanded.add(f.path);
          return `<div class="ae-dir" style="padding-left:${f.depth*12}px">
            ${f.children?`<button type="button" data-ae-toggle="${esc(f.path)}" aria-label="Toggle ${esc(f.label)}" aria-expanded="${open}">${open?'▾':'▸'}</button>`:'<i></i>'}
            <button type="button" data-ae-folder="${esc(f.path)}" title="${esc(f.path)}" aria-pressed="${folder===f.path}">${icon('folder')}<span>${esc(f.label)}</span><small>${f.count}</small></button></div>`;
        }).join('');
        this.list=filtered.filter(f=>!folder||f.path.startsWith(folder+'/'));
      }

      const count=this.list.length;
      const total=this.list.reduce((n,f)=>n+(f.size_bytes||0),0);
      host.querySelector('.ae-summary').innerHTML=`<strong title="${esc(title)}">${esc(title)}</strong>
        <span aria-live="polite">${count} file${count===1?'':'s'}${total?' · '+bytes(total):''}</span>
        <button type="button" data-ae-action="all" title="Include all agents, cycles and unassigned files">All files</button>`;
      const save=host.querySelector('[data-ae-action="export"]');
      if(save)save.disabled=!count;
      const idx=this.list.findIndex(f=>f.path===this.selected);
      if(idx<0)this.close();
      else this.page=Math.floor(idx/PAGE_SIZE);
      this.renderPage();
      if(idx>=0 && host.querySelector('.ae-preview').hidden)this.preview(idx,false);
    }
    renderPage(){
      const {host,list}=this;
      const pages=Math.ceil(list.length/PAGE_SIZE);
      this.page=Math.max(0,Math.min(this.page,pages-1));
      const start=this.page*PAGE_SIZE;
      const table=host.querySelector('.ae-table-scroll');
      table.innerHTML=list.length?`<div class="ae-grid-head"><span>File</span><span>Cycle</span>
        <span class="ae-wide">Source</span><span class="ae-wide">Modified</span><span>Size</span></div>${list.slice(start,start+PAGE_SIZE).map((f,i)=>{
        const label=displayName(f);
        const details=[f.agent && this.label(f.agent),f.attempt_index && 'Attempt '+f.attempt_index,f.specimen_id].filter(Boolean);
        if(f.archive_status==='incomplete')details.push('Incomplete');
        if(f.source_kind==='reference')details.push('Linked');
        return `<button type="button" data-ae-file="${esc(f.path)}" data-index="${start+i}"
          aria-pressed="${f.path===this.selected}" title="${esc(f.path)}">
          <span class="ae-name"><span class="ae-kind" data-kind="${groupOf(f)}">${icon(groupOf(f))}</span>
          <span><strong>${esc(label)}</strong><small>${esc(details.join(' · '))}</small></span></span>
          <span>${esc(f.loop_index==null && this.context.preferAgentOutputs ? "—" : cycle(f))}</span>
          <span class="ae-wide">${esc(sources[f.source_kind]||'—')}</span>
          <span class="ae-wide">${f.modified_at?modified.format(f.modified_at*1000):'—'}</span>
          <span>${bytes(f.size_bytes)}</span></button>`;
      }).join('')}`:`<div class="ae-empty">${icon('folder')}<strong>${this.query?'No matching files':'No files in this selection'}</strong><button type="button" data-ae-action="all">Show all files in this session</button></div>`;
      host.querySelector('.ae-pages').innerHTML=pages>1?`${button('prev','Previous page','prev',!start)}<span>${start+1}–${Math.min(list.length,start+PAGE_SIZE)} of ${list.length}</span>${button('next','Next page','next',this.page+1===pages)}`:'';
    }
    change(event){
      const field=event.target.dataset.aeScope;
      if(!field)return;
      this.initialScope=false;
      const value=event.target.value;
      if(field==='sort'){
        this.sort=value;this.page=0;
        this.renderList();this.host.querySelector('.ae-table-scroll').scrollTop=0;
        return;
      }
      if(field==='run'){
        if(this.context.readOnlyReplay)return;
        this.reset();this.scope={run:value,loop:'all',agent:'all'};
        this.files=[];this.signature=null;
        return this.load();
      }
      if(field==='attempt')this.attempt=value;
      else {this.scope[field]=value;this.attempt='all';}
      this.folder=null;this.close();this.page=0;this.render();
      this.host.querySelector('.ae-table-scroll').scrollTop=0;
    }
    keys(event){
      if(event.key==='Escape' && this.selected){event.stopPropagation();this.close(true);return;}
      const file=event.target.closest('[data-ae-file]');
      if(!file||!['ArrowUp','ArrowDown'].includes(event.key))return;
      event.preventDefault();event.stopPropagation();
      const index=Number(file.dataset.index)+(event.key==='ArrowDown'?1:-1);
      if(!this.list[index])return;
      const page=Math.floor(index/PAGE_SIZE);
      if(page!==this.page){this.page=page;this.renderPage();}
      this.host.querySelector(`[data-index="${index}"]`)?.focus();
      if(this.selected)this.preview(index,false);
    }
    click(event){
      const el=event.target.closest('button');
      if(!el)return;
      const {aeFile,aeMode,aeGroup,aeToggle,aeFolder,aeAction:action}=el.dataset;
      if(aeFile!=null)return this.preview(Number(el.dataset.index));
      if(action==='close')return this.close(true);
      if(action==='refresh')return this.load();
      if(action==='export')return this.exportIndex();
      if(action==='current'){this.contextKey=null;return this.update(this.context);}
      if(action==='all'){
        this.initialScope=false;
        this.reset();this.scope.loop='all';this.scope.agent='all';
      }else if(aeMode){
        this.mode=aeMode;
      }else if(aeGroup){
        this.group=aeGroup;
      }else if(aeFolder!=null){
        this.folder=aeFolder;this.openFolders.add(aeFolder);
      }else if(aeToggle!=null){
        if(this.openFolders.has(aeToggle))this.openFolders.delete(aeToggle);
        else this.openFolders.add(aeToggle);
        return this.render();
      }else if(action==='prev'||action==='next'){
        this.close();
        this.page+=action==='next'?1:-1;
        this.renderPage();
        this.host.querySelector('.ae-table-scroll').scrollTop=0;
        this.host.querySelector('[data-ae-file]')?.focus();
        return;
      }else return;
      this.close();this.page=0;this.render();
      this.host.querySelector('.ae-table-scroll').scrollTop=0;
    }
    exportIndex(){
      if(this.context.readOnlyReplay||!this.list.length)return;
      const rows=this.list.map(f=>({
        path:f.path,output_group:groupOf(f),cycle:f.loop_index==null?null:Number(f.loop_index)+1,
        agent:f.agent??null,attempt:f.attempt_index??null,specimen_id:f.specimen_id??null,
        execution_id:f.execution_id??null,source_kind:f.source_kind??null,archive_status:f.archive_status??null,
        size_bytes:f.size_bytes??null,modified_at:f.modified_at??null
      }));
      const payload={schema:'ax4lab.output_index.v1',run_id:this.scope.run,files:rows};
      const blob=new Blob([JSON.stringify(payload,null,2)],{type:'application/json'});
      const link=document.createElement('a');
      link.href=URL.createObjectURL(blob);link.download=this.scope.run+'-outputs.json';
      link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    }
    async load(){
      if(this.context.readOnlyReplay)return;
      const ticket=++this.ticket,run=this.scope.run;
      this.indexRequest?.abort();
      this.indexRequest=new AbortController();
      this.error='Loading files…';this.render();
      try{
        const response=await fetch(`/api/runs/${encodeURIComponent(run)}/artifacts`,{signal:this.indexRequest.signal,cache:'no-store'});
        if(!response.ok)throw Error(`Files unavailable (HTTP ${response.status})`);
        const data=await response.json();
        if(ticket!==this.ticket || run!==this.scope.run)return;
        if(data.run_id!==run || !Array.isArray(data.artifacts))throw Error('Session changed. Reload the file list.');
        this.files=mergeReferences(data.artifacts,this.context.references||[]);
        this.error='';
      }catch(e){
        if(ticket!==this.ticket)return;
        this.error=e.message;
      }
      this.render();
    }
    close(restore=false){
      this.previewRequest?.abort();
      this.selected=null;this.previewKey=null;
      const panel=this.host.querySelector('.ae-preview');
      panel.hidden=true;
      panel.replaceChildren();
      const current=this.host.querySelector('[data-ae-file][aria-pressed="true"]');
      current?.setAttribute('aria-pressed','false');
      if(restore)current?.focus();
    }
    async preview(index,focus=true){
      const f=this.list[index],panel=this.host.querySelector('.ae-preview');
      if(!f||!panel)return;
      this.previewRequest?.abort();
      this.previewRequest=new AbortController();
      const {signal}=this.previewRequest;
      const link=value=>safeUrl(value,this.scope.run,this.context.readOnlyReplay);
      const url=link(f.url),download=link(f.download_url);
      this.selected=f.path;
      this.previewKey=JSON.stringify(signature(f));
      this.host.querySelectorAll('[data-ae-file]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.aeFile===f.path)));
      panel.hidden=false;
      const details=[['Path',f.path],['Specimen',f.specimen_id],['Source',f.source_kind],['Execution',f.execution_status],
        ['Archive',f.archive_status],['Modified',f.modified_at && new Date(f.modified_at*1000).toLocaleString()],
        ['Execution ID',f.execution_id]];
      panel.innerHTML=`<header><strong>${esc(displayName(f))}</strong>${button('close','Close preview','close')}</header>
        <div class="ae-meta">${esc([f.loop_index!=null && cycle(f),f.agent && this.label(f.agent),f.attempt_index && 'Attempt '+f.attempt_index,bytes(f.size_bytes)].filter(Boolean).join(' · '))}</div>
        <div class="ae-actions">${url?`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">Open original</a>`:''}
        ${download?`<a href="${esc(download)}" download>${icon('export')} Download</a>`:''}</div>
        <details><summary>File details</summary><dl>${details.filter(([,v])=>v!=null).map(([key,value])=>`<dt>${key}</dt><dd>${esc(value)}</dd>`).join('')}</dl></details>
        <div class="ae-preview-content" aria-live="polite"></div>`;
      if(focus && !this.host.querySelector('.ae-files').offsetWidth)panel.querySelector('button').focus();
      const content=panel.querySelector('.ae-preview-content');
      const showText=text=>{const pre=document.createElement('pre');pre.textContent=text;content.replaceChildren(pre);};
      if(f.inline_data){showText(JSON.stringify(f.inline_data,null,2));return;}
      if(!url){content.textContent='Preview unavailable for this source.';return;}
      if(f.preview_kind==='image'){
        const image=new Image();
        image.alt=displayName(f);
        image.onerror=()=>{if(!signal.aborted)content.textContent='Image unavailable. Check the original file.';};
        image.src=url;content.append(image);return;
      }
      if((f.preview_kind!=='text' && suffix(f)!=='.jsonl') || Number(f.size_bytes)>PREVIEW_LIMIT){
        content.textContent='Use Open original or Download for this file. Inline text previews are limited to 1 MiB.';
        return;
      }
      content.textContent='Loading preview…';
      try{
        const response=await fetch(url,{signal,cache:'no-store'});
        if(!response.ok)throw Error(`Preview unavailable (${response.status})`);
        let text=await readPreview(response);
        if(signal.aborted || !content.isConnected)return;
        if(suffix(f)==='.csv'){
          const rows=csvRows(text).map((row,i)=>{
            const tag=i?'td':'th';
            const cells=row.slice(0,40).map(c=>`<${tag}>${esc(c)}</${tag}>`);
            return `<tr>${cells.join('')}</tr>`;
          });
          content.innerHTML=`<p class="ae-meta">Preview: up to 100 data rows and 40 columns. Original unchanged.</p>
            <div class="ae-table-scroll"><table>${rows.join('')}</table></div>`;
          return;
        }
        if(suffix(f)==='.json'){
          try{text=JSON.stringify(JSON.parse(text),null,2);}
          catch{/* A file being written may have incomplete JSON. Show the original text. */}
        }
        showText(text);
      }catch(e){
        if(!signal.aborted && content.isConnected)content.textContent=String(e.message);
      }
    }
  }

  // The index can be stale for a growing stream. Bound the response itself too.
  const PREVIEW_LIMIT=1024*1024;
  async function readPreview(response){
    const reader=response.body.getReader(),decoder=new TextDecoder();
    let text='',size=0;
    try{
      while(true){
        const {done,value}=await reader.read();
        if(done)break;
        size+=value.byteLength;
        if(size>PREVIEW_LIMIT){
          await reader.cancel();
          throw Error('Preview exceeds 1 MiB. Open or download the original.');
        }
        text+=decoder.decode(value,{stream:true});
      }
      return text+decoder.decode();
    }finally{
      reader.releaseLock();
    }
  }
  const api={...catalog,Explorer};
  if(typeof module!=='undefined')module.exports=api;else root.AtrArtifactExplorer=api;
})(typeof window!=='undefined'?window:this);
