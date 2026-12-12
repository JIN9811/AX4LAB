#!/usr/bin/env python3
"""Real MTC planning across configuration changes, isolated from motor hardware."""
import unittest
import time
from rclpy.parameter import Parameter
import planning_adapter_smoke as fixture


class PlanningRefresh(fixture.PlanningAdapter):
    def run_open(self, run):
        handle = self.goal(run)
        self.assertTrue(handle.accepted)
        result = self.wait(handle.get_result_async(), timeout=15)
        self.assertEqual(result.status, 4, result.result.return_message)
        return self.native_solutions[-1].sub_trajectory[-1].trajectory.joint_trajectory

    def test_refresh_model_before_next_motion(self):
        first = self.run_open('before')
        self.assertAlmostEqual(first.points[-1].positions[0], .03)
        self.move_group.set_parameters([
            Parameter('robot_description', value=self.urdf.replace('lower="0" upper="0.04"', 'lower="-0.009" upper="0.06"')),
            Parameter('robot_description_semantic', value=self.srdf.replace('value="0.03"', 'value="0.05"')),
        ])
        self.positions = [-.008]
        time.sleep(.12)  # Allow the independent measured-feedback publisher to deliver the new state.
        changed = self.run_open('after')
        self.assertAlmostEqual(changed.points[0].positions[0], -.008)
        self.assertAlmostEqual(changed.points[-1].positions[0], .05)
        self.assertIsNone(self.process.poll(), 'Refreshing must not restart the BT server')

    def test_refresh_planning_limits_without_model_change(self):
        first = self.run_open('before')
        self.move_group.set_parameters([Parameter(
            'robot_description_planning.joint_limits.left_gripper_joint1.max_acceleration', value=.01)])
        changed = self.run_open('after')
        seconds = lambda p: p.time_from_start.sec + p.time_from_start.nanosec / 1e9
        self.assertGreater(seconds(changed.points[-1]), seconds(first.points[-1]) * 2)

    def test_missing_live_model_never_dispatches_old_model(self):
        self.move_group.set_parameters([Parameter('robot_description', value='')])
        handle = self.goal('missing-model')
        self.assertTrue(handle.accepted)
        result = self.wait(handle.get_result_async(), timeout=15)
        self.assertNotEqual(result.status, 4)
        self.assertEqual(self.native_solutions, [])


if __name__ == '__main__':
    unittest.main()
