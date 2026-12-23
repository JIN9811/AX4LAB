"""Keep collision-aware results while eliminating redundant ROS queries."""
from types import SimpleNamespace as NS

import numpy as np
import pytest

pytest.importorskip('moveit_msgs')
from moveit_msgs.msg import RobotState, PlanningSceneComponents
import grasp_pick


@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('same', [True, False])
def test_explicit_reference_solves_each_distinct_ik_goal_once(side, same):
    calls = []
    target = np.eye(4)
    pre = target.copy()
    if not same:
        pre[0, 3] = -.08
    solution = RobotState()
    solution.joint_state.name = [side + '_joint1']
    solution.joint_state.position = [.4]
    def query(client, request):
        calls.append(request)
        assert request.ik_request.avoid_collisions
        assert request.ik_request.group_name == side + '_arm'
        return NS(error_code=NS(val=1), solution=solution)
    node = NS(side=side, pick_ik=object(), pick_service=query)
    assert grasp_pick.PickMixin.pick_candidate_reachable(node, target, pre, joints={side + '_joint1': .1})
    assert len(calls) == (1 if same else 2)
    if not same:
        assert calls[1].ik_request.robot_state == solution


def test_robot_state_query_includes_attachments_without_world_meshes():
    state = RobotState()
    calls = []
    def query(client, request):
        calls.append(request.components.components)
        return NS(scene=NS(robot_state=state))
    read = getattr(grasp_pick, 'read_robot_state', None)
    assert callable(read), 'Need a state-only query instead of fetching the whole workcell'
    assert read(NS(pick_scene=object(), pick_service=query)) is state
    assert calls == [PlanningSceneComponents.ROBOT_STATE | PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS]


def test_success_cache_keeps_exact_poses_and_retries_failed_ik():
    import specimen_face_grasp
    calls = []
    def solve(target):
        calls.append(target.copy())
        return len(calls) != 1
    memoize = getattr(specimen_face_grasp, '_successful_reachability', None)
    assert callable(memoize), 'Repeated successful contacts should reuse their result within one capture'
    reachable = memoize(solve)
    target = np.eye(4)
    assert not reachable(target)
    assert reachable(target)
    assert reachable(target.copy())
    assert len(calls) == 2
    target[0, 3] = 1e-14
    assert reachable(target)
    assert len(calls) == 3
    assert memoize(solve)(target)
    assert len(calls) == 4  # A new capture never inherits the old scene result.
