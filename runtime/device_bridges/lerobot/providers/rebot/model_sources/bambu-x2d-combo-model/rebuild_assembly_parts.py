#!/usr/bin/env python3
"""Visible assembly details from retained official photographs, in millimetres.

These are photo-proportioned visual reconstructions, not dimensioned factory
parts. Preserves the previous machine envelope, joints and nozzle datum.
"""
import json
import math
from pathlib import Path
import FreeCAD as App
import Part
import MeshPart
from rebuild_photo_parts import box, cyl, panel, rounded_points, ring, join

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'sources/assembly-reconstruction'
V=App.Vector
P=json.loads((ROOT/'parameters.json').read_text())
BASE=P['dimensions']['ams_base_height_mm']['value']
SCALE=226/226.2
HINGE=[0,177,BASE+(596-481)*SCALE]
parts=[]; solids=[]
BLACK='#181a1c'; SHELL='#252628'; SILVER='#969c9b'

def add(name,label,shape,link='base',color=SHELL,collide=True,group='assembly',glass=False):
    if shape.isNull() or not shape.isValid():raise ValueError(name+' invalid solid')
    mesh=MeshPart.meshFromShape(Shape=shape,LinearDeflection=.16,AngularDeflection=.16,Relative=False)
    v,f=mesh.Topology
    row=dict(name='assembly_'+name,label=label,link=link,
             source_group='Official assembled product photo reconstruction',
             vertices_mm=[list(x) for x in v],faces=[list(x) for x in f],
             color=color,opacity=1.,metallic=.08,roughness=.48,collide=collide,
             inspection_group=group,geometry_status='photo_proportioned_unmeasured',
             reference='assembly_dimensions.json')
    if glass:row.update(opacity=.16,metallic=0.,roughness=.025,transmission=.94,
                        ior=1.49,glass_color='#c0cac3',thickness_m=.0015)
    parts.append(row);solids.append((row['name'],link,shape))

def ams(shape,lid=False):
    # The same source datum conversion as model.py, with only affine Z scaling.
    mat=App.Matrix();mat.A33=SCALE;mat.A34=BASE-481*SCALE
    s=shape.transformGeometry(mat)
    if lid:s.translate(V(*[-x for x in HINGE]))
    return s

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    # AMS 2 Pro feeder: rounded grey motor sleeve, transparent mechanism cover,
    # orange gears/spring and white input funnel, all visible in official photo.
    for i,x in enumerate((-127.5,-42.5,42.5,127.5)):
        add(f'feeder_motor_{i}','AMS feeder rounded motor sleeve',
            ams(cyl((x,-78,520),22,37)),color='#646968',collide=False,group='ams')
        body=box((x,-77,568),(48,38,42),4)
        inside=box((x,-77,569),(44,34,42),3)
        cover=body.cut(inside)
        add(f'feeder_cover_{i}','AMS transparent feeder cover',ams(cover),
            color='#424946',collide=False,group='ams',glass=True)
        add(f'feeder_back_{i}','AMS feeder mechanism backplate',
            ams(box((x,-63,566),(40,3,35),1)),color=BLACK,collide=False,group='ams')
        gears=[]
        for offset in (-10,10):
            center=(x+offset,-93,568)
            g=ring(center,6.6,1.7,6,(0,1,0))
            teeth=[]
            for j in range(14):
                t=box((center[0]+6.5,-90,center[2]),(2.2,6,1.8))
                t.rotate(V(center[0],0,center[2]),V(0,1,0),j*360/14);teeth.append(t)
            gears += [g,*teeth]
        add(f'feeder_gears_{i}','AMS visible orange feeder gears',ams(join(gears)),
            color='#a76613',collide=False,group='ams')
        spring=join([ring((x,-91,554+j*1.5),3.5,2.1,.65,(0,0,1)) for j in range(7)])
        add(f'feeder_spring_{i}','AMS feeder spring representation',ams(spring),
            color='#bb8a36',collide=False,group='ams')
        funnel=Part.makeCone(5.4,10,6,V(x,-78,584)).cut(cyl((x,-78,583),2,9))
        funnel=funnel.fuse(box((x,-85,584),(19,10,3),1))
        add(f'feeder_funnel_{i}','AMS white filament input funnel',ams(funnel),
            color='#c5c9c5',collide=False,group='ams')
    # The semi-circular lid is real and retained. Replace the generic rectangular
    # latch with the circular silver tab and add the rim seen in the lid service photo.
    latch=cyl((0,-104,596),10,3,(0,-1,0))
    add('ams_latch','AMS circular lid latch',ams(latch,True),'ams_lid',SILVER,group='ams')
    bar=box((0,-97,592),(323,7,5),1.8)
    add('ams_front_rim','AMS front gasket and hinge trim',ams(bar,True),'ams_lid',BLACK,group='ams')
    for side in (-1,1):
        wall=box((side*181,37,558),(10,278,70),2)
        grooves=[box((side*185.6,y,556),(1.2,1.4,65)) for y in (-75,-32,11,54,97,140)]
        wall=wall.cut(join(grooves))
        add(f'ams_end_{side+1}','AMS molded side wall with vertical recesses',ams(wall),group='ams')
    # Rear chamber heater cover and purge opening: installed relation visible in
    # X2D replace-chamber-heater-unit photos. Depth and exact radii remain estimates.
    outline=[(-148,38),(149,38),(149,310),(143,330),(101,330),
             (101,275),(92,265),(61,265),(52,276),(52,330),
             (-114,330),(-125,319),(-148,313)]
    # Rear service photos reverse X. The opening is LEFT of the centre Z
    # screw when viewed through the front door (X2D installation photo 004).
    outline=[(-x,z) for x,z in reversed(outline)]
    heater=panel(outline,174,11)
    slots=[box((-25+i*2.4,173.8,62),(1.1,4,22)) for i in range(54)]
    slots += [cyl((x,173,z),2.4,14,(0,1,0)) for x,z in [(-104,294),(23,295),(-127,78),(128,83)]]
    heater=heater.cut(join(slots))
    add('heater_cover','X2D rear chamber heater cover with lower intake slots',heater)
    # Legacy chute representation follows the corrected front-view opening;
    # interior reconstruction supersedes it with the FAC209 housing.
    chute=panel(rounded_points(-77,300,43,63,11),170,2)
    add('purge_chute','X2D rear purge chute face',chute,color='#858d8c')
    # The source side blower was a plain cuboid. Keep its conservative envelope,
    # add the visible elongated outlet and housing seam instead of invented ducts.
    blower=box((-153,43,273),(35,109,81),5)
    blower=blower.cut(box((-134.5,42,284),(5,89,9),1.8))
    add('aux_blower','Auxiliary part cooling housing and outlet',blower)
    # Live-view camera and chamber LED are visible under the upper front fascia.
    add('live_camera','Chamber live-view camera housing',box((-130,-174,399),(25,16,13),2))
    add('live_camera_lens','Chamber camera lens',cyl((-130,-183,398),4,1.4,(0,1,0)),color='#10171a',collide=False)
    add('chamber_led','Front chamber light strip',box((30,-188,408),(192,3,3),.8),color='#dfe4d9',collide=False)
    replace=['g10_b003','g10_b004','g10_b010','g05_b016','g05_b017']
    replace += [f'g{g:02d}_b{b:03d}' for g in (13,15,17,19) for b in range(5)]
    for row in parts:
        (OUT/(row['name']+'.json')).write_text(json.dumps(row,separators=(',',':')))
    (OUT/'manifest.json').write_text(json.dumps(dict(parts=[{k:v for k,v in p.items() if k not in ('vertices_mm','faces')} for p in parts],replaces=replace),indent=2))
    for link in sorted(set(l for _,l,_ in solids)):
        join([s for _,l,s in solids if l==link]).exportStep(str(OUT/(link+'_local.step')))
    print(json.dumps(dict(parts=len(parts),replaces=len(replace))))

if __name__=='__main__':main()
