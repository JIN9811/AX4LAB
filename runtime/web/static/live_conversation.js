// Live keeps one inspector and one composer. Each owner still interprets its own request.
(() => {
  if (typeof module !== 'undefined') {module.exports={createSettings,currentDesign};return;}
  const settings = createSettings(post);
  window.addEventListener('pagehide', () => settings.invalidate());
  const el = id => document.getElementById(id);
  const page = el('live-chat-page');
  // A cached /live document may still contain only the legacy planning composer.
  if (!page || !window.createLiveAttachment || !el('conversation-target') || !window.LiveTurns) return;
  const slot = el('conversation-runtime');
  const shell = page.closest('main');
  const chatEntry = el('live-tab-chat');
  const editor = el('conversation-text');
  const source = el('conversation-source');
  const tools = el('conversation-options'), toolsToggle = el('conversation-options-toggle');
  function openTools(open) {
    if (!toolsToggle) return;
    tools.hidden = !open;
    toolsToggle.setAttribute('aria-expanded',String(open));
  }
  if (toolsToggle) {
    toolsToggle.onclick = () => openTools(tools.hidden);
    el('conversation-catalog').onclick = () => {
      openTools(false);
      toolsToggle.focus();
      el('live-tool-catalog').click();
    };
    document.addEventListener('pointerdown',event=>{
      if (!tools.hidden && !tools.contains(event.target) && !toolsToggle.contains(event.target)) openTools(false);
    });
    tools.addEventListener('focusout',event=>{
      if (event.relatedTarget && !tools.contains(event.relatedTarget) && event.relatedTarget !== toolsToggle) openTools(false);
    });
  }
  const publicKinds = ['web','papers','doi','read_paper'];
  const form = el('conversation-compose');
  const chip = el('live-chat-file-chip').cloneNode(true);
  for (const node of [chip, ...chip.querySelectorAll('[id]')]) node.id = node.id.replace(/^live-/, 'conversation-');
  form.prepend(chip);
  const files = window.createLiveAttachment('conversation');
  let mode = 'chat', active = false, atBottom = true, scope = null, chatOptions = {};
  const threads = {};
  const local = ['localhost','127.0.0.1','[::1]'].includes(location.hostname);
  const memoryButton = el('conversation-memory'), dialog = el('chat-memory-dialog');
  const toggle = el('chat-memory-switch'), preference = el('chat-memory-text');
  const memoryList = el('chat-memory-list'), memoryStatus = el('chat-memory-status');
  const changes = typeof BroadcastChannel === 'function' ? new BroadcastChannel('ax4lab-memory-changed') : null;
  let memoryRevision = '', memoryRequest = 0, changingMemory = false;
  let rememberDraft = null;
  const contextKey = () => scope && JSON.stringify([scope.session_id, scope.run_id, scope.route_revision, memoryRevision]);
  function restored(records, snap, meta) {
    resetThread();
    files.clear();
    source.value = '';
    const thread = threads.chat;
    const key = contextKey();
    // Keep a previous endpoint's transcript readable without presenting it as
    // the current run. Explicit history selections still open at the last turn.
    const archived = records.length && records.every(row => row.scope !== key);
    const previous = element('details','thread-boundary thread-previous');
    if (archived) {
      previous.open = el('thread-dialog').open;
      previous.append(element('summary','','Earlier chat · Read only'));
      thread.log.prepend(previous);
    }
    for (const row of records) {
      const user = entry(thread,'user',row.question);
      const reply = entry(thread,'reply',row.answer);
      replyHeader(reply,row.answer);
      if (row.scope === key) {
        window.ORCReview?.addQuestion(row.question);
        thread.restored.push({...row,user,reply});
        thread.history.push({question:row.question,answer:row.answer});
      } else if (archived) previous.append(user,reply);
      else reply.append(element('small','thread-boundary','Earlier session or endpoint · Display only'));
    }
    if (archived) thread.empty.hidden = false;
    if (snap?.scope === key) thread.draft = snap.draft;
    else if (snap?.draft) {
      const past=element('details','thread-boundary');
      past.append(element('summary','','Earlier draft · Display only'),element('p','',snap.draft));
      thread.log.append(past);
    }
    if (snap?.scope !== key && snap?.brief) {
      const past=element('details','thread-boundary');
      past.append(element('summary','','Earlier research brief · Display only'));
      for(const [k,v] of Object.entries(snap.brief)) if(v?.length)
        past.append(element('p','',k+': '+(Array.isArray(v)?v.join(' · '):v)));
      thread.log.append(past);
    }
    window.ORCReview?.restore?.(snap, snap?.scope === key);
    window.ORCReview?.place(active ? 'chat' : 'graph');
    editor.value = thread.draft;
    startJournal(!meta.id);
    update();
    thread.log.scrollTop = thread.log.scrollHeight;
  }
  const historyStore = window.LiveThreads.connect({
    post, scope:contextKey, local, restore:restored, refresh:update, linked:id=>journal?.remember(id),
    busy:()=>!!threads.chat?.pending || changingMemory || window.ORCReview?.busy,
    snapshot:()=>({
      draft:mode !== 'chat' || /^@(system|orc)\s/i.test(threads.chat.draft) || files.capture() || source.value || /^(?:remember|기억해줘|기억해)(?:\s*:|\s+)/i.test(threads.chat.draft)
        ? '' : threads.chat.draft,
      ...window.ORCReview?.snapshot?.()
    })
  });
  document.addEventListener('orc-text-change',()=>historyStore.change());
  const localSystem = () => local && chatOptions.available && chatOptions.local_recall;
  const allowsMemory = () => localSystem() || (local && chatOptions.available && chatOptions.remote_recall);
  const memoryTarget = () => chatOptions.remote_recall
    ? 'API · ' + chatOptions.model + (chatOptions.endpoint_id ? ' / ' + chatOptions.endpoint_id : '')
    : 'Local model';

  async function memoryAction(action, values={}, submittedDraft=null) {
    if (!allowsMemory() || !scope) return;
    const seq = ++memoryRequest;
    changingMemory = true;
    toggle.disabled = true;
    memoryStatus.textContent = '';
    update();
    try {
      const result = await post('/memory',{...scope,action,revision:memoryRevision,...values});
      if (seq !== memoryRequest) return;
      const revision = result.enabled ? result.revision : '';
      if (revision !== memoryRevision) {
        memoryRevision = revision;
        // Preserve the visible thread, but never resubmit context from a different memory scope.
        threads.chat.history = [];
        window.ORCReview?.clearQuestions();
      }
      memoryList.replaceChildren();
      for (const item of result.items || []) {
        const row = element('li'), remove = element('button','','Forget');
        remove.type = 'button';
        remove.onclick = () => {
          if (!changingMemory && confirm('Forget this preference?\n'+item.content))
            memoryAction('forget',{record_id:item.record_id,expected_revision:item.revision,confirmed:true});
        };
        row.append(element('span','',item.content),remove);
        memoryList.append(row);
      }
      if (action === 'save') {
        preference.value = '';
        if (submittedDraft !== null && threads.chat.draft === submittedDraft) {
          threads.chat.draft = '';
          if (mode === 'chat') {
            editor.value = '';
            sizeEditor(editor);
          }
        }
      }
      if (action !== 'status' && action !== 'list') changes?.postMessage('refresh');
    } catch (error) {
      if (seq !== memoryRequest) return;
      memoryStatus.textContent = error.message;
      memoryList.replaceChildren();
    } finally {
      if (seq === memoryRequest) {
        changingMemory = false;
        toggle.checked = !!memoryRevision;
        toggle.disabled = false;
        el('chat-memory-form').hidden = !memoryRevision;
        update();
      }
    }
  }

  function openMemory(text='') {
    if (!allowsMemory()) return;
    rememberDraft = text ? editor.value : null;
    preference.value = text;
    el('chat-memory-target').textContent = memoryTarget() + ' · This browser profile';
    dialog.showModal();
    memoryAction('list');
  }
  memoryButton.onclick = () => { openTools(false); openMemory(); };
  el('chat-memory-close').onclick = () => dialog.close();
  dialog.onclose = () => { preference.value = ''; memoryList.replaceChildren(); };
  dialog.onkeydown = event => {
    if (event.key === 'Escape') dialog.close();
  };
  toggle.onchange = () => {
    const remote = toggle.checked && chatOptions.remote_recall;
    if (remote && !confirm('Send preferences saved for ' + memoryTarget() +
        ' with each text Chat until switched off? Local and other endpoint memories stay separate.')) {
      toggle.checked = false;
      return;
    }
    memoryAction(toggle.checked ? 'enable' : 'disable', {confirmed:Boolean(remote)});
  };
  el('chat-memory-form').onsubmit = event => {
    event.preventDefault();
    const text = preference.value.trim();
    if (!changingMemory && text && confirm('Save this preference for Chat with ' + memoryTarget() + '?\n'+text))
      memoryAction('save',{text,confirmed:true},rememberDraft);
  };
  if (changes) changes.onmessage = () => memoryAction(dialog.open ? 'list' : 'status');

  function element(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // Only the active design supplies plan values. A transcript entry can supply
  // its published mesh and image, never a previous experiment's parameters.
  function currentDesign(state, messages) {
    const spec = state?.current_experiment_spec;
    const run = state?.run_id, id = spec?.specimen_id, candidate = spec?.candidate_id;
    const valid = value => typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9_.-]*$/.test(value);
    if (state?.mode === 'replay' || ![run,id,candidate].every(valid) ||
        (spec.run_id && spec.run_id !== run) || (spec.experiment_id && spec.experiment_id !== state.experiment_id) ||
        (spec.design_evaluation?.candidate_id && spec.design_evaluation.candidate_id !== candidate)) return null;
    const planning = '/api/planning/artifacts/' + run + '/' + id + '/';
    const files = '/api/runs/' + run + '/artifact-file/';
    const geometry = files + 'design_geometry/' + id + '/';
    const image = spec.preview_image_url;
    const matching = typeof image === 'string' && (
      image === planning + 'specimen_preview.png' || image === files + 'planning/' + id + '/specimen_preview.png' ||
      image === files + 'specimens/' + id + '/viewer_capture.png' ||
      (image.startsWith(geometry) && /^final-[a-f0-9]{32}\/preview\.png$/.test(image.slice(geometry.length))));
    const published = Array.isArray(messages) && messages.some(m => m?.role === 'design_ai' && m.ok !== false &&
      (!m.run_id || m.run_id === run) && m.experiment_spec?.specimen_id === id &&
      m.experiment_spec.candidate_id === candidate && m.artifacts?.stl_url === planning + 'specimen.stl' &&
      m.artifacts.preview_url === planning + 'specimen_preview.png');
    const dimensionsOnly = spec.existing_specimen === true && spec.geometry_role === 'reference_only' &&
      !spec.geometry_receipt && !image && !published && Array.isArray(spec.specimen_size_mm) &&
      spec.specimen_size_mm.length === 3 && spec.specimen_size_mm.every(mm => Number.isFinite(mm) && mm > 0);
    if (!matching && !published && !dimensionsOnly) return null;
    const request = spec.geometry_request || {};
    const parameters = request.parameters || {};
    const method = spec.qm100t_trial?.parameters || {};
    const dimension = (value, unit='mm') => {
      const numbers = Array.isArray(value) && value.length === 3 ? value : [value];
      return numbers.every(Number.isFinite) ? numbers.join(' × ') + ' ' + unit : '';
    };
    const name = value => typeof value === 'string' ? value.replaceAll('_',' ').replace(/^./,c=>c.toUpperCase()) : '';
    return {
      run, id, candidate, image:dimensionsOnly ? '' : matching ? image : planning + 'specimen_preview.png',
      stl:published ? planning + 'specimen.stl' : '',
      reference:spec.existing_specimen === true || spec.geometry_role === 'reference_only',
      title:[name(spec.geometry_type || request.geometry_id),name(request.representation)].filter(Boolean).join(' · ') || 'Specimen',
      dimensions:dimension(spec.specimen_size_mm || request.specimen_size_mm),
      material:typeof spec.material === 'string' ? spec.material : '',
      cell:dimension(spec.cell_size_mm ?? parameters.cell_size_mm),
      wall:dimension(spec.wall_thickness_mm ?? parameters.wall_thickness_mm),
      trial:[['Speed',dimension(method.speed_mm_min,'mm/min')],
        ['End displacement',dimension(method.end_displacement_mm)],
        ['Load range',dimension(method.load_range_kgf,'kgf')]].filter(row=>row[1])
    };
  }

  function buttonCycle() {
    const b = action('',()=>{
      project('evidence');
      const panel = el('review-cycle');
      panel.open = true;
      panel.scrollIntoView({block:'start'});
    });
    b.className='thread-role';
    b.append(glyph('metrics'),element('strong','','Cycle'),element('span','','Ask about a recorded run'));
    return b;
  }
  function welcome(kind, input) {
    const system = kind === 'system', orc = kind === 'orc';
    const empty = element('div', 'conversation-empty');
    const mark = element('div','conversation-mark');
    const logo = element('img');
    logo.src = '/static/live_gui_icons/orchestrator.svg';
    logo.alt = '';
    mark.append(logo,element('strong','',orc ? 'Orchestrator' : system ? 'System' : 'AX4LAB'));
    const ideas = element('div', 'conversation-ideas');
    const suggestions = orc ? [
      ['objective','Define a goal', 'Help me turn this idea into a clear goal: '],
      ['design_space','Review setup', 'Review the current setup and tell me what’s missing.'],
      ['activity','Check progress', 'What’s done, what’s pending, and what comes next?']
    ] : system ? [
      ['execution','Explain code', 'Walk me through how this code works: '],
      ['verification','Trace an error', 'Help me find the cause of this error: '],
      ['contract','Review a change', 'What should I check before making this change? ']
    ] : kind === 'recorded' ? [
      ['activity','Summarize this cycle','Summarize the selected cycle.'],
      ['metrics','Review measurements','Which measurements are available for this cycle?'],
      ['verification','Check the evidence','What records support the results of this cycle?']
    ] : [
      ['objective','Explore an idea', 'Help me explore this idea: '],
      ['design_space','Compare options', 'Compare the trade-offs between '],
      ['contract','Summarize this run', 'Summarize the current run and what still needs attention.']
    ];
    for (const [icon, label, text] of suggestions) {
      const hint = element('button');
      hint.append(glyph(icon),element('span','',label));
      hint.type = 'button';
      hint.onclick = () => {
        if (input.readOnly || input.disabled) return;
        input.value += (input.value ? '\n' : '') + text;
        input.focus();
        input.dispatchEvent(new Event('input', {bubbles:true}));
      };
      ideas.append(hint);
    }
    const heading = orc ? 'What should we plan?' : system ? 'What should we look into?' :
      kind === 'recorded' ? 'Review a cycle' : 'Work on this run';
    empty.append(mark, element('h2','',heading));
    if (orc) empty.append(element('p','orc-greeting',defaultGreeting));
    empty.append(ideas);
    if (kind === 'chat') {
      const roles = element('div','thread-roles');
      for (const [lane, name, help, icon] of [
        ['orc','Planning','Goals and experiment setup','route'],
        ['system','System','Code and troubleshooting','execution']
      ]) {
        const button = action('',()=>{
          if (target.disabled || !selectTarget(lane)) return;
          editor.focus();
        });
        button.className = 'thread-role';
        button.append(glyph(icon),element('strong','',name),element('span','',help));
        button.disabled = target.disabled;
        roles.append(button);
      }
      const recorded = buttonCycle();
      roles.append(recorded);
      empty.append(roles);
    }
    const context = element('button','thread-context');
    context.type = 'button';
    context.append(glyph('route'),element('span','','Model routing'));
    context.onclick = () => {project('harness'); el('model-routing').open=true; el('model-routing').scrollIntoView({block:'center'});};
    empty.append(context);
    return empty;
  }

  function resetThread() {
    window.ORCReview?.clearQuestions();
    atBottom = true;
    settings.invalidate();
    openTools(false);
    operation = cycleTarget = null;
    cycleOption.hidden = true;
    if (mode === 'recorded') target.value = mode = 'chat';
    tool.hidden = true;
    const log = el('conversation-chat-log');
    const empty = welcome(mode, editor);
    log.replaceChildren(empty);
    threads.chat = {log, empty, history:[], restored:[], draft:'', error:''};
  }

  // Keep owner renderers for the runtime transcript and editable setup. The inspector
  // projects them alongside the turn journal without creating a second message box.
  const runtimeInput = el('planning-message-input'), target = el('conversation-target');
  const transcript = el('runtime-transcript');
  transcript.append(el('planning-chat-log'), el('live-session-context'),
    el('btn-planning-refresh'), el('btn-planning-generate'));
  el('runtime-setup').append(el('live-experiment-setup-panel'));
  if (el('offline-airless')) el('runtime-setup').append(el('offline-airless'));
  page.append(el('live-research-review'));
  el('conversation-runtime-tools').append(el('live-chat-target'),el('live-chat-mode'),
    slot.querySelector('.live-chat-context-strip'));
  slot.hidden = true;
  let preparedDraft = runtimeInput.value.trim();
  const defaultGreeting = 'Start with a goal, a question, or a rough idea.';
  let journal, projection = 'chat', expanded = false;
  let operation, cycleTarget;
  const cycleOption = new Option('Cycle', 'recorded');
  target.add(cycleOption);
  const tool = el('conversation-operation');
  function useOperation(item) {
    if (item.dispatch!=='registry') return 'Use the owning workspace for this action.';
    if (threads.chat.pending || files.capture() || operation || historyStore.loading)
      return 'Finish the current request or remove the attachment or tool first.';
    operation = {name:item.id, draft:editor.value};
    tool.querySelector('code').textContent = item.id;
    tool.hidden = false;
    editor.value = JSON.stringify(Object.fromEntries((item.inputSchema?.required || []).map(k=>[k,null])),null,2);
    showChat();
    update();
    sizeEditor(editor);
    return '';
  }
  function restoreDraft() {
    if (!operation) return;
    tool.hidden = true;
    editor.value = operation.draft;
    operation = null;
    threads.chat.error = '';
    update();
    sizeEditor(editor);
  }
  tool.querySelector('button').onclick = restoreDraft;
  async function runOperation() {
    const thread = threads.chat;
    let args;
    try {
      args = JSON.parse(editor.value);
      if (!args || Array.isArray(args) || typeof args!=='object') throw Error();
    } catch {
      thread.error = 'Enter a JSON object with tool arguments.';
      update();
      return;
    }
    thread.pending = true;
    thread.error = '';
    update();
    try {
      await ownerResult('operation',{name:operation.name,arguments:args});
      if (thread === threads.chat) restoreDraft();
    } catch (error) {thread.error = error.message;}
    finally {thread.pending = false; update();}
  }

  const cancel = el('conversation-cancel');
  function notice(message) {
    el('conversation-reconnect').hidden = !message;
    el('conversation-reconnect').textContent = message;
  }
  // The inspector reads the same session, inventory and journal as the composer.
  // Keep disclosures and scroll positions intact on routine status refreshes.
  const glyph = key => {
    const slot = element('span','thread-icon');
    slot.innerHTML = window.AX4LABLiveCards.headingIcon(key);
    return slot;
  };
  for (const slot of page.querySelectorAll('[data-title-icon]')) slot.replaceWith(glyph(slot.dataset.titleIcon));
  const inspector = window.AX4LABLiveActivity.create({project, transcript, glyph});
  el('thread-tools').onclick = () => el('live-tool-catalog').click();
  el('thread-artifacts').onclick = () => {
    if (expanded) expand(false);
    if (matchMedia('(max-width:960px)').matches) window.setLiveChatCollapsed(true);
    shell.querySelector('.wb-tabs [data-live-view="artifacts"]').click();
    const explorer = shell.querySelector('#live-artifact-explorer');
    if (explorer) {
      if (explorer.querySelector('[data-ae-scope=run]')?.value !== inventoryRun)
        explorer.querySelector('[data-ae-action=current]')?.click();
      explorer.querySelector('[data-ae-action=all]')?.click();
      explorer.querySelector('[data-ae-search]')?.focus({preventScroll:true});
    }
  };

  let routeSignature = '', inventoryRun, inventoryRows;
  const readable = text => String(text).replace(/[_-]/g,' ').replace(/^./, c=>c.toUpperCase());
  function routes(runtime) {
    const host = el('thread-routes');
    const routes = Object.entries(runtime?.effective_routes || {});
    const tasks = Object.entries(runtime?.task_routes || {});
    const signature = JSON.stringify([scope.run_id,routes,tasks]);
    if (routeSignature === signature) return;
    routeSignature = signature;
    const opened = new Set([...host.querySelectorAll('details[open]')].map(n=>n.dataset.route));
    host.replaceChildren();
    for (const [key, route] of routes) {
      if (!route) continue;
      const details = element('details','thread-route');
      details.dataset.route = key;
      details.open = opened.has(key);
      const summary = element('summary');
      const tasksForRole = tasks.filter(([,owner])=>owner === key);
      const identity = element('span');
      identity.append(element('strong','',readable(key)),element('small','',route.model || route.endpoint_id || route.provider));
      summary.append(glyph(key === 'orchestrator' ? 'route' : 'execution'),identity,
        element('small','',tasksForRole.length + (tasksForRole.length===1 ? ' task' : ' tasks')));
      const body = element('div','route-assignments');
      body.append(element('code','',[route.provider,route.endpoint_id].filter(Boolean).join(' / ')));
      for (const [task] of tasksForRole) body.append(element('span','',readable(task)));
      details.append(summary,body);
      host.append(details);
    }
    if (!host.childElementCount) host.append(element('p','thread-idle','No model routes reported for this run.'));
  }

  function inventory(run, rows) {
    const catalog = window.AX4LABArtifactCatalog;
    if (!run || !catalog || scope?.run_id !== run || (inventoryRows === rows && inventoryRun === run)) return;
    inventoryRun = run;
    inventoryRows = rows;
    const host = el('thread-files');
    const files = catalog.results(catalog.filterFiles(rows,{run,loop:'all',agent:'all'}))
      .filter(file => catalog.suffix(file) !== '.lock');
    el('thread-file-count').textContent = files.length;
    host.replaceChildren();
    for (const file of files.slice(0,3)) {
      const link = catalog.safeUrl(file.download_url,run);
      const item = element(link?'a':'div','thread-file');
      if (link) {item.href = link; item.download = '';}
      const name = catalog.displayName(file);
      item.title = link ? 'Download '+name : name;
      const image = file.preview_kind==='image' && catalog.safeUrl(file.url,run);
      if (image) {
        const thumb=element('img','activity-thumb');
        thumb.loading='lazy'; thumb.alt=''; thumb.src=image; thumb.onerror=()=>thumb.remove();
        item.append(thumb);
      } else item.append(glyph(catalog.groupOf(file)==='geometry'?'geometry':'contract'));
      item.append(element('span','',name));
      if (file.loop_index != null) item.append(element('small','','Cycle '+(Number(file.loop_index)+1)));
      host.append(item);
    }
    if (!files.length) host.append(element('p','thread-idle','No files indexed for this run.'));
  }

  const received = new WeakMap();
  function renderTurn(row, own) {
    const id = row.turn_id, data = row.result || {};
    const event = inspector.render(row);
    if (['running','queued'].includes(row.status)) {
      if (['chat','system','recorded'].includes(row.target)) {
        cancel.hidden = false;
        cancel.dataset.turn = id;
        cancel.onclick = () => journal.cancel(id).catch(e => notice(e.message));
      }
      update();
      return;
    }
    if (cancel.dataset.turn === id) cancel.hidden = true;
    if (row.result && typeof row.result === 'object') received.set(row.result,event);
    update();

    // The active composer renders its own rich replies and controls. On reload,
    // reconcile saved text with journal references instead of appending it twice.
    if (own && ['chat','system'].includes(row.target)) return;
    const answer = window.AX4LABLiveActivity.queueSummary(data) || row.answer || data.answer || data.message || row.error?.detail;
    if (!answer || !row.message || !['chat','system','orc','recorded','operation'].includes(row.target)) return;
    const thread = threads.chat;
    const saved = thread.restored.find(pair => pair.question === row.message && pair.answer === answer && !pair.seen);
    if (saved) {
      saved.seen = true;
      inspector.inspect(saved.reply,event);
      thread.log.append(saved.user,saved.reply);
      return;
    }
    const follow = thread.log.scrollHeight-thread.log.scrollTop-thread.log.clientHeight < 90;
    if (!(own && row.target === 'recorded' && thread.reviewQuestion)) entry(thread,'user',row.message);
    const reply = entry(thread,'reply',answer);
    replyHeader(reply,answer,null,null,null,row.timestamp || row.trace?.started_at);
    inspector.inspect(reply,event);
    if (row.status==='answered' && !row.temporary && ['chat','orc'].includes(row.target))
      thread.history.push({question:row.message,answer});
    if (follow || own) requestAnimationFrame(()=>{ thread.log.scrollTop = thread.log.scrollHeight; });
  }
  function startJournal(fresh=false) {
    journal?.close();
    journal = null;
    inspector.reset();
    cancel.hidden = true;
    if (!scope) return;
    journal = window.LiveTurns.connect(scope, {
      savedId:historyStore.id, temporary:historyStore.temporary, fresh,
      change:renderTurn, warning:notice
    });
  }
  async function ownerResult(kind, payload, id) {
    if (!journal) throw Error('Waiting for the Live session.');
    const row = await journal.submit(kind,payload,id);
    return row.result;
  }
  // Match the response shape consumed by the existing planning and setup owners.
  async function planning(kind, body, id) {
    try {
      const result = await ownerResult(kind,body,id);
      return {ok:true,status:200,json:async()=>result};
    } catch (error) {
      if (!error.status) throw error;
      return {ok:false,status:error.status,json:async()=>({detail:error.message})};
    }
  }
  function project(next, focus = '') {
    projection = next;
    if (next !== 'chat') openTools(false);
    for (const button of page.querySelectorAll('[data-projection]')) {
      const selected = button.dataset.projection === next;
      button.setAttribute('aria-pressed', String(selected));
      el(button.getAttribute('aria-controls')).hidden = !selected;
    }
    inspector.select(next,focus);
    if (next === 'harness') window.markLiveChatMessagesRead?.();
    if (next === 'chat') window.ORCReview?.refreshMap?.();
  }
  function expand(value) {
    expanded = value;
    shell.classList.toggle('thread-expanded', value);
    const label = value ? 'Restore chat' : 'Expand chat';
    const button = el('conversation-expand');
    button.title = label;
    button.setAttribute('aria-label',label);
    button.setAttribute('aria-pressed',String(value));
    button.querySelector('path').setAttribute('d',value ?
      'M21 10h-7V3m0 7 7-7M3 14h7v7m0-7-7 7' : 'M15 3h6v6M21 3l-7 7M9 21H3v-6m0 6 7-7');
    window.handleLiveReportVisibility?.();
  }
  function layout(collapsed) {
    active = !collapsed;
    if (collapsed && expanded) expand(false);
    page.hidden = collapsed;
    chatEntry.setAttribute('aria-pressed',String(active));
    if (!active) {
      openTools(false);
      el('thread-dialog').close();
      dialog.close();
    }
    window.ORCReview?.place(active ? 'chat' : 'graph');
  }
  function showChat() {
    if (!active) window.setLiveChatCollapsed?.(false);
    project('chat');
    editor.focus();
  }
  for (const button of page.querySelectorAll('[data-projection]'))
    button.onclick = () => project(button.dataset.projection);
  el('conversation-brief').addEventListener('click',()=>project('chat'),true);
  el('conversation-expand').onclick = () => expand(!expanded);
  el('conversation-hide').onclick = () => {
    window.setLiveChatCollapsed(true);
    chatEntry.focus();
  };
  chatEntry.onclick = () => active ? window.setLiveChatCollapsed(true) : showChat();
  page.addEventListener('keydown', event => {
    if (event.key==='Escape' && tools && !tools.hidden) {
      openTools(false);
      toolsToggle.focus();
      return;
    }
    if (event.key==='Escape' && expanded && !page.querySelector('dialog[open]')) expand(false);
  });
  shell.querySelector('.live-agent-binder').addEventListener('click',event=>{
    if (expanded && event.target.closest('.binder-tab,#live-lab-open')) expand(false);
    if (active && matchMedia('(max-width:960px)').matches && event.target.closest('.binder-tab,#live-lab-open'))
      window.setLiveChatCollapsed(true);
  });
  function wake() { journal?.wake(); }
  window.addEventListener('online',wake);
  window.addEventListener('pageshow',wake);
  document.addEventListener('visibilitychange',()=>{ if (!document.hidden) wake(); });

  const editorSizes = new WeakMap();
  function sizeEditor(input) {
    const width = input.clientWidth;
    const last = editorSizes.get(input);
    if (!width || (last?.width === width && last.value === input.value)) return;
    editorSizes.set(input, {width, value:input.value});
    input.style.setProperty('--message-height','auto');
    input.style.setProperty('--message-height',input.scrollHeight+'px');
  }
  // Keep the latest reply visible when changing the composer height or panel width.
  // Leave the scroll position alone if the operator is reading earlier messages.
  const log = el('conversation-chat-log');
  log.addEventListener('scroll', () => {
    if (log.clientHeight) atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 4;
  });
  const sizing = new ResizeObserver(entries => {
    for (const entry of entries) {
      if (entry.target === editor) sizeEditor(editor);
      else if (atBottom && log.clientHeight) log.scrollTop = log.scrollHeight;
    }
  });
  sizing.observe(editor);
  sizing.observe(log);
  function refreshRuntime() {
    if (mode === 'orc') update();
  }

  function localSetupCommand() {
    return mode === 'chat' && !source.value && !files.capture()
      && window.ResearchSetups?.matches(editor.value.trim());
  }

  function update() {
    const system = mode === 'system', orc = mode === 'orc', recorded = mode === 'recorded', thread = threads.chat;
    const options = chatOptions;
    const destination = el('conversation-destination');
    destination.textContent = recorded && !operation ? cycleTarget.run_id + ' / Cycle ' + cycleTarget.cycle : options.available ? (options.provider === 'vllm' ? 'Local' : 'API') + '  /  ' + options.model : 'No endpoint';
    destination.title = destination.textContent;
    const route = thread?.empty.querySelector('.thread-context span:last-child');
    if (route && route.textContent !== destination.textContent) route.textContent = destination.textContent;
    if (!thread) return;
    tool.querySelector('button').disabled = !!thread.pending;
    memoryButton.hidden = !!operation || system || orc || recorded;
    source.hidden = !!operation || system || orc || recorded;
    target.hidden = !!operation;
    if (toolsToggle) {
      toolsToggle.hidden = !!operation;
      toolsToggle.querySelector('span').textContent = !source.hidden && source.value ? source.selectedOptions[0].text : 'Tools';
      toolsToggle.title = destination.textContent;
    }
    target.disabled = Boolean(thread.pending || files.capture());
    for (const button of thread.empty.querySelectorAll('.thread-role'))
      button.disabled = target.disabled || !!operation || historyStore.loading;
    el('conversation-runtime-tools').hidden = !orc || !!operation;
    source.disabled = !!thread.pending || !!files.capture();
    source.querySelector('[data-local]').disabled = !localSystem();
    memoryButton.dataset.enabled = String(!!memoryRevision);
    memoryButton.textContent = memoryRevision ? 'Memory · On' : 'Memory · Off';
    memoryButton.disabled = !allowsMemory() || changingMemory || !!thread.pending;
    memoryButton.title = allowsMemory() ? 'Manage preferences for ' + memoryTarget() : 'Use localhost with a local model or a secure API';
    const blocked = !scope || (!operation && !recorded && !options.available && !localSetupCommand())
      ? options.reason || 'Waiting for the Live endpoint.' : '';
    const publicOnly = system && !localSystem();
    el('conversation-history').hidden = !local;
    historyStore.paint();
    const busy = Boolean(thread.pending || historyStore.loading);
    editor.readOnly = busy;
    editor.placeholder = recorded ? 'Ask about recorded cycle ' + cycleTarget.cycle + '…' : publicOnly ? 'Ask about the public documentation…' : system ? 'Ask about code or propose a fix…'
      : orc ? 'Message the planning agent…' : 'Ask about this run…';
    el('conversation-send').title = operation ? 'Run tool (Ctrl+Enter)' : 'Send (Enter)';
    el('conversation-send').setAttribute('aria-label', operation ? 'Run tool' : 'Send');
    el('conversation-send').disabled = Boolean(blocked || busy || changingMemory || !editor.value.trim()
      || (!operation && orc && el('btn-planning-send').disabled));
    el('conversation-chat-file-pick').hidden = recorded || system || !!operation;
    chip.hidden = system || !files.capture();
    if (mode === 'chat' && source.value && !source.disabled)
      editor.placeholder = publicKinds.includes(source.value) ? 'Public search terms only…' : 'Enter a question…';
    el('conversation-scope').textContent = recorded && !operation ? 'Cycle ' + cycleTarget.cycle : operation ? 'JSON arguments · Ctrl+Enter to run' : publicOnly ? 'Public Q&A only' : system ? 'Local review'
      : orc ? 'Live run' : publicKinds.includes(source.value) ? 'External search' : '';
    const feedback = el('conversation-feedback');
    feedback.dataset.busy = String(busy);
    const status = blocked || thread.error || (busy && inspector.progress.hidden ? (system && !publicOnly ? 'Inspecting the source…' : 'Responding…') : '');
    if (feedback.textContent !== status) feedback.textContent = status;
  }

  function edit() {
    const thread = threads.chat;
    if (!thread) return;
    settings.invalidate();
    if (!operation) thread.draft = editor.value;
    if (!operation && mode === 'chat') historyStore.change();
    thread.error = '';
    sizeEditor(editor);
    update();
  }

  function selectTarget(next) {
    if (operation || (next === 'recorded' && !cycleTarget) || (files.capture() && next !== mode)) return false;
    target.value = mode = next;
    if (!threads.chat.empty.hidden) {
      const empty = welcome(mode, editor);
      threads.chat.empty.replaceWith(empty);
      threads.chat.empty = empty;
    }
    source.value = '';
    settings.invalidate();
    if (next === 'orc') runtimeInput.value = editor.value;
    threads.chat.error = '';
    historyStore.change();
    update();
    return true;
  }
  target.onchange = () => { selectTarget(target.value); editor.focus(); };
  function openOrc(value) {
    showChat();
    if (!selectTarget('orc')) return;
    if (value != null) {
      editor.value = value;
      edit();
    }
    editor.focus();
  }
  new MutationObserver(refreshRuntime).observe(el('btn-planning-send'),{attributes:true,attributeFilter:['disabled']});

  function sync(session) {
    const id = session.planning_session_id, run = session.state?.run_id;
    if (!id || !run) return;
    if (session.runtime?.effective_routes && scope?.run_id === run) routes(session.runtime);
    if (!session.chat_options && !session.attachment_options && scope?.session_id === id && scope.run_id === run) return;
    chatOptions = session.chat_options || session.attachment_options || {};
    const next = {session_id:id, run_id:run, route_revision:chatOptions.route_revision};
    if (JSON.stringify(next) !== JSON.stringify(scope)) {
      scope = next;
      inspector.run.set(run);
      inspector.run.sync();
      routes(session.runtime);
      if (inventoryRun !== run) {
        el('thread-files').replaceChildren();
        el('thread-file-count').textContent = '';
      }
      source.value = '';
      files.clear();
      resetThread();
      editor.value = '';
      if (dialog.open) dialog.close();
      memoryRequest++;
      memoryRevision = '';
      changingMemory = false;
      const ready = allowsMemory() ? memoryAction('status') : Promise.resolve();
      journal?.close();
      journal = null;
      const destination = scope;
      ready.then(()=>historyStore.start()).finally(()=>{
        if (scope !== destination) return;
        if (!journal) startJournal();
        if (preparedDraft) {
          openOrc(preparedDraft);
          preparedDraft = '';
        }
        update();
      });
    }
    window.ORCReview?.sync(next, chatOptions);
    window.ORCReview?.place(active ? 'chat' : 'graph');
    files.sync({...session, attachment_options:chatOptions});
    update();
  }

  async function post(suffix, payload, keepalive=false) {
    const owner = {'/apply':'system_apply','/devices/apply':'device_apply',
      '/settings/apply':'settings_apply','/settings/review':'settings_review'}[suffix];
    if (owner) return ownerResult(owner,payload);
    if (!suffix) return ownerResult(payload.mode,payload);
    const res = await fetch('/api/planning/chat' + suffix, {
      mode:'same-origin', redirect:'error', cache:'no-store',
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload), keepalive
    });
    const result = await res.json();
    if (!res.ok) throw Object.assign(
      new Error(typeof result.detail === 'string' ? result.detail : 'Check the request and try again.'),
      {status:res.status});
    return result;
  }

  async function verifyServed(proposal, result) {
    if (result.file !== proposal.file || !/^web\/static\/[a-z_]+\.js$/.test(result.file)
        || !/^[a-f0-9]{64}$/.test(result.content_sha256)) return null;
    try {
      const response = await fetch(result.file.slice(3), {cache:'no-store', redirect:'error', mode:'same-origin'});
      if (!response.ok) return null;
      const digest = await crypto.subtle.digest('SHA-256', await response.arrayBuffer());
      return Array.from(new Uint8Array(digest), b=>b.toString(16).padStart(2,'0')).join('') === result.content_sha256;
    } catch {return null;}
  }

  function review(box, proposal, destination) {
    const panel = element('div','conversation-review');
    const pre = element('pre');
    for (const line of proposal.diff.split('\n')) {
      pre.append(element('span', line.startsWith('+') ? 'added' : line.startsWith('-') ? 'removed' : '', line + '\n'));
    }
    const apply = element('button','','Apply to main');
    const note = element('span','','Checks passed · ' + proposal.test);
    if (!proposal.id) {
      panel.append(element('strong','',proposal.file + ' · ' + proposal.base),pre,note,
        element('p','','Review only · Code changes are not installed from Live.'));
      box.append(panel);
      return;
    }
    apply.onclick = async () => {
      if (destination !== scope || !confirm('Apply this reviewed diff to main?\n' + proposal.file + '\nNo commit or restart.')) return;
      apply.disabled = true;
      try {
        const res = await post('/apply', {...destination, proposal_id:proposal.id, digest:proposal.digest,approved:true});
        if (!res.applied) throw new Error('Application could not be confirmed.');
        apply.textContent = 'Applied to main';
        const served = element('span','','On disk · Checking served file…');
        panel.append(served);
        const match = await verifyServed(proposal, res);
        served.textContent = match === null ? 'On disk · Served version not verified' :
          match ? 'On disk · Served file matches · Reload to use it' : 'On disk · Served file differs · Check deployment';
      } catch (error) {
        note.textContent = error.message;
        apply.disabled = false;
      }
    };
    panel.append(element('strong','',proposal.file + ' · ' + proposal.base),pre,note,apply);
    box.append(panel);
  }

  function entry(thread, who, text) {
    const box = element('article','conversation-' + who);
    const content = element('div','conversation-content', text);
    content.dir = 'auto';
    if (who === 'reply') window.LiveMath?.render(content);
    else box.prepend(element('strong','activity-user','You'));
    box.append(content);
    thread.empty.hidden = true;
    thread.log.append(box);
    return box;
  }

  function replyHeader(reply,text,source,line,title,timestamp) {
    const header = element('header','');
    const badge = element('img');
    badge.src = '/static/live_gui_icons/orchestrator.svg';
    badge.alt = '';
    header.append(badge,element('strong','',title || (source ? 'System' : 'AX4LAB')));
    const date = timestamp && new Date(timestamp);
    if (date && Number.isFinite(date.getTime())) {
      const time = element('time','',date.toLocaleTimeString('en-GB',{hour:'2-digit',minute:'2-digit'}));
      time.dateTime = date.toISOString();
      header.append(time);
    }
    const copy = element('button','', 'Copy');
    copy.onclick = async () => {
      try {await navigator.clipboard.writeText(text);copy.textContent = 'Copied';}
      catch {copy.textContent = 'Copy unavailable';}
    };
    header.append(copy);
    if (source) reply.prepend(element('small','',source + (line != null ? ':' + line : '')));
    reply.prepend(header);
  }
  function action(label, run) {
    const button = element('button', 'orc-action', label);
    button.type = 'button';
    button.onclick = run;
    return button;
  }

  // Settings exist only in the live reply. Keep tickets in closures and
  // exclude all local choices from transcripts and model messages.
  function createSettings(post) {
    const scopes = {workspace_default:'Workspace default',next_run:'This experiment only'};
    let current;
    function revoke(key) {
      if (key) post('/settings/cancel',key,true).catch(()=>{}); // Always invalidate locally, even offline.
    }
    function invalidate(message='Closed · Request a new review.') {
      const old = current;
      current = null;
      if (old?.panel) old.panel.textContent = old.applying ? 'Check the workspace for the result.' : message;
      revoke(old?.key);
    }
    function begin(destination) {
      invalidate();
      const turn = current = {};
      return (reply,card) => {
        const key = card.ticket && card.digest && {...destination,ticket:card.ticket,digest:card.digest};
        if (turn !== current || !reply) return revoke(key);
        const panel = turn.panel = element('section','chat-settings');
        panel.setAttribute('aria-live','polite');
        reply.append(panel);
        render(card,key);

        function render(card,key) {
          panel.replaceChildren();
          turn.key = key;
          const actions = element('div','settings-actions');
          const stale = 'Settings unavailable or changed. Request a new review.';
          const unknown = 'Outcome unknown · Check the workspace and Setup before requesting another change.';
          async function send(operation, extra) {
            if (turn !== current || !key || turn.key !== key) return;
            turn.key = null; // A double click or lost response must never retry Apply.
            turn.applying = operation === 'apply';
            actions.textContent = turn.applying ? 'Applying…' : 'Checking settings…';
            if (!turn.applying) panel.replaceChildren(actions);
            try {
              const result = await post('/settings/'+operation,{...key,...extra});
              if (!turn.applying) {
                const next = result.settings;
                const nextKey = next.ticket && next.digest && {...destination,ticket:next.ticket,digest:next.digest};
                if (turn !== current) return revoke(nextKey);
                render(next,nextKey);
                panel.scrollIntoView?.({block:'nearest'});
                return;
              }
              if (turn !== current) return;
              current = null;
              actions.textContent = result.status === 'saved' && card.scope === 'workspace_default'
                ? 'Saved · Workspace default verified.'
                : result.status === 'pending' && card.scope === 'next_run'
                  ? 'Pending · For the next fresh experiment. No run started.' : unknown;
            } catch (error) {
              if (turn !== current) return;
              current = null;
              if (turn.applying && error.status === 409 && error.message === 'PRINTER_RECONCILIATION_REQUIRED') {
                panel.textContent = 'Not applied · Reconcile the previous printer job and confirm the pickup station is clear first.';
                return;
              }
              panel.textContent = !turn.applying || [403,409,422].includes(error.status) ? stale : unknown;
            }
          }
          if (card.status === 'select' && key) {
            chooseSettings(panel,card,actions,values=>send('review',values));
          } else if (['inspect','review'].includes(card.status)) {
            describeSettings(panel,card);
            if (card.status === 'inspect') return;
            if (!key || !scopes[card.scope] || !Object.keys(card.changes).length) {
              invalidate(stale);
              return;
            }
            actions.append(action('Apply',()=>send('apply',{confirmed:true})));
          } else {
            invalidate(stale);
            return;
          }
          actions.append(action('Cancel',()=>{
            if (turn === current && turn.key === key) invalidate('Cancelled · No settings applied.');
          }));
          panel.append(actions);
        }
      };
    }

    function chooseSettings(panel,card,actions,submit) {
      function selector(label) {
        const field = element('label','',label);
        const select = element('select');
        select.setAttribute('aria-label',label);
        field.append(select);
        panel.append(field);
        return select;
      }
      function choices(select,rows) {
        select.replaceChildren();
        for (const [value,text] of [['','Choose…'],...rows]) {
          const option = element('option','',text);
          option.value = value;
          select.append(option);
        }
        select.disabled = rows.length < 2;
        select.value = rows.length === 1 ? rows[0][0] : '';
      }
      const group = selector('Workspace'), target = selector('Target');
      const propose = card.operation === 'propose_settings';
      const scope = propose && selector('Scope');
      const review = action(propose ? 'Review' : 'Inspect',()=>{
        if (!review.disabled) return submit({group:group.value,target:target.value,scope:scope ? scope.value : card.scope});
      });
      actions.append(review);
      choices(group,card.groups.map(g=>[g.key,g.label]));
      const check = () => {review.disabled = !target.value || (propose && !scope.value);};
      group.onchange = () => {
        const selected = card.groups.find(g=>g.key === group.value);
        choices(target,(selected?.targets || []).map(t=>[t.id,t.label+' · '+t.id]));
        if (scope) choices(scope,(selected?.scopes || []).filter(s=>scopes[s] && (!card.scope || s === card.scope))
          .map(s=>[s,scopes[s]]));
        check();
      };
      target.onchange = check;
      if (scope) scope.onchange = check;
      group.onchange();
    }

    function describeSettings(panel,card) {
      const inspect = card.status === 'inspect';
      panel.append(element('strong','',card.label),
        element('span','',[card.target.label,card.target.id,scopes[card.scope]].filter(Boolean).join(' · ')));
      const fields = element('dl');
      for (const [key,value] of Object.entries(inspect ? card.current : card.changes)) {
        const field = card.fields.find(f=>f.key === key) || {};
        const format = v => typeof v === 'boolean' ? (v ? 'On' : 'Off') :
          v == null ? 'Not set' : String(v)+(field.unit ? ' '+field.unit : '');
        const saved = format(card.current[key]);
        const detail = element('dd','',inspect ? 'Saved: '+saved : saved+' → '+format(value));
        if (Object.hasOwn(card.pending,key)) detail.append(element('small','','Pending: '+format(card.pending[key])));
        if (inspect) {
          const bounds = field.min != null && field.max != null ? format(field.min)+' – '+format(field.max) : '';
          const info = [field.access === 'read_only' && 'Read only', field.options?.join(', '), bounds,
            field.step && 'Step: '+format(field.step),field.description].filter(Boolean);
          if (info.length) detail.append(element('small','',info.join(' · ')));
        }
        fields.append(element('dt','',field.label || key),detail);
      }
      panel.append(fields);
      for (const warning of card.warnings) panel.append(element('span','settings-warning',warning));
    }
    return {begin,invalidate};
  }

  function transfer(lane, value) {
    if (!value || value.length > 2000) return 'Enter a draft of up to 2,000 characters.';
    if (lane === 'system' && !localSystem()) return 'System changes require a local model on localhost.';
    if (!['system','orc'].includes(lane)) return 'Unknown destination.';
    if (operation || editor.value || files.capture() || threads.chat.pending) return 'Finish the current message first.';
    if (lane === 'orc') {
      el('live-chat-target').value = 'orchestrator';
      el('live-chat-mode').value = 'ask';
    }
    selectTarget(lane);
    editor.value = value;
    edit();
    editor.focus();
    return '';
  }

  function showEvidence(reply, data, thread, destination, message) {
    const valid = () => destination === scope && threads.chat === thread && active && mode === 'chat';
    const panel = element('section','chat-evidence');
    const status = element('small');
    status.setAttribute('role','status');
    function handoff(lane, draft) {
      const input = element('textarea');
      input.value = draft;
      input.rows = 2;
      input.maxLength = 2000;
      input.setAttribute('aria-label','Handoff draft');
      const move = action(lane === 'orc' ? 'Open in ORC' : 'Open in System', () => {
        if (valid()) status.textContent = transfer(lane,input.value.trim());
      });
      move.dataset.transfer = lane;
      panel.append(input,move);
    }
    function lookup(kind, query, box) {
      const input = element('input');
      input.value = query || '';
      input.maxLength = 180;
      input.setAttribute('aria-label','Public search terms');
      input.dataset.searchTerms = '';
      input.placeholder = 'Public terms only';
      const send = action('Search', () => read({kind,query:input.value.trim()}, send));
      send.dataset.searchAction = '';
      box.append(element('small','','External · ' + kind),input,send);
    }
    async function read(lookup, button) {
      if (!valid() || thread.pending || changingMemory) return;
      settings.invalidate();
      thread.pending = button.disabled = true;
      status.textContent = 'Looking up sources…';
      update();
      try {
        const next = await post('',{...destination,mode:'chat',message,lookup});
        if (destination !== scope || thread !== threads.chat) return;
        const answer = entry(thread,'reply',next.answer);
        replyHeader(answer,next.answer,null,null,null,Date.now());
        inspector.inspect(answer,received.get(next));
        showEvidence(answer,next,thread,destination,message);
        thread.history.push({question:message,answer:next.answer.slice(0,2000)});
        historyStore.omitted();
        status.textContent = '';
        if (valid()) answer.scrollIntoView({block:'nearest'});
      } catch (err) {
        status.textContent = err.message;
      } finally {
        thread.pending = button.disabled = false;
        update();
      }
    }
    if (data.handoff) handoff(data.handoff.destination,data.handoff.draft);
    if (data.search_offer) lookup(data.search_offer.kind,data.search_offer.query,panel);
    const evidence = data.evidence;
    if (Array.isArray(evidence?.items)) {
      panel.append(element('small','',[evidence.kind,evidence.query,evidence.run_id,
        evidence.cycle && 'Cycle '+evidence.cycle].filter(Boolean).join(' · ')));
      for (const [i,item] of evidence.items.entries()) {
        const row = element('div','chat-source');
        const citation = [item.title,item.year].filter(Boolean).join(' · ');
        const url = item.url || '';
        const linked = /^https:\/\/[^/]+\/?|^\/(?![\\/])/.test(url);
        const title = element(linked ? 'a' : 'strong','','['+(i+1)+'] '+citation);
        if (linked) {
          title.href = url;
          title.rel = 'noopener noreferrer';
          title.target = '_blank';
          title.referrerPolicy = 'no-referrer';
        }
        row.append(title,element('small','',[item.provider,item.level,item.doi].filter(Boolean).join(' · ')));
        if (item.snippet) {
          const snippet = element('details');
          snippet.append(element('summary','','Evidence'),element('p','',item.snippet));
          if (!item.provider) snippet.open = true;
          row.append(snippet);
        }
        if (item.provider && linked) {
          const add = action('Add to brief', () => {
            if (!valid()) return;
            const reference = citation + ' · ' + (item.doi ? 'doi:'+item.doi : url);
            status.textContent = window.ORCReview?.addSource(reply, reference) || '';
          });
          add.dataset.addSource = '';
          row.append(add);
          if (item.arxiv) {
            const open = action('Read excerpt',()=>read({kind:'read_paper',query:item.arxiv},open));
            row.append(open);
          }
          if (item.doi && evidence.kind !== 'doi') {
            const verify = action('Check DOI',()=>read({kind:'doi',query:item.doi},verify));
            row.append(verify);
          }
        }
        panel.append(row);
      }
      if (!evidence.items.length && ['web','papers','doi','read_paper'].includes(evidence.kind))
        lookup(evidence.kind,evidence.query,panel);
    }
    if (panel.childElementCount) {
      panel.append(status);
      reply.append(panel);
    }
  }

  async function submit(event) {
    event.preventDefault();
    const thread = threads.chat, destination = scope;
    if (!thread || thread.pending || el('conversation-send').disabled) return;
    if (operation) return runOperation();
    let message = editor.value.trim();
    if (mode === 'recorded') {
      project('chat');
      thread.pending = true;
      thread.error = '';
      thread.reviewQuestion = entry(thread,'user',message);
      editor.value = '';
      sizeEditor(editor);
      update();
      thread.log.scrollTop = thread.log.scrollHeight;
      try {
        const result = await ownerResult('recorded', {...cycleTarget,question:message});
        if (thread !== threads.chat) return;
        editor.value = thread.draft = '';
        sizeEditor(editor);
        el('live-virtual-lab-panel')?.querySelector('iframe')?.contentWindow?.postMessage(
          {type:'ax4lab.lab.answer',result}, location.origin);
      } catch (error) {
        thread.reviewQuestion.remove();
        thread.empty.hidden = Boolean(thread.log.querySelector(':scope > article'));
        if (thread === threads.chat) {
          editor.value = thread.draft = message;
          sizeEditor(editor);
          thread.error = error.message;
        }
      } finally {
        delete thread.reviewQuestion;
        thread.pending = false;
        update();
      }
      return;
    }
    const mention = !source.value && !files.capture() && message.match(/^@(chat|orc|system)\s+(.+)$/is);
    if (mention) {
      selectTarget(mention[1].toLowerCase());
      message = mention[2].trim();
    }
    let current = mode;
    if (current === 'chat' && !mention && !source.value && !files.capture() && !localSetupCommand()
      && !/^(?:remember|기억해줘|기억해)(?:\s*:|\s+)/i.test(message)) {
      thread.pending = true;
      update();
      try {
        const route = await post('/route',{message});
        if (['orc','system'].includes(route.target)) current = route.target;
      } catch { /* The normal chat path also works with an older routing service. */ }
      finally { thread.pending = false; update(); }
      if (thread !== threads.chat || destination !== scope) return;
    }
    project('chat');
    const file = current === 'chat' ? files.capture() : null;
    const choice = current === 'chat' && !file ? source.value : '';
    if (localSetupCommand()) {
      if (await window.ResearchSetups.command(message) && mode === current && editor.value.trim() === message) {
        editor.value = '';
        edit();
      }
      return;
    }
    if (current === 'orc') {
      if (el('btn-planning-send').disabled) {
        thread.error = el('btn-planning-send').title;
        update();
        return;
      }
      thread.pending = true;
      runtimeInput.value = message;
      update();
      try {
        await window.sendPlanningMessage(message,true,files.capture());
        if (destination === scope && !runtimeInput.value) {
          editor.value = thread.draft = '';
          historyStore.change();
        }
      } finally {
        thread.pending = false;
        sizeEditor(editor);
        update();
      }
      return;
    }
    if (choice && message.length > 180) {
      thread.error = 'Use up to 180 characters for lookup, or choose Auto.';
      update();
      return;
    }
    const remember = current === 'chat' && !choice && !file && message.match(/^(?:remember|기억해줘|기억해)(?:\s*:\s*|\s+)(.+)$/is);
    if (remember) {
      if (allowsMemory()) openMemory(remember[1]);
      else {
        thread.error = 'To save a preference, use localhost with a local model or a secure API.';
        update();
      }
      return;
    }
    const publicOnly = current === 'system' && !localSystem();
    if (publicOnly && !confirm('Send this question and public Wiki references to ' + chatOptions.model +
      '? No history or local files will be included. Do not paste private code or credentials.\n\n' + message)) return;
    const displaySettings = settings.begin(destination);
    thread.pending = true;
    thread.error = '';
    update();
    const outgoing = entry(thread,'user',message);
    const original = editor.value;
    editor.value = '';
    sizeEditor(editor);
    const log = thread.log;
    log.scrollTop = log.scrollHeight;
    try {
      const payload = file ? await file.body(message) : {};
      if (destination !== scope) return;
      if (file) outgoing.prepend(element('small','',payload.attachment.filename));
      file?.sending();
      const memory = current === 'chat' && memoryRevision && !file && !choice ? {memory_revision:memoryRevision} : {};
      const data = await post('',{...destination, ...payload, ...memory, mode:current, message,
        ...(choice ? {lookup:{kind:choice,query:message}, direct:true}
          : publicOnly ? {public_question:true} : {history:file && memoryRevision ? [] :
            window.LiveThreads.compact(thread.history,message)})});
      if (destination !== scope || thread !== threads.chat) {
        if (data.settings) displaySettings(null,data.settings);
        return;
      }
      if (!data.answer) throw new Error('Empty response. Try again.');
      if (current === 'chat' && !data.source && !data.device_summary) window.setLiveOrchestratorReady?.(true);
      file?.sent();
      if (choice) source.value = '';
      thread.draft = '';
      if (current === mode || mode === 'chat') {
        editor.value = '';
        sizeEditor(editor);
      }
      // Carry forward only the model's displayed proposal, never unsent workspace edits.
      const suggestion = current === 'chat' && !file && !data.settings && data.card;
      const context = suggestion ? data.answer + '\n' + JSON.stringify(suggestion.kind === 'clarify'
        ? {missing:suggestion.missing} : suggestion) : data.answer;
      // Device answers stay in this endpoint-scoped conversation, never the saved transcript.
      if (!data.settings) {
        if (!data.device_summary) thread.history.push({question:message,answer:context});
        else if (localSystem()) thread.history.push({question:message,answer:context,source:'device_capabilities'});
      }
      const follow = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
      // The pre-review prompt would contradict a later Saved or Pending receipt.
      const answer = data.settings ? 'Workspace settings · Local review' : data.answer;
      const reply = entry(thread,'reply',answer);
      replyHeader(reply,answer,data.source,data.line,current==='system'?'System':null,Date.now());
      inspector.inspect(reply,received.get(data));
      if (data.settings) {
        const eligible = local && current === 'chat' && mode === current && !choice && !file;
        displaySettings(eligible ? reply : null,data.settings);
      } else if (data.proposal) review(reply,data.proposal,destination);
      if (current === 'system' && data.device_summary && data.device_review) {
        const panel = element('div','conversation-review');
        reply.append(panel);
        window.AXExperimentDevices.render(panel, data.device_review, change => {
          if (destination !== scope || thread !== threads.chat || !localSystem())
            throw new Error('Session changed. Request a new review.');
          return post('/devices/apply', {...destination, change});
        });
      }
      if (current === 'chat' && !file && !data.settings) showEvidence(reply,data,thread,destination,message);
      if (suggestion) {
        window.ORCReview?.suggest(reply, suggestion, text => {
          if (destination !== scope || !active || mode !== 'chat' || editor.readOnly) return false;
          const draft = [editor.value.trimEnd(), text].filter(Boolean).join('\n');
          if (draft.length > 2000) return false;
          editor.value = draft;
          edit();
          editor.focus();
          return true;
        });
      }
      if (current === 'chat') {
        const temporary = data.settings || data.device_summary || file || choice || data.evidence || data.handoff || data.search_offer;
        if (temporary) historyStore.omitted();
        else window.ORCReview?.addQuestion(message);
        historyStore.change(temporary ? null : {question:message,answer:data.answer},true);
      } else if (mode === 'chat') {
        historyStore.change(null,true);
      }
      if (follow) {
        log.scrollTop = log.scrollHeight;
        if ((data.settings || data.card || data.evidence) && active && current === mode && reply.getBoundingClientRect().top < log.getBoundingClientRect().top)
          reply.scrollIntoView({block:'start'});
      }
    } catch (error) {
      if (destination !== scope || thread !== threads.chat) return;
      outgoing.remove();
      editor.value = thread.draft = original;
      sizeEditor(editor);
      thread.empty.hidden = Boolean(log.querySelector(':scope > article'));
      thread.error = error.message || 'Delivery unconfirmed. Check the connection.';
      file?.failed(thread.error);
    } finally {
      thread.pending = false;
      update();
    }
  }

  editor.oninput = () => {
    if (!operation && mode === 'orc') {
      runtimeInput.value = editor.value;
      runtimeInput.dispatchEvent(new Event('input', {bubbles:true}));
    }
    edit();
  };
  el('conversation-chat-file-remove').addEventListener('click',update);
  el('conversation-chat-file').addEventListener('change',()=>{ openTools(false); settings.invalidate(); historyStore.change(); });
  source.onchange = () => { openTools(false); settings.invalidate(); historyStore.change(); update(); editor.focus(); };
  editor.onkeydown = event => {
    if (operation && !event.ctrlKey && !event.metaKey) return;
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    form.requestSubmit();
  };
  form.onsubmit = submit;
  resetThread();
  window.LiveConversation = {
    openOrc, planning, layout, wake, useOperation, inventory,
    runTask: inspector.run.event, reconnectRun: ()=>inspector.run.sync(true),
    get unified() {return true;},
    selectCycle(run_id,cycle) {
      if (!scope || threads.chat.pending || operation || files.capture() || historyStore.loading)
        return 'Wait for Chat or finish the current request first.';
      cycleTarget = {run_id,cycle};
      cycleOption.hidden = false;
      selectTarget('recorded');
      showChat();
      return '';
    },
    routeRevision: () => chatOptions.available ? scope?.route_revision : undefined,
    refreshRuntime,
    // Keep bilingual bootstrap content intact in the stored transcript.
    displayMessage(msg) {
      if (msg.role !== 'orchestrator' || msg.bootstrap !== true || msg.ok !== true || typeof msg.content !== 'string') return msg;
      const content = msg.content.split(/\r?\n/).filter(line=>!/\p{Script=Hangul}/u.test(line)).join('\n').trim();
      return {...msg,content:content || defaultGreeting};
    },
    sync, currentDesign,
    get active() {return expanded;},
    get runtimeActive() {return active && projection === 'harness';},
    attention(count) {
      const badge = el('live-orc-alert');
      badge.hidden = !count;
      badge.textContent = count > 99 ? '99+' : String(count);
      badge.title = count + ' unread messages or items needing attention';
    }
  };
  chatEntry.hidden = false;
  layout(matchMedia('(max-width:960px)').matches);

})();
