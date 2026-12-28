// Live-only review. Editable text and read-only evidence have distinct file formats.
(() => {
  'use strict';
  const card = document.getElementById('orc-workspace');
  const brief = document.getElementById('orc-brief'), host = document.getElementById('orc-review');
  if (!card || !brief || !host || window.AX4LABReplay) return;
  const form = brief.querySelector('form');
  const field = key => form.elements.namedItem(key);
  const status = form.querySelector('[role=status]');
  const submit = form.querySelector('[type=submit]');
  const fields = ['goal', 'conditions', 'references', 'unknowns'];
  const values = () => Object.fromEntries(fields.map(k => [k, field(k).value]));
  const node = (tag, text, cls) => {
    const element = document.createElement(tag);
    if (cls) element.className = cls;
    if (text != null) element.textContent = text;
    if (tag === 'li' || tag === 'p' || cls === 'orc-value') window.LiveMath?.render(element);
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

  let scope, options, setupRevision, handoff, view, reviewKey, shelf = [];
  let surface = 'graph', submitting = false, anchor = null;
  const inlinePlanning = () => surface === 'orc' || (surface === 'chat' && window.LiveConversation?.unified);
  const toggle = document.getElementById('conversation-brief');
  const heading = card.querySelector('summary');
  const summary = heading.querySelector('small');
  const steps = form.querySelector('[data-plan-steps]');
  const questions = node('select');
  questions.dataset.chatQuestion = '';
  questions.setAttribute('aria-label', 'Use a chat message as the research question');
  questions.hidden = true;
  questions.add(new Option('Use a chat message…', '', true, true));
  steps.before(questions);
  const inline = document.getElementById('orc-inline-route');
  const openGraphFile = form.querySelector('[data-open-graph]');
  const graphInput = form.querySelector('[data-graph-file]');
  const progress = node('section',null,'erp-authored orc-route-progress');
  progress.setAttribute('role','status');
  progress.hidden = true;
  inline.before(progress);
  let preview, player, activity, runtimeKey;
  function clearPreview() {
    player?.disconnect();
    player = preview = null;
    inline.hidden = true;
    inline.replaceChildren();
  }
  function showPreview(graph, local = false, language, build, state) {
    const sequence = build?.map(({op,stage,source,target,when})=>[op,stage,source,target,when]);
    const signature = sequence && JSON.stringify(sequence);
    const live = activity === 'streaming_graph' && !local;
    const resume = live ? {live:true} : !local || state ? {latest:true}
      : signature && signature === preview?.signature && player?.position();
    clearPreview();
    preview = {graph, local, language, build, state, signature, resume};
    renderPreview();
  }
  function showEdits(build, state, title, local = false) {
    const nodes = new Map(), edges = [];
    for (const edit of build) {
      if (edit.op === 'add_node') nodes.set(edit.stage,{id:edit.stage,purpose:edit.purpose});
      else if (edit.op === 'connect') {
        for (const id of [edit.source,edit.target]) if (!nodes.has(id)) nodes.set(id,{id});
        edges.push(edit);
      }
    }
    showPreview({nodes:[...nodes.values()],edges,itinerary:[],title},local,null,build,state);
  }
  function renderPreview() {
    inline.hidden = !inlinePlanning() || (!preview && !!(activity || submitting));
    if (inline.hidden || !card.open || card.hidden) {
      player?.pause?.();
      return;
    }
    const binding = window.currentLiveRuntimeMap?.();
    if (player && runtimeKey === binding?.key) return;
    player?.disconnect();
    player = null;
    if (!binding) {
      inline.textContent = 'LangGraph Runtime Map · Waiting for the bound graph';
      return;
    }
    runtimeKey = binding.key;
    const {graph, local, language, build, state, resume} = preview || {};
    const head = node('header');
    head.append(node('strong','LangGraph Runtime Map'), node('small', binding.graph.id));
    const figure = node('div', null, 'erp-graph-inspector');
    if (!graph) {
      figure.hidden = true;
      const toggleMap = button('Show registered map',()=>{
        figure.hidden = !figure.hidden;
        toggleMap.textContent = figure.hidden ? 'Show registered map' : 'Hide registered map';
        toggleMap.setAttribute('aria-expanded',String(!figure.hidden));
        for (const control of head.querySelectorAll('[data-zoom]')) control.hidden = figure.hidden;
      });
      toggleMap.setAttribute('aria-expanded','false');
      head.append(toggleMap);
    }
    for (const [text,name,factor] of [['−','Zoom out',1/1.4],['Fit','Fit map',0],['+','Zoom in',1.4]]) {
      const control = button(text,()=>player?.zoom(factor));
      control.dataset.zoom = '';
      control.hidden = !graph;
      control.setAttribute('aria-label',name);
      head.append(control);
    }
    inline.replaceChildren(head,figure);
    if (graph) {
      const caption = node('div',null,'orc-proposal-label');
      caption.append(node('span',graph.title || 'Experiment route'),
        node('small',state || (local ? (build ? 'Local preview · Edit sequence' : 'Local preview · Reconstructed build')
          : 'Review only · Edit sequence')));
      if (local) caption.append(button('Close preview',()=>{ clearPreview(); renderPreview(); }));
      head.after(caption);
    }
    const ko = language === 'ko';
    player = window.ExperimentalRoutePlanning.mountAuthoredGraph(figure,graph || {nodes:[],edges:[],itinerary:[]},
      {runtime:binding.graph, build, resume, t:(en,kr)=>ko ? kr : en});
  }
  const savedShelf = node('div',null,'orc-shelf');
  brief.append(savedShelf);
  const changed = () => document.dispatchEvent(new Event('orc-text-change'));
  let planSteps = [], lastBrief = null, suggestions = [];
  function snapshot() {
    const alternatives = shelf.map(r => ({
      name:r.name, revision:r.revision, provider:r.provider, review_digest:r.review_digest,
      stage_path:r.stage_path, holds:r.holds, metrics:r.metrics.map(({metric,unit})=>({metric,unit})),
      clarifications:r.clarifications, author_ms:r.author_ms, validation_ms:r.validation_ms,
      conditions:r.conditions
    }));
    return {brief:handoff ? {...values(),steps:planSteps} : lastBrief, alternatives,suggestions};
  }
  function restore(snap, sameScope) {
    if (preview?.local) clearPreview();
    anchor = handoff = null;
    card.open = inlinePlanning() && (!!activity || !host.hidden);
    status.textContent = '';
    form.reset();
    lastBrief = sameScope ? snap?.brief : null;
    suggestions = sameScope ? (snap?.suggestions || []) : [];
    const log = document.getElementById('conversation-chat-log');
    for (const idea of suggestions) {
      const details = node('details',null,'thread-boundary');
      details.dataset.showSuggestion = '';
      details.append(node('summary','Saved suggestion · '+idea.goal));
      for (const k of fields) if(idea[k]) details.append(node('p',k+': '+idea[k]));
      for (const step of idea.steps) details.append(node('p',step));
      if(host.hidden) details.append(button('Use suggestion',()=>{
        if(!host.hidden || submitting) return;
        openBrief(idea);
        if(field('goal').value===idea.goal) {
          showSteps(idea.steps);
          suggestions = suggestions.filter(s=>s!==idea);
          details.remove();
          changed();
        }
      }));
      log.append(details);
    }
    shelf = (snap?.alternatives || []).map(r=>({...r,restored:true}));
    comparison(host.querySelector('.orc-shelf') || savedShelf);
    showSteps();
    if (lastBrief && host.hidden) {
      fields.forEach(k=>field(k).value=lastBrief[k]);
      showSteps(lastBrief.steps);
      handoff = {scope,setup_revision:setupRevision};
      form.querySelector('[data-notice]').textContent = 'Restored text · Review the current setup before submitting.';
    }
    present();
  }

  function showSteps(items = []) {
    planSteps = items;
    steps.replaceChildren(...items.map(text => node('li', text)));
    steps.hidden = !items.length;
  }

  function present() {
    const reviewing = !host.hidden;
    const designing = inlinePlanning() && !!activity;
    progress.hidden = !designing;
    const reuse = host.querySelector('[data-reuse-text]');
    if(reuse) reuse.hidden=!lastBrief || Boolean(handoff);
    brief.hidden = !handoff && (reviewing || designing);
    card.hidden = surface === 'system' || (surface !== 'graph' && !handoff && !reviewing && !designing);
    toggle.hidden = surface === 'system';
    toggle.disabled = !scope;
    toggle.textContent = designing ? 'Planning…' : reviewing && !handoff ? 'ORC review' : 'Research brief';
    toggle.setAttribute('aria-expanded', String(!card.hidden && card.open));
    heading.querySelector('span').textContent = steps.hidden ? toggle.textContent : 'ORC plan · proposed';
    const preview = handoff ? field('goal').value.trim() || 'Draft' : host.querySelector('strong')?.textContent;
    summary.textContent = submitting || card.open ? '' : preview || '';
    submit.disabled = submitting || !options?.available || !scope;
    fields.forEach(key => field(key).readOnly = submitting);
    questions.disabled = submitting;
    form.querySelector('[data-import]').disabled = submitting;
    openGraphFile.hidden = !inlinePlanning() || reviewing;
    openGraphFile.disabled = submitting || designing;
    renderPreview();
    form.querySelector('[data-destination]').textContent = options?.available
      ? 'Planning  ·  ' + options.model : 'Waiting for the Live endpoint.';
  }

  // One workspace, never copies of the form, verification results or comparison shelf.
  function place(next) {
    if (next === 'graph' && surface !== next && !host.hidden) card.open = true;
    surface = next;
    const container = next === 'chat' ? document.getElementById('conversation-chat-log')
      : next === 'orc' ? document.getElementById('planning-chat-log')
      : document.getElementById('orc-graph-slot');
    if (container !== card.parentElement) {
      if (inlinePlanning() && (activity || !host.hidden) && !handoff) card.open = true;
      if (anchor?.parentElement === container) anchor.after(card);
      else container.append(card);
      if (inlinePlanning() && card.open) scrollToReview();
    }
    present();
  }

  function sync(next, target) {
    if (JSON.stringify(scope) !== JSON.stringify(next)) {
      clearPreview();
      activity = null;
      scope = next;
      shelf = [];
      lastBrief = null;
      suggestions = [];
      savedShelf.replaceChildren();
      anchor = null;
      handoff = view = reviewKey = setupRevision = null;
      card.open = submitting = false;
      window.ExperimentRecipes?.reset();
      form.reset();
      showSteps();
      status.textContent = '';
      host.hidden = true;
      host.replaceChildren();
    }
    options = target;
    present();
  }

  function scrollToReview() {
    requestAnimationFrame(()=>{
      if (!inlinePlanning() || card.hidden || !card.open) return;
      card.scrollIntoView({block:'start'});
      const shell = inline.querySelector('.langgraph-shell');
      const thread = card.parentElement;
      if (shell && !inline.hidden && !shell.closest('[hidden]')) {
        const overflow = shell.getBoundingClientRect().bottom - thread.getBoundingClientRect().bottom;
        if (overflow > 0) thread.scrollTop += overflow + 8;
      }
    });
  }
  function reveal() {
    card.open = true;
    present();
    card.scrollTop = 0;
    card.scrollIntoView({block:card.offsetHeight > card.parentElement.clientHeight ? 'start' : 'nearest'});
    (brief.hidden ? heading : field('goal')).focus({preventScroll:true});
  }
  function openBrief(seed = {}, parent = null) {
    if (submitting || activity) return reveal();
    if (handoff && (parent || seed.goal && seed.goal !== field('goal').value)) {
      if (Object.values(values()).some(Boolean) && !confirm('Replace the brief you are editing?')) return reveal();
      handoff = null;
    }
    if (!handoff && (host.hidden || parent)) {
      handoff = {scope, setup_revision:setupRevision, parent};
      form.reset();
      showSteps();
      fields.forEach(k => field(k).value = seed[k] || '');
      status.textContent = '';
      form.querySelector('[data-notice]').textContent = parent
        ? 'This replaces the active draft. Keep the previous review first. No approval carries over.'
        : 'Only these fields go to ORC. No run will start.';
      if (Object.values(values()).some(Boolean)) changed();
    }
    reveal();
  }
  // A tool can only offer text. It cannot issue a planning request or acquire focus.
  function suggest(reply, data, insert) {
    if (!scope || !reply.isConnected) return;
    const target = scope;
    if (data.kind === 'clarify' && fields.includes(data.missing)) {
      const box = node('div');
      box.dataset.chatClarify = '';
      const title = field(data.missing).closest('label').firstChild.textContent.trim();
      const label = node('label', title);
      const input = node('textarea');
      input.rows = 2;
      input.maxLength = field(data.missing).maxLength;
      label.append(input);
      const add = button('Add to message', () => {
        if (!input.value.trim() || target !== scope) return;
        if (insert(title + ': ' + input.value.trim())) box.remove();
        else feedback.textContent = 'Check the message length or wait for the current reply.';
      });
      const feedback = node('small');
      feedback.setAttribute('role','status');
      box.append(label, add, feedback);
      reply.append(box);
      return;
    }
    if (!['brief','plan'].includes(data.kind) || !data.goal) return;
    const show = () => {
      if (scope !== target || !reply.isConnected || surface !== 'chat' || submitting || !host.hidden) return;
      if (handoff && !handoff.suggested && !confirm('Replace the brief you are editing?')) return;
      handoff = {scope, setup_revision:setupRevision, parent:null, suggested:true};
      anchor = reply;
      anchor.after(card);
      fields.forEach(k => field(k).value = data[k] || '');
      showSteps(data.kind === 'plan' ? data.steps : []);
      changed();
      status.textContent = '';
      form.querySelector('[data-notice]').textContent = 'Only these fields go to ORC. No run will start.';
      card.open = true;
      present();
    };
    if (surface === 'chat' && !submitting && host.hidden && (!handoff || handoff.suggested && card.open)) {
      show();
    } else {
      const idea = {...Object.fromEntries(fields.map(k=>[k,data[k]||''])),steps:data.steps||[]};
      suggestions = [...suggestions.slice(-5),idea];
      changed();
      const details = node('details');
      details.dataset.showSuggestion = '';
      details.append(node('summary', data.kind === 'plan' ? 'Suggested ORC plan' : 'Suggested research brief'));
      for (const k of fields) if (data[k]) details.append(node('p', field(k).closest('label').firstChild.textContent + ': ' + data[k]));
      for (const step of data.steps || []) details.append(node('p', step));
      if (host.hidden && !submitting) details.append(button('Use suggestion', () => {
        show();
        if (anchor === reply) {
          suggestions = suggestions.filter(s=>s!==idea);
          changed();
          reveal();
        }
      }));
      reply.append(details);
    }
  }
  // Keep the picker in the shared brief and out of the submitted fields.
  function clearQuestions() {
    questions.length = 1;
    questions.hidden = true;
  }
  function addQuestion(text) {
    if (!text) return;
    const label = text.replace(/\s+/g, ' ');
    questions.add(new Option(label.length > 90 ? label.slice(0, 89) + '…' : label, text), 1);
    questions.hidden = false;
  }
  questions.onchange = () => {
    const text = questions.value, goal = field('goal');
    questions.selectedIndex = 0;
    if (!text || submitting || text === goal.value) return;
    if (goal.value.trim() && !confirm('Replace the research question you are editing?')) return;
    goal.value = text;
    goal.dispatchEvent(new Event('input', {bubbles:true}));
    goal.focus();
  };
  toggle.onclick = () => {
    if (card.open && !card.hidden) card.open = false;
    else openBrief();
  };
  heading.onclick = event => {
    if (!card.open) {
      event.preventDefault();
      openBrief();
    }
  };
  card.ontoggle = present;
  card.onkeydown = event => {
    if (event.key === 'Escape') {
      card.open = false;
      heading.focus();
    }
  };
  form.oninput = event => {
    if (event.target === questions || event.target.type === 'file') return;
    if (preview?.local && preview.state) clearPreview();
    if (handoff) handoff.suggested = false;
    changed();
    present();
  };
  document.getElementById('setup-brief').onclick = () => {
    window.LiveConversation.openOrc();
    openBrief();
  };
  function openGraph() {
    document.querySelector('#live-agent-binder-list [data-agent-id="orchestrator"]')?.click();
    window.setLiveView('graph');
    reveal();
  }
  form.querySelector('[data-save]').onclick = () => {
    if (confirm('Save the four fields as plain text in a local file?')) {
      download('research-brief.json', {schema:'ax4lab.brief.v1', ...values()});
    }
  };
  const file = form.querySelector('[data-file]');
  // File previews never become a draft, a message, a saved brief or a review token.
  async function previewEdits({title,nodes,edges,program_digest}) {
    // StateGraph also includes fixed roles. Only capabilities have add_node edits.
    // v1 stores nodes and edges separately. Do not claim the original order for
    // interleaved programs, or use this consistency check as authentication.
    if (!globalThis.crypto?.subtle || !/^[a-f0-9]{64}$/.test(program_digest)) return;
    const actions = [
      ...nodes.filter(n=>n.role === 'capability').map(n=>({op:'add_node',stage:n.id,purpose:n.purpose})),
      ...edges.map(({source,target,reason,when,default_route})=>({op:'connect',source,target,reason,when,default_route}))
    ];
    if (actions.length > 96) return;
    // Same sorted ASCII JSON as approval_binding.fingerprint, including UTF-16 surrogate pairs.
    const keys = ['actions','default_route','op','purpose','reason','source','stage','target','title','when'];
    const canonical = JSON.stringify({title,actions},keys).replace(/[\x7f-\uffff]/g,
      c=>'\\u'+c.charCodeAt(0).toString(16).padStart(4,'0'));
    const hash = await crypto.subtle.digest('SHA-256',new TextEncoder().encode(canonical));
    const hex = Array.from(new Uint8Array(hash),x=>x.toString(16).padStart(2,'0')).join('');
    if (hex === program_digest) return actions;
  }
  openGraphFile.onclick = () => graphInput.click();
  graphInput.onchange = async () => {
    const selected = graphInput.files[0], ticket = handoff;
    graphInput.value = '';
    if (!selected || !ticket) return;
    const valid = () => handoff === ticket && inlinePlanning() && card.open && host.hidden && !submitting;
    try {
      if (selected.size > 262144) throw Error();
      const graph = JSON.parse(await selected.text());
      if (!valid()) return;
      const {nodes, edges, itinerary} = graph;
      const text = (value, limit) => typeof value === 'string' && value.length <= limit;
      if (graph.schema_version !== 'agent_route_preview.v1' || graph.compiler !== 'langgraph.StateGraph'
          || graph.execution_enabled !== false || !text(graph.title,256)
          || !Array.isArray(nodes) || !nodes.length || nodes.length > 64
          || !Array.isArray(edges) || !edges.length || edges.length > 256
          || !Array.isArray(itinerary) || !itinerary.length || itinerary.length > 128) throw Error();
      const ids = new Set(nodes.map(n=>n.id));
      if (ids.size !== nodes.length || !nodes.every(n=>text(n.id,80) && /^[\w.-]+$/.test(n.id) && text(n.purpose ?? '',2000))
          || !edges.every(e=>ids.has(e.source) && ids.has(e.target) && text(e.reason ?? '',2000) && text(e.when ?? '',256))
          || !itinerary.every((id,i)=>ids.has(id) && (!i || edges.some(e=>e.source === itinerary[i-1] && e.target === id)))) throw Error();
      const build = await previewEdits(graph);
      if (!valid()) return;
      showPreview(graph,true,null,build);
      scrollToReview();
    } catch {
      if (valid()) status.textContent = 'Select a read-only AX4LAB LangGraph preview file.';
    }
  };
  form.querySelector('[data-import]').onclick = () => file.click();
  file.onchange = async () => {
    const selection = handoff, input = file.files[0];
    file.value = '';
    if (!input) return;
    try {
      if (input.size > 24000) throw Error();
      const data = JSON.parse(await input.text());
      if (handoff !== selection || !card.open || card.hidden || submitting) return;
      if (data.schema !== 'ax4lab.brief.v1' || Object.keys(data).length !== 5 ||
          !fields.every(k => typeof data[k] === 'string' && data[k].length <= field(k).maxLength)) throw Error();
      if (preview?.local) clearPreview();
      fields.forEach(k => field(k).value = data[k]);
      handoff.suggested = false;
      showSteps();
      present();
      status.textContent = 'Loaded text only. Verify all values before submitting.';
      changed();
    } catch { status.textContent = 'Select an AX4LAB brief, not a saved review.'; }
  };
  form.onsubmit = async event => {
    event.preventDefault();
    const ticket = handoff;
    if (submit.disabled || !ticket || ticket.scope !== scope) return;
    if (!Number.isInteger(setupRevision) || ticket.setup_revision !== setupRevision) {
      ticket.setup_revision = setupRevision;
      status.textContent = 'Setup changed or unavailable. Review it before submitting again.'; return;
    }
    if (preview?.local) clearPreview();
    submitting = true;
    ticket.edits = null;
    if (surface === 'chat') window.LiveConversation?.openOrc();
    present();
    status.textContent = 'ORC is designing the route…';
    try {
      const response = await post('brief', {...ticket.scope, setup_revision:ticket.setup_revision,
        ...values(), confirmed:true, ...ticket.parent});
      if (ticket !== handoff) return;
      if (response.session?.state?.run_id !== scope.run_id || response.session.planning_session_id !== scope.session_id)
        throw Error('Session changed. Check ORC.');
      await window.refreshPlanningState({force:true});
      if (ticket !== handoff) return;
      if (host.hidden || view?.digest !== response.session.state.pending_request?.request?.draft?.digest)
        throw Error('Check ORC for the latest draft before retrying.');
      lastBrief = {...values(), steps:planSteps};
      handoff = null;
      form.reset();
      showSteps();
      status.textContent = '';
      if (card.open && !card.hidden) reveal();
    } catch (error) {
      if (ticket === handoff) {
        status.textContent = error.message;
        // A finished event may precede a rejected HTTP response. Keep only
        // the transient topology for this submission, never a review token.
        if (ticket.edits && host.hidden && ticket.setup_revision === setupRevision) {
          showEdits(ticket.edits,'Unconfirmed · Preview only','ORC',true);
          scrollToReview();
        }
      }
    } finally {
      delete ticket.edits;
      if (scope === ticket.scope) {
        submitting = false;
        present();
      }
    }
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
    return [r.name, r.provider || '—', r.stage_path.join(' → ') || '—', r.conditions.join('; ') || '—', measures(r), r.clarifications,
      ms(r.author_ms), ms(r.validation_ms), r.holds.join(', ') || 'None'];
  }
  const columns = ['Plan','Provider','Stages','Conditions','Metrics','Replies','Author','Check','Holds'];
  function comparison(target) {
    target.replaceChildren();
    if (!shelf.length) return;
    const matched = shelf.every(r => !r.imported && !r.restored && r.task_digest && r.package_digest && r.conditions_digest &&
      r.conditions_digest === shelf[0].conditions_digest && r.task_digest === shelf[0].task_digest &&
      r.package_digest === shelf[0].package_digest && !r.holds.some(h =>
        ['setup_changed','capabilities_changed','evidence_changed','legacy_contract','safety_state'].includes(h)));
    const label = shelf.length < 2 ? 'Saved review · Recheck before use' : matched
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
      name.oninput = () => { r.name = name.value.trim() || 'Revision '+r.revision; changed(); };
      const first = row.insertCell();
      if (r.restored) first.append(node('div','Restored · Revision '+r.revision));
      if (r.imported) first.append(node('div','Imported · Revision '+r.revision));
      first.append(name);
      for (const value of compareRows(r).slice(1)) row.insertCell().textContent = value;
      row.insertCell().append(button('Remove',()=>{shelf = shelf.filter(item => item !== r);comparison(target);changed();}));
    }
    const wrapper = node('div',null,'orc-table');
    wrapper.append(table);
    target.append(wrapper);
    if (shelf.length > 1) target.append(button('Export RPT',()=>{
      const line = values => '| '+values.map(v=>String(v).replace(/[^\p{L}\p{N} .,→_():—/-]/gu,' ')).join(' | ')+' |';
      const lines = ['# ORC · Planning comparison',new Date().toISOString(),'',label,
        'Review-only snapshots. Not an execution result or an approval. Times are observed per revision.',
        '',line(columns),line(columns.map(()=>'---')),...shelf.map(r=>line(compareRows(r))), '',
        '## Review identities',...shelf.map(r=>line([r.restored?'Restored':r.imported?'Unverified import':'Live review',r.name,r.review_digest]))];
      download('planning-RPT.md', lines.join('\n'));
    }));
  }
  function inspect(report, target) {
    report = {...report,conditions:report.setup.map(s=>s.field+': '+JSON.stringify(s.requested)+' '+s.units)};
    target.replaceChildren(node('p',summarize(report)));
    const next=node('div',null,'orc-controls');
    next.append(node('strong', report.holds.length?'On hold · Review required':'Checked · Ready for ORC review'));
    const links=new Map((report.operations||[]).map(s=>[s.stage,s.operation]));
    if(report.holds.some(h=>['installed_graph','operation_unbound','invalid_graph','capabilities_changed'].includes(h))){
      for(const stage of report.stage_path) if(!links.has(stage))links.set(stage,'');
    }
    for(const [stage,op] of links){
      const link=node('a','IDE · '+stage+(op?' / '+op:''),'orc-canvas-link');
      link.href='/ide?stage='+encodeURIComponent(stage);
      link.rel='noopener noreferrer';
      link.target='_blank';
      next.append(link);
    }
    if(report.setup.some(s=>s.status==='different') || report.holds.includes('setup_changed')){
      next.append(button('Check setup',()=>{
        document.querySelector('#live-agent-binder-list [data-agent-id="orchestrator"]')?.click();
        window.setLiveView('report');
        const panel=document.getElementById('live-experiment-setup-panel');
        panel.scrollIntoView({block:'nearest'});
        panel.focus();
      }));
    }
    if (report.rehearsal && window.ExperimentRecipes) {
      next.append(button('Try in rehearsal', () => window.ExperimentRecipes.open(report.rehearsal)));
    }
    target.append(next);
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
      changed();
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
      next.insertBefore(link,next.children[1]);
    }
    comparison(alternatives);
    next.scrollIntoView({block:'nearest'});
  }
  function render(state) {
    if (!scope || state.run_id !== scope.run_id || state.planning_session_id !== scope.session_id) return;
    setupRevision = state.setup?.revision;
    const pending = state.pending_request;
    const draft = pending?.purpose === 'route_design' && pending.request?.draft;
    const foreign = draft?.live_route_revision && draft.live_route_revision !== scope.route_revision;
    const stale = state.route_design_stale || draft?.setup_revision !== state.setup?.revision;
    const key = JSON.stringify([scope, state.run_id, state.planning_session_id, pending?.pending_id,
      draft?.digest, !!stale, state.route_design_activity, state.route_design_build, pending?.request?.reviewed_digest]);
    if (key === reviewKey) return;
    reviewKey = key;
    const current = view = {digest:draft?.digest};
    const wasStreaming = activity === 'streaming_graph';
    activity = state.route_design_activity === 'authoring_graph' && state.route_design_build?.length
      ? 'revising_graph' : state.route_design_activity;
    if (activity) window.ExperimentalRoutePlanning.paintDesignProgress({activity,draft:{language:card.closest('[lang]')?.lang || 'en'}},progress);
    else progress.replaceChildren();
    host.replaceChildren();
    host.hidden = !draft || !!foreign || !!state.route_design_activity;
    if (host.hidden) {
      if (activity && state.route_design_build?.length) {
        if (submitting && handoff && !draft) handoff.edits = state.route_design_build;
        const status = activity === 'streaming_graph' ? 'Streaming · Draft only'
          : activity === 'repairing_contract' ? 'Repairing · Draft only' : 'Proposed edits · Not approved';
        showEdits(state.route_design_build,status,'ORC');
      } else if (!preview?.local || draft || activity) clearPreview();
      comparison(savedShelf);
      if (!handoff) card.open = inlinePlanning() && !!activity;
      present();
      if (inlinePlanning() && activity && !wasStreaming) scrollToReview();
      return;
    }
    savedShelf.replaceChildren();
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
    const graph = button('Open graph', openGraph);
    graph.classList.add('orc-open-graph');
    controls.append(title,check,graph);
    if (draft.authored_graph && !pending.request.edit_question && !stale) {
      async function packageAction(path, body) {
        const response = await fetch(path, {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
        const data = await response.json();
        if (!response.ok || data.ok === false) throw Error(typeof data.detail === "string" ? data.detail : "Recheck the current plan.");
        return data;
      }
      const save = button("Save as experiment", async () => {
        const name = prompt("Experiment name", draft.authored_graph.title || "Experiment");
        if (!name?.trim() || view !== current) return;
        save.disabled = true;
        try {
          const {experiment} = await packageAction("/api/experiments", {display_name:name.trim(),review:ref});
          if (view !== current) return;
          panel.replaceChildren(node("span",experiment.name+" · "+experiment.version+" · Review only "));
          for (const [label,href] of [["Run Control","/?review="+experiment.id],["Runtime IDE","/ide?graph="+experiment.id]]) {
            const link = node("a",label+" ↗ ");
            link.href = href; link.target = "_blank"; link.rel = "noopener";
            panel.append(link);
          }
        } catch (err) { if (view===current) panel.textContent=err.message; }
        finally { save.disabled=false; }
      });
      const setup = button("Propose Setup",async () => {
        if (view !== current || !confirm("Create Setup drafts from this review? Confirm values separately, then recheck the plan.")) return;
        setup.disabled=true;
        try {
          const data=await packageAction("/api/planning/setup/actions", {action:"propose_reviewed",session_id:ref.session_id,review_digest:ref.review_digest});
          if (view===current) panel.textContent=data.proposals.length+" draft(s) · Review Experimental Setup before revising the plan.";
          document.dispatchEvent(new Event("ax4lab:refresh-setup"));
        } catch (err) { if (view===current) panel.textContent=err.message; }
        finally { setup.disabled=false; }
      });
      controls.append(save,setup);
    }
    if (draft.kind === 'plan' && !pending.request.edit_question) {
      const reuse=button('Use saved brief',()=>{
        if (view!==current || !lastBrief || submitting || handoff) return;
        openBrief(lastBrief,{alternative_to:draft.digest,expected_pending_id:pending.pending_id});
        showSteps(lastBrief.steps);
        changed();
      });
      reuse.dataset.reuseText='';
      controls.append(reuse);
      controls.append(button('New alternative', ()=>{
        const formData = draft.brief_fields || {goal:original};
        openBrief(formData, {alternative_to:draft.digest,expected_pending_id:pending.pending_id});
      }));
    }
    host.append(controls);
    const repair = draft.inverse_design?.structured_review?.contract_repair;
    if (repair) host.append(node('small', repair.outcome === 'applied'
      ? 'Route repair verified · Review only' : 'Previous draft retained · Review required'));
    if (draft.summary) host.append(node('p', draft.summary));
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
        const conditions = r.conditions ?? [];
        if (!Array.isArray(conditions) || conditions.length>32 ||
            !conditions.every(s=>typeof s==='string' && s.length<=256) ||
            r.revision<0 || r.clarifications<0 ||
            ![r.author_ms,r.validation_ms].every(ms=>ms==null || Number.isSafeInteger(ms))) throw Error();
        shelf.push({...r, conditions, imported:true, restored:false, name:'Revision '+r.revision});
        changed();
        notice.textContent = 'Imported evidence is unverified.';
        comparison(alternatives);
      } catch { notice.textContent = 'Use a distinct review file. Up to six plans.'; }
    };
    controls.append(button('Compare file',()=>input.click()),input);
    host.append(panel,notice,alternatives);
    comparison(alternatives);
    const compiled = draft.authored_graph;
    const program = draft.inverse_design?.program || draft.ide_edit;
    if (compiled?.nodes?.length && compiled.edges && compiled.itinerary) {
      // Revalidation changes the review controls, not the connection under inspection.
      // A different proposal or runtime binding still mounts its own map.
      const mapKey = JSON.stringify([pending.pending_id,draft.digest,draft.language,compiled,program?.actions]);
      if (preview?.mapKey !== mapKey) {
        showPreview(compiled,false,draft.language,program?.actions);
        preview.mapKey = mapKey;
      }
    } else if (program?.actions?.length) showEdits(program.actions,'Uncompiled · Review only',program.title);
    else clearPreview();
    if ((surface === 'graph' || inlinePlanning()) && !handoff) card.open = true;
    present();
    if (inlinePlanning() && !handoff) scrollToReview();
  }
  function addSource(reply, citation) {
    if (!scope || submitting || !host.hidden) return 'Finish the current review first.';
    const refs = field('references');
    if (handoff && refs.value.split('\n').includes(citation)) return 'Already in the brief.';
    const next = [handoff && refs.value.trimEnd(),citation].filter(Boolean).join('\n');
    if (next.length > 600) return 'Shorten the references first (600 characters max).';
    anchor = reply;
    anchor.after(card);
    openBrief();
    refs.value = next;
    refs.dispatchEvent(new Event('input',{bubbles:true}));
    refs.focus();
    return '';
  }
  window.ORCReview = {addQuestion,clearQuestions,suggest,sync,render,place,addSource,snapshot,restore,refreshMap:renderPreview,get busy(){return submitting;}};
})();
