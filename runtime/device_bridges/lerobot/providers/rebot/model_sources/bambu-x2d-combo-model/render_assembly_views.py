"""Render retained product-audit views; does not change the saved model."""
from pathlib import Path
import bpy
from mathutils import Vector
ROOT=Path(__file__).resolve().parent
bpy.ops.wm.open_mainfile(filepath=str(ROOT/'exports/x2d_combo.blend'))
scene=bpy.context.scene
scene.cycles.samples=160
scene.cycles.adaptive_threshold=.015
scene.render.film_transparent=False
scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.6
control=bpy.data.objects['X2D CONTROLS - mm and degrees']
control['door_deg']=0.;control['head_x_mm']=190.;control['head_y_mm']=45.
control.update_tag(refresh={'OBJECT'})
bpy.context.view_layer.update()
cam=scene.camera
def view(name,position,target,lens=58):
    cam.location=position
    cam.rotation_euler=(Vector(target)-cam.location).to_track_quat('-Z','Y').to_euler()
    cam.data.lens=lens
    scene.render.filepath=str(ROOT/'previews'/name)
    bpy.ops.render.render(write_still=True)
view('assembly-overview.png',(.95,-1.65,.82),(0,0,.34))
view('assembly-feeders.png',(.33,-.78,.73),(0,-.01,.58),68)
