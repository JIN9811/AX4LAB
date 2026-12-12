#!/usr/bin/env python3
"""Detect scale in a saved RGB-D capture. No live camera, ROS or motor access."""
import argparse,json,sys
from pathlib import Path
import numpy as np
import cv2
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.scale_detection import detect_scale

def main():
    p=argparse.ArgumentParser();p.add_argument('--capture',type=Path,required=True);a=p.parse_args()
    data=np.load(a.capture/'rgbd.npz');meta=json.loads((a.capture/'metadata.json').read_text())
    result=detect_scale(data['color'],data['xyz'],meta['world_camera']);result['capture_time']=meta['time'];result['camera_calibrated']=meta.get('calibrated',False);result['camera_serial']=meta['serial']
    image=data['color'].copy()
    if result['detected']:
        edge=np.array(result.pop('pan_edge_pixels'),int);image[edge[:,1],edge[:,0]]=[255,140,0]
        x,y,w,h=result['panel_bbox'];cv2.rectangle(image,(x,y),(x+w,y+h),(0,255,80),2)
        t=np.array(result['world_scale']);cv2.putText(image,f"ESTIMATE x={t[0,3]:.3f} y={t[1,3]:.3f}",(12,30),cv2.FONT_HERSHEY_SIMPLEX,.6,(255,255,255),2)
    else:cv2.putText(image,'NO RELIABLE MATCH',(12,30),cv2.FONT_HERSHEY_SIMPLEX,.6,(255,100,0),2)
    cv2.imwrite(str(a.capture/'scale-detection.png'),cv2.cvtColor(image,cv2.COLOR_RGB2BGR))
    (a.capture/'scale-detection.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))
if __name__=='__main__':main()
