import json
import numpy as np
import pytest
from lerobot.teleoperators.utils import make_teleoperator_from_config
from lerobot.robots.utils import make_robot_from_config
from lerobot_teleoperator_quest3 import Quest3Config, RebotVRConfig
from lerobot_teleoperator_quest3 import devices
from rebot_vr_mock.lerobot_contract import ACTION_NAMES


class Session:
    def __init__(self):self.calls=[];self.ticket=None;self.references=0
    def configure_gripper_control(self,config):self.gripper_control=config
    def configure_interpolation(self,config):self.interpolation=config
    def attach(self):self.references+=1
    def detach(self):self.references-=1
    def rpc(self,req):
        self.calls.append(req)
        if req['op']=='action':return {'ticket':'source-frame','action':dict.fromkeys(ACTION_NAMES,.01)}
        if req['op']=='send':return {'action':req['action']}
        return {'observation':dict.fromkeys(ACTION_NAMES,.02)}
    def start_video(self,config):self.calls.append({'op':'video-start','config':config})
    def finish_connect(self,enable_torque=True):self.calls.append({'op':'connect-ready','enable_torque':enable_torque})
    def stop_video(self):self.calls.append({'op':'video-stop'})
    def frames(self):return {'front':np.zeros((504,896,3),np.uint8),'front_depth':np.ones((504,896,1),np.float32)}
    def report(self):pass


def pair(monkeypatch):
    session=Session();monkeypatch.setattr(devices,'get_session',lambda root:session)
    leader=make_teleoperator_from_config(Quest3Config(id='quest'))
    robot=make_robot_from_config(RebotVRConfig(id='vr'))
    return session,leader,robot


def test_registered_devices_relay_explicit_action_and_ticket(monkeypatch):
    session,leader,robot=pair(monkeypatch)
    leader.connect();robot.connect()
    action=leader.get_action();sent=robot.send_action(action)
    assert sent==action
    assert session.calls[-1]=={'op':'send','ticket':'source-frame','action':action}
    obs=robot.get_observation()
    assert obs['front'].shape==(504,896,3)
    assert obs['front_depth'].dtype==np.float32
    assert obs['left_joint1.pos']==.02
    leader.disconnect();robot.disconnect()
    assert session.references==0
    assert not any(c.get('op')=='torque-off' for c in session.calls)


def test_robot_connect_enables_once_after_camera_ready_but_leader_alone_does_not(monkeypatch):
    session,leader,robot=pair(monkeypatch)
    leader.connect()
    assert session.calls==[{'op':'translation_scale','value':1.0}]
    robot.connect();robot.connect()
    assert [c['op'] for c in session.calls]==['translation_scale','video-start','connect-ready']
    assert session.calls[-1]['enable_torque'] is True
    robot.disconnect();leader.disconnect()
    assert [c['op'] for c in session.calls]==['translation_scale','video-start','connect-ready','video-stop']


def test_observation_only_connect_can_skip_torque_enable(monkeypatch):
    session,_,_=pair(monkeypatch)
    robot=make_robot_from_config(RebotVRConfig(enable_torque_on_connect=False))
    robot.connect()
    assert session.calls[-1]=={'op':'connect-ready','enable_torque':False}
    robot.disconnect()


@pytest.mark.parametrize('stage',['start_video','finish_connect'])
def test_failed_connect_cleans_session_without_torque_release(monkeypatch,stage):
    session,_,robot=pair(monkeypatch)
    def fail(*args,**kwargs):raise RuntimeError('startup failed')
    monkeypatch.setattr(session,stage,fail)
    with pytest.raises(RuntimeError,match='startup failed'):robot.connect()
    assert not robot.is_connected and session.references==0
    assert session.calls[-1]['op']=='video-stop'
    assert not any(c['op']=='connect-ready' for c in session.calls)


def test_official_lerobot_loop_calls_new_leader_and_follower(monkeypatch):
    from lerobot.scripts.lerobot_teleoperate import teleop_loop
    from lerobot.processor import make_default_processors
    session,leader,robot=pair(monkeypatch);leader.connect();robot.connect()
    processors=make_default_processors()
    teleop_loop(leader,robot,30,*processors,duration=.05)
    assert sum(c['op']=='send' for c in session.calls)>=1
    assert all(c['ticket']=='source-frame' for c in session.calls if c['op']=='send')
    leader.disconnect();robot.disconnect()


def test_lerobot_cli_camera_options_reach_capture_config_without_a_media_file(tmp_path):
    import draccus
    from lerobot.scripts.lerobot_teleoperate import TeleoperateConfig
    cameras={name:{'type':'intelrealsense','serial_number_or_name':serial,
                  'width':640,'height':480,'fps':15,'use_rgb':True,'use_depth':True,
                  'depth_min_m':.1,'depth_max_m':.8,'exposure':120}
             for name,serial in [('front','test-front'),('left_wrist','test-left'),('right_wrist','test-right')]}
    cfg=draccus.parse(TeleoperateConfig,args=[
        '--teleop.type=quest3','--robot.type=rebot_vr',
        '--robot.workspace='+str(tmp_path),'--robot.cameras='+json.dumps(cameras),
        '--robot.dds_interface_ip=192.168.11.70','--robot.video_port=13580','--fps=15'])
    robot=make_robot_from_config(cfg.robot)  # Construction opens neither CAN nor cameras.
    assert robot.observation_features['front']==(480,640,3)
    assert robot.observation_features['left_wrist_depth']==(480,640,1)
    media=robot.media_config
    assert media['cameras']['front']['serial_number_or_name']=='test-front'
    assert media['cameras']['front']['depth_min_m']==.1
    assert media['cameras']['front']['exposure']==120
    assert media['dds_interface_ip']=='192.168.11.70' and media['listen_port']==13580
    assert not (tmp_path/'config/media.json').exists()


def test_cli_refuses_duplicate_camera_serials_before_hardware_connection():
    from lerobot.cameras.realsense.configuration_realsense import RealSenseCameraConfig
    cameras={name:RealSenseCameraConfig(serial_number_or_name='same',width=640,height=480,
                                      fps=30,use_depth=True)
             for name in ('front','left_wrist','right_wrist')}
    with pytest.raises(ValueError,match='duplicate camera serial'):
        make_robot_from_config(RebotVRConfig(cameras=cameras))


@pytest.mark.parametrize('mode',['none','linear','quadratic'])
def test_cli_interpolation_is_selected_before_leader_connects(monkeypatch,mode):
    import draccus
    from lerobot.scripts.lerobot_teleoperate import TeleoperateConfig
    from lerobot_teleoperator_quest3.runtime import Session as RealSession
    session=RealSession(devices.ROOT)
    monkeypatch.setattr(devices,'get_session',lambda root:session)
    cfg=draccus.parse(TeleoperateConfig,args=[
        '--teleop.type=quest3','--robot.type=rebot_vr',
        '--robot.command_interpolation='+mode,'--robot.command_interpolation_duration_s=0.04'])
    robot=make_robot_from_config(cfg.robot)
    assert session.interpolation.mode==mode and session.interpolation.duration_s==.04
    assert not robot.connected and session.refs==0


def test_translation_scale_cli_and_connection(monkeypatch):
    import draccus
    from lerobot.scripts.lerobot_teleoperate import TeleoperateConfig
    cfg=draccus.parse(TeleoperateConfig,args=['--teleop.type=quest3','--teleop.translation_scale=1.5','--robot.type=rebot_vr'])
    session=Session();monkeypatch.setattr(devices,'get_session',lambda root:session)
    leader=devices.Quest3(cfg.teleop);leader.connect()
    assert session.calls==[{'op':'translation_scale','value':1.5}]


def test_translation_scale_failure_detaches(monkeypatch):
    session=Session();monkeypatch.setattr(devices,'get_session',lambda root:session)
    leader=devices.Quest3(Quest3Config(translation_scale=1.5))
    def fail(req):raise RuntimeError('parameter unavailable')
    session.rpc=fail
    with pytest.raises(RuntimeError):leader.connect()
    assert not leader.connected and session.references==0


@pytest.mark.parametrize('value',[.49,5.01,float('nan'),float('inf')])
def test_invalid_translation_scale_before_connection(value):
    with pytest.raises(ValueError,match='between 0.5 and 5.0'):
        devices.Quest3(Quest3Config(translation_scale=value))


def test_removed_gripper_speed_scale_is_not_a_config_field():
    from dataclasses import fields
    assert 'gripper_speed_scale' not in {f.name for f in fields(Quest3Config)}


def test_explicit_gripper_options_reach_session_before_connect(monkeypatch):
    from rebot_vr_mock.hardware_gripper import GripperControlConfig
    session=Session();monkeypatch.setattr(devices,'get_session',lambda _:session)
    devices.RebotVR(RebotVRConfig(id='vr',gripper_damping=.8,
        gripper_moving_torque_limit=4.,gripper_holding_torque_limit=1.2))
    assert session.gripper_control==GripperControlConfig(.8,4.,1.2)
    assert session.references==0


def test_installed_plugin_imports_without_test_pythonpath(tmp_path):
    import os,subprocess,sys
    env=os.environ.copy();env.pop('PYTHONPATH',None)
    result=subprocess.run([sys.executable,'-I','-c',
        'from lerobot_teleoperator_quest3 import Quest3Config, RebotVRConfig; '
        'assert RebotVRConfig().gripper_damping == 1.5'],
        cwd=tmp_path,env=env,capture_output=True,text=True)
    assert result.returncode==0,result.stderr


@pytest.mark.parametrize('control',['right','left'])
@pytest.mark.parametrize('phase',['recording','reset'])
def test_quest_buttons_drive_real_record_loop_only(monkeypatch,control,phase):
    from types import SimpleNamespace
    from lerobot.scripts.lerobot_record import record_loop
    from lerobot.processor import make_default_processors
    session,leader,robot=pair(monkeypatch);leader.connect()
    original=session.rpc
    def rpc(req):
        if req['op']=='record_poll':
            session.calls.append(req);return {'control':control}
        return original(req)
    session.rpc=rpc
    events={'exit_early':False,'rerecord_episode':False,'stop_recording':False}
    assert len(robot.cameras)==3
    record_loop(robot,events,30,*make_default_processors(),teleop=leader,
                dataset=SimpleNamespace(fps=30) if phase=='recording' else None,control_time_s=1.)
    calls=[c for c in session.calls if c['op'].startswith('record_')]
    assert [c['op'] for c in calls]==['record_begin','record_poll','record_end']
    assert len({c['segment'] for c in calls})==1
    assert events['rerecord_episode']==(control=='left')
    assert not events['exit_early'] and not events['stop_recording']
    assert not any(c['op'] in ('observe','action','send') for c in session.calls)


def test_recording_controls_cleanup_on_exception(monkeypatch):
    session,leader,_=pair(monkeypatch);leader.connect()
    with pytest.raises(RuntimeError,match='test failure'):
        with leader.recording_controls('recording'):
            raise RuntimeError('test failure')
    assert session.calls[-1]['op']=='record_end'
