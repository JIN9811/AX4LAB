/* Shared catalog projection. Adding/removing registrations never controls a server. */
window.AX4LABModelCards = {
  errors: new Map(),
  setError(endpointId, message) {
    this.errors.set(endpointId, message);
    if (this.last) this.render(...this.last);
  },
  setPending(endpointId, operation) {
    if (endpointId) this.errors.delete(endpointId);
    this.pending = endpointId ? {model: `endpoint:${endpointId}`, operation} : null;
    if (this.last) this.render(...this.last);
  },
  render(rows, statuses, roles, options = {}) {
    const host = document.getElementById('registered-model-cards');
    if (!host) return;
    this.last = [rows, statuses, roles, options];
    const {busy = false, managedEnabled = false} = options;
    const pending = this.pending || options.pendingAction;
    const byModel = new Map((statuses || []).map(item => [item.model, item]));
    for (const item of rows || []) {
      if (byModel.get(`endpoint:${item.id}`)?.loaded && !pending) this.errors.delete(item.id);
    }
    const signature = JSON.stringify([rows, statuses, roles, busy, managedEnabled, pending, [...this.errors]]);
    if (host.dataset.signature === signature) return;
    host.dataset.signature = signature;
    host.replaceChildren();
    const assigned = item => roles?.orchestrator_endpoint === item.id || roles?.worker_endpoint === item.id;
    for (const item of [...(rows || [])].sort((a, b) => Number(assigned(b)) - Number(assigned(a)))) {
      const reference = `endpoint:${item.id}`;
      const status = byModel.get(reference);
      const updating = pending?.model === reference;
      const state = updating ? `${pending.operation}ing` : item.managed ? (status?.state || 'unknown') : 'registered';
      const chip = document.createElement('div');
      chip.className = `model-chip ${state === 'loaded' ? 'is-loaded' : ''}`;
      chip.dataset.model = reference;
      chip.dataset.endpointId = item.id;
      chip.dataset.state = state;
      const dot = document.createElement('span'); dot.className = 'chip-dot';
      const copy = document.createElement('div'); copy.className = 'model-copy';
      const label = document.createElement('small');
      const assignments = [];
      if (roles?.orchestrator_endpoint === item.id) assignments.push('Orchestrator');
      if (roles?.worker_endpoint === item.id) assignments.push('Worker / vision');
      if (roles?.orchestrator_fallback === item.id || roles?.worker_fallback === item.id) assignments.push('Fallback');
      const target = item.management_id || status?.management_id;
      const hostType = target?.startsWith('docker:') ? 'Docker' : status?.deployment ? 'Kubernetes' : '';
      label.textContent = [...(assignments.length ? assignments : ['Unassigned']), hostType].filter(Boolean).join(' · ');
      const name = document.createElement('strong'); name.textContent = item.label || item.id;
      const served = document.createElement('small');
      const stateLabel = state[0].toUpperCase() + state.slice(1);
      const progress = state === 'loading' ? status?.progress || (status?.deployment && !status.desired_replicas
        ? 'Waiting for cluster' : '') : '';
      served.textContent = [item.served_model, item.managed ? stateLabel : '', progress].filter(Boolean).join(' · ');
      copy.append(label, name, served);
      const error = !updating && (this.errors.get(item.id) || status?.error);
      if (error) {
        const note = document.createElement('small');
        note.className = 'model-action-error';
        note.textContent = error;
        copy.append(note);
      }
      chip.title = [item.label || item.id, item.served_model, stateLabel, item.base_url, status?.error].filter(Boolean).join(' · ');
      const actions = document.createElement('div'); actions.className = 'model-actions';
      const statusDot = document.createElement('span'); statusDot.className = `model-load-dot ${updating ? 'loading' : state}`;
      statusDot.title = status?.error || stateLabel;
      actions.append(statusDot);
      if (item.managed) {
        for (const [operation, caption] of [['load','Load'],['unload','Unload']]) {
          const button = document.createElement('button');
          button.type = 'button'; button.className = `btn mini model-${operation}-btn`;
          button.dataset.model = reference; button.dataset.endpointId = item.id; button.dataset.modelAction = operation;
          button.textContent = updating && pending.operation === operation ? stateLabel + '…' : caption;
          button.title = `${caption} ${item.label || item.id} · ${item.base_url}`;
          if (operation === 'load' && !assignments.length) button.title += ' · Not assigned to chat or workers';
          button.disabled = busy || Boolean(pending) || !managedEnabled || !status || (operation === 'load'
            ? ['loaded','loading'].includes(state) : !['loaded','loading'].includes(state));
          actions.append(button);
        }
      } else {
        const note = document.createElement('small'); note.textContent = 'Registered'; actions.append(note);
      }
      chip.append(dot, copy, actions); host.append(chip);
    }
    if (!rows?.length) host.textContent = 'No local endpoints registered.';
    const count = document.getElementById('registered-model-count');
    if (count) count.textContent = `${rows?.length || 0} endpoints`;
  }
};
