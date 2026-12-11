"""Regression for an unintended home move inserted before a real pick."""
from types import SimpleNamespace as NS
import numpy as np
import pytest
from grasp_pick import PickMixin
from rebot_vr_mock.grasp_search import Region


def test_foundationpose_pick_does_not_return_home_between_capture_and_grasp():
    events=[]
    class Captured(Exception):pass
    def capture(index,**options):
        events.append('capture')
        if options.get('return_home'):events.append('home')
        raise Captured()
    n=NS(side='right',a=NS(grasp_backend='yolo_foundationpose'),region=Region(),tcp_camera=np.eye(4),
         state=lambda ready:({},dict(left_joint1=0.)),pick_check=lambda:({},{}),
         preview_one=lambda t:NS(error_code=NS(val=1),trajectory=NS(joint_trajectory=NS(points=[1]))),
         execute=lambda *a:events.append('observe'),settle=lambda *a:None,capture=capture,
         return_scan_home=lambda:events.append('recovery_home'),log=lambda *a,**k:None,
         capture_three_views=lambda:capture(0),assert_scan_empty=lambda:None)
    n._single_pick=lambda **k:PickMixin._single_pick(n,**k)
    with pytest.raises(Captured):PickMixin.single_pick(n)
    assert events==['observe','capture','recovery_home']


@pytest.mark.parametrize('place',[False,True])
def test_home_follows_lift_and_optional_placement(place):
    events=[]
    def pick(**options):
        events.extend(['capture','approach','close','lift'])
        if options['place']:events.append('place')
    n=NS(_single_pick=pick,return_scan_home=lambda:events.append('home'),log=lambda *a,**k:None)
    PickMixin.single_pick(n,place=place)
    assert events==['capture','approach','close','lift']+(['place'] if place else [])+['home']


@pytest.mark.parametrize('failed_step',['capture','prepare','approach','close','lift'])
def test_pick_failure_returns_home_without_continuing(failed_step):
    events=[]
    def pick(**options):
        for step in ['capture','prepare','approach','close','lift']:
            events.append(step)
            if step==failed_step:raise RuntimeError('original '+step+' failure')
    n=NS(_single_pick=pick,return_scan_home=lambda:events.append('home'),log=lambda *a,**k:None)
    with pytest.raises(RuntimeError,match='original '+failed_step):PickMixin.single_pick(n)
    assert events[-2:]==[failed_step,'home']


def test_failed_home_reports_original_error_and_does_not_retry():
    events=[]
    def pick(**k):raise RuntimeError('capture failed')
    def home():events.append('home');raise RuntimeError('owner fault')
    n=NS(_single_pick=pick,return_scan_home=home,log=lambda *a,**k:None)
    with pytest.raises(RuntimeError,match='capture failed.*owner fault'):PickMixin.single_pick(n)
    assert events==['home']


@pytest.mark.parametrize('backend',['yolo_foundationpose','yolo_obb','graspnet'])
def test_failed_plan_only_capture_cannot_move_or_return_home(backend):
    from unittest.mock import Mock
    n=Mock(side='right', a=NS(grasp_backend=backend),region=Region(),tcp_camera=np.eye(4))
    n.state.return_value=({}, {'left_joint1':0.})
    n.preview_one.return_value=NS(error_code=NS(val=1),trajectory=NS(joint_trajectory=NS(points=[1])))
    n.assert_scan_empty=Mock()
    n.capture.side_effect=RuntimeError('no observation')
    n.capture_three_views.side_effect=RuntimeError('three views need physical motion')
    n._single_pick=lambda **kwargs:PickMixin._single_pick(n,**kwargs)
    with pytest.raises(RuntimeError,match='no observation'):
        PickMixin.single_pick(n,plan_only=True)
    n.execute.assert_not_called()
    n.return_scan_home.assert_not_called()
    n.pick_gripper.assert_not_called()


@pytest.mark.parametrize('backend', ['graspnet', 'yolo_obb', 'yolo_foundationpose'])
def test_named_pick_plan_captures_once_and_plans_approach_and_lift(backend):
    from unittest.mock import Mock

    region = Region(.65, 0., 0., .13, surface='scale_pan', circle=True, z=.28)
    target = np.eye(4)
    target[:3, 3] = [region.x, region.y, .30]
    pre = target.copy()
    pre[2, 3] += .08
    measured = {'right_gripper_joint1': .025, 'right_gripper_joint2': .025}
    n = Mock(side='right', a=NS(grasp_backend=backend), region=region, tcp_camera=np.eye(4))
    n._single_pick = lambda **options: PickMixin._single_pick(n, **options)
    n.assert_scan_empty = Mock()
    n.state.return_value = n.pick_check.return_value = ({}, measured)
    n.capture.side_effect = lambda index: setattr(n, 'candidates', [([.9, .03, 0., .03], target, pre, measured)])
    n.preview_one.return_value.error_code.val = 1
    n.preview_one.return_value.trajectory.joint_trajectory.points = [1]

    PickMixin.single_pick(n, plan_only=True)

    assert n.phase == 'PICK_PLANNED'
    n.capture.assert_called_once_with(0)
    n.preview_one.assert_called_once_with(pre)
    approach, lift = [call.args[1][:3, 3] for call in n.pick_cartesian.call_args_list]
    np.testing.assert_allclose(approach, [.65, 0., .30])
    np.testing.assert_allclose(lift, [.65, 0., .35])
    n.capture_three_views.assert_not_called()
    n.pick_run_trajectory.assert_not_called()
    n.execute.assert_not_called()
    n.pick_gripper.assert_not_called()
    n.return_scan_home.assert_not_called()
