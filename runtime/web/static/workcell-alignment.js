const url = '/api/lerobot/b601/workcell-alignment';
const form = document.querySelector('#measure');
const submit = form.querySelector('button');
const revision = document.querySelector('#revision');
const measurement = document.querySelector('#measurement');
const results = document.querySelector('#results');
const error = document.querySelector('#error');
const names = {scale: '저울', printer_left: '왼쪽 프린터', printer_right: '오른쪽 프린터'};
const active = new Set(['queued', 'capturing', 'measuring', 'saving']);
let status;
let submitting = false;
let refreshVersion = 0;

async function request(options) {
  const response = await fetch(url, options);
  const value = await response.json();
  if (!response.ok) {
    throw Error(typeof value.detail === 'string' ? value.detail : '정렬 요청을 처리할 수 없습니다.');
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

function render(value) {
  const {job, devices, environments} = value;
  const sceneStatus = Object.entries(environments).map(([name, scene]) => {
    const label = name === 'moveit' ? 'MoveIt' : 'Isaac Sim';
    if (scene.current) return `${label} 배치 반영 · 베드 ${scene.beds_current ? '반영' : '대기'}`;
    const applied = scene.state === 'pending' ? '반영 중' : '미반영';
    return `${label} ${applied}`;
  });
  revision.textContent = [`배치 r${value.revision}`, `베드 b${value.bed_revision}`, ...sceneStatus].join(' · ');
  measurement.textContent = job
    ? [job.revision ? `최근 측정 배치 r${job.revision}` : '',
      Number.isInteger(job.bed_revision) ? `베드 b${job.bed_revision}` : '', job.message].filter(Boolean).join(' · ')
    : '저장된 측정 결과가 없습니다.';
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
      position = accepted ? '채택' : '기존 위치 유지';
      if (accepted && Number.isFinite(fit.fit?.rmse_mm)) {
        position += ` · RMSE ${format(fit.fit.rmse_mm, 'mm')}`;
      } else if (!accepted && (fit.reason || fit.fit?.issues?.length)) {
        position += ` · ${(fit.reason || fit.fit.issues[0]).split(';')[0]}`;
      }
    }
    const tracking = entity?.bed_tracking;
    const bed = id === 'scale' ? '—' : tracking?.state === 'tracking'
      ? `관측 중 · ${format(tracking.observed_down_mm, 'mm 하강')}`
      : '마지막 베드 높이 유지';
    for (const [index, text] of [label, saved, format(entity?.bed_down_mm, 'mm 하강'), position, bed].entries()) {
      const cell = document.createElement(index === 0 ? 'th' : 'td');
      if (index === 0) cell.scope = 'row';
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
