const url = '/api/lerobot/b601/workcell-alignment';
const form = document.querySelector('#measure');
const submit = form.querySelector('button');
const paired = form.querySelector('#paired');
let alignmentId = '';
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
  const query = alignmentId && !options.method ? '?alignment=' + encodeURIComponent(alignmentId) : '';
  const response = await fetch(url + query, options);
  const value = await response.json();
  if (!response.ok || value.ok === false) {
    throw Error('Alignment status unconfirmed. Check the latest measurement before retrying.');
  }
  return value;
}

function selectedTargets() {
  return Array.from(form.querySelectorAll('input:checked'), input => input.value);
}

function updateButton() {
  const busy = submitting || active.has(status?.job?.status);
  form.querySelector('fieldset').disabled = busy;
  const targets = selectedTargets();
  submit.disabled = !status || busy || !targets.length;
  paired.disabled = submit.disabled || !targets.some(key => key.startsWith('printer_'));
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
  const text = String(value).replaceAll('프린터 RGB-D 정합 후보가 하단 본체와 일치하지 않습니다', 'RGB-D alignment does not match the lower printer housing')
    .replaceAll('책상 높이 갱신', 'Desk height updated').replaceAll('베드 높이', 'Bed height')
    .replaceAll('위치', 'Position').replaceAll('베드', 'Bed');
  return /[가-힣]|traceback|[<>]|token|password/i.test(text) ? 'Review measurement details' : text.slice(0,180);
}

function timestamp(value) {
  if (!value) return "Time not reported";
  const date = new Date(typeof value === "number" ? value*1000 : value);
  return Number.isFinite(date.getTime()) ? date.toLocaleString("en-GB",{hour12:false}) : "Time not reported";
}
let focusedDevice = "";
function focusDevice() {
  const id = location.hash.slice(1);
  if (!Object.hasOwn(names,id) || id === focusedDevice) return;
  const row = document.getElementById(id);
  if (row) {
    row.focus();
    focusedDevice = id;
  }
}
window.addEventListener("hashchange",focusDevice);

function render(value) {
  const {job, devices, environments} = value;
  const sceneStatus = Object.entries(environments).map(([name, scene]) => {
    const label = name === 'moveit' ? 'MoveIt' : 'Isaac Sim';
    if (scene.current) return `${label} layout applied · bed ${scene.beds_current ? 'applied' : 'pending'}`;
    const applied = scene.state === 'pending' ? 'applying' : 'not applied';
    return `${label} ${applied}`;
  });
  revision.textContent = [`Layout r${value.revision}`, `Bed b${value.bed_revision}`, ...sceneStatus].join(' · ');
  const capture = job?.captured_utc || Object.values(job?.results || {}).find(f => f.bed?.captured_utc)?.bed.captured_utc;
  measurement.textContent = job
    ? ["Measurement", job.status, timestamp(capture), job.revision != null ? "layout r" + job.revision : "",
      job.bed_revision != null ? "bed b" + job.bed_revision : "",alignmentText(job.message)].filter(Boolean).join(" · ")
    : "No saved measurements.";
  for (const [id,label] of Object.entries(names)) {
    const row = document.getElementById(id) || document.createElement("tr");
    row.id = id;
    row.tabIndex = -1;
    const entity = devices[id];
    const transform = entity?.world_transform;
    const fit = job?.results?.[id];
    const yaw = Math.atan2(transform?.[1]?.[0], transform?.[0]?.[0]) * 180 / Math.PI;
    const saved = [format(transform?.[0]?.[3] * 1000, 'mm'), format(transform?.[1]?.[3] * 1000, 'mm'),
      format(yaw, '°')].join(' / ');
    let position = '—';
    if (fit) {
      const accepted = fit.pose_accepted ?? fit.accepted;
      position = accepted === true ? "Accepted" : accepted === false ? "Previous position retained" : "No decision";
      if (accepted === true && Array.isArray(job.applied) && !job.applied.includes(id)) position = "Fit accepted · Not applied";
      if (accepted && Number.isFinite(fit.fit?.rmse_mm)) {
        position += ` · RMSE ${format(fit.fit.rmse_mm, 'mm')}`;
      } else if (!accepted && (fit.reason || fit.fit?.issues?.length)) {
        position += ` · ${alignmentText(fit.reason || fit.fit.issues[0]).split(';')[0]}`;
      }
    }
    const tracking = entity?.bed_tracking;
    const measured = fit?.bed;
    const bed = id === "scale" ? "—" : [
      tracking?.state === "tracking" ? "Live · " + format(tracking.observed_down_mm,"mm down") : "Last bed height retained",
      measured ? (measured.accepted ? "Last fit accepted" : "Last fit held") + " · " + timestamp(measured.captured_utc) : "No bed measurement",
      alignmentText(measured?.issues?.[0] || tracking?.reason || "")
    ].filter(Boolean).join(" · ");
    if (fit) position += " · " + timestamp(fit.captured_utc || capture);
    for (const [index, text] of [label, saved, format(entity?.bed_down_mm, 'mm down'), position, bed].entries()) {
      const cell = row.cells[index] || document.createElement(index === 0 ? 'th' : 'td');
      delete cell.dataset.result;
      if (index === 0) cell.scope = 'row';
      else cell.dataset.label = columns[index];
      if (index === 3 && fit) cell.dataset.result = (fit.pose_accepted ?? fit.accepted) ? 'accepted' : 'held';
      if (index === 4 && id !== 'scale') cell.dataset.result = tracking?.state === 'tracking' ? 'accepted' : 'held';
      if (cell.textContent !== text) cell.textContent = text;
      if (!cell.parentNode) row.append(cell);
    }
    if (!row.parentNode) results.append(row);
  }
  focusDevice();
}

async function refresh() {
  const version = ++refreshVersion;
  try {
    const value = await request({signal: AbortSignal.timeout(6000)});
    if (version !== refreshVersion) return;
    status = value;
    render(status);
    if (alignmentId && status.job?.id === alignmentId && !active.has(status.job.status)) alignmentId = '';
  } catch (failure) {
    if (version !== refreshVersion) return;
    status = null;
    revision.textContent = "Alignment unavailable · Showing the last known values. Retrying status.";
  } finally {
    updateButton();
  }
}

form.addEventListener('change', updateButton);
form.addEventListener('submit', async event => {
  event.preventDefault();
  const withWrist = event.submitter === paired;
  if (submit.disabled || (withWrist && paired.disabled)) return;
  const body = JSON.stringify({revision: status.revision, bed_revision: status.bed_revision, targets: selectedTargets(), method: withWrist ? "d555_d405" : "d555"});
  submitting = true;
  refreshVersion++;
  updateButton();
  showError('');
  try {
    const result = await request({method: 'POST', headers: {'Content-Type': 'application/json'}, body});
    alignmentId = withWrist ? result.job.id : '';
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
