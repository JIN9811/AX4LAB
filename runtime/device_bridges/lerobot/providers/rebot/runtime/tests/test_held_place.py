import numpy as np
import pytest
from moveit_msgs.msg import RobotState,AttachedCollisionObject,CollisionObject
from shape_msgs.msg import SolidPrimitive
from scan_motion import pose
from held_place import attachment_geometry


def held_state(side='right'):
    obj=CollisionObject(id='grasp_search_specimen');obj.header.frame_id=side+'_tcp'
    obj.pose=pose(np.eye(4));obj.primitives=[SolidPrimitive(type=SolidPrimitive.BOX,dimensions=[.03]*3)]
    t=np.eye(4);t[:3,3]=[.01,.02,.03];obj.primitive_poses=[pose(t)]
    return RobotState(attached_collision_objects=[AttachedCollisionObject(link_name=side+'_tcp',object=obj)])


def test_current_attachment_not_old_grasp_target_defines_relative_box():
    state=held_state();attached,relative,dims=attachment_geometry(state,'right')
    np.testing.assert_allclose(relative[:3,3],[.01,.02,.03]);np.testing.assert_allclose(dims,[.03]*3)
    assert attached.object.id=='grasp_search_specimen'


@pytest.mark.parametrize('kind',['missing','other_arm','wrong_frame','multiple','wrong_shape'])
def test_invalid_attachment_is_rejected_before_motion_or_open(kind):
    s=held_state()
    if kind=='missing':s.attached_collision_objects=[]
    elif kind=='other_arm':s=held_state('left')
    elif kind=='wrong_frame':s.attached_collision_objects[0].object.header.frame_id='world'
    elif kind=='multiple':s.attached_collision_objects.append(s.attached_collision_objects[0])
    else:s.attached_collision_objects[0].object.primitives[0].type=SolidPrimitive.SPHERE
    with pytest.raises(RuntimeError):attachment_geometry(s,'right')


def test_released_preview_restores_specimen_gripper_collision_checks():
    from moveit_msgs.msg import PlanningScene,AllowedCollisionEntry
    from held_place import released_collision_checks
    scene=PlanningScene();acm=scene.allowed_collision_matrix
    acm.entry_names=['grasp_search_specimen','right_gripper_end','right_gripper_left','unrelated']
    acm.entry_values=[AllowedCollisionEntry(enabled=[True]*4) for _ in range(4)]
    released_collision_checks(scene)
    assert not acm.entry_values[0].enabled[1] and not acm.entry_values[1].enabled[0]
    assert not acm.entry_values[0].enabled[2]
    assert acm.entry_values[1].enabled[3]


def test_release_failure_does_not_auto_home_or_allow_retry(tmp_path):
    from types import SimpleNamespace as NS
    from held_place import HeldPlace
    events=[]
    def execute(*a):
        n.point_release_pending=True
        raise RuntimeError('scene detach failed')
    n=NS(point_release_pending=False,point_place_context=lambda:{},plan_held_placement=lambda c:{},
         execute_held_placement=execute,return_scan_home=lambda:events.append('home'),log=lambda *a,**k:None)
    with pytest.raises(RuntimeError,match='reconcil'):HeldPlace.place_held_point(n)
    assert events==[] and n.recovery_required
    with pytest.raises(RuntimeError,match='reconcil'):HeldPlace.place_held_point(n)


def test_preview_path_never_executes_or_returns_home():
    from types import SimpleNamespace as NS
    from moveit_msgs.msg import RobotTrajectory
    from held_place import HeldPlace
    published=[]
    n=NS(point_release_pending=False,point_place_context=lambda:{'start':RobotState()},
         plan_held_placement=lambda c:{key:RobotTrajectory() for key in ['carry','descent','touchdown','retreat']},
         paths=NS(publish=lambda msg:published.append(msg)))
    HeldPlace.place_held_point(n,plan_only=True)
    assert n.phase=='PLACE_PLANNED' and len(published)==1


@pytest.mark.parametrize('clearance,signal,geometry_only',[(.004,True,False),(0.,False,False),(0.,True,False),
                                                        (.0005,False,True),(.004,False,True)])
def test_measured_release_gate_precedes_open_and_release_latch(tmp_path,monkeypatch,clearance,signal,geometry_only):
    from contextlib import nullcontext
    from types import SimpleNamespace as NS
    import held_place
    from rebot_vr_mock.point_place import placement_targets
    plan=placement_targets(np.eye(4),np.eye(4),[.03]*3,[.5,0,0])
    plan.update(carry='carry',descent='descent',touchdown='touchdown')
    actual=plan['final'].copy();actual[2,3]=.015+clearance
    monkeypatch.setattr(held_place,'fk',lambda *a:{'right_tcp':actual})
    events=[]
    if geometry_only:
        (tmp_path/'placement-geometry-only').touch()
    monkeypatch.setattr(held_place,'supported_release_scene',lambda scene:scene)
    monkeypatch.setattr(held_place,'verify',lambda *a,**kw:events.append('observe'))
    monkeypatch.setattr(held_place,'open_torque_reader',lambda n:nullcontext(NS(wait_ready=lambda check:check())))
    monkeypatch.setattr(held_place,'confirm_support',lambda *a:events.append('fresh_contact'))
    def touch(node,trajectory,*unused):
        node.pick_run_trajectory(trajectory)
        if not signal:
            raise RuntimeError('Support load not confirmed')
    monkeypatch.setattr(held_place,'touch_support',touch)
    n=NS(side='right',model=None,a=NS(output=tmp_path),held_cad=None,point_release_pending=False,
         moving=False,stop_event=NS(is_set=lambda:False),check_placement_support=lambda *a,**k:None,
         pick_run_trajectory=lambda p,check=None,for_capture=False:events.append(p),pick_cartesian=lambda *a:'held_retreat',
         place_state=lambda:RobotState(),pick_check=lambda:({},{}),log=lambda *a,**k:None,
         check_point_opening=lambda s:events.append('opening_checked'),
         released_scene=lambda *a:__import__('moveit_msgs.msg',fromlist=['PlanningScene']).PlanningScene(),
         point_retreat=lambda *a:'retreat',release_point_scene=lambda *a:events.append('scene'))
    def opened(opening):
        assert opening and n.point_release_pending and (tmp_path/'placement-release-pending.json').exists()
        events.append('open')
    n.pick_gripper=opened
    context={'relative':np.eye(4),'dimensions':np.array([.03]*3),'point':np.array([.5,0,0])}
    if clearance>.0025 or (not signal and not geometry_only):
        error,message=(ValueError,'clearance') if clearance>.0025 else (RuntimeError,'not confirmed')
        with pytest.raises(error,match=message):held_place.HeldPlace.execute_held_placement(n,context,plan)
        assert events==['carry','descent','touchdown','held_retreat']
    else:
        held_place.HeldPlace.execute_held_placement(n,context,plan)
        confirmations=[] if geometry_only else ['fresh_contact']
        assert events==['carry','descent','touchdown','opening_checked',*confirmations,'open','scene','retreat','observe']
    assert not n.point_release_pending and not (tmp_path/'placement-release-pending.json').exists()


def test_support_load_rejects_drag_and_noise_but_accepts_sustained_unloading():
    from placement_contact import SupportLoad
    jac=np.array([.1,.2,.1,.1,.04,.01])
    gravity=np.array([0.,2.,3.,1.,0.,0.])
    noise=np.linspace(-.1,.1,31)[:,None]*jac
    load=SupportLoad(gravity+noise,gravity,jac)
    assert load.assess(gravity+noise-.6*jac,gravity)['supported']
    assert not load.assess(gravity+noise+.6*jac,gravity)['supported']
    assert not load.assess(gravity+noise,gravity)['supported']
    assert not load.assess(gravity+noise-4.5*jac,gravity)['supported']



def test_retreat_query_pins_released_obstacle_to_world_without_old_touch_exemptions():
    from types import SimpleNamespace as NS
    from moveit_msgs.msg import PlanningScene
    from held_place import HeldPlace
    scene=PlanningScene();scene.robot_state=held_state()
    obj=scene.robot_state.attached_collision_objects[0].object
    obj.header.frame_id='world';scene.world.collision_objects=[obj]
    captured=[]
    n=NS(pick_cartesian=lambda state,target:captured.append(state))
    HeldPlace.point_retreat(n,scene,np.eye(4))
    a=captured[0].attached_collision_objects[0]
    assert a.link_name=='world' and a.object.id=='point_place_released_obstacle'
    assert a.touch_links==['world'] and not captured[0].is_diff
    assert scene.robot_state.attached_collision_objects[0].link_name=='right_tcp'


def test_numbered_face_requires_cad_reference_before_live_state_read():
    from types import SimpleNamespace as NS
    from held_place import HeldPlace
    n=NS(place_face=2,specimen_model=None)
    with pytest.raises(RuntimeError,match='FoundationPose'):
        HeldPlace.point_place_context(n,up_face=2)


def test_failed_recapture_model_cannot_authorize_numbered_old_attachment():
    from types import SimpleNamespace as NS
    from held_place import HeldPlace
    n=NS(place_face=2,specimen_model={'box_world':np.eye(4).tolist()},held_cad=None)
    with pytest.raises(RuntimeError,match='FoundationPose'):
        HeldPlace.point_place_context(n,up_face=2)


@pytest.mark.parametrize('changed',[None,'relative','dimensions','reference'])
def test_numbered_face_requires_same_attached_cad_geometry(changed):
    import copy
    from types import SimpleNamespace as NS
    from held_place import HeldPlace
    state=held_state();saved=copy.deepcopy(state.attached_collision_objects[0])
    reference=np.eye(4)
    n=NS(side='right',place_face=4,place_point=[.45,0,0],specimen_world=reference.copy(),
         held_cad={'attachment':saved,'reference':reference},
         state=lambda *a:({'raw':{'right':[0]*6+[1.]}},{}),place_state=lambda:state)
    if changed=='relative':state.attached_collision_objects[0].object.primitive_poses[0].position.x+=.01
    if changed=='dimensions':state.attached_collision_objects[0].object.primitives[0].dimensions[0]+=.01
    if changed=='reference':n.specimen_world[0,3]+=.01
    if changed:
        with pytest.raises(RuntimeError,match='CAD reference'):HeldPlace.point_place_context(n,up_face=4)
    else:
        result=HeldPlace.point_place_context(n,up_face=4)
        assert result['up_face']==4
        np.testing.assert_allclose(result['relative'][:3,3],[.01,.02,.03])


def test_existing_place_ignores_selected_face_and_does_not_require_cad():
    from types import SimpleNamespace as NS
    from held_place import HeldPlace
    n=NS(side='right',place_face=3,place_point=[.45,0,0],specimen_world=np.eye(4),held_cad=None,
         state=lambda *a:({'raw':{'right':[0]*6+[1.]}},{}),place_state=lambda:held_state())
    result=HeldPlace.point_place_context(n)
    assert result['up_face'] is None


def test_numbered_place_normalizes_float32_rotation_before_reference_comparison():
    import copy
    from types import SimpleNamespace as NS
    from held_place import HeldPlace
    from grasp_place import matrix
    # Actual 20261106-184449 FoundationPose result: matrix -> ROS quaternion
    # roundtrip differs by 1.35e-7, without any object/axis change.
    reference=np.array([[.01618031284776124,-.23219800837107932,-.9725338763156312,.6025109750055078],
                        [.005939360114959463,.9726665156995828,-.23213083564367695,-.034994459342682964],
                        [.9998513615268413,-.002020267581642308,.01711711802458444,.013909894339059169],
                        [0.,0.,0.,1.]])
    state=held_state()
    n=NS(side='right',place_point=[.45,0,0],specimen_world=reference,
         held_cad={'attachment':copy.deepcopy(state.attached_collision_objects[0]),'reference':matrix(pose(reference))},
         state=lambda *a:({'raw':{'right':[0]*6+[1.]}},{}),place_state=lambda:state)
    assert HeldPlace.point_place_context(n,up_face=3)['up_face']==3


@pytest.mark.parametrize('face_mode',[False,True])
def test_existing_and_numbered_plan_route_to_separate_contexts(face_mode):
    from types import SimpleNamespace as NS
    from held_place import HeldPlace
    from moveit_msgs.msg import RobotTrajectory
    contexts=[];published=[];routes=[]
    def context(**kwargs):contexts.append(kwargs);return {'start':RobotState()}
    n=NS(point_release_pending=False,place_face=3,point_place_context=context,
         plan_held_placement=lambda c:{k:RobotTrajectory() for k in ('carry','descent','touchdown','retreat')},
         paths=NS(publish=published.append),place_held_route=lambda **kw:routes.append(kw))
    if face_mode:HeldPlace.place_held_point(n,plan_only=True,use_selected_face=True)
    else:HeldPlace.place_held_point(n,plan_only=True)
    assert contexts==([] if face_mode else [{}])
    assert len(published)==(0 if face_mode else 1)
    assert routes==([{'plan_only':True}] if face_mode else [])


def test_new_numbered_place_requires_number_without_falling_back_to_existing_place():
    from types import SimpleNamespace as NS
    from held_place import HeldPlace
    with pytest.raises(RuntimeError,match='Choose an UP face'):
        HeldPlace.place_held_point(NS(point_release_pending=False,place_face=None),use_selected_face=True)


@pytest.mark.parametrize('operation,expected',[
    ('place_held',{'plan_only':False}),('place_held_plan',{'plan_only':True}),
    ('place_utm',{'plan_only':False,'support':'utm_platen'}),
    ('place_utm_plan',{'plan_only':True,'support':'utm_platen'}),
    ('place_held_face',{'plan_only':False,'use_selected_face':True}),
    ('place_held_face_plan',{'plan_only':True,'use_selected_face':True}),
])
def test_search_dispatch_preserves_old_place_and_opt_in_face(tmp_path,operation,expected):
    from types import SimpleNamespace as NS
    import grasp_search
    from rebot_vr_mock.grasp_search import Region
    calls=[];camera=[]
    camera_controls=NS(open_session=lambda sides, log:camera.append(sides) or object(),
                       finish_session=lambda session:camera.append('released'))
    n=NS(a=NS(output=tmp_path,grasp_backend='graspnet',runtime=tmp_path),
         side='right',other='left',region=Region(),camera_controls=camera_controls,
         place_held_point=lambda **kwargs:calls.append(kwargs),phase='IDLE',detail='',
         log=lambda *args,**kwargs:None,publish=lambda:None)
    grasp_search.Search.run(n,operation)
    assert calls==[expected] and not n.busy
    assert camera == ([] if expected['plan_only'] else [('right','left'),'released'])
