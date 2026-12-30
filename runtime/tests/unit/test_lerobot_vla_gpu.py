"""Hardware-free checks. No real torch policy or dataset is loaded."""
from io import BytesIO
import json
import sys
from types import SimpleNamespace

import pytest

from scripts.lerobot_gpu_server import receive
from scripts.lerobot_gpu_transfer import deployment
from scripts.lerobot_mtc_vla import LeRobotAdapter
from scripts.lerobot_vla_device import require_cuda, check_rollout_gpu


@pytest.mark.parametrize('device', ['cpu','mps','cuda:-1','auto'])
def test_local_non_cuda_rejected_before_model_access(device):
    with pytest.raises(ValueError, match='GPU'):
        LeRobotAdapter([], None, device=device)


def test_missing_cuda_never_falls_back(monkeypatch, tmp_path):
    cuda = SimpleNamespace(is_available=lambda:False)
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(cuda=cuda))
    monkeypatch.setenv('AX4LAB_VLA_DEVICE', 'cuda')
    with pytest.raises(RuntimeError, match='CPU fallback'):
        check_rollout_gpu()
    with pytest.raises(RuntimeError, match='CPU fallback'):
        LeRobotAdapter([tmp_path],tmp_path).load('local','missing')
    cuda.is_available=lambda:True
    cuda.device_count=lambda:1
    assert require_cuda('cuda:0')=='cuda:0'
    with pytest.raises(RuntimeError):
        require_cuda('cuda:1')


def test_checkpoint_contract_and_integrity(tmp_path):
    src=tmp_path/'input'
    src.mkdir()
    (src/'meta').mkdir()
    config=dict(input_features={'observation.state':dict(type='STATE',shape=[2]),
                                'observation.images.eye':dict(type='VISUAL',shape=[3,8,12])},
                output_features={'action':dict(type='ACTION',shape=[2])})
    info=dict(robot_type='arbitrary',fps=30,features={k:dict(names=['a','b'])
                                                    for k in ['action','observation.state']})
    (src/'config.json').write_text(json.dumps(config))
    (src/'meta/info.json').write_text(json.dumps(info))
    (src/'model.safetensors').write_bytes(b'test fixture')
    (src/'train_config.json').write_text('{}')
    (src/'unrelated.json').write_text('{}')
    spec=deployment(src,17447)
    assert spec['robot_type']=='arbitrary' and spec['fps']==30
    assert spec['features'][1]['shape']==[8,12,3]
    assert spec['action_feature']['names']==['a','b']
    manifest=spec['files']
    assert set(manifest)=={'config.json','model.safetensors'}
    packet=b''.join((src/name).read_bytes() for name in manifest)
    cache=tmp_path/'cache'
    with pytest.raises(EOFError):
        receive(BytesIO(packet[:-1]),cache,manifest)
    with pytest.raises(ValueError,match='checksum'):
        receive(BytesIO(packet[:-1]+b'!'),cache,manifest)
    assert not list(cache.iterdir())
    folder=receive(BytesIO(packet),cache,manifest)
    assert receive(BytesIO(),cache,manifest)==folder
    assert (folder/'model.safetensors').read_bytes()==b'test fixture'
    (folder/'model.safetensors').write_bytes(b'corrupted')
    with pytest.raises(ValueError,match='checksum'):
        receive(BytesIO(),cache,manifest)
