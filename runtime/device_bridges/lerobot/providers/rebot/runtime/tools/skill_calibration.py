"""Snapshot existing D555 registration and per-serial D405 optics without owning a camera."""
import json
import time
import uuid
import numpy as np


def camera_geometry(folder, cameras):
    optics = {}
    for side in ('left','right'):
        key = side+'_wrist'
        for path in sorted(folder.glob('*/*/metadata.json'), reverse=True):
            try:
                meta = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if meta.get('serial')==cameras[key]['serial_number_or_name'] and meta.get('intrinsics'):
                optics[key] = dict(intrinsics=meta['intrinsics'],link=side+'_camera_color_optical_frame',
                                   source=str(path.relative_to(folder)))
                break
    token = uuid.uuid4().hex
    req = folder/'overhead-frame.request'
    if req.exists():
        return optics
    capture = folder/('overhead-'+token+'.npz')
    try:
        with req.open('x') as f:
            f.write(token)
        for _ in range(75):
            if capture.exists():
                with np.load(capture,allow_pickle=False) as data:
                    xyz=data['xyz'][::5,::5]
                    y,x=np.indices(xyz.shape[:2])*5
                    valid=xyz[:,:,2] > .1
                    if valid.sum()<30:
                        break
                    rays=xyz[valid,:2]/xyz[valid,2:3]
                    fx,cx=np.polyfit(rays[:,0],x[valid],1)
                    fy,cy=np.polyfit(rays[:,1],y[valid],1)
                    optics['front']=dict(world_camera=data['world_camera'].tolist(),
                        intrinsics=[float(v) for v in (fx,fy,cx,cy)],
                        source='registered D555 ray fit',time=float(data['timestamp']))
                break
            time.sleep(.04)
    finally:
        if req.exists() and req.read_text().strip()==token:
            req.unlink(missing_ok=True)
        capture.unlink(missing_ok=True)
    return optics
