"""Reopen saved model, check driven frame movement, and render one preview."""
import json
from pathlib import Path
import bpy
from mathutils import Vector

ROOT=Path(__file__).resolve().parent
bpy.ops.wm.open_mainfile(filepath=str(ROOT/'exports/x2d_combo.blend'))
control=bpy.data.objects['X2D CONTROLS - mm and degrees']
keys=('head_x_mm','head_y_mm','bed_down_mm','door_deg','ams_lid_deg','nozzle_select_mm')
original={k:float(control[k]) for k in keys}
report={'blender':bpy.app.version_string,'hardware_connected':False,'checks':{}}
manifest=json.loads((ROOT/'exports/asset_manifest.json').read_text())
def pose(values):
    for k,v in values.items():control[k]=float(v)
    control.update_tag(refresh={'OBJECT'})
    bpy.context.view_layer.update()
    return bpy.context.evaluated_depsgraph_get()

try:
    for installed in (False,True):
        control['door_installed']=installed
        deps=pose({})
        for obj in bpy.data.objects:
            if obj.get('source_link')=='door' and obj.type=='MESH':
                assert obj.hide_render is not installed and obj.hide_viewport is not installed
            if obj.get('source_part') in ('g03_b001','g03_b002') and not obj.name.startswith('Collision - '):
                assert not obj.hide_render and not obj.hide_viewport
    report['checks']['door_removal_driver_retains_fixed_hinges']=True
    for x,y,z in [(0,0,0),(200,75,240),(256,256,260)]:
        deps=pose(dict(head_x_mm=x,head_y_mm=y,bed_down_mm=z))
        head=bpy.data.objects['Frame - toolhead_x'].evaluated_get(deps).matrix_world.translation
        bed=bpy.data.objects['Frame - bed_z'].evaluated_get(deps).matrix_world.translation
        expected_head=Vector(((x-128)/1000,(y-138)/1000,.3422))
        expected_bed=Vector(manifest['links']['bed_z']['origin'])+Vector((0,0,-z/1000))
        error=max((head-expected_head).length,(bed-expected_bed).length)
        assert error<1e-6,(x,y,z,error)
    report['checks']['head_and_bed_drivers_three_poses']=True
    for x,y in [(0,0),(256,256),(83,193)]:
        deps=pose(dict(head_x_mm=x,head_y_mm=y))
        for item in manifest['deforming_parts']:
            obj=next(o for o in bpy.data.objects if o.get('source_part')==item['name'] and not o.name.startswith('Collision - '))
            evaluated=obj.evaluated_get(deps)
            for vertex,base,dx,dy in zip(evaluated.data.vertices,item['vertices'],item['dx'],item['dy']):
                expected=Vector(base)+(x-128)*Vector(dx)+(y-128)*Vector(dy)
                assert (vertex.co-expected).length<2e-6
    for selection in (0.,20.5):
        deps=pose(dict(nozzle_select_mm=selection))
        aux=bpy.data.objects['Frame - aux_hotend'].evaluated_get(deps).matrix_world.translation
        head=bpy.data.objects['Frame - toolhead_x'].evaluated_get(deps).matrix_world.translation
        assert abs(aux.z-head.z-(.004-selection/20.5*.008))<1e-6
    report['checks']['belt_shape_keys_and_coupled_aux_hotend']=True
    for coll in bpy.data.collections['X2D - Collision surfaces (hidden)'].objects:
        source=coll['source_part']
        visual=next(o for o in bpy.data.objects if o.get('source_part')==source and not o.name.startswith('Collision - '))
        assert coll.parent==visual.parent and coll.data==visual.data,source
    report['checks']['collision_geometry_shares_visual_mesh_and_parent']=True
    report['checks']['packed_reference_photos']=sum(im.packed_file is not None for im in bpy.data.images)
    expected_photos=len(list((ROOT/'sources/official-reference').glob('*.png')))+len([p for p in (ROOT/'sources/assembly-reference').iterdir() if p.suffix in ('.jpg','.png')])
    expected_photos+=len([p for p in (ROOT/'sources/interior-reference').iterdir() if p.suffix in ('.jpg','.png','.webp')])
    expected_photos+=len(list((ROOT/'sources/user-interior-reference').glob('*.jpg')))
    expected_photos+=len([p for p in (ROOT/'sources/extruder-reference').iterdir() if p.suffix in ('.jpg','.png','.webp')])
    expected_photos+=len([p for p in (ROOT/'sources/drive-reference').iterdir() if p.name.endswith(('fac207.png','fac208.png','38-ab-motor.png','install_position.jpg'))])
    assert report['checks']['packed_reference_photos']==expected_photos
    glass=bpy.data.objects['g04_b000 | Smoked glazing'].data.materials[0].node_tree.nodes['Principled BSDF']
    assert glass.inputs['Transmission Weight'].default_value>.9 and glass.inputs['Alpha'].default_value==1
    report['checks']['glass_transmission_not_diffuse_alpha']=True
    assert bpy.data.lights['X2D chamber LED light'].energy>0
    assert bpy.data.lights['X2D chamber LED light2'].energy>0
    emitter=bpy.data.objects['interior_chamber_led | Upper-side chamber LED diffusers'].data.materials[0].node_tree.nodes['Principled BSDF']
    assert emitter.inputs['Emission Strength'].default_value>0
    report['checks']['chamber_led_emits_light']=True
    report['native_usd_export_available']=bpy.app.build_options.usd
    report['passed']=True
finally:
    pose(original)
    (ROOT/'exports/blender_validation.json').write_text(json.dumps(report,indent=2))
    print('X2D_BLENDER_VALIDATION',json.dumps(report))

bpy.context.scene.render.filepath=str(ROOT/'previews/blender-overview.png')
bpy.ops.render.render(write_still=True)
