const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function load(file, names, globals) {
  const source = fs.readFileSync(path.join(__dirname, '../../web/static', file), 'utf8');
  const ctx = vm.createContext(globals);
  for (const name of ['escapeHtml', ...names]) {
    const start = source.indexOf('function ' + name + '(');
    vm.runInContext(source.slice(start, source.indexOf('\n}', start) + 2), ctx);
  }
  return ctx;
}

function dashboard() {
  const list = () => ({ rows: [], appendChild(row) { this.rows.push(row); } });
  return load('app.js', ['timelineClass', 'renderTimeline', 'renderLogs', 'renderAgentStatus', 'renderDeviceStatus'], {
    document: { createElement: () => ({}) },
    timelineEl: list(), logViewerEl: list(), agentStatusEl: list(), deviceStatusEl: list(),
    events: [], levelFilterEl: { value: 'all' },
  });
}

test('timeline and filtered logs display literal event fields and preserve severity', () => {
  const ctx = dashboard();
  ctx.events = [
    { level: 'WARNING', event_type: '<phase>', message: 'Load <limit> & "check"' },
    { level: '<other>', event_type: 'test', message: 'normal' },
  ];
  ctx.renderTimeline();
  ctx.renderLogs();
  assert.equal(ctx.timelineEl.rows[0].className, 'timeline-item warning');
  for (const { rows } of [ctx.timelineEl, ctx.logViewerEl]) {
    assert.match(rows[0].innerHTML, /WARNING • &lt;phase&gt;/);
    assert.match(rows[0].innerHTML, /Load &lt;limit&gt; &amp; &quot;check&quot;/);
    assert.match(rows[1].innerHTML, /&lt;other&gt; • test/);
  }
  ctx.levelFilterEl.value = 'WARNING';
  ctx.logViewerEl.rows = [];
  ctx.renderLogs();
  assert.equal(ctx.logViewerEl.rows.length, 1);
});

test('agent and device rows keep names and status values as text', () => {
  const ctx = dashboard();
  ctx.renderAgentStatus({ '<agent>': { state: 'A & <B>' } });
  ctx.renderDeviceStatus({ '<camera>': 'A & <B>' });
  for (const [name, list] of [['agent', ctx.agentStatusEl], ['camera', ctx.deviceStatusEl]]) {
    assert.ok(list.rows[0].innerHTML.includes('&lt;' + name + '&gt;'));
    assert.match(list.rows[0].innerHTML, /A &amp; &lt;B&gt;/);
  }
});

function camera(data) {
  const ctx = load('lerobot.js', ['renderCameraTest'], { cameraPreviewEl: {} });
  ctx.renderCameraTest(data);
  return ctx.cameraPreviewEl.innerHTML;
}

test('camera test escapes errors, path and device labels while displaying local frames', () => {
  const url = '/api/lerobot/visualization/file?path=/capture/camera%20%26%20A.jpg';
  const html = camera({ ok: true, camera_key: '<camera>', camera_port: '1 & 2',
    capture: { path: '/capture/<file>', serve_url: url, synthetic: true } });
  assert.ok(html.includes('src="' + url + '"'));
  assert.ok(html.includes('/capture/&lt;file&gt;'));
  assert.match(html, /&lt;camera&gt; · 1 &amp; 2 · synthetic/);
  assert.match(camera({ ok: false, detail: '<missing> & failed' }), /&lt;missing&gt; &amp; failed/);
});

test('camera test ignores non-frame URLs without hiding the capture result', () => {
  for (const url of ['https://example.invalid/test.jpg', '//example.invalid/preview', 'data:image/png,invalid',
    '/api/other?path=frame', '/api/lerobot/visualization/file?path=', '/api/lerobot/visualization/file?path=foo"bar',
    '/api/lerobot/visualization/file?path=foo&path=bar']) {
    const html = camera({ ok: true, capture: { path: '/capture.jpg', serve_url: url } });
    assert.doesNotMatch(html, /<img\b/);
    assert.ok(html.includes('/capture.jpg'));
  }
});
