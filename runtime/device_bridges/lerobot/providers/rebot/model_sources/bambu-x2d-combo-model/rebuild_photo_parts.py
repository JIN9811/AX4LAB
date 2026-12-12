#!/usr/bin/env python3
"""Reconstruct visible X2D service parts as solids; no hardware or network access.

Run with FreeCAD's Python and lib directory on PYTHONPATH. Normal asset builds
use the retained tessellations, so they do not require FreeCAD. Dimensions that
come from photographs, rather than a drawing, are recorded in photo_dimensions.
"""
import json
import math
from pathlib import Path
import FreeCAD as App
import Part
import MeshPart

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'sources/photo-reconstruction'
V=App.Vector
P=json.loads((ROOT/'parameters.json').read_text())
D=json.loads((ROOT/'photo_dimensions.json').read_text())
H=D['toolhead']
PROFILES=json.loads((ROOT/'sources/photo-profiles.json').read_text())
parts=[]
solids=[]
BLACK='#202426'; DARK='#313538'; GREY='#71797a'; SILVER='#a7b1b3'

def box(center,size,r=0):
    s=Part.makeBox(*size,V(*[c-d/2 for c,d in zip(center,size)]))
    if r:s=s.makeFillet(r,s.Edges)
    return s

def cyl(center,r,length,axis=(0,0,1)):
    return Part.makeCylinder(r,length,V(*center),V(*axis))

def rounded_points(cx,cy,w,h,r):
    pts=[]
    for x,y,start in [(cx+w/2-r,cy-h/2+r,-90),(cx+w/2-r,cy+h/2-r,0),
                      (cx-w/2+r,cy+h/2-r,90),(cx-w/2+r,cy-h/2+r,180)]:
        for j in range(9):
            a=math.radians(start+j*90/8);pts.append((x+r*math.cos(a),y+r*math.sin(a)))
    return pts

def panel(points,base,depth,plane='xz'):
    vs=[V(x,base,y) if plane=='xz' else V(x,y,base) for x,y in points]
    return Part.Face(Part.makePolygon(vs+[vs[0]])).extrude(V(0,depth,0) if plane=='xz' else V(0,0,depth))

def ring(center,ro,ri,length,axis=(0,1,0)):
    return cyl(center,ro,length,axis).cut(cyl(center,ri,length,axis))

def join(shapes):return Part.makeCompound(shapes)

def print_face(text,center,width,height,plane='xz'):
    """Zero-thickness ink geometry. Font is a visual substitute, not OEM artwork.

    The caller supplies a 0.02 mm separation from the painted surface to avoid
    z-fighting; never add these planar faces to a collision model.
    """
    wires=Part.makeWireString(text,'/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',10,0)
    face=Part.makeFace([wire for glyph in wires for wire in glyph],'Part::FaceMakerBullseye')
    bb=face.BoundBox
    face.translate(V(-bb.Center.x,-bb.Center.y,0))
    m=App.Matrix();m.A11=width/bb.XLength;m.A22=height/bb.YLength
    face=face.transformGeometry(m)
    if plane=='xz':face.rotate(V(),V(1,0,0),90)
    elif plane=='yz':
        face.rotate(V(),V(1,0,0),90);face.rotate(V(),V(0,0,1),90)
    face.translate(V(*center))
    return face

def add(name,label,link,s,color=DARK,collide=True,group='toolhead',metal=.1,rough=.5):
    if s.isNull() or not s.isValid():raise ValueError('Invalid solid: '+name)
    m=MeshPart.meshFromShape(Shape=s,LinearDeflection=.12,AngularDeflection=.13,Relative=False)
    v,f=m.Topology
    row=dict(name=name,label=label,link=link,source_group='Official X2D photo reconstruction',
             vertices_mm=[list(q) for q in v],faces=[list(q) for q in f],
             color=color,opacity=1.,metallic=metal,roughness=rough,collide=collide,
             inspection_group=group,geometry_status='photo_reconstructed_unmeasured',
             reference='photo_dimensions.json')
    parts.append(row);solids.append((name,link,s))

def extruder(cx,w,top,lower,upper):
    """X2D main direct-drive module, based on the OEM service photo sequence.

    The FAM018 round servo stays behind its mounting plate. FAE056 is in
    front, with a single orange reduction gear and a sprung driven roller.
    The right inlet is a pass-through from the rear auxiliary extruder, NOT a
    second motor here. Tooth counts/depths are visual estimates, not gearing.
    """
    mx,mz=10.,(lower+upper)/2
    gx,gz=-5.1,mz+8
    def gear(name,x,z,ro,root,count,y,depth,color,twist=0):
        loops=[]
        for yy,phase in [(y,0),(y+depth,math.radians(twist))]:
            pts=[]
            for k in range(count):
                for a,radius in [(0,root),(.23,ro),(.65,ro),(.88,root)]:
                    q=(k+a)*2*math.pi/count+phase
                    pts.append(V(x+radius*math.cos(q),yy,z+radius*math.sin(q)))
            loops.append(Part.makePolygon(pts+[pts[0]]))
        shape=Part.makeLoft(loops,True).cut(cyl((x,y-.2,z),1.5,depth+.4,(0,1,0)))
        add(name,'Extruder visual gear (unmeasured teeth)','toolhead_x',shape,color,False,metal=.55 if color==SILVER else 0)
    motor=cyl((mx,8,mz),17,8,(0,1,0))
    ears=join([ring((mx+s*19,8,mz),3,1.6,3,(0,1,0)) for s in (-1,1)])
    add('photo_extruder_motor','FAM018 circular extruder servo and mounting ears','toolhead_x',motor.fuse(ears),SILVER,metal=.7,rough=.28)
    add('photo_extruder_motor_pcb','Round servo rear board','toolhead_x',cyl((mx,16.1,mz),15.8,.9,(0,1,0)),'#50683f',False)
    add('photo_extruder_motor_shaft','Main servo drive shaft','toolhead_x',cyl((mx,-9,mz),2,17,(0,1,0)),SILVER,False,metal=.8)
    gear('photo_extruder_pinion',mx,mz,4.5,3.8,10,-11,5,SILVER,10)
    # Hollow module surround and ribs; not the old solid cuboid motor stand-in.
    frame=box((cx,-1,76),(w-2,14,44),1.5)
    frame=frame.cut(box((cx,-3,76),(w-6,18,39),.8))
    frame=frame.cut(join([cyl((x,1,50),1.05,52) for x in (0,2*cx)]))
    add('photo_extruder_housing','Main extruder ribbed housing perimeter','toolhead_x',frame,BLACK)
    mount=panel(rounded_points(cx,70,w-5,51,3),5.5,2)
    mount=mount.cut(cyl((mx,5,mz),5.2,4,(0,1,0)))
    for x in (mx-19,mx+19):mount=mount.cut(cyl((x,5,mz),1.7,4,(0,1,0)))
    add('photo_extruder_motor_mount','Extruder motor mounting plate','toolhead_x',mount,'#4e5556',metal=.5)
    gear('photo_extruder_reduction_gear',gx,gz,12.5,11.6,50,-11.5,4,'#d98925',8)
    add('photo_extruder_reduction_hub','Reduction gear stepped hub','toolhead_x',cyl((gx,-7.5,gz),3.7,5,(0,1,0)),'#d98925',False)
    for i,x in enumerate((gx,-gx)):
        gear(f'photo_extruder_steel_gear_{i}',x,gz,5.6,4.7,18,-6,3,SILVER,12 if i==0 else -12)
        roller=Part.makeCone(4.5,4.2,2,V(x,-1,gz),V(0,1,0)).fuse(Part.makeCone(4.2,4.5,2,V(x,1,gz),V(0,1,0)))
        grooves=[]
        for j in range(36):
            a=2*math.pi*j/36
            grooves.append(cyl((x+4.45*math.cos(a),-1.2,gz+4.45*math.sin(a)),.16,4.4,(0,1,0)))
        roller=roller.cut(join(grooves))
        add(f'photo_extruder_feed_roller_{i}','Hobbed filament feed roller','toolhead_x',roller,SILVER,False,metal=.75,rough=.3)
        add(f'photo_extruder_axle_{i}','Feed roller axle and bearing','toolhead_x',
            cyl((x,-14,gz),1.5,20,(0,1,0)).fuse(ring((x,3.5,gz),3.5,1.5,2,(0,1,0))),SILVER,False,metal=.8)
    driven=box((-gx,-1,gz),(14,12,17),1.2).cut(box((-gx,-2,gz),(12,16,11),.8))
    add('photo_extruder_driven_block','Spring-loaded driven roller block','toolhead_x',driven,BLACK,False)
    spring=join([ring((11+j*.7,-1,gz+7),2.2,1.5,.32,(1,0,0)) for j in range(9)])
    add('photo_extruder_tension_spring','Driven roller pressure spring','toolhead_x',spring,SILVER,False,metal=.8)
    add('photo_extruder_tension_stop','Driven roller spring retainer','toolhead_x',box((19,-1,gz+7),(3,6,7),.7),BLACK,False)
    # Bore both routes through the rigid inlet carriers; omit flexible tubing.
    for i,x in enumerate((0,2*cx)):
        sensor=box((x,1,top-10),(12,12,15),1).cut(cyl((x,1,top-20),1.05,25))
        add(f'photo_extruder_sensor_carrier_{i}','DLB067 / DLB068 filament detector carrier','toolhead_x',sensor,BLACK)
        pcb=box((x,-5.2,top-11),(9,.8,11),.2)
        add(f'photo_extruder_sensor_pcb_{i}','Filament detector board','toolhead_x',pcb,'#24403a',False)
        for j,(z,length) in enumerate([(49,14),(79,top-20-79)] if i==0 else [(49,top-20-49)]):
            if length>0:add(f'photo_extruder_path_{i}_{j}','Rigid filament guide with open bore','toolhead_x',ring((x,1,z),2.8,1.05,length,(0,0,1)),BLACK,False)
    cover=panel([(cx-w/2+1,55),(cx+w/2-1,55),(cx+w/2-1,96),
                 (cx+13,96),(cx+13,93),(cx+5,93),(cx+5,98),
                 (cx-5,98),(cx-5,93),(cx-w/2+1,93)],-21,2)
    holes=[cyl((x,-22,z),r,4,(0,1,0)) for x,z,r in [(-13,91,1.6),(33,92,1.6),(-13,59,1.6),(33,59,1.6),(gx,gz,3.7),(22,82,4.0)]]
    cover=cover.cut(join(holes))
    add('photo_extruder_front_cover','FAE056 stepped extruder front cover','toolhead_x',cover,BLACK,group='head_cover')
    add('photo_extruder_cover_ribs','FAE056 cover reinforcement ribs','toolhead_x',
        join([box((x,-17,76),(1.2,5,31)) for x in (12,27)]+[box((cx,-17,z),(43,5,1.2)) for z in (57,94)]),BLACK,False,group='head_cover')
    screws=[ring((x,-21.4,z),2.6,1,1,(0,1,0)) for x,z in [(-13,91),(33,92),(-13,59),(33,59)]]
    add('photo_extruder_cover_screws','Extruder cover fasteners','toolhead_x',join(screws),'#464c4d',False,group='head_cover',metal=.7)
    # Installed replacement photos show the PCB across the top, not across the gears.
    add('photo_head_controller','Top toolhead connection board','toolhead_x',box((cx,9,top-4),(w-8,23,1.4)),'#27342c',False)
    add('photo_head_connectors','Top board connectors','toolhead_x',join([box((cx+dx,6,top-1),(7,5,4),.4) for dx in (-17,0,17)]),'#c0c5b6',False)
    for i,s in enumerate((-1,1)):
        arm=box((cx+s*(w/2+4),5,top-8),(18,3,2),.7)
        arm.rotate(V(cx+s*(w/2-3),5,top-8),V(0,0,1),s*20)
        add(f'photo_filament_cutter_lever_{i}','Installed metal filament cutter lever','toolhead_x',arm,SILVER,metal=.75)

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    cx=P['dimensions']['aux_nozzle_offset_x_mm']['value']/2
    w=H['front_width_mm']; h=H['front_height_mm'];bottom=H['front_bottom_mm'];top=bottom+h
    fy=H['front_y_mm']; ry=H['rod_y_mm']; r=H['rod_diameter_mm']/2
    lower=P['dimensions']['nozzle_to_lower_rod_mm']['value']+r
    upper=lower+H['rod_spacing_z_mm']
    # FAE053: tall shell, open fan intake, lower outlet, silver nameplate trim.
    outline=[(cx+x*w,bottom+z*w) for x,z in PROFILES['fae053']['points_width_normalized']]
    shell=panel(outline,fy,8)
    inside=panel(rounded_points(cx,bottom+h/2,w-4,h-4,3),fy+2,8)
    fan_z=bottom+h*.48
    shell=shell.cut(inside).cut(cyl((cx,fy-1,fan_z),22,12,(0,1,0)))
    # The photographed cover's lower duct is recessed, with a horizontal seam.
    shell=shell.cut(box((cx,fy+.15,bottom+21.5),(w+2,.6,.45)))
    # Installed photos 31100/31101 show a dark lower band. Split the existing
    # skin at its seam so the pale face does not occlude the lower duct colour.
    band_mask=box((cx,fy+4,bottom+10.75),(w+4,22,21.5))
    add('photo_head_front_shell','X2D FAE053 front shell','toolhead_x',shell.cut(band_mask),'#8e9592',group='head_cover',metal=.25,rough=.38)
    add('photo_head_front_lower_band','FAE053 dark lower fascia','toolhead_x',shell.common(band_mask),BLACK,group='head_cover')
    add('photo_head_fan_bezel','Recessed part cooling intake','toolhead_x',ring((cx,fy-.5,fan_z),22,19,2.4),BLACK,group='head_cover')
    add('photo_head_fan_hub','Part cooling impeller hub','toolhead_x',cyl((cx,fy+.4,fan_z),14.4,1.8,(0,1,0)),BLACK,False,group='head_cover')
    blades=[]
    for i in range(48):
        s=box((cx+17.6,fy+1.1,fan_z),(3.5,1.5,.7));s.rotate(V(cx,0,fan_z),V(0,1,0),i*360/48);blades.append(s)
    add('photo_head_fan_vanes','Radial part cooling impeller','toolhead_x',join(blades),'#07090a',False,group='head_cover',metal=0,rough=.9)
    add('photo_head_fan_back','Part cooling fan rear shroud','toolhead_x',cyl((cx,fy+4,fan_z),21.7,1,(0,1,0)),BLACK,False,group='head_cover',metal=0,rough=.9)
    trim=panel(rounded_points(cx,top-12,w-10,13,2),fy-.8,1.5)
    trim=trim.cut(panel(rounded_points(cx,top-12,w-15,8,1),fy-1,2))
    add('photo_head_upper_trim','FAE053 silver top surround','toolhead_x',trim,SILVER,False,group='head_cover',metal=.8,rough=.22)
    add('photo_head_nameplate','FAE053 inset badge','toolhead_x',box((cx,fy-.2,top-12),(w-16,1.4,7)),'#b6bfbd',False,group='head_cover')
    add('photo_head_print','Toolhead flat nameplate print','toolhead_x',
        print_face('Bambu Lab',(cx,fy-.92,top-12),w-20,3.7),'#414749',False,group='head_cover',metal=0)
    lip=panel([(cx-w/2+3,bottom+16),(cx+w/2-3,bottom+16),(cx+w/2-4,bottom+2),
               (cx+12,bottom),(cx+10,bottom+4),(cx-10,bottom+4),(cx-12,bottom),(cx-w/2+4,bottom+2)],fy+.1,6)
    lip=lip.cut(box((cx,fy+3,bottom+10),(w-13,12,3)))
    add('photo_head_lower_duct','FAE053 lower cooling outlet','toolhead_x',lip,BLACK,group='head_cover')
    # FAE054: rear plate has an actual 12 x 10 perforation field, not dark dots.
    rear_bottom=top-PROFILES['fae054']['height_over_width']*w
    rear=panel([(cx+x*w,rear_bottom+z*w) for x,z in PROFILES['fae054']['points_width_normalized']],29,2)
    holes=[cyl((cx+(col-5.5)*4.0,28,rear_bottom+12+row*4.0),1.18,4,(0,1,0)) for col in range(12) for row in range(10)]
    holes += [panel(rounded_points(cx+s*(w/2-3.6),top-10.8,6.5,10.6,3.2),28,4) for s in (-1,1)]
    rear=rear.cut(join(holes))
    add('photo_head_rear_cover','X2D FAE054 perforated rear cover','toolhead_x',rear,GREY,group='head_cover',metal=.35)
    # FAE055 top cover and side bearing carriers. Bores share the rod centers.
    cap=box((cx,11,top-9),(w,38,18),3)
    cap=cap.cut(box((cx,10,top-14),(w-4,34,18)))
    for x in (0,2*cx):cap=cap.cut(cyl((x,1,top-24),3.1,30))
    add('photo_head_top_cap','X2D FAE055 top cover','toolhead_x',cap,GREY,group='head_cover',metal=.3)
    for side in (-1,1):
        x=cx+side*(w/2-2)
        support=box((x,17,(lower+upper)/2),(4,22,upper-lower+18),1.8)
        for z in (lower,upper):support=support.cut(cyl((x-4,ry,z),r+.2,8,(1,0,0)))
        add(f'photo_head_bearing_{side+1}','X2D bored guide carrier','toolhead_x',support,GREY,metal=.4)
        # Installed side views 31100/31101: closed cheek, side fan and vent holes.
        cheek=box((cx+side*(w/2-1),1,top/2+4),(2,56,top-18),.8)
        cheek=cheek.cut(cyl((cx-w/2-5,0,37),10,w+10,(1,0,0)))
        for zz in (lower,upper):cheek=cheek.cut(cyl((cx-w/2-5,ry,zz),r+.2,w+10,(1,0,0)))
        vents=[cyl((cx-w/2-5,yy,zz),.9,w+10,(1,0,0)) for yy in (-11,-7) for zz in (55,59,63,67,71)]
        cheek=cheek.cut(join(vents))
        add(f'photo_head_side_cheek_{side+1}','Toolhead side cheek with perforations','toolhead_x',cheek,'#43484b',group='head_cover')
    extruder(cx,w,top,lower,upper)
    for i,x in enumerate((0,2*cx)):
        # Nozzle tip remains exactly at z=0 in the existing toolhead frame.
        tip=Part.makeCone(.4,3.4,4,V(x,0,0)).fuse(cyl((x,0,4),3.4,20))
        add('g06_b015' if i==0 else 'g06_b017','Main nozzle' if i==0 else 'Auxiliary nozzle','toolhead_x',tip,SILVER,metal=.8,rough=.25)
        upper_sock=box((x,0,18),(15,16,16),2)
        lower_sock=Part.makeCone(4.0,7.5,8,V(x,0,4))
        sock=upper_sock.fuse(lower_sock).cut(cyl((x,0,3),3.5,25))
        add(f'photo_hotend_sock_{i}','X2D hotend silicone sock','toolhead_x',sock,BLACK)
        mark=join([print_face('HOT',(x,-8.02,18),9,2),print_face('~~~',(x,-8.02,21),6,1.8)])
        add(f'photo_hotend_warning_{i}','Flat hot-surface warning','toolhead_x',mark,'#d9ac31',False,metal=0)
        add(f'photo_hotend_break_{i}','X2D heatbreak','toolhead_x',cyl((x,0,24),2.1,11),SILVER,metal=.8)
        fin=[box((x,0,36+j*2),(18,15,1)) for j in range(6)]
        fin+=[box((x,0,40),(10,10,13))]
        add(f'photo_hotend_heatsink_{i}','X2D finned hotend heatsink','toolhead_x',join(fin),BLACK)
        add(f'photo_ptfe_socket_{i}','X2D PTFE entry socket','toolhead_x',ring((x,1,top-2),4,2.1,7,(0,0,1)),BLACK)
    for i,side in enumerate((-1,1)):
        x=cx+side*(w/2+1); xx=x-2
        fan=box((x,0,37),(5,25,25),1.6).cut(cyl((xx-2,0,37),9,9,(1,0,0)))
        add(f'photo_hotend_fan_frame_{i}','X2D hotend cooling fan frame','toolhead_x',fan,BLACK)
        add(f'photo_hotend_fan_rotor_{i}','Hotend cooling fan impeller','toolhead_x',cyl((xx,0,37),5.2,3,(1,0,0)),DARK,False)
        vanes=[]
        for j in range(7):
            s=box((x,6,37),(2,6,1));s.rotate(V(0,0,37),V(1,0,0),j*360/7);vanes.append(s)
        add(f'photo_hotend_fan_vanes_{i}','Hotend cooling fan blades','toolhead_x',join(vanes),BLACK,False)
    camera_x=cx+w/2+10
    # Camera's visible protruding side cover, not the previous in-body cube.
    camera=panel([(cx+w/2-1,fy+4),(camera_x+10,fy+4),
                  (camera_x+10,fy+15),(cx+w/2-1,fy+27)],25,11,'xy')
    add('photo_camera_housing','X2D projecting toolhead camera housing','toolhead_x',camera,BLACK)
    cover=panel(rounded_points(camera_x,31,21,16,1.8),fy+2,2)
    add('photo_camera_cover','Toolhead camera closed side cover','toolhead_x',cover,'#6b7471')
    print_shape=join([print_face('Toolhead',(camera_x,fy+1.98,33),17,2.4),
                      print_face('Camera',(camera_x-1.8,fy+1.98,29.4),13.4,2.4)])
    add('photo_camera_print','Flat toolhead camera label','toolhead_x',print_shape,'#d1ad3b',False,metal=0)
    # FAC208: stationary underslung bracket, guide rollers, rack and switch.
    bracket=panel([(-23,4),(-23,11),(-13,20),(37,20),(43,11),(43,4)],10,2)
    bracket=bracket.cut(join([cyl((x,9,12),1.7,5,(0,1,0)) for x in (-18,10,38)]))
    add('photo_blocker_bracket','FAC208 flow-blocker support bracket','toolhead_x',bracket,BLACK)
    guide=join([cyl((x,8,8),2.2,3,(0,1,0)) for x in (-19,-8,14,36)])
    add('photo_blocker_rollers','Flow-blocker guide rollers','toolhead_x',guide,SILVER,metal=.7)
    add('photo_blocker_switch','Nozzle selector microswitch housing','toolhead_x',box((35,13,16),(7,5,6),.8),BLACK)
    # FAC207 is a thin bent strip terminating beneath the inactive nozzle.
    strip=panel([(-3,1),(-3,14),(-5,17),(-5,20),(5,20),(5,17),(3,14),(3,1)],9,.8)
    strip=strip.cut(join([cyl((0,8.8,z),1.1,2,(0,1,0)) for z in (12,17)]))
    lip=box((0,4.5,-.4),(7,12,.8),.2)
    add('photo_blocker_cap','FAC207 bent inactive-nozzle cap','nozzle_blocker',join([strip,lip]),'#161a1c',metal=.35)
    rack=box((0,10,6),(28,3,3),.4)
    teeth=[box((-12+j*2,8.2,6),(1,1.2,2.6)) for j in range(13)]
    add('photo_blocker_rack','Nozzle selector sliding rack','nozzle_blocker',join([rack,*teeth]),BLACK)
    add('photo_blocker_lever','Nozzle selector accessible sliding lever','nozzle_blocker',box((0,17,6),(8,12,5),1),BLACK)
    gear=ring((cx,8,9),4.7,1.1,3,(0,1,0))
    add('photo_blocker_pinion','Nozzle selector pinion','toolhead_x',gear,SILVER,False,metal=.6)
    # The camera underside is visible in the OEM FAC208 service photograph.
    lens=ring((camera_x,fy+14,24.8),4.4,2.7,1,(0,0,1))
    add('photo_camera_lens_ring','Toolhead camera underside lens ring','toolhead_x',lens,'#798184',False,metal=.5)
    add('photo_camera_lens','Toolhead camera lens (no optical calibration)','toolhead_x',cyl((camera_x,fy+14,24.9),2.6,.8),'#080c12',False,rough=.1)
    leds=join([cyl((camera_x+dx,fy+8,24.8),1.7,.5) for dx in (-3,3)])
    add('photo_camera_lamps','Toolhead camera underside lamps','toolhead_x',leds,'#e8e5cb',False)
    # Correct the generic source's two coplanar X rods to the official vertical pair.
    for i,z in enumerate((lower,upper)):
        add(f'g05_b00{i}','X guide rod'+(' (1)' if i else ''),'gantry_y',cyl((-168,ry,z),r,336,(1,0,0)),SILVER,metal=.85,rough=.23)
    for side in (-1,1):
        x=168*side
        block=box((x,ry,(lower+upper)/2),(22,32,upper-lower+20),3)
        for z in (lower,upper):block=block.cut(cyl((x-13,ry,z),r+.1,26,(1,0,0)))
        block=block.cut(cyl((x,ry-18,(lower+upper)/2),6.15,36,(0,1,0)))
        add(f'photo_gantry_carriage_{side+1}','Vertical X gantry end carriage','gantry_y',block,BLACK,group='gantry')
    zabs=P['dimensions']['main_nozzle_height_mm']['value']+(lower+upper)/2
    for side in (-1,1):
        x=168*side
        add(f'photo_y_rail_{side+1}','Y guide rod','base',cyl((x,-171,zabs),6,342,(0,1,0)),SILVER,group='gantry',metal=.8)
        for y in (-164,164):
            add(f'photo_y_block_{side+1}_{y+164}','Y guide mounting block','base',box((x,y,zabs),(25,18,22),2),BLACK,group='gantry')
    # Twelve idlers and two XY motors, arranged from the shared X2D/P2S service
    # references. Exact hidden offsets are photo estimates, not a routing CAD.
    from drive_geometry import pulley_layout
    for side in ('A','B'):
        zz=395.4 if side=='A' else 415.4
        for x,y,radius,name in pulley_layout(side):
            moving=name.startswith('moving')
            link='gantry_y' if moving else 'base'
            yy=y+10 if moving else y;zlocal=zz-P['dimensions']['main_nozzle_height_mm']['value'] if moving else zz
            prefix=f'photo_drive_{side}_{name}'
            if name=='motor':
                body=box((x,y,zz-22),(35,35,32),3)
                add(prefix+'_body','CoreXY rear motor '+side,'base',body,'#34393c',group='gantry',metal=.3)
                add(prefix+'_mount','XY motor mounting plate','base',box((x,y,zz-5),(40,40,2),.5),SILVER,group='gantry',metal=.7)
            wheel=ring((x,yy,zlocal-3.5),radius-.7,2.1,7,(0,0,1))
            flanges=join([ring((x,yy,zlocal+d),radius+.5,2.1,.7,(0,0,1)) for d in (-4.2,3.5)])
            add(prefix+'_wheel',('XY toothed drive pulley' if name=='motor' else 'CoreXY idler'),link,wheel,BLACK,group='gantry')
            add(prefix+'_flange','Pulley flanges',link,flanges,SILVER,group='gantry',metal=.7)
            add(prefix+'_shaft','Pulley shaft',link,cyl((x,yy,zlocal-8.25),2,16.5),SILVER,False,group='gantry',metal=.8)
        for sign,yy in [(-1,25),(1,1)]:
            xx=sign*22*(1 if side=='A' else -1);zlocal=zz-P['dimensions']['main_nozzle_height_mm']['value']
            holder=box((xx,yy,zlocal),(6,6,10),.8)
            add(f'photo_belt_clamp_{side}_{sign+1}','Toolhead belt-end clamp','toolhead_x',holder,BLACK,group='gantry')
    # FAC219: thin layered heater, rounded corners, four fixing holes, rear exit.
    plate_z=-P['dimensions']['plate_mesh_thickness_mm']['value']
    heater=panel(rounded_points(0,0,258,258,5),plate_z-7,7,'xy')
    holes=[cyl((x,y,plate_z-9),2.2,12) for x in (-115,115) for y in (-115,115)]
    heater=heater.cut(join(holes))
    add('photo_heatbed_heater','X2D FAC219 heatbed','bed_z',heater,'#414749',group='bed',metal=.5)
    carrier=panel(rounded_points(0,0,250,250,7),plate_z-13,6,'xy')
    carrier=carrier.cut(join([cyl((x,y,plate_z-15),3,12) for x in (-115,115) for y in (-115,115)]))
    add('photo_heatbed_carrier','Heatbed insulation carrier','bed_z',carrier,BLACK,group='bed')
    fixings=[]
    for x in (-115,115):
        for y in (-115,115):fixings.append(ring((x,y,plate_z-1.1),4,2.2,1,(0,0,1)))
    add('photo_heatbed_fixings','Heatbed corner fixing rings','bed_z',join(fixings),SILVER,False,group='bed',metal=.8)
    add('photo_heatbed_cable_exit','Rear heatbed cable exit','bed_z',box((0,135,-6),(18,18,12),2),BLACK,group='bed')
    # 31105/31106 show a continuous front skirt, not an exposed thin slab edge.
    skirt=box((0,-127,-8.6),(258,6,15.2),1.5)
    add('photo_heatbed_front_skirt','Heatbed front fascia','bed_z',skirt,'#5d6262',group='bed',metal=.2)
    add('photo_heatbed_front_print','Flat heatbed build volume marking','bed_z',
        print_face('256 x 256 x 260 mm',(8,-130.02,-8.4),108,4.6),'#383e3f',False,group='bed',metal=0)
    cb=D['calibration_board'];bx,by=cb['center_xy_mm'];bw,bh=cb['size_xy_mm'];bz=cb['top_z_mm']
    tab=panel(rounded_points(bx,by,bw,bh,2),bz-cb['thickness_mm'],cb['thickness_mm'],'xy')
    add('photo_heatbed_calibration_tab','Right heatbed calibration board tab','bed_z',tab,BLACK,group='bed')
    label=panel(rounded_points(bx,by,bw-3,bh-4,1),bz+.02,.01,'xy')
    add('photo_heatbed_calibration_label','Calibration board pale label','bed_z',label,'#c9cdcc',False,group='bed',metal=0)
    label_print=print_face('Calibration',(bx,by-10,bz+.04),24,2.8,'xy')
    label_print.rotate(V(bx,by-10,bz+.04),V(0,0,1),90)
    add('photo_heatbed_calibration_print','Calibration board label print','bed_z',label_print,'#485053',False,group='bed',metal=0)
    # Square patches are a visual approximation, not a calibrated machine-readable code.
    cells=[panel([(bx-5.3+x*1.2,by+9+y*1.2),(bx-4.3+x*1.2,by+9+y*1.2),
                  (bx-4.3+x*1.2,by+10+y*1.2),(bx-5.3+x*1.2,by+10+y*1.2)],bz+.04,.001,'xy')
           for x in range(9) for y in range(8) if (x+y)%2==0]
    add('photo_heatbed_calibration_pattern','Approximate calibration patch pattern','bed_z',join(cells),'#22282a',False,group='bed',metal=0)
    # The fascia branding is silk-screened, never raised lettering.
    for name,text,center,width,height in [('brand','BAMBU LAB',(68.3,-203.02,439.5),43,5.2),
                                          ('model','X2D',(114.9,-203.02,439.5),24.6,9.9)]:
        add('photo_fascia_print_'+name,'Flat fascia silkscreen '+text,'base',print_face(text,center,width,height),
            '#626a68',False,group='fascia',metal=0,rough=.7)
    for i,(x,y) in enumerate([(-137,-116.48),(137,-116.48),(0,147.64)]):
        add(f'photo_bed_nut_{i}','Z nut and bed mounting seat','bed_z',box((x,y,-14),(24,23,22),2),DARK,group='bed')
        add(f'photo_bed_knob_{i}','Bed adjustment knob','bed_z',cyl((x,y,-29),9,8),BLACK,group='bed')
    # Retain original parts not supported by this revision; replace exact IDs only.
    replace=[f'g06_b{i:03d}' for i in range(18)]
    replace += [f'g05_b{i:03d}' for i in (0,1,2,3,4,5,6,9,12,15)]
    replace += ['g07_b000','g07_b001']
    replace += [f'g00_b{i:03d}' for i in range(14,70)]
    # The panel is an LCD. Keep its housing/glass and remove all fictitious UI.
    replace += [f'g08_b{i:03d}' for i in range(3,14)]
    aux_parts={'g06_b017','photo_hotend_sock_1','photo_hotend_break_1','photo_hotend_heatsink_1','photo_hotend_warning_1'}
    for p in parts:
        if p['name'] in aux_parts:p['link']='aux_hotend'
    solids[:]=[(n,'aux_hotend' if n in aux_parts else link,shape) for n,link,shape in solids]
    for p in parts:
        (OUT/(p['name']+'.json')).write_text(json.dumps(p,separators=(',',':')))
    meta=dict(parts=[{k:v for k,v in p.items() if k not in ('vertices_mm','faces')} for p in parts],
              replaces=replace,dimensions_file='photo_dimensions.json',
              note='Reconstruction of visible X2D official service photographs. Dimensions remain estimates unless explicitly sourced.')
    (OUT/'manifest.json').write_text(json.dumps(meta,indent=2))
    # Each STEP is in its URDF link-local frame, named explicitly to avoid
    # interpreting overlapping local origins as an assembled printer.
    for link in sorted({s[1] for s in solids}):
        join([s for _,l,s in solids if l==link]).exportStep(str(OUT/(link+'_local.step')))
    print(json.dumps(dict(parts=len(parts),triangles=sum(len(p['faces']) for p in parts),replaced=len(replace))))

if __name__=='__main__':main()
