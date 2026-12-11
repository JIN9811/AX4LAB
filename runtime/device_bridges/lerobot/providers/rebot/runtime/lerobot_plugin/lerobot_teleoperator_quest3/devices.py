"""Native LeRobot interfaces; retain the existing VR ROS coordinate convention."""
from dataclasses import asdict, dataclass
from contextlib import contextmanager
import logging
import uuid
import math
import json
from pathlib import Path
from lerobot.teleoperators import Teleoperator, TeleoperatorConfig
from lerobot.robots import Robot, RobotConfig
from lerobot.cameras.configs import CameraConfig
from lerobot.cameras.realsense.configuration_realsense import RealSenseCameraConfig
from .runtime import ROOT, get_session
from rebot_vr_mock.lerobot_contract import ACTION_NAMES
from rebot_vr_mock.media_service import validate_cameras
from rebot_vr_mock.side_identity import SIDE_SCHEMA
from rebot_vr_mock.hardware_gripper import GripperControlConfig
from rebot_vr_mock.joint_interpolation import InterpolationConfig


@TeleoperatorConfig.register_subclass('quest3')
@dataclass
class Quest3Config(TeleoperatorConfig):
    workspace: str = str(ROOT)
    translation_scale: float = 1.0


@RobotConfig.register_subclass('rebot_vr')
@dataclass
class RebotVRConfig(RobotConfig):
    workspace: str = str(ROOT)
    enable_torque_on_connect: bool = True
    gripper_damping: float = 1.5
    gripper_moving_torque_limit: float = 3.5
    gripper_holding_torque_limit: float = 1.0
    command_interpolation: str = 'none'
    command_interpolation_duration_s: float = 1 / 30
    cameras: dict[str,CameraConfig] | None = None
    dds_interface_ip: str | None = None
    video_host: str | None = None
    video_port: int | None = None
    video_encoder: str | None = None


def media_config(config):
    # Legacy short commands retain their saved preset. Supplying --robot.cameras
    # makes the native command self-contained: do not read that preset at all.
    if config.cameras is None:
        settings=json.loads((Path(config.workspace)/'config/media.json').read_text())
    else:
        cameras={}
        for name,camera in config.cameras.items():
            if not isinstance(camera,RealSenseCameraConfig):raise ValueError('VR cameras must use intelrealsense')
            cameras[name]={'type':camera.type,**asdict(camera)}
        settings={'cameras':cameras}
    for field,key in (('dds_interface_ip','dds_interface_ip'),('video_host','listen_host'),
                      ('video_port','listen_port'),('video_encoder','preview_encoder')):
        value=getattr(config,field)
        if value is not None:settings[key]=value
    settings['side_schema']=SIDE_SCHEMA
    validate_cameras(settings['cameras'])
    for camera in settings['cameras'].values():
        if camera.get('rotation',0)!=0 or camera.get('color_mode','rgb')!='rgb':
            raise ValueError('VR observations require RGB color and rotation=0')
    if not 1<=settings.get('listen_port',13579)<=65535:raise ValueError('Invalid video_port')
    if settings.get('preview_encoder','auto') not in ('auto','h264_nvenc','libx264'):
        raise ValueError('video_encoder must be auto, h264_nvenc or libx264')
    return settings


class Quest3(Teleoperator):
    config_class=Quest3Config
    name='quest3'

    def __init__(self,config):
        super().__init__(config)
        if not math.isfinite(config.translation_scale) or not 0.5 <= config.translation_scale <= 5.0:
            raise ValueError('translation_scale must be between 0.5 and 5.0')
        self.translation_scale=config.translation_scale
        self.session=get_session(config.workspace);self.connected=False

    @property
    def action_features(self):return dict.fromkeys(ACTION_NAMES,float)
    @property
    def feedback_features(self):return {}
    @property
    def is_connected(self):return self.connected
    @property
    def is_calibrated(self):return True
    def calibrate(self):pass
    def configure(self):pass

    def connect(self,calibrate=True):
        if self.connected:return
        self.session.attach()
        try:
            self.session.rpc({'op':'translation_scale','value':self.translation_scale})
        except BaseException:
            self.session.detach()
            raise
        self.connected=True

    def get_action(self):
        if not self.connected:raise RuntimeError('Quest leader disconnected')
        result=self.session.rpc({'op':'action'})
        self.session.ticket=result['ticket']
        return result['action']

    @contextmanager
    def recording_controls(self,phase):
        """Only record_loop enters this context; teleoperate never enables buttons."""
        if not self.connected:raise RuntimeError('Quest leader disconnected')
        segment=uuid.uuid4().hex
        self.session.rpc({'op':'record_begin','segment':segment})
        logging.info('Quest recording controls (%s): left stick right = next, left stick left = rerecord',phase)
        try:
            yield lambda:self.session.rpc({'op':'record_poll','segment':segment}).get('control')
        finally:
            try:self.session.rpc({'op':'record_end','segment':segment})
            except Exception:logging.exception('Could not close recording controls; broker disconnect clears them')

    def send_feedback(self,feedback):pass

    def disconnect(self):
        if self.connected:
            self.connected=False;self.session.detach()


class RebotVR(Robot):
    config_class=RebotVRConfig
    name='rebot_vr'

    def __init__(self,config):
        super().__init__(config);self.connected=False
        self.config=config
        interpolation=InterpolationConfig(config.command_interpolation,config.command_interpolation_duration_s)
        gripper_control=GripperControlConfig.from_args(config)
        self.media_config=media_config(config);self.camera_configs=self.media_config['cameras']
        self.session=get_session(config.workspace)
        self.session.configure_interpolation(interpolation)
        self.session.configure_gripper_control(gripper_control)

    @property
    def action_features(self):return dict.fromkeys(ACTION_NAMES,float)
    @property
    def cameras(self):return self.camera_configs
    @property
    def observation_features(self):
        result=self.action_features
        for name,cfg in self.camera_configs.items():
            result[name]=(cfg['height'],cfg['width'],3)
            result[name+'_depth']=(cfg['height'],cfg['width'],1)
        return result
    @property
    def is_connected(self):return self.connected
    @property
    def is_calibrated(self):return True
    def calibrate(self):pass
    def configure(self):pass

    def connect(self,calibrate=True):
        if self.connected:return
        self.session.attach()
        try:
            self.session.start_video(self.media_config)
            self.session.finish_connect(self.config.enable_torque_on_connect)
            self.connected=True
        except BaseException:
            try:self.session.stop_video()
            finally:self.session.detach()
            raise

    @property
    def recording_time_names(self):
        return ['state', *['camera.'+name for name in self.camera_configs]]

    def get_observation_with_times(self):
        if not self.connected:raise RuntimeError('VR follower disconnected')
        sample=self.session.rpc({'op':'observe'})
        images,times=self.session.frames_with_times()
        self.session.report()
        return {**sample['observation'],**images}, {'state':sample['state_time'],**times}

    def get_observation(self):
        if not self.connected:raise RuntimeError('VR follower disconnected')
        result=self.session.rpc({'op':'observe'})['observation']
        result.update(self.session.frames());self.session.report()
        return result

    def send_action(self,action):
        if not self.connected:raise RuntimeError('VR follower disconnected')
        ticket=self.session.ticket;self.session.ticket=None
        return self.session.rpc({'op':'send','ticket':ticket,'action':action})['action']

    def disconnect(self):
        if self.connected:
            self.connected=False
            try:self.session.stop_video()
            finally:self.session.detach()
