/* Service lifecycle and saved-task bindings use only Manipulation Bridge endpoints. */
(() => {
  const panel = document.getElementById('manipulation-operations-tab');
  if (!panel) return;
  const find = selector => panel.querySelector(selector);
  const output = find('[data-manipulation-status]');
  const tasks = find('[data-task-list]');
  const target = find('[data-task-target]');
  const open = find('[data-task-open]');
  let editorUrl;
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
    if (response.ok) return response.json();
    const data = await response.json().catch(() => ({}));
    throw new Error(data.detail || data.error || 'Request failed (' + response.status + ')');
  }
  function select() {
    const chosen = taskData.find(item => item.id === tasks.value);
    const isaac = target.value === 'isaac';
    const title = chosen ? tasks.selectedOptions[0].textContent : '';
    const selection = find('#task-selection');
    if (selection.textContent !== title) selection.textContent = title;
    copy.disabled = !chosen || !catalogReady || !['planning','simulation'].includes(mode) || (isaac && mode !== 'planning');
    open.hidden = !chosen || !catalogReady || !editorUrl;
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
    hint.textContent = !catalogReady ? 'Console offline · Saved names are read-only. Start the task console to reconnect.'
      : copy.disabled ? 'Select an available task and target.'
      : 'Use this revision in an experiment. Copying does not run the task or grant motion approval.';
  }
  function updateTasks(items, ready, currentMode) {
    const previous = tasks.value;
    catalogReady = ready;
    mode = currentMode;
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
      const backend = value.status.backend;
      parts.push(backend.mode, backend.ready ? 'ready' : 'not ready');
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
    refreshing = true;
    try {
      const {services, deployment} = await request(endpoints.services);
      for (const [id, value] of Object.entries(services)) showState(id, value);
      const runtime = find('[data-manipulation-runtime]');
      runtime.textContent = 'Execution source · ' + deployment.source + ' · ' + deployment.runtime_root;
      const online = services.tasks.connected;
      const items = online ? (await request(endpoints.tasks)).tasks : services.tasks.offline_index || [];
      updateTasks(items, online, services.tasks.status?.backend?.mode);
      if (refreshError && output.textContent === refreshError) notice('');
      refreshError = '';
    } catch (error) {
      updateTasks(taskData, false);
      refreshError = error.message;
      notice(refreshError);
    } finally { refreshing = false; }
  }
  function serviceRow(service) {
    const row = document.createElement('div');
    row.className = 'service-line';
    row.dataset.service = service.id;
    const label = document.createElement('strong');
    label.textContent = service.label;
    const state = document.createElement('span');
    state.className = 'service-health';
    state.textContent = 'Checking…';
    fields.set(service.id, state);
    const actions = document.createElement('div');
    actions.className = 'button-row';
    row.append(label, state, actions);
    for (const action of service.actions || []) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn';
      button.dataset.action = action;
      button.textContent = action === 'rviz' ? 'RViz' : action[0].toUpperCase() + action.slice(1);
      button.setAttribute('aria-label', service.label + ' ' + action);
      button.addEventListener('click', async () => {
        const buttons = Array.from(actions.children);
        buttons.forEach(item => item.disabled = true);
        notice(service.label + ' · ' + action + ' requested');
        try {
          const url = endpoints.service_action.replace('{id}', service.id).replace('{action}', action);
          const result = await request(url, {method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({mode: find('[data-manipulation-mode]').value})});
          notice(result.output || result.message || (result.success ? 'Completed' : 'Failed'));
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
        link.className = 'btn'; link.textContent = item.label; link.href = item.url;
        link.target = '_blank'; link.rel = 'noopener';
        find('[data-manipulation-workspaces]').append(link);
      }
      for (const service of capabilities.services) serviceRow(service);
      serviceRow({id: 'controller', label: 'Motor controller'});
      serviceRow({id: 'isaac', label: 'Isaac scene'});
      if (panel.classList.contains('active')) await refresh();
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
  target.addEventListener('change', select);
  tasks.addEventListener('change', select);
  find('[data-manipulation-refresh]').addEventListener('click', refresh);
  const visibleRefresh = () => { if (!document.hidden && panel.classList.contains('active')) refresh(); };
  new MutationObserver(visibleRefresh).observe(panel, {attributes:true, attributeFilter:['class']});
  setInterval(visibleRefresh, 5000);
  initialize();
})();
