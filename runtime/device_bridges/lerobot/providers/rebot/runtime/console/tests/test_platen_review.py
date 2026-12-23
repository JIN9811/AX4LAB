"""An observation return is not a completed removal and cannot hide a pick command."""
from copy import deepcopy
import pytest
from rebot_tasks.execution_recovery import home_supported, execution_recovery
from rebot_tasks.platen_review import _trace


@pytest.mark.parametrize('side',['left','right'])
@pytest.mark.parametrize('kind',['rim','contact'])
def test_return_trace_is_a_closed_sequence(side,kind):
    reason = 'No dominant tabletop within registration limits' if kind=='rim' else 'Multiple bodies have GraspNet contacts'
    detail = f'UTM platen pickup unavailable: {side}: {reason}'
    rows = [dict(event='START',operation='mtc_transfer_run',region=dict(surface='utm_platen'))]
    rows.extend(dict(event=k) for k in ['PICK_PLANNER_PRELOAD_START','PICK_PLANNER_PRELOAD'])
    if kind=='contact':rows.extend([dict(event='DETECTION'),dict(event='FUSION')])
    rows.extend([dict(event='MTC_PRINTER_ARM_REJECTED',side=side,reason=reason,printer='utm_platen'),
                 dict(event='PICK_EXECUTION',status=4,code=1,moveit_code=1),
                 dict(event='ERROR',message=detail),dict(event='FINISH',phase='FAILED',detail=detail)])
    for i,row in enumerate(rows):row.update(timestamp=i)
    assert _trace(rows,side,reason,0,10)
    assert not _trace(rows,side,reason,1,10)
    assert not _trace(rows[:-2]+rows[-3:],side,reason,0,10)
    assert not _trace(rows[:-3]+[dict(rows[-3],code=0)]+rows[-2:],side,reason,0,10)
    assert not _trace(rows,side,'MTC planning failed',0,10)


def home():
    arms=('left','right')
    return dict(controller_running=True,enabled=True,planning_support=True,input_source='direct',timestamp=9.9,
        tracking=dict.fromkeys(arms,False),gravity_compensation=True,gravity_ready=True,
        released_sides=[],fault='',side_errors={},feedback_errors={},isolated_motors={k:[] for k in arms},
        recovery=dict(busy=False),local_trajectory=False,teaching_rearm=False,hold_requested=False,
        teaching={s:dict(phase='HOLD') for s in arms},raw={s:[.004]*6+[7.] for s in arms},
        commanded_velocity={s:[0.]*6 for s in arms},last_submitted_arm_rad={s:[0.]*6 for s in arms})


@pytest.mark.parametrize('held',[False,True])
def test_home_is_powered_support_in_either_standby_mode(held):
    owner=dict(home(),hold_requested=held)
    assert home_supported(owner)
    def status():
        return execution_recovery(dict(owner,home_supported=home_supported(owner)),9.9,
            dict(connected=True,ready=not held,mode='planning'),now=10.,wall_time=10.,services_ready=True)
    observed=status()
    assert observed['home_hold'] and observed['state']==('hold' if held else 'ready')
    assert observed['recoverable'] is held
    owner['timestamp']=6.
    assert not status().get('home_hold') and status()['state']=='stale'


@pytest.mark.parametrize('key,value',[('enabled',False),('planning_support',False),('fault','timeout'),
    ('side_errors',{'right':'delayed'}),('gravity_ready',False),('released_sides',['right']),
    ('isolated_motors',{'left':[1],'right':[]}),('local_trajectory',True),('recovery',{'busy':True}),
    ('teaching_rearm',True),('tracking',{'left':True,'right':False})])
def test_home_never_substitutes_for_torque_or_health(key,value):
    owner=home()
    assert not home_supported({**owner,key:value})
    other=deepcopy(owner)
    del other[key]
    assert not home_supported(other)


@pytest.mark.parametrize('side',['left','right'])
def test_both_measurements_and_supported_targets_are_required(side):
    for key in ['raw','last_submitted_arm_rad','commanded_velocity']:
        for value in [.1,float('nan'),True,'0']:
            owner=home()
            owner[key][side][0]=value
            assert not home_supported(owner)
    owner=home();owner['teaching'][side]['phase']='TEACH'
    assert not home_supported(owner)
