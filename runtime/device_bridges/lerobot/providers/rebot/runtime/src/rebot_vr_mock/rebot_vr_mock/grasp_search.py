"""Pure search-region geometry and red-specimen filtering; no robot interfaces."""
from dataclasses import dataclass
import math
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from .utm_scene import UPPER_PLATEN_DIAMETER_M

SURFACE_NAMES = ('table', 'utm_platen', 'scale_pan', 'printer_left', 'printer_right')
VIEW_OFFSETS = ((0,0),(-.25,-.25),(-.25,.25),(.25,.25),(.25,-.25))
CAMERA_ROLLS = (0, math.pi/2, -math.pi/2, math.pi, math.pi/4, -math.pi/4)


@dataclass(frozen=True)
class Region:
    """Horizontal support in world metres. Ceiling is the physical gap above it."""
    x: float = .35
    y: float = 0.
    yaw: float = 0.
    size: float = .3
    surface: str | None = None
    z: float = 0.
    depth: float | None = None
    circle: bool = False
    ceiling: float | None = None

    def __post_init__(self):
        if self.surface is not None and self.surface not in SURFACE_NAMES:
            raise ValueError('Unknown search surface')
        if not np.isfinite([self.x,self.y,self.yaw,self.z,*self.dimensions]).all() or min(self.dimensions)<=0:
            raise ValueError('Invalid search region')
        if self.circle and not math.isclose(*self.dimensions):
            raise ValueError('Circular support requires equal diameters')
        if self.ceiling is not None and (not math.isfinite(self.ceiling) or self.ceiling<0):
            raise ValueError('Invalid support clearance')
        if self.surface is None:
            if not .05<=self.size<=.6:
                raise ValueError('Invalid search region')
            c=self.corners()
            if c[:,0].min()<-1e-8 or c[:,0].max()>.9+1e-8 or abs(c[:,1]).max()>.45+1e-8:
                raise ValueError('Search region must stay on the 900mm table')

    @property
    def dimensions(self):
        return (self.size, self.size if self.depth is None else self.depth)

    def rotation(self):
        c,s=math.cos(self.yaw),math.sin(self.yaw)
        return np.array([[c,-s],[s,c]])

    def corners(self):
        local=np.array([[-1,-1],[-1,1],[1,1],[1,-1]])*self.dimensions/2
        return local@self.rotation().T+[self.x,self.y]

    def contains_xy(self,world):
        local=(np.asarray(world)[...,:2]-[self.x,self.y])@self.rotation()
        scaled=2*local/self.dimensions
        if self.circle:
            return np.sum(scaled**2,axis=-1)<=1+1e-12
        return (np.abs(scaled)<=1+1e-12).all(axis=-1)

    def contains(self,world):
        p=np.asarray(world)
        height=p[...,2]-self.z
        limit=.12 if self.ceiling is None else min(.12,self.ceiling)
        return self.contains_xy(p)&(height>.006)&(height<limit)

    def approach_clear(self,target,pre):
        """Test a straight approach or optical ray against the upper footprint."""
        if self.ceiling is None:
            return True
        start, end = np.asarray(target)[:3,3], np.asarray(pre)[:3,3]
        return self.ray_clear(start,end)

    def ray_clear(self,start,end):
        if self.ceiling is None:
            return True
        upper=self.z+self.ceiling
        if start[2]>=upper:
            return False
        if end[2]<upper:
            return True
        crossing=start+(end-start)*((upper-start[2])/(end[2]-start[2]))
        if self.surface == 'utm_platen':
            # The upper disk is 150 mm across. The lower search footprint is 148 mm.
            return np.linalg.norm(crossing[:2] - [self.x, self.y]) > UPPER_PLATEN_DIAMETER_M / 2
        return not self.contains_xy(crossing)

    def dump(self):
        data=dict(x=self.x,y=self.y,yaw=self.yaw,size=self.size)
        for key,default in (('surface',None),('z',0.),('depth',None),('circle',False),('ceiling',None)):
            if getattr(self,key)!=default or (key=='z' and self.surface is not None):
                data[key]=getattr(self,key)
        return data


def look_at(position,center):
    camera=np.eye(4)
    camera[:3,3]=position
    optical=np.asarray(center)-position
    optical/=np.linalg.norm(optical)
    right=np.cross(optical,[1.,0.,0.])
    if np.linalg.norm(right)<1e-9:
        right=np.cross(optical,[0.,1.,0.])
    right/=np.linalg.norm(right)
    camera[:3,:3]=np.column_stack([right,np.cross(optical,right),optical])
    return camera


def camera_rolls(camera):
    for angle in CAMERA_ROLLS:
        c,s=math.cos(angle),math.sin(angle)
        candidate=camera.copy()
        candidate[:3,:3]=camera[:3,:3]@np.array([[c,-s,0],[s,c,0],[0,0,1]])
        yield candidate


def rim_camera(region,center,index):
    """Aim underneath an overhead platen from its exposed rim, towards the base."""
    remaining=region.z+region.ceiling-center[2]
    if remaining<=0 or region.ceiling<=.006:
        return None
    # Bound the distance from any observed target point to the farthest edge.
    reach=np.linalg.norm(np.asarray(region.dimensions)/2)+np.linalg.norm(center[:2]-[region.x,region.y])
    radius=max(.19,reach+.09)
    angle=math.atan2(-region.y,-region.x)+math.radians((0,-35,35,70,-70)[index])
    rise=min(.19,.8*remaining*radius/reach)
    position=center+[radius*math.cos(angle),radius*math.sin(angle),rise]
    return look_at(position,center)


def observation_center(region):
    height=.035 if region.ceiling is None else min(.035,region.ceiling*.5)
    return np.array([region.x,region.y,region.z+height])


def region_view(region,index,height,radius=1.):
    center=observation_center(region)
    if region.ceiling is not None and region.ceiling<=.006:
        return None
    offset=np.asarray(VIEW_OFFSETS[index])*region.dimensions*radius
    position=np.r_[center[:2]+region.rotation()@offset,region.z+height]
    if not region.ray_clear(center,position):
        return rim_camera(region,center,index)
    return look_at(position,center)


def observation_poses(region,height=.25):
    if not .15<=height<=.4:raise ValueError('Observation height out of range')
    return [pose for i in range(5) if (pose:=region_view(region,i,height)) is not None]


def equipment_view(region, index):
    """Look through the printer's front opening or toward the scale from the robot."""
    if index == 4:
        return region_view(region, 0, .25)
    if region.surface == 'scale_pan':
        azimuth = math.atan2(-region.y, -region.x)
    else:
        # The AX4LAB printer's front opening is along its local negative Y axis.
        azimuth = region.yaw - math.pi/2
    distance, rise, angle = ((.38, .11, 0), (.43, .08, 0), (.37, .13, 22), (.37, .13, -22))[index]
    azimuth += math.radians(angle)
    center = observation_center(region)
    return look_at(center + [distance*math.cos(azimuth), distance*math.sin(azimuth), rise], center)


def observation_candidates(region,index):
    if index not in range(5):raise ValueError('Invalid observation index')
    previous=None
    if region.ceiling is None and region.surface in ('scale_pan', 'printer_left', 'printer_right'):
        previous = equipment_view(region, index)
        yield from camera_rolls(previous)
    for height,radius in ((.25,1.),(.30,1.),(.20,1.),(.25,.65)):
        camera=region_view(region,index,height,radius)
        if camera is not None and not np.array_equal(camera,previous):
            yield from camera_rolls(camera)
        previous=camera


def observation_candidates_at(center,index,size=.3,yaw=0.):
    """Free-space object scanning, independent of support search bounds."""
    center=np.asarray(center,dtype=float)
    if center.shape!=(3,) or not np.isfinite(center).all() or not math.isfinite(yaw) or not .05<=size<=.6:
        raise ValueError('Invalid observation center')
    if index not in range(5):raise ValueError('Invalid observation index')
    c,s=math.cos(yaw),math.sin(yaw)
    offset=np.array([[c,-s],[s,c]])@(np.asarray(VIEW_OFFSETS[index])*size)
    for height,radius in ((.25,1.),(.30,1.),(.20,1.),(.25,.65)):
        position=center+np.r_[offset*radius,height-.035]
        yield from camera_rolls(look_at(position,center))


def detect_specimen(rgb,xyz,world_camera,region,min_pixels=45,*,require_unique=False):
    rgb=np.asarray(rgb).astype(float);xyz=np.asarray(xyz);w=np.asarray(world_camera)
    if rgb.shape!=xyz.shape or rgb.ndim!=3 or rgb.shape[2]!=3 or w.shape!=(4,4) or not np.isfinite(w).all():
        raise ValueError('Invalid RGB-D geometry')
    world=xyz@w[:3,:3].T+w[:3,3]
    red=(rgb[...,0]>60)&(rgb[...,0]>1.35*rgb[...,1])&(rgb[...,0]>1.25*rgb[...,2])
    valid=region.contains(world)&(xyz[...,2]>.07)&(xyz[...,2]<.5)
    # Connect the RGB silhouette first. A depth hole or diagonal lattice
    # connection can otherwise split one specimen into several candidates.
    labels,n=ndimage.label(red,structure=np.ones((3,3),dtype=bool))
    mask=np.zeros(red.shape,bool)
    if n and valid.any():
        counts=np.bincount(labels[valid],minlength=n+1);counts[0]=0;k=int(counts.argmax())
        if require_unique and np.count_nonzero(counts>=min_pixels)>1:
            raise ValueError('Multiple possible red specimens in observation')
        if counts[k]>=min_pixels:mask=ndimage.binary_fill_holes(labels==k)&valid
    result={'detected':bool(mask.any()),'mask':mask,'detector':'red_rgb_depth_roi_v1','black_face':'unverified'}
    if mask.any():
        y,x=np.where(mask);result.update(pixels=int(mask.sum()),bbox=[int(x.min()),int(y.min()),int(x.max()+1),int(y.max()+1)],world_center=np.median(world[mask],axis=0).tolist())
    return result

def select_grasps(grasps,target_xyz,max_distance=.02,max_width=.08):
    g=np.asarray(grasps);p=np.asarray(target_xyz)
    if g.ndim!=2 or g.shape[1]!=17:raise ValueError('Expected Nx17 grasp array')
    p=p[np.isfinite(p).all(axis=1)]
    if not len(p):return g[:0]
    good=np.isfinite(g).all(axis=1)&(g[:,1]>0)&(g[:,1]<=max_width)
    d=np.full(len(g),np.inf)
    d[good]=cKDTree(p).query(g[good,13:16])[0]
    return g[good&(d<=max_distance)]

class PreviewGate:
    def __init__(self):self.clear()
    def clear(self):self.approval=None
    def approve(self,region,joints,indices,now):
        if not indices:raise ValueError('No reachable observation poses')
        self.approval=(region.dump(),dict(joints),list(indices),now)
    def valid(self,region,joints,now):
        if self.approval is None:return False
        r,q,indices,t=self.approval
        return r==region.dump() and 0<=now-t<300 and bool(q) and set(q)==set(joints) and all(math.isfinite(joints[k]) and abs(joints[k]-v)<.02 for k,v in q.items())
