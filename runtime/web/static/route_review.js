// Live-only review. Editable text and read-only evidence have distinct file formats.
(() => {
  'use strict';
  const dialog = document.getElementById('orc-brief'), host = document.getElementById('orc-review');
  if (!dialog || !host || window.AX4LABReplay) return;
  const form = dialog.querySelector('form');
  const field = key => form.elements.namedItem(key);
  const status = form.querySelector('[role=status]');
  const submit = form.querySelector('[type=submit]');
  const fields = ['goal', 'conditions', 'references', 'unknowns'];
  const values = () => Object.fromEntries(fields.map(k => [k, field(k).value]));
  const node = (tag, text, cls) => {
    const element = document.createElement(tag);
    if (cls) element.className = cls;
    if (text != null) element.textContent = text;
    return element;
  };
  function button(title, action) {
    const b = node('button', title, 'orc-action');
    b.type = 'button';
    b.onclick = action;
    return b;
  }
  function download(name, data) {
    const markdown = typeof data === 'string';
    const url = URL.createObjectURL(new Blob([markdown ? data : JSON.stringify(data,null,2)],
      {type:markdown ? 'text/markdown' : 'application/json'}));
    const link = node('a');
    link.download = name;
    link.href = url;
    link.click();
    setTimeout(()=>URL.revokeObjectURL(url), 3000);
  }
  async function post(path, payload) {
    const response = await fetch('/api/planning/route-design/' + path, {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)
    });
    const data = await response.json();
    if (!response.ok || data.ok === false) {
      const msg = data.detail || data.message;
      throw new Error(typeof msg === 'string' ? msg : 'Review the current ORC session.');
    }
    return data;
  }

  let scope, options, latest, handoff, view, reviewKey, shelf = [];
  function sync(next, target, session) {
    if (JSON.stringify(scope) !== JSON.stringify(next)) {
      scope = next;
      shelf = [];
      handoff = view = reviewKey = null;
      dialog.close();
      form.reset();
      host.hidden = true;
      host.replaceChildren();
    }
    options = target;
    latest = session;
  }

  function openBrief(values, parent = null) {
    if (!scope || !options.available) return;
    handoff = {scope, setup_revision:latest.state.setup?.revision, parent};
    form.reset();
    fields.forEach(k => field(k).value = values[k] || '');
    status.textContent = '';
    form.querySelector('[data-destination]').textContent = 'ORC  /  ' + options.provider + '  ·  ' + options.model;
    form.querySelector('[data-notice]').textContent = parent
      ? 'This replaces the active draft. Keep the previous review first. No approval carries over.'
      : 'Only these fields enter the ORC record. No run will start.';
    submit.disabled = false;
    dialog.show();
    field('goal').focus();
  }
  function offer(container, text) {
    container.append(button('Plan with ORC', () => openBrief({goal:text})));
  }
  form.querySelector('[data-cancel]').onclick = () => dialog.close();
  dialog.onkeydown = event => { if (event.key === 'Escape') dialog.close(); };
  dialog.onclose = () => { if (!dialog.open) handoff = null; };
  form.querySelector('[data-save]').onclick = () => {
    if (confirm('Save the four fields as plain text in a local file?')) {
      download('research-brief.json', {schema:'ax4lab.brief.v1', ...values()});
    }
  };
  const file = form.querySelector('[data-file]');
  form.querySelector('[data-import]').onclick = () => file.click();
  file.onchange = async () => {
    const selection = handoff, input = file.files[0];
    file.value = '';
    if (!input) return;
    try {
      if (input.size > 24000) throw Error();
      const data = JSON.parse(await input.text());
      if (handoff !== selection || !dialog.open || submit.disabled) return;
      if (data.schema !== 'ax4lab.brief.v1' || Object.keys(data).length !== 5 ||
          !fields.every(k => typeof data[k] === 'string' && data[k].length <= field(k).maxLength)) throw Error();
      fields.forEach(k => field(k).value = data[k]);
      status.textContent = 'Loaded text only. Verify all values before submitting.';
    } catch { status.textContent = 'Select an AX4LAB brief, not a saved review.'; }
  };
  form.onsubmit = async event => {
    event.preventDefault();
    const ticket = handoff;
    if (submit.disabled || !ticket || ticket.scope !== scope) return;
    if (!Number.isInteger(ticket.setup_revision) || ticket.setup_revision !== latest.state.setup?.revision) {
      status.textContent = 'Setup is missing or changed. Reopen this brief.'; return;
    }
    submit.disabled = true;
    status.textContent = 'ORC is designing the route…';
    try {
      const response = await post('brief', {...ticket.scope, setup_revision:ticket.setup_revision,
        ...values(), confirmed:true, ...ticket.parent});
      if (ticket !== handoff || !dialog.open) return;
      if (response.session?.state?.run_id !== scope.run_id || response.session.planning_session_id !== scope.session_id)
        throw Error('Session changed. Check ORC.');
      dialog.close();
      document.querySelector('#live-agent-binder-list [data-agent-id="orchestrator"]')?.click();
      window.setLiveView('graph');
      await window.refreshPlanningState({force:true});
    } catch (error) {
      if (ticket === handoff) status.textContent = error.message;
    } finally { if (ticket === handoff) submit.disabled = false; }
  };

  const reasons = {
    safety_state:'Review is on hold. Check the current run and safety state.',
    clarification:'Answer the pending question in ORC.',
    invalid_graph:'Revise the proposed graph in ORC.',
    legacy_contract:'Request an independent draft with the current planning contract.',
    setup_changed:'Setup changed. Create a fresh draft.',
    evidence_changed:'Availability or evidence changed. Review the latest conditions.',
    capabilities_changed:'Capabilities changed. Check the active modules.',
    operation_unbound:'An operation has no installed dispatch binding.',
    science:'Resolve the measurement or protocol holds below.',
    installed_graph:'Installed graph differs. Inspect stage bindings in the IDE.'
  };
  const summarize = report => [
    'Revision ' + report.revision, report.provider, report.graph_compiled ? 'Graph compiled' : 'Graph not compiled',
    report.installed_match ? 'Installed match' : 'Not matched',
    ...report.holds.map(h => reasons[h] || h)
  ].filter(Boolean).join(' · ');
  const ms = value => Number.isFinite(value) ? value + ' ms' : '—';
  const measures = r => r.metrics.map(m => m.metric+' ('+m.unit+')').join(', ') || '—';
  function facts(target, title, rows) {
    const d = node('details');
    d.append(node('summary',title));
    for (const row of rows) d.append(node('div',row,'orc-value'));
    target.append(d);
  }
  function compareRows(r) {
    return [r.name, r.provider || '—', r.stage_path.join(' → ') || '—', measures(r), r.clarifications,
      ms(r.author_ms), ms(r.validation_ms), r.holds.join(', ') || 'None'];
  }
  const columns = ['Plan','Provider','Stages','Metrics','Replies','Author','Check','Holds'];
  function comparison(target) {
    target.replaceChildren();
    if (!shelf.length) return;
    const matched = shelf.every(r => !r.imported && r.task_digest && r.package_digest && r.conditions_digest &&
      r.conditions_digest === shelf[0].conditions_digest && r.task_digest === shelf[0].task_digest &&
      r.package_digest === shelf[0].package_digest && !r.holds.some(h =>
        ['setup_changed','capabilities_changed','evidence_changed','legacy_contract','safety_state'].includes(h)));
    const label = shelf.length < 2 ? 'One review saved for this session' : matched
      ? 'Matched brief, conditions and inputs' : 'Unverified or different conditions · descriptive comparison only';
    target.append(node('strong', label));
    const table = node('table');
    const head = table.createTHead().insertRow();
    for (const key of columns) head.append(node('th',key));
    const body = table.createTBody();
    for (const r of shelf) {
      const row = body.insertRow();
      const name = node('input');
      name.value = r.name;
      name.maxLength = 36;
      name.setAttribute('aria-label','Alternative name');
      name.oninput = () => { r.name = name.value.trim() || 'Revision '+r.revision; };
      const first = row.insertCell();
      if (r.imported) first.append(node('div','Imported · Revision '+r.revision));
      first.append(name);
      for (const value of compareRows(r).slice(1)) row.insertCell().textContent = value;
      row.insertCell().append(button('Remove',()=>{shelf = shelf.filter(item => item !== r);comparison(target);}));
    }
    const wrapper = node('div',null,'orc-table');
    wrapper.append(table);
    target.append(wrapper);
    if (shelf.length > 1) target.append(button('Export RPT',()=>{
      const line = values => '| '+values.map(v=>String(v).replace(/[^\p{L}\p{N} .,→_():—/-]/gu,' ')).join(' | ')+' |';
      const lines = ['# ORC · Planning comparison',new Date().toISOString(),'',label,
        'Review-only snapshots. Not an execution result or an approval. Times are observed per revision.',
        '',line(columns),line(columns.map(()=>'---')),...shelf.map(r=>line(compareRows(r))), '',
        '## Review identities',...shelf.map(r=>line([r.imported?'Unverified import':'Live review',r.name,r.review_digest]))];
      download('planning-RPT.md', lines.join('\n'));
    }));
  }
  function inspect(report, target) {
    target.replaceChildren(node('p',summarize(report)));
    target.append(node('small', 'Author '+ms(report.author_ms)+' · Check '+ms(report.validation_ms)+
      ' · '+(report.connections ?? '—')+' connections · '+(report.registered_skills ?? '—')+' skills'));
    facts(target, 'Setup · requested → owner readback', report.setup.length ? report.setup.map(row =>
      row.owner+' / '+row.field+': '+JSON.stringify(row.requested)+' → '+JSON.stringify(row.observed)+' '+
      row.units+' · '+row.status) : ['No comparable typed Setup values for this review.']);
    facts(target, 'Proposed measurements', [measures(report)]);
    const rows = Object.entries(report.capabilities);
    if (rows.length) facts(target,'Capabilities · '+rows.length+' stages',rows.map(([stage,c])=>
      stage+' / '+c.owner+' · '+c.operations.map(op=>op+' ('+(c.availability[op]?.status || 'unknown')+')').join(', ')+
      ' · Inputs: '+[...c.inputs,...c.evidence_inputs].join(', ')+' · Outputs: '+[...c.outputs,...c.evidence_outputs].join(', ')));
    const alternatives = host.querySelector('.orc-shelf');
    const keep = button('Keep alternative',()=>{
      const existing = shelf.findIndex(r=>r.review_digest===report.review_digest);
      if (existing !== -1) {
        shelf[existing] = {...report,name:shelf[existing].name};
      } else {
        if (shelf.length >= 6) { keep.textContent = 'Remove an alternative first'; return; }
        shelf.push({...report,name:'Revision '+report.revision});
      }
      comparison(alternatives);
    });
    target.append(button('Export review',()=>download('review-'+report.review_digest.slice(0,10)+'.json',
      {schema:'ax4lab.review.v1', ...report})), keep);
    if (report.graph_compiled && report.stage_path.some(stage=>report.capabilities[stage]?.owner)
        && report.holds.every(h=>['installed_graph','operation_unbound','science'].includes(h))
        && /^[a-f0-9]{64}$/.test(report.review_digest)) {
      const link=node('a','Preview in Live Canvas ↗','orc-canvas-link');
      link.href='/ide/live-canvas#review='+report.review_digest;
      link.target='_blank';
      link.rel='noopener noreferrer';
      target.append(link);
    }
    comparison(alternatives);
  }
  function render(state) {
    const pending = state.pending_request;
    const draft = pending?.purpose === 'route_design' && pending.request?.draft;
    const stale = state.route_design_stale || draft?.setup_revision !== state.setup?.revision;
    const key = JSON.stringify([scope, state.run_id, state.planning_session_id, pending?.pending_id,
      draft?.digest, !!stale, state.route_design_activity, pending?.request?.reviewed_digest]);
    if (key === reviewKey) return;
    reviewKey = key;
    const current = view = {};
    host.replaceChildren();
    host.hidden = !draft || !!state.route_design_activity || !scope ||
      state.run_id !== scope.run_id || state.planning_session_id !== scope.session_id;
    if (host.hidden) return;
    const brief = draft.planning_brief || {};
    const original = brief.initial_request || '';
    const controls = node('div',null,'orc-controls');
    const panel = node('div',null,'orc-check');
    panel.setAttribute('aria-live','polite');
    const title = node('strong','Revision '+draft.revision+(stale ? ' · Recheck required' : ' · Review only'));
    const ref = {session_id:state.planning_session_id,run_id:state.run_id,
      pending_id:pending.pending_id,review_digest:draft.digest};
    const check = button('Recheck', async ()=>{
      check.disabled = true;
      panel.textContent = 'Checking current bindings…';
      try {
        const report = await post('validate',ref);
        if (view !== current || report.review_digest !== draft.digest || report.execution_enabled !== false) return;
        inspect(report,panel);
      } catch (error) { if (view === current) panel.textContent = error.message; }
      finally { check.disabled = false; }
    });
    controls.append(title,check);
    if (draft.kind === 'plan' && !pending.request.edit_question) {
      controls.append(button('New alternative', ()=>{
        const formData = draft.brief_fields || {goal:original};
        openBrief(formData, {alternative_to:draft.digest,expected_pending_id:pending.pending_id});
      }));
    }
    host.append(controls);
    if (original) facts(host,'Operator brief',[original,...(brief.clarifications || []).map(row=>row.question+' → '+row.answer)]);
    if (pending.request.edit_question) host.append(node('p',pending.request.edit_question.question));
    const alternatives = node('div', null, 'orc-shelf');
    const input = node('input');
    input.type = 'file';
    input.accept = '.json,application/json';
    input.hidden = true;
    input.dataset.reviewFile = '';
    const notice = node('small');
    input.onchange = async () => {
      const selected = input.files[0];
      input.value = '';
      if (!selected) return;
      try {
        if (selected.size > 524288 || shelf.length >= 6) throw Error();
        const r = JSON.parse(await selected.text());
        if (view !== current) return;
        const names = a=>Array.isArray(a) && a.length<=64 && a.every(s=>typeof s==='string' && s.length<=128);
        if (r.schema !== 'ax4lab.review.v1' || r.execution_enabled !== false ||
            typeof r.review_digest !== 'string' || !/^[a-f0-9]{64}$/.test(r.review_digest) ||
            !Number.isSafeInteger(r.revision) || !Number.isSafeInteger(r.clarifications) ||
            !['openai','vllm',null].includes(r.provider) || !names(r.stage_path) || !names(r.holds) ||
            !Array.isArray(r.metrics) || r.metrics.length>4 || !r.metrics.every(m=>names([m.metric,m.unit])) ||
            shelf.some(item=>item.review_digest === r.review_digest)) throw Error();
        shelf.push({...r, imported:true, name:'Revision '+r.revision});
        notice.textContent = 'Imported evidence is unverified.';
        comparison(alternatives);
      } catch { notice.textContent = 'Use a distinct review file. Up to six plans.'; }
    };
    controls.append(button('Compare file',()=>input.click()),input);
    host.append(panel,notice,alternatives);
    comparison(alternatives);
  }
  window.ORCReview = {offer,sync,render};
})();
