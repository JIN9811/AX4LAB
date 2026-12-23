"""Backend compatibility checks without GPU allocation or robot connections."""
import json
from pathlib import Path
import pytest
from integrations.cosmos_reason2 import engine


def test_absent_container_is_a_normal_first_start(monkeypatch):
    import subprocess
    from integrations.cosmos_reason2 import vllm_backend
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: subprocess.CompletedProcess(
        a[0], 1, '', 'error: no such object: ax4lab-cosmos-vllm'))
    assert vllm_backend.container_info() is None


def test_vllm_result_preserves_final_verdict_and_provenance(tmp_path):
    cls = getattr(engine, 'VllmEngine', None)
    assert cls is not None, 'vLLM adapter is not implemented'
    model = cls()
    raw = {'model': 'reason2', 'choices': [{'finish_reason': 'stop', 'message': {
        'content': '<think>private reasoning</think>{"state":"held","evidence":["between pads"],"limitations":[]}'}}],
        'usage': {'prompt_tokens': 459, 'completion_tokens': 46}}
    result = model.decode(raw, tmp_path / 'input.png', 'reason2', 1.5)
    assert result['assessment']['state'] == 'held'
    assert result['backend'] == 'vllm'
    assert result['motion_authorized'] is False
    assert result['output_tokens'] == 46
    assert 'private reasoning' not in (tmp_path / 'model-response.json').read_text()
    assert json.loads((tmp_path / 'raw-response.json').read_text()) == raw
    assert result['raw_response'] == raw


@pytest.mark.parametrize('model_name,finish', [('reason1', 'stop'), ('reason2', 'length')])
def test_wrong_model_or_truncated_output_is_not_accepted(tmp_path, model_name, finish):
    cls = getattr(engine, 'VllmEngine', None)
    assert cls is not None, 'vLLM adapter is not implemented'
    raw = {'model': model_name, 'choices': [{'finish_reason': finish,
        'message': {'content': '{"state":"held","evidence":[]}'}}],
        'usage': {'prompt_tokens': 10, 'completion_tokens': 10}}
    with pytest.raises(ValueError):
        cls().decode(raw, tmp_path / 'input.png', 'reason2', 1)
    assert json.loads((tmp_path / 'raw-response.json').read_text()) == raw


def test_spark_launch_is_local_bounded_and_pinned():
    from integrations.cosmos_reason2 import config
    build = getattr(config, 'vllm_command', None)
    assert build is not None, 'bounded Spark launch is not implemented'
    command = build('reason2')
    assert '127.0.0.1:8792:8000' in command
    assert command[command.index('--max-num-seqs') + 1] == '1'
    assert int(command[command.index('--kv-cache-memory-bytes') + 1]) <= 2 * 1024**3
    assert any('@sha256:' in x for x in command)
    assert '--privileged' not in command and '--network=host' not in command
    assert '--restart=always' not in command


def test_warmup_excludes_assessments_and_releases_lock(tmp_path):
    import threading
    from integrations.cosmos_reason2.server import Service, Busy
    entered, release = threading.Event(), threading.Event()
    class DelayedEngine:
        backend = 'vllm'
        profile = None
        model = None
        def load(self, profile):
            entered.set()
            assert release.wait(3)
            self.profile = profile
            self.model = profile
    service = Service(tmp_path, engine=DelayedEngine(), ready=lambda *a: True)
    warm = getattr(service, 'warm', None)
    assert warm is not None, 'startup warmup is missing'
    warm()
    assert entered.wait(2)
    try:
        assert service.status()['warming'] is True
        with pytest.raises(Busy):
            service.submit({'target':'isaac','source':{'kind':'isaac_camera','camera':'front'}})
    finally:
        release.set()
    import time
    deadline=time.monotonic()+3
    while service.warming and time.monotonic()<deadline:
        time.sleep(.01)
    assert service.status()['loaded_model']=='reason2'
    assert service.lock.acquire(blocking=False)
    service.lock.release()


def test_stop_cleans_owned_server_after_facade_has_died(tmp_path, monkeypatch):
    from integrations.cosmos_reason2 import control, vllm_backend
    stopped=[]
    monkeypatch.setattr(control,'STATE',tmp_path)
    monkeypatch.setattr(control,'owned_pid',lambda:None)
    monkeypatch.setattr(vllm_backend.VllmEngine,'unload',lambda self:stopped.append(True))
    assert control.stop()=={'stopped':True}
    assert stopped==[True]


def test_shutdown_prevents_a_late_model_launch():
    from integrations.cosmos_reason2.vllm_backend import VllmEngine
    model=VllmEngine()
    model.stopping.set()
    with pytest.raises(RuntimeError,match='shutting down'):
        model.load()
