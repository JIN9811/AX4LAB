from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from rebot_tasks.runs import RunController
from rebot_tasks.store import TaskStore
from test_model import task
from test_runs import Runtime


class MotionOutcomeTest(unittest.TestCase):
    def test_structured_evidence(self):
        with TemporaryDirectory() as tmp:
            store = TaskStore(Path(tmp))
            store.save('demo', task(), None)
            rt = Runtime()
            controller = RunController(store, rt)
            run = controller.start('demo', 1, 'simulation')
            rt.accepted(True, '')
            for phase in ('pickup_not_accepted', 'return_unverified', 'motion_unknown', 'view_not_sent',
                          'motion_interrupted', 'recovery_required', 'empty_home'):
                evidence = dict(phase=phase)
                if phase == 'empty_home':
                    evidence['job_id'] = 'a' * 32
                rt.event(dict(event='node', node_id='pick', status='FAILURE',
                              message='unrelated operator text', motion_outcome=evidence))
                event = controller.get(run['id'])['events'][-1]
                self.assertEqual(event.get('motion_outcome'), evidence)
            for stale in ({'phase': 'empty_home'}, {}, {'phase': 'other'}, 'empty_home', None):
                rt.event(dict(event='node', node_id='pick', status='FAILURE',
                              message='returned home!', motion_outcome=stale))
                self.assertNotIn('motion_outcome', controller.get(run['id'])['events'][-1])
