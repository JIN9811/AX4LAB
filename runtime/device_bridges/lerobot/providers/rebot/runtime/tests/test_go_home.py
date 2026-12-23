"""Home-button contract. MoveIt transport is substituted; no hardware access."""
import threading
from types import SimpleNamespace as NS
import pytest
import home_motion
from grasp_search import Search


def home_node(monkeypatch, fail_side=None, settle_error=0.):
    q={f'{side}_joint{i}': .2 for side in ('left','right') for i in range(1,7)}
    q.update(left_gripper_joint1=.04,right_gripper_joint1=.025)
    sent=[];cad=object()
    def execute(node,plan_request,unchanged,side):
        sent.append(plan_request)
        if side==fail_side:raise RuntimeError('Plan rejected')
        for c in plan_request.goal_constraints[0].joint_constraints:
            q[c.joint_name]=c.position+settle_error
    monkeypatch.setattr(home_motion,'execute',execute)
    n=NS(side='right',other='left',held_cad=cad,stop_event=threading.Event(),moving=False,recovery_required=False,phase='IDLE',detail='',
         state=lambda ready=False:({},q.copy()),settle=lambda unchanged:None,
         log=lambda *a,**kw:None,publish=lambda:None)
    n.return_scan_home=lambda **kw:Search.return_scan_home(n,**kw)
    return n,q,sent,cad


def test_left_home_preserves_right_arm_grippers_selection_and_held_object(monkeypatch):
    n,q,sent,cad=home_node(monkeypatch)
    Search.go_home(n,'home_left')
    assert [q[f'left_joint{i}'] for i in range(1,7)]==[0.]*6
    assert [q[f'right_joint{i}'] for i in range(1,7)]==[.2]*6
    assert (q['left_gripper_joint1'],q['right_gripper_joint1'])==(.04,.025)
    assert n.side=='right' and n.other=='left' and n.held_cad is cad
    assert [x.group_name for x in sent]==['left_arm']
    assert n.phase=='HOME_DONE'


def test_both_home_uses_sequential_checked_arm_goals_without_gripper_targets(monkeypatch):
    n,q,sent,_=home_node(monkeypatch)
    Search.go_home(n,'home_both')
    assert [x.group_name for x in sent]==['left_arm','right_arm']
    for request in sent:
        assert request.pipeline_id=='ompl'
        assert len(request.goal_constraints[0].joint_constraints)==6
        assert all('gripper' not in c.joint_name for c in request.goal_constraints[0].joint_constraints)
    assert all(q[f'{s}_joint{i}']==0 for s in ('left','right') for i in range(1,7))


def test_failed_first_arm_does_not_command_second_arm(monkeypatch):
    n,q,sent,_=home_node(monkeypatch,fail_side='left')
    with pytest.raises(RuntimeError,match='Plan rejected'):Search.go_home(n,'home_both')
    assert [x.group_name for x in sent]==['left_arm']
    assert all(q[f'right_joint{i}']==.2 for i in range(1,7))


def test_successful_action_with_large_measured_error_is_not_reported_home(monkeypatch):
    n,q,sent,_=home_node(monkeypatch,settle_error=.1)
    with pytest.raises(RuntimeError,match='home.*3'):Search.go_home(n,'home_both')
    assert len(sent)==1


def test_unknown_home_selection_never_moves(monkeypatch):
    n,_,sent,_=home_node(monkeypatch)
    with pytest.raises(ValueError):Search.go_home(n,'home_all')
    assert not sent


def test_busy_home_request_does_not_preempt_current_job():
    n=NS(lock=threading.RLock(),busy=True)
    ok,_=Search.command(n,'home_both')
    assert not ok


def test_home_operation_is_dispatched_by_worker(monkeypatch,tmp_path):
    from rebot_vr_mock.grasp_search import Region
    n,q,sent,_=home_node(monkeypatch)
    n.a=NS(output=tmp_path,grasp_backend='graspnet')
    n.region=Region();n.go_home=lambda op:Search.go_home(n,op)
    n.get_logger=lambda:NS(error=lambda msg:None)
    Search.run(n,'home_right')
    assert [x.group_name for x in sent]==['right_arm']
    assert n.phase=='HOME_DONE' and not n.busy


def test_home_emits_completion_only_for_arms_confirmed_home(monkeypatch):
    n,_,_,_=home_node(monkeypatch,fail_side='right')
    published=[]
    n.publish=lambda:published.append(dict(getattr(n,'home_completion',{})))
    with pytest.raises(RuntimeError,match='Plan rejected'):Search.go_home(n,'home_both')
    completed=[s for s in published if s]
    assert completed and completed[-1]['sides']==['left']
    assert 0<completed[-1]['started_at']<=completed[-1]['completed_at']


def test_failed_measurement_does_not_emit_home_goal_completion(monkeypatch):
    n,_,_,_=home_node(monkeypatch,settle_error=.1)
    with pytest.raises(RuntimeError):Search.go_home(n,'home_left')
    assert not getattr(n,'home_completion',None)



def test_both_home_skips_already_home_left_and_checks_right(monkeypatch):
    node, q, sent, _ = home_node(monkeypatch, fail_side='left')
    q.update({f'left_joint{i}': .01 for i in range(1,7)})
    Search.go_home(node, 'home_both')
    assert [request.group_name for request in sent] == ['right_arm']
    assert node.home_completion['sides'] == ['left','right']
    assert all(q[f'left_joint{i}'] == .01 for i in range(1,7))


def test_recovery_payload_query_runs_in_worker_before_home(monkeypatch,tmp_path):
    from rebot_vr_mock.grasp_search import Region
    n,q,sent,_=home_node(monkeypatch)
    n.a=NS(output=tmp_path,grasp_backend='graspnet');n.region=Region()
    n.recovery_required=True;calls=[]
    n.assert_scan_empty=lambda:calls.append('query')
    n.go_home=lambda op:calls.append('home')
    n.get_logger=lambda:NS(error=lambda msg:None)
    Search.run(n,'home_right')
    assert calls == ['query','home']
