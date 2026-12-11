"""Low-rate RTX RGB-D; SI depth and matching ROS optical frames."""
import json
import time
import numpy as np
from scene_setup import STATE


class Cameras:
    def __init__(self, runtime, wrists=False):
        from pxr import Gf, UsdGeom
        import omni.usd, omni.kit.app, omni.timeline, carb.eventdispatcher
        from isaacsim.sensors.experimental.rtx import CameraSensor, RtxCamera
        from sensor_msgs.msg import Image, CameraInfo
        from tf2_ros import TransformBroadcaster
        from std_srvs.srv import Trigger
        import omni.replicator.core as rep
        self.runtime=runtime; self.node=runtime.node; self.items={}; self.last=0.
        self.last_sim_time=float(runtime.timeline.get_current_time())
        self.tf=TransformBroadcaster(self.node)
        stage=omni.usd.get_context().get_stage()
        locations={'front':('/World/IsaacFront',640,480)}
        if wrists:
            for side in ('left','right'):
                link=next(p for p in stage.Traverse() if p.GetName()==side+'_camera_link')
                locations[side+'_wrist']=(str(link.GetPath())+'/IsaacCamera',320,240)
        for name,(path,w,h) in locations.items():
            camera=RtxCamera(path,tick_rate=5.)
            camera.camera.set_focal_lengths(24.)
            camera.camera.set_apertures(horizontal_apertures=36.,vertical_apertures=36*h/w)
            camera.camera.set_clipping_ranges(.03,10.)
            prim=stage.GetPrimAtPath(path)
            if name=='front':
                matrix=Gf.Matrix4d().SetLookAt(Gf.Vec3d(.4,-1.5,1.2),Gf.Vec3d(.3,0,.05),Gf.Vec3d(0,0,1)).GetInverse()
            else:
                # ROS camera_link: X forward, Y left, Z up. USD camera: -Z forward, Y up.
                matrix=Gf.Matrix4d(0,-1,0,0, 0,0,1,0, -1,0,0,0, 0,0,0,1)
            UsdGeom.Xformable(prim).MakeMatrixXform().Set(matrix)
            sensor=CameraSensor(camera,resolution=(h,w),annotators=[])
            # ROS/files consume CPU images. Copy them at the Replicator boundary
            # instead of keeping borrowed CUDA arrays across Stop/Play.
            color=rep.AnnotatorRegistry.get_annotator('rgb',device='cpu',do_array_copy=True)
            depth=rep.AnnotatorRegistry.get_annotator('distance_to_image_plane',device='cpu',do_array_copy=True)
            parameters=rep.AnnotatorRegistry.get_annotator('CameraParams')
            reference=rep.AnnotatorRegistry.get_annotator('ReferenceTime')
            product=str(sensor.render_product.GetPath())
            color.attach([product]);depth.attach([product])
            parameters.attach([product]);reference.attach([product])
            prefix='/isaac/cameras/'+name
            self.items[name]={'sensor':sensor,'prim':prim,'w':w,'h':h,'parameters':parameters,'reference':reference,'frame_time':-1.,
                'color_annotator':color,'depth_annotator':depth,
                'rgb':self.node.create_publisher(Image,prefix+'/color/image_raw',1),
                'depth':self.node.create_publisher(Image,prefix+'/depth/image_raw',1),
                'info':self.node.create_publisher(CameraInfo,prefix+'/camera_info',1)}
        self.sub=omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(self.update)
        self.stop_sub=carb.eventdispatcher.get_eventdispatcher().observe_event(
            event_name=omni.timeline.GLOBAL_EVENT_STOP,on_event=self.physics_stopped,
            observer_name='ax4lab_isaac_cameras.physics_stopped')
        self.capture_service=self.node.create_service(Trigger,'/isaac/cameras/capture',self.capture_request)

    def physics_stopped(self,event):
        # ReferenceTime restarts at zero on Stop/Play. Do not compare new
        # frames with the previous run's maximum, or reuse its cached image.
        self.last=0.
        for item in self.items.values():
            item['frame_time']=-1.
            item['awaiting_epoch']=True
            item.pop('latest',None)

    def capture_request(self,request,response):
        try:
            self.capture(STATE/'cameras');response.success=True;response.message=str(STATE/'cameras')
        except RuntimeError as exc:response.success=False;response.message=str(exc)
        return response

    def update(self,event):
        sim_time=float(self.runtime.timeline.get_current_time())
        if sim_time<self.last_sim_time:self.physics_stopped(None)
        self.last_sim_time=sim_time
        if time.monotonic()-self.last<.2 or not self.runtime.timeline.is_playing():return
        self.last=time.monotonic()
        for name,item in self.items.items():
            before=item['reference'].get_data()
            rgb=item['color_annotator'].get_data()
            depth=item['depth_annotator'].get_data()
            if rgb is None or depth is None or not rgb.size or not depth.size:continue
            parameters=item['parameters'].get_data();after=item['reference'].get_data()
            if before!=after or not after or not parameters:continue
            denominator=after.get('referenceTimeDenominator',0)
            if not denominator:continue
            frame_time=after['referenceTimeNumerator']/denominator
            if item.get('awaiting_epoch') and frame_time>sim_time+1e-6:continue
            if frame_time<=item['frame_time']:continue
            item['frame_time']=frame_time
            item['awaiting_epoch']=False
            rgb=np.array(rgb[...,:3],dtype=np.uint8,order='C',copy=True)
            depth=np.array(depth.squeeze(),dtype=np.float32,order='C',copy=True)
            if rgb.shape[:2]!=depth.shape:continue
            self.publish(name,item,rgb,depth,parameters,frame_time)

    def publish(self,name,item,rgb,depth,parameters,frame_time):
        from sensor_msgs.msg import Image, CameraInfo
        from geometry_msgs.msg import TransformStamped
        from pxr import Gf, UsdGeom
        from scipy.spatial.transform import Rotation
        from builtin_interfaces.msg import Time
        ns=round(frame_time*1e9);stamp=Time(sec=ns//1000000000,nanosec=ns%1000000000)
        frame='isaac_'+name+'_optical_frame';h,w=depth.shape
        for key,array,encoding,bpp in (('rgb',rgb,'rgb8',3),('depth',depth,'32FC1',4)):
            message=Image(height=h,width=w,encoding=encoding,is_bigendian=0,step=w*bpp,data=array.tobytes())
            message.header.stamp=stamp;message.header.frame_id=frame;item[key].publish(message)
        f=w*float(parameters['cameraFocalLength'])/float(parameters['cameraAperture'][0])
        info=CameraInfo(height=h,width=w,distortion_model='plumb_bob',d=[0.]*5,
                        k=[f,0.,w/2,0.,f,h/2,0.,0.,1.],r=[1.,0.,0.,0.,1.,0.,0.,0.,1.],
                        p=[f,0.,w/2,0.,0.,f,h/2,0.,0.,0.,1.,0.])
        info.header.stamp=stamp;info.header.frame_id=frame;item['info'].publish(info)
        # OpenGL camera → ROS optical (flip Y and Z).
        matrix=np.linalg.inv(np.asarray(parameters['cameraViewTransform']).reshape(4,4).T)
        matrix[:3,:3]=matrix[:3,:3]@np.diag([1.,-1.,-1.])
        transform=TransformStamped();transform.header.stamp=stamp;transform.header.frame_id='world';transform.child_frame_id=frame
        transform.transform.translation.x,transform.transform.translation.y,transform.transform.translation.z=map(float,matrix[:3,3])
        q=Rotation.from_matrix(matrix[:3,:3]).as_quat()
        transform.transform.rotation.x,transform.transform.rotation.y,transform.transform.rotation.z,transform.transform.rotation.w=map(float,q)
        self.tf.sendTransform(transform)
        item['latest']=(rgb,depth,{'frame_id':frame,'stamp_s':frame_time,'K':info.k.tolist() if hasattr(info.k,'tolist') else list(info.k),'world_from_optical':matrix.tolist(),
                                 'simulation':True,'domain':75,'received_at':time.time(),
                                 'feedback_time':self.runtime.feedback_wall_time,'joints':dict(self.runtime.actual),
                                 'hardware_fault':self.runtime.error})

    def capture(self,directory):
        from pathlib import Path
        from PIL import Image
        directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
        for name,item in self.items.items():
            if 'latest' not in item:raise RuntimeError(name+' camera has no synchronized RGB-D frame')
            rgb,depth,metadata=item['latest'];Image.fromarray(rgb).save(directory/(name+'.png'))
            np.save(directory/(name+'-depth.npy'),depth)
            (directory/(name+'.json')).write_text(json.dumps(metadata,indent=2))

    def close(self):
        self.sub=None;self.stop_sub=None
        self.node.destroy_service(self.capture_service)
        for item in self.items.values():
            item['parameters'].detach();item['reference'].detach()
            item['color_annotator'].detach();item['depth_annotator'].detach()
            for key in ('rgb','depth','info'):self.node.destroy_publisher(item[key])
        # CameraSensor.__del__ owns render product destruction.
        self.items.clear()
