"""Render component inspections from the exported .blend, without hardware."""
import argparse
import json
import sys
from pathlib import Path
import bpy
from mathutils import Vector

ROOT=Path(__file__).resolve().parent
parser=argparse.ArgumentParser()
parser.add_argument('--view',choices=('head','extruder','fascia','bed','drive','nozzles'),required=True)
parser.add_argument('--select',type=float,default=0)
args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
bpy.ops.wm.open_mainfile(filepath=str(ROOT/'exports/x2d_combo.blend'))
scene=bpy.context.scene
scene.render.resolution_x=900;scene.render.resolution_y=650
scene.render.resolution_percentage=100
scene.render.film_transparent=False
scene.cycles.samples=96;scene.cycles.adaptive_threshold=.025
scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.6
scene.view_settings.exposure=.6
control=bpy.data.objects['X2D CONTROLS - mm and degrees']
for key,value in dict(head_x_mm=128.,head_y_mm=128.,bed_down_mm=160.,door_deg=105.,ams_lid_deg=0.).items():
    control[key]=value
control['nozzle_select_mm']=args.select
control.update_tag(refresh={'OBJECT'});bpy.context.view_layer.update()
camera=scene.camera;camera.data.clip_start=.002
if args.view in ('head','extruder','nozzles'):
    for obj in bpy.data.objects:
        if obj.type=='MESH':
            obj.hide_render=obj.name.startswith('Collision - ') or obj.get('source_link') not in ('toolhead_x','aux_hotend','nozzle_blocker')
            if args.view in ('extruder','nozzles') and obj.get('inspection_group')=='head_cover':obj.hide_render=True
    camera.location=(.16,-.30,.49);target=Vector((.013,-.01,.398));camera.data.lens=65
    if args.view=='nozzles':camera.location=(.12,-.22,.27);target=Vector((.013,-.003,.368));camera.data.lens=65
elif args.view=='drive':
    for obj in bpy.data.objects:
        if obj.type=='MESH':obj.hide_render=obj.name.startswith('Collision - ') or (obj.get('inspection_group')!='gantry' and obj.get('source_part') not in ('g05_b000','g05_b001'))
    camera.location=(.45,-.58,.95);target=Vector((0,0,.4));camera.data.lens=55
elif args.view=='bed':
    for obj in bpy.data.objects:
        if obj.type=='MESH':obj.hide_render=obj.name.startswith('Collision - ') or obj.get('source_link')!='bed_z'
    camera.location=(.30,-.47,.48);target=Vector((0,0,.173));camera.data.lens=55
else:
    camera.location=(.025,-.73,.49);target=Vector((-.022,-.20,.449));camera.data.lens=52
    scene.render.resolution_y=500
camera.rotation_euler=(target-camera.location).to_track_quat('-Z','Y').to_euler()
bpy.context.view_layer.update()
scene.render.filepath=str(ROOT/'previews'/('detail-'+args.view+('-aux' if args.view=='nozzles' and args.select else '')+'.png'))
bpy.ops.render.render(write_still=True)
print('DETAIL_RENDER',json.dumps({'view':args.view,'file':scene.render.filepath,'hardware_connected':False,
    'camera':'synthetic part inspection; not matched or calibrated to physical chamber camera'}))
