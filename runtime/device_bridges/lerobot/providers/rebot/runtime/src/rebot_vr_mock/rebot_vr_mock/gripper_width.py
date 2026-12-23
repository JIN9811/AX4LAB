"""Measured carriage width; pure fitting and process-lifetime conversion snapshots."""
from dataclasses import dataclass
from functools import lru_cache
import json
import math
import os
from pathlib import Path
from . import side_identity


@dataclass(frozen=True)
class WidthMap:
    slope: float = .01
    offset: float = 0.

    def __post_init__(self):
        if not all(math.isfinite(x) for x in (self.slope,self.offset)) or self.slope<=0:
            raise ValueError('Invalid gripper width conversion')

    def motor_to_finger(self, angle):
        if not math.isfinite(angle):raise ValueError('Nonfinite gripper angle')
        return self.offset+self.slope*angle

    def finger_to_motor(self, position):
        if not math.isfinite(position):raise ValueError('Nonfinite gripper position')
        return (position-self.offset)/self.slope


def fit_width(samples, baseline_mm):
    if not math.isfinite(baseline_mm) or baseline_mm<=0 or len(samples)<2:
        raise ValueError('At least two widths and a positive CAD reference are required')
    q=[s['motor_rad'] for s in samples];w=[s['width_mm'] for s in samples]
    if not all(not isinstance(x,bool) and math.isfinite(x) for x in q+w) or not all(0<x<500 for x in w):
        raise ValueError('Invalid measured width/angle')
    if max(q)-min(q)<.5 or max(w)-min(w)<10:
        raise ValueError('Measure openings separated by at least 0.5 rad and 10 mm')
    qm=sum(q)/len(q);wm=sum(w)/len(w)
    slope=sum((a-qm)*(b-wm) for a,b in zip(q,w))/sum((a-qm)**2 for a in q)
    intercept=wm-slope*qm
    result=WidthMap(slope/2000.,(intercept-baseline_mm)/2000.)
    residual=max(abs(b-(intercept+slope*a)) for a,b in zip(q,w))
    if residual>1.:raise ValueError(f'Measurements are not linear: residual {residual:.2f} mm > 1 mm')
    return result


def config_path():
    root=Path(__file__).resolve().parents[3]
    return Path(os.environ.get('REBOT_GRIPPER_WIDTH_CONFIG',str(root/'config/gripper-width.json')))


LEGACY_OPEN_RAD = math.radians(270)
MODEL_RAIL_M = .05


@lru_cache(maxsize=8)
def travel_profiles(path, serials):
    if not path.exists():
        return {}
    records = json.loads(path.read_text())['adapters']
    profiles = {}
    for side, serial in serials:
        record = records.get(serial, {})
        if 'open_travel_deg' in record:
            span = record['open_travel_deg']
            if isinstance(span, bool) or not 0 < span < 720 or not math.isfinite(record['closed_native_deg']):
                raise ValueError(f'{side}: invalid measured gripper travel')
            profiles[side] = (math.radians(record['closed_native_deg']), math.radians(span))
    return profiles


def travel_profile(side):
    if side is None:
        return None
    serials = side_identity.ADAPTER_SERIALS
    if side not in serials:
        raise ValueError('Expected left/right arm')
    return travel_profiles(config_path().with_name('gripper-zero.json'), tuple(serials.items())).get(side)


def open_position(side):
    profile = travel_profile(side)
    return profile[1] if profile else LEGACY_OPEN_RAD


def model_span(side):
    profile = travel_profile(side)
    return profile[1] if profile else 5.


def load_maps(path, zero_path, serials=None):
    if serials is None:
        serials = side_identity.ADAPTER_SERIALS
    path=Path(path)
    # In the absence of caliper data, scale the nominal rail to the two
    # observed mechanical endpoints. A measured carriage mapping takes precedence.
    profiles = travel_profiles(Path(zero_path), tuple(serials.items()))
    defaults = {side:WidthMap(MODEL_RAIL_M / profiles[side][1])
                if side in profiles else WidthMap() for side in serials}
    if not path.exists():return defaults
    data=json.loads(path.read_text())
    if data.get('schema')!='rebot.gripper-width.v1' or not isinstance(data.get('adapters'),dict):
        raise ValueError('Invalid gripper width config')
    zeros=json.loads(Path(zero_path).read_text())['adapters'];result={}
    for side,serial in serials.items():
        saved=data['adapters'].get(serial)
        if saved is None:result[side]=defaults[side];continue
        if serial not in zeros or saved['closed_native_deg']!=zeros[serial]['closed_native_deg']:
            raise ValueError(f'{side}: gripper width uses another zero reference; recalibrate')
        result[side]=WidthMap(saved['slope_m_per_rad'],saved['offset_m'])
    return result


@lru_cache(maxsize=1)
def runtime_maps():
    # Never switch motor/model coordinates halfway through a running process.
    path=config_path()
    return load_maps(path,path.with_name('gripper-zero.json'))


def width_map(side):
    if side not in side_identity.ADAPTER_SERIALS:raise ValueError('Expected left/right arm')
    return runtime_maps()[side]


@lru_cache(maxsize=2)
def standalone_gripper(side):
    """Virtual-only geometry; measured sessions always use the active adapter pair."""
    path = config_path()
    zeros = path.with_name('gripper-zero.json')
    serials = side_identity.DEFAULT_SERIALS
    mapping = load_maps(path, zeros, serials)[side]
    profile = travel_profiles(zeros, tuple(serials.items())).get(side)
    return mapping, profile[1] if profile else LEGACY_OPEN_RAD, profile[1] if profile else 5.


def mapping_metadata():
    maps=runtime_maps()
    zeros=json.loads(config_path().with_name('gripper-zero.json').read_text())['adapters']
    return {'schema':'rebot.gripper-width.v1',
            'formula':'finger_m = offset_m + slope_m_per_rad * clip(motor_rad,0,model_span_rad); action only; state unclipped',
            'adapters':{serial:{'side':side,'slope_m_per_rad':maps[side].slope,
                                'offset_m':maps[side].offset,'model_span_rad':model_span(side),'closed_native_deg':zeros[serial]['closed_native_deg']}
                        for side,serial in side_identity.ADAPTER_SERIALS.items()}}


def cad_carriage_width_mm():
    """CNC carriage outer faces, in the gripper_end sliding-axis frame at q=0."""
    import numpy as np
    import xml.etree.ElementTree as E
    from .workcell import data_root
    from .grasp_geometry import fk
    vendor=data_root()/'vendor';root=E.parse(vendor/'RS/urdf/ReBot_Arm_RS.urdf').getroot()
    joint=E.SubElement(root,'joint',name='measurement_root',type='fixed')
    E.SubElement(joint,'parent',link='world');E.SubElement(joint,'child',link='base_link')
    frames=fk(root,{});parent=np.linalg.inv(frames['gripper_end']);faces={}
    for jaw in ('left','right'):
        path=vendor/f'RS/meshes/visual/cnc_{jaw}.STL';data=path.read_bytes();n=int.from_bytes(data[80:84],'little')
        if len(data)!=84+n*50:raise ValueError('Expected binary carriage STL')
        v=np.ndarray((n,3,3),dtype='<f4',buffer=data,offset=96,strides=(50,12,4)).reshape(-1,3)
        t=parent@frames['gripper_'+jaw];points=v@t[:3,:3].T+t[:3,3]
        # Ignore the rack tail extending across the centre: measure each
        # carriage's face in its OWN outward travel direction.
        faces[jaw]=points[:,1].min() if jaw=='left' else points[:,1].max()
    return float((faces['right']-faces['left'])*1000)
