const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const source = '../../web/static/live_threads.js';
test('device follow-ups keep provenance without copying stale inventory into long-term context',()=>{
  const {compact} = require(source);
  const record={question:'what about these?',answer:'stale device details',source:'device_capabilities'};
  assert.deepEqual(compact([record],'where?'),[record]);
  const rows=[record,...Array(5).fill({question:'question',answer:'answer'})];
  assert.doesNotMatch(JSON.stringify(compact(rows,'where?')),/stale device details/);
});
test('a long chat keeps the goal, corrections and related details inside the four-pair budget',()=>{
  assert.ok(fs.existsSync(__dirname+'/'+source),'Chat context helper missing');
  const {compact} = require(source);
  const rows = [{question:'목표는 SEA 최대화',answer:'질량으로 나눕니다.'},
    {question:'지지대는 PLA',answer:'사용 온도 22 °C'},
    {question:'정정: 하중 35 N으로 변경',answer:'확인'}];
  for(let n=0;n<90;n++)rows.push({question:'follow up '+n,answer:'답'.repeat(2000)});
  const result = compact(rows,'지지대는 무슨 소재?');
  assert.equal(result.length,4);
  assert.match(result[0].question,/SEA/);
  assert.match(JSON.stringify(result[0]),/35 N/);
  assert.match(JSON.stringify(result[0]),/PLA/);
  assert.equal(result.at(-1).question,'follow up 89');
  assert.ok(Buffer.byteLength(JSON.stringify(result))<=12000);
  assert.equal(rows.at(-1).answer.length,2000);
  assert.deepEqual(compact(rows.slice(0,2),'목표'),rows.slice(0,2));
});
