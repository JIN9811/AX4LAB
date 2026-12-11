"""QM100T geometry and kinematics. Pure calculations; no hardware connection."""
import json
import math
import numbers
from pathlib import Path
import numpy as np
from .workcell import data_root, load_workcell


UPPER_PLATEN_DIAMETER_M = .150


def world_from_utm(config):
    u = config['utm']
    for name in ('x_m', 'y_m', 'yaw_rad'):
        if isinstance(u[name], bool) or not isinstance(u[name], numbers.Real) or not math.isfinite(u[name]):
            raise ValueError('Nonfinite UTM placement')
    c, s = math.cos(u['yaw_rad']), math.sin(u['yaw_rad'])
    base = np.eye(4)
    base[:2, :2] = [[c, -s], [s, c]]
    z = u.get('z_m', -config['table']['height_m'])
    if isinstance(z, bool) or not isinstance(z, numbers.Real) or not math.isfinite(z):
        raise ValueError('Nonfinite UTM placement')
    base[:3, 3] = [u['x_m'], u['y_m'], z]
    return base


class UTMSceneModel:
    def __init__(self,config=None,assets=None):
        self.config=config or load_workcell()
        self.assets=Path(assets or data_root()/'assets/qm100t')
        self.metadata=json.loads((self.assets/'model.json').read_text())
        self.k=self.metadata['kinematics']
        self.meshes=np.load(self.assets/'collision.npz',allow_pickle=False)
        self.gap_mm=self.config['utm']['gap_mm']
        self.base = world_from_utm(self.config)
        self.transforms(self.gap_mm)

    def gap_metres(self,gap_mm):
        if isinstance(gap_mm,bool) or not isinstance(gap_mm,numbers.Real) or not math.isfinite(gap_mm):
            raise ValueError('Gap must be a finite number in mm')
        gap=gap_mm/1000
        if not self.k['min_gap']<=gap<=self.k['max_gap']:
            raise ValueError('Gap outside model preview range')
        return gap

    def transforms(self,gap_mm):
        gap = self.gap_metres(gap_mm)
        upper=self.k['lower_surface_z']+gap
        bottom=upper+self.k['upper_stack'];top=bottom+self.k['crosshead_thickness']
        result={}
        for group in self.metadata['groups']:
            local=np.eye(4)
            if group=='Crosshead':local[2,3]=upper
            elif group.startswith('BellowsLower'):
                local[2,3]=self.k['deck_height'];local[2,2]=bottom-self.k['deck_height']
            elif group.startswith('BellowsUpper'):
                local[2,3]=top;local[2,2]=self.k['top_under']-top
            result[group]=self.base@local
        return result

    def visual_path(self,group):
        return self.assets/self.metadata['groups'][group]['visual']

    def collision_mesh(self,group,gap_mm):
        transform=self.transforms(gap_mm)[group]
        v=self.meshes[group+'_vertices']
        return v@transform[:3,:3].T+transform[:3,3],self.meshes[group+'_triangles']

    def platen_frames(self,gap_mm):
        """Rigid parent-to-child poses, with both platen axes pointing up."""
        lower = np.eye(4)
        lower[:3,3] = [0., self.k['frame_y_offset'], self.k['lower_surface_z']]
        upper = np.eye(4)
        upper[2,3] = self.gap_metres(gap_mm)
        return lower, upper

    def contact_points(self,gap_mm):
        lower, upper = self.platen_frames(gap_mm)
        world_lower = self.base @ lower
        return {'lower': world_lower[:3,3].tolist(),
                'upper': (world_lower @ upper)[:3,3].tolist()}
