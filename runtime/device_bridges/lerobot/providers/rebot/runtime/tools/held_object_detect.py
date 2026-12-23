#!/usr/bin/env python3
"""Existing Seeed YOLO on a held specimen near its last measured centre."""
import argparse,json,time
from pathlib import Path
import numpy as np
from yolo_grasp_infer import YoloModel,ROOT


def main(argv=None, *, model=None):
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('capture','output','upstream','prior'):
        p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--config',type=Path,default=ROOT/'config/yolo-grasp.json')
    p.add_argument('--unique',action='store_true',help='Require one distinguishable specimen near the expected position')
    a=p.parse_args(argv)
    import cv2
    started=time.monotonic()
    model=model or YoloModel(a.upstream, a.config)
    cfg,opts=model.request_settings(a.upstream,a.config)
    with np.load(a.capture/'rgbd.npz') as data:
        xyz, mask, rgb = data['xyz'], data['mask'], data['color']
    meta=json.loads((a.capture/'registered-metadata.json').read_text())
    w=np.array(meta['world_camera']);center=np.array(json.loads(a.prior.read_text()))[:3,3]
    world=xyz@w[:3,:3].T+w[:3,3]
    valid=mask&np.isfinite(xyz).all(-1)&(np.linalg.norm(world-center,axis=-1)<.08)
    bgr=np.ascontiguousarray(rgb[...,::-1])
    camera=np.linalg.inv(w)@np.r_[center,1.]
    if camera[2]<=0:raise RuntimeError('Held specimen lies behind the observing camera')
    fx,fy,cx,cy=meta['intrinsics'];px=int(fx*camera[0]/camera[2]+cx);py=int(fy*camera[1]/camera[2]+cy)
    radius=max(64,int(max(fx,fy)*.07/camera[2]))
    x0,x1=max(0,px-radius),min(bgr.shape[1],px+radius)
    y0,y1=max(0,py-radius),min(bgr.shape[0],py+radius)
    if x1<=x0 or y1<=y0:raise RuntimeError('Held specimen outside the observing camera image')
    crop=cv2.resize(bgr[y0:y1,x0:x1],(640,640))
    _,detections=model.yolo.detect_objects(model.model,crop,opts)
    choices=[]
    for d in detections:
        full=np.zeros(valid.shape,bool)
        full[y0:y1,x0:x1]=cv2.resize(d.mask.astype(np.uint8),(x1-x0,y1-y0),interpolation=cv2.INTER_NEAREST).astype(bool)
        mask=full&valid
        if mask.sum()<cfg['minimum_target_pixels'] or mask.sum()/max(1,full.sum())<cfg['minimum_roi_fraction']:continue
        distance=float(np.linalg.norm(np.median(world[mask],axis=0)-center))
        choices.append((distance,-d.conf,mask,d))
    if not choices:raise RuntimeError('Held specimen not detected near the current attachment')
    _,_,mask,d=min(choices,key=lambda item:item[:2])
    if a.unique and any(np.count_nonzero(mask & other) / np.count_nonzero(mask | other) < .5
                        for _,_,other,_ in choices):
        raise RuntimeError('Multiple possible specimens in observation')
    a.output.mkdir(parents=True)
    np.save(a.output/'target-mask.npy',mask)
    result=dict(held=True,detected=True,class_name=d.class_name,confidence=d.conf,pixels=int(mask.sum()),elapsed_s=time.monotonic()-started)
    (a.output/'detection.json').write_text(json.dumps(result,indent=2))
    bgr[mask]=(bgr[mask]*.5+np.array([0,255,0])*.5).astype(np.uint8)
    cv2.imwrite(str(a.output/'overlay.png'),bgr);print(json.dumps(result))


if __name__=='__main__':main()
