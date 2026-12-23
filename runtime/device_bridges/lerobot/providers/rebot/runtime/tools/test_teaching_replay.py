"""Pure replay cohort checks; no ROS, devices, or live processes."""
import copy
import unittest
from teaching_replay import ReplayCoordinator, ReplayPath


def controller(side, kind):
    return f'physical_{side}_{kind}_controller'


def request(sides=('left',)):
    paths = {}
    for side in sides:
        for kind, count in [('arm', 6), ('gripper', 2)]:
            names = [f'{side}_'+('joint' if kind == 'arm' else 'gripper_joint')+str(i) for i in range(1, count+1)]
            paths[controller(side, kind)] = {'joint_names': names, 'points': [
                {'time_from_start_s': 0., 'positions': [0.]*count, 'velocities': [0.]*count},
                {'time_from_start_s': 1., 'positions': [.02]*count, 'velocities': [0.]*count}]}
    return {'op': 'prepare', 'id': 'take-1', 'ttl_s': 5., 'controllers': paths}


class ReplayChecks(unittest.TestCase):
    def test_missing_peer_never_activates_and_expiry_rejects_late_peer(self):
        c = ReplayCoordinator();c.prepare(request(), 10.)
        arm = controller('left', 'arm');grip = controller('left', 'gripper')
        c.join(arm, request()['controllers'][arm], 10.1);c.ready(arm, 'buffer-left')
        self.assertFalse(c.can_activate())
        self.assertTrue(c.expire(15.1));self.assertFalse(c.can_activate())
        with self.assertRaises(ValueError):c.join(grip, request()['controllers'][grip], 15.2)
        self.assertEqual(c.state, 'failed')

    def test_all_four_paths_and_buffers_are_required_then_cancel_matches_id(self):
        r = request(('left', 'right'));c = ReplayCoordinator();c.prepare(r, 0.)
        for name, path in r['controllers'].items():
            c.join(name, path, 1.);c.ready(name, name+'-buffer' if '_arm_' in name else None)
        self.assertTrue(c.can_activate());c.activate(1.1)
        self.assertEqual(c.state, 'active');self.assertFalse(c.expire(20.))
        with self.assertRaises(ValueError):c.cancel('other', 'cancel')
        self.assertEqual(c.state, 'active');c.cancel('take-1', 'cancel');self.assertEqual(c.state, 'failed')

    def test_any_q_velocity_or_time_mismatch_prevents_activation(self):
        name = controller('left', 'arm')
        for field in ('positions', 'velocities', 'time_from_start_s'):
            c = ReplayCoordinator();r = request();c.prepare(r, 0.);path = copy.deepcopy(r['controllers'][name])
            if field == 'time_from_start_s':path['points'][1][field] = 1.01
            else:path['points'][1][field][0] += .001
            with self.assertRaises(ValueError):c.join(name, path, 1.)
            self.assertFalse(c.can_activate())

    def test_joint_order_is_mapped_and_sampling_uses_owner_elapsed(self):
        r = request();name = controller('left', 'gripper');path = copy.deepcopy(r['controllers'][name])
        path['joint_names'].reverse()
        for point in path['points']:
            point['positions'].reverse();point['velocities'].reverse()
        c = ReplayCoordinator();c.prepare(r, 0.);c.join(name, path, 4.)
        self.assertEqual(c.paths[name].sample(0.), [0., 0.])
        self.assertAlmostEqual(c.paths[name].sample(.25)[0], .003125)
        for value in c.paths[name].sample(.5):self.assertAlmostEqual(value,.01)
        self.assertEqual(c.paths[name].sample(1.), [.02, .02])

    def test_prepare_rejects_incomplete_sides_and_unsafe_grippers_before_join(self):
        for modify in ('missing', 'negative', 'uncoupled', 'overshoot'):
            r = request();path = r['controllers'][controller('left', 'gripper')]
            if modify == 'missing':del r['controllers'][controller('left', 'arm')]
            elif modify == 'negative':path['points'][0]['positions'] = [-.001, -.001]
            elif modify == 'uncoupled':path['points'][1]['positions'] = [.02, .03]
            else:path['points'][0]['velocities'] = [1., 1.]
            c = ReplayCoordinator()
            with self.assertRaises(ValueError):c.prepare(r, 0.)
            self.assertIsNone(c.identifier)

    def test_done_arm_keeps_cohort_active_until_gripper_completes(self):
        r=request();c=ReplayCoordinator();c.prepare(r,0.)
        for name,path in r['controllers'].items():c.join(name,path,1.);c.ready(name,name)
        c.activate(1.);c.complete(controller('left','arm'));self.assertEqual(c.state,'active')
        c.complete(controller('left','gripper'));self.assertEqual(c.state,'complete');self.assertFalse(c.inflight)


if __name__ == '__main__':unittest.main(verbosity=2)
