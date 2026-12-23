"""Lifecycle tests never start ROS, access CAN, or enable motors."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
import json,time,sys
import pytest

@pytest.fixture
def cli():
    path=Path(__file__).parents[1]/'tools/physical.py'
    spec=importlib.util.spec_from_file_location('physical_cli',path)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    return m

def test_prepare_repairs_links_without_starting_a_second_teleop(cli,monkeypatch):
    calls=[]
    monkeypatch.setattr(cli,'matching_processes',lambda p:[99] if p.name=='hardware_sink.py' else [])
    for name in ('migrate_off_owner','close_stack','refresh_workspace','ensure_owner','ensure_graph','ensure_service','ensure_web','ensure_adapter','ensure_broker'):
        monkeypatch.setattr(cli,name,lambda name=name,**kw:calls.append(name),raising=False)
    monkeypatch.setattr(cli,'status',lambda:calls.append('status'))
    monkeypatch.setattr(cli,'standalone',lambda *args:calls.append(args))
    cli.prepare()
    assert calls==['migrate_off_owner','close_stack','refresh_workspace',('startup-reset','both'),'ensure_owner','ensure_graph','ensure_service','ensure_web','ensure_adapter','ensure_broker','status']

def test_existing_graph_not_restarted_with_torque_on(cli,monkeypatch):
    monkeypatch.setattr(cli,'container',lambda:{'State':{'Running':True}})
    monkeypatch.setattr(cli,'run',lambda *a,**k:pytest.fail('must reuse live graph'))
    cli.ensure_graph()

def test_absent_graph_refuses_restart_with_torque_on(cli,monkeypatch):
    monkeypatch.setattr(cli,'container',lambda:None)
    monkeypatch.setattr(cli,'owner_state',lambda:{'enabled':True,'fault':''},raising=False)
    monkeypatch.setattr(cli,'run',lambda *a,**k:pytest.fail('must not start graph'))
    with pytest.raises(RuntimeError,match='torque OFF'):cli.ensure_graph()


@pytest.mark.parametrize('age',[None,float('inf'),float('nan'),-1.,100.])
def test_graph_readiness_waits_for_a_fresh_numeric_reference_age(cli,monkeypatch,age):
    containers=iter([{'State':{'Running':False}},{'State':{'Running':True}},{'State':{'Running':True}}])
    state={'enabled':False,'fault':'','input_source':'direct','reference_age_ms':age}
    monkeypatch.setattr(cli,'container',lambda:next(containers))
    monkeypatch.setattr(cli,'owner_state',lambda:state)
    monkeypatch.setattr(cli,'run',lambda *a,**kw:None)
    def check(ready,*args,**kwargs):
        assert ready() is False
        state['reference_age_ms']=25.
        assert ready() is True
    monkeypatch.setattr(cli,'wait_ready',check)
    cli.ensure_graph()


def test_lerobot_graph_can_prepare_before_references_start(cli,monkeypatch):
    containers=iter([{'State':{'Running':False}},{'State':{'Running':True}}])
    monkeypatch.setattr(cli,'container',lambda:next(containers))
    monkeypatch.setattr(cli,'owner_state',lambda:{'enabled':False,'fault':'','input_source':'lerobot','reference_age_ms':None})
    monkeypatch.setattr(cli,'run',lambda *a,**kw:None)
    def check(ready,*args,**kwargs):
        assert ready() is True
    monkeypatch.setattr(cli,'wait_ready',check)
    cli.ensure_graph()

def test_stale_hardware_status_not_treated_as_current(cli,monkeypatch,tmp_path):
    p=tmp_path/'status.json';p.write_text(json.dumps({'timestamp':time.time()-30,'enabled':False}))
    monkeypatch.setattr(cli,'STATUS',p)
    with pytest.raises(RuntimeError,match='stale'):cli.owner_state()

def test_new_session_replaces_old_sockets_before_launch(cli,monkeypatch,tmp_path):
    calls=[]
    monkeypatch.setattr(cli,'STATUS',tmp_path/'status');monkeypatch.setattr(cli,'PID',tmp_path/'pid')
    monkeypatch.setattr(cli,'PYTHON',Path(sys.executable))
    monkeypatch.setattr(cli,'matching_processes',lambda p:[99] if p.name=='hardware_sink.py' else [])
    monkeypatch.setattr(cli,'owner_state',lambda:{'manual_enable':True,'side_schema':cli.SIDE_SCHEMA,'input_source':'lerobot'},raising=False)
    monkeypatch.setattr(cli,'close_owner',lambda:calls.append('close'))
    monkeypatch.setattr(cli,'spawn',lambda *a,**k:calls.append('spawn') or NS(pid=101))
    monkeypatch.setattr(cli,'wait_ready',lambda *a,**k:None)
    cli.ensure_owner()
    assert calls==['close','spawn']

def test_two_owners_rejected(cli,monkeypatch):
    monkeypatch.setattr(cli,'matching_processes',lambda p:[98,99] if p.name=='hardware_sink.py' else [])
    with pytest.raises(RuntimeError,match='Multiple'):cli.ensure_owner()


def test_cold_owner_command_requires_manual_enable(cli):
    cmd=cli.owner_command()
    assert 'hardware_sink.py' in cmd and '--manual-enable' in cmd and '--drive' in cmd
    assert 'hardware_vr.py' not in cmd and 'torque' not in cmd
    assert '--isolated-telemetry' in cmd


@pytest.mark.parametrize('command',['torque-on','torque-off','reset-errors','startup-reset'])
@pytest.mark.parametrize('arm',['left','right','both'])
def test_standalone_controls_share_live_gripper_reference(cli,monkeypatch,command,arm):
    import shlex
    calls=[]
    monkeypatch.setattr(cli,'matching_processes',lambda _:[])
    monkeypatch.setattr(cli,'run',lambda *args,**kw:calls.append(args))
    cli.standalone(command,arm)
    args=shlex.split(calls[0][-1].split(' && exec ',1)[1])
    assert '--status-file' in args
    assert args[args.index('--status-file')+1]==str(cli.STATUS)
    assert args[args.index('--command')+1]==command
    assert args[args.index('--arm')+1]==arm


@pytest.mark.parametrize('mode',['linear','quadratic'])
def test_owner_command_passes_interpolation_without_changing_the_input(cli,mode):
    import shlex
    from rebot_vr_mock.joint_interpolation import InterpolationConfig
    args=shlex.split(cli.owner_command(InterpolationConfig(mode,.04)).split(' && exec ',1)[1])
    assert args[args.index('--command-interpolation')+1]==mode
    assert args[args.index('--command-interpolation-duration-s')+1]=='0.04'
    assert args[args.index('--input-source')+1]=='lerobot'
    assert '--manual-enable' in args


def test_web_on_foreign_port_refused(cli,monkeypatch):
    monkeypatch.setattr(cli,'web_pids',lambda:[])
    monkeypatch.setattr(cli,'port_open',lambda port:True)
    with pytest.raises(RuntimeError,match='8766'):cli.ensure_web()


def test_existing_adapter_is_not_duplicated(cli,monkeypatch):
    monkeypatch.setattr(cli,'matching_processes',lambda p:[123])
    monkeypatch.setattr(cli,'spawn',lambda *a,**k:pytest.fail('duplicate SDK adapter'))
    cli.ensure_adapter()


def test_new_adapter_waits_for_backend_before_launch(cli,monkeypatch,tmp_path):
    calls=[]
    monkeypatch.setattr(cli,'matching_processes',lambda p:[])
    for attr in ('XR_PYTHON','SDK','TOKEN'):
        p=tmp_path/attr;p.write_text('test');monkeypatch.setattr(cli,attr,p)
    monkeypatch.setattr(cli,'XR_RUNTIME',tmp_path)
    monkeypatch.setattr(cli,'BRIDGE_LOG',tmp_path/'bridge.log')
    monkeypatch.setattr(cli,'wait_web_backend',lambda:calls.append('backend_ready'))
    def spawn(args,*a,**kw):
        calls.append('launch');assert '--url' in args
        return NS(pid=123,poll=lambda:None)
    monkeypatch.setattr(cli,'spawn',spawn)
    monkeypatch.setattr(cli,'wait_ready',lambda *a,**kw:calls.append('authenticated_hold'))
    cli.ensure_adapter()
    assert calls==['backend_ready','launch','authenticated_hold']


def test_media_command_never_enters_motor_lifecycle(cli,monkeypatch):
    calls=[]
    monkeypatch.setattr(cli.sys,'argv',['rebot-vr','media','start'])
    monkeypatch.setattr(cli,'start',lambda:pytest.fail('must not touch motors'))
    monkeypatch.setattr(cli,'stop',lambda:pytest.fail('must not touch motors'))
    monkeypatch.setattr(cli,'run',lambda *a,**k:calls.append(a))
    cli.main()
    assert calls[0][1].endswith('/tools/media.py')
    assert calls[0][2:]==('media','start')


def test_old_names_are_not_silently_attached_to_new_input(cli,monkeypatch):
    monkeypatch.setattr(cli,'matching_processes',lambda p:[99] if p.name=='hardware_sink.py' else [])
    monkeypatch.setattr(cli,'owner_state',lambda:{'manual_enable':True})
    monkeypatch.setattr(cli,'spawn',lambda *a,**k:pytest.fail('must not replace live owner'))
    with pytest.raises(RuntimeError,match='Side rename pending'):cli.ensure_owner()


def test_old_owner_cannot_receive_new_per_arm_torque_name(cli,monkeypatch):
    monkeypatch.setattr(cli,'matching_processes',lambda p:[99] if p==cli.OWNER else [])
    monkeypatch.setattr(cli,'owner_state',lambda:{'manual_enable':True})
    monkeypatch.setattr(cli,'run',lambda *a,**k:pytest.fail('must not issue ambiguous torque command'))
    with pytest.raises(RuntimeError,match='Side rename pending'):cli.torque('off','left')


@pytest.mark.parametrize('command,arm',[('torque-on','left'),('torque-off','both'),('reset-errors','right')])
def test_idle_manual_command_runs_foreground_once(cli,monkeypatch,command,arm):
    calls=[]
    monkeypatch.setattr(cli,'matching_processes',lambda p:[])
    monkeypatch.setattr(cli,'spawn',lambda *a,**k:pytest.fail('no background process'))
    monkeypatch.setattr(cli,'run',lambda *a,**k:calls.append(a))
    if command=='reset-errors':cli.reset_errors(arm)
    else:cli.torque(command.removeprefix('torque-'),arm)
    assert len(calls)==1
    assert '--command '+command in calls[0][-1] and '--arm '+arm in calls[0][-1]
    assert 'ros2 service call' not in calls[0][-1]


def test_start_launches_the_official_native_session_only(cli,monkeypatch):
    calls=[]
    monkeypatch.setattr(cli,'run',lambda *a,**k:calls.append(a))
    monkeypatch.setattr(cli,'prepare',lambda:pytest.fail('child prepares the core'))
    cli.start()
    assert calls==[(cli.sys.executable,str(cli.NATIVE),'start')]


def test_migration_refuses_to_terminate_torque_on_owner(cli,monkeypatch):
    monkeypatch.setattr(cli,'matching_processes',lambda p:[99])
    monkeypatch.setattr(cli,'owner_state',lambda:{'enabled':True})
    monkeypatch.setattr(cli,'terminate',lambda *a:pytest.fail('active motor owner'))
    with pytest.raises(RuntimeError,match='torque is ON'):cli.migrate_off_owner()

@pytest.mark.parametrize('existing_process',[False,True])
def test_broker_waits_for_listener_not_stale_socket_file(cli,monkeypatch,tmp_path,existing_process):
    import socket
    path=tmp_path/'broker.sock'
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as stale:
        stale.bind(str(path))
    monkeypatch.setattr(cli,'NATIVE_RUNTIME',tmp_path)
    monkeypatch.setattr(cli,'matching_processes',lambda p:[123] if existing_process else [])
    monkeypatch.setattr(cli,'spawn',lambda *a,**k:NS(pid=123,poll=lambda:None))
    checked=[]
    def wait(check,*args,**kwargs):
        assert not check(), 'A socket inode left by reboot is not a live broker'
        path.unlink()
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as server:
            server.bind(str(path));server.listen(1)
            assert check()
            conn,_=server.accept();conn.close()
        checked.append(True)
    monkeypatch.setattr(cli,'wait_ready',wait)
    cli.ensure_broker()
    assert checked==[True]


@pytest.mark.parametrize('keep_toolkit',[False,True])
def test_close_stack_closes_can_before_input_and_graph_without_torque_off(cli,monkeypatch,keep_toolkit):
    calls=[]
    monkeypatch.setattr(cli,'close_owner',lambda:calls.append('can'))
    monkeypatch.setattr(cli,'matching_processes',lambda p:[str(p)])
    monkeypatch.setattr(cli,'terminate',lambda p:calls.append(p[0]))
    monkeypatch.setattr(cli,'container',lambda:{'State':{'Running':True}})
    monkeypatch.setattr(cli,'run',lambda *a,**k:calls.append(a))
    cli.close_stack(keep_toolkit=keep_toolkit)
    expected=['can',str(cli.BRIDGE),str(cli.BROKER),('docker','stop','--time','15',cli.NAME)]
    if not keep_toolkit:expected.append(str(cli.SERVICE/'RoboticsServiceProcess'))
    assert calls==expected
    assert 'torque' not in repr(calls)


def test_failed_prepare_cleans_started_services(cli,monkeypatch):
    calls=[]
    monkeypatch.setattr(cli,'migrate_off_owner',lambda:None)
    monkeypatch.setattr(cli,'close_stack',lambda **kw:calls.append('cleanup'))
    monkeypatch.setattr(cli,'ensure_owner',lambda:None)
    def fail():raise RuntimeError('graph failed')
    monkeypatch.setattr(cli,'ensure_graph',fail)
    monkeypatch.setattr(cli,'refresh_workspace',lambda:calls.append('refresh'))
    monkeypatch.setattr(cli,'standalone',lambda *args:calls.append(args))
    with pytest.raises(RuntimeError,match='graph failed'):cli.prepare()
    assert calls==['cleanup','refresh',('startup-reset','both'),'cleanup']


def test_stop_waits_for_native_cleanup_before_closing_stack(cli,monkeypatch):
    from contextlib import nullcontext
    calls=[]
    monkeypatch.setattr(cli,'run',lambda *a,**kw:calls.append('native-stop'))
    monkeypatch.setattr(cli,'control_lock',nullcontext)
    monkeypatch.setattr(cli,'close_stack',lambda:calls.append('stack-close'))
    cli.stop()
    assert calls==['native-stop','stack-close']


def test_owner_close_failure_does_not_tear_down_dependencies(cli,monkeypatch):
    def fail():raise RuntimeError('owner still running')
    monkeypatch.setattr(cli,'close_owner',fail)
    monkeypatch.setattr(cli,'terminate',lambda *a:pytest.fail('must preserve inputs'))
    with pytest.raises(RuntimeError,match='owner still running'):cli.close_stack()


def test_refresh_builds_current_workspace_without_launching_control(cli,monkeypatch):
    calls=[]
    monkeypatch.setattr(cli,'run',lambda *a,**kw:calls.append((a,kw)))
    cli.refresh_workspace()
    args,kw=calls[0]
    assert args[:4]==('docker','run','--rm','--init')
    assert f'{cli.ROOT}:/workspace' in args
    assert '--network' in args and args[args.index('--network')+1]=='none'
    assert 'colcon build --symlink-install' in args[-1]
    assert 'ros2 launch' not in args[-1] and '--device' not in args


def test_owner_command_passes_explicit_physical_gripper_settings(cli):
    import shlex
    from rebot_vr_mock.hardware_gripper import GripperControlConfig
    args=shlex.split(cli.owner_command(gripper_control=GripperControlConfig(.8,4.,1.2)))
    assert args[args.index('--gripper-damping')+1]=='0.8'
    assert args[args.index('--gripper-moving-torque-limit')+1]=='4.0'
    assert args[args.index('--gripper-holding-torque-limit')+1]=='1.2'


def test_prepare_keeps_toolkit_and_passes_gripper_settings(cli,monkeypatch):
    from rebot_vr_mock.hardware_gripper import GripperControlConfig
    calls=[]
    for name in ('migrate_off_owner','refresh_workspace','ensure_graph','ensure_service','ensure_web','ensure_adapter','ensure_broker','status','standalone'):
        monkeypatch.setattr(cli,name,lambda *a,**kw:None)
    monkeypatch.setattr(cli,'close_stack',lambda **kw:calls.append(kw))
    monkeypatch.setattr(cli,'ensure_owner',lambda *a:calls.append(a))
    cfg=GripperControlConfig(.8,4.,1.2)
    cli.prepare(gripper_control=cfg)
    assert calls==[{'keep_toolkit':True},(None,cfg)]


def test_lerobot_cleanup_keeps_toolkit(cli,monkeypatch,tmp_path):
    calls=[]
    monkeypatch.setattr(cli,'RUNTIME',tmp_path)
    monkeypatch.setattr(cli.sys,'argv',['rebot-vr','_close-lerobot'])
    monkeypatch.setattr(cli,'close_stack',lambda **kw:calls.append(kw))
    cli.main()
    assert calls==[{'keep_toolkit':True}]
