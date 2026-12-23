"""Run the existing Search/MTC worker with isolated PhysX and RTX inputs."""
import argparse
import json
import os
from pathlib import Path
import signal
import sys
import threading
import time

ROOT=Path('/workspace');STATE=Path('/sim')
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'console'),str(ROOT/'src/rebot_vr_mock')]
if os.environ.get('ROS_DOMAIN_ID')!='75':raise RuntimeError('Isaac search requires ROS75')
import rclpy
from rclpy.executors import MultiThreadedExecutor
from grasp_search import Search
from grasp_surface_selection import check_surface_work
from grasp_search_surfaces import search_surfaces
from search_cameras import CameraControls
from search_planner import Planner
from perception_inputs import feedback


class UnavailableScale:
    def verify_ready(self):
        from scale_weigh import ScaleReadError
        raise ScaleReadError('Isaac has no calibrated scale force sensor; physical CAS was not accessed')


class SimSearch(Search):
    def create_timer(self,period,callback,**kwargs):
        # Observer/UI/service heartbeats have wall-clock freshness contracts.
        # ROS message stamps and MoveIt trajectories still use /clock.
        from rclpy.clock import Clock, ClockType
        kwargs.setdefault('clock',Clock(clock_type=ClockType.STEADY_TIME))
        return super().create_timer(period,callback,**kwargs)

    def __init__(self,args):
        self.layout=json.loads((STATE/'scene-snapshot.json').read_text())
        self.supports=json.loads((STATE/'supports.json').read_text())
        self.scene_folder=ROOT/'.runtime/workcell-scene'
        self.scene_folder.mkdir(parents=True,exist_ok=True)
        (self.scene_folder/'layout.json').write_text(json.dumps(self.layout))
        controls=CameraControls(STATE/'cameras')
        super().__init__(args,camera_controls=controls)
        controls.bind(self)
        self.pick_planner=Planner(args.output/'pick-planner.log')
        self._scene_ack=None
        self._support_repair=None
        from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
        self._ack_group=MutuallyExclusiveCallbackGroup()
        self.create_timer(.5,self.ack_scene,callback_group=self._ack_group)

    def state(self,ready=False):
        check_surface_work(self,poll=True)
        s,q=feedback(json.loads((STATE/'status.json').read_text()),time.time())
        if ready and (not s['enabled'] or s.get('fault') or s.get('hold_requested') or any(s['tracking'].values())):
            raise RuntimeError('PhysX not ready/idle')
        return s,q

    def available_surfaces(self,**kwargs):
        scale=self.supports['scale_pan'];utm=self.supports['utm_platen'];now=time.time()
        xyz=lambda x:[x['x'],x['y'],x['z']]
        live={'timestamp':now,'scale':{'layout_revision':self.layout['revision'],'pan_surface_estimated':xyz(scale)},
              'utm':{'layout_revision':self.layout['revision'],'applied':True,'mode':'simulation',
                     'contacts':{'lower':xyz(utm),'upper':[utm['x'],utm['y'],utm['z']+utm['ceiling']]}}}
        table=json.loads((ROOT/'src/rebot_vr_mock/config/workcell.json').read_text())['table']
        return search_surfaces(self.layout,live,{},(table['depth_m'],table['width_m']),now)

    def ack_scene(self):
        from moveit_msgs.srv import GetPlanningScene, ApplyPlanningScene
        from moveit_msgs.msg import PlanningSceneComponents as C
        from equipment_scene import scale_contact_repair
        if self._support_repair is not None:
            if not self._support_repair.done():return
            future,self._support_repair=self._support_repair,None
            try:
                if not future.result().success:raise RuntimeError('Scale contact restoration rejected')
            except Exception as exc:
                self.get_logger().warning(str(exc))
            return
        if self._scene_ack is None:
            if self.pick_scene.service_is_ready():
                self._scene_ack=self.pick_scene.call_async(GetPlanningScene.Request(
                    components=C(components=C.WORLD_OBJECT_NAMES|C.ALLOWED_COLLISION_MATRIX)))
            return
        if not self._scene_ack.done():return
        future,self._scene_ack=self._scene_ack,None
        try:
            scene=future.result().scene
            ids=[o.id for o in scene.world.collision_objects]
            required={f'ax4lab_printer_{s}_{part}' for s in ('left','right') for part in ('fixed','bed_z')}
            if not required<=set(ids):return
            # Match the physical ScaleScene's idle restoration without touching
            # frozen geometry or any in-flight route's contact transitions.
            if not self.busy and 'cas_scale_robot_clearance' in ids:
                repair=scale_contact_repair(scene.allowed_collision_matrix)
                if repair is not None:
                    if self.pick_apply.service_is_ready():
                        self._support_repair=self.pick_apply.call_async(ApplyPlanningScene.Request(scene=repair))
                    return
            d=dict(timestamp=time.time(),state='connected',revision=self.layout['revision'],
                   source_revision=self.layout['revision'],bed_revision=self.layout.get('bed_revision',0),
                   source_bed_revision=self.layout.get('bed_revision',0),objects=ids,simulation=True,robot_commands=False)
            path=self.scene_folder/'moveit-status.json';temp=path.with_suffix('.tmp');temp.write_text(json.dumps(d));temp.replace(path)
        except Exception as exc:self.get_logger().warning(str(exc))

    def apply_bed_measurement(self,root,reading,*,check=None):
        # A simulated reading may validate its own frozen geometry. It must
        # never POST a simulation estimate to the physical AX4LAB writer.
        from grasp_bed_refresh import bed_patch
        _,changes=bed_patch(self.layout,reading,time.time())
        if check:check()
        if changes:
            raise RuntimeError('RTX bed observation differs from its composed geometry by >2 mm: '+str(changes))
        return dict(revision=self.layout['revision'],bed_revision=self.layout.get('bed_revision',0),
                    changed={},message='RTX measurement agrees with isolated bed geometry',simulation=True)

    def make_scale_reader(self):return UnavailableScale()

    def sync_pick_gripper(self):
        # The same PhysX articulation supplies measured fingers to MoveIt.
        # The real worker updates a separate display controller here. Sending
        # that measured gap back to this drive would release the closing load.
        self.pick_check()


def main():
    p=argparse.ArgumentParser();p.add_argument('--runtime',type=Path,required=True)
    a,_=p.parse_known_args();a.arm='right';a.status=STATE/'status.json';a.output=ROOT/'.runtime/grasp-search'
    a.output.mkdir(parents=True,exist_ok=True);a.region=ROOT/'config/search-region.json';a.use_saved_surface=False
    a.grasp_backend='graspnet';a.replay_capture=None;a.stl_library=ROOT/'.runtime/task-console/stls'
    a.yolo_runtime=a.runtime.parent/'yolo-grasp';a.yolo_upstream=a.runtime.parent/'seeed-yolo-grasp'
    a.foundation_runtime=a.runtime.parent/'foundationpose-spike';a.yolo_config=ROOT/'config/yolo-grasp.json'
    a.foundation_config=ROOT/'config/foundationpose.json'
    rclpy.init(args=['--ros-args','-p','use_sim_time:=true'])
    n=SimSearch(a);ex=MultiThreadedExecutor(num_threads=4);ex.add_node(n)
    signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    print('AX4LAB_ISAAC_SEARCH_READY domain=75 algorithm=existing_Search',flush=True)
    try:ex.spin()
    except KeyboardInterrupt:pass
    finally:
        n.command('stop');n.models.closing.set();n.pick_planner.close()
        if n.worker:n.worker.join(timeout=10)
        n.models.close();n.camera_controls.close();n.face_dialog.close();ex.shutdown(timeout_sec=2);n.destroy_node()


if __name__=='__main__':main()
