// Run-owned receipts only. Viewing or refreshing a report never submits work.
(() => {
  'use strict';
  const count = n => n == null ? '—' : Number(n).toLocaleString('en-US');
  const tokens = row => row.usage_calls ? count(row.prompt_tokens + row.completion_tokens) : '—';
  function outcome(row) {
    const results = row.owner_results || {};
    const total = Object.values(results).reduce((n,value)=>n+value,0);
    return total ? count(results.accepted || 0)+' / '+count(total) : '—';
  }
  function address(run,cycle) {
    return '/api/runs/'+encodeURIComponent(run)+'/agent-evaluation'+(cycle ? '?cycle='+encodeURIComponent(cycle) : '');
  }

  function mount(root, {node,actor,label,duration,read,group}) {
    if(!root) return;
    const [runs, cycles] = root.querySelectorAll('select');
    const refresh = root.querySelector('button');
    const results = root.querySelector('.eval-results');
    let current='', revision=0, listRevision=0, timer, dirty=false;
    const visible=()=>root.open && !root.closest('[hidden]');
    const time = ms => ms == null ? '—' : ms < 60000 ? duration(ms) :
      Math.floor(ms/60000)+'m '+Math.floor(ms%60000/1000)+'s';

    function render(report) {
      const total=report.totals;
      if(!total.tasks) {
        results.replaceChildren(node('p','activity-meta','No agent tasks for this selection.'));
        return;
      }
      const opened = new Set([...results.querySelectorAll('details[open]')].map(d=>d.dataset.agent));
      const summary=node('div','eval-stats');
      for(const [name,value] of [['Tasks',count(total.tasks)],['Native time',time(total.native_ms)],
          ['Tokens',tokens(total)],['Failed',count(total.failed)]]) {
        const stat=node('div');
        stat.append(node('small','',name),node('strong','',value));
        summary.append(stat);
      }
      const list=node('div','eval-list');
      const header=node('div','eval-columns');
      for(const name of ['Agent','Sessions','Native time'])header.append(node('span','',name));
      list.append(header);
      for(const row of report.agents) {
        const fold=group('','eval-agent');
        fold.dataset.agent=row.module_id;
        fold.open=opened.has(row.module_id);
        const title=fold.firstChild;
        title.className='eval-columns';
        title.append(actor(row.module_id),node('span','',count(row.native_sessions)),node('span','',time(row.native_ms)));
        const portion=total.native_ms ? row.native_ms/total.native_ms : 0;
        title.style.setProperty('--portion',100*portion+'%');
        const metrics=node('dl','eval-breakdown');
        function line(name,value) {
          metrics.append(node('dt','',name),node('dd','',value));
        }
        line('Completed / tasks', count(row.completed)+' / '+count(row.tasks));
        line('Owner accepted / reported',outcome(row));
        const checked=row.valid_proposals+row.invalid_proposals;
        if(checked)line('Valid tool proposals',count(row.valid_proposals)+' / '+count(checked));
        if(row.owner_results.deferred)line('Deferred',count(row.owner_results.deferred));
        if(row.owner_results.unsuccessful)line('Unsuccessful results',count(row.owner_results.unsuccessful));
        for(const k of ['failed','cancelled','interrupted','pending','native_errors','provider_errors']) {
          if(row[k])line(label(k),count(row[k]));
        }
        for(const [cause,n] of Object.entries(row.issues))line(label(cause)+' issues',count(n));
        if(row.recovery_attempts)line('Recovered',count(row.recoveries)+' / '+count(row.recovery_attempts));
        if(row.timed_roots)line('Task P50 / P95',time(row.p50_ms)+' / '+time(row.p95_ms));
        if(row.queue_ms!=null)line('Task queue',time(row.queue_ms));
        if(row.lease_wait_ms!=null)line('Model queue',time(row.lease_wait_ms));
        if(row.provider_calls!=null) {
          line('Model calls',count(row.provider_calls));
          line('Provider time',time(row.provider_ms));
          line('Input / output tokens',count(row.prompt_tokens)+' / '+count(row.completion_tokens));
          if(row.usage_calls!==row.provider_calls)line('Calls reporting usage',count(row.usage_calls)+' / '+count(row.provider_calls));
        }
        if(row.compared_inputs)line('Repeated text inputs',count(row.repeated_inputs)+' / '+count(row.compared_inputs));
        if(row.native_sessions)line('Warm worker uses',count(row.worker_reuses)+' / '+count(row.native_sessions));
        for(const [owner,n] of Object.entries(row.delegated_sessions))line('Delegated to '+label(owner),count(n));
        fold.append(metrics);
        list.append(fold);
      }
      const tip=node('small','activity-meta','Native time adds session durations, including overlapping work. A dash means no data.');
      results.replaceChildren(summary,list,tip);
    }
    async function update(manual=false) {
      clearTimeout(timer); timer=null;
      if(!visible()) { dirty=true; return; }
      dirty=false;
      const key=++revision, run=runs.value || current, cycle=cycles.value;
      refresh.disabled=false;
      if(!run) {
        results.textContent='No run selected.';
        return;
      }
      if(manual)results.replaceChildren(node('p','activity-meta','Reading agent receipts…'));
      refresh.disabled=true;
      try {
        const report=await read(address(run,cycle));
        if(key!==revision) return;
        if(report.run_id!==run || String(report.cycle || '')!==cycle) throw Error();
        const options=report.cycles.map(n=>new Option('Cycle '+n,String(n)));
        cycles.replaceChildren(new Option('All cycles',''),...options);
        cycles.value=cycle;
        render(report);
      } catch {
        if(key===revision)results.replaceChildren(node('p','activity-meta','Could not load agent receipts. Refresh to retry.'));
      } finally {
        if(key===revision) refresh.disabled=false;
      }
    }
    async function loadList() {
      const key=++listRevision;
      const data=await read('/api/harness/runs').catch(()=>null);
      if(key!==listRevision || !data)return;
      const selected=runs.value;
      runs.replaceChildren(new Option('Current run',''),
        ...data.runs.filter(id=>id!==current).map(id=>new Option(id,id)));
      if(data.runs.includes(selected) && selected!==current) runs.value=selected;
      else if(selected) choose();
    }
    function choose() {
      cycles.replaceChildren(new Option('All cycles',''));
      update(true);
    }
    runs.onchange=choose;
    cycles.onchange=()=>update(true);
    refresh.onclick=()=>{loadList();update();};
    root.ontoggle=()=>{if(root.open){loadList();update(true);}else {clearTimeout(timer);timer=null;}};
    return {
      set(run) {
        current=run || '';
        if(root.open)loadList();
        if(!runs.value)choose();
      },
      changed() {
        if(runs.value)return;
        dirty=true;
        if(visible() && !timer)timer=setTimeout(()=>{timer=null;update();},1500);
      },
      resume() {if(dirty && visible())update();}
    };
  }
  const api={mount,outcome,tokens,address};
  if(typeof module!=='undefined')module.exports=api;
  else window.AgentEvaluation=api;
})();
