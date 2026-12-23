"""The operator verifier runs real API and registered graphs with retained evidence."""
import json
import os
from pathlib import Path
import subprocess
import sys


def test_design_regression_budget_reports_timeout_separately(tmp_path, monkeypatch):
    from scripts import verify_design_workspace as verifier

    seen = []

    def run(cmd, **kwargs):
        seen.append((cmd, kwargs["timeout"]))
        if kwargs["timeout"] is not None:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        return subprocess.CompletedProcess(cmd, 1)

    monkeypatch.setattr(verifier.subprocess, "run", run)
    failure = verifier.run_regressions(tmp_path, tmp_path, None)
    assert failure["status"] == "failed" and failure["returncode"] == 1
    assert seen[0][1] is None and "-v" in seen[0][0]
    timeout = verifier.run_regressions(tmp_path, tmp_path, 9)
    assert timeout["status"] == "timed_out" and timeout["returncode"] == 124
    assert seen[1][1] == 9


def test_offline_verifier_retains_hash_parity_and_denies_hardware(tmp_path):
    runtime = Path(__file__).resolve().parents[2]
    result = subprocess.run([sys.executable, str(runtime/'scripts/verify_design_workspace.py'),
        '--output-root', str(tmp_path/'evidence'), '--parity', 'simple_cubic',
        '--skip-regressions'], cwd=runtime, env={**os.environ, 'PYTHONPATH': str(runtime)},
        capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    summary = json.loads((tmp_path/'evidence/summary.json').read_text())
    assert summary['hardware_predispatch_denied'] is True
    row = summary['parity'][0]
    assert row['geometry_id'] == 'simple_cubic' and row['ok']
    assert row['api_stl_sha256'] == row['agent_stl_sha256']
    assert row['api_request_sha256'] == row['agent_request_sha256']
    assert row['specimen_reused'] and row['manufacturing_status'] == 'pass'
    assert row['stopped_before'] == 'artifact.create_specimen_handoff'
    assert row['slice_verified'] is False
    assert not list((tmp_path/'evidence').rglob('handoff_package.json'))
    calls = json.loads(next((tmp_path/'evidence').rglob('tool-calls.json')).read_text())
    assert calls[-2:] == ['geometry.check_mesh_quality', 'geometry.check_manufacturability']
    assert all(name.startswith('geometry.') for name in calls)
    report = json.loads(next((tmp_path/'evidence').rglob('fabrication-report.json')).read_text())
    assert report['manufacturability_phase'] == 'mesh_process_preflight'
    assert report['printing_requirements']['geometry_sha256'] == row['agent_stl_sha256']
    assert report['printing_requirements']['printable'] is None
    assert list((tmp_path/'evidence').rglob('receipt.json'))
    assert list((tmp_path/'evidence').rglob('preview.png'))
