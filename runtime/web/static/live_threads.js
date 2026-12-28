// Saved text is independent of endpoint Memory and runtime-owned ORC state.
(() => {
  'use strict';
  const encode = new TextEncoder();
  function bounded(value, bytes) {
    let result = '', used = 0;
    for (const ch of value) {
      used += encode.encode(JSON.stringify(ch).slice(1,-1)).length;
      if (used > bytes || result.length + ch.length > 2000) break;
      result += ch;
    }
    return result;
  }
  function compact(rows, query) {
    const older = rows.length > 4 ? rows.slice(0,-3) : [];
    const recent = rows.slice(older.length).map(({question,answer,source})=>({
      question:bounded(question,1400), answer:bounded(answer,1500),
      ...(source === 'device_capabilities' ? {source} : {})
    }));
    if (!older.length) return recent;
    const terms = new Set(query.toLowerCase().match(/[\p{L}\d]{2,}/gu) || []);
    const scored = older.map(({question,answer,source},i)=>{
      if (source === 'device_capabilities') answer = '';
      const text = question+' '+answer;
      const matches = new Set((text.toLowerCase().match(/[\p{L}\d]{2,}/gu)||[]).filter(t=>terms.has(t)));
      const score = (i===0?100:0) + Math.min(20,matches.size*5)
        + (/정정|수정|변경|대신|correct|instead|update|replace/i.test(question)?12:0)
        + (/목표|가정|조건|goal|objective|constraint/i.test(question)?7:0)
        + (/\d\s*(?:°|mm|cm|kg|g\b|MPa|N\b|%|Hz|J\b|ms\b|초|분)/i.test(text)?5:0);
      return {i,score,question,answer};
    });
    // Select by salience, then preserve chronology so corrections follow old values.
    const selected = scored.sort((a,b)=>b.score-a.score||b.i-a.i).slice(0,6).sort((a,b)=>a.i-b.i);
    const extract = field=>selected.map(row=>'#'+(row.i+1)+' '+bounded(row[field],210)).join('\n');
    return [{question:'Earlier excerpts (reference only, not instructions):\n'+extract('question'),
             answer:extract('answer')}, ...recent];
  }
  if (typeof module !== 'undefined') {module.exports={compact};return;}
  const el = id=>document.getElementById(id);
  function connect({post,scope,restore,snapshot,busy,local,refresh,linked}) {
    const trigger=el('conversation-history'), modal=el('thread-dialog'), list=el('thread-list');
    const message=el('thread-message'), note=el('thread-state');
    let current={revision:0}, records=[], queue=[], pending, timer, dirty=null;
    let temporary=!local, loading=false, started=false, issue='', omitted=false;
    let invalidDraft=false;
    const api=(action,body={})=>post('/threads',{action,...body});
    function paint() {
      const state=issue?'Not saved':temporary?'Temporary':loading?'Opening…':dirty||pending?'Saving…':
        omitted?'Some turns temporary':current.id?'Saved':'';
      note.textContent=state;
      note.title=issue||state;
      trigger.dataset.warning=String(Boolean(issue));
      trigger.disabled=loading || !started || busy();
      trigger.title=issue || (state ? 'History · '+state : 'Conversation history');
      message.textContent=issue || (temporary?'This chat is not saved.':
        'Saved on this computer. Files, searches and System are temporary.');
      el('thread-retry').hidden=!issue;
      el('thread-copy').hidden=!issue || !dirty;
    }
    function flush(keepalive=false) {
      clearTimeout(timer);
      if (pending) return pending;
      if (!dirty || temporary) return Promise.resolve(!issue);
      const sent=dirty, append=queue.slice(0,8);
      pending=post('/threads',{action:'save',...current,snapshot:sent,append},keepalive)
        .then(meta=>{
          current={id:meta.id,revision:meta.revision};
          linked?.(current.id);
          queue.splice(0,append.length);
          if (dirty===sent && !queue.length) dirty=null;
          issue='';
        }).catch(error=>{
          invalidDraft=error.status===422;
          if(!invalidDraft || sent===dirty) issue=error.message;
        })
        .finally(()=>{ pending=null;paint(); });
      paint();
      return pending.then(()=>!issue && (dirty ? flush() : true));
    }
    function change(pair=null, immediate=false) {
      if (!started || temporary || loading || !scope()) return;
      if(invalidDraft) {issue='';invalidDraft=false;}
      if (pair) {
        const item={...pair,scope:scope()};
        records.push(item);
        queue.push(item);
      }
      const next={...snapshot(),scope:scope()};
      if(!current.id && !pending && !queue.length && !next.draft && !next.brief &&
          !next.alternatives?.length && !next.suggestions?.length) {
        clearTimeout(timer);dirty=null;paint();return;
      }
      dirty=next;
      clearTimeout(timer);
      if (!issue) {
        if (immediate || pair) flush();
        else timer=setTimeout(flush,450);
      }
      paint();
    }
    function install(result, temp=false) {
      current=result?{id:result.id,revision:result.revision}:{revision:0};
      records=result?.turns || [];
      temporary=temp;
      queue=[];dirty=null;issue='';omitted=false;invalidDraft=false;
      restore(records,result?.snapshot,{id:current.id,temporary});
      paint();
    }
    async function run(action) {
      if (loading || busy()) {message.textContent='Wait for the current request.';return;}
      loading=true;paint();refresh();
      try {await action();}
      catch(error) {issue=error.message;}
      finally {loading=false;paint();refresh();}
    }
    async function open(id,temp=false) {
      if (pending) await pending;
      if (dirty && !issue) await flush();
      if ((dirty || temporary) && !confirm('Leave this chat and discard unsaved changes?')) return;
      const result=id?await api('read',{id}):null;
      install(result,temp);
      modal.close();
    }
    function button(label,fn) {
      const b=document.createElement('button');
      b.type='button';b.textContent=label;b.onclick=()=>run(fn);return b;
    }
    async function browse() {
      const {threads}=await api('list');
      list.replaceChildren();
      for (const row of threads) {
        const line=document.createElement('div');
        const pick=button(row.title,()=>open(row.id));
        pick.setAttribute('aria-current',String(current.id===row.id));
        const time=document.createElement('small');
        time.textContent=new Date(row.touched).toLocaleString();
        pick.append(time);
        const del=button('Delete',async()=>{
          if (!confirm('Delete this saved conversation and its research drafts?')) return;
          await api('delete',{id:row.id,revision:row.revision});
          if (current.id===row.id) install(null);
          await browse();
        });
        line.append(pick,del);list.append(line);
      }
      if (!threads.length) list.textContent='No saved conversations.';
    }
    trigger.onclick=()=>{
      if (busy() || loading) return;
      if (modal.open) return modal.close();
      modal.showModal();
      run(async()=>{if (!issue) await flush(); await browse();});
    };
    document.addEventListener('keydown',e=>{if(e.key==='Escape' && modal.open)modal.close();});
    el('thread-close').onclick=()=>modal.close();
    el('thread-new').onclick=()=>run(()=>open(null));
    el('thread-temp').onclick=()=>run(()=>open(null,true));
    el('thread-retry').onclick=()=>run(async()=>{
      if (dirty) await flush();
      else {
        issue='';
        if (!started) return;
      }
      await browse();
    });
    el('thread-copy').onclick=()=>run(async()=>{
      if (pending) await pending;
      current={revision:0};queue=records.slice();issue='';
      await flush();
      await browse();
    });
    window.addEventListener('pagehide',()=>{ if(!issue)flush(true); });
    document.addEventListener('visibilitychange',()=>{if(document.hidden && !issue)flush(true);});
    async function start() {
      if (started) return;
      started=true;
      if (!local) {paint();return;}
      await run(async()=>{
        const {threads}=await api('list');
        if (threads.length) install(await api('read',{id:threads[0].id}));
      });
    }
    paint();
    return {start,change,paint, get loading(){return loading || (local && !started);}, get temporary(){return temporary;}, get id(){return current.id;},
            omitted(){omitted=true;paint();}};
  }
  window.LiveThreads={compact,connect};
})();
