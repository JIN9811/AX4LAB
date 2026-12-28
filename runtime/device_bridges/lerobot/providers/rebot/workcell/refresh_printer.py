#!/usr/bin/env python3
"""Refresh all printer representations from the common model; preserve saved poses."""
from paths import STATE_ROOT, RUNTIME_ROOT, MODEL_ROOT, WORK_ROOT
import sys,json,numpy as np
from pathlib import Path
r=Path(__file__).resolve().parent;w=r.parents[1];pr=r.parent/'bambu-x2d-combo-model'
sys.path[:0]=[str(pr),str(r),str(w/'work/usd-model-deps'),str(w/'work/utm-emergency-asset/deps')]
from runtime import EquipmentState
state=EquipmentState(pr);state.update(bed_down_mm=260,ams_lid_deg=0);state.configure(door_installed=False);tf=state.transforms()
s=json.loads((pr/'scene.json').read_text());out=bytearray();meta={'parts':[],'collisions':[]};allv=[]
for kind in ['parts','collisions']:
 for p in s[kind]:
  if p['link']=='door':continue
  v=np.asarray(p['vertices']);t=tf[p['link']];v=v@t[:3,:3].T+t[:3,3]
  a={'vertices':v,'faces':np.asarray(p['faces'])}
  if 'normals' in p:a['normals']=np.asarray(p['normals'])@t[:3,:3].T
  row={'name':p['name'],'link':p['link'],'color':p.get('color','#aaaaaa'),'roughness':p.get('roughness',.4),'metallic':p.get('metallic',.05)}
  for k in ['opacity','transmission','ior','thickness_m','glass_color']:
   if k in p:row[k]=p[k]
  for k,dt in [('vertices','<f4'),('faces','<u4'),('normals','<f4')]:
   if k not in a:continue
   arr=np.asarray(a[k],dtype=dt);out.extend(b'\0'*((-len(out))%4));row[k]={'offset':len(out),'count':arr.size};out.extend(arr.tobytes())
  meta[kind].append(row)
  if kind=='parts':allv.append(v)
v=np.vstack(allv);meta['bounds']=[v.min(0).tolist(),v.max(0).tolist()]
(r/'assets/printer.bin').write_bytes(out);(r/'assets/printer.json').write_text(json.dumps(meta,separators=(',',':')))
manifest=json.loads((r/'assets/manifest.json').read_text());manifest['printer']={'parts':len(meta['parts']),'collisions':len(meta['collisions']),'bytes':len(out)};(r/'assets/manifest.json').write_text(json.dumps(manifest,indent=2))
from export import prepare_assets,export_layout
prepare_assets(['printer']);export_layout()
from prepare_connectors import prepare
prepare(['printer'])
from printer_kinematics import export_bed_kinematics
export_bed_kinematics(json.loads((pr/'parameters.json').read_text()),
    [r/'assets/printer-kinematics.json',RUNTIME_ROOT/'assets/ax4lab-scene/printer-kinematics.json'])
print('Printer source updated; saved layout retained',flush=True)

# Only the read-only Virtual Lab consumes the optional display cache.
from build_display import refresh_display
refresh_display(r / "assets", ["printer"])
