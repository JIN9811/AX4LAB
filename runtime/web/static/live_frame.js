// A read-only summary of the run. Agent navigation must not change these values.
(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const meter = el('live-cycle-meter');
  if (!meter) return;
  const compact = window.matchMedia('(max-width:960px)');
  const indicators = document.querySelector('.frame-instruments');
  const modeChip = el('live-mode');
  function arrange() {
    if (compact.matches) {
      el('live-mobile-metrics').append(modeChip, indicators);
    } else {
      el('live-experiment').after(modeChip);
      document.querySelector('.frame-connection').before(indicators);
    }
  }
  compact.addEventListener('change', arrange);
  arrange();

  const details = el('live-run-details');
  const experiment = el('live-experiment');
  function positionDetails() {
    const header = experiment.closest('header');
    details.style.setProperty('--anchor-x', experiment.getBoundingClientRect().left + 'px');
    details.style.setProperty('--anchor-y', header.getBoundingClientRect().bottom + 6 + 'px');
  }
  details.addEventListener('beforetoggle', event => {
    if (event.newState === 'open') positionDetails();
  });
  window.addEventListener('resize', () => {
    if (details.matches(':popover-open')) positionDetails();
  });

  function session({name, goal, runId, mode, cycleLabel, cycleContract, currentCycle, running, experiment, queue}) {
    const graph = experiment?.id && [experiment.id, String(experiment.revision || '').slice(0, 10)].filter(Boolean).join(' · ');
    for (const [key, value] of [['live-applied-graph',graph],['live-queue',queue]]) {
      const line = el(key);
      if (line) {
        line.hidden = !value;
        line.textContent = value || '';
      }
    }
    el('live-experiment-name').textContent = name;
    el('live-experiment').title = name + ' · Show experiment details';
    el('live-experiment-goal').textContent = typeof goal === 'string' && goal.trim() ? goal : name;
    el('live-run-id').textContent = runId;
    const lab = el('live-virtual-lab-link');
    if (lab) {
      const hasRun = /^(run-|[0-9]{8}_[0-9]{6}_KST_Experiment_)/.test(runId);
      lab.href = '/static/virtual-lab.html' + (hasRun ? '?run_id=' + encodeURIComponent(runId) : '') + '#progress';
    }
    el('live-mode').textContent = mode;
    const label = el('planning-cycle-label');
    const unlimited = cycleContract?.unlimited === true || cycleContract?.total_cycles === 'unlimited';
    const total = Number(cycleContract?.total_cycles ?? cycleLabel.split('/')[1]);
    const bounded = !unlimited && Number.isSafeInteger(total) && total > 0;
    const current = Number.isSafeInteger(currentCycle) ? currentCycle : 0;
    const text = bounded ? `Cycle ${current}/${total}` : unlimited ? `Cycle ${current}/∞` : `Cycle ${current}`;
    label.textContent = text;
    label.title = unlimited ? 'Unlimited cycles' : bounded ? text : 'Total cycles not specified';
    meter.hidden = !bounded || current > total;
    if (meter.hidden) {
      meter.removeAttribute('value');
      meter.removeAttribute('max');
      meter.removeAttribute('title');
    } else {
      meter.max = total;
      meter.value = current;
      meter.title = text;
    }
    meter.parentElement.classList.toggle('open-ended', unlimited && running);
    meter.style.setProperty('--cycle-count', bounded && total <= 32 ? total : 1);
  }

  function connection(stream, sync, age) {
    const chip = el('live-connection');
    const label = stream === 'error' ? 'Stream issue'
      : sync === 'error' ? 'Sync issue'
      : sync === 'stale' ? 'Sync delayed'
      : stream === 'idle' ? 'Offline'
      : stream === 'live' && (sync === 'ok' || (sync === 'refreshing' && age !== '-'))
        ? 'Connected' : 'Connecting';
    chip.textContent = label;
    chip.dataset.tone = label === 'Connected' ? 'ok' : label === 'Connecting' ? 'idle' : 'warning';
    chip.title = el('live-stream-chip').title + ' ' + el('live-sync-chip').title;
  }

  const frame = el('live-frame');
  const navigation = el('live-navigation');
  const agentToggle = el('live-nav-toggle');
  if (!agentToggle || !navigation) {
    window.AX4LABLiveFrame = Object.freeze({session, connection});
    return;
  }
  const narrow = window.matchMedia('(max-width:1050px)');
  const setNavigation = open => {
    frame.classList.toggle('nav-compact', !open);
    agentToggle.setAttribute('aria-expanded',String(open));
  };
  setNavigation(!narrow.matches);
  narrow.addEventListener('change', () => setNavigation(!narrow.matches));
  agentToggle.addEventListener('click', () => setNavigation(frame.classList.contains('nav-compact')));
  document.addEventListener('click', event => {
    if (!narrow.matches || agentToggle.contains(event.target)) return;
    if (!navigation.contains(event.target) || event.target.closest('.binder-tab, .live-lab-tools > *')) setNavigation(false);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && narrow.matches && !navigation.querySelector('dialog[open]')) setNavigation(false);
  });

  const menu = el('workspaces-menu');
  menu?.addEventListener('click', event => {
    const action = event.target.closest('a,button');
    if (!action) return;
    menu.hidePopover();
    if (action.hasAttribute('data-attention-link')) navigation.querySelector('[data-attention-action]')?.click();
  });
  const options = el('view-options');
  function placeOptions() {
    const rect = el('view-options-toggle').getBoundingClientRect();
    options.style.top = rect.bottom + 6 + 'px';
    options.style.right = Math.max(8, innerWidth - rect.right) + 'px';
  }
  options.addEventListener('beforetoggle', e => { if (e.newState === 'open') placeOptions(); });
  window.addEventListener('resize', () => { if (options.matches(':popover-open')) placeOptions(); });
  options.addEventListener('click', e => { if (e.target.closest('[data-report-action]')) options.hidePopover(); });

  function view(id, tab, page) {
    const attention = tab === 'Report' && page === 'attention';
    const agent = navigation.querySelector('.binder-tab.active');
    const name = agent?.getAttribute('aria-label') || id;
    const measurement = !attention && id === 'analysis' && tab === 'Report';
    el('view-breadcrumb').textContent = measurement ? name + '   /   ' + tab : '';
    el('live-center-title').textContent = attention ? 'Operator attention'
      : measurement ? 'Compression test' : tab === 'Report' ? name : name + ' · ' + tab;
    const status = agent?.querySelector('.binder-status-chip')?.textContent || '';
    const state = el('view-status');
    state.textContent = status === 'done' ? 'Complete' : status.replaceAll('_',' ');
    state.dataset.status = status;
  }
  window.AX4LABLiveFrame = Object.freeze({session, connection, view});
})();
