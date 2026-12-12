#!/usr/bin/env python3
"""Offline RGB + geometric optical-Z depth from specified inspection cameras.

These camera positions are synthetic inspection viewpoints, not hand-eye
calibration or a RealSense noise/IR simulation. Does not modify saved .blend.
"""
import json
import math
import sys
import argparse
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector, Matrix
from mathutils.bvhtree import BVHTree

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'previews/interior';OUT.mkdir(exist_ok=True)
bpy.ops.wm.open_mainfile(filepath=str(ROOT/'exports/x2d_combo.blend'))
scene=bpy.context.scene
scene.render.resolution_x=800;scene.render.resolution_y=600
scene.render.resolution_percentage=100
scene.render.film_transparent=False
scene.cycles.samples=64;scene.cycles.adaptive_threshold=.025
scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.3
scene.view_settings.exposure=1.0  # inspection exposure, not calibrated sensor gain
control=bpy.data.objects['X2D CONTROLS - mm and degrees']
camera=scene.camera;camera.data.sensor_fit='HORIZONTAL';camera.data.sensor_width=36
camera.data.lens=35;camera.data.clip_start=.005;camera.data.clip_end=10
# Retain room lighting and the actual model LED. No invisible geometry removal.
views=[
    dict(name='front',position_m=[0,-.64,.40],target_m=[0,.025,.25],bed_down_mm=160),
    dict(name='oblique',position_m=[.20,-.47,.43],target_m=[0,.04,.22],bed_down_mm=160),
    dict(name='bed_raised',position_m=[.16,-.49,.34],target_m=[0,.035,.265],bed_down_mm=80),
]
parser=argparse.ArgumentParser()
parser.add_argument('--view',choices=[v['name'] for v in views])
args=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])

def geometry_bvh():
    deps=bpy.context.evaluated_depsgraph_get();vertices=[];faces=[]
    for obj in bpy.data.objects:
        if obj.type!='MESH' or obj.hide_render:continue
        evaluated=obj.evaluated_get(deps);mesh=evaluated.to_mesh()
        mesh.calc_loop_triangles();offset=len(vertices);mat=evaluated.matrix_world
        vertices.extend(mat@v.co for v in mesh.vertices)
        faces.extend(tuple(offset+i for i in t.vertices) for t in mesh.loop_triangles)
        evaluated.to_mesh_clear()
    return BVHTree.FromPolygons(vertices,faces,all_triangles=True)

def depth_image(tree,camera):
    w,h=scene.render.resolution_x,scene.render.resolution_y
    fx=w*camera.data.lens/camera.data.sensor_width;fy=fx;cx=w/2;cy=h/2
    rotation=camera.matrix_world.to_3x3();origin=camera.matrix_world.translation
    depth=np.zeros((h,w),np.float32)
    for v in range(h):
        for u in range(w):
            local=Vector(((u+.5-cx)/fx,-(v+.5-cy)/fy,-1));local.normalize()
            hit,normal,face,distance=tree.ray_cast(origin,rotation@local,10)
            if hit is not None:depth[v,u]=distance*(-local.z)
    optical=camera.matrix_world@Matrix.Diagonal((1,-1,-1,1))
    return depth,dict(width=w,height=h,fx=fx,fy=fy,cx=cx,cy=cy,
        pixel_centers='u+0.5, v+0.5',T_world_optical=[list(row) for row in optical])

reports=[]
for view in views:
    if args.view and view['name']!=args.view:continue
    pose=dict(head_x_mm=210.,head_y_mm=210.,door_deg=105.,ams_lid_deg=0.,bed_down_mm=view['bed_down_mm'])
    for key,value in pose.items():control[key]=float(value)
    control.update_tag(refresh={'OBJECT'});bpy.context.view_layer.update()
    camera.location=view['position_m']
    camera.rotation_euler=(Vector(view['target_m'])-camera.location).to_track_quat('-Z','Y').to_euler()
    bpy.context.view_layer.update()
    scene.render.filepath=str(OUT/(view['name']+'-rgb.png'))
    bpy.ops.render.render(write_still=True)
    depth,intrinsics=depth_image(geometry_bvh(),camera)
    np.save(OUT/(view['name']+'-depth-m.npy'),depth)
    # Display-only grayscale; the .npy stores full float metres and zero invalid.
    valid=depth>0;scaled=np.clip((depth-.2)/.8,0,1)
    rgba=np.zeros((*depth.shape,4),np.float32);rgba[:,:,:3]=np.where(valid,1-scaled,0)[:,:,None];rgba[:,:,3]=1
    im=bpy.data.images.new(view['name']+' depth preview',width=depth.shape[1],height=depth.shape[0])
    im.pixels.foreach_set(np.flipud(rgba).ravel());im.filepath_raw=str(OUT/(view['name']+'-depth.png'));im.file_format='PNG';im.save()
    assert valid.mean()>.3 and np.isfinite(depth).all()
    reports.append(dict(**view,pose=pose,camera=intrinsics,valid_depth_fraction=float(valid.mean()),
        depth_min_m=float(depth[valid].min()),depth_max_m=float(depth[valid].max())))
(OUT/('cameras-'+args.view+'.json' if args.view else 'cameras.json')).write_text(json.dumps(dict(hardware_connected=False,
    camera_calibration='synthetic inspection views; NOT measured D405/D555 extrinsics or intrinsics',
    depth_convention='float32 metres along optical +Z, 0 means no hit; geometry including glass, NOT RealSense sensor response',
    illumination='model chamber LED plus studio room lights; photometric calibration pending',views=reports),indent=2))
print('INTERIOR_CAMERAS',json.dumps(reports))
