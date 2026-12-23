"""Measured-pose RGB-D fusion; no guessed geometry or registration offsets."""
import numpy as np

def world_to_camera(points,world_camera):
 w=np.asarray(world_camera,float)
 return (np.asarray(points)-w[:3,3])@w[:3,:3]

def _voxel(points,colors,size):
 if not len(points):return points.reshape(0,3),colors.reshape(0,3)
 keys=np.floor(points/size+1e-7).astype(np.int64)
 _,inverse=np.unique(keys,axis=0,return_inverse=True);n=np.bincount(inverse)
 p=np.stack([np.bincount(inverse,weights=points[:,i])/n for i in range(3)],axis=1)
 c=np.stack([np.bincount(inverse,weights=colors[:,i])/n for i in range(3)],axis=1)
 return p,np.clip(np.rint(c),0,255).astype(np.uint8)

def fuse_clouds(frames,target_voxel=.0004,background_voxel=.008):
 if not 0<target_voxel<=background_voxel:raise ValueError('Invalid voxel sizes')
 points=[];colors=[];labels=[]
 for f in frames:
  xyz=np.asarray(f['xyz'],float).reshape(-1,3);rgb=np.asarray(f['color']).reshape(-1,3);mask=np.asarray(f['target'],bool).reshape(-1);w=np.asarray(f['world_camera'],float)
  if len(xyz)!=len(rgb) or len(mask)!=len(xyz) or w.shape!=(4,4) or not np.isfinite(w).all():raise ValueError('Invalid frame')
  valid=np.isfinite(xyz).all(1)&np.isfinite(rgb).all(1)
  points.append(xyz[valid]@w[:3,:3].T+w[:3,3]);colors.append(rgb[valid]);labels.append(mask[valid])
 if not points:return np.empty((0,3)),np.empty((0,3),np.uint8),np.empty(0,bool)
 p=np.concatenate(points);c=np.concatenate(colors);m=np.concatenate(labels)
 foreground,fc=_voxel(p[m],c[m],target_voxel);background,bc=_voxel(p[~m],c[~m],background_voxel)
 # Do not draw coarse background samples on top of dense target voxels.
 if len(foreground) and len(background):
  occupied={tuple(k) for k in np.floor(foreground/background_voxel+1e-7).astype(np.int64)}
  keep=np.array([tuple(k) not in occupied for k in np.floor(background/background_voxel+1e-7).astype(np.int64)])
  background,bc=background[keep],bc[keep]
 return np.r_[foreground,background],np.r_[fc,bc],np.r_[np.ones(len(foreground),bool),np.zeros(len(background),bool)]
