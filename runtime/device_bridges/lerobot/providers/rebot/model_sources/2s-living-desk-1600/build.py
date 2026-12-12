#!/usr/bin/env python3
"""Independent photo-derived desk asset. No printer imports or hardware access.

Run with FreeCAD, numpy, trimesh and pxr on PYTHONPATH. All CAD inputs are mm;
STL/GLB/USD/URDF/viewer output geometry is metres. STEP retains mm.
"""
import hashlib
import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import FreeCAD as App
import Part
import MeshPart
import numpy as np
import trimesh
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, UsdPhysics

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'exports';(OUT/'meshes').mkdir(parents=True,exist_ok=True)
P=json.loads((ROOT/'parameters.json').read_text())
D={k:v['value'] for k,v in P['dimensions'].items()}
A=P['appearance'];V=App.Vector
W,L,H,T=[D[k] for k in ('width','depth','height','top_thickness')]
assert H==D['underside_height']+T
R=D['leg_outer_diameter']/2
CX=W/2-D['leg_outer_edge_inset_x']-R
CY=L/2-D['leg_outer_edge_inset_y']-R
assert 0<D['leg_wall_thickness']<R and H>T+100
parts=[];collisions=[];solids=[]

def box(center,size,r=0):
    s=Part.makeBox(*size,V(*[c-d/2 for c,d in zip(center,size)]))
    return s.makeFillet(r,s.Edges) if r else s

def cylinder(x,y,z,r,h):return Part.makeCylinder(r,h,V(x,y,z))

def tabletop_outline():
    # Counterclockwise perimeter. Front edge (-Y) is straight; the shallow
    # open cable notch belongs on the rear (+Y), not in the seating edge.
    r=D['top_corner_radius'];pts=[]
    def arc(x,y,a0):
        for a in np.linspace(a0,a0+90,21):
            q=math.radians(a);pts.append((x+r*math.cos(q),y+r*math.sin(q)))
    arc(W/2-r,-L/2+r,-90)
    arc(W/2-r,L/2-r,0)
    n=D['notch_width']/2;s=D['notch_transition_width'];depth=D['notch_depth']
    pts.append((n,L/2))
    for t in np.linspace(0,1,17)[1:]:pts.append((n-s*t,L/2-depth*(1-math.cos(math.pi*t))/2))
    pts.append((-n+s,L/2-depth))
    for t in np.linspace(0,1,17)[1:]:pts.append((-n+s-s*t,L/2-depth*(1+math.cos(math.pi*t))/2))
    arc(-W/2+r,L/2-r,90)
    arc(-W/2+r,-L/2+r,180)
    return pts

OUTLINE=tabletop_outline()
def plate(z,h):
    vs=[V(x,y,z) for x,y in OUTLINE]
    return Part.Face(Part.makePolygon(vs+[vs[0]])).extrude(V(0,0,h))

def mesh(shape):
    if shape.isNull() or not shape.isValid():raise ValueError('Invalid CAD shape')
    m=MeshPart.meshFromShape(Shape=shape,LinearDeflection=.12,AngularDeflection=.10,Relative=False)
    vv,ff=m.Topology
    return dict(vertices=(np.array([list(v) for v in vv])/1000).round(9).tolist(),faces=[list(f) for f in ff])

def add(name,shape,color,group,collision=True,roughness=.42,metallic=0.,status='photo_estimate'):
    item=dict(name=name,group=group,color=color,roughness=roughness,metallic=metallic,status=status,**mesh(shape))
    parts.append(item);solids.append((name,shape))
    if collision:collisions.append(dict(name=name,**{k:item[k] for k in ('vertices','faces')}))

# White skins with a layered-looking edge. Only one full-thickness top collider.
skin=.5;n=A['edge_layers'];dz=(T-2*skin)/n
add('top_white_surface',plate(H-skin,skin),A['white'],'top',False,.31,status='label_dimensions')
add('top_underside',plate(H-T,skin),A['white'],'top',False,.48,status='label_dimensions')
for i in range(n):
    add(f'birch_edge_{i:02d}',plate(H-T+skin+i*dz,dz),A['edge_light'] if i%2==0 else A['edge_dark'],'edge',False,.5)
collisions.append(dict(name='tabletop',**mesh(plate(H-T,T))))

# Four independent round steel legs. User's 11 mm refers to the outside of
# the circle, so each centre is 11 + 40/2 = 31 mm in from BOTH end lines.
leg_centres=[]
for sx,sy,name in [(-1,-1,'front_left'),(1,-1,'front_right'),(-1,1,'rear_left'),(1,1,'rear_right')]:
    x,y=sx*CX,sy*CY;leg_centres.append([x,y])
    mount_z=H-T-3;bottom=D['foot_height']
    tube=cylinder(x,y,bottom,R,mount_z-bottom).cut(cylinder(x,y,bottom-1,R-D['leg_wall_thickness'],mount_z-bottom+2))
    add('leg_'+name,tube,A['steel_white'],'legs',roughness=.32,status='user_diameter_and_outer_inset')
    add('foot_'+name,cylinder(x,y,1,R-.4,bottom-1),A['steel_white'],'feet',roughness=.52)
    add('foot_pad_'+name,cylinder(x,y,0,R-1,1),'#646b67','feet',roughness=.8)
    mounting=cylinder(x,y,mount_z,25,3)
    for dx in (-15.5,15.5):
        for dy in (-15.5,15.5):mounting=mounting.cut(cylinder(x+dx,y+dy,mount_z-.1,2.4,3.2))
    add('mount_'+name,mounting,A['steel_white'],'frame',roughness=.35)
    for j,(dx,dy) in enumerate([(-15.5,-15.5),(-15.5,15.5),(15.5,-15.5),(15.5,15.5)]):
        bolt=cylinder(x+dx,y+dy,mount_z-1.3,3.3,1.3)
        bolt=bolt.cut(box((x+dx,y+dy,mount_z-1.1),(4,.8,.5)))
        add(f'bolt_{name}_{j}',bolt,'#a3aba7','fasteners',False,.26,.7)

# Actual underside photograph: one longitudinal spine with a Y fork at each
# end, connecting four corner legs. Section/fork distances remain estimates.
z=H-T-D['frame_height']/2
def beam(a,b):
    dx,dy=b[0]-a[0],b[1]-a[1];length=math.hypot(dx,dy)
    s=box((0,0,z),(length,D['frame_width'],D['frame_height']),1)
    s.rotate(V(),V(0,0,1),math.degrees(math.atan2(dy,dx)))
    s.translate(V((a[0]+b[0])/2,(a[1]+b[1])/2,0))
    return s
fork=D['frame_fork_x']
add('frame_spine',beam((-fork,0),(fork,0)),A['steel_white'],'frame',roughness=.4)
for sx in (-1,1):
    for sy in (-1,1):
        end=(sx*(CX-14),sy*(CY-14))
        add(f'frame_fork_{sx+1}_{sy+1}',beam((sx*fork,0),end),A['steel_white'],'frame',roughness=.4)

# Rear cable basket, open upward and slotted at its outer lip. It is separate
# from the top outline and can be inspected from below.
tw,td,th=[D[k] for k in ('tray_width','tray_depth','tray_height')]
tx,ty,tz=0,L/2-D['notch_depth']-td/2-4,H-T-th
tray=box((tx,ty,tz+th/2),(tw,td,th),3)
tray=tray.cut(box((tx,ty,tz+2+th/2),(tw-4,td-4,th),2))
for xx in np.linspace(-tw/2+18,tw/2-18,10):
    tray=tray.cut(box((xx,ty+td/2,tz+th-11),(11,12,25),2))
for xx in np.linspace(-tw/2+20,tw/2-20,9):
    tray=tray.cut(box((xx,ty,tz+1),(10,td-24,5),2))
add('rear_cable_tray',tray,A['white'],'tray',roughness=.51)
for sx in (-1,1):
    add(f'tray_mount_{sx+1}',box((sx*(tw/2-12),ty,H-T-2),(18,td-12,4),1),A['steel_white'],'tray')

def linear(c):
    a=[int(c[i:i+2],16)/255 for i in (1,3,5)]
    return [x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in a]

# Export one static USD asset, with a reusable top-surface reference frame.
stage=Usd.Stage.CreateNew(str(OUT/'desk_1600.usda'))
UsdGeom.SetStageMetersPerUnit(stage,1);UsdGeom.SetStageUpAxis(stage,'Z')
root=UsdGeom.Xform.Define(stage,'/Desk1600');stage.SetDefaultPrim(root.GetPrim())
root.GetPrim().SetCustomData({'independentAsset':True,'heightUserMeasured':True,'source':'parameters.json / sources/index.json'})
UsdGeom.Xform.Define(stage,'/Desk1600/TabletopSurface').AddTranslateOp().Set(Gf.Vec3d(0,0,H/1000))
for p in parts:
    path='/Desk1600/Visual/'+p['name'];m=UsdGeom.Mesh.Define(stage,path)
    m.CreatePointsAttr(p['vertices']);m.CreateFaceVertexCountsAttr([3]*len(p['faces']));m.CreateFaceVertexIndicesAttr(np.asarray(p['faces']).ravel().tolist())
    m.CreateSubdivisionSchemeAttr('none');m.CreateDoubleSidedAttr(True)
    mat=UsdShade.Material.Define(stage,'/Desk1600/Materials/'+p['name']);s=UsdShade.Shader.Define(stage,mat.GetPath().AppendChild('Shader'))
    s.CreateIdAttr('UsdPreviewSurface');s.CreateInput('diffuseColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*linear(p['color'])))
    s.CreateInput('roughness',Sdf.ValueTypeNames.Float).Set(p['roughness']);s.CreateInput('metallic',Sdf.ValueTypeNames.Float).Set(p['metallic'])
    mat.CreateSurfaceOutput().ConnectToSource(s.ConnectableAPI(),'surface');UsdShade.MaterialBindingAPI.Apply(m.GetPrim()).Bind(mat)
for p in collisions:
    m=UsdGeom.Mesh.Define(stage,'/Desk1600/Collision/'+p['name'])
    m.CreatePointsAttr(p['vertices']);m.CreateFaceVertexCountsAttr([3]*len(p['faces']));m.CreateFaceVertexIndicesAttr(np.asarray(p['faces']).ravel().tolist())
    m.CreateSubdivisionSchemeAttr('none');m.CreatePurposeAttr('proxy')
    UsdPhysics.CollisionAPI.Apply(m.GetPrim()).CreateCollisionEnabledAttr(True)
    UsdPhysics.MeshCollisionAPI.Apply(m.GetPrim()).CreateApproximationAttr('none')
stage.GetRootLayer().Save();stage.GetRootLayer().Export(str(OUT/'desk_1600.usdc'))

# STL resources are portable, relative to the URDF. Origin remains at floor.
urdf=ET.Element('robot',name='desk_1600');link=ET.SubElement(urdf,'link',name='desk_base')
for kind,items in [('visual',parts),('collision',collisions)]:
    for p in items:
        filename=f"meshes/{kind}_{p['name']}.stl"
        m=trimesh.Trimesh(p['vertices'],p['faces'],process=False);m.export(OUT/filename)
        e=ET.SubElement(link,kind,name=p['name']);ET.SubElement(ET.SubElement(e,'geometry'),'mesh',filename=filename)
        if kind=='visual':
            mat=ET.SubElement(e,'material',name=p['name'])
            rgb=[int(p['color'][i:i+2],16)/255 for i in (1,3,5)]
            ET.SubElement(mat,'color',rgba=' '.join(map(str,rgb+[1])))
ET.SubElement(urdf,'link',name='desk_tabletop')
j=ET.SubElement(urdf,'joint',name='tabletop_frame',type='fixed');ET.SubElement(j,'parent',link='desk_base');ET.SubElement(j,'child',link='desk_tabletop');ET.SubElement(j,'origin',xyz=f'0 0 {H/1000}')
ET.indent(urdf,'  ');(OUT/'desk_1600.urdf').write_bytes(ET.tostring(urdf,encoding='utf-8',xml_declaration=True))

scene=trimesh.Scene()
for p in parts:
    m=trimesh.Trimesh(p['vertices'],p['faces'],process=False)
    rgba=[round(v*255) for v in linear(p['color'])]+[255]
    m.visual=trimesh.visual.TextureVisuals(material=trimesh.visual.material.PBRMaterial(name=p['name'],baseColorFactor=rgba,roughnessFactor=p['roughness'],metallicFactor=p['metallic']))
    scene.add_geometry(m,node_name=p['name'],geom_name=p['name'])
# glTF requires Y-up. Other formats and scene.json remain Z-up.
scene.apply_transform(trimesh.transformations.rotation_matrix(-math.pi/2,[1,0,0]))
scene.export(OUT/'desk_1600.glb')

doc=App.newDocument('Desk1600')
objects=[]
for name,shape in solids:
    o=doc.addObject('PartDesign::Feature',name);o.Label=name;o.Shape=shape;objects.append(o)
doc.recompute();Part.export(objects,str(OUT/'desk_1600.step'));doc.saveAs(str(OUT/'desk_1600.FCStd'));App.closeDocument(doc.Name)

data=dict(parameters=P,parts=parts,collisions=collisions,anchors={'floor':[0,0,0],'tabletop':[0,0,H/1000]},leg_centres_mm=leg_centres)
temporary=ROOT/'scene.json.tmp';temporary.write_text(json.dumps(data,separators=(',',':')));temporary.replace(ROOT/'scene.json')
report={'visual_parts':len(parts),'collision_parts':len(collisions),'leg_centres_mm':leg_centres,'dimensions_mm':[W,L,H],
        'height_user_measured':True,'hardware_connected':False,'printer_dependency':False}
(OUT/'build_report.json').write_text(json.dumps(report,indent=2))
revision=hashlib.sha256((ROOT/'scene.json').read_bytes()).hexdigest()[:16]
(ROOT/'revision.json').write_text(json.dumps({'revision':revision}))
print(json.dumps(report,indent=2))
