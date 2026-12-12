#!/usr/bin/env python3
"""Replay paired SDK clouds, measure bed/support planes, optionally save virtual Z."""
import argparse,hashlib,json,math,urllib.request
from pathlib import Path
import cv2
import numpy as np
from bed_calibration import fit_plane,relative_height_mm,bed_down_from_height

def measure(capture,regions,zero_height_mm=342.2):
 capture=Path(capture);meta=json.loads((capture/'metadata.json').read_text());ex=meta['depth_to_color']
 rot=np.array(ex['rotation']).reshape(3,3);translation=np.array(ex['translation'])
 w,h=meta['intrinsics']['width'],meta['intrinsics']['height'];masks={}
 for name,polys in regions.items():
  masks[name]=np.zeros((h,w),np.uint8);cv2.fillPoly(masks[name],[np.asarray(p,np.int32) for p in polys],1)
 files=sorted(capture.glob('frame-*.npz'))
 if len(files)<10:raise ValueError('At least 10 paired RGB-D samples are required')
 observations=[]
 for file in files:
  d=np.load(file);native=d['xyz_m'];p=native@rot+translation;uv=d['uv']*[w,h]
  valid=(native[:,2]>0)&np.isfinite(p).all(1)&np.isfinite(uv).all(1)&(uv[:,0]>=0)&(uv[:,0]<w)&(uv[:,1]>=0)&(uv[:,1]<h)
  pix=np.clip(np.nan_to_num(uv).astype(int),[0,0],[w-1,h-1]);planes={};heights={}
  for name,mask in masks.items():
   try:planes[name]=fit_plane(p[valid & (mask[pix[:,1],pix[:,0]]>0)])
   except ValueError as e:planes[name]={'error':str(e)}
  for name in regions:
   if name=='desk':continue
   try:heights[name]=relative_height_mm(planes['desk'],planes[name])
   except (ValueError,KeyError) as e:heights[name]={'error':str(e)}
  observations.append({'file':file.name,'sha256':hashlib.sha256(file.read_bytes()).hexdigest(),'planes':planes,'heights_mm':heights})
 printers={}
 for name in regions:
  if name=='desk':continue
  valid=[o for o in observations if isinstance(o['heights_mm'][name],float)];heights=np.array([o['heights_mm'][name] for o in valid]);issues=[]
  if len(valid)<max(10,math.ceil(len(files)*.8)):issues.append('Too few valid frame pairs')
  if len(heights)==0:raise ValueError(f'No valid bed measurements: {name}')
  if heights.std()>2:issues.append('Height repeatability exceeds 2 mm standard deviation')
  q=None
  try:q=bed_down_from_height(float(np.median(heights)),zero_height_mm)
  except ValueError as e:issues.append(str(e))
  printers[name]={'height_above_support_mm':float(np.median(heights)),'bed_down_mm':q,'frame_std_mm':float(heights.std()),'height_min_max_mm':[float(heights.min()),float(heights.max())],'valid_frames':len(valid),'plane_rms_mm':float(np.median([o['planes'][name]['rms_mm'] for o in valid])),'median_plane_tilt_deg':float(np.median([math.degrees(math.acos(np.clip(np.dot(o['planes']['desk']['normal'],o['planes'][name]['normal']),-1,1))) for o in valid])),'accepted':not issues,'issues':issues}
 return {'schema':'ax4lab.bed-calibration.v1','captured_utc':meta['host_utc'],'serial':meta['serial'],'coordinate_frame':'color optical metres; height projected onto support plane normal','method':'manual RGB polygons + native SDK cloud transformed to color frame + per-frame RANSAC/SVD + median height','model_zero_surface_height_mm':zero_height_mm,'zero_height_source':'existing model indirect nozzle datum, not measured nozzle zero','regions':regions,'printers':printers,'observations':observations,'accepted':all(p['accepted'] for p in printers.values()),'absolute_accuracy_verified':False,'printer_commands_sent':False,'notes':['Temporal standard deviation is repeatability, not absolute accuracy.','Only virtual bed Z changes. No printer firmware calibration or motion.','Measure fresh polygons if the camera, printer or scene has moved.','Plane tilt is reported; printer/bed rotation is not changed.']}

def apply_virtual(report,server):
 if not report['accepted']:raise ValueError('Measurement failed quality checks; layout remains unchanged')
 base=server.rstrip('/')
 with urllib.request.urlopen(base+'/api/layout',timeout=10) as r:state=json.load(r)
 for name,p in report['printers'].items():
  e=next(e for e in state['layout']['entities'] if e['id']==name and e['asset']=='printer');e['state']={'bed_down_mm':p['bed_down_mm']}
 req=urllib.request.Request(base+'/api/layout',data=json.dumps(state).encode(),headers={'Content-Type':'application/json'},method='POST')
 with urllib.request.urlopen(req,timeout=60) as r:result=json.load(r)
 return {'revision':result['layout']['revision'],'applied_to':'virtual layout + USD + URDF','server':base}

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--capture',type=Path,required=True);p.add_argument('--regions',type=Path,required=True);p.add_argument('--report',type=Path,required=True);p.add_argument('--apply',action='store_true');p.add_argument('--server',default='http://127.0.0.1:8795');a=p.parse_args()
 report=measure(a.capture,json.loads(a.regions.read_text()));a.report.parent.mkdir(parents=True,exist_ok=True);a.report.write_text(json.dumps(report,indent=2))
 if a.apply:report['application']=apply_virtual(report,a.server);a.report.write_text(json.dumps(report,indent=2))
 print(json.dumps({'accepted':report['accepted'],'printers':report['printers'],'application':report.get('application')},indent=2))
