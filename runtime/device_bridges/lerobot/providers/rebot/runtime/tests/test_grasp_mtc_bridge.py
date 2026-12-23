import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from grasp_model_pool import ModelPool, ModelError
from grasp_mtc_bridge import GraspMtcBridge, candidate_payload, CAMERA_SERIALS


def worker_command(tmp_path):
    path = tmp_path/'fake_worker.py'
    path.write_text("""import argparse,json,socket
p=argparse.ArgumentParser()
p.add_argument('--fd',type=int)
s=socket.socket(fileno=p.parse_args().fd).makefile('rwb',buffering=0)
s.write(b'{"ok":true}\\n')
for line in s:
    msg=json.loads(line)
    if 'crash' in msg['argv']: break
    s.write(json.dumps({'ok':'reject' not in msg['argv'],'error':'empty mask'}).encode()+b'\\n')
""")
    return [sys.executable, str(path)]


def test_model_lifecycle_reuse_failure_reload_and_cleanup(tmp_path):
    pool = ModelPool("graspnet", {"graspnet": worker_command(tmp_path)}, tmp_path/'log')
    def infer(*args):
        pool.infer("graspnet_infer.py", args, 1, lambda: False)
    try:
        with pytest.raises(RuntimeError, match='not loaded'):
            infer()
        pool.load()
        pid = pool.status()['models']['graspnet']['pid']
        for _ in range(2):
            pool.load()
            infer()
            assert pool.status()['models']['graspnet']['pid'] == pid
        with pytest.raises(ModelError, match='empty mask'):
            infer('reject')
        infer()
        with pytest.raises(RuntimeError, match='interrupted'):
            infer('crash')
        assert pool.status()['state'] == 'error'
        assert not Path(f'/proc/{pid}').exists()
        pool.load()
        pool.unload()
        pool.unload()
        assert pool.status()['state'] == 'unloaded'
    finally:
        pool.close()


def test_partial_load_releases_both_workers(tmp_path):
    cmd = worker_command(tmp_path)
    pool = ModelPool("yolo_foundationpose", {"yolo":cmd, "foundationpose":["/bin/false"]}, tmp_path/'log')
    with pytest.raises(RuntimeError, match="foundationpose"):
        pool.load()
    assert pool.status()['state'] == 'error'
    assert not any(model['loaded'] for model in pool.status()['models'].values())
    pool.close()


def test_hung_request_cancel_drops_only_resident_pool(tmp_path):
    cmd = worker_command(tmp_path)
    path = Path(cmd[1])
    path.write_text(path.read_text().replace("msg=json.loads(line)", "import time; time.sleep(5); msg=json.loads(line)"))
    pool = ModelPool("graspnet", {"graspnet": cmd}, tmp_path/'log')
    pool.load()
    abort = threading.Event()
    timer = threading.Timer(.1, abort.set)
    timer.start()
    try:
        with pytest.raises(RuntimeError, match='canceled'):
            pool.infer("graspnet_infer.py", [], 2, abort.is_set)
        assert pool.status()['models']['graspnet']['pid'] is None
    finally:
        pool.close()
        timer.join()


@pytest.fixture
def search():
    joints = {"right_joint1": .3}
    frame = {"meta":{"time":time.time(), "side":"right", "serial":CAMERA_SERIALS["right"]}}
    target=np.eye(4)
    pre=target.copy(); pre[2,3]=.08
    return SimpleNamespace(busy=False, recovery_required=False, side="right", mtc_run_id="abc",
        require_current_surface=lambda:None, check_pick_surface_scene=lambda:None,
        candidates=[(None,target,pre,joints.copy()) for _ in range(7)], capture_frames=[frame],
        display_candidate=3, state=lambda: ({},joints), candidate_backend="graspnet",
        a=SimpleNamespace(grasp_backend="graspnet"))


def test_export_keeps_selected_first_in_world_frame(search):
    result=json.loads(json.dumps(candidate_payload(search, 'right'), allow_nan=False))
    assert result['run_id']=='abc' and result['frame']=='world' and result['index']==3
    assert [c['index'] for c in result['candidates']]==[3,0,1,2,4]
    assert result['pregrasp']['position']==[0,0,.08]
    assert result['grasp']['orientation']==[0,0,0,1]


def test_export_rejects_wrong_arm_stale_joints_old_or_replayed_capture(search):
    with pytest.raises(ValueError):
        candidate_payload(search, 'left')
    search.state()[1]['right_joint1']+=.03
    with pytest.raises(ValueError,match='moved'):
        candidate_payload(search, 'right')
    search.state()[1]['right_joint1']-=.03
    search.capture_frames[0]['meta']['time']-=121
    with pytest.raises(ValueError,match='expired'):
        candidate_payload(search, 'right')
    search.mtc_run_id=None
    with pytest.raises(ValueError,match='completed detection'):
        candidate_payload(search, 'right')


def test_mtc_detect_waits_for_this_capture_and_rejects_empty_output(search):
    from grasp_mtc_bridge import GraspMtcBridge
    search.lock = threading.RLock()
    def capture(op, side):
        assert (op, side) == ('mtc_capture', 'right')
        search.phase = 'CAPTURE'
        search.mtc_run_id = None
        def finish():
            search.phase = 'FOUND'
            search.mtc_run_id = 'new-camera-run'
        search.worker = threading.Thread(target=finish)
        search.worker.start()
        return True, 'accepted'
    search.command = capture
    assert GraspMtcBridge.detect_for_mtc(search, 'right')['run_id'] == 'new-camera-run'
    search.candidates = []
    with pytest.raises(ValueError, match='No fresh'):
        GraspMtcBridge.detect_for_mtc(search, 'right')


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("backend", ["graspnet", "yolo_obb", "yolo_foundationpose"])
def test_explicit_detect_service_requests_only_its_source(side, backend):
    calls, callbacks = [], {}
    node = SimpleNamespace(
        search_services=[], models=SimpleNamespace(commands={}),
        create_service=lambda _, name, cb, **kw: callbacks.setdefault(name, cb),
        detect_for_mtc=lambda arm, source=None: calls.append((arm, source)) or {"backend": source},
    )
    GraspMtcBridge.init_grasp_services(node, None)
    response = callbacks[f"/grasp_search/{side}/mtc_detect/{backend}"](None, SimpleNamespace())
    assert response.success and json.loads(response.message) == {"backend": backend}
    assert calls == [(side, backend)]


def test_explicit_detect_requires_matching_provenance_and_cannot_feed_legacy_execution(search):
    search.lock = threading.RLock()
    search.state = lambda: ({"tracking": {"left": False, "right": False}}, {"right_joint1": .3})

    def capture(op, side, *, backend):
        assert (op, side) == ("mtc_capture", "right")
        search.phase = "CAPTURE"

        def finish():
            search.phase = "FOUND"
            search.mtc_run_id = "one-view"
            search.candidate_backend = "yolo_obb"
            search.mtc_plan_only = True

        search.worker = threading.Thread(target=finish)
        search.worker.start()
        return True, "accepted"

    search.command = capture
    found = GraspMtcBridge.detect_for_mtc(search, "right", "yolo_obb")
    assert (found["run_id"], found["backend"]) == ("one-view", "yolo_obb")
    assert search.a.grasp_backend == "graspnet"
    with pytest.raises(ValueError, match="backend"):
        GraspMtcBridge.detect_for_mtc(search, "right", "yolo_foundationpose")
    with pytest.raises(ValueError, match="plan"):
        GraspMtcBridge.candidate_for_mtc(search, "right")


@pytest.fixture
def vision_worker(monkeypatch, tmp_path):
    import grasp_search
    import rebot_vr_mock.foundation_grasp as foundation
    from unittest.mock import Mock
    from types import MethodType

    status_file = tmp_path / "hardware.json"
    status = {"timestamp": time.time(), "enabled": False, "gravity_ready": False,
              "side_schema": "operator_left_right_v2", "raw": {"left": [0.] * 7, "right": [0.] * 7},
              "tracking": {"left": False, "right": False}}
    status_file.write_text(json.dumps(status))
    config = tmp_path / "model.json"
    config.write_text("{}")
    xyz = np.mgrid[:7, :7].transpose(1, 2, 0) * .002
    xyz = np.dstack((xyz, np.full((7, 7), .2)))
    mask = np.ones((7, 7), dtype=bool)
    joints = {"right_joint1": 0.}
    candidate = dict(grasp=np.r_[.9, .04, np.zeros(15)].tolist(),
                     target=np.eye(4).tolist(), pre=np.eye(4).tolist())
    capture = Mock()
    wrist = Mock(capture=capture)
    open_wrist = Mock(return_value=wrist)
    cameras = SimpleNamespace(open_session=open_wrist, finish_session=lambda session:session.close())
    monkeypatch.setattr(grasp_search, "register_capture", lambda xyz, rgb, mask, meta, region: meta)
    monkeypatch.setattr(grasp_search, "MenuHandler", Mock())
    monkeypatch.setattr(foundation, "load_result", lambda *args: {
        "geometry": {}, "object_world": np.eye(4).tolist(), "target_depth_coverage_within_5mm": .9,
        "overlapping_depth_residual_mm": [],
    })

    def read_camera(side, args, timeout, canceled):
        assert side == "right"
        output = Path(args[args.index("--output") + 1])
        output.mkdir()
        np.savez(output / "rgbd.npz", xyz=xyz, color=np.zeros((*mask.shape, 3), dtype=np.uint8), mask=mask)
        (output / "metadata.json").write_text(json.dumps({
            "side": "right", "serial": CAMERA_SERIALS["right"], "joints": joints,
            "time": time.time(), "world_camera": np.eye(4).tolist(), "table_registration": {},
        }))

    def run_model(script, args, timeout, canceled):
        if script == "graspnet_infer.py":
            output = Path(args[args.index("--capture") + 1])
            grasp = np.r_[.9,.025,.02,.015,np.eye(3).ravel(),[-.009,.006,.2],-1]
            np.save(output/"grasps.npy", [grasp])
            return
        output = Path(args[args.index("--output") + 1])
        output.mkdir()
        (output / "candidates.json").write_text(json.dumps([candidate]))
        if script == "yolo_grasp_infer.py":
            np.save(output / "target-mask.npy", mask)
            (output / "detection.json").write_text('{"detected":true}')

    capture.side_effect = read_camera
    models = {name: {"state": "ready"} for name in ("graspnet", "yolo", "foundationpose")}
    pool = SimpleNamespace(status=lambda: {"state": "unloaded", "models": models},
                           backend="graspnet", infer=Mock(side_effect=run_model),
                           load=Mock(side_effect=lambda name:models[name].update(state='ready')))
    node = SimpleNamespace(
        a=SimpleNamespace(output=tmp_path, grasp_backend="graspnet", runtime=tmp_path, status=status_file,
                          yolo_runtime=tmp_path, foundation_runtime=tmp_path, yolo_upstream=tmp_path,
                          yolo_config=config, foundation_config=config),
        region=grasp_search.Region(), lock=threading.RLock(), publish_lock=threading.Lock(),
        stop_event=threading.Event(), busy=False, model_change=None, recovery_required=False,
        side="right", other="left", moving=False, goal=None, models=pool, candidates=[], camera_controls=cameras,
        select_arm=Mock(), check_pick_surface_scene=Mock(), require_current_surface=Mock(),
        execute=Mock(), pick_world_object=Mock(), assert_scan_empty=Mock(),
        get_logger=Mock(), log=Mock(), publish=Mock(), server=Mock(), publish_capture=Mock(),
    )
    for name in ("state", "command", "run", "run_mtc_vision", "capture", "add_capture",
                 "clear_candidates", "infer_fused", "subprocess"):
        setattr(node, name, MethodType(getattr(grasp_search.Search, name), node))
    return node, open_wrist, wrist, status


@pytest.mark.parametrize("backend, scripts", [
    ("yolo_obb", ["yolo_grasp_infer.py"]),
    ("yolo_foundationpose", ["yolo_grasp_infer.py", "foundationpose_infer.py"]),
])
def test_explicit_detect_captures_once_with_torque_off(vision_worker, backend, scripts):
    node, open_wrist, wrist, _ = vision_worker
    payload = GraspMtcBridge.detect_for_mtc(node, "right", backend)
    assert payload["backend"] == backend
    assert payload["run_id"] == node.run_dir.name and len(payload["candidates"]) == 1
    assert json.loads((node.run_dir / "manifest.json").read_text())["grasp_backend"] == backend
    assert node.a.grasp_backend == node.models.backend == "graspnet"
    open_wrist.assert_called_once()
    assert open_wrist.call_args.args[0] == ("right",)
    wrist.capture.assert_called_once()
    wrist.close.assert_called_once()
    node.assert_scan_empty.assert_called_once()
    assert [call.args[0] for call in node.models.infer.call_args_list] == scripts
    node.execute.assert_not_called()
    node.pick_world_object.assert_not_called()


def test_explicit_graspnet_on_printer_exports_measured_world_tcp_without_stl(vision_worker):
    from rebot_vr_mock.grasp_search import Region
    from unittest.mock import Mock
    node, _, wrist, _ = vision_worker
    node.models.backend = node.a.grasp_backend = 'yolo_foundationpose'
    node.region = Region(.006, .006, 0., .256, z=.18, surface='printer_right')
    node.refresh_search_surface = Mock()
    node.models.status()["models"]["foundationpose"]["state"] = "unloaded"
    payload = GraspMtcBridge.detect_for_mtc(node, "right", "graspnet")
    assert payload["backend"] == "graspnet" and payload["frame"] == "world"
    assert payload["grasp"]["position"] == pytest.approx([.006,.006,.2])
    assert node.a.grasp_backend == node.models.backend == "yolo_foundationpose"
    assert [call.args[0] for call in node.models.infer.call_args_list] == ["graspnet_infer.py"]
    assert json.loads((node.run_dir/'view-0/detection.json').read_text())['detector'] == 'printer_bed_depth'
    wrist.capture.assert_called_once()
    node.execute.assert_not_called()
    node.pick_world_object.assert_not_called()


def test_explicit_detect_loads_only_missing_models_before_camera_and_keeps_feedback_checks(vision_worker):
    node, open_wrist, _, status = vision_worker
    node.models.status()["models"]["foundationpose"]["state"] = "unloaded"
    def load(name):
        open_wrist.assert_not_called()
        node.models.status()['models'][name]['state']='ready'
    node.models.load.side_effect=load
    assert GraspMtcBridge.detect_for_mtc(node, "right", "yolo_foundationpose")['backend']=='yolo_foundationpose'
    node.models.load.assert_called_once_with('foundationpose')
    assert GraspMtcBridge.detect_for_mtc(node, "right", "yolo_obb")["backend"] == "yolo_obb"
    open_wrist.reset_mock()
    status["tracking"]["left"] = True
    node.a.status.write_text(json.dumps(status))
    with pytest.raises(RuntimeError, match="Stationary"):
        GraspMtcBridge.detect_for_mtc(node, "right", "yolo_obb")
    status["timestamp"] = time.time() - 2.
    node.a.status.write_text(json.dumps(status))
    with pytest.raises(RuntimeError, match="stale"):
        GraspMtcBridge.detect_for_mtc(node, "right", "yolo_obb")
    open_wrist.assert_not_called()

def test_detection_reuses_loaded_model_without_reload(vision_worker):
    node, _, _, _ = vision_worker
    GraspMtcBridge.detect_for_mtc(node, 'right', 'yolo_obb')
    node.models.load.assert_not_called()

def test_failed_task_model_load_reports_error_before_camera_or_motion(vision_worker):
    node, open_wrist, _, _ = vision_worker
    node.models.status()['models']['graspnet']['state']='unloaded'
    node.models.load.side_effect=RuntimeError('Could not load graspnet: worker exited')
    with pytest.raises(RuntimeError,match='Could not load graspnet'):
        GraspMtcBridge.detect_for_mtc(node,'right','graspnet')
    node.models.load.assert_called_once_with('graspnet')
    open_wrist.assert_not_called();node.execute.assert_not_called()
    assert not node.busy

def test_stop_during_task_model_load_never_opens_camera_or_moves(vision_worker):
    node, open_wrist, _, _ = vision_worker
    node.models.status()['models']['graspnet']['state']='unloaded'
    node.models.load.side_effect=lambda name:node.stop_event.set()
    with pytest.raises(RuntimeError,match='Canceled'):
        GraspMtcBridge.detect_for_mtc(node,'right','graspnet')
    open_wrist.assert_not_called();node.execute.assert_not_called()

def test_preload_while_recovery_pending_does_not_clear_recovery_or_start_motion(tmp_path):
    pool=ModelPool('graspnet',{'graspnet':worker_command(tmp_path)},tmp_path/'log')
    node=SimpleNamespace(lock=threading.RLock(),models=pool,busy=False,model_change=None,recovery_required=True)
    try:
        assert GraspMtcBridge.control_models(node,'load')['state']=='ready'
        assert node.recovery_required and not node.busy
    finally:pool.close()

@pytest.mark.parametrize('source,destination,operation,needs_models',[
    ('table','utm_platen','run',True),('printer_left','held_home','run',True),
    ('held','utm_platen','run',False),('printer_left','held_home','plan',False),
])
def test_transfer_prepares_missing_models_only_before_the_existing_route(vision_worker,monkeypatch,source,destination,operation,needs_models):
    import grasp_search
    from types import MethodType
    node, open_wrist, _, status=vision_worker
    status.update(enabled=True,gravity_ready=True);node.a.status.write_text(json.dumps(status))
    node.run_transfer_job=MethodType(grasp_search.Search.run_transfer_job,node)
    node.models.status()['models']['graspnet']['state']='unloaded'
    def load(name):
        open_wrist.assert_not_called()
        node.models.status()['models'][name]['state']='ready'
    node.models.load.side_effect=load
    reached=[]
    def route(n,job):
        if needs_models:assert n.models.status()['models']['graspnet']['state']=='ready'
        reached.append(job);n.phase='SUCCEEDED'
    monkeypatch.setattr(grasp_search,'run_transfer',route)
    job=dict(source=source,destination=destination,operation=operation,side='left',vision_backend='graspnet',phase='QUEUED',detail='queued',busy=True)
    accepted,reason=node.command('mtc_transfer_'+operation,transfer=job)
    assert accepted,reason
    node.worker.join(timeout=2)
    assert reached==[job] and node.phase=='SUCCEEDED'
    assert node.models.load.call_count==int(needs_models)


def test_foundationpose_never_exports_obb_candidates(vision_worker):
    node, _, _, _ = vision_worker
    infer = node.models.infer.side_effect

    def no_detection(script, args, timeout, canceled):
        infer(script, args, timeout, canceled)
        output = Path(args[args.index("--output") + 1])
        (output / "detection.json").write_text('{"detected":false}')

    node.models.infer.side_effect = no_detection
    with pytest.raises(RuntimeError, match="0 candidates"):
        GraspMtcBridge.detect_for_mtc(node, "right", "yolo_foundationpose")
    assert [call.args[0] for call in node.models.infer.call_args_list] == ["yolo_grasp_infer.py"]


def test_explicit_detect_releases_busy_after_setup_failure(vision_worker):
    node, open_wrist, _, status = vision_worker
    node.busy = True
    with pytest.raises(RuntimeError, match="busy"):
        GraspMtcBridge.detect_for_mtc(node, "right", "yolo_obb")
    node.busy = False
    node.a.yolo_config.unlink()
    with pytest.raises(RuntimeError, match="model.json"):
        GraspMtcBridge.detect_for_mtc(node, "right", "yolo_obb")
    open_wrist.assert_not_called()
    assert not node.busy
    node.a.yolo_config.write_text("{}")
    status["timestamp"] = time.time()
    node.a.status.write_text(json.dumps(status))
    assert GraspMtcBridge.detect_for_mtc(node, "right", "yolo_obb")["backend"] == "yolo_obb"


def test_alias_load_waits_for_current_load_and_status_remains_nonblocking(tmp_path):
    from grasp_mtc_bridge import GraspMtcBridge
    command = worker_command(tmp_path)
    path = Path(command[1])
    path.write_text(path.read_text().replace("s.write(b'", "import time; time.sleep(.2); s.write(b'", 1))
    pool = ModelPool("graspnet", {"graspnet":command}, tmp_path/'log')
    node = SimpleNamespace(lock=threading.RLock(), models=pool, busy=False, model_change=None)
    control = lambda op: GraspMtcBridge.control_models(node, op)
    results = []
    loader = threading.Thread(target=lambda: results.append(control('load')))
    loader.start()
    try:
        deadline=time.monotonic()+2
        while pool.status()['state']!='loading' and time.monotonic()<deadline:
            time.sleep(.01)
        assert control('status')['state']=='loading'
        with pytest.raises(RuntimeError,match='in progress'):
            control('unload')
        duplicate = control('load')
        loader.join(timeout=3)
        assert duplicate == results[0] and duplicate['state']=='ready'
        assert control('unload')['state']=='unloaded'
    finally:
        pool.close()


def test_backend_selection_invalidates_previous_captures_without_reloading_models(tmp_path):
    from grasp_mtc_bridge import GraspMtcBridge
    from unittest.mock import Mock
    from grasp_model_pool import BACKENDS
    cmd = worker_command(tmp_path)
    commands = {name: cmd for names in BACKENDS.values() for name in names}
    pool = ModelPool('yolo_obb', commands, tmp_path/'log')
    node = SimpleNamespace(a=SimpleNamespace(grasp_backend='yolo_obb'), lock=threading.RLock(),
                           busy=False, model_change=None, models=pool, mtc_run_id='old',
                           check_model_attachment=Mock(), gate=Mock(), clear_candidates=Mock())
    try:
        pool.load('graspnet')
        pid = pool.status()['models']['graspnet']['pid']
        result = GraspMtcBridge.control_models(node, 'backend', 'graspnet')
        assert node.a.grasp_backend == result['backend'] == 'graspnet'
        assert result['models']['graspnet']['pid'] == pid and result['state'] == 'ready'
        node.clear_candidates.assert_called_once()
        node.check_model_attachment.assert_called_once()
        assert node.capture_frames == [] and not node.busy
        node.check_model_attachment.side_effect = RuntimeError('specimen held')
        with pytest.raises(RuntimeError, match='specimen held'):
            GraspMtcBridge.control_models(node, 'backend', 'yolo_obb')
        assert node.a.grasp_backend == pool.backend == 'graspnet'
    finally:
        pool.close()


def test_export_invalidated_when_selected_surface_moves(search):
    def moved():
        raise RuntimeError("Selected printer bed height has changed")
    search.require_current_surface = moved
    with pytest.raises(RuntimeError, match="bed height"):
        candidate_payload(search, 'right')


def test_camera_arm_selection_does_not_block_ros_callbacks_with_command_lock(vision_worker):
    node, _, _, _ = vision_worker
    responses=[]
    def select(side):
        complete=threading.Event()
        def respond():
            with node.lock:
                complete.set()
        thread=threading.Thread(target=respond)
        responses.append(thread);thread.start()
        if not complete.wait(.5):
            raise RuntimeError('ROS response blocked by command lock')
    node.select_arm=select
    try:
        payload=GraspMtcBridge.detect_for_mtc(node, 'right', 'yolo_obb')
        assert payload['arm']=='right'
    finally:
        for thread in responses:
            thread.join(timeout=1)


def test_candidate_export_does_not_request_scene_again_under_service_lock(search):
    search.check_pick_surface_scene=lambda:pytest.fail('Candidate export repeated a blocking scene query')
    assert candidate_payload(search, 'right')['arm']=='right'
