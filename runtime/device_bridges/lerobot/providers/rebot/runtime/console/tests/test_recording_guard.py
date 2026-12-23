import json, tempfile, unittest
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from rebot_tasks.runs import RunController
from rebot_tasks.store import TaskStore, Conflict
from test_model import task
from test_runs import Runtime
try:
    from rebot_tasks.recording_guard import RecordingGuard
except ImportError:
    RecordingGuard = None

class RecordingGuardTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(RecordingGuard, 'Recording requests need a pending/unknown guard')
        self.wall = 1001.; self.mono = 20.
        self.guard = RecordingGuard(wall_clock=lambda:self.wall, monotonic=lambda:self.mono)
    def status(self, recording=False, revision=0, stamp=1000., instance='recorder-a'):
        return {'recording':recording,'id':'record-1' if recording else '', 'name':'내 기록','arm':'both','samples':10 if recording else 0,'duration_s':.2 if recording else 0.,'message':'Recording' if recording else 'Ready','instance_id':instance,'revision':revision,'timestamp':stamp}
    def response(self, status=None, successful=True, reason='Rejected'):
        return SimpleNamespace(results=[SimpleNamespace(successful=successful,reason=json.dumps(status) if status is not None else reason)])
    def test_older_idle_topic_cannot_overwrite_start_acknowledgement(self):
        self.guard.observe(self.status())
        token=self.guard.begin('start');future=Future();self.guard.bind(token,future)
        future.set_result(self.response(self.status(True,1,1000.1)))
        self.assertFalse(self.guard.observe(self.status(False,0,1000.05)))
        self.assertTrue(self.guard.snapshot(True)['recording'])
        self.assertFalse(self.guard.snapshot(True)['pending'])
    def test_same_revision_cannot_change_recording_even_with_newer_timestamp(self):
        self.guard.observe(self.status(True,3,1000.))
        self.assertFalse(self.guard.observe(self.status(False,3,1000.1)))
        self.assertTrue(self.guard.snapshot(True)['recording'])
    def test_retired_instance_cannot_return_after_new_recorder_is_observed(self):
        self.guard.observe(self.status(True,4,999.8))
        self.guard.observe(self.status(False,0,1000.,'recorder-b'))
        self.assertFalse(self.guard.observe(self.status(False,5,1000.1,'recorder-a')))
        self.assertEqual(self.guard.snapshot(True)['instance_id'],'recorder-b')
    def test_pending_start_blocks_workflow_and_duplicate_start_until_late_response(self):
        self.guard.observe(self.status())
        token=self.guard.begin('start');future=Future();self.guard.bind(token,future)
        with self.assertRaises(Conflict):self.guard.begin('start')
        # No response yet is exactly the state left behind by an HTTP timeout.
        self.guard.observe(self.status(False,0,1000.1))
        runtime=Runtime();runtime.teaching_status=lambda:self.guard.snapshot(True)
        with tempfile.TemporaryDirectory() as temp:
            store=TaskStore(Path(temp));store.save('demo',task(),None);runs=RunController(store,runtime)
            with self.assertRaises(Conflict):runs.start('demo',1,'simulation')
            self.assertFalse(hasattr(runtime,'args'))
        self.assertFalse(self.guard.reconcile(self.status(False,0,1000.2),self.guard.epoch))
        future.set_result(self.response(self.status(True,1,1000.3)))
        self.assertTrue(self.guard.snapshot(True)['recording']);self.assertFalse(self.guard.snapshot(True)['pending'])
    def test_late_rejected_start_releases_pending_without_retry(self):
        self.guard.observe(self.status())
        token=self.guard.begin('start');future=Future();self.guard.bind(token,future)
        future.set_result(self.response(successful=False))
        self.assertFalse(self.guard.snapshot(True)['pending']);self.assertFalse(self.guard.snapshot(True)['recording'])
    def test_invalid_ack_keeps_unknown_until_explicit_fresh_status_read(self):
        self.guard.observe(self.status())
        token=self.guard.begin('start');future=Future();self.guard.bind(token,future)
        future.set_result(self.response(reason='not a recording status'))
        self.assertTrue(self.guard.snapshot(True)['unknown']);self.assertTrue(self.guard.snapshot(True)['recording'])
        self.guard.observe(self.status(False,0,1000.1))
        self.assertTrue(self.guard.snapshot(True)['recording'])
        self.assertTrue(self.guard.needs_reconcile)
        self.assertTrue(self.guard.reconcile(self.status(False,0,1000.2),self.guard.epoch))
        self.assertFalse(self.guard.snapshot(True)['recording'])
    def test_status_read_started_before_another_mutation_cannot_clear_unknown(self):
        self.guard.observe(self.status())
        token=self.guard.begin('start');self.guard.uncertain(token);read_epoch=self.guard.epoch
        cancel=self.guard.begin('cancel');future=Future();self.guard.bind(cancel,future);future.set_result(self.response(self.status(False,1,1000.1)))
        self.assertFalse(self.guard.reconcile(self.status(False,1,1000.2),read_epoch))
        self.assertTrue(self.guard.snapshot(True)['recording'])
    def test_stale_or_malformed_status_cannot_clear_known_recording(self):
        self.guard.observe(self.status(True,2))
        self.assertFalse(self.guard.observe(self.status(False,3,900.)))
        bad=self.status(False,3,1000.1);bad['timestamp']=float('nan')
        self.assertFalse(self.guard.observe(bad));self.wall+=10;self.mono+=10
        self.assertFalse(self.guard.snapshot(True)['available']);self.assertTrue(self.guard.snapshot(True)['recording'])
    def test_success_ack_with_wrong_recording_state_is_still_unknown(self):
        self.guard.observe(self.status())
        token=self.guard.begin('start');future=Future();self.guard.bind(token,future)
        future.set_result(self.response(self.status(False,0,1000.1)))
        self.assertTrue(self.guard.snapshot(True)['unknown'])
        self.assertTrue(self.guard.snapshot(True)['recording'])
    def test_present_recorder_with_unknown_or_stale_idle_status_blocks_workflows(self):
        self.assertFalse(self.guard.snapshot(False)['recording'])  # Legacy environment without recorder.
        self.assertTrue(self.guard.snapshot(True)['recording'])
        self.assertTrue(self.guard.snapshot(True)['unknown'])
        self.guard.observe(self.status())
        self.assertFalse(self.guard.snapshot(True)['recording'])
        self.wall+=4;self.mono+=4
        self.assertTrue(self.guard.snapshot(True)['recording'])
        self.assertTrue(self.guard.reconcile(self.status(False,0,self.wall),self.guard.epoch))
        self.assertFalse(self.guard.snapshot(True)['recording'])
    def test_late_future_exception_is_consumed_and_leaves_unknown_latched(self):
        self.guard.observe(self.status())
        token=self.guard.begin('start');future=Future();self.guard.bind(token,future)
        future.set_exception(RuntimeError('connection lost'))
        self.assertFalse(self.guard.snapshot(True)['pending'])
        self.assertTrue(self.guard.snapshot(True)['unknown'])
