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
        const hint = node('small','RS · Transfer task required · Automatic clearance unavailable');
        hint.className = 'device-warning';
        panel.append(hint);
        request('/api/manipulation/services').then(info => {
          hint.append(info.services?.tasks?.connected ? ' · Task service online' : ' · Task service offline');
        }).catch(() => hint.append(' · Task service unknown'));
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
      row.append(node('span',item.label), node('small',state));
      panel.append(row);
    }
    panel.append(status);
    host.replaceChildren(panel);
  }
  window.AXExperimentDevices = {render};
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
