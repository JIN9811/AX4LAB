#!/usr/bin/env python3
"""Build static surface references from the existing packed assets; no hardware."""
import json
from pathlib import Path
import numpy as np
from layout import ROOT

def sample(asset):
 meta=json.loads((ROOT/'assets'/f'{asset}.json').read_text());raw=(ROOT/'assets'/f'{asset}.bin').read_bytes();tri=[]
 for part in meta['parts']:
  if part.get('transmission') or part.get('opacity',1)<1:continue
  if asset=='printer' and part.get('link')!='base':continue
  verts=part['vertices'];faces=part['faces'];v=np.frombuffer(raw,dtype='<f4',count=verts['count'],offset=verts['offset']).reshape(-1,3);f=np.frombuffer(raw,dtype='<u4',count=faces['count'],offset=faces['offset']).reshape(-1,3);t=v[f]
  tri.extend(t[(t[:,:,2].max(1)<.50)&(t[:,:,2].min(1)>.02)])
 tri=np.asarray(tri);normals=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]);area=np.linalg.norm(normals,axis=1);keep=area>1e-10;tri,normals,area=tri[keep],normals[keep],area[keep];normals/=area[:,None]
 rng=np.random.default_rng(42);ids=rng.choice(len(tri),180000,p=area/area.sum());u=rng.random((len(ids),2));s=np.sqrt(u[:,0]);v=tri[ids];points=v[:,0]*(1-s[:,None])+v[:,1]*(s*(1-u[:,1]))[:,None]+v[:,2]*(s*u[:,1])[:,None]
 name='scale-cad' if asset=='scale' else asset
 np.savez_compressed(ROOT/'registration'/f'{name}.npz',points=points.astype('f4'),normals=normals[ids].astype('f4'))
 print(name,len(points))
if __name__=='__main__':
 for name in ('printer','scale'):sample(name)
