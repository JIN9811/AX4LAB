from pathlib import Path

def test_work_paths_resolve_live_distribution_and_worktree(tmp_path):
    from rebot_vr_mock.object_preflight import workspace_work
    (tmp_path/'work/rs-observer').mkdir(parents=True)
    for path in ['outputs/rebot-vr-moveit','outputs/rebot-b601-rs-setup/vr-moveit','outputs/rebot-b601-rs-setup/worktrees/grasp-search/vr-moveit']:
        root=tmp_path/path;root.mkdir(parents=True,exist_ok=True)
        assert workspace_work(root,{})==tmp_path/'work'

def test_ready_never_hides_stale_feedback_or_fault():
    from rebot_vr_mock.object_preflight import hardware_readiness
    good={'timestamp':100,'enabled':True,'gravity_ready':True,'planning_support':True,'tracking':{},'side_schema':'operator_left_right_v2','raw':{'left':[0.]*7,'right':[0.]*7}}
    assert hardware_readiness(good,100.2)['ready']
    assert not hardware_readiness(good,102)['ready']
    assert not hardware_readiness(dict(good,fault='stale gravity'),100.2)['ready']
    assert not hardware_readiness(dict(good,planning_support=False),100.2)['ready']

def test_camera_presence_uses_sdk_serial_not_usb_descriptor(tmp_path,monkeypatch):
    import sys
    from rebot_vr_mock.object_preflight import available_camera_sides
    # D405 observed on hardware: USB descriptor 262723071369, SDK 262622274935.
    # The capture pipeline selects SDK serial_number, so presence must use it too.
    (tmp_path/'pyrealsense2.py').write_text("""
class camera_info:
    serial_number = 'serial_number'
class Device:
    def get_info(self,key):
        assert key == camera_info.serial_number
        return '262622274935'
class context:
    def query_devices(self): return [Device()]
""")
    monkeypatch.setenv('PYTHONPATH',str(tmp_path))
    assert available_camera_sides(camera_python=sys.executable)=={'left'}
    (tmp_path/'pyrealsense2.py').write_text("class context:\n    def query_devices(self): return []\n")
    assert available_camera_sides(camera_python=sys.executable)==set()
