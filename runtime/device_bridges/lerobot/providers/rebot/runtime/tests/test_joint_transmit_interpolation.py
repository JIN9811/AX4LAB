"""Only arithmetic here: no ROS, transport, or robot connection."""
import pytest


@pytest.mark.parametrize('mode,want',[
    ('linear', (1., -1., 3.)), ('quadratic', (.25, -.25, 3.)),
])
def test_each_joint_uses_the_same_fraction_without_axis_conversion(mode,want):
    from rebot_vr_mock.joint_interpolation import JointInterpolator
    ramp=JointInterpolator(mode, .04)
    ramp.retarget((0.,0.,3.), (4.,-4.,3.), 0.)
    assert ramp.sample(.01)==pytest.approx(want)
    assert ramp.sample(.04)==(4.,-4.,3.)
    assert ramp.sample(1.)==(4.,-4.,3.)


@pytest.mark.parametrize('mode',['linear','quadratic'])
def test_retarget_starts_at_last_sent_angle_not_an_unissued_prediction(mode):
    from rebot_vr_mock.joint_interpolation import JointInterpolator
    ramp=JointInterpolator(mode, .04)
    ramp.retarget((0.,), (4.,), 0.)
    sent=ramp.sample(.01)
    # No write occurred at 20ms. A replacement must start at the 10ms command.
    ramp.retarget(sent, (-2.,), .02)
    assert ramp.sample(.02)==sent
    assert -2.<=ramp.sample(.03)[0]<=sent[0]
    assert ramp.sample(.06)==pytest.approx((-2.,))
    ramp.clear()
    ramp.retarget((.3,),(.7,),1.)
    assert ramp.sample(1.)==(.3,)


@pytest.mark.parametrize('mode,duration',[
    ('cubic',.03), ('linear',0.), ('quadratic',float('nan')), ('none',float('inf')),
])
def test_invalid_configuration_is_rejected(mode,duration):
    from rebot_vr_mock.joint_interpolation import InterpolationConfig
    with pytest.raises(ValueError):InterpolationConfig(mode,duration)


def test_invalid_vector_does_not_replace_a_valid_segment():
    from rebot_vr_mock.joint_interpolation import JointInterpolator
    ramp=JointInterpolator('linear',.04);ramp.retarget((0.,),(1.,),0.)
    for start,goal in [((0.,),(float('nan'),)), ((0.,),(1.,2.)), ((),())]:
        with pytest.raises(ValueError):ramp.retarget(start,goal,.01)
    assert ramp.sample(.04)==(1.,)


@pytest.mark.parametrize('mode',['linear','quadratic'])
@pytest.mark.parametrize('intervals',[[.01]*100,[1/30]*30,[.017,.046,.009,.035]*10])
def test_continuously_replaced_goals_make_progress(mode,intervals):
    from rebot_vr_mock.joint_interpolation import JointInterpolator
    ramp=JointInterpolator(mode,1/30)
    sent=(0.,0.);now=0.
    sent=ramp.advance(sent,(0.,0.),now)
    for dt in intervals:
        now+=dt
        previous=sent
        sent=ramp.advance(sent,(now,-now),now)
        assert previous[0]<=sent[0]<=now
        assert sent[1]==pytest.approx(-sent[0])
    assert sent[0]>now-.15


@pytest.mark.parametrize('mode',['linear','quadratic'])
def test_replacement_sends_old_progress_then_starts_new_segment(mode):
    from rebot_vr_mock.joint_interpolation import JointInterpolator
    ramp=JointInterpolator(mode,.04)
    assert ramp.advance((0.,),(4.,),0.)==(0.,)
    expected=ramp.sample(.02)
    sent=ramp.advance((0.,),(-2.,),.02)
    assert sent==expected
    assert ramp.sample(.02)==sent
    assert ramp.advance(sent,(-2.,),.06)==pytest.approx((-2.,))
    ramp.clear()
    assert ramp.advance((.3,),(.7,),1.)==(.3,)


def test_none_mode_sends_replacement_immediately():
    from rebot_vr_mock.joint_interpolation import JointInterpolator
    ramp=JointInterpolator('none',.04)
    assert ramp.advance((0.,),(4.,),0.)==(4.,)
    assert ramp.advance((4.,),(-2.,),.01)==(-2.,)
