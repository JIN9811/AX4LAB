/* Service lifecycle and saved-task bindings use only Manipulation Bridge endpoints. */
(() => {
  const panel = document.getElementById('manipulation-operations-tab');
  if (!panel) return;
  const find = selector => panel.querySelector(selector);
  const output = find('[data-manipulation-status]');
  const tasks = find('[data-task-list]');
  const target = find('[data-task-target]');
  const open = find('[data-task-open]');
  const nextMode = find('[data-manipulation-mode]');
  const summary = document.getElementById('workspace-summary');
  const evidence = document.getElementById('workspace-evidence');
  const modeName = value => ({planning:'Robot · Planning', simulation:'Simulation'})[value] || 'Unknown';
  let editorUrl, revisionChange = '';
  function report(title, detail, service) {
    summary.dataset.operations = title;
    evidence.dataset.service = service;
    evidence.dataset.detail = detail;
    if (panel.classList.contains('active')) {
      summary.textContent = title;
      evidence.href = '#service-' + service;
      evidence.textContent = detail;
    }
  }
  const copy = find('[data-task-copy]');
  const download = find('[data-run-export]');
  const binding = find('[data-task-binding]');
  const hint = find('[data-task-hint]');
  // Only the displayed names change. Bindings always use the original ID and revision.
  const legacyTitles = new Map(Object.entries({
    "시편 이송 · 테이블 → UTM": "Specimen transfer · Table → UTM",
    "오른팔 · 프린터 → 저울 → UTM": "Right arm · Printer → Scale → UTM",
    "오른쪽 프린터 · 관측 → 파지 → 홈 복귀": "Right printer · Observe → Grasp → HOME",
    "왼팔 · 프린터 → 저울 → UTM": "Left arm · Printer → Scale → UTM",
    "시편을 쥔 왼팔 복귀": "Left arm · Return holding specimen",
    "순서와 반복 · 동작 모의": "Sequence and repeat · Simulation"
  }));
  const fields = new Map();
  let endpoints, refreshing = false, refreshError = '', catalogReady = false, mode, taskData = [];
  function notice(message) {
    output.hidden = !message;
    output.textContent = message;
  }
  async function request(url, options = {}) {
    const response = await fetch(url, {cache: 'no-store', ...options});
    const data = await response.json().catch(() => null);
    if (response.ok && data && data.ok !== false && data.success !== false) return data;
    const reason = data?.detail?.message || data?.message || data?.detail;
    if (data?.not_dispatched === true && typeof reason === 'string' &&
        !/[\r\n]|token|password|traceback|secret/i.test(reason))
      throw new Error(reason.slice(0, 500));
    if (typeof reason === 'string' && !/[\r\n<>]|token|password|traceback|secret/i.test(reason))
      throw new Error(reason.slice(0,180) + ' Check service status.');
    throw new Error('Request unconfirmed. Refresh service status before retrying.');
  }
  const left = find('[data-can-left]');
  const right = find('[data-can-right]');
  const save = find('[data-can-save]');
  const enable = find('[data-can-on]');
  const canStatus = find('[data-can-status]');
  let can, dirty = false, writing = false, reading = false, generation = 0, canError = '';

  function showAdapter(select, link, serial) {
    const matches = can.adapters.filter(a => a.serial === serial);
    const entries = new Set(can.adapters.map(a => a.serial).filter(Boolean));
    if (serial) entries.add(serial); // Never silently substitute a disconnected adapter.
    const values = ['', ...entries];
    if (JSON.stringify(values) !== select.dataset.values) {
      select.replaceChildren(...values.map(value => new Option(value || 'Select adapter', value)));
      select.dataset.values = JSON.stringify(values);
    }
    select.value = serial;
    select.disabled = writing;
    if (!serial || matches.length !== 1) {
      link.textContent = !serial ? '' : matches.length ? 'Duplicate serial' : 'Not detected';
      return false;
    }
    const {interface: port, up, bitrate} = matches[0];
    const rate = bitrate === 1000000 ? '1 Mbit/s' : bitrate ? bitrate / 1000 + ' kbit/s' : 'Rate unknown';
    link.textContent = [port, up ? 'UP' : 'DOWN', rate].join(' · ');
    return true;
  }

  function renderCan() {
    const hasLeft = showAdapter(left, find('[data-can-left-link]'), dirty ? left.value : can.pair.left || '');
    const hasRight = showAdapter(right, find('[data-can-right-link]'), dirty ? right.value : can.pair.right || '');
    const duplicate = left.value && left.value === right.value;
    const valid = hasLeft && hasRight && !duplicate;
    dirty = left.value !== (can.pair.left || '') || right.value !== (can.pair.right || '');
    save.disabled = writing || !valid || !dirty;
    enable.disabled = writing || !valid || dirty || !can.provisioned || can.ready || Boolean(can.error);
    find('[data-can-setup]').hidden = can.provisioned;
    canStatus.dataset.connected = !dirty && can.ready && !canError;
    const state = duplicate ? 'Select two different adapters' : dirty ? 'Unsaved pair' :
      can.ready ? 'Ready' : 'Not ready';
    const host = can.provisioned ? 'Host configured' : can.ready ? 'Host setup optional' : 'Host setup required';
    canStatus.textContent = [state, !dirty && host, canError || (!dirty && can.error)].filter(Boolean).join(' · ');
  }

  function editCan() {
    dirty = true;
    canError = '';
    renderCan();
  }
  left.addEventListener('change', editCan);
  right.addEventListener('change', editCan);
  save.addEventListener('click', () => updateCan('PUT'));
  enable.addEventListener('click', () => updateCan('POST'));

  async function updateCan(method = 'GET') {
    const write = method !== 'GET';
    if (writing || (!write && reading)) return;
    if (write) {
      if (method === 'PUT' ? save.disabled : enable.disabled) return;
      writing = true;
      generation++; // A poll already in flight must not replace a newer write result.
      canError = '';
      renderCan();
    } else {
      reading = true;
    }
    const current = generation;
    try {
      const url = method === 'POST' ? endpoints.can_on : endpoints.can;
      const data = await request(url, write ? {method, headers:{'Content-Type':'application/json'},
        body: JSON.stringify(method === 'PUT' ? {left:left.value, right:right.value} : {})} : {});
      if (current !== generation) return;
      can = data;
      if (write) dirty = false;
      else if (!dirty && (can.ready || can.error)) canError = '';
    } catch (error) {
      if (current !== generation) return;
      if (write) canError = error.message;
      else {
        left.disabled = right.disabled = save.disabled = enable.disabled = true;
        canStatus.dataset.connected = false;
        canStatus.textContent = 'Status unavailable · ' + error.message;
        return;
      }
    } finally {
      if (write) writing = false;
      else reading = false;
    }
    renderCan();
  }

  function select() {
    const chosen = taskData.find(item => item.id === tasks.value);
    const isaac = target.value === 'isaac';
    const title = chosen ? tasks.selectedOptions[0].textContent : '';
    const selection = find('#task-selection');
    if (selection.textContent !== title) selection.textContent = title;
    copy.disabled = !chosen || !catalogReady || !['planning','simulation'].includes(mode) || (isaac && mode !== 'planning');
    const capture = find('[data-task-record]');
    capture.disabled = copy.disabled || isaac || mode !== 'planning';
    capture.dataset.task = chosen?.id || '';
    capture.dataset.revision = chosen?.revision || '';
    const local = modeName(mode);
    const destination = isaac ? 'Isaac Sim' : local;
    const pending = mode && mode !== nextMode.value;
    find('[data-current-console]').textContent = (mode ? 'Running now · ' + local : 'Current mode unavailable') +
      (pending ? ' · ' + modeName(nextMode.value) + ' on next start' : '');
    target.options[0].textContent = 'Local · ' + local;
    target.options[1].disabled = mode === 'simulation';
    open.hidden = copy.disabled || !editorUrl;
    open.textContent = 'Open latest · ' + destination;
    copy.textContent = 'Copy binding' + (chosen ? ' · r' + chosen.revision : '') + ' · ' + destination;
    download.textContent = 'Export recent runs · ' + destination + ' · JSONL';
    if (!open.hidden) {
      const url = new URL(editorUrl, location.href);
      url.searchParams.set('task', chosen.id);
      url.searchParams.set('target', target.value);
      open.href = url.href;
    } else {
      open.removeAttribute('href');
    }
    download.disabled = !catalogReady || (isaac && mode !== 'planning');
    binding.parentElement.hidden = copy.disabled;
    binding.textContent = copy.disabled ? '' : JSON.stringify({mtc_task: {
      task_id: chosen.id, revision: chosen.revision, target: target.value, mode
    }});
    hint.textContent = refreshError ? 'Status unknown. Refresh to check the current target.' : !catalogReady ? 'Console offline · Saved names are read-only. Start the task console to reconnect.'
      : copy.disabled ? 'Select an available task and target.'
      : revisionChange + 'Open loads the latest saved task. Copy pins this revision. Export includes all tasks on this target.';
  }
  function updateTasks(items, ready, currentMode) {
    const previous = tasks.value;
    const old = taskData.find(t => t.id === previous);
    const updated = items.find(t => t.id === previous);
    if (old && updated && old.revision !== updated.revision)
      revisionChange = 'Saved revision changed from r' + old.revision + ' to r' + updated.revision + '. ';
    catalogReady = ready;
    mode = currentMode;
    if (!nextMode.dataset.edited && ['simulation','planning'].includes(mode)) nextMode.value = mode;
    if (JSON.stringify(items) !== JSON.stringify(taskData) || !tasks.options.length) {
      taskData = items;
      tasks.replaceChildren(...items.map(item => new Option((legacyTitles.get(item.name) || item.name) + ' · r' + item.revision, item.id)));
      if (!items.length) tasks.add(new Option(ready ? 'No saved tasks' : 'List unavailable', ''));
      if (items.some(item => item.id === previous)) tasks.value = previous;
      else if (previous) tasks.selectedIndex = -1;
    }
    tasks.disabled = !items.length;
    select();
  }
  function showState(id, value) {
    const field = fields.get(id);
    if (!field) return;
    const parts = [value.connected ? 'Connected' : value.state || 'Offline'];
    if (value.connected && value.state && value.state !== 'connected') parts.push(value.state);
    if (id === 'tasks' && value.connected) {
      const backend = value.status?.backend || {};
      parts.push(modeName(backend.mode), backend.ready === true ? 'ready' : backend.ready === false ? 'not ready' : 'readiness unknown');
    }
    if (value.state === 'stale' && value.timestamp) parts.push('last seen ' + new Date(value.timestamp * 1000).toLocaleString('en-GB', {hour12: false}));
    if (value.revision != null) parts.push('layout ' + value.revision, 'beds ' + value.bed_revision);
    if (value.connected && value.revision != null && (!value.revision_current || !value.bed_revision_current)) parts.push('out of sync');
    if (value.lifecycle?.phase === 'cleanup_failed') parts.push('Previous shutdown incomplete');
    field.dataset.connected = value.connected;
    field.dataset.warning = Boolean(value.lifecycle?.phase === 'cleanup_failed' ||
      value.connected && (value.state === 'disabled' || value.status?.backend?.ready === false ||
      value.revision != null && (!value.revision_current || !value.bed_revision_current)));
    field.textContent = parts.join(' · ');
    field.title = value.error || value.lifecycle?.error || value.status?.backend?.message || value.last_state || '';
  }
  async function refresh() {
    if (!endpoints || refreshing) return;
    if (endpoints.can && endpoints.can_on) {
      find('[data-can-panel]').hidden = false;
      updateCan();
    }
    refreshing = true;
    try {
      const {services, deployment} = await request(endpoints.services);
      for (const [id, value] of Object.entries(services)) showState(id, value);
      const runtime = find('[data-manipulation-runtime]');
      runtime.textContent = 'Execution source · ' + deployment.source + ' · ' + deployment.runtime_root;
      const online = services.tasks.connected;
      const backend = services.tasks.status?.backend;
      const isaac = target.value === 'isaac';
      const blocker = !online ? 'tasks' : isaac ? 'isaac'
        : backend?.mode === 'planning' && !services.planning?.connected ? 'planning'
        : backend?.mode === 'planning' && services.controller?.state === 'disabled' ? 'controller' : 'tasks';
      const status = blocker === 'isaac' && services.isaac?.connected ? 'Isaac scene connected · Check readiness in editor'
        : blocker === 'tasks' && online && backend?.ready === true ? 'Console ready'
        : 'Check ' + fields.get(blocker)?.closest('.service-line').firstChild.textContent;
      report((online ? 'Editor connected' : 'Console offline') + ' · ' + status, 'View ' + blocker + ' status', blocker);
      const items = online ? (await request(endpoints.tasks)).tasks : services.tasks.offline_index || [];

      if (refreshError && output.textContent === refreshError) notice('');
      refreshError = '';
      updateTasks(items, online, backend?.mode);
    } catch (error) {
      refreshError = 'Service status unavailable. Refresh status to reconnect.';
      report('Service status unknown', 'Check task console', 'tasks');
      for (const id of fields.keys()) showState(id,{state:'Unknown'});
      updateTasks(taskData, false);
      notice(refreshError);
    } finally { refreshing = false; }
  }
  function serviceRow(service) {
    const row = document.createElement('div');
    row.className = 'service-line';
    row.dataset.service = service.id;
    row.id = 'service-' + service.id;
    row.tabIndex = -1;
    const label = document.createElement('strong');
    label.textContent = service.label;
    const state = document.createElement('span');
    state.className = 'service-health';
    state.textContent = 'Checking…';
    fields.set(service.id, state);
    const actions = document.createElement('div');
    actions.className = 'button-row';
    row.append(label, state, actions);
    if (service.id === 'tasks') row.append(find('[data-console-options]'));
    for (const action of service.actions || []) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn';
      button.dataset.action = action;
      button.textContent = action === 'rviz' ? 'RViz' : action[0].toUpperCase() + action.slice(1);
      button.setAttribute('aria-label', service.label + ' ' + action);
      button.addEventListener('click', async () => {
        const independent = new Set(['stop', 'rviz']);
        const buttons = Array.from(actions.children).filter(b => b === button ||
          (!independent.has(b.dataset.action) && !independent.has(action) && !b.disabled));
        buttons.forEach(item => item.disabled = true);
        notice(service.label + ' · ' + action + ' requested');
        try {
          const url = endpoints.service_action.replace('{id}', service.id).replace('{action}', action);
          const result = await request(url, {method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(service.id === 'tasks' && action === 'start' ? {mode: nextMode.value} : {})});
          notice(service.label + ' · ' + action + (result.success === true ? ' acknowledged.' : ' unconfirmed. Refresh status.'));
        } catch (error) { notice(error.message); }
        finally { buttons.forEach(item => item.disabled = false); await refresh(); }
      });
      actions.append(button);
    }
    find('[data-manipulation-services]').append(row);
  }
  async function initialize() {
    try {
      const capabilities = await request(panel.dataset.capabilitiesEndpoint);
      endpoints = capabilities.endpoints;
      for (const item of capabilities.workspaces) {
        const link = document.createElement('a');
        if (item.id === 'tasks') editorUrl = item.url;
        if (item.id === 'vision') {
          for (const [label, hash] of [['Cameras','vision'],['Grasp models','grasp-models'],['STL files','grasp-stls']]) {
            const tool = link.cloneNode();
            tool.textContent = label;
            tool.className = 'btn';
            const url = new URL(item.url, location.href);
            url.hash = hash;
            tool.href = url.href;
            tool.target = '_blank'; tool.rel = 'noopener';
            find('[data-manipulation-workspaces]').append(tool);
          }
          continue;
        }
        link.className = 'btn'; link.textContent = item.label; link.href = item.url;
        link.target = '_blank'; link.rel = 'noopener';
        find('[data-manipulation-workspaces]').append(link);
      }
      for (const service of capabilities.services) serviceRow(service);
      serviceRow({id: 'controller', label: 'Motor controller'});
      if (!capabilities.services.some(item => item.id === 'isaac'))
        serviceRow({id: 'isaac', label: 'Isaac scene'});
      if (panel.classList.contains('active')) {
        await refresh();
        if (location.hash.startsWith('#service-')) document.getElementById(location.hash.slice(1))?.focus();
      }
    } catch (error) { notice(error.message); }
  }
  copy.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(binding.textContent); notice('Task binding copied.'); }
    catch { binding.parentElement.open = true; notice('Select and copy the task binding below.'); }
  });
  download.addEventListener('click', async () => {
    try {
      const response = await fetch(endpoints.receipts + '?download=true', {cache: 'no-store', headers: {'X-AX4LAB-Target': target.value}});
      if (!response.ok) throw new Error('Run history unavailable (' + response.status + ')');
      const link = document.createElement('a');
      link.href = URL.createObjectURL(await response.blob());
      link.download = target.value + '-runs.jsonl'; link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    } catch (error) { notice(error.message); }
  });
  find('[data-task-jump]').addEventListener('click', () => {
    tasks.closest('section').scrollIntoView({block:'start'});
    (tasks.disabled ? target : tasks).focus({preventScroll:true});
  });
  nextMode.addEventListener('change', () => { nextMode.dataset.edited = 'true'; select(); });
  target.addEventListener('change', () => { select(); refresh(); });
  tasks.addEventListener('change', () => { revisionChange = ''; select(); });
  evidence.addEventListener('click', event => {
    if (!panel.classList.contains('active')) return;
    event.preventDefault();
    document.getElementById('service-' + evidence.dataset.service)?.focus();
  });
  find('[data-manipulation-refresh]').addEventListener('click', refresh);
  const visibleRefresh = () => { if (!document.hidden && panel.classList.contains('active')) refresh(); };
  new MutationObserver(visibleRefresh).observe(panel, {attributes:true, attributeFilter:['class']});
  setInterval(visibleRefresh, 5000);
  initialize();
})();
