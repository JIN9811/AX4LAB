import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from error_recovery_policy import RecoverySettings, IncidentLedger, RecoveryGate


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def test_disabled_by_default_and_atomic_round_trip(self):
        settings = RecoverySettings(self.root / 'config.json')
        self.assertFalse(settings.enabled)
        settings.set_enabled(True)
        self.assertTrue(RecoverySettings(settings.path).enabled)
        with self.assertRaises(ValueError): settings.set_enabled(1)
        self.assertTrue(settings.enabled)

    def test_invalid_config_fails_closed(self):
        path = self.root / 'config.json'
        path.write_text('{"enabled":"false"}')
        with self.assertRaises(ValueError): RecoverySettings(path)

    def test_existing_fault_is_not_automatic_on_start_or_enable(self):
        ledger = IncidentLedger(self.root / 'ledger.json')
        self.assertFalse(ledger.observe('existing', True))
        self.assertFalse(ledger.observe('existing', True))
        ledger.rebase('new-while-disabled')
        self.assertFalse(ledger.observe('new-while-disabled', True))
        self.assertTrue(ledger.observe('next', True))

    def test_attempt_is_persisted_before_effect_and_never_repeated(self):
        ledger = IncidentLedger(self.root / 'ledger.json')
        attempt = ledger.begin('fault')
        self.assertTrue(attempt)
        with self.assertRaises(ValueError): ledger.begin('fault')
        with self.assertRaises(ValueError): IncidentLedger(ledger.path).begin('fault')

    def test_failed_persist_does_not_authorize_attempt(self):
        ledger = IncidentLedger(self.root / 'ledger.json')
        ledger.path = self.root
        with self.assertRaises(OSError): ledger.begin('fault')
        self.assertFalse(ledger.attempted('fault'))

    def test_gate_blocks_all_but_matching_home_and_fails_closed(self):
        gate = RecoveryGate()
        self.assertTrue(gate.allows('', {}, 10))
        gate.claim('attempt')
        self.assertFalse(gate.allows('', {}, 10))
        owner = {'busy':True, 'attempt_id':'attempt', 'homing_allowed':True}
        gate.heartbeat('attempt', True, 10)
        self.assertTrue(gate.allows('motor-recovery:attempt', owner, 10.5))
        self.assertFalse(gate.allows('motor-recovery:other', owner, 10.5))
        self.assertFalse(gate.allows('motor-recovery:attempt', owner, 13))
        self.assertFalse(gate.allows('motor-recovery:attempt', {**owner, 'homing_allowed':False}, 10.5))
        with self.assertRaises(ValueError): gate.release('attempt', busy=True)
        self.assertIsNotNone(gate.token)

    def test_owner_busy_blocks_proxy_after_proxy_restart(self):
        gate = RecoveryGate()
        self.assertFalse(gate.allows('', {'busy':True}, 10))
        self.assertFalse(gate.allows('motor-recovery:old', {}, 10))

if __name__ == '__main__': unittest.main()
