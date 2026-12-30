"""Shared task editor / BT / planner contract for force-guided surface strokes."""
import base64
import json
import math
import re

PROBE = 'MoveUntilContact'
STROKE = 'ForceControlledMove'
CONTACT_TYPES = (PROBE, STROKE)
OPTIONAL = {PROBE: {'bed_correction_mm', 'velocity', 'contact_surface', 'tracking_mm'},
            STROKE: {'bed_correction_mm', 'level_sweep', 'finish_sweep', 'direct_retreat', 'velocity',
                     'touchdown_mm_s','tracking_mm','press_mm','press_during_pull','displacement_mm','roll_deg','yaw_deg','end_target_n','float_wrist','contact_surface'}}
RATE_KEYS = {'seek_mm_s', 'speed_mm_s'}
FRAMES = ('world', 'tool', 'printer_left', 'printer_right')
BASE = dict(arm='right', operation='plan', frame='world', x_mm=0., y_mm=0.,
            z_offset_mm=0., pitch_deg=45., width_mm=0., travel_mm=5.,
            seek_mm_s=2., contact_n=1.5, limit_n=6.)
DEFAULTS = {PROBE: BASE, STROKE: dict(BASE, target_n=2., stroke_mm=10.,
            direction_deg=0., speed_mm_s=6., gain_mm_s_n=1.)}
LIMITS = dict(velocity=(.01,1.), x_mm=(-1000,1000), y_mm=(-1000,1000), z_offset_mm=(-100,100), bed_correction_mm=(-100,100),
              pitch_deg=(0,90), width_mm=(0,100), travel_mm=(.1,30), tracking_mm=(0,7), press_mm=(0,10),
              displacement_mm=(.1,10), roll_deg=(-90,90), yaw_deg=(-180,180),
              seek_mm_s=(.1,10), touchdown_mm_s=(.1,10), contact_n=(.1,50), limit_n=(.2,60),
              target_n=(.1,50), end_target_n=(.1,50), stroke_mm=(.1,150), direction_deg=(-360,360),
              speed_mm_s=(.1,50), gain_mm_s_n=(.01,10))


def validate_contact(kind, p):
    if kind not in CONTACT_TYPES or not isinstance(p, dict):
        raise ValueError('Invalid contact motion parameters.')
    required = DEFAULTS[kind].keys()
    if 'velocity' in p:
        required = required - RATE_KEYS
    if (p.keys()-OPTIONAL[kind] != required
            or any(type(p.get(k,False)) is not bool for k in ('finish_sweep','level_sweep','direct_retreat','press_during_pull','float_wrist'))):
        raise ValueError('Invalid contact motion parameters.')
    if p['arm'] not in ('left','right') or p['operation'] not in ('plan','run') or p['frame'] not in FRAMES:
        raise ValueError('Choose a contact arm, coordinate frame and operation.')
    if p.get('contact_surface','fingers') not in ('fingers','body_edge'):
        raise ValueError('Choose a gripper contact surface.')
    if p.get('contact_surface') == 'body_edge' and not p['frame'].startswith('printer_'):
        raise ValueError('The gripper body edge requires a printer bed frame.')
    for key, (lo, hi) in LIMITS.items():
        if key in p and (type(p[key]) not in (float,int) or not math.isfinite(p[key]) or not lo<=p[key]<=hi):
            raise ValueError(f'{key} must be between {lo} and {hi}.')
    body_probe = kind == PROBE and p.get('contact_surface') == 'body_edge'
    if 'displacement_mm' in p:
        if p.get('contact_surface') != 'body_edge' or not p.get('direct_retreat'):
            raise ValueError('Displacement requires a gripper body sweep with direct retreat.')
        if any(p.get(k) for k in ('press_mm','tracking_mm','float_wrist','level_sweep','press_during_pull','end_target_n')):
            raise ValueError('Fixed displacement cannot be combined with adaptive pressing.')
    elif 'roll_deg' in p or 'yaw_deg' in p:
        raise ValueError('Taught angles require fixed displacement.')
    if p.get('tracking_mm') and not body_probe and not (
            p['frame'].startswith('printer_') and p.get('level_sweep') and 'touchdown_mm_s' in p):
        raise ValueError('Tracking compensation requires a level printer sweep with contact detection.')
    if p.get('press_mm') and not (p.get('tracking_mm') and p.get('contact_surface') == 'body_edge'):
        raise ValueError('Post-contact travel requires a tracked gripper body sweep.')
    if p.get('press_during_pull') and not p.get('press_mm'):
        raise ValueError('Press during pull requires post-contact travel.')
    if p.get('float_wrist') and not (p.get('tracking_mm') and p.get('contact_surface')=='body_edge'):
        raise ValueError('Compliant wrist needs a tracked body edge.')
    if not p['contact_n']<=p.get('target_n',p['contact_n'])<p['limit_n']:
        raise ValueError('Require contact threshold ≤ target force < stop force.')
    if 'end_target_n' in p and not p['contact_n']<=p['end_target_n']<p['limit_n']:
        raise ValueError('Require contact threshold ≤ end force < stop force.')
    return p


def encode_contact(kind, params):
    data=json.dumps([kind,validate_contact(kind,params)],separators=(',',':')).encode()
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def decode_contact(encoded):
    if not isinstance(encoded,str) or not re.fullmatch('[A-Za-z0-9_-]{1,4096}',encoded):
        raise ValueError('Invalid contact program.')
    kind,params=json.loads(base64.b64decode(encoded+'='*(-len(encoded)%4),altchars=b'-_',validate=True))
    return kind,validate_contact(kind,params)


def validate_overlap(value):
    if isinstance(value,str):
        ident=value
    elif isinstance(value,dict) and set(value)=={'task_id','revision','kind','params'}:
        ident=value['task_id']
        if type(value['revision']) is not int or value['revision']<1:
            raise ValueError('Missing contact task revision.')
        validate_contact(value['kind'],value['params'])
    else:
        raise ValueError('Select a saved contact task.')
    if not isinstance(ident,str) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,63}',ident):
        raise ValueError('Invalid contact task ID.')
    return ident


def match_overlap(parent, value):
    validate_overlap(value)
    if (parent.get('source') not in FRAMES[2:] or parent.get('destination')!='held_home'
            or parent.get('vision_backend','graspnet')!='graspnet'):
        raise ValueError('Overlap requires GraspNet on a printer source.')
    if isinstance(value,dict):
        p=value['params']
        if p['frame']!=parent['source'] or p['arm']!=parent.get('arm',parent.get('side')):
            raise ValueError('Contact motion must use the same printer and arm as the pickup.')
        if parent['operation']=='run' and p['operation']!='run':
            raise ValueError('The linked contact task is set to Plan only.')
