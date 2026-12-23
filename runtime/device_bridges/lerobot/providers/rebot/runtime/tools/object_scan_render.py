#!/usr/bin/env python3
"""Render a stationary virtual RGB-D batch and run the unmodified detector."""
import argparse,json,sys,time
from pathlib import Path
import numpy as np
from PIL import Image
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.object_render import render_capture
from rebot_vr_mock.scale_detection import detect_scale

def main():
    p=argparse.ArgumentParser();p.add_argument('--manifest',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    m=json.loads(a.manifest.read_text())
    rgb,xyz,k=render_capture(ROOT/'assets/cas_mwii_plus_300/preview_mesh.npz',m['world_object'],m['world_camera'])
    for i in range(3):
        folder=a.output/str(i);folder.mkdir()
        meta=dict(time=time.time(),world_camera=m['world_camera'],intrinsics=k,synthetic=True,side=m['side'],joints=m['joints'],calibrated=False)
        np.savez_compressed(folder/'rgbd.npz',color=rgb,xyz=xyz,mask=np.isfinite(xyz).all(2)&(xyz[:,:,2]>.07)&(xyz[:,:,2]<.5))
        Image.fromarray(rgb).save(folder/'color.png');(folder/'metadata.json').write_text(json.dumps(meta,indent=2))
        d=detect_scale(rgb,xyz,m['world_camera']);d.pop('pan_edge_pixels',None);d['capture_time']=meta['time']
        (folder/'scale-detection.json').write_text(json.dumps(d,indent=2))
if __name__=='__main__':main()
