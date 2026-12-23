import json
import socket
import threading
from types import SimpleNamespace
import pytest
from lerobot_teleoperator_quest3.runtime import Session


@pytest.mark.parametrize('enabled',[True,False])
def test_connect_ready_waits_for_measured_hold_service_ack(tmp_path,monkeypatch,enabled):
    session=Session(tmp_path);events=[]
    def rpc(req):
        events.append(req['op'])
        return {'hardware':{'fault':''}}
    def run(args,**kwargs):
        assert session.ready is False
        assert args==['/usr/bin/python3',str(tmp_path/'tools/physical.py'),'torque','on','--arm','both']
        assert kwargs['check'] is True and kwargs['timeout']==15
        events.append('torque-on')
    monkeypatch.setattr(session,'rpc',rpc)
    monkeypatch.setattr(session,'report',lambda force=False:events.append(('ready',session.ready)))
    monkeypatch.setattr('lerobot_teleoperator_quest3.runtime.subprocess.run',run)
    session.finish_connect(enabled)
    assert events==(['synchronize','status','torque-on','synchronize','activate',('ready',True)] if enabled else ['synchronize','activate',('ready',True)])


@pytest.mark.parametrize('enabled',[True,False])
def test_failed_pose_sync_never_enables_or_reports_ready(tmp_path,monkeypatch,enabled):
    session=Session(tmp_path)
    def rpc(req):
        if req['op']=='synchronize':raise RuntimeError('virtual joints did not reach measured pose')
        return {'hardware':{'fault':''}}
    monkeypatch.setattr(session,'rpc',rpc)
    monkeypatch.setattr(session,'report',lambda **kw:pytest.fail('not synchronized'))
    monkeypatch.setattr('lerobot_teleoperator_quest3.runtime.subprocess.run',
                        lambda *a,**kw:pytest.fail('must not enable motors'))
    with pytest.raises(RuntimeError,match='virtual joints'):session.finish_connect(enabled)
    assert not session.ready


@pytest.mark.parametrize('failure',['fault','service_error','timeout'])
def test_failed_enable_is_not_ready_and_never_retries_or_releases(tmp_path,monkeypatch,failure):
    import subprocess
    session=Session(tmp_path);commands=[]
    monkeypatch.setattr(session,'rpc',lambda req:{'hardware':{'fault':'motor fault' if failure=='fault' else ''}})
    monkeypatch.setattr(session,'report',lambda **kw:pytest.fail('startup must not report ready'))
    def run(args,**kwargs):
        commands.append(args)
        if failure=='timeout':raise subprocess.TimeoutExpired(args,15)
        raise subprocess.CalledProcessError(1,args)
    monkeypatch.setattr('lerobot_teleoperator_quest3.runtime.subprocess.run',run)
    with pytest.raises((RuntimeError,subprocess.SubprocessError)):session.finish_connect()
    assert not session.ready
    assert len(commands)==(0 if failure=='fault' else 1)
    assert all(c[-4:]==['torque','on','--arm','both'] for c in commands)


@pytest.mark.parametrize('custom_gripper',[False,True])
@pytest.mark.parametrize('mode',['none','linear','quadratic'])
def test_local_session_waits_for_discovery_and_holds_on_close(tmp_path,monkeypatch,mode,custom_gripper):
    from rebot_vr_mock.hardware_gripper import GripperControlConfig
    from rebot_vr_mock.joint_interpolation import InterpolationConfig
    root=tmp_path/'outputs'/'vr';(root/'config').mkdir(parents=True)
    (root/'config/media.json').write_text('{}')
    s=Session(root);s.runtime.mkdir(parents=True)
    s.configure_interpolation(InterpolationConfig(mode,.04))
    if custom_gripper:s.configure_gripper_control(GripperControlConfig(.8,4.,1.2))
    server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    server.bind(str(s.runtime/'broker.sock'));server.listen(1)
    calls=[]
    def serve():
        conn,_=server.accept()
        with conn:
            reader=conn.makefile('rb')
            for line in reader:
                req=json.loads(line);calls.append(req['op'])
                response=({'ok':False,'error':'motor owner status missing/stale'} if len(calls)<3
                          else {'ok':True,'result':{}})
                conn.sendall(json.dumps(response).encode()+b'\n')
            reader.close()
    thread=threading.Thread(target=serve,daemon=True);thread.start()
    commands=[]
    monkeypatch.setattr('lerobot_teleoperator_quest3.runtime.subprocess.run',lambda args,**kw:commands.append(args))
    try:
        s.attach();assert s.refs==1
        second=Session(root)
        with pytest.raises(RuntimeError,match='already owns'):second.attach()
        s.detach();thread.join(2)
        assert calls==['status','status','status','hold']
        assert not thread.is_alive()
        assert commands[0][:3]==['/usr/bin/python3',str(root/'tools/physical.py'),'_prepare-lerobot']
        assert commands[0][3:]==([] if mode=='none' else [
            '--command-interpolation',mode,'--command-interpolation-duration-s','0.04'])+(
                ['--gripper-damping','0.8','--gripper-moving-torque-limit','4.0','--gripper-holding-torque-limit','1.2'] if custom_gripper else [])
    finally:server.close()


def test_interpolation_cannot_change_under_an_attached_leader(tmp_path):
    from rebot_vr_mock.joint_interpolation import InterpolationConfig
    s=Session(tmp_path);s.refs=1
    with pytest.raises(RuntimeError,match='before connecting'):
        s.configure_interpolation(InterpolationConfig('quadratic',.04))
    assert s.interpolation.mode=='none'


def test_preparation_failure_releases_native_session_lock(tmp_path,monkeypatch):
    root=tmp_path/'outputs'/'vr';(root/'config').mkdir(parents=True)
    (root/'config/media.json').write_text('{}')
    def fail(*a,**kw):raise RuntimeError('prepare failed')
    monkeypatch.setattr('lerobot_teleoperator_quest3.runtime.subprocess.run',fail)
    for _ in range(2):
        session=Session(root)
        with pytest.raises(RuntimeError,match='prepare failed'):session.attach()
        assert session.lock is None and session.sock is None


def test_incomplete_camera_teardown_keeps_ownership_until_workers_finish(tmp_path):
    root=tmp_path/'outputs'/'vr';(root/'config').mkdir(parents=True)
    (root/'config/media.json').write_text('{}')
    session=Session(root);calls=[];pending=[True]
    def close_camera():
        calls.append('camera')
        if pending[0]:raise RuntimeError('pipeline still running')
    session.video=SimpleNamespace(close=lambda:calls.append('video'))
    session.capture=SimpleNamespace(close=close_camera)
    session.camera_lock=SimpleNamespace(close=lambda:calls.append('unlock'))
    with pytest.raises(RuntimeError,match='ownership retained'):session.stop_video()
    assert calls==['video','camera'] and session.camera_lock is not None
    pending[0]=False;session.stop_video()
    assert calls==['video','camera','camera','unlock']
    assert session.camera_lock is None


def test_video_close_failure_still_attempts_camera_cleanup(tmp_path):
    root=tmp_path/'outputs'/'vr';(root/'config').mkdir(parents=True)
    (root/'config/media.json').write_text('{}')
    session=Session(root);calls=[]
    def close_video():raise RuntimeError('video close failed')
    session.video=SimpleNamespace(close=close_video)
    session.capture=SimpleNamespace(close=lambda:calls.append('camera'))
    session.camera_lock=SimpleNamespace(close=lambda:calls.append('unlock'))
    with pytest.raises(RuntimeError,match='video close failed'):session.stop_video()
    assert calls==['camera'] and session.capture is None
    assert session.camera_lock is not None


def test_final_detach_stops_owner_before_releasing_session_lock(tmp_path,monkeypatch):
    s=Session(tmp_path);s.runtime.mkdir(parents=True,exist_ok=True)
    events=[];s.refs=2
    s.lock=SimpleNamespace(close=lambda:events.append('unlock'))
    def run(args,**kwargs):
        assert s.lock is not None
        assert args[-1]=='_close-lerobot'
        events.append('close-owner')
    monkeypatch.setattr('lerobot_teleoperator_quest3.runtime.subprocess.run',run)
    s.detach();assert events==[]
    s.detach();assert events==['close-owner','unlock']


def test_failed_owner_cleanup_still_releases_lock_for_owner_watchdog(tmp_path,monkeypatch):
    s=Session(tmp_path);s.runtime.mkdir(parents=True,exist_ok=True);s.refs=1
    events=[];s.lock=SimpleNamespace(close=lambda:events.append('unlock'))
    def fail(*a,**kw):raise RuntimeError('close failed')
    monkeypatch.setattr('lerobot_teleoperator_quest3.runtime.subprocess.run',fail)
    with pytest.raises(RuntimeError,match='close failed'):s.detach()
    assert events==['unlock'] and s.lock is None


def test_activation_seeds_virtual_pose_from_post_enable_measurement(tmp_path,monkeypatch):
    """A HOLD enable may settle the arm; do not activate a pre-enable seed."""
    session=Session(tmp_path)
    measured=[.2,.3,.2,.1,.2,.1];virtual=[]
    def rpc(req):
        if req['op']=='status':return {'hardware':{'fault':''}}
        if req['op']=='synchronize':virtual[:]=measured
        if req['op']=='activate':
            assert virtual==measured, 'activation uses the pose captured before torque HOLD'
        return {}
    def enable(*args,**kwargs):measured[3]+=.02
    monkeypatch.setattr(session,'rpc',rpc)
    monkeypatch.setattr(session,'report',lambda **kw:None)
    monkeypatch.setattr('lerobot_teleoperator_quest3.runtime.subprocess.run',enable)
    session.finish_connect(True)
    assert session.ready and virtual==measured


def test_post_enable_sync_failure_never_activates_or_releases_torque(tmp_path,monkeypatch):
    session=Session(tmp_path);calls=[]
    def rpc(req):
        calls.append(req['op'])
        if calls.count('synchronize')==2:raise RuntimeError('post-enable sync failed')
        return {'hardware':{'fault':''}}
    monkeypatch.setattr(session,'rpc',rpc)
    monkeypatch.setattr(session,'report',lambda **kw:pytest.fail('not ready'))
    commands=[]
    monkeypatch.setattr('lerobot_teleoperator_quest3.runtime.subprocess.run',lambda args,**kw:commands.append(args))
    with pytest.raises(RuntimeError,match='post-enable'):session.finish_connect(True)
    assert not session.ready and 'activate' not in calls
    assert len(commands)==1 and commands[0][-4:]==['torque','on','--arm','both']
