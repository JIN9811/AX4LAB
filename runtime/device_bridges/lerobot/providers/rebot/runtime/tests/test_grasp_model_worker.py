"""The worker acknowledges loaded weights and can recover from a bad capture."""
import json
from pathlib import Path
import socket
import sys
import threading

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))


def test_one_loaded_model_handles_two_captures_and_a_rejection():
    import grasp_model_worker

    loads = []
    def load():
        seen = []
        loads.append(seen)
        def infer(argv):
            if argv == ['bad']:
                raise ValueError('bad capture')
            seen.append(argv)
        return {'yolo_grasp_infer.py': infer, 'held_object_detect.py': infer}

    client, server = socket.socketpair()
    with client, server, client.makefile('rwb') as peer:
        client.settimeout(3)
        child = threading.Thread(target=grasp_model_worker.serve, args=(server, load), daemon=True)
        child.start()
        assert json.loads(peer.readline()) == {'ok': True}
        for script, argv, ok in [('yolo_grasp_infer.py', ['first'], True),
                                 ('arbitrary.py', [], False),
                                 ('held_object_detect.py', ['bad'], False),
                                 ('held_object_detect.py', ['second'], True)]:
            peer.write(json.dumps(dict(script=script, argv=argv)).encode() + b'\n')
            peer.flush()
            assert json.loads(peer.readline())['ok'] == ok
        client.shutdown(socket.SHUT_WR)
        child.join(3)
    assert not child.is_alive()
    assert loads == [[['first'], ['second']]]


def test_failed_weight_load_is_reported_before_serving():
    import grasp_model_worker

    def load():
        raise RuntimeError('missing checkpoint')
    client, server = socket.socketpair()
    with client, server, client.makefile('rb') as peer:
        assert grasp_model_worker.serve(server, load) != 0
        assert json.loads(peer.readline()) == {'ok': False, 'error': 'RuntimeError: missing checkpoint'}


def test_cached_weights_cannot_be_mislabeled_after_replacement(tmp_path):
    from grasp_model_assets import ModelFiles

    weights = tmp_path/'checkpoint'
    weights.write_bytes(b'original')
    files = ModelFiles([weights])
    files.verify()
    weights.write_bytes(b'modified')
    import pytest
    with pytest.raises(ValueError, match='checkpoint'):
        files.verify()


def test_yolo_reuses_vocabulary_but_applies_requested_detection_thresholds(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import pytest
    import yolo_grasp_infer

    # A small saved config exercises the adapter without the private model environment.
    monkeypatch.setattr(yolo_grasp_infer, 'verify_checkout', lambda *args: None)
    base = {'yolo': {'custom_classes': ['cube']}, 'upstream_commit': 'fixed', 'text_encoder_file': 'local.ts'}
    model = yolo_grasp_infer.YoloModel.__new__(yolo_grasp_infer.YoloModel)
    model.upstream, model.config = tmp_path, base
    model.opts, model.files = {}, SimpleNamespace(verify=lambda: None)
    config = tmp_path/'config.json'
    config.write_text(json.dumps(base))
    assert model.request_settings(tmp_path, config)[1] == {'conf': .25, 'iou': .45}
    config.write_text(json.dumps(dict(base, detection={'conf_threshold': .75})))
    assert model.request_settings(tmp_path, config)[1] == {'conf': .75, 'iou': .45}
    config.write_text(json.dumps(dict(base, yolo={'custom_classes': ['bottle']})))
    with pytest.raises(ValueError):
        model.request_settings(tmp_path, config)


def test_identical_checkpoint_replacement_still_matches_loaded_model(tmp_path):
    from grasp_model_assets import ModelFiles

    path = tmp_path/'checkpoint'
    path.write_bytes(b'same model')
    files = ModelFiles([path])
    replacement = tmp_path/'replacement'
    replacement.write_bytes(b'same model')
    replacement.replace(path)
    files.verify()


@pytest.mark.parametrize('count', [0, 1, 2])
def test_printer_yolo_selects_one_above_bed_instance_without_an_obb(tmp_path, monkeypatch, count):
    from types import SimpleNamespace
    import numpy as np
    import yolo_grasp_infer
    from rebot_vr_mock.grasp_search import Region

    monkeypatch.setitem(sys.modules, 'cv2', SimpleNamespace(imwrite=lambda *_: True))
    y, x = np.mgrid[:20, :32]
    xyz = np.dstack((x * .001, y * .001, np.full(x.shape, .2)))
    camera = np.eye(4)
    camera[2, 3] = .1
    np.savez(tmp_path/'rgbd.npz', xyz=xyz, color=np.zeros_like(xyz, dtype=np.uint8), mask=x >= 0)
    (tmp_path/'registered-metadata.json').write_text(json.dumps(dict(
        world_camera=camera.tolist(), intrinsics=[150.,150.,16.,10.])))
    detections = [SimpleNamespace(mask=(x >= start) & (x < start+8), conf=.86, class_name='cube')
                  for start in [1, 19][:count]]
    cfg = json.loads((yolo_grasp_infer.ROOT/'config/yolo-grasp.json').read_text())
    model = SimpleNamespace(yolo=SimpleNamespace(detect_objects=lambda *_: (None, detections)),
                            ordinary=None, transforms=None, model=None, model_file='model', text_file='text',
                            files=SimpleNamespace(digests={'model':'m','text':'t'}),
                            request_settings=lambda *_:(cfg,cfg['yolo']))
    args = (tmp_path, tmp_path/'yolo', tmp_path, tmp_path, Region(.015,.010,0.,.25,surface='printer_right',z=.28))
    if count == 1:
        result = yolo_grasp_infer.infer(*args, model=model, instance_only=True)
        assert result['detected'] and result['confidence'] == .86
        assert np.array_equal(np.load(tmp_path/'yolo/target-mask.npy'), detections[0].mask)
    else:
        with pytest.raises(ValueError, match='one YOLO specimen'):
            yolo_grasp_infer.infer(*args, model=model, instance_only=True)
