import unittest

from runtime.planning_parameters import read_parameter_values, planner_parameter_name


class PlanningParametersTest(unittest.TestCase):
    def test_copies_existing_home_policy_with_the_same_model_and_pipeline(self):
        for name in ('robot_description', 'ompl.both_arms.longest_valid_segment_fraction',
                     'planning_physical_execution', 'planning_home_contact_tolerance_m',
                     'planning_transit_clearance_m', 'planning_clearance_transition_rad', 'planning_clearance_transition_m',
                     'planning_recovery_joint_names', 'planning_recovery_lower', 'planning_recovery_upper'):
            self.assertTrue(planner_parameter_name(name),name)
        self.assertFalse(planner_parameter_name('unrelated_gain'))

    def test_uninitialized_optional_parameter_does_not_hide_model(self):
        values = {'robot_description': '<robot/>',
                  'robot_description_semantic': '<semantic/>',
                  'ompl.planning_time': 5.0}
        names = sorted([*values, 'robot_description_planning.uninitialized'])

        def query(batch):
            # rclcpp returns an empty array for the entire request when a
            # declared parameter has not yet been initialized.
            return [values[name] for name in batch] if all(name in values for name in batch) else []

        self.assertEqual(read_parameter_values(names, query), values)

    def test_normal_response_is_read_in_one_request(self):
        calls = []

        def query(names):
            calls.append(names)
            return [0.0, False]

        self.assertEqual(read_parameter_values(['gain', 'enabled'], query),
                         {'gain': 0.0, 'enabled': False})
        self.assertEqual(len(calls), 1)

    def test_misaligned_response_is_rejected(self):
        with self.assertRaises(RuntimeError):
            read_parameter_values(['a', 'b'], lambda names: [1])
