import pytest
from rebot_vr_mock.object_localization import validate_request, run_localization

class Backend:
    def __init__(self): self.events=[]; self.fail=set(); self.motion_error=False
    def check(self): self.events.append('check')
    def candidates(self):
        # Ordered by the backend's cheap proximity check; either arm can lead.
        return [{'side':s,'view':v} for v in range(3) for s in ('right','left')]
    def plan(self,c):
        key=(c['side'],c['view']);self.events.append(('plan',key))
        return None if key in self.fail else {'cost': 5 if c['side']=='right' else 1,'candidate':c}
    def execute(self,p):
        self.events.append(('move',(p['candidate']['side'],p['candidate']['view'])))
        if self.motion_error: raise RuntimeError('controller fault')
    def observe(self,c):
        key=(c['side'],c['view']);self.events.append(('capture',key))
        return None if key==('right',0) else {'pose':1}
    def commit(self,observations): self.events.append('commit'); return {'updated':True}
    def event(self,*args,**kwargs): pass

def test_validate_rejects_unknown_object_and_options():
    assert validate_request({'task':'update_object_pose','object_id':'scale_01'})['mode']=='execute'
    for request in [{'task':'update_object_pose','object_id':'printer_01'}, {'task':'shell','object_id':'scale_01'}, {'task':'update_object_pose','object_id':'scale_01','torque':0}, {'task':'update_object_pose','object_id':'scale_01','views':True}]:
        with pytest.raises(ValueError): validate_request(request)

def test_right_first_then_perception_fallback_and_no_fixed_left_priority():
    b=Backend(); result=run_localization(b,validate_request({'task':'update_object_pose','object_id':'scale_01'}))
    assert result['updated']
    moves=[e for e in b.events if isinstance(e,tuple) and e[0]=='move']
    assert moves[0][1]==('right',0) and moves[1][1]==('left',0)
    assert b.events[-1]=='commit'

def test_execution_failure_never_handoffs():
    b=Backend();b.motion_error=True
    with pytest.raises(RuntimeError,match='controller fault'): run_localization(b,validate_request({'task':'update_object_pose','object_id':'scale_01'}))
    assert len([e for e in b.events if isinstance(e,tuple) and e[0]=='move'])==1
    assert 'commit' not in b.events

def test_plan_only_no_capture_motion_or_commit():
    b=Backend();r=run_localization(b,validate_request({'task':'update_object_pose','object_id':'scale_01','mode':'plan_only'}))
    assert r['status']=='planned' and r['candidates'][0]['candidate']=={'side':'right','view':0}
    assert not any(isinstance(e,tuple) and e[0] in ('move','capture') for e in b.events)
    assert 'commit' not in b.events

def test_unreachable_arm_falls_back_other_arm():
    b=Backend();b.fail={('right',0),('right',1)}
    run_localization(b,validate_request({'task':'update_object_pose','object_id':'scale_01'}))
    assert ('move',('left',0)) in b.events


def test_execute_first_feasible_without_planning_every_other_candidate():
    b=Backend()
    run_localization(b,validate_request({'task':'update_object_pose','object_id':'scale_01','views':1}))
    first_move=b.events.index(('move',('right',0)))
    assert [e for e in b.events[:first_move] if isinstance(e,tuple)]==[('plan',('right',0))]


def test_completed_view_and_rejected_candidates_are_not_replanned():
    b=Backend();b.fail={('right',0)}
    run_localization(b,validate_request({'task':'update_object_pose','object_id':'scale_01','views':2}))
    plans=[e[1] for e in b.events if isinstance(e,tuple) and e[0]=='plan']
    assert plans==[('right',0),('left',0),('right',1)]
    moves=[e[1] for e in b.events if isinstance(e,tuple) and e[0]=='move']
    assert moves==[('left',0),('right',1)]


def test_preview_stops_at_first_feasible_arm_for_each_view():
    b=Backend()
    run_localization(b,validate_request({'task':'update_object_pose','object_id':'scale_01','mode':'plan_only'}))
    assert [e[1] for e in b.events if isinstance(e,tuple) and e[0]=='plan']==[('right',0),('right',1),('right',2)]
