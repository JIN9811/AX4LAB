// Local conversation is deliberately separate from planning intake and its transcript.
(() => {
  const el = id => document.getElementById(id);
  const page = el('live-chat-page');
  if (!page || !window.createLiveAttachment) return;
  const slot = el('conversation-runtime');
  const dashboard = el('live-orc-page');
  const shell = page.closest('main');
  const chatEntry = el('live-tab-chat');
  const modes = [...page.querySelectorAll('[data-conversation-mode]')];
  const editor = el('conversation-text');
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
      ['Plan an experiment', 'Help me plan an experiment for '],
      ['Review setup', 'Review the current experiment setup and identify missing inputs.'],
      ['Check progress', 'Summarize the current run and any pending approvals.']
    ] : system ? [
      ['Guardian decision', 'Explain the latest Guardian decision using guardian_gate.py.'],
      ['Inspect startup', 'Review live_boot.js for potential startup delays.']
    ] : [
      ['Compare designs', 'Compare gyroid and honeycomb structures for '],
      ['Explain a result', 'Help me interpret this experiment result: '],
      ['Plan an experiment', 'Help me plan a compression study for ']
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
    const heading = orc ? 'Welcome to AX4LAB' : system ? 'Review the code' : 'What are you working on?';
    empty.append(mark, element('h2','',heading));
    if (orc) empty.append(element('p','orc-greeting',defaultGreeting));
    empty.append(ideas);
    return empty;
  }

  function resetThread(kind) {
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
  const defaultGreeting = 'Hello! What experiment would you like to plan?';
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

  function update() {
    const system = mode === 'system', thread = threads[mode];
    const options = chatOptions;
    const destination = el('conversation-destination');
    destination.textContent = options.available ? (options.provider === 'vllm' ? 'vLLM' : 'API') + '  /  ' + options.model : 'No endpoint';
    destination.title = destination.textContent;
    if (!thread) return;
    memoryButton.hidden = system;
    memoryButton.dataset.enabled = String(!!memoryRevision);
    memoryButton.textContent = memoryRevision ? 'Memory · On' : 'Memory · Off';
    memoryButton.disabled = !allowsMemory() || changingMemory || !!thread.pending;
    memoryButton.title = allowsMemory() ? 'Manage preferences for ' + memoryTarget() : 'Use localhost with a local model or a secure API';
    const blocked = !scope || !options.available ? options.reason || 'Waiting for the Live endpoint.' : '';
    const publicOnly = system && !localSystem();
    if (system) {
      thread.empty.querySelector('h2').textContent = publicOnly ? 'Ask about AX4LAB' : 'Review the code';
      thread.empty.querySelector('.conversation-ideas').hidden = publicOnly;
    }
    const busy = Boolean(thread.pending);
    editor.readOnly = busy;
    editor.placeholder = publicOnly ? 'Ask about the public documentation…' : system ? 'Ask about code or propose a fix…' : 'Message AX4LAB…';
    el('conversation-send').disabled = Boolean(blocked || busy || (!system && changingMemory) || !editor.value.trim());
    el('conversation-chat-file-pick').hidden = system;
    el('conversation-system-icon').hidden = !system;
    chip.hidden = system || !files.capture();
    el('conversation-scope').textContent = publicOnly ? 'Public Q&A only' : system ? 'Local only · Review before apply' : 'Conversation only';
    const feedback = el('conversation-feedback');
    feedback.dataset.busy = String(busy);
    const status = blocked || thread.error || (busy ? (system && !publicOnly ? 'Inspecting the source…' : 'Responding…') : '');
    if (feedback.textContent !== status) feedback.textContent = status;
  }

  function edit() {
    const thread = threads[mode];
    if (!thread) return;
    thread.draft = editor.value;
    thread.error = '';
    sizeEditor(editor);
    update();
  }

  function show() {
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
    window.ORCReview?.sync(next, chatOptions, session);
    if (JSON.stringify(next) !== JSON.stringify(scope)) {
      scope = next;
      files.clear();
      resetThread('chat');
      resetThread('system');
      editor.value = '';
      if (dialog.open) dialog.close();
      memoryRequest++;
      memoryRevision = '';
      changingMemory = false;
      if (allowsMemory()) memoryAction('status');
    }
    files.sync({...session, attachment_options:chatOptions});
    update();
  }

  async function post(suffix, payload) {
    const res = await fetch('/api/planning/chat' + suffix, {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)
    });
    const result = await res.json();
    if (!res.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Check the request and try again.');
    return result;
  }

  function review(box, proposal, destination) {
    const panel = element('div','conversation-review');
    const pre = element('pre');
    for (const line of proposal.diff.split('\n')) {
      pre.append(element('span', line.startsWith('+') ? 'added' : line.startsWith('-') ? 'removed' : '', line + '\n'));
    }
    const apply = element('button','','Apply to main');
    const note = element('span','','Passed · ' + proposal.test);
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
    box.append(content);
    thread.empty.hidden = true;
    thread.log.append(box);
    return box;
  }

  async function submit(event) {
    event.preventDefault();
    const current = mode, thread = threads[current], destination = scope;
    if (!thread || thread.pending || el('conversation-send').disabled) return;
    const message = editor.value.trim();
    const file = current === 'chat' ? files.capture() : null;
    const remember = current === 'chat' && !file && message.match(/^(?:remember|기억해줘|기억해)(?:\s*:\s*|\s+)(.+)$/is);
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
      const memory = current === 'chat' && memoryRevision && !file ? {memory_revision:memoryRevision} : {};
      const data = await post('',{...destination, ...payload, ...memory, mode:current, message,
        ...(publicOnly ? {public_question:true} : {history:file && memoryRevision ? [] : thread.history})});
      if (destination !== scope || thread !== threads[current]) return;
      if (!data.answer) throw new Error('Empty response. Try again.');
      if (current === 'chat') window.ORCReview?.offer(outgoing, message);
      if (current === 'chat' && !data.source) window.setLiveOrchestratorReady?.(true);
      file?.sent();
      thread.draft = '';
      if (current === mode) {
        editor.value = '';
        sizeEditor(editor);
      }
      thread.history.push({question:message,answer:data.answer.slice(0,2000)});
      thread.history = thread.history.slice(-4);
      const follow = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
      const reply = entry(thread,'reply',data.answer);
      const header = element('header','');
      header.append(element('strong','',data.source ? 'System' : 'AX4LAB'));
      if (data.source) header.append(element('small','',data.source + ':' + data.line));
      const copy = element('button','', 'Copy');
      copy.onclick = async () => {
        try {await navigator.clipboard.writeText(data.answer);copy.textContent = 'Copied';}
        catch {copy.textContent = 'Copy unavailable';}
      };
      header.append(copy);
      reply.prepend(header);
      if (data.proposal) review(reply,data.proposal,destination);
      if (follow) log.scrollTop = log.scrollHeight;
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
  editor.onkeydown = event => {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    form.requestSubmit();
  };
  form.onsubmit = submit;
  resetThread('chat');
  resetThread('system');
  window.LiveConversation = {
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
    sync, get active() {return active;}, get runtimeActive() {return active && mode === 'orc';},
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
