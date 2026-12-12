#!/usr/bin/env python3
"""Bounded SDK RGB-D capture. No ROS imports, robot control or printer commands."""
import argparse,datetime,json,time
from pathlib import Path
import cv2
import numpy as np
import pyrealsense2 as rs
from camera_imu import ImuWindow

def capture(out,serial,ip,count):
 out=Path(out);out.mkdir(parents=True,exist_ok=False)
 # DDS-only D500 discovery must not open USB D405 devices owned by wrist capture.
 mask=int(rs.product_line.sw_only)|int(rs.product_line.D500)
 ctx=rs.context({'device-mask':mask,'dds':{'enabled':True,'udp':{'whitelist':[ip]}}});end=time.monotonic()+20
 while time.monotonic()<end:
  if any(d.get_info(rs.camera_info.serial_number)==serial for d in ctx.query_devices()):break
  time.sleep(.5)
 else:raise RuntimeError('D555 discovery timed out')
 cfg=rs.config();cfg.enable_device(serial)
 cfg.enable_stream(rs.stream.color,896,504,rs.format.rgb8,30);cfg.enable_stream(rs.stream.depth,896,504,rs.format.z16,30)
 device=next(d for d in ctx.query_devices() if d.get_info(rs.camera_info.serial_number)==serial)
 motion_profiles=[p for sensor in device.query_sensors() for p in sensor.get_stream_profiles()
                  if p.stream_type()==rs.stream.motion and p.format()==rs.format.combined_motion]
 if motion_profiles:cfg.enable_stream(rs.stream.motion,rs.format.combined_motion,min(p.fps() for p in motion_profiles))
 pipe=rs.pipeline(ctx);profile=pipe.start(cfg)
 try:
  imu=None
  if motion_profiles:
   ex=profile.get_stream(rs.stream.motion).get_extrinsics_to(profile.get_stream(rs.stream.color))
   imu=ImuWindow({'rotation':list(ex.rotation),'translation':list(ex.translation)})
  def read_frames():
   frames=pipe.wait_for_frames(5000)
   motion=frames.first_or_default(rs.stream.motion) if imu is not None else None
   if motion:
    f=motion.as_motion_frame();v=f.get_combined_motion_data();a=v.linear_acceleration;g=v.angular_velocity
    imu.add(f.get_timestamp(),[a.x,a.y,a.z],[g.x,g.y,g.z])
   return frames
  pc=rs.pointcloud();align=rs.align(rs.stream.color)
  for _ in range(45):read_frames()
  for i in range(count):
   frames=read_frames();color=frames.get_color_frame();depth=frames.get_depth_frame();rgb=np.asanyarray(color.get_data()).copy()
   pc.map_to(color);points=pc.calculate(depth);xyz=np.asarray(points.get_vertices()).view(np.float32).reshape(-1,3).copy();uv=np.asarray(points.get_texture_coordinates()).view(np.float32).reshape(-1,2).copy()
   intr=color.profile.as_video_stream_profile().get_intrinsics();ex=profile.get_stream(rs.stream.depth).get_extrinsics_to(profile.get_stream(rs.stream.color))
   meta={'host_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'serial':serial,'color_frame':color.get_frame_number(),'depth_frame':depth.get_frame_number(),'color_timestamp_ms':color.get_timestamp(),'depth_timestamp_ms':depth.get_timestamp(),'intrinsics':{'width':intr.width,'height':intr.height,'fx':intr.fx,'fy':intr.fy,'ppx':intr.ppx,'ppy':intr.ppy,'coeffs':list(intr.coeffs)},'depth_to_color':{'rotation':list(ex.rotation),'translation':list(ex.translation)},'depth_scale_m':profile.get_device().first_depth_sensor().get_depth_scale(),'robot_commands_sent':False,'printer_commands_sent':False}
   meta['imu']=imu.summary(color.get_timestamp()) if imu else {'available':False,'reason':'Motion stream not exposed'}
   np.savez_compressed(out/f'frame-{i:03d}.npz',rgb=rgb,xyz_m=xyz,uv=uv)
   (out/f'frame-{i:03d}.json').write_text(json.dumps(meta,indent=2))
   if i==count-1:
    cv2.imwrite(str(out/'color.png'),cv2.cvtColor(rgb,cv2.COLOR_RGB2BGR));cv2.imwrite(str(out/'depth.png'),np.asanyarray(align.process(frames).get_depth_frame().get_data()));points.export_to_ply(str(out/'pointcloud.ply'),color);(out/'metadata.json').write_text(json.dumps(meta,indent=2))
   print(f'{i+1}/{count}',flush=True)
 finally:pipe.stop()
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('--serial',default='262522301213');p.add_argument('--ip',default='192.168.11.70');p.add_argument('--samples',type=int,default=20);a=p.parse_args()
 if not 10<=a.samples<=60:p.error('samples must be 10..60')
 capture(a.out,a.serial,a.ip,a.samples)
