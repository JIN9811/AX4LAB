import sys
from pathlib import Path
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from error_recovery_workflow import recover_and_home

class Backend:
    def __init__(self, fail=None):self.calls=[];self.fail=fail
    def call(self, name, *args):
        self.calls.append((name,*args))
        if name==self.fail:raise RuntimeError(name)
    def phase(self,*a):self.call('phase',*a)
    def gate(self,*a):self.call('gate',*a)
    def stop_tasks(self):self.call('stop_tasks')
    def wait_idle(self,*a):self.call('wait_idle',*a)
    def check_cancel(self):self.call('check_cancel')
    def await_heartbeat(self):self.call('heartbeat')
    def owner(self,*a):self.call('owner',*a)
    def wait_recovered(self,*a):self.call('wait_recovered',*a)
    def owner_mode(self,*a):self.call('mode',*a)
    def home(self):self.call('home')
    def wait_home(self,*a):self.call('wait_home',*a)
    def cleanup(self,*a):self.call('cleanup',*a)

class WorkflowTests(unittest.TestCase):
    def test_reset_retains_hold_without_home(self):
        b=Backend()
        recover_and_home(b,'a',home=False)
        self.assertEqual([v for v in b.calls if v[0]=='owner'],[('owner','start')])
        self.assertIn(('wait_recovered','a'),b.calls)
        self.assertFalse(any(call[0] in ('mode','home','wait_home') for call in b.calls))
        self.assertIn(('cleanup','a',True,True),b.calls)
        self.assertIn('HOLD',b.calls[-1][-1])

    def test_success_is_scoped_and_does_not_resume_work(self):
        b=Backend();recover_and_home(b,'a')
        names=[v[0] for v in b.calls]
        self.assertLess(names.index('gate'),names.index('stop_tasks'))
        self.assertLess(names.index('wait_idle'),names.index('owner'))
        self.assertLess(names.index('wait_recovered'),names.index('home'))
        self.assertIn(('cleanup','a',True,True),b.calls)
        self.assertEqual(names.count('owner'),1)
    def test_failures_never_repeat_reset_or_start_home_early(self):
        for failure in ('stop_tasks','wait_idle','owner','wait_recovered','check_cancel'):
            with self.subTest(failure=failure):
                b=Backend(failure)
                with self.assertRaises(RuntimeError):recover_and_home(b,'a')
                self.assertNotIn('home',[v[0] for v in b.calls])
                self.assertIn(('cleanup','a',True,False),b.calls)
    def test_unknown_home_result_is_not_retried(self):
        b=Backend('wait_home')
        with self.assertRaises(RuntimeError):recover_and_home(b,'a')
        self.assertEqual(sum(c[0]=='home' for c in b.calls),1)
        self.assertIn(('cleanup','a',True,False),b.calls)
    def test_cancel_during_home_mode_ack_prevents_home_request(self):
        b=Backend()
        def mode(enabled):b.call('mode',enabled);b.fail='check_cancel'
        b.owner_mode=mode
        with self.assertRaises(RuntimeError):recover_and_home(b,'a')
        self.assertNotIn('home',[v[0] for v in b.calls])

if __name__=='__main__':unittest.main()
