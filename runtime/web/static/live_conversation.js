// Local conversation is deliberately separate from planning intake and its transcript.
(() => {
  if (typeof module !== 'undefined') {module.exports={createSettings,currentDesign};return;}
  const settings = createSettings(post);
  window.addEventListener('pagehide', () => settings.invalidate());
  const el = id => document.getElementById(id);
  const page = el('live-chat-page');
  if (!page || !window.createLiveAttachment) return;
  const slot = el('conversation-runtime');
  const dashboard = el('live-orc-page');
  const shell = page.closest('main');
  const chatEntry = el('live-tab-chat');
  const modes = [...page.querySelectorAll('[data-conversation-mode]')];
  const editor = el('conversation-text');
  const source = el('conversation-source');
  const publicKinds = ['web','papers','doi','read_paper'];
  const form = el('conversation-compose');
  const chip = el('live-chat-file-chip').cloneNode(true);
  for (const node of [chip, ...chip.querySelectorAll('[id]')]) node.id = node.id.replace(/^live-/, 'conversation-');
  form.prepend(chip);
  const files = window.createLiveAttachment('conversation');
  let mode = 'chat', active = false, scope = null, chatOptions = {};
  const threads = {};
  const local = ['localhost','127.0.0.1','[::1]'].includes(location.hostname);
  const memoryButton = el('conversation-memory'), dialog = el('chat-memory-dialog');
  const toggle = el('chat-memory-switch'), preference = el('chat-memory-text');
  const memoryList = el('chat-memory-list'), memoryStatus = el('chat-memory-status');
  const changes = typeof BroadcastChannel === 'function' ? new BroadcastChannel('ax4lab-memory-changed') : null;
  let memoryRevision = '', memoryRequest = 0, changingMemory = false;
  let rememberDraft = null;
  const contextKey = () => scope && JSON.stringify([scope.session_id, scope.run_id, scope.route_revision, memoryRevision]);
  function restored(records, snap) {
    resetThread('chat');
    files.clear();
    source.value = '';
    const thread = threads.chat;
    const key = contextKey();
    let old = false;
    for (const row of records) {
      const user = entry(thread,'user',row.question);
      if (row.scope === key) window.ORCReview?.offer(user,row.question);
      const reply = entry(thread,'reply',row.answer);
      replyHeader(reply,row.answer);
      if (row.scope === key) thread.history.push({question:row.question,answer:row.answer});
      else old = true;
    }
    if (old) thread.log.append(element('small','thread-boundary','Earlier session or endpoint · Display only'));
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
    show();
    thread.log.scrollTop = thread.log.scrollHeight;
  }
  const historyStore = window.LiveThreads.connect({
    post, scope:contextKey, local, restore:restored, refresh:update,
    busy:()=>!!threads.chat?.pending || changingMemory || window.ORCReview?.busy,
    snapshot:()=>({
      draft:files.capture() || source.value || /^(?:remember|기억해줘|기억해)(?:\s*:|\s+)/i.test(threads.chat.draft)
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
        const draft = threads.chat.draft;
        resetThread('chat');
        threads.chat.draft = draft;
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
    dialog.show();
    memoryAction('list');
  }
  memoryButton.onclick = () => openMemory();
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
    if (!matching && !published) return null;
    const request = spec.geometry_request || {};
    const parameters = request.parameters || {};
    const method = spec.qm100t_trial?.parameters || {};
    const dimension = (value, unit='mm') => {
      const numbers = Array.isArray(value) && value.length === 3 ? value : [value];
      return numbers.every(Number.isFinite) ? numbers.join(' × ') + ' ' + unit : '';
    };
    const name = value => typeof value === 'string' ? value.replaceAll('_',' ').replace(/^./,c=>c.toUpperCase()) : '';
    return {
      run, id, candidate, image:matching ? image : planning + 'specimen_preview.png',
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

  function welcome(kind, input) {
    const system = kind === 'system', orc = kind === 'orc';
    const empty = element('div', 'conversation-empty');
    const mark = element('div','conversation-mark');
    if (system) mark.textContent = '</>';
    else {
      const logo = element('img');
      logo.src = '/static/live_gui_icons/orchestrator.svg';
      logo.alt = '';
      mark.append(logo);
    }
    const ideas = element('div', 'conversation-ideas');
    const suggestions = orc ? [
      ['Define a goal', 'Help me turn this idea into a clear goal: '],
      ['Review setup', 'Review the current setup and tell me what’s missing.'],
      ['Check progress', 'What’s done, what’s pending, and what comes next?']
    ] : system ? [
      ['Explain code', 'Walk me through how this code works: '],
      ['Trace an error', 'Help me find the cause of this error: '],
      ['Review a change', 'What should I check before making this change? ']
    ] : [
      ['Explore an idea', 'Help me explore this idea: '],
      ['Compare options', 'Compare the trade-offs between '],
      ['Summarize', 'Summarize the main points of the following: ']
    ];
    for (const [label, text] of suggestions) {
      const hint = element('button', '', label);
      hint.type = 'button';
      hint.onclick = () => {
        if (input.readOnly || input.disabled) return;
        input.value += (input.value ? '\n' : '') + text;
        input.focus();
        input.dispatchEvent(new Event('input', {bubbles:true}));
      };
      ideas.append(hint);
    }
    const heading = orc ? 'What should we plan?' : system ? 'What should we look into?' : 'How can I help?';
    empty.append(mark, element('h2','',heading));
    if (orc) empty.append(element('p','orc-greeting',defaultGreeting));
    empty.append(ideas);
    return empty;
  }

  function resetThread(kind) {
    if (kind === 'chat') settings.invalidate();
    const log = el('conversation-' + kind + '-log');
    const empty = welcome(kind, editor);
    log.replaceChildren(empty);
    threads[kind] = {log, empty, history:[], draft:'', error:''};
  }

  // The runtime owns the transcript, attachments and approvals in both layouts.
  const runtimeInput = el('planning-message-input');
  const runtimeTools = slot.querySelector('.live-composer-tools');
  const runtimeForm = slot.querySelector('.live-message-composer');
  const runtimeControls = element('div','conversation-controls');
  const runtimeStatus = el('live-chat-file-status');
  const send = el('btn-planning-send');
  const sendLabel = send.textContent;
  const sendIcon = el('conversation-send').querySelector('svg').cloneNode(true);
  const defaultGreeting = 'Start with a goal, a question, or a rough idea.';
  const landing = welcome('orc', runtimeInput);
  landing.classList.add('orc-welcome');
  el('planning-chat-log').before(landing);

  // Only the full-page conversation needs upward menus. The report dock
  // keeps the original target and mode selects in its header.
  function picker(select) {
    const trigger = element('button','conversation-picker');
    const label = element('span');
    const menu = element('div','conversation-menu');
    trigger.id = select.id + '-trigger';
    trigger.type = 'button';
    trigger.append(label);
    menu.id = select.id + '-menu';
    menu.popover = 'auto';
    menu.setAttribute('role','menu');
    menu.setAttribute('aria-label',select.getAttribute('aria-label'));
    trigger.setAttribute('aria-haspopup','menu');
    trigger.setAttribute('aria-controls',menu.id);
    trigger.setAttribute('aria-expanded','false');
    runtimeTools.insertBefore(trigger,el('live-session-context'));
    slot.append(menu);
    function syncPicker() {
      const text = select.selectedOptions[0]?.textContent || select.getAttribute('aria-label');
      if (text !== label.textContent) {
        label.textContent = text;
        trigger.title = select.getAttribute('aria-label') + ': ' + text;
        trigger.setAttribute('aria-label',trigger.title);
      }
      trigger.disabled = select.disabled || !select.options.length;
    }
    function close() { if (menu.matches(':popover-open')) menu.hidePopover(); }
    function open() {
      const rect = trigger.getBoundingClientRect();
      menu.style.bottom = (innerHeight - rect.top + 6) + 'px';
      menu.style.maxHeight = Math.min(448,rect.top - 16) + 'px';
      menu.replaceChildren();
      for (const option of select.options) {
        const item = element('button','',option.textContent);
        item.type = 'button';
        item.tabIndex = -1;
        item.dataset.value = option.value;
        item.setAttribute('role','menuitemradio');
        item.setAttribute('aria-checked',String(option.selected));
        item.disabled = option.disabled;
        menu.append(item);
      }
      menu.showPopover();
      menu.style.left = Math.max(8,Math.min(rect.left,innerWidth-menu.offsetWidth-8))+'px';
      trigger.setAttribute('aria-expanded','true');
      menu.querySelector('[aria-checked=true]')?.focus();
    }
    trigger.onclick = event => {
      event.preventDefault();
      if (menu.matches(':popover-open')) close();
      else open();
    };
    trigger.popoverTargetElement = menu;
    trigger.onkeydown = event => {
      if (['ArrowDown','ArrowUp'].includes(event.key)) { event.preventDefault(); open(); }
    };
    menu.onbeforetoggle = event => trigger.setAttribute('aria-expanded',String(event.newState === 'open'));
    menu.onclick = event => {
      const item = event.target.closest('[data-value]');
      if (!item) return;
      close();
      // A runtime refresh may replace the options while this menu is open.
      if ([...select.options].some(o=>o.value === item.dataset.value && !o.disabled)) {
        select.value = item.dataset.value;
        select.dispatchEvent(new Event('change',{bubbles:true}));
      }
      trigger.focus({preventScroll:true});
    };
    menu.onkeydown = event => {
      if (event.key === 'Escape' || event.key === 'Tab') {
        if (event.key === 'Escape') {event.preventDefault();event.stopPropagation();}
        close();
        trigger.focus({preventScroll:true});
        return;
      }
      const items = [...menu.querySelectorAll('button:enabled')];
      const idx = items.indexOf(document.activeElement);
      const next = {ArrowUp:idx-1,ArrowDown:idx+1,Home:0,End:items.length-1}[event.key];
      if (next === undefined) return;
      event.preventDefault();
      items[(next+items.length)%items.length].focus();
    };
    select.addEventListener('change',syncPicker);
    window.addEventListener('resize',close);
    syncPicker();
    return {syncPicker,close};
  }
  const pickers = [picker(el('live-chat-target')),picker(el('live-chat-mode'))];
  function setRuntimeLayout(expanded) {
    if (expanded === slot.classList.contains('expanded')) return;
    slot.classList.toggle('expanded', expanded);
    runtimeStatus.classList.toggle('conversation-feedback', expanded);
    runtimeForm.classList.toggle('conversation-compose', expanded);
    runtimeTools.classList.toggle('conversation-tools', expanded);
    runtimeInput.rows = expanded ? 1 : 2;
    send.replaceChildren(expanded ? sendIcon : sendLabel);
    if (expanded) {
      runtimeForm.before(runtimeControls);
      runtimeControls.append(runtimeStatus, runtimeForm);
      page.append(slot);
    } else {
      runtimeTools.before(runtimeStatus);
      runtimeControls.replaceWith(runtimeForm);
      page.after(slot);
    }
  }

  const editorSizes = new WeakMap();
  function sizeEditor(input) {
    const width = input.clientWidth;
    const last = editorSizes.get(input);
    if (!width || (last?.width === width && last.value === input.value)) return;
    editorSizes.set(input, {width, value:input.value});
    input.style.setProperty('--message-height','auto');
    input.style.setProperty('--message-height',input.scrollHeight+'px');
  }
  const sizing = new ResizeObserver(entries => {
    for (const entry of entries) sizeEditor(entry.target);
  });
  sizing.observe(runtimeInput);
  sizing.observe(editor);
  runtimeInput.addEventListener('input', () => sizeEditor(runtimeInput));
  function refreshRuntime() {
    for (const p of pickers) p.syncPicker();
    if (!slot.hidden) sizeEditor(runtimeInput);
  }

  function localSetupCommand() {
    return mode === 'chat' && !source.value && !files.capture()
      && window.ResearchSetups?.matches(editor.value.trim());
  }

  function update() {
    const system = mode === 'system', thread = threads[mode];
    const options = chatOptions;
    const destination = el('conversation-destination');
    destination.textContent = options.available ? (options.provider === 'vllm' ? 'vLLM' : 'API') + '  /  ' + options.model : 'No endpoint';
    destination.title = destination.textContent;
    if (!thread) return;
    memoryButton.hidden = system;
    source.hidden = system;
    source.disabled = !!thread.pending || !!files.capture();
    source.querySelector('[data-local]').disabled = !localSystem();
    memoryButton.dataset.enabled = String(!!memoryRevision);
    memoryButton.textContent = memoryRevision ? 'Memory · On' : 'Memory · Off';
    memoryButton.disabled = !allowsMemory() || changingMemory || !!thread.pending;
    memoryButton.title = allowsMemory() ? 'Manage preferences for ' + memoryTarget() : 'Use localhost with a local model or a secure API';
    const blocked = !scope || (!options.available && !localSetupCommand())
      ? options.reason || 'Waiting for the Live endpoint.' : '';
    const publicOnly = system && !localSystem();
    if (system) {
      thread.empty.querySelector('h2').textContent = publicOnly ? 'Ask about AX4LAB' : 'What should we look into?';
      thread.empty.querySelector('.conversation-ideas').hidden = publicOnly;
    }
    el('conversation-history').hidden = system || !local;
    historyStore.paint();
    const busy = Boolean(thread.pending || (!system && historyStore.loading));
    editor.readOnly = busy;
    editor.placeholder = publicOnly ? 'Ask about the public documentation…' : system ? 'Ask about code or propose a fix…' : 'Message AX4LAB…';
    el('conversation-send').disabled = Boolean(blocked || busy || (!system && changingMemory) || !editor.value.trim());
    el('conversation-chat-file-pick').hidden = system;
    el('conversation-system-icon').hidden = !system;
    chip.hidden = system || !files.capture();
    if (!system && source.value && !source.disabled) {
      editor.placeholder = publicKinds.includes(source.value) ? 'Public search terms only…' : 'Enter a question or draft…';
    }
    el('conversation-scope').textContent = publicOnly ? 'Public Q&A only' : system ? 'Local only · Review before apply'
      : publicKinds.includes(source.value) ? 'External search' :
        local && !source.value && !files.capture() ? 'Review before Apply' : 'Read only';
    const feedback = el('conversation-feedback');
    feedback.dataset.busy = String(busy);
    const status = blocked || thread.error || (busy ? (system && !publicOnly ? 'Inspecting the source…' : 'Responding…') : '');
    if (feedback.textContent !== status) feedback.textContent = status;
  }

  function edit() {
    const thread = threads[mode];
    if (!thread) return;
    settings.invalidate();
    thread.draft = editor.value;
    if (mode === 'chat') historyStore.change();
    thread.error = '';
    sizeEditor(editor);
    update();
  }

  function show() {
    if (!active || mode !== 'chat') settings.invalidate();
    if (!active || mode !== 'chat') el('thread-dialog').close();
    if (dialog.open && (!active || mode !== 'chat')) dialog.close();
    const expanded = active && mode === 'orc';
    page.hidden = !active;
    dashboard.hidden = active;
    document.body.classList.toggle('in-conversation', active);
    shell.classList.toggle('in-conversation', active);
    chatEntry.setAttribute('aria-pressed',String(active));
    for (const p of pickers) p.close();
    for (const item of modes) item.setAttribute('aria-pressed',String(item.dataset.conversationMode === mode));
    setRuntimeLayout(expanded);
    slot.hidden = active && !expanded;
    window.ORCReview?.place(active ? mode : 'graph');
    el('conversation-body').hidden = mode === 'orc';
    for (const [key, thread] of Object.entries(threads)) thread.log.hidden = key !== mode;
    editor.value = threads[mode]?.draft || '';
    if (active && threads[mode]) sizeEditor(editor);
    update();
    window.applyLiveAgentLayoutMode?.();
    refreshRuntime();
    if (expanded) window.markLiveChatMessagesRead?.();
    window.dispatchEvent(new Event('resize'));
  }

  function selectPage(next) {
    if (next === active) return;
    active = next;
    show();
    window.handleLiveReportVisibility?.();
  }

  chatEntry.onclick = () => selectPage(true);
  el('live-agent-binder-list').addEventListener('click', event => {
    if (active && !event.ctrlKey && !event.metaKey && event.target.closest('.binder-tab')) selectPage(false);
  });
  for (const btn of modes) btn.onclick = () => {
    mode = btn.dataset.conversationMode;
    show();
  };

  function sync(session) {
    const id = session.planning_session_id, run = session.state?.run_id;
    if (!id || !run) return;
    if (!session.chat_options && !session.attachment_options && scope?.session_id === id && scope.run_id === run) return;
    chatOptions = session.chat_options || session.attachment_options || {};
    const next = {session_id:id, run_id:run, route_revision:chatOptions.route_revision};
    if (JSON.stringify(next) !== JSON.stringify(scope)) {
      scope = next;
      source.value = '';
      files.clear();
      resetThread('chat');
      resetThread('system');
      editor.value = '';
      if (dialog.open) dialog.close();
      memoryRequest++;
      memoryRevision = '';
      changingMemory = false;
      const ready = allowsMemory() ? memoryAction('status') : Promise.resolve();
      ready.then(()=>historyStore.start()).finally(update);
    }
    window.ORCReview?.sync(next, chatOptions);
    window.ORCReview?.place(active ? mode : 'graph');
    files.sync({...session, attachment_options:chatOptions});
    update();
  }

  async function post(suffix, payload, keepalive=false) {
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
    box.append(content);
    thread.empty.hidden = true;
    thread.log.append(box);
    return box;
  }

  function replyHeader(reply,text,source,line) {
    const header = element('header','');
    header.append(element('strong','',source ? 'System' : 'AX4LAB'));
    if (source) header.append(element('small','',source + ':' + line));
    const copy = element('button','', 'Copy');
    copy.onclick = async () => {
      try {await navigator.clipboard.writeText(text);copy.textContent = 'Copied';}
      catch {copy.textContent = 'Copy unavailable';}
    };
    header.append(copy);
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
    if (lane === 'system') {
      if (!localSystem()) return 'System changes require a local model on localhost. This endpoint allows public Q&A only.';
      if (threads.system.pending || threads.system.draft) return 'Keep or clear your existing System draft first.';
      threads.system.draft = value;
      mode = 'system';
      show();
      editor.focus();
      return '';
    }
    if (lane !== 'orc') return 'Unknown destination.';
    if (runtimeInput.value || !el('live-chat-file-chip').hidden) return 'ORC has unsent text or an attachment. Review it first.';
    const settings = [[el('live-chat-mode'),'ask'], [el('live-chat-target'),'orchestrator']];
    if (runtimeInput.disabled || runtimeInput.readOnly ||
        settings.some(([node, val]) => node.disabled || ![...node.options].some(o => !o.disabled && o.value === val)))
      return 'Orchestrator / Ask is not available.';
    for (const [node,val] of settings) {
      node.value = val;
      node.dispatchEvent(new Event('change',{bubbles:true}));
    }
    if (settings.some(([node,val]) => node.value !== val) || runtimeInput.value) return 'Check the ORC destination.';
    runtimeInput.value = value;
    runtimeInput.dispatchEvent(new Event('input',{bubbles:true}));
    window.LiveConversation.openOrc();
    runtimeInput.focus();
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
        answer.prepend(element('header','','AX4LAB'));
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
    if (evidence) {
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
    const current = mode, thread = threads[current], destination = scope;
    if (!thread || thread.pending || el('conversation-send').disabled) return;
    const message = editor.value.trim();
    const file = current === 'chat' ? files.capture() : null;
    const choice = current === 'chat' && !file ? source.value : '';
    if (localSetupCommand()) {
      if (await window.ResearchSetups.command(message) && mode === current && editor.value.trim() === message) {
        editor.value = '';
        edit();
      }
      return;
    }
    if (choice === 'orc' || choice === 'system') {
      thread.error = transfer(choice,message);
      if (!thread.error) source.value = '';
      update();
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
      if (destination !== scope || thread !== threads[current]) {
        if (data.settings) displaySettings(null,data.settings);
        return;
      }
      if (!data.answer) throw new Error('Empty response. Try again.');
      if (current === 'chat' && !data.device_summary && !data.settings) window.ORCReview?.offer(outgoing, message);
      if (current === 'chat' && !data.source && !data.device_summary) window.setLiveOrchestratorReady?.(true);
      file?.sent();
      if (choice) source.value = '';
      thread.draft = '';
      if (current === mode) {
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
      replyHeader(reply,answer,data.source,data.line);
      if (data.settings) {
        const eligible = local && active && current === 'chat' && mode === current && !choice && !file;
        displaySettings(eligible ? reply : null,data.settings);
      } else if (data.proposal) review(reply,data.proposal,destination);
      if (current === 'system' && data.device_summary && data.device_review) {
        const panel = element('div','conversation-review');
        reply.append(panel);
        window.AXExperimentDevices.render(panel, data.device_review, change => {
          if (destination !== scope || current !== mode || thread !== threads[current] || !localSystem())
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
        historyStore.change(temporary ? null : {question:message,answer:data.answer},true);
      }
      if (follow) {
        log.scrollTop = log.scrollHeight;
        if ((data.settings || data.card || data.evidence) && active && current === mode && reply.getBoundingClientRect().top < log.getBoundingClientRect().top)
          reply.scrollIntoView({block:'start'});
      }
    } catch (error) {
      if (destination !== scope) return;
      outgoing.remove();
      thread.empty.hidden = thread.history.length > 0;
      thread.error = error.message || 'Delivery unconfirmed. Check the connection.';
      file?.failed(thread.error);
    } finally {
      thread.pending = false;
      update();
    }
  }

  editor.oninput = edit;
  el('conversation-chat-file').addEventListener('change',()=>{ settings.invalidate(); historyStore.change(); });
  source.onchange = () => { settings.invalidate(); historyStore.change(); update(); editor.focus(); };
  editor.onkeydown = event => {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    form.requestSubmit();
  };
  form.onsubmit = submit;
  resetThread('chat');
  resetThread('system');
  window.LiveConversation = {
    openOrc() {
      mode = 'orc';
      if (active) show();
      else selectPage(true);
    },
    routeRevision: () => chatOptions.available ? scope?.route_revision : undefined,
    refreshRuntime,
    // Keep bilingual bootstrap content intact in the stored transcript.
    displayMessage(msg) {
      if (msg.role !== 'orchestrator' || msg.bootstrap !== true || msg.ok !== true || typeof msg.content !== 'string') return msg;
      const content = msg.content.split(/\r?\n/).filter(line=>!/\p{Script=Hangul}/u.test(line)).join('\n').trim();
      return {...msg,content:content || defaultGreeting};
    },
    showRuntimeIntro(messages) {
      const first = messages[0];
      const greeting = messages.length === 1 && first.role === 'orchestrator' && first.bootstrap === true
        && first.ok === true && typeof first.content === 'string' && first.content.trim();
      landing.hidden = messages.length > 0 && !greeting;
      landing.querySelector('.orc-greeting').textContent = greeting || defaultGreeting;
    },
    sync, currentDesign, get active() {return active;}, get runtimeActive() {return active && mode === 'orc';},
    attention(count) {
      const badge = el('live-orc-alert');
      badge.hidden = !count;
      badge.textContent = count > 99 ? '99+' : String(count);
      badge.title = count + ' unread messages or items needing attention';
    }
  };
  chatEntry.hidden = false;
  if (location.hash !== '#live-route-planning') {
    if (runtimeInput.value.trim()) mode = 'orc';
    selectPage(true);
  }
})();
