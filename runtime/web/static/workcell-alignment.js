const url = '/api/lerobot/b601/workcell-alignment';
const form = document.querySelector('#measure');
const submit = form.querySelector('button');
const revision = document.querySelector('#revision');
const measurement = document.querySelector('#measurement');
const results = document.querySelector('#results');
const columns = Array.from(document.querySelectorAll('thead th'), th => th.textContent);
const error = document.querySelector('#error');
const names = {scale: 'Scale', printer_left: 'Left printer', printer_right: 'Right printer'};
const active = new Set(['queued', 'capturing', 'measuring', 'saving']);
let status;
let submitting = false;
let refreshVersion = 0;

async function request(options) {
  const response = await fetch(url, options);
  const value = await response.json();
  if (!response.ok) {
    throw Error(typeof value.detail === 'string' ? value.detail : 'Could not process alignment request.');
  }
  return value;
}

function selectedTargets() {
  return Array.from(form.querySelectorAll('input:checked'), input => input.value);
}

function updateButton() {
  const busy = submitting || active.has(status?.job?.status);
  form.querySelector('fieldset').disabled = busy;
  submit.disabled = !status || busy || !selectedTargets().length;
}

function showError(value) {
  error.textContent = value;
  error.hidden = !value;
}

function format(value, unit) {
  return Number.isFinite(value) ? `${value.toFixed(1)} ${unit}` : '—';
}

// Older scene owners and stored alignments can return Korean diagnostics.
function alignmentText(value) {
  if (!value) return value;
  return value.replaceAll('프린터 RGB-D 정합 후보가 하단 본체와 일치하지 않습니다', 'RGB-D alignment does not match the lower printer housing')
    .replaceAll('책상 높이 갱신', 'Desk height updated').replaceAll('베드 높이', 'Bed height')
    .replaceAll('위치', 'Position').replaceAll('베드', 'Bed');
}

function render(value) {
  const {job, devices, environments} = value;
  const sceneStatus = Object.entries(environments).map(([name, scene]) => {
    const label = name === 'moveit' ? 'MoveIt' : 'Isaac Sim';
    if (scene.current) return `${label} layout applied · bed ${scene.beds_current ? 'applied' : 'pending'}`;
    const applied = scene.state === 'pending' ? 'applying' : 'not applied';
    return `${label} ${applied}`;
  });
  revision.textContent = [`Layout r${value.revision}`, `Bed b${value.bed_revision}`, ...sceneStatus].join(' · ');
  measurement.textContent = job
    ? [job.revision ? `Last measurement r${job.revision}` : '',
      Number.isInteger(job.bed_revision) ? `Bed b${job.bed_revision}` : '', alignmentText(job.message)].filter(Boolean).join(' · ')
    : 'No saved measurements.';
  results.replaceChildren(...Object.entries(names).map(([id, label]) => {
    const row = document.createElement('tr');
    const entity = devices[id];
    const transform = entity?.world_transform;
    const fit = job?.results?.[id];
    const yaw = Math.atan2(transform?.[1]?.[0], transform?.[0]?.[0]) * 180 / Math.PI;
    const saved = [format(transform?.[0]?.[3] * 1000, 'mm'), format(transform?.[1]?.[3] * 1000, 'mm'),
      format(yaw, '°')].join(' / ');
    let position = '—';
    if (fit) {
      const accepted = fit.pose_accepted ?? fit.accepted;
      position = accepted ? 'Accepted' : 'Previous position retained';
      if (accepted && Number.isFinite(fit.fit?.rmse_mm)) {
        position += ` · RMSE ${format(fit.fit.rmse_mm, 'mm')}`;
      } else if (!accepted && (fit.reason || fit.fit?.issues?.length)) {
        position += ` · ${alignmentText(fit.reason || fit.fit.issues[0]).split(';')[0]}`;
      }
    }
    const tracking = entity?.bed_tracking;
    const bed = id === 'scale' ? '—' : tracking?.state === 'tracking'
      ? `Tracking · ${format(tracking.observed_down_mm, 'mm down')}`
      : 'Last bed height retained';
    for (const [index, text] of [label, saved, format(entity?.bed_down_mm, 'mm down'), position, bed].entries()) {
      const cell = document.createElement(index === 0 ? 'th' : 'td');
      if (index === 0) cell.scope = 'row';
      else cell.dataset.label = columns[index];
      if (index === 3 && fit) cell.dataset.result = (fit.pose_accepted ?? fit.accepted) ? 'accepted' : 'held';
      if (index === 4 && id !== 'scale') cell.dataset.result = tracking?.state === 'tracking' ? 'accepted' : 'held';
      cell.textContent = text;
      row.append(cell);
    }
    return row;
  }));
}

async function refresh() {
  const version = ++refreshVersion;
  try {
    const value = await request({signal: AbortSignal.timeout(6000)});
    if (version !== refreshVersion) return;
    status = value;
    render(status);
  } catch (failure) {
    if (version !== refreshVersion) return;
    status = null;
    revision.textContent = failure.message;
  } finally {
    updateButton();
  }
}

form.addEventListener('change', updateButton);
form.addEventListener('submit', async event => {
  event.preventDefault();
  if (submit.disabled) return;
  const body = JSON.stringify({revision: status.revision, bed_revision: status.bed_revision, targets: selectedTargets()});
  submitting = true;
  refreshVersion++;
  updateButton();
  showError('');
  try {
    await request({method: 'POST', headers: {'Content-Type': 'application/json'}, body});
  } catch (failure) {
    showError(failure.message);
  } finally {
    await refresh();
    submitting = false;
    updateButton();
  }
});

async function poll() {
  if (!submitting) await refresh();
  setTimeout(poll, 1500);
}
poll();
