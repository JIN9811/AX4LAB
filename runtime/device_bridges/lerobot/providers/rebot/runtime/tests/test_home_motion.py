import copy,time,threading,math
from types import SimpleNamespace as NS
import pytest
from moveit_msgs.msg import PlanningScene,AllowedCollisionMatrix,AllowedCollisionEntry,Constraints,JointConstraint
import home_motion as h

def fixture(monkeypatch,outcomes):
    names=['right_link2','right_link5','left_link2','left_link5','payload']
    scene=PlanningScene(allowed_collision_matrix=AllowedCollisionMatrix(entry_names=names,
        entry_values=[AllowedCollisionEntry(enabled=[True]*5) for _ in names]))
    q={f'{s}_joint{i}':0. for s in ('left','right') for i in range(1,7)}
    held=dict(q);held['right_joint4']=-.006
    n=NS(stop_event=threading.Event(),pick_held=(time.monotonic(),held),moving=False,
        state=lambda ready=False:({},q.copy()),route_scene=lambda:scene,log=lambda *a,**k:None,
        settle=lambda unchanged:None)
    goals=[];sent=[];results=iter(outcomes)
    def plan(node,goal):
        goals.append(copy.deepcopy(goal));result=next(results)
        if isinstance(result,Exception):raise result
        return result
    monkeypatch.setattr(h.motion,'plan_trajectory',plan)
    monkeypatch.setattr(h.motion,'execute_trajectory',lambda node,path,other:sent.append(path))
    r=h.joint_request('right',{f'right_joint{i}':0. for i in range(1,7)})
    return n,r,goals,sent,scene

def test_normal_home_needs_one_plan_and_one_execution(monkeypatch):
    n,r,g,s,_=fixture(monkeypatch,['home']);h.execute(n,r,{},'right');assert s==['home'] and len(g)==1

def test_deep_retained_overlap_separates_then_plans_with_real_collision_checks(monkeypatch):
    names=[f'right_joint{i}' for i in range(1,7)]
    separate=NS(joint_trajectory=NS(joint_names=names,points=[NS(positions=[0.,0.,0.,-.006,0.,0.]),NS(positions=[0.]*6)]))
    n,r,g,s,scene=fixture(monkeypatch,[h.motion.InvalidMotionPlan('overlap'),h.motion.PlanningFailure('colliding start'),separate,'home'])
    h.execute(n,r,{},'right')
    assert s==[separate,'home']
    target={j.joint_name:j.position for j in g[2].request.goal_constraints[0].joint_constraints}
    assert target=={f'right_joint{i}':0. for i in range(1,7)}
    assert all('left' not in j and 'gripper' not in j for j in target)
    acm=g[-1].planning_options.planning_scene_diff.allowed_collision_matrix
    assert not acm.entry_values[0].enabled[1] and not acm.entry_values[1].enabled[0]
    assert acm.entry_values[2].enabled[3] and acm.entry_values[0].enabled[4]
    assert all(all(row.enabled) for row in scene.allowed_collision_matrix.entry_values)

@pytest.mark.parametrize('kind',['stale','large','fault','stop'])
def test_invalid_recovery_input_never_executes(monkeypatch,kind):
    n,r,g,s,_=fixture(monkeypatch,[h.motion.InvalidMotionPlan('overlap'),h.motion.PlanningFailure('start')])
    if kind=='stale':n.pick_held=(time.monotonic()-1,n.pick_held[1])
    if kind=='large':n.pick_held[1]['right_joint4']=-math.radians(2)
    if kind=='fault':n.state=lambda ready=False:(_ for _ in ()).throw(RuntimeError('fault'))
    if kind=='stop':n.stop_event.set()
    with pytest.raises(RuntimeError):h.execute(n,r,{},'right')
    assert not s

def test_execution_failure_is_not_retried(monkeypatch):
    n,r,g,s,_=fixture(monkeypatch,['home'])
    monkeypatch.setattr(h.motion,'execute_trajectory',lambda *a:(_ for _ in ()).throw(RuntimeError('execution failed')))
    with pytest.raises(RuntimeError,match='execution failed'):h.execute(n,r,{},'right')
    assert len(g)==1

def test_unrelated_planning_failure_does_not_start_escape(monkeypatch):
    n,r,g,s,_=fixture(monkeypatch,[RuntimeError('server unavailable')])
    with pytest.raises(RuntimeError):h.execute(n,r,{},'right')
    assert len(g)==1 and not s

def test_small_endpoint_with_large_ompl_detour_is_rejected():
    target={'right_joint4':0.};held={'right_joint4':-.006}
    path=NS(joint_trajectory=NS(joint_names=list(target),points=[NS(positions=[-.006]),NS(positions=[.1]),NS(positions=[0.])]))
    assert not h.bounded_separation(path,held,target)

def test_other_arm_changed_while_planning_never_sends_execution(monkeypatch):
    n,r,g,s,_=fixture(monkeypatch,['home'])
    def plan(node,goal):
        n.state=lambda ready=False:({}, {'left_joint1':.03})
        return 'home'
    monkeypatch.setattr(h.motion,'plan_trajectory',plan)
    with pytest.raises(RuntimeError,match='Other arm moved'):h.execute(n,r,{'left_joint1':0.},'right')
    assert not s


@pytest.mark.parametrize('status,code',[(5,99999),(6,-7)])
def test_returned_cancellation_is_not_a_retriable_plan_failure(status,code):
    from concurrent.futures import Future
    def done(value):
        f=Future();f.set_result(value);return f
    result=NS(status=status,result=NS(error_code=NS(val=code)))
    handle=NS(accepted=True,get_result_async=lambda:done(result))
    n=NS(stop_event=threading.Event(),move=NS(wait_for_server=lambda **kw:True,send_goal_async=lambda goal:done(handle)),
         await_future=lambda f,*a:f.result())
    goal=h.motion.move_goal(h.joint_request('right',{'right_joint1':0.}),plan_only=True)
    with pytest.raises(RuntimeError,match='canceled') as error:h.motion.plan_trajectory(n,goal)
    assert not isinstance(error.value,h.motion.PlanningFailure)



def test_home_uses_only_checked_fixed_fixture_contacts(monkeypatch):
    from xml.etree import ElementTree as ET
    from moveit_msgs.msg import CollisionObject
    node,_,_,_,source = fixture(monkeypatch, [])
    node.model = ET.fromstring("""
        <robot><joint type="fixed"><parent link="world"/><child link="table_top"/></joint>
        <joint type="prismatic"><parent link="table_top"/><child link="table_underframe"/></joint></robot>
    """)
    for name in ('ax4lab_desk_fixed','ax4lab_foamboard_fixed','grasp_search_specimen'):
        obj = CollisionObject(id=name);obj.header.frame_id = 'world'
        source.world.collision_objects.append(obj)
    matrix = h.home_scene(node).allowed_collision_matrix
    top = matrix.entry_names.index('table_top')
    for name in ('ax4lab_desk_fixed','ax4lab_foamboard_fixed'):
        assert matrix.entry_values[top].enabled[matrix.entry_names.index(name)]
    assert 'table_underframe' not in matrix.entry_names
    assert 'grasp_search_specimen' not in matrix.entry_names
    assert 'table_top' not in source.allowed_collision_matrix.entry_names
    source.allowed_collision_matrix = matrix
    assert h.home_scene(node) is None
