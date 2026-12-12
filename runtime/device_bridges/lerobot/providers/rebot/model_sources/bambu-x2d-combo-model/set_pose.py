#!/usr/bin/env python3
"""Write a posed USD layer. No connection to the physical printer."""
import argparse,json,os
from pathlib import Path
from pxr import Gf,Usd,UsdGeom
from model import ROOT,load_model,pose_transforms

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pose-json',type=Path)
    for name in ['head-x-mm','head-y-mm','bed-down-mm','door-deg','ams-lid-deg']:
        parser.add_argument('--'+name,type=float)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();params,links,_=load_model();pose=params['default_pose'].copy()
    if args.pose_json:
        p=json.loads(args.pose_json.read_text());pose.update(p.get('pose',p))
    for k in pose:
        value=getattr(args,k,None)
        if value is not None:pose[k]=value
    _,world=pose_transforms(links,pose)
    target=args.output.resolve();target.parent.mkdir(parents=True,exist_ok=True)
    if target in [(ROOT/'exports/x2d_combo.usda').resolve(),(ROOT/'exports/x2d_combo.usdc').resolve()]:
        raise ValueError('Use a separate pose layer, not the base model path.')
    stage=Usd.Stage.CreateNew(str(target));stage.GetRootLayer().subLayerPaths=[os.path.relpath(ROOT/'exports/x2d_combo.usdc',target.parent)]
    for name,t in world.items():
        UsdGeom.Xformable(stage.GetPrimAtPath('/X2D/'+name)).GetOrderedXformOps()[0].Set(Gf.Matrix4d(*t.T.ravel().tolist()))
    stage.GetRootLayer().Save();print(json.dumps({'file':str(target),'pose':pose},indent=2))

if __name__=='__main__':main()
