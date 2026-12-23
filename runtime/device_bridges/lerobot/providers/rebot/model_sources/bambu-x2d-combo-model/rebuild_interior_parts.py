#!/usr/bin/env python3
"""Camera-visible X2D internals; photograph-based, not calibrated factory CAD."""
import json
import math
from pathlib import Path
import FreeCAD as App
import Part
import MeshPart
import numpy as np
from rebuild_photo_parts import box, cyl, ring, join, panel, rounded_points, print_face

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'sources/interior-reconstruction'
DIM=json.loads((ROOT/'interior_dimensions.json').read_text())
V=App.Vector
FLOOR_DZ=DIM.get('floor',{}).get('top_z_mm',37.)-37.
BED_Y_SHIFT=json.loads((ROOT/'parameters.json').read_text())['dimensions'].get('bed_assembly_y_offset_mm',{}).get('value',0.)
BED_ORIGIN_Y=json.loads((ROOT/'parameters.json').read_text())['dimensions']['bed_center_y_mm']['value']+BED_Y_SHIFT
parts=[];solids=[]
BLACK='#202326';SILVER='#a5a9a8'

def thread(name,x,y,z1=354.):
    """Closed trapezoid-thread visual mesh. Pitch/diameter are scale estimates.

    STEP retains the cylindrical envelope; the camera/URDF/USD mesh includes
    the helix. No undocumented thread standard or manufacturing fit is implied.
    """
    pitch=2.;z0=42.+FLOOR_DZ;nr=32;nz=int((z1-z0)/pitch*8)
    z=np.linspace(z0,z1,nz+1)[:,None];a=np.arange(nr)[None,:]*2*np.pi/nr
    phase=(z/pitch-a/(2*np.pi))%1
    crest=np.clip((.40-np.abs(phase-.5))/.25,0,1)
    radius=3.25+.75*crest
    xx=x+radius*np.cos(a);yy=y+radius*np.sin(a)
    vertices=np.stack([xx,yy,np.broadcast_to(z,xx.shape)],axis=-1).reshape(-1,3)
    vertices=np.vstack([vertices,[[x,y,z0],[x,y,z1]]])
    faces=[]
    for j in range(nz):
        for k in range(nr):
            a0=j*nr+k;b=j*nr+(k+1)%nr;c=b+nr;d=a0+nr
            faces.extend([(a0,b,c),(a0,c,d)])
    for k in range(nr):
        faces.extend([(len(vertices)-2,(k+1)%nr,k),
                      (len(vertices)-1,nz*nr+k,nz*nr+(k+1)%nr)])
    parts.append(dict(name='interior_'+name,label='X2D Z leadscrew with helical thread',link='base',
        source_group='X2D reference-photo reconstruction',vertices_mm=vertices.tolist(),faces=faces,
        color=SILVER,opacity=1.,metallic=.8,roughness=.27,collide=True,inspection_group='interior',
        geometry_status='X2D_photo_thread_shape_dimensions_unmeasured',reference='interior_dimensions.json'))
    solids.append(('base',cyl((x,y,z0),4,z1-z0)))

def add(name,label,shape,link='base',color=BLACK,collide=True,metal=.1,rough=.5,**extra):
    # Lower supports follow the corrected chamber floor, while moving beds
    # and upper covers keep their independent joint/height datums.
    if name.startswith(('lead_journal_', 'lead_retainer_', 'lead_bearing_', 'lead_seal_', 'guide_lower_socket_')):
        shape.translate(V(0,0,FLOOR_DZ))
    assert not shape.isNull() and shape.isValid(),name
    mesh=MeshPart.meshFromShape(Shape=shape,LinearDeflection=.16,AngularDeflection=.16,Relative=False)
    vertices,faces=mesh.Topology
    row=dict(name='interior_'+name,label=label,link=link,
             source_group='X2D reference-photo reconstruction',
             vertices_mm=[list(v) for v in vertices],faces=[list(f) for f in faces],
             color=color,opacity=1.,metallic=metal,roughness=rough,collide=collide,
             inspection_group='interior',geometry_status='photo_proportioned_unmeasured',
             reference='interior_dimensions.json')
    row.update(extra)
    parts.append(row);solids.append((link,shape))

def yz_wire(points,x):
    pts=[V(x,y,z) for y,z in points]
    return Part.makePolygon(pts+[pts[0]])

def rounded_outline(points,distance=3.):
    """Round the observed polygon's corners without moving its overall envelope."""
    pts=np.asarray(points,dtype=float);out=[]
    for i,p in enumerate(pts):
        prev=pts[(i-1)%len(pts)];nxt=pts[(i+1)%len(pts)]
        a=p+(prev-p)*min(distance/np.linalg.norm(prev-p),.22)
        b=p+(nxt-p)*min(distance/np.linalg.norm(nxt-p),.22)
        for t in np.linspace(0,1,7):out.append(tuple((1-t)**2*a+2*t*(1-t)*p+t*t*b))
    return out

def clear_front_post(seat, side):
    """Relieve only the moving carriage corner beside the unchanged frame."""
    post_id='g00_b007' if side<0 else 'g00_b009'
    raw=json.loads((ROOT/'sources/converted'/f'{post_id}.json').read_text())
    vertices=np.asarray(raw['vertices_mm']);lo=vertices.min(0);hi=vertices.max(0)
    gap=DIM['bed_support']['front_post_clearance_mm']
    cx=(lo[0]+hi[0])/2;cy=(lo[1]+hi[1])/2-BED_ORIGIN_Y
    # Source posts have a 3 mm corner radius. Expand their XY footprint by
    # the model clearance, then cut its full sweep out of this moving seat.
    # Keep the lead/guide axes and the four mounting bores at their datums.
    footprint=rounded_points(cx,cy,hi[0]-lo[0]+2*gap,hi[1]-lo[1]+2*gap,3+gap)
    return seat.cut(panel(footprint,-30,40,'xy'))

def side_liners():
    """Visible moulded liners from the user's X2D photos, not hidden ducts.

    Photo proportions establish topology only. The estimated dimensions are
    exposed in interior_dimensions.json; the original glass sheet is retained.
    """
    cfg=DIM['side_liners']; y0,y1=cfg['y_range_mm']
    profile=cfg['inner_u_z_profile_mm'];thickness=cfg['wall_thickness_mm']
    yc=cfg['outlet_center_y_mm'];zc=cfg['outlet_center_z_mm'];length=cfg['outlet_length_mm']
    for side in (-1,1):
        label='left' if side<0 else 'right'
        inner=[V(side*u,y0,z) for u,z in profile]
        outer=[V(side*(u+thickness),y0,z) for u,z in profile]
        a=Part.BSplineCurve();a.interpolate(inner)
        b=Part.BSplineCurve();b.interpolate(list(reversed(outer)))
        wire=Part.Wire([a.toShape(),Part.makeLine(inner[-1],outer[-1]),b.toShape(),Part.makeLine(outer[0],inner[0])])
        wall=Part.Face(wire).extrude(V(0,y1-y0,0))
        wall=wall.cut(box((side*180,yc,zc),(36,length-4,10),2))
        vent=DIM['side_panel_details'][label]
        vy,vz=vent['vent_center_yz_mm'];vw,vh=vent['vent_size_yz_mm']
        wall=wall.cut(box((side*180,vy,vz),(36,vw,vh),2))
        if side<0:wall=wall.cut(box((-180,35,246),(36,3.5,27),1))
        # Small visible mounting recesses, not a fabricated inner fastener system.
        for yy,zz in [(-76,292),(132,292),(-80,91)]:
            wall=wall.cut(cyl((side*155,yy,zz),2.4,45,(side,0,0)))
        add(f'{label}_side_liner','X2D opaque moulded side chamber liner',wall,color='#34383a',rough=.48,
            source_group='User X2D photographs 20261128_205411/205420/205405',reference='sources/user-interior-reference/index.json')
        # Inner window sill, visibly behind the outlet and level with the cover.
        sill=box((side*188,(y0+y1)/2,cfg['window_sill_z_mm']+1),(7,y1-y0,4),1)
        add(f'{label}_window_sill','X2D inner opaque window sill',sill,color='#24282a')
        # 31107 ruler photograph distinguishes the ~100 mm black perimeter
        # from the ~80 mm clear opening; do not shrink the whole window.
        wc=DIM['side_window'];zlo,zhi=wc['aperture_z_mm'];clo,chi=wc['clear_z_mm']
        outside=Part.Face(yz_wire(rounded_points(0,(zlo+zhi)/2,296,zhi-zlo,19),side*196)).extrude(V(side*1.8,0,0))
        opening=Part.Face(yz_wire(rounded_points(0,(clo+chi)/2,276,chi-clo,9),side*195)).extrude(V(side*4,0,0))
        add(f'{label}_window_trim','X2D black side-window perimeter',outside.cut(opening),
            color='#121719',rough=.38,inspection_group='enclosure',
            source_group='User ruler photograph 31107; approximate photo readings')
        add(f'{label}_front_return','Opaque front-side return behind the Z rods',
            box((side*192,-112,196),(3,106,308),1),color='#34383a',rough=.48)
        mouth_u=cfg['outlet_mouth_u_mm'];back_u=cfg['outlet_back_u_mm']
        front=yz_wire(rounded_points(yc,zc,length+6,15,6),side*mouth_u)
        rear=yz_wire(rounded_points(yc,zc,length+8,14,5),side*back_u)
        duct=Part.makeLoft([front,rear],True)
        mouth=yz_wire(rounded_points(yc,zc,length-4,9,4),side*(mouth_u-1))
        back=yz_wire(rounded_points(yc,zc,length-2,10,4),side*(back_u+1))
        duct=duct.cut(Part.makeLoft([mouth,back],True))
        add(f'{label}_upper_outlet','X2D long upper side outlet surround',duct,color='#393d3f',rough=.43)
        ribs=[box((side*(mouth_u+6),yy,zc),(12,1.2,9),.2) for yy in np.linspace(yc-72,yc+72,7)]
        add(f'{label}_outlet_ribs','Visible outlet dividers',join(ribs),color='#25292b')
        add(f'{label}_outlet_shadow','Dark outlet cavity',box((side*191,yc,zc),(1,length-3,10)),color='#080a0b',collide=False)
        # The two sides are visibly different (31099/31101/31106).
        surround=Part.Face(yz_wire(rounded_points(vy,vz,vw+5,vh+5,3.5),side*166)).extrude(V(side*3,0,0))
        surround=surround.cut(box((side*168,vy,vz),(8,vw-2,vh-2),1.5))
        add(f'{label}_panel_vent_frame','Asymmetric side-panel grille surround',surround,color='#23292b')
        bars=[box((side*167.5,yy,vz),(2,1.3,vh-3),.4) for yy in np.linspace(vy-vw/2+2,vy+vw/2-2,vent['bars'])]
        add(f'{label}_panel_vent_bars','Side-panel vertical grille vanes',join(bars),color='#2c3133')
        add(f'{label}_panel_vent_back','Visible cavity behind side grille',
            box((side*174,vy,vz),(1,vw,vh)),color=vent['back_color'],collide=False)
        if side<0:
            add('cold_hot_recess','Left liner COLD HOT slider recess',box((-174,35,246),(1,4,28)),color='#0c1011',collide=False)
            add('cold_hot_lever','Left liner COLD HOT slider tab',box((-166.5,35,251),(3,3,6),1),color='#8c9290',collide=False)
            for text,zz in [('COLD',265),('HOT',227)]:
                add('cold_hot_'+text.lower(),'Flat '+text+' panel marking',
                    print_face(text,(-167.98,35,zz),9,2.8,'yz'),color='#a2aaa7',collide=False,metal=0)
    # User 31100/31104: the shoulders beside the cleaning receptacle end at
    # its rim, not at the higher side-window sill. The old fixed Z372 top
    # left two 39 mm upstands even after the front face was made flush.
    wx,wy,wz=DIM['purge_wiper']['housing_center_mm']
    ww,wd,wh=DIM['purge_wiper']['housing_size_mm']
    rear_bottom=42.;rear_top=wz+wh/2
    rear_mid=(rear_bottom+rear_top)/2;rear_height=rear_top-rear_bottom
    rear=box((0,179.5,rear_mid),(366,11,rear_height),4)
    rear=rear.cut(box((0,179,rear_mid),(23,20,rear_height+4)))
    # Open the complete recessed pocket through the upper edge.
    pocket_bottom=wz-wh/2-1
    pocket_top=rear_top+1
    rear=rear.cut(box((wx,179,(pocket_bottom+pocket_top)/2),(ww+2,20,pocket_top-pocket_bottom),8))
    grille_cut=panel(rounded_points(78,217,90,214,8),169,22)
    rear=rear.cut(grille_cut)
    for x,z in [(-120,rear_top-28),(33,rear_top-24),(132,rear_top-28),(-124,72),(127,72)]:
        rear=rear.cut(cyl((x,169,z),2.4,22,(0,1,0)))
    add('rear_liner','X2D rear liner with central screw channel and purge recess',rear,color='#34383a',rough=.48)
    frame=panel(rounded_points(78,217,96,220,10),171,4)
    frame=frame.cut(panel(rounded_points(78,217,86,210,6),170,6))
    add('rear_grille_frame','X2D rear-right vertical intake grille surround',frame,color='#202527')
    bars=[box((x,173,217),(1.3,3,210),.4) for x in np.linspace(37,119,28)]
    add('rear_grille_bars','X2D vertical rear intake vanes',join(bars),color='#252a2c')
    add('rear_grille_shadow','Dark rear intake cavity',box((78,183,217),(88,1,212)),color='#0c0f10',collide=False)
    backing_bottom=91.5;backing_top=rear_top
    backing=box((0,190,(backing_bottom+backing_top)/2),(21,1.5,backing_top-backing_bottom))
    holes=[cyl((x+(1.7 if row%2 else 0),188.5,98+row*4.2),1.1,4,(0,1,0))
           for row in range(58) for x in (-7,-3.5,0,3.5,7)]
    backing=backing.cut(join(holes))
    add('rear_screw_channel_back','Perforated backing behind rear Z screw',backing,color='#42494b',collide=False,metal=.4)

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    # Keep leadscrew axes. Bored moving seats must be concentric with them,
    # unlike the old detached box/knob placeholders. bed_z is 10 mm ahead of base.
    # X2D manual p139: front two screws have guides; rear has ONLY a screw.
    # The top-down user photo shows BOTH guides OUTBOARD and behind the screws.
    screws=DIM['bed_support']['rod_axes_mm'];guides=DIM['bed_support']['guide_axes_mm']
    axes=[(tuple(screws[i]),tuple(guides[i]) if i<2 else None) for i in range(3)]
    # The visible rim continues the side outlet/sill. Previously the side
    # liner moved down but the hood and camera retained unrelated constants.
    hood_dz=DIM['side_liners']['window_sill_z_mm']-357.
    assert abs(DIM['z_end_hardware']['upper_cover_bottom_z_mm']-(354+hood_dz))<1e-9
    bed_home=json.loads((ROOT/'parameters.json').read_text())['dimensions']['main_nozzle_height_mm']['value']
    for i,((sx,sy),guide) in enumerate(axes):
        gx,gy=guide if guide else (sx,sy)
        sy+=10;gy+=10
        cx=(sx+gx)/2;cy=(sy+gy)/2
        side=-1 if sx<0 else 1
        if guide:
            outline=[(side*(u+abs(sx)-152.),y) for u,y in [(124,-119),(165,-119),(189,-88),(189,-58),(171,-54),(124,-76)]]
            seat=panel(rounded_outline(outline,4),-22,18,'xy')
            seat=clear_front_post(seat,side)
            # Keep the photo's hollow underside clear of the existing moving
            # carriage over its full Z travel, without changing the bed datum.
            centre=np.mean(outline,axis=0)
            clearance=[tuple(centre+1.015*(np.asarray(p)-centre)) for p in outline]
            carriage_sweep=panel(rounded_outline(clearance,4),bed_home-100,96.5,'xy')
            carriage_sweep.translate(V(0,-10,0))
            carriage_sweep=carriage_sweep.fuse(cyl((gx,gy-10,bed_home-100),7.7,98.5))
            carriage_sweep=carriage_sweep.fuse(cyl((sx,sy-10,bed_home-100),7.6,97.5))
        else:
            seat=box((cx,cy,-13),(24,23,18),3)
        seat=seat.cut(cyl((sx,sy,-26),4.4,32))
        if guide:seat=seat.cut(cyl((gx,gy,-26),4.1,32))
        for dx,dy in [(-9,-9),(9,-9),(-9,9),(9,9)]:
            seat=seat.cut(cyl((sx+dx,sy+dy,-26),1.6,32))
        add(f'bed_seat_{i}','Bored Z carriage and bed support',seat,'bed_z')
        if guide:
            add(f'bed_guide_bushing_{i}','X2D Z guide bushing',ring((gx,gy,-25),7.2,3.9,23,(0,0,1)),
                'bed_z',SILVER,metal=.75,rough=.23)
        add(f'bed_lead_nut_{i}','Z lead nut flange',ring((sx,sy,-6),7.1,4.3,3,(0,0,1)),
            'bed_z','#9d895d',metal=.65)
        # Visible underside ribs from installed heatbed service photos.
        tx=math.copysign(124,cx) if i<2 else 0
        ty=cy if i<2 else 123
        a=V(cx,cy,-15);b=V(tx,ty,-15);d=b-a
        brace=box(((cx+tx)/2,(cy+ty)/2,-15),(max(abs(d.x)+10,12),max(abs(d.y)+10,12),8),1.5)
        add(f'bed_arm_{i}','Bed support rib to heater carrier',brace,'bed_z')
        # X2D periodic maintenance photos 013/026: circular bearing on the
        # floor with a small retaining plate, not a large block around both rods.
        sy-=10;gy-=10
        thread(f'z_leadscrew_{i}',sx,sy,DIM['z_end_hardware']['front_thread_top_z_mm'] if guide else 354.)
        add(f'lead_journal_{i}','X2D leadscrew lower journal into floor bearing',cyl((sx,sy,35),3.95,7),color=SILVER,metal=.8,rough=.27)
        plate=panel(rounded_points(sx,sy,27,18,4),37,1.8,'xy').cut(cyl((sx,sy,36),7.1,5))
        for dx in (-10,10):plate=plate.cut(cyl((sx+dx,sy,36),1.6,5))
        add(f'lead_retainer_{i}','X2D floor bearing retaining plate',plate,color='#424749',metal=.7,rough=.3)
        add(f'lead_bearing_{i}','X2D lower leadscrew bearing flange',ring((sx,sy,37),9,4.1,4.7,(0,0,1)),color=SILVER,metal=.85,rough=.22)
        add(f'lead_seal_{i}','X2D lower bearing dark inner ring',ring((sx,sy,41.5),7.4,4.15,.6,(0,0,1)),color='#161b1c',collide=False)
        bolts=[]
        for dx in (-10,10):
            bolt=cyl((sx+dx,sy,38.5),2.3,1.2).cut(cyl((sx+dx,sy,39.1),.8,.8))
            bolts.append(bolt)
        add(f'lead_retainer_screws_{i}','X2D bearing retainer screw heads',join(bolts),collide=False,metal=.6)
        if guide:
            add(f'z_guide_{i}','X2D smooth Z guide rod',cyl((gx,gy,40+FLOOR_DZ),3.7,DIM['z_end_hardware']['front_guide_top_z_mm']-40-FLOOR_DZ),color=SILVER,metal=.8,rough=.22)
            bottom=box((gx,gy+1,44),(17,18,14),2).cut(cyl((gx,gy,36),3.85,18))
            add(f'guide_lower_socket_{i}','X2D guide rod lower socket',bottom)
            # Photo 002 / unboxing 27: an upright housing and a flared lower
            # lip shelter the screw end; this is NOT the red shipping clip.
            # Photo 205425 shows an open, ribbed underside. The hood extends
            # back to the front upright; a short detached solid block did not.
            outline=[(side*(u+abs(sx)-152.),y) for u,y in DIM['z_end_hardware']['upper_cover_plan_profile_u_y_mm']]
            outline=rounded_outline(outline,4)
            centre=np.mean(outline,axis=0)
            inner=[tuple(centre+.87*(np.array(p)-centre)) for p in outline]
            # The hood/flange remain fixed to the front chassis. Move their
            # shaft bores with the corrected bed/Z assembly, not the shell.
            cap_sy=sy+BED_Y_SHIFT;cap_gy=gy+BED_Y_SHIFT
            cap=panel(outline,354,18,'xy')
            cap=cap.cut(panel(inner,349,20,'xy'))
            cap=cap.cut(cyl((gx,cap_gy,350),3.9,25))
            cap=cap.cut(cyl((sx,cap_sy,350),5.5,8))
            cap.translate(V(0,0,hood_dz));cap=cap.cut(carriage_sweep)
            add(f'front_upper_cap_{i}','X2D fixed upper Z end cover',cap)
            # Visible vertical fixing flange and screw below the cover. Hidden
            # frame internals are omitted; this is not the former solid bridge.
            flange=box((side*166,-162,352),(17,4,40),1)
            flange=flange.cut(cyl((side*166,-165,342),2,7,(0,1,0)))
            flange.translate(V(0,0,hood_dz))
            add(f'front_cap_flange_{i}','X2D visible end-cover front-frame flange',flange)
            lower=[tuple(centre+1.035*(np.array(p)-centre)) for p in outline]
            upper=outline
            def wire(outline,z):
                points=[V(x,y,z) for x,y in outline];return Part.makePolygon(points+[points[0]])
            lip=Part.makeLoft([wire(lower,351.5),wire(upper,357)],True)
            lip=lip.fuse(panel(lower,350.5,1,'xy'))
            lip=lip.cut(panel(inner,349,12,'xy'))
            lip=lip.cut(cyl((sx,cap_sy,349),5.5,10)).cut(cyl((gx,cap_gy,349),3.9,10))
            lip.translate(V(0,0,hood_dz));lip=lip.cut(carriage_sweep)
            add(f'front_upper_lip_{i}','X2D upper end-cover overhanging rim',lip)
            webs=join([box((cx,y,359),(60,.9,18)) for y in (-140,-120,-100,-80)])
            # End ribs at the INSIDE wall; coplanar outer faces would flicker.
            webs=webs.common(panel(inner,349,25,'xy'))
            webs=webs.cut(cyl((sx,cap_sy,349),5.5,25)).cut(cyl((gx,cap_gy,349),3.9,25))
            webs.translate(V(0,0,hood_dz));webs=webs.cut(carriage_sweep)
            add(f'front_upper_webs_{i}','X2D end-cover underside reinforcing ribs',webs)
            add(f'guide_top_collar_{i}','X2D guide upper collar',ring((gx,gy,DIM['z_end_hardware']['front_guide_top_z_mm']-4.5),6,3.9,4.5,(0,0,1)))
            fasteners=[]
            for xx in [cx-10,cx+10]:
                fasteners.append(cyl((xx,cap_sy+3,372),2.5,1.2).cut(cyl((xx,cap_sy+3,372.5),.9,1)))
            fasteners=join(fasteners);fasteners.translate(V(0,0,hood_dz))
            add(f'front_upper_screws_{i}','X2D upper cover fastener recesses',fasteners,collide=False,metal=.45)
    side_liners()
    # Real purge wiper has a dark housing, open recess and two upper paddles.
    # Its exact datum is estimated from the installed view; the prior flat
    # silver plate was not a faithful representation of FAC209.
    # Use FRONT-view X: rear service views reverse left/right. Installation
    # photo 004 and the rear central Z screw locate the wiper on the left.
    x,y,z=DIM['purge_wiper']['housing_center_mm']
    assert abs(y-DIM['purge_wiper']['housing_size_mm'][1]/2-DIM['purge_wiper']['front_plane_y_mm'])<1e-9
    body=box((x,y,z),DIM['purge_wiper']['housing_size_mm'],8)
    body=body.cut(box((x,y-10,z+27),(30,15,25),2))
    add('purge_body','FAC209 purge wiper housing',body,color='#4c5354',rough=.42)
    add('purge_recess','Purge wiper dark inner opening',box((x,y-5,z+27),(27,1,23)),color='#090b0d',collide=False)
    clip=panel([(x-14,z+42),(x-6,z+42),(x-6,z+38),(x+3,z+38),
                (x+3,z+42),(x+14,z+42),(x+14,z+29),(x-14,z+29)],y-15,2)
    add('purge_top_clip','Purge receptacle front notched clip',clip,color='#737d7d',rough=.4)
    for i,(dx,width,top) in enumerate([(-10,19,344),(12,13,339)]):
        add(f'purge_stem_{i}','Purge wiper paddle stem',box((x+dx,y+1,327),(6,8,20),1))
        add(f'purge_paddle_{i}','Purge wiper upper paddle',box((x+dx,y-1,top-3),(width,12,6),2))
    # Installed camera photo shows it below the left front gantry, pointing
    # inward across the bed, not facing outward through the front door.
    # The installed X2D camera sits ABOVE the fixed Z end cover (service
    # photo 003-1), not through its body. This is visual placement only.
    axis=V(.75,.55,-.25);axis.normalize()
    center=DIM['chamber_camera']['center_mm']
    camera=box(center,DIM['chamber_camera']['size_mm'],6)
    nose=V(center[0]+13,center[1]+5,center[2]-2)
    camera=camera.fuse(cyl(tuple(nose),5,6,tuple(axis)))
    add('live_camera','Chamber live-view camera below left gantry',camera)
    add('live_camera_lens','Chamber live-view camera inward lens',
        cyl(tuple(nose+axis*6),4,1.2,tuple(axis)),color='#10252a',collide=False,metal=.3,rough=.08)
    # User side views show two UPPER-SIDE strips, not a front crossbar.
    leds=join([box((side*168,20,449),(3,140,6),.8) for side in (-1,1)])
    add('chamber_led','Upper-side chamber LED diffusers',leds,
        color='#f3f0dc',collide=False,metal=0,rough=.3,
        emission_color='#fff2dc',emission_strength=5.)
    replacements=[f'photo_bed_{kind}_{i}' for kind in ['nut','knob'] for i in range(3)]
    replacements += [f'g05_b{i:03d}' for i in range(18,32)]
    replacements += ['assembly_purge_chute','assembly_live_camera','assembly_live_camera_lens','assembly_chamber_led']
    replacements += ['assembly_heater_cover','assembly_aux_blower']
    replacements += [f'g05_b{i:03d}' for i in (7,8,10,11,13,14)]
    for p in parts:(OUT/(p['name']+'.json')).write_text(json.dumps(p,separators=(',',':')))
    (OUT/'manifest.json').write_text(json.dumps(dict(parts=[{k:v for k,v in p.items() if k not in ('vertices_mm','faces')} for p in parts],replaces=replacements),indent=2))
    for link in sorted({l for l,_ in solids}):join([s for l,s in solids if l==link]).exportStep(str(OUT/(link+'_local.step')))
    print(json.dumps(dict(parts=len(parts),replaces=len(replacements))))

if __name__=='__main__':main()
