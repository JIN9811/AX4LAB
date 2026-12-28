// The main dialog and local System review share one operator-confirmed selection.
(() => {
  'use strict';
  const base = '/api/experiment/devices';
  function node(tag, text) {
    const el = document.createElement(tag);
    if (text != null) el.textContent = text;
    return el;
  }
  async function request(url, change) {
    const response = await fetch(url, {
      mode:'same-origin', redirect:'error', cache:'no-store',
      ...(change && {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(change)})
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Request failed.');
    return data;
  }
  // A tab is a local view. Only Apply in /printer can change the fleet policy.
  const escape = value => String(value ?? '').replace(/[&<>"']/g,
    c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const workspace = id => '/printer?profile_id=' + encodeURIComponent(id);
  function printerName(row, rows) {
    const name = item => item.label || item.device_name || item.profile_id;
    const duplicate = rows.some(other => other.profile_id !== row.profile_id && name(other) === name(row));
    return duplicate ? name(row) + ' · …' + row.profile_id.slice(-6) : name(row);
  }
  let rows = [], active = '', viewed = '', scope = '', loading, mounted = false;
  const assigned = state => state?.run_metadata?.specimen_result?.device_assignment?.printer_profile_id;
  const primary = state => assigned(state) || active;
  const key = state => JSON.stringify([state?.run_id, state?.experiment_id, state?.loop_count, primary(state)]);
  function select(id, state) {
    if (!rows.some(row => row.profile_id === id)) return;
    scope = key(state);
    viewed = id;
  }
  function current(state) {
    const id = scope === key(state) ? viewed : primary(state);
    return rows.find(row => row.profile_id === id) || rows.find(row => row.profile_id === primary(state))
      || (!primary(state) ? rows[0] : null);
  }
  function secondary(state) {
    const row = current(state);
    return Boolean(row && (row.read_only || !row.enabled || row.profile_id !== primary(state)));
  }
  async function loadFleet() {
    if (!loading) loading = request('/api/printer/fleet').then(data => {
      if (!Array.isArray(data.available_printers)) return;
      rows = data.available_printers;
      active = data.active_profile_id || '';
    }).finally(() => { loading = null; });
    return loading;
  }
  function tabs(position, state) {
    const row = current(state);
    if (!row) return '';
    const selected = row.profile_id;
    const role = item => item.read_only ? 'Read only' : !item.enabled ? 'Disabled' :
      item.profile_id === assigned(state) ? 'Assigned' : item.profile_id === active ? 'Selected' : '';
    const panelId = position + '-printer-info';
    const tab = item => {
      const on = item.profile_id === selected;
      const marker = role(item);
      return '<button type="button" role="tab" aria-controls="' + panelId + '" id="' +
        panelId + '-' + escape(item.profile_id) + '" data-printer-id="' + escape(item.profile_id) +
        '" aria-selected="' + on + '" tabindex="' + (on ? 0 : -1) + '">' + escape(printerName(item,rows)) +
        (marker ? '<small>' + marker + '</small>' : '') + '</button>';
    };
    const details = [row.device_name && row.device_name !== row.label ? row.device_name : '',
      row.station, row.camera_key && !row.read_only ? row.camera_key : ''].filter(Boolean);
    if (state && secondary(state)) {
      const jobs = (state.specimen_pipeline?.items || []).filter(item => item.printer === selected);
      for (const job of jobs) details.push('#' + job.ordinal + ' · ' + String(job.status || 'pending').replaceAll('_', ' '));
    }
    return '<div role="tablist" aria-label="Printers">' + rows.map(tab).join('') + '</div>' +
      '<div role="tabpanel" id="' + panelId + '" aria-labelledby="' + panelId + '-' + escape(selected) +
      '"><span>' + escape(details.join(' · ') || selected) + '</span><a data-printer-workspace href="' +
      escape(workspace(selected)) + '" target="_blank" rel="noopener">' +
      (row.read_only ? 'Open monitor' : 'Open workspace') + ' ↗</a></div>';
  }
  function mount(host, getState, repaint) {
    if (mounted) return;
    mounted = true;
    const reload = () => loadFleet().then(repaint).catch(() => {}); // Keep the generic workspace link available.
    window.addEventListener('focus', reload);
    const navigate = event => {
      const tab = event.target.closest('[role="tab"][data-printer-id]');
      if (!tab) return;
      let id = tab.dataset.printerId;
      if (event.type === 'keydown') {
        const i = rows.findIndex(item => item.profile_id === id);
        const next = {ArrowLeft:i-1, ArrowRight:i+1, Home:0, End:rows.length-1}[event.key];
        if (!Number.isInteger(next)) return;
        event.preventDefault();
        id = rows[(next + rows.length) % rows.length].profile_id;
      }
      select(id, getState());
      repaint();
      host.querySelector('[data-printer-id][aria-selected="true"]')?.focus();
    };
    host.addEventListener('click', navigate);
    host.addEventListener('keydown', navigate);
    reload();
  }
  window.AXPrinterFleet = {load:loadFleet, mount, primary, select, current, secondary, tabs, printerName, workspace};
  const dashboard = document.getElementById('dashboard-printer-tabs');
  if (dashboard) mount(dashboard, () => null, () => {
    dashboard.innerHTML = tabs('dashboard');
    dashboard.hidden = !rows.length;
  });
  function render(host, view, apply, notice = '') {
    const panel = node('div');
    panel.className = 'experiment-picker';
    const status = node('div', notice);
    status.setAttribute('role','status');
    panel.append(node('small', 'For new experiments only. Selection does not start equipment.'));
    const controls = [];
    for (const [role, title] of [['robot','Robot'], ['utm','UTM']]) {
      const group = view.roles[role];
      const row = node('div');
      const label = node('label',title);
      const select = node('select');
      select.setAttribute('aria-label',title);
      select.add(new Option('Off',''));
      for (const option of group.options) select.add(new Option(option.label, option.profile_id));
      const selected = group.selected || '';
      if (selected && !group.options.some(o => o.profile_id === selected)) {
        select.add(new Option('Unavailable', selected));
        select.lastChild.disabled = true;
      }
      select.value = selected;
      const original = select.selectedOptions[0].text;
      const save = node('button','Apply');
      save.type = 'button';
      save.setAttribute('aria-label','Apply ' + title);
      const inherited = group.inherited && !select.selectedOptions[0].disabled;
      save.disabled = !inherited;
      if (inherited) save.textContent = 'Pin';
      controls.push({select,save,inherited});
      select.onchange = () => {
        const changed = select.value !== selected;
        save.textContent = inherited && !changed ? 'Pin' : 'Apply';
        for (const item of controls) {
          item.select.disabled = changed && item.select !== select;
          item.save.disabled = changed ? item.select !== select : !item.inherited;
        }
        status.textContent = !changed ? '' : 'Pending · ' + title + ': ' + original + ' → ' + select.selectedOptions[0].text;
      };
      save.onclick = async () => {
        const target = select.selectedOptions[0].text;
        const description = select.value === selected ? 'Pin ' + target : original + ' → ' + target;
        if (!confirm(title + ': ' + description + '\nApply to new experiments?')) return;
        for (const item of controls) item.save.disabled = item.select.disabled = true;
        status.textContent = 'Saving…';
        try {
          const updated = await apply({role, profile_id:select.value || null, revision:view.revision, confirmed:true});
          document.dispatchEvent(new Event('experiment-devices-changed'));
          if (panel.isConnected) render(host, updated, apply, title + ' · ' + target + ' saved');
        } catch (error) {
          select.onchange();
          status.textContent = error.message || 'Check the current selection before retrying.';
          status.className = 'device-warning';
        }
      };
      label.append(select);
      row.append(label, save);
      panel.append(row);
      if (role === 'robot' && group.requires_task_binding) {
        const hint = node('small','RS · Checking task console…');
        hint.className = 'device-warning';
        panel.append(hint);
        request(base + '/capabilities').then(info => {
          hint.textContent = view.revision === info.revision ? summary(info) : 'Devices changed · refresh';
        }).catch(() => { hint.textContent = 'RS · Status unavailable'; });
      } else if (role === 'robot' && selected && !group.policy_matches) {
        panel.append(node('small','Saved policy does not match this robot.'));
      }
    }
    const fleet = view.roles.printer;
    const link = node('a','Printer workspace ↗');
    link.href = '/printer';
    link.target = '_blank';
    link.rel = 'noopener';
    const header = node('div');
    header.append(node('strong','Printers · ' + (fleet.policy || 'Not configured')),link);
    panel.append(header);
    for (const item of fleet.options) {
      const state = item.read_only ? 'Read only' : !item.enabled ? 'Disabled' :
        fleet.selected === item.profile_id ? 'Selected' : fleet.allowed.includes(item.profile_id) ? 'Eligible' : 'Not selected';
      const row = node('div');
      const target = node('a',printerName(item,fleet.options));
      target.href = workspace(item.profile_id);
      target.target = '_blank';
      target.rel = 'noopener';
      row.append(target, node('small',state));
      panel.append(row);
    }
    panel.append(status);
    host.replaceChildren(panel);
  }
  function summary(info) {
    const tasks = info.transfer?.candidates || [];
    return [info.inventory === 'live_index' ? 'RS · Live index' :
      info.inventory === 'offline_index' ? 'RS · Saved only' : 'RS · Unavailable',
      ...tasks.filter(t => ['printer_left','printer_right'].includes(t.pickup))
        .map(t => (t.pickup === 'printer_left' ? 'Left' : 'Right')+' v'+t.revision),
      info.scale_connected ? 'CAS connected' : 'Check CAS',
      info.clearance?.task ? 'Review removal v'+info.clearance.task.revision :
        info.clearance?.candidate ? 'Removal · saved only' : 'No verified removal task'].join('  ·  ');
  }
  let cache, pending, refreshed = 0, generation = 0;
  document.addEventListener('experiment-devices-changed', () => {
    generation++; cache = null; refreshed = 0; pending = null;
  });
  function idleStatus(repaint) {
    if (!pending && Date.now() - refreshed > 12000 && !document.hidden) {
      const key = generation;
      pending = request(base + '/capabilities').catch(() => null).then(info => {
        if (key !== generation) return;
        const next = info?.executor === 'saved_mtc' ? {summary:summary(info), inventory:info.inventory,
          robot:info.robot, scaleConnected:info.scale_connected, removal:info.clearance?.task?.task_id,
          utm:info.roles.utm?.options?.find(p=>p.profile_id===info.roles.utm.selected)?.label,
          review:info.workcell?.reasons,
          printers:info.roles.printer.options, candidates:info.transfer?.candidates || [],
          clearance:info.clearance?.task?.revision} : null;
        const changed = JSON.stringify(next) !== JSON.stringify(cache);
        cache = next; refreshed = Date.now(); pending = null;
        if (changed) repaint();
      });
    }
    return cache;
  }
  window.AXExperimentDevices = {render, idleStatus, summary};
  const dialog = document.getElementById('experiment-devices-dialog');
  const open = document.getElementById('open-experiment-devices');
  if (!dialog || !open) return;
  const host = document.getElementById('experiment-devices-body');
  async function load() {
    const loading = node('p','Loading…');
    host.replaceChildren(loading);
    try {
      const view = await request(base);
      if (loading.isConnected) render(host, view, change => request(base + '/apply', change));
    } catch (error) {
      loading.textContent = error.message;
    }
  }
  open.onclick = () => { dialog.showModal(); load(); };
  dialog.onclose = () => host.replaceChildren();
})();
