const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {test} = require('node:test');
const src = readFileSync(require.resolve('../../web/static/lab_replay.js'));
const replay = import('data:text/javascript;base64,' + src.toString('base64'));

test('scrubbing back hides later measurements and keeps the assigned printer', async () => {
  const {eventView} = await replay;
  const row = {
    printer: {station:'printer_right', name:'R'}, mass_g:30, metrics:{peak_force_N:42},
    evidence_at:{printer:1, mass:2, analysis:3},
    events:['specimen','printer','mass','analysis'].map(operation=>({operation,status:'completed'})),
  };
  assert.deepEqual(eventView(row,3).notes.utm,['Peak 42 N']);
  assert.equal(eventView(row,2).notes.utm,undefined);
  const first=eventView(row,0);
  assert.equal(first.station,'printer_right');
  assert.deepEqual(first.notes,{printer_right:['Print · completed']});
});

test('the same arm transfers before testing and removes after compression', async () => {
  const {eventView} = await replay;
  for (const side of ['left','right']) {
    const row = {side,events:['manipulation','equipment','manipulation'].map(operation=>({operation,status:'completed'}))};
    assert.equal(eventView(row,0).action,'Transfer');
    assert.equal(eventView(row,1).station,'utm');
    assert.equal(eventView(row,2).station,side+'_arm');
    assert.equal(eventView(row,2).action,'Removal');
  }
});
