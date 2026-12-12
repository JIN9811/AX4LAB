#!/usr/bin/env python3
"""Render the installed X2D end hardware. No hardware or saved scene changes."""
import json
import sys
import argparse
from pathlib import Path
import bpy
from mathutils import Vector

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'previews/interior'
bpy.ops.wm.open_mainfile(filepath=str(ROOT/'exports/x2d_combo.blend'))
scene=bpy.context.scene
scene.render.resolution_x=960;scene.render.resolution_y=720
scene.render.resolution_percentage=100
scene.cycles.samples=48
scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.4
scene.view_settings.exposure=1.0
ctrl=bpy.data.objects['X2D CONTROLS - mm and degrees']
pose=dict(head_x_mm=210.,head_y_mm=210.,door_deg=105.,ams_lid_deg=0.,bed_down_mm=100.)
for key,value in pose.items():ctrl[key]=value
ctrl.update_tag(refresh={'OBJECT'});bpy.context.view_layer.update()
camera=scene.camera
camera.data.sensor_width=36;camera.data.lens=70
camera.data.clip_start=.002;camera.data.clip_end=10
views=[
    dict(name='upper-endcap',position_m=[.04,-.36,.43],target_m=[.166,-.112,.36]),
    dict(name='lower-bearing',position_m=[.09,-.34,.15],target_m=[.152,-.112,.047]),
    dict(name='endcap-frame-mount',position_m=[.045,-.32,.33],target_m=[.166,-.127,.355]),
    dict(name='purge-installed',position_m=[.02,-.27,.41],target_m=[-.077,.151,.311]),
    dict(name='side-vent',position_m=[.02,-.18,.38],target_m=[.182,.046,.340]),
]
parser=argparse.ArgumentParser()
parser.add_argument('--view',choices=[v['name'] for v in views])
args=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
for view in views:
    if args.view and view['name']!=args.view:continue
    camera.location=view['position_m']
    camera.rotation_euler=(Vector(view['target_m'])-camera.location).to_track_quat('-Z','Y').to_euler()
    bpy.context.view_layer.update()
    scene.render.filepath=str(OUT/(view['name']+'.png'))
    bpy.ops.render.render(write_still=True)
(OUT/'axis-detail-cameras.json').write_text(json.dumps(dict(pose=pose,views=views,
    hardware_connected=False,inspection_only=True,hidden_visual_parts=[]),indent=2))
