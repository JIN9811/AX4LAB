/* Read-only projections. Planning owns event selection, the explorer owns files. */
(() => {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => (
    {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const label = value => String(value ?? '').replace(/[._-]+/g,' ').replace(/^./,s=>s.toUpperCase());
  const icons = {
    approval:'M9 4H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2h-3M9 2h6v5H9zM8 14l3 3 5-6',
    question:'M20 16a3 3 0 0 1-3 3H9l-6 3V6a3 3 0 0 1 3-3h11a3 3 0 0 1 3 3zM9.5 9a2.5 2.5 0 1 1 4 2l-1.5 1v.5M12 15v.1',
    warning:'M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3zM12 9v4m0 3v.2',
    error:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0zM12 7v6m0 3v.1',
    check:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0zM7.5 12l3 3 6-6',
    tool:'M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4M6 16v-4h12v4',
    handoff:'M3 3h7v7H3zM14 14h7v7h-7zM6 10v4a3 3 0 0 0 3 3h5',
    next:'M9 5l7 7-7 7',download:'M12 3v12m-5-5 5 5 5-5M3 16v5h18v-5',
    file:'M5 3h9l5 5v13H5zM14 3v6h5M9 13h6M9 17h5',
    geometry:'M12 2l9 5v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10',
    records:'M9 3H7a2 2 0 0 0-2 2v5l-2 2 2 2v5a2 2 0 0 0 2 2h2m6 0h2a2 2 0 0 0 2-2v-5l2-2-2-2V5a2 2 0 0 0-2-2h-2',
  };
  const icon = key => '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+(icons[key] || icons.file)+'"/></svg>';
  const empty = text => '<p class="vp-empty">'+esc(text)+'</p>';
  const sections = {'Selected event':'event', 'Recent activity':'activity', 'Event traces':'traces',
    Backend:'backend', 'Runtime alerts':'warning', 'Decision Register':'decisions'};
  const card = (title,body,extra='') => '<section class="vp-card"><div class="vp-heading"><strong>'+
    (window.AX4LABLiveCards?.headingIcon?.(sections[title] || 'timeline') || '')+esc(title)+'</strong>'+extra+'</div><div class="vp-list">'+body+'</div></section>';
  const time = event => {
    const raw = event.ts || event.timestamp;
    if (!raw) return '—';
    const date = new Date(raw);
    return Number.isFinite(date.getTime()) ? date.toLocaleTimeString('en-GB') : String(raw);
  };
  function describe(row,interactive=true) {
    const {event,kind,payload} = row;
    const title = label(event.event_type || event.type || 'Event');
    const state = label(event.status || payload.status || kind);
    const tone = /error|failed|blocked|fault/i.test(state) ? 'error'
      : /warning|recover|held|pending/i.test(state) ? 'warning'
      : /^(ok|done|success|complete|completed|succeeded)$/i.test(state) ? 'done' : 'info';
    return '<time>'+esc(time(event))+'</time><strong>'+esc(row.name)+'</strong><span>'+esc(title)+'</span>'+
      '<small data-tone="'+tone+'">'+esc(state)+'</small>'+(interactive ? icon('next') : '');
  }
  // Session updates can arrive while the operator is inspecting a trace.
  const last = new WeakMap();
  function mount(host,html) {
    if (last.get(host)===html) return;
    last.set(host,html);
    const opened = new Set([...host.querySelectorAll('details[open][data-ref]')].map(n=>n.dataset.ref));
    const scroll = host.scrollTop;
    host.innerHTML = html;
    for (const item of host.querySelectorAll('details[data-ref]')) if (opened.has(item.dataset.ref)) item.open=true;
    host.scrollTop = scroll;
  }
  function selected(row) {
    if (!row) return '';
    const {event,payload,key} = row;
    const buttons = [['open_report','Open report'],['ask_chat','Ask in chat'],['copy_trace','Copy trace'],
      ['open_backend','Open backend'],['replay_prep','Run node test']];
    return card('Selected event',
      '<div class="vp-entry">'+describe(row,false)+'</div>'+empty(event.message || payload.message || '')+
      '<div class="vp-actions">'+buttons.map(([action,name])=>
        '<button type="button" class="live-selected-event-action" data-event-action="'+action+'">'+name+'</button>').join('')+
      '</div>'+json('Event JSON',event,key));
  }
  function json(name, data, ref) {
    return '<details class="vp-json" data-ref="'+esc('json:'+ref)+'"><summary>'+esc(name)+'</summary><pre>'+
      esc(JSON.stringify(data,null,2))+'</pre></details>';
  }
  function backend(host,{events,focus,context,evidence,trace}) {
    const command = (key,text) => '<button type="button" class="vp-item" data-view-action="'+key+'">'+
      icon(key)+'<span>'+text+'</span>'+icon('next')+'</button>';
    const traces = events.map(row=>'<details class="vp-trace" data-ref="'+esc(row.key)+'">'+
      '<summary class="vp-entry">'+describe(row)+'</summary>'+trace(row.event)+
      json('Full event JSON',row.event,row.key)+'</details>').join('');
    mount(host,card('Backend', command('tool','MCP tool catalog')+command('handoff','Agent handoffs')+
      json('Runtime context',context,'context'))+selected(focus)+evidence+
      card('Event traces',traces || empty('No events for this agent yet. Traces appear when the agent starts work.')));
    host.onclick = event => {
      const action = event.target.closest('[data-view-action]')?.dataset.viewAction;
      if (action==='tool') document.getElementById('live-tool-catalog')?.click();
      if (action==='handoff') {
        const chat = document.getElementById('live-chat-page');
        if (chat?.hidden) document.getElementById('live-tab-chat')?.click();
        const tab = chat?.querySelector('[data-projection="harness"]');
        tab?.click();
        tab?.focus();
      }
    };
  }
  function timeline(host,{events,focus,filter,select,state}) {
    const feed = window.AX4LABWorkcellTiming?.mount(host, state) || host;
    const rows = events.map(row=>{
      const note = row.event.message || row.payload.message;
      return '<button type="button" class="vp-entry" data-event-key="'+esc(row.key)+'" data-agent-id="'+
        esc(row.agent)+'" aria-pressed="'+(row.key===focus?.key)+'">'+describe(row)+
        (note ? '<span class="vp-note">'+esc(note)+'</span>' : '')+'</button>';
    }).join('');
    const all = filter==='all';
    const reset = all ? '' : '<button type="button" data-view-action="reset">Show all</button>';
    mount(feed,selected(focus)+card(all?'Timeline':'Timeline · '+label(filter),rows ||
      empty(all ? 'No events yet. The first agent update will appear here.' : 'No events match this filter.'),reset));
    host.onclick = event => {
      const row = event.target.closest('[data-event-key]');
      if (row) select(row.dataset.eventKey,row.dataset.agentId);
      if (event.target.closest('[data-view-action="reset"]')) document.querySelector('[data-timeline-filter="all"]')?.click();
    };
  }
  function row(event,key,agent,name,kind,payload) {
    return event && {event,key,agent,name:name.replace(/ (?:Supervisor |Agent )?Module$/,'').replace(/ Agent$/,''),kind,payload};
  }
  // View preferences live only for this run. No extra polling or write path.
  let scopeId;
  const selections = new Map();
  function selection(run, section) {
    if (scopeId !== run) {
      scopeId = run;
      selections.clear();
    }
    if (!selections.has(section)) selections.set(section, {filter:"",page:0});
    return selections.get(section);
  }
  function choose(button) {
    const selected = selections.get(button.dataset.reviewGroup);
    if (!selected) return;
    if (button.dataset.reviewFilter != null) {
      selected.filter = button.dataset.reviewFilter;
      selected.page = 0;
    } else {
      selected.page += Number(button.dataset.reviewStep);
    }
  }
  function paged(run, section, title, filters, size, render, fallback, extra="") {
    const state = selection(run,section);
    const selected = filters.find(([name])=>name === state.filter) || filters[0];
    const rows = selected[1];
    const last = Math.max(0, Math.ceil(rows.length / size) - 1);
    state.page = Math.max(0,Math.min(last,state.page));
    const first = state.page*size;
    const group = `type="button" data-review-group="${section}"`;
    const tabs = filters.map(([name,items])=>
      `<button ${group} data-review-filter="${name}" aria-pressed="${selected[0]===name}">${name}<b>${items.length}</b></button>`).join("");
    const pages = last ? `<div class="review-pages">
      <span>${first+1}–${Math.min(first+size,rows.length)} of ${rows.length}</span>
      <button ${group} data-review-step="-1" aria-label="Previous ${title}" ${!state.page?"disabled":""}>Previous</button>
      <button ${group} data-review-step="1" aria-label="Next ${title}" ${state.page===last?"disabled":""}>Next</button></div>` : "";
    return `<div class="review-list"><div class="review-tabs" role="group" aria-label="Filter ${title}">${tabs}${extra}</div>
      <div class="review-rows">${rows.length ? rows.slice(first,first+size).map(render).join("") : empty(fallback)}</div>${pages}</div>`;
  }
  function decisionLine(row) {
    const source = label(row.stage || row.owner);
    const when = row.at && Number.isFinite(Date.parse(row.at)) ? new Date(row.at).toLocaleString('en-GB') : "";
    const brief = [source,row.cycle!=null ? 'Cycle '+row.cycle : "",when?.split(', ')[1]].filter(Boolean).join(" · ");
    const detail = [label(row.owner),when,row.id].filter(Boolean).join(" · ");
    const name = label(row.title) + (row.selected !== "" ? " → "+String(row.selected).replace(/^([a-z])/,c=>c.toUpperCase()) : "");
    return `<details class="review-detail" data-report-section-key="decision-${esc(row.key)}">
      <summary><span class="review-state" data-outcome="${row.kind}">${label(row.kind)}</span>
        <span><strong title="${esc(name)}">${esc(name)}</strong><small>${esc(brief)}</small></span>${icon("next")}</summary>
      <div><strong>${esc(name)}</strong>
        ${row.reason ? `<p>${esc(row.reason)}</p>` : ""}
        <small>${esc([label(row.outcome),detail].filter(Boolean).join(" · "))}</small></div>
      </details>`;
  }
  function decisions(rows,run,compact=false) {
    const filters = [['All',rows],...['pending','blocked','approved','info'].map(kind=>
      [label(kind),rows.filter(row=>row.kind===kind)])];
    const link = compact && rows.some(row=>row.kind==="pending" && row.owner==="operator")
      ? '<button type="button" class="review-attention" data-review-attention>Review approvals</button>' : '';
    return paged(run,compact?"register":"decisions","decisions",filters,compact?4:8,decisionLine,
      rows.length ? "No matching decisions." : "No decisions recorded for this run.",link);
  }
  function alertList(run,summary,render,kind) {
    const active = [...summary.unresolved,...summary.outside];
    const ordered = rows=>rows.slice().sort((a,b)=>
      Number(Boolean(b.snapshotHold || b.event_type==="workcell.held"))-Number(Boolean(a.snapshotHold || a.event_type==="workcell.held"))
      || Number(kind(b)==="error")-Number(kind(a)==="error")
      || (Date.parse(b.ts||b.timestamp)||0)-(Date.parse(a.ts||a.timestamp)||0));
    const filters = [["Active",ordered(active)],["Unread",ordered(summary.unread)],
      ["Errors",ordered(active.filter(e=>kind(e)==="error"))],
      ["Open",ordered(active.filter(e=>e.warningStatus==="open"))],
      ["Unconfirmed",ordered(active.filter(e=>e.warningStatus==="unconfirmed"))],
      ["Resolved",summary.resolved]];
    return paged(run,"alerts","alerts",filters,8,render,"No matching alerts.");
  }
  function attention({counts, summary, approvals, questions, recent, read, notices, scope,
                      run, entries, faultCard, kind}) {
    const metrics = [
      ['approval','Approvals',counts.approvals],
      ['question','Questions',counts.questions],
      ['warning','Unread warnings',counts.faults - counts.errors],
      ['error','Unread errors',counts.errors],
    ];
    const strip = '<dl class="att-counts" aria-label="Pending requests and unread alerts">' +
      metrics.map(([key,name,n])=>`<div data-tone="${n?key:'idle'}"><dt>${icon(key)}${name}</dt><dd>${n}</dd></div>`).join('') + '</dl>';
    const historyRow = (title, count, content, type) => {
      if (!count) return '';
      const row = `<span>${title}</span><span class="att-number">${count}</span>`;
      return `<details class="att-log" data-report-section-key="att-${type}"><summary>${row}${icon('next')}</summary>${content}</details>`;
    };
    const everythingRead = !counts.total && !summary.outsideOpen && !summary.unresolved.length;
    const current = summary.open + summary.outsideOpen;
    const report = !everythingRead && (current || summary.unknown)
      ? `<div class="att-clear att-active">${icon("warning")}<span>${current} open · ${summary.unknown} unconfirmed · ${summary.read.length} read</span></div>` : "";
    const inbox = everythingRead
      ? `<div class="att-clear">${icon('check')}<span>No pending requests or unread alerts.</span></div>`
      : '';
    const context = `<details class="att-log" data-report-section-key="att-scope">
        <summary><span>Alert details</span>${icon('next')}</summary>
        <p>${esc(scope)}</p>
        ${summary.outsideOpen ? `<p>${summary.outsideOpen} open outside the event window. These session records are included in Active and Open.</p>` : ''}
        <p>Marking an alert as read does not resolve it.</p>
      </details>`;
    const log = historyRow('Read · no resolution recorded',summary.read.length,read,'read') +
      historyRow('Resolved approvals',recent.count,recent.body,'approvals') + notices;
    const alarmQueue = faultCard && (summary.unresolved.length || summary.outsideOpen || summary.resolved.length)
      ? card("Runtime alerts",alertList(run,summary,faultCard,kind)) : "";
    return `<div class="ar-live-report-page live-report-page wb-attention">
        <section class="vp-card att-summary">${strip}${inbox}${report}</section>
        ${approvals || questions ? `<div class="ar-report-grid live-report-grid">${approvals}${questions}</div>` : ''}
        ${alarmQueue}
        ${entries ? card('Decision Register',decisions(entries,run)) : ''}
        ${card('Recent activity', log + context)}
      </div>`;
  }
  window.AX4LABLiveViews = {backend,timeline,row,attention,decisions,choose,resetAlerts:()=>selections.delete("alerts")};
})();
