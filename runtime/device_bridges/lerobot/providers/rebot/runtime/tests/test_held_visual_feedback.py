import importlib.util
from types import SimpleNamespace as N
import numpy as np
import pytest


def feedback():
    assert importlib.util.find_spec('held_visual_feedback') is not None, 'Missing closed-loop handover observation'
    from held_visual_feedback import HeldVisualFeedback
    return HeldVisualFeedback


def rig():
    calls=[]
    class Motion:
        def move(self,stage):calls.append('move')
    class Ops(feedback(),Motion):pass
    o=Ops();o.holder='right';o.route={'stages':[]}
    o.n=N(log=lambda *a,**k:None)
    o.observe_center=lambda side:(calls.append('observe:'+side) or (np.eye(4),np.array([.01,0,0]),{}))
    o.apply_observed_center=lambda stage,world,meta:calls.append('update')
    return o,calls


def test_receiver_observes_and_updates_before_approach():
    o,calls=rig();o.move({'name':'receiver_approach','side':'left'})
    assert calls==['observe:left','update','move']


def test_normal_home_does_not_observe_or_change_geometry():
    o,calls=rig();o.move({'name':'right_home','side':'right'})
    assert calls==['move']


def test_bad_observation_cannot_execute_approach():
    o,calls=rig()
    def fail(side):raise RuntimeError('no held specimen')
    o.observe_center=fail
    with pytest.raises(RuntimeError):o.move({'name':'receiver_approach','side':'left'})
    assert not calls


def test_close_verification_requires_convergence_before_returning():
    o,calls=rig();approach={'name':'receiver_approach','side':'left'};close={'name':'receiver_close','side':'left'}
    o.route['stages']=[approach,close]
    errors=iter([.006,.001])
    o.observe_center=lambda side:(np.eye(4),np.array([next(errors),0,0]),{})
    o.verify_visual(close)
    assert calls==['update','move']


def test_nonconvergent_observation_never_allows_close():
    o,calls=rig();approach={'name':'receiver_approach','side':'left'};close={'name':'receiver_close','side':'left'}
    o.route['stages']=[approach,close]
    with pytest.raises(RuntimeError,match='Visual alignment'):o.verify_visual(close)
    assert calls.count('move')==2
