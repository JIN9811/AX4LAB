#!/usr/bin/env python3
"""Build an editable .blend from the common X2D meshes. No hardware access.

blender --background --factory-startup --python build_blender.py
"""
import json
import math
from pathlib import Path
import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parent
OUT = ROOT/'exports/x2d_combo.blend'
data = json.loads((ROOT/'scene.json').read_text())
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
scene = bpy.context.scene
scene.unit_settings.system = 'METRIC'
scene.unit_settings.scale_length = 1.0
scene.unit_settings.length_unit = 'MILLIMETERS'
scene.render.fps = 30

def collection(name, parent=None):
    c = bpy.data.collections.new(name)
    (parent.children if parent else scene.collection.children).link(c)
    return c

frames = collection('X2D - Controls and frames')
visual = collection('X2D - Editable visual parts')
collision = collection('X2D - Collision surfaces (hidden)')
collision.hide_viewport = True
collision.hide_render = True
studio = collection('Studio - Camera and lights')
control = bpy.data.objects.new('X2D CONTROLS - mm and degrees', None)
control.empty_display_type = 'PLAIN_AXES'
control.empty_display_size = .04
frames.objects.link(control)
control['model'] = 'Bambu Lab X2D Combo'
control['accuracy'] = 'Official/photo-derived geometry; physical calibration pending'
control['hardware_connected'] = False
control['door_installed'] = True
control.id_properties_ui('door_installed').update(description='Front door installed; removing it retains the fixed hinges')
descriptions = {'head_x_mm':'Head X: mm across nominal print area',
                'head_y_mm':'Head Y: mm across nominal print area',
                'bed_down_mm':'Bed displacement downward from main-nozzle datum: mm',
                'door_deg':'Front door opening: degrees',
                'ams_lid_deg':'AMS lid opening: degrees',
                'nozzle_select_mm':'Nozzle cap selector: 0 main active / 20.5 auxiliary active; estimated lift'}
pose = dict(data['parameters']['default_pose'], door_deg=105.0)
for key, value in pose.items():
    control[key] = float(value)
    lo, hi = data['parameters']['limits'][key]
    control.id_properties_ui(key).update(min=lo, max=hi, soft_min=lo, soft_max=hi,
                                         description=descriptions[key])

link_objects = {}
collections = {}
for name, spec in data['links'].items():
    obj = bpy.data.objects.new('Frame - '+name, None)
    frames.objects.link(obj)
    obj.parent = link_objects[spec['parent']] if spec['parent'] else control
    obj.location = spec['origin']
    obj.empty_display_size = .015
    obj.empty_display_type = 'PLAIN_AXES'
    obj['source_link'] = name
    if spec.get('key'):
        key = spec['key']
        axis = next(i for i, value in enumerate(spec['axis']) if value)
        is_linear = spec['type'] == 'prismatic'
        driver = obj.driver_add('location' if is_linear else 'rotation_euler', axis).driver
        var = driver.variables.new(); var.name = 'q'; var.type = 'SINGLE_PROP'
        var.targets[0].id = control; var.targets[0].data_path = f'["{key}"]'
        factor = spec['axis'][axis] * spec.get('multiplier', 1) * (.001 if is_linear else math.pi/180)
        origin = spec['origin'][axis] if is_linear else 0
        driver.expression = f'{origin:.16g} + q * {factor:.16g}'
    link_objects[name] = obj
    collections[name] = collection(name, visual)

def linear_color(code):
    rgb = [int(code[i:i+2],16)/255 for i in (1,3,5)]
    return [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in rgb]

materials = {}
objects = {}
def door_visibility(obj, collision_only=False):
    for prop in (['hide_viewport'] if collision_only else ['hide_viewport','hide_render']):
        driver=obj.driver_add(prop).driver
        var=driver.variables.new();var.name='installed';var.type='SINGLE_PROP'
        var.targets[0].id=control;var.targets[0].data_path='["door_installed"]'
        driver.expression='not installed'

for part in data['parts']:
    mesh = bpy.data.meshes.new(part['name']+' mesh')
    mesh.from_pydata(part['vertices'], [], part['faces']); mesh.update()
    if part.get('normals'):
        mesh.use_auto_smooth = True
        for face in mesh.polygons: face.use_smooth = True
        mesh.normals_split_custom_set_from_vertices(part['normals'])
    obj = bpy.data.objects.new(part['name']+' | '+part['label'], mesh)
    obj.parent = link_objects[part['link']]
    collections[part['link']].objects.link(obj)
    obj['source_part'] = part['name']; obj['source_link'] = part['link']
    obj['provenance'] = part['source_group']
    obj['geometry_status'] = part.get('geometry_status', 'unmeasured source visual CAD')
    obj['inspection_group'] = part.get('inspection_group', '')
    if part['link']=='door':door_visibility(obj)
    key = (part['color'],part['opacity'],part['metallic'],part['roughness'],part.get('transmission',0),part.get('emission_strength',0))
    if key not in materials:
        mat = bpy.data.materials.new(f'X2D material {len(materials):02d}')
        mat.use_nodes = True
        rgba = (*linear_color(part['color']),part['opacity'])
        mat.diffuse_color = rgba
        bsdf = mat.node_tree.nodes.get('Principled BSDF')
        bsdf.inputs['Base Color'].default_value = rgba
        bsdf.inputs['Metallic'].default_value = part['metallic']
        bsdf.inputs['Roughness'].default_value = part['roughness']
        bsdf.inputs['Alpha'].default_value = part['opacity']
        if part.get('emission_strength'):
            bsdf.inputs['Emission Color'].default_value=(*linear_color(part['emission_color']),1.)
            bsdf.inputs['Emission Strength'].default_value=part['emission_strength']
        if part.get('transmission'):
            bsdf.inputs['Base Color'].default_value=(*linear_color(part['glass_color']),1.)
            bsdf.inputs['Alpha'].default_value=1.
            bsdf.inputs['Transmission Weight'].default_value=part['transmission']
            bsdf.inputs['IOR'].default_value=part['ior']
        elif part['opacity'] < 1:
            mat.blend_method = 'BLEND'
            mat.use_screen_refraction = True
        materials[key] = mat
    mesh.materials.append(materials[key]); objects[part['name']] = obj
    if part.get('deform'):
        obj.shape_key_add(name='Basis')
        for delta_key,pose_key in [('dx','head_x_mm'),('dy','head_y_mm')]:
            sk=obj.shape_key_add(name=pose_key);sk.slider_min=-1.;sk.slider_max=1.
            for point,base,delta in zip(sk.data,part['vertices'],part['deform'][delta_key]):
                point.co=Vector(base)+128*Vector(delta)
            driver=sk.driver_add('value').driver
            var=driver.variables.new();var.name='q';var.type='SINGLE_PROP'
            var.targets[0].id=control;var.targets[0].data_path=f'["{pose_key}"]'
            driver.expression='(q-128)/128'


for part in data['collisions']:
    obj = bpy.data.objects.new('Collision - '+part['name'], objects[part['name']].data)
    collision.objects.link(obj)
    obj.parent = link_objects[part['link']]
    obj.display_type = 'WIRE'; obj.hide_render = True
    obj['source_part'] = part['name']
    if part['link']=='door':door_visibility(obj,collision_only=True)

reference_paths=list((ROOT/'sources/official-reference').glob('*.png'))
reference_paths += [p for p in (ROOT/'sources/assembly-reference').iterdir() if p.suffix in ('.jpg','.png')]
reference_paths += [p for p in (ROOT/'sources/interior-reference').iterdir() if p.suffix in ('.jpg','.png','.webp')]
reference_paths += list((ROOT/'sources/user-interior-reference').glob('*.jpg'))
reference_paths += [p for p in (ROOT/'sources/extruder-reference').iterdir() if p.suffix in ('.jpg','.png','.webp')]
reference_paths += [p for p in (ROOT/'sources/drive-reference').iterdir() if p.name.endswith(('fac207.png','fac208.png','38-ab-motor.png','install_position.jpg'))]
for path in reference_paths:
    image = bpy.data.images.load(str(path), check_existing=True)
    image.use_fake_user = True
    image.pack()

def point_at(obj, target):
    obj.rotation_euler = (Vector(target)-obj.location).to_track_quat('-Z','Y').to_euler()

cam_data = bpy.data.cameras.new('X2D overview camera')
camera = bpy.data.objects.new(cam_data.name, cam_data); studio.objects.link(camera)
camera.location = (1.0,-1.55,.95); point_at(camera,(0,0,.33))
cam_data.lens = 58; cam_data.clip_start = .005
scene.camera = camera
for name, location, power, size in [('Key',(1,-1,1.6),65,1.2),
                                    ('Fill',(-1,-.2,.9),25,1),
                                    ('Rim',(.3,1,1.5),75,1)]:
    lamp = bpy.data.lights.new(name, 'AREA'); lamp.energy = power; lamp.shape = 'DISK'; lamp.size = size
    obj = bpy.data.objects.new(name,lamp);studio.objects.link(obj);obj.location=location;point_at(obj,(0,0,.35))
light_config=json.loads((ROOT/'interior_dimensions.json').read_text())['lighting']
for i,spec in enumerate(light_config['emitters']):
    lamp=bpy.data.lights.new('X2D chamber LED light'+('' if i==0 else str(i+1)),'AREA')
    lamp.shape='RECTANGLE';lamp.size=spec['width_m'];lamp.size_y=spec['height_m']
    lamp.energy=light_config['blender_power_w'];lamp.color=(1,.94,.84)
    obj=bpy.data.objects.new(lamp.name,lamp);frames.objects.link(obj)
    obj.parent=link_objects['base'];obj.location=spec['position_m']
    obj.rotation_euler=[math.radians(v) for v in spec['rotation_xyz_deg']]
    obj['photometrically_calibrated']=False
scene.world.use_nodes = True
scene.world.node_tree.nodes['Background'].inputs['Color'].default_value=(.7,.7,.7,1)
scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.2
scene.view_settings.view_transform='AgX'
scene.render.engine = 'CYCLES';scene.cycles.device='CPU';scene.cycles.samples=48
scene.cycles.use_denoising = False
scene.render.resolution_x=1000;scene.render.resolution_y=1000;scene.render.resolution_percentage=100
scene.render.film_transparent=True
scene.render.image_settings.file_format='PNG'

readme = bpy.data.texts.new('START HERE - X2D.txt')
readme.write('''Bambu Lab X2D Combo - AX4LAB editable model

Select "X2D CONTROLS - mm and degrees" and open Object Properties > Custom Properties.
head_x_mm / head_y_mm / bed_down_mm / door_deg / ams_lid_deg drive the existing kinematic frames.
All geometry is stored in metres; UI length units display millimetres.
Visuals are separated by link and part. Collision surfaces are a separate hidden collection.
Official X2D SKU and user-supplied installed-product reference photos are packed into this file
(Image Editor image selector). See docs/assembly-photo-audit.md for remaining differences.
User photographs are private modelling references; no public redistribution is authorized.

Photo-derived dimensions are not factory-calibrated dimensions. See docs/photo-reconstruction.md.
This file does not connect to a printer or robot. Moving these properties changes only this scene.
Edits here do not automatically update the existing USD/URDF exports or live robot environment.
The installed Ubuntu ARM64 Blender 4.0.2 build has no native USD export; the existing build.py/pxr
conversion remains the USD path. Do not label a Blender-only edit as already deployed to MoveIt.
''')

bpy.context.view_layer.objects.active=control
control.select_set(True)
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == 'VIEW_3D':
            space=area.spaces.active
            space.clip_start=.001;space.clip_end=100
            space.shading.color_type='MATERIAL'
            space.region_3d.view_location=(0,0,.34)
            space.region_3d.view_distance=1.5
            space.region_3d.view_rotation=camera.rotation_euler.to_quaternion()
        elif area.type == 'PROPERTIES':
            area.spaces.active.context='OBJECT'
bpy.context.view_layer.update()
OUT.parent.mkdir(exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(OUT),compress=True)
print('X2D_BLEND_SAVED',str(OUT),len(objects),'visual meshes')
