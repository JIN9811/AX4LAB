const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = 'device_bridges/lerobot/providers/rebot/workcell/assets/hud_layout.js';
const layout = import('data:text/javascript;base64,'+fs.readFileSync(path).toString('base64'));

test('HUD keeps neighboring stations readable during an orbit', async () => {
  const {placeCallouts}=await layout;
  for(const width of [390,1200]) {
    const points=Array.from({length:6},(_,i)=>({
      width:width<500?88:140, height:i%2?88:48, x:width/2+i, y:206,
    }));
    placeCallouts(points,width,50,366);
    for (const side of [0,1]) {
      const group=points.filter(p=>p.side===side);
      assert.equal(group.length,3);
      let bottom=50;
      for(const point of group) {
        assert.ok(point.left>=0 && point.left+point.width<=width);
        assert.ok(point.cy-point.height/2>=bottom);
        bottom=point.cy+point.height/2;
      }
      assert.ok(bottom<=366);
    }
    const sides=points.map(p=>p.side);
    for(const p of points)p.x=width-p.x;
    placeCallouts(points,width,50,366);
    assert.deepEqual(points.map(p=>p.side),sides);
    for(const p of points)p.x=width*(p.side ? .25 : .75);
    placeCallouts(points,width,50,366);
    assert.deepEqual(points.map(p=>p.side),sides.map(side=>1-side));
  }
});

test('projecting a moving part follows that part even without a view change',async()=>{
  const {placeCallouts}=await layout;
  const bed={x:240,y:360,width:120,height:56};
  placeCallouts([bed],800,50,540);
  const previous=bed.cy;
  bed.y-=80;
  placeCallouts([bed],800,50,540);
  assert.ok(bed.cy<previous);
  placeCallouts([],800,50,540);
});
