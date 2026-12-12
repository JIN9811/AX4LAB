const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync(require.resolve('../../web/static/runtime_ide.js'),'utf8');
function load(ctx,...names) {
  for(const name of names) {
    const i=source.search(new RegExp('(?:async )?function '+name+'\\('));
    assert.notEqual(i,-1,name);
    vm.runInNewContext(source.slice(i,source.indexOf('\n}',i)+2),ctx);
  }
  return ctx;
}
test('run mode controls send selected mode, suppress irrelevant fault values and bind revision',()=>{
  const tab={kind:'main',graphDigest:'abc',moduleDigests:{design:'def'}};
  const ctx=load({runModeSelect:{value:'replay'},activeGraphTab:()=>tab,runBackendSelect:{},runGoalInput:{},
    runFaultInput:{value:'error'},runFaultStageInput:{value:'design'}},'runLauncherPayload');
  const replay=ctx.runLauncherPayload();
  assert.equal(replay.mode,'replay');assert.equal(replay.fault,undefined);
  assert.equal(replay.expected_graph_digest,'abc');assert.equal(replay.expected_module_digests.design,'def');
  ctx.runModeSelect.value='fault-injection';
  assert.equal(ctx.runLauncherPayload().fault_stage,'design');
});
test('module history requests module versions; error clears loading',async()=>{
  const tab={kind:'module',moduleId:'design'};
  const ctx=load({activeGraphTab:()=>tab,activeGraph:{id:'module:design'},graphVersionOutput:{},graphVersionPanel:{},escapeHtml:String,log:()=>{},
    requestJson:async(url)=>{ctx.url=url;throw Error('missing history')}},'loadGraphVersions');
  await ctx.loadGraphVersions().catch(()=>{});
  assert.equal(ctx.url,'/api/modules/design/versions');
  assert.match(ctx.graphVersionOutput.innerHTML,/missing history/);
});
