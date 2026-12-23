#!/usr/bin/env python3
"""Real BT/MTC with synthetic robot and native action, isolated domain 178 only."""
import copy
import hashlib
import json
import subprocess
import os
import time
import unittest
from pathlib import Path
from planning_adapter_smoke import PlanningAdapter
from std_srvs.srv import Trigger
from moveit_msgs.msg import CollisionObject
from shape_msgs.msg import SolidPrimitive
from geometry_msgs.msg import Pose

JOINTS = [f'left_joint{i}' for i in range(1, 7)] + ['left_gripper_joint1', 'left_gripper_joint2']
URDF = '<robot name="bt_teaching_fixture"><link name="base"/>'
for i, joint in enumerate(JOINTS):
    geometry = '<collision><origin xyz="1 0 0"/><geometry><sphere radius="0.02"/></geometry></collision>' if i == 0 else ''
    URDF += f'<link name="link{i}">{geometry}</link><joint name="{joint}" type="revolute"><parent link="base"/><child link="link{i}"/><axis xyz="0 0 1"/><limit lower="-2" upper="2" velocity="1" effort="10"/></joint>'
URDF += '</robot>'
SRDF = '<robot name="bt_teaching_fixture"><group name="left_arm">' + ''.join(f'<joint name="{j}"/>' for j in JOINTS[:6]) + '</group><group name="left_gripper">' + ''.join(f'<joint name="{j}"/>' for j in JOINTS[6:]) + '</group><group name="left_teaching"><group name="left_arm"/><group name="left_gripper"/></group></robot>'

class TrajectoryPlayback(PlanningAdapter):
    urdf, srdf = URDF, SRDF
    joints = JOINTS
    positions = [-.3, 0., 0., 0., 0., 0., -.2, .2]

    def fixture(self, **updates):
        data = dict(schema_version=1, id='recording-1', name='Signed teaching', arm='left', robot='bt_teaching_fixture',
                    model_sha256=hashlib.sha256((URDF+'\0'+SRDF).encode()).hexdigest(), source='/hardware/joint_states', units='ros_joint',
                    created_at='2026-11-17T10:00:00Z', joint_names=JOINTS, joint_units=["rad"]*8,
                    points=[dict(time_from_start_s=0., positions=self.positions),
                            dict(time_from_start_s=1., positions=[.3, 0., 0., 0., 0., 0., -.4, .4])])
        data.update(updates)
        (self.root / 'trajectories').mkdir(exist_ok=True)
        (self.root / 'trajectories' / 'recording-1.json').write_text(json.dumps(data))
        return data

    def goal(self, run='fixture', speed=.5):
        return self.tree_goal(f'<ReplayTrajectory name="replay" trajectory="recording-1" speed="{speed}"/>', run)

    def test_signed_gripper_timing_and_native_approach(self):
        self.fixture()
        handle = self.goal()
        self.assertTrue(handle.accepted)
        result = self.wait(handle.get_result_async(), 20)
        self.assertEqual(result.status, 4, result.result.return_message)
        self.assertTrue(self.native_started.is_set())
        solution = self.native_solution
        paths = [sub.trajectory.joint_trajectory for sub in solution.sub_trajectory if sub.trajectory.joint_trajectory.points]
        replay = paths[-1]
        self.assertEqual(set(replay.joint_names), set(JOINTS))
        self.assertEqual(list(replay.points[0].positions[6:]), [-.2, .2])
        self.assertEqual(list(replay.points[-1].positions[6:]), [-.4, .4])
        duration = replay.points[-1].time_from_start.sec + replay.points[-1].time_from_start.nanosec / 1e9
        self.assertGreaterEqual(duration, 2.)
        self.assertEqual(list(replay.points[0].velocities), [0.]*8)
        self.assertEqual(len(self.native_solutions), 2, 'Approach must finish before separate native replay')
        self.assertEqual(self.preparations[0]['op'], 'prepare')
        self.assertEqual(set(self.preparations[0]['controllers']), {'physical_left_arm_controller', 'physical_left_gripper_controller'})

    def saved_pose(self):
        sample = self.root / 'saved.json'
        sample.write_text(json.dumps(dict(names=JOINTS, positions=[.1,0.,0.,0.,0.,0.,-.4,.4])))
        # Build fixture path is explicit; this helper only writes the temporary database.
        writer = Path(os.environ.get('BT_WAREHOUSE_FIXTURE', '/build/build/rebot_bt_console/warehouse_fixture'))
        subprocess.run([str(writer), str(self.database), str(sample)], check=True)

    def test_saved_pose_preserves_current_gripper_by_default(self):
        self.saved_pose()
        for index, mode in enumerate(['', ' gripper_mode="preserve"']):
            with self.subTest(mode=mode or 'omitted'):
                handle = self.tree_goal(f'<RebotMoveTo name="move" group="left_arm" state="saved_full" velocity="0.1" acceleration="0.1"{mode}/>', f'preserve-{index}')
                self.assertTrue(handle.accepted)
                result = self.wait(handle.get_result_async(), 20)
                self.assertEqual(result.status, 4, result.result.return_message)
                paths = [sub.trajectory.joint_trajectory for sub in self.native_solution.sub_trajectory if sub.trajectory.joint_trajectory.points]
                self.assertTrue(paths)
                self.assertTrue(all(set(path.joint_names) <= set(JOINTS[:6]) for path in paths), 'Preserve must not command any gripper joints')
                arm = next(path for path in paths if set(path.joint_names) == set(JOINTS[:6]))
                self.assertAlmostEqual(arm.points[-1].positions[arm.joint_names.index('left_joint1')], .1, places=3)

    def test_saved_pose_restores_selected_grippers(self):
        self.saved_pose()
        handle = self.tree_goal('<RebotMoveTo name="restore" group="left_arm" state="saved_full" velocity="0.1" acceleration="0.1" gripper_mode="saved"/>')
        self.assertTrue(handle.accepted)
        result = self.wait(handle.get_result_async(), 20)
        self.assertEqual(result.status, 4, result.result.return_message)
        paths = [sub.trajectory.joint_trajectory for sub in self.native_solution.sub_trajectory if sub.trajectory.joint_trajectory.points]
        grip = next(path for path in paths if set(path.joint_names) == set(JOINTS[6:]))
        self.assertAlmostEqual(grip.points[-1].positions[0], -.4)
        self.assertAlmostEqual(grip.points[-1].positions[1], .4)
        self.assertEqual(len(self.native_solutions), 1)

    def test_approach_starts_at_retained_state_and_reaches_first_sample(self):
        data=self.fixture()
        data['points'][0]['positions']=[-.2,0.,0.,0.,0.,0.,-.25,.25]
        (self.root / 'trajectories' / 'recording-1.json').write_text(json.dumps(data))
        handle=self.goal();self.assertTrue(handle.accepted)
        result=self.wait(handle.get_result_async(),20);self.assertEqual(result.status,4)
        approaches=[sub.trajectory.joint_trajectory for sub in self.native_solutions[0].sub_trajectory if sub.trajectory.joint_trajectory.points]
        arm=next(path for path in approaches if set(path.joint_names)==set(JOINTS[:6]))
        self.assertAlmostEqual(arm.points[0].positions[0],-.3)
        self.assertAlmostEqual(arm.points[-1].positions[0],-.2,places=3)
        replay=self.native_solutions[1].sub_trajectory[0].trajectory.joint_trajectory
        self.assertEqual(replay.points[0].positions[0],-.2)

    def test_cancel_during_recorded_native_action_clears_cohort_after_terminal(self):
        self.fixture();self.behavior='second_cancel'
        handle=self.goal();self.assertTrue(handle.accepted)
        deadline=time.monotonic()+10
        while len(self.native_solutions)<2 and time.monotonic()<deadline:time.sleep(.01)
        self.assertEqual(len(self.native_solutions),2)
        self.wait(handle.cancel_goal_async())
        result=self.wait(handle.get_result_async())
        self.assertEqual(result.status,5)
        self.assertTrue(self.native_canceled.is_set())
        self.assertEqual(self.preparations[-1]['op'],'cancel')
        self.assertFalse(self.metadata()['busy'])

    def test_late_replay_acceptance_remains_unknown_after_cohort_cancel(self):
        self.fixture();self.behavior='second_late'
        handle=self.goal();self.assertTrue(handle.accepted)
        result=self.wait(handle.get_result_async(),12)
        self.assertTrue(result.result.return_message.startswith('UNKNOWN:'))
        self.assertEqual(self.preparations[-1]['op'],'cancel')
        self.assertTrue(self.metadata()['busy'])
        self.assertFalse(self.metadata()['ready'])
        self.assertTrue(self.native_canceled.wait(3))

    def test_stale_or_missing_measured_fingers_never_default_to_zero(self):
        self.fixture();self.publish_measured=False;time.sleep(.6)
        handle=self.goal();self.assertTrue(handle.accepted)
        result=self.wait(handle.get_result_async());self.assertNotEqual(result.status,4)
        self.assertFalse(self.native_started.is_set())
        self.omit_measured_finger=True;self.publish_measured=True;time.sleep(.1)
        handle=self.goal('partial');self.assertTrue(handle.accepted)
        result=self.wait(handle.get_result_async());self.assertNotEqual(result.status,4)
        self.assertFalse(self.native_started.is_set())

    def test_bad_model_does_not_dispatch(self):
        self.fixture(model_sha256='0'*64)
        handle = self.goal()
        self.assertTrue(handle.accepted)
        result = self.wait(handle.get_result_async())
        self.assertNotEqual(result.status, 4)
        self.assertFalse(self.native_started.is_set())

    def test_list_rejects_partial_recording_and_symlink(self):
        self.fixture()
        self.assertTrue(self.trajectories.wait_for_service(timeout_sec=3))
        result = self.wait(self.trajectories.call_async(Trigger.Request()))
        self.assertTrue(result.success)
        self.assertEqual(json.loads(result.message)['trajectories'], [dict(id='recording-1', name='Signed teaching', arm='left', duration_s=1., samples=2)])
        data = self.fixture()
        data['points'][1]['positions'] = data['points'][1]['positions'][:6]
        (self.root / 'trajectories' / 'recording-1.json').write_text(json.dumps(data))
        (self.root / 'trajectories' / 'alias.json').symlink_to(self.root / 'trajectories' / 'recording-1.json')
        result = self.wait(self.trajectories.call_async(Trigger.Request()))
        self.assertEqual(json.loads(result.message)['trajectories'], [])

    def test_interior_velocity_and_global_limit_slowdown(self):
        data=self.fixture()
        data['points']=[dict(time_from_start_s=0.,positions=self.positions),
                        dict(time_from_start_s=.01,positions=[0.,0.,0.,0.,0.,0.,-.3,.3]),
                        dict(time_from_start_s=.02,positions=[.3,0.,0.,0.,0.,0.,-.4,.4])]
        (self.root / 'trajectories' / 'recording-1.json').write_text(json.dumps(data))
        handle=self.goal(speed=1.);self.assertTrue(handle.accepted)
        result=self.wait(handle.get_result_async(),20);self.assertEqual(result.status,4)
        points=self.native_solutions[-1].sub_trajectory[0].trajectory.joint_trajectory.points
        self.assertGreater(points[1].velocities[0],0.)
        duration=lambda p:p.time_from_start.sec+p.time_from_start.nanosec/1e9
        self.assertGreater(duration(points[-1]),1.)
        self.assertAlmostEqual(duration(points[-1]),2*duration(points[1]),places=7)
        self.assertFalse(points[1].accelerations)

    def test_collision_between_recorded_samples_does_not_dispatch(self):
        self.fixture()
        self.block_path = True
        handle = self.goal()
        self.assertTrue(handle.accepted)
        result = self.wait(handle.get_result_async(), 20)
        self.assertNotEqual(result.status, 4)
        self.assertFalse(self.native_started.is_set())

    # Existing lifecycle behavior is tested by the base suite separately.
    test_00_incompatible_warehouse_is_reported_without_crash = None
    test_01_real_mtc_gripper_and_read_only_warehouse = None
    test_02_cancel_waits_for_native_terminal = None
    test_03_late_native_acceptance_is_canceled_and_blocks_replacement = None
    test_04_unconfirmed_native_cancel_remains_unknown = None

    def scene_response(self, request, response):
        response = super().scene_response(request, response)
        if getattr(self, 'block_path', False):
            obstacle = CollisionObject(id='between_samples')
            obstacle.header.frame_id = 'base'
            obstacle.primitives = [SolidPrimitive(type=SolidPrimitive.SPHERE, dimensions=[.04])]
            pose = Pose(); pose.orientation.w = 1.; pose.position.x = 1.
            obstacle.primitive_poses = [pose]
            response.scene.world.collision_objects = [obstacle]
        return response

class PhysicalGripperBounds(PlanningAdapter):
    urdf = URDF.replace('name="left_gripper_joint1" type="revolute"', 'name="left_gripper_joint1" type="prismatic"').replace('name="left_gripper_joint2" type="revolute"', 'name="left_gripper_joint2" type="prismatic"')
    srdf = SRDF
    joints = JOINTS
    positions = [-.3,0.,0.,0.,0.,0.,.005,.005]
    test_00_incompatible_warehouse_is_reported_without_crash = None
    test_01_real_mtc_gripper_and_read_only_warehouse = None
    test_02_cancel_waits_for_native_terminal = None
    test_03_late_native_acceptance_is_canceled_and_blocks_replacement = None
    test_04_unconfirmed_native_cancel_remains_unknown = None

    def test_unsupported_gripper_targets_reject_before_any_approach(self):
        directory=self.root/'trajectories';directory.mkdir()
        for index,values in enumerate([[-.00001,-.00001],[.05,.05],[.01,.02]]):
            data=dict(schema_version=1,id='recording-1',name='Bounded',arm='left',robot='bt_teaching_fixture',
                      model_sha256=hashlib.sha256((self.urdf+'\0'+self.srdf).encode()).hexdigest(),source='/hardware/joint_states',
                      units='ros_joint',joint_units=['rad']*6+['m']*2,created_at='2026-11-17T10:00:00Z',joint_names=JOINTS,
                      points=[dict(time_from_start_s=0.,positions=self.positions),dict(time_from_start_s=1.,positions=[-.3,0.,0.,0.,0.,0.]+values)])
            (directory/'recording-1.json').write_text(json.dumps(data))
            handle=self.tree_goal('<ReplayTrajectory name="replay" trajectory="recording-1" speed="1"/>',f'case-{index}')
            self.assertTrue(handle.accepted)
            result=self.wait(handle.get_result_async());self.assertNotEqual(result.status,4)
            self.assertFalse(self.native_started.is_set())

if __name__ == '__main__':
    unittest.main(verbosity=2)
