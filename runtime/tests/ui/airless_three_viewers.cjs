// Run against an isolated Design API; set QA_READ_ONLY=1 to skip STL creation.
// Optional: AX4LAB_PLAYWRIGHT_MODULE, AX4LAB_TEST_CHROMIUM, QA_URL, QA_ARTIFACT_DIR.
const {chromium}=require(process.env.AX4LAB_PLAYWRIGHT_MODULE || 'playwright');
const assert=require('node:assert/strict');
const path=require('node:path'), fs=require('node:fs');
const output=process.env.QA_ARTIFACT_DIR || require('node:os').tmpdir();
fs.mkdirSync(output,{recursive:true});
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.AX4LAB_TEST_CHROMIUM || undefined,args:['--enable-unsafe-swiftshader']});
 try {
  const page=await browser.newPage({viewport:{width:1920,height:1080}}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/static/design_workspace.js?*',async route=>{
   const source=await (await route.fetch()).text();
   await route.fulfill({contentType:'text/javascript',body:`
    globalThis.qaViews={};
    const factory=vtk.Rendering.Misc.vtkGenericRenderWindow.newInstance;
    vtk.Rendering.Misc.vtkGenericRenderWindow.newInstance=(...args)=>{
      const win=factory(...args);qaViews[Object.keys(qaViews).length]=win;return win;
    };
   `+source});
  });
  await page.goto(process.env.QA_URL || 'http://127.0.0.1:8797/design');
  await page.getByRole('button',{name:'Airless Tire Designer',exact:true}).click();
  await page.locator('#design-type').selectOption('3d');
  await page.locator('#geometry-select').selectOption('airless_tpms_primitive');
  await page.waitForFunction(()=>document.querySelector('#unit-viewer').dataset.requestHash,{},{timeout:30000});
  assert.equal(await page.locator('#representation-row').isVisible(),true);
  const sheetHash=await page.locator('#unit-viewer').getAttribute('data-request-hash');
  await page.locator('#representation-select').selectOption('network_positive');
  await page.waitForFunction(hash=>document.querySelector('#unit-viewer').dataset.requestHash&&document.querySelector('#unit-viewer').dataset.requestHash!==hash,sheetHash,{timeout:30000});
  assert.equal(await page.locator('#design-fields [data-field="wall_thickness_mm"]').count(),0);
  assert.equal(await page.locator('#design-fields [data-field="iso_half_band"]').count(),0);
  if(!process.env.QA_READ_ONLY){
   await page.locator('#profile-name').fill('QA network structure');
   const saved=page.waitForResponse(r=>r.url().endsWith('/api/design/profiles')&&r.request().method()==='POST');
   await page.locator('#save-profile').click();
   const profile=await (await saved).json();
   assert.equal(profile.request.representation,'network_positive');
   await page.waitForFunction(id=>Array.from(document.querySelector('#profile-select').options).some(o=>o.value===id),profile.id);
   await page.locator('#new-profile').click();
   await page.locator('#profile-select').selectOption(profile.id);
   await page.waitForFunction(()=>document.querySelector('#representation-select').value==='network_positive');
   page.once('dialog',dialog=>dialog.accept());
   const removed=page.waitForResponse(r=>r.url().endsWith('/api/design/profiles/'+profile.id)&&r.request().method()==='DELETE');
   await page.locator('#delete-profile').click();await removed;
  }
  await page.locator('#representation-select').selectOption('cylindrical_sheet');
  await page.waitForFunction(hash=>document.querySelector('#unit-viewer').dataset.requestHash===hash,sheetHash,{timeout:30000});
  const camera=id=>page.evaluate(id=>{const win=Object.values(qaViews).find(w=>w.getContainer().id===id);const c=win.getRenderer().getActiveCamera();return{p:[...c.getPosition()],f:[...c.getFocalPoint()],u:[...c.getViewUp()],s:c.getParallelScale()}},id);
  const boxes=await Promise.all(['#design-editor','#tire-editor','.design-result'].map(s=>page.locator(s).boundingBox()));
  assert(boxes[0].x<boxes[1].x&&boxes[1].x<boxes[2].x,'Three horizontal columns');
  assert(Math.abs(boxes[0].y-boxes[1].y)<1);assert(Math.abs(boxes[1].y-boxes[2].y)<1);
  const aligned=async()=>{
   const sizes=await page.evaluate(()=>({
    cards:['#design-editor','#tire-editor','.design-result'].map(s=>document.querySelector(s).getBoundingClientRect().height),
    views:['#unit-viewer','#tire-viewer','#design-viewer'].map(s=>{const r=document.querySelector(s).getBoundingClientRect();return {y:r.y,height:r.height}})
   }));
   assert(Math.max(...sizes.cards)-Math.min(...sizes.cards)<1,`Equal card heights: ${JSON.stringify(sizes)}`);
   for(const view of sizes.views.slice(1)){
    assert(Math.abs(view.y-sizes.views[0].y)<1,'Preview top edges align');
    assert(Math.abs(view.height-sizes.views[0].height)<1,'Equal preview heights');
   }
  };
  await aligned();
  assert.equal(await page.locator('#tire-fields [data-field="outer_diameter_mm"]').count(),1);
  assert.equal(await page.locator('#design-fields [data-field="iso_half_band"]').count(),1);
  const unit=await camera('unit-viewer'),tire=await camera('tire-viewer');
  await page.waitForTimeout(650);assert.deepEqual(await camera('unit-viewer'),unit,'No auto rotate');
  await page.locator('#unit-viewer').scrollIntoViewIfNeeded();
  const box=await page.locator('#unit-viewer').boundingBox();
  await page.mouse.move(box.x+box.width*.5,box.y+box.height*.5);await page.mouse.down();
  await page.mouse.move(box.x+box.width*.65,box.y+box.height*.6,{steps:8});await page.mouse.up();
  assert.notDeepEqual(await camera('unit-viewer'),unit,'Manual rotation');
  assert.deepEqual(await camera('tire-viewer'),tire,'Independent camera');
  await page.locator('#expand-unit-viewer').click();
  assert.equal(await page.locator('#viewer-dialog').evaluate(e=>e.open),true);
  assert(await page.locator('#unit-viewer').evaluate(e=>e.closest('dialog')!==null));
  assert.equal(await page.locator('#unit-viewer-empty').isVisible(),false,'Expanded mesh hides empty overlay');
  await page.waitForTimeout(150);await page.mouse.wheel(0,-100);await page.waitForTimeout(200);
  const expanded=await camera('unit-viewer');await page.keyboard.press('Escape');await page.waitForTimeout(150);
  assert.deepEqual(await camera('unit-viewer'),expanded,'Camera preserved on restore');
  assert.equal(await page.locator('#unit-preview-pane #unit-viewer').count(),1);
  await page.locator('#expand-tire-viewer').click();await page.locator('#close-expanded-viewer').click();
  await page.waitForTimeout(100);assert.equal(await page.locator('#tire-preview-pane #tire-viewer').count(),1);
  console.log('PASS three columns, correct fields, independent manual cameras, expand/restore');
  if(!process.env.QA_READ_ONLY){
   await page.locator('#design-type').selectOption('2d');
   await page.locator('#geometry-select').selectOption('airless_honeycomb');
   await page.waitForFunction(()=>document.querySelector('#unit-viewer').dataset.requestHash);
   await page.locator('#generate-design').click();
   await page.waitForFunction(()=>!document.querySelector('#result-download').hidden,{},{timeout:90000});
   const href=await page.locator('#result-download').getAttribute('href');
   assert.equal(await page.locator('#viewer-empty').isVisible(),false);
   assert.match(await page.locator('#result-checks').textContent(),/Watertight: Yes/);
   await page.locator('#expand-final-viewer').click();await page.keyboard.press('Escape');await page.waitForTimeout(150);
   const before=await page.locator('#unit-viewer').getAttribute('data-request-hash');
   await page.locator('#design-fields [data-field="spoke_thickness_mm"]').fill('2.4');
   await page.waitForFunction(hash=>document.querySelector('#unit-viewer').dataset.requestHash&&document.querySelector('#unit-viewer').dataset.requestHash!==hash,before);
   assert.equal(await page.locator('#result-download').getAttribute('href'),href,'Accepted STL stays linked');
   assert.equal(await page.locator('#result-stale').isVisible(),true);
   await aligned();
   console.log('PASS actual STL generation, final expand, draft update preserves accepted STL and marks stale');
  }
  for(const [dimension,geometry,mode] of [
   ['3d','airless_bcc','strut'],
   ['2d','airless_rhombus','planar_extruded'],
   ['2d','airless_antitetrachiral','planar_extruded'],
   ['3d','airless_layered','planar_extruded'],
  ]){
   await page.locator('#design-type').selectOption(dimension);
   const oldHash=await page.locator('#unit-viewer').getAttribute('data-request-hash');
   await page.locator('#geometry-select').selectOption(geometry);
   await page.waitForFunction(hash=>{
    const unit=document.querySelector('#unit-viewer');
    return unit.dataset.requestHash&&unit.dataset.requestHash!==hash&&
      document.querySelector('#unit-viewer-empty').hidden;
   },oldHash,{timeout:30000});
   assert.equal(await page.locator('#representation-select').inputValue(),mode);
   if(geometry==='airless_layered'){
    assert.equal(await page.locator('#tire-fields [data-field="assembly_mode"]').count(),1);
    assert.equal(await page.locator('#design-fields [data-field="zone_a_wall_mm"]').count(),1);
    assert.match(await page.locator('#tire-preview-label').textContent(),/Zone A \/ B & joining band/);
   }
   await aligned();
  }
  console.log('PASS beam, rhombus, anti-tetrachiral and layered dynamic controls/reference previews');
  await page.locator('#design-columns').scrollIntoViewIfNeeded();
  await page.waitForTimeout(500);
  await page.screenshot({path:path.join(output,'airless-three-view-desktop.png')});
  await page.setViewportSize({width:390,height:844});
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'No horizontal page overflow');
  await page.locator('#expand-unit-viewer').click();await page.keyboard.press('Escape');await page.waitForTimeout(100);
  await page.locator('#design-editor').scrollIntoViewIfNeeded();await page.screenshot({path:path.join(output,'airless-three-view-mobile.png')});
  await page.setViewportSize({width:1920,height:1080});
  await page.getByRole('button',{name:'Metamaterial Unit Cell Designer',exact:true}).click();
  await page.locator('#tire-editor').waitFor({state:'hidden'});
  assert.equal(await page.locator('#tire-editor').isVisible(),false);
  assert.equal(await page.locator('#unit-preview-pane').isVisible(),false);
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({url:page.url(),checks:'All browser checks passed',errors}));
 } finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
