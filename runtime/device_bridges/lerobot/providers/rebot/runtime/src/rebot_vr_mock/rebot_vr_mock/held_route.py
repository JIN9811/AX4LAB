"""Whole-route validation and measured-contact execution ordering; no motor IO."""
import numpy as np
from .bimanual_reorient import validate_path,rigid

HOME_CONTACT_TOLERANCE_M=0.003  # Same default as the MoveIt response validator.


def validate_route(data,seed_sha256,point,face,released=False):
    if (data.get('schema')!='rebot.held-route.v1' or data.get('success') is not True or
        data.get('seed_sha256')!=seed_sha256 or data.get('face')!=face or
        not np.allclose(data.get('point_m',[]),point,atol=1e-9,rtol=0)):
        raise ValueError('Complete route for this exact snapshot, point and face required')
    q=dict(data['start_state']);holder=data['initial_holder']
    if released:
        if holder is not None or data['initial_relative'] is not None:raise ValueError('Released audit has held attachment')
    else:
        if holder not in ('left','right'):raise ValueError('Unknown initial holder')
        rigid(data['initial_relative'])
    if not data.get('collision_samples',0) or not data.get('stages'):raise ValueError('Unchecked held route')
    last_close=None;last_open=None;retreated=False
    for s in data['stages']:
        start=s['start'] if s['kind']=='motion' else s['q']
        if set(start)!=set(q) or any(not np.isfinite(v) or abs(q[n]-v)>1e-4 for n,v in start.items()):
            raise ValueError('Route joint continuity failed')
        if s.get('relative') is not None:rigid(s['relative'])
        if s['kind']=='motion':
            if s['holder']!=holder:raise ValueError('Unannounced attachment transfer')
            names=s['joint_names'];side=s['side']
            if side not in ('left','right'):raise ValueError('Unknown moving arm')
            allowed=[{f'{side}_joint{i}' for i in range(1,7)},{f'{side}_gripper_joint{i}' for i in (1,2)}]
            if set(names) not in allowed:raise ValueError('Unexpected trajectory joint set')
            validate_path(q,names,s['positions'],s['times']);q.update(zip(names,s['positions'][-1]))
            fingers='_gripper_' in names[0]
            if fingers:
                if s['name'] not in ('receiver_open','receiver_close','donor_open','place_open'):raise ValueError('Unknown gripper operation')
                if s['name'] in ('receiver_open','receiver_close','donor_open') and side==holder:raise ValueError('Holder cannot be opened/closed as receiver/donor')
                if s['name']=='place_open' and side!=holder:raise ValueError('Only holder may place')
            elif s['name'] in ('receiver_open','receiver_close','donor_open','place_open'):raise ValueError('Gripper operation has arm joints')
            if s['name']=='receiver_close':last_close=side
            if s['name']=='place_open':last_open=side
            if s['name']=='place_retreat' and holder is None:retreated=True
        elif s['kind']=='ownership':
            if s['name']=='transfer':
                if s['holder']==holder or s['holder']!=last_close:raise ValueError('Transfer without receiver close')
                holder=s['holder'];last_close=None
            elif s['name']=='release':
                if s['holder'] is not None or last_open!=holder:raise ValueError('Release without holder opening')
                holder=None;released=True
            else:raise ValueError('Unexpected ownership change')
        else:raise ValueError('Unknown route stage')
    if not released or holder is not None or not retreated or not data['stages'][-1]['name'].endswith('_home'):
        raise ValueError('Route must include release, retreat and home')
    return data


def execute_stages(route,ops):
    holder=route['initial_holder'];receiver_closed=None;transferred_from=None;release_checked=False
    for index,stage in enumerate(route['stages']):
        ops.check(stage);name=stage['name'];side=stage.get('side')
        if stage['kind']=='ownership':
            if name=='transfer':
                receiver=stage['holder']
                if receiver_closed!=receiver or receiver==holder:raise RuntimeError('Fresh receiver contact required for transfer')
                ops.transfer(stage,route['stages'][index+1:])
                transferred_from=holder;holder=receiver;receiver_closed=None
            elif name=='release':
                if not release_checked or stage['holder'] is not None:raise RuntimeError('Unchecked release')
                ops.release(stage);holder=None
            else:raise RuntimeError('Unexpected ownership stage')
        elif name=='receiver_close':
            if side==holder or not ops.close(stage):raise RuntimeError('Receiver contact not confirmed; donor remains closed')
            receiver_closed=side
        elif name=='donor_open':
            if side!=transferred_from or side==holder:raise RuntimeError('Donor opening before confirmed transfer')
            ops.open(stage);transferred_from=None
        elif name=='place_open':
            if side!=holder:raise RuntimeError('Only current holder may release')
            ops.check_release(stage);ops.open(stage);release_checked=True
        elif name=='receiver_open':
            if side==holder:raise RuntimeError('Cannot open current holder as receiver')
            ops.open(stage)
        else:ops.move(stage)
    if holder is not None:raise RuntimeError('Route ended before placement')


def check_contacts(initial,current):
    known={('left_link2','left_link5'),('right_link2','right_link5')}
    if any(pair not in known or not np.isfinite(d) or not 0<=d<=HOME_CONTACT_TOLERANCE_M for pair,d in initial.items()):
        raise RuntimeError('Initial collision exceeds bounded home-contact policy')
    if any(pair not in initial or not np.isfinite(d) or d<0 or d>initial[pair]+1e-9 for pair,d in current.items()):
        raise RuntimeError('New or deepening collision in whole route')


def check_recovery(previous,current,limits):
    for name,(lo,hi) in limits.items():
        a,b=previous[name],current[name]
        valid=(b>=a-1e-9 and b<=hi) if a<lo else ((b<=a+1e-9 and b>=lo) if a>hi else lo<=b<=hi)
        if not np.isfinite([a,b]).all() or not valid:raise RuntimeError('Recovery joint moves farther outside official bounds: '+name)
