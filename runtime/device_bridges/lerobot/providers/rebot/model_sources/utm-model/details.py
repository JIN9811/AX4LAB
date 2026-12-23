"""Photo-derived visible details; small unmeasured features are approximate.

CSG bores are visual mesh geometry. The coarse conservative collision proxies
are retained for the frame and fixtures. No actuator or device interface.
"""
import math
from pathlib import Path
import numpy as np
from manifold3d import Manifold, Mesh64, CrossSection


def cylinder(radius, length, center, axis='z', n=64):
    solid = Manifold.cylinder(length, radius, circular_segments=n, center=True)
    rotation = {'x': (0, 90, 0), 'y': (90, 0, 0), 'z': (0, 0, 0)}[axis]
    return solid.rotate(rotation).translate(center)


def lathe(profile, y=0):
    return CrossSection([profile]).revolve(128).translate((0, y, 0))


def refine(model):
    d = model.d; y = d['frame_y_offset']; deck = d['deck_height']
    parts = {p.name: p for p in model.parts}

    def solid(name):
        p = parts[name]
        return Manifold(Mesh64(np.array(p.v, dtype=np.float64, order='C'),
                               np.array(p.f, dtype=np.uint64, order='C')))

    def replace(name, shape):
        if shape.is_empty() or str(shape.status()) != 'Error.NoError':
            raise ValueError(f'Invalid detailed solid: {name}: {shape.status()}')
        mesh = shape.to_mesh64(); p = parts[name]
        p.v = np.array(mesh.vert_properties[:, :3]); p.f = np.array(mesh.tri_verts, int)
        return p

    def add_shape(name, shape, color='steel', group='Fixed', category='Fixtures', metal=.8, rough=.3):
        if shape.is_empty() or str(shape.status()) != 'Error.NoError':
            raise ValueError(f'Invalid added solid: {name}: {shape.status()}')
        mesh = shape.to_mesh64()
        p = model.add(name, group, category, mesh.vert_properties[:, :3], mesh.tri_verts,
                      color, metal=metal, rough=rough)
        parts[name] = p
        return p

    def remove(*names):
        model.parts[:] = [p for p in model.parts if p.name not in names]
        for name in names: parts.pop(name, None)

    def chamfer_box(name, bevel):
        p = parts[name]; lo, hi = p.v.min(0), p.v.max(0)
        # Convex hull of the box's eight corner triangles gives twelve bevels.
        points = []
        for ix in (0, 1):
            for iy in (0, 1):
                for iz in (0, 1):
                    corner = np.array([hi[0] if ix else lo[0], hi[1] if iy else lo[1], hi[2] if iz else lo[2]])
                    sign = np.array([-1 if ix else 1, -1 if iy else 1, -1 if iz else 1])
                    for axis in range(3):
                        point = corner + sign * bevel
                        point[axis] = corner[axis]
                        points.append(point)
        replace(name, Manifold.hull_points(points))

    def bolt(name, x, yy, top, radius=.006, height=.006, group='Fixed', underside=False, category='Fixtures'):
        sign = -1 if underside else 1
        body = cylinder(radius, height, (x, yy, top-sign*height/2))
        socket = cylinder(radius*.52, height, (x, yy, top), n=6)
        return add_shape(name, body-socket, 'black', group, category, metal=.65, rough=.32)

    def cable(name, control, radius, color='black', group='Fixed', category='Indicator'):
        # One continuous swept Bezier tube, so elbows are not disconnected beads.
        control = np.array(control)
        points=[]; count=40; sides=10
        for t in np.linspace(0, 1, count):
            points.append((1-t)**3*control[0]+3*(1-t)**2*t*control[1]+3*(1-t)*t*t*control[2]+t**3*control[3])
        points=np.array(points); verts=[]
        for i, point in enumerate(points):
            tangent=points[min(i+1,count-1)]-points[max(i-1,0)];tangent/=np.linalg.norm(tangent)
            u=np.cross(tangent,[0,0,1] if abs(tangent[2])<.9 else [0,1,0]);u/=np.linalg.norm(u);v=np.cross(tangent,u)
            for a in np.arange(sides)*2*np.pi/sides:verts.append(point+radius*(np.cos(a)*u+np.sin(a)*v))
        faces=[]
        for i in range(count-1):
            for j in range(sides):
                a=i*sides+j;b=i*sides+(j+1)%sides;c=b+sides;dd=a+sides
                faces.extend([[a,b,c],[a,c,dd]])
        verts.extend([points[0],points[-1]])
        for j in range(sides):
            jj=(j+1)%sides
            faces.extend([[count*sides,jj,j],[count*sides+1,(count-1)*sides+j,(count-1)*sides+jj]])
        model.add(name,group,category,verts,faces,color,metal=0,rough=.65)

    for name in ('LeftColumn','RightColumn','TopBeam','CrossheadBeam','IndicatorCase','BaseDeck'):
        chamfer_box(name, .0015 if name=='IndicatorCase' else .0008)

    # Turned platens: chamfered edges and the narrow circumferential side groove.
    for name,z0,pt,r in [('LowerPlaten',model.lower_surface-d['platen_thickness'],d['platen_thickness'],d['platen_diameter']/2),
                          ('UpperPlaten',0,d['upper_platen_thickness'],d['upper_platen_diameter']/2)]:
        profile=[(0,z0),(r-.0008,z0),(r,z0+.0008),(r,z0+pt*.46),
                 (r-.0007,z0+pt*.49),(r-.0007,z0+pt*.53),(r,z0+pt*.56),
                 (r,z0+pt-.0008),(r-.0008,z0+pt),(0,z0+pt)]
        replace(name,lathe(profile,y))
    # The upper contact markings are on the underside, not buried inside it.
    for i in range(5): parts['UpperRing'+str(i)].v[:,2] -= .00004

    # Radial bores intersect a central socket, visible through from the side.
    for prefix in ('Lower','Upper'):
        p=parts[prefix+'Shaft']; z0,z1=p.v[:,2].min(),p.v[:,2].max()
        key=prefix.lower();group=p.group
        radius=d['fixture_shaft_diameter' if prefix=='Lower' else 'upper_shaft_diameter']/2
        pinz=z0+(z1-z0)*.48; bore=d[key+'_cross_bore_diameter']/2
        # Visible rim/chamfer, with central clearance represented only as a display bore.
        shaft=lathe([(.015,z0),(radius-.0007,z0),(radius,z0+.0007),
                     (radius,z1-.0007),(radius-.0007,z1),(.015,z1)],y)
        shaft=shaft-cylinder(bore,2*radius+.004,(0,y,pinz),'x')-cylinder(bore,2*radius+.004,(0,y,pinz),'y')
        replace(p.name,shaft)
        p=parts[prefix+'Collar']; c0,c1=p.v[:,2].min(),p.v[:,2].max(); mid=(c0+c1)/2
        cr=d['fixture_collar_diameter' if prefix=='Lower' else 'upper_collar_diameter']/2
        # A shallow lathe line splits the photographed collar into two turned bands.
        collar=lathe([(0,c0),(cr-.0006,c0),(cr,c0+.0006),(cr,mid-.0004),
                      (cr-.00035,mid),(cr,mid+.0004),(cr,c1-.0006),(cr-.0006,c1),(0,c1)],y)
        for angle in (45,135):
            hole=cylinder(d['collar_hole_diameter']/2,cr*2+.004,(0,0,0),'x').rotate((0,0,angle)).translate((0,y,mid))
            collar=collar-hole
        replace(p.name,collar)
        # Front has a ribbed pull knob; opposite end is a short hex-socket retainer.
        remove(prefix+'LockPin',*[prefix+'PinRidge'+str(i) for i in range(4)])
        knob_r=d[key+'_pin_diameter']/2; length=d[key+'_pin_projection']
        knob=cylinder(knob_r*.88,length+.002,(0,y-radius-length/2+.001,pinz),'y')
        for fraction in (.12,.36,.60,.84):
            knob=knob+cylinder(knob_r,.0018,(0,y-radius-length*fraction,pinz),'y')
        knobp=add_shape(prefix+'LockPin',knob,'steel',group)
        knobp.collision=dict(type='cylinder',center=[0,y-radius-length/2,pinz],radius=knob_r,length=length,rpy=[math.pi/2,0,0])
        retainer=cylinder(bore*.95,.003,(0,y+radius+.001,pinz),'y')-cylinder(bore*.43,.004,(0,y+radius+.002,pinz),'y',6)
        add_shape(prefix+'Retainer',retainer,'steel',group)

    # Flange bolt counterbores and real hex sockets, recessed under the rim.
    flange=solid('LowerFlange'); ft=deck+d['lower_flange_height']
    for i in range(4):
        a=math.pi/4+i*math.pi/2; x=d['lower_bolt_pcd']/2*math.cos(a); yy=y+d['lower_bolt_pcd']/2*math.sin(a)
        flange=flange-cylinder(.0045,.030,(x,yy,deck+.010))-cylinder(.0075,.012,(x,yy,ft-.003))
        remove('LowerBoltSocket'+str(i),'LowerBoltHead'+str(i))
        bolt('LowerBoltHead'+str(i),x,yy,ft-.0015)
    replace('LowerFlange',flange)

    # Adapter flats, cross drilled pin holes and crosshead mounting holes.
    p=parts['CrossheadAdapter']; z0,z1=p.v[:,2].min(),p.v[:,2].max(); diameter=d['crosshead_adapter_diameter']
    adapter=solid(p.name)^Manifold.cube((diameter*.925,diameter*.925,z1-z0+.002),True).translate((0,y,(z0+z1)/2))
    adapter=adapter-cylinder(d['crosshead_adapter_hole_diameter']/2,.100,(0,y,z0+.029),'x')-cylinder(d['crosshead_adapter_hole_diameter']/2,.100,(0,y,z0+.029),'y')
    replace(p.name,adapter);remove('CrossheadAdapterPin')
    beam=solid('CrossheadBeam')
    for i in range(6):
        a=i*math.pi/3; x=.054*math.cos(a); yy=y+.054*math.sin(a)
        beam=beam-cylinder(.0035,d['crosshead_thickness']+.002,(x,yy,z0-d['crosshead_thickness']/2))
        remove('CrossheadMountHole'+str(i))
    replace('CrossheadBeam',beam)
    p=parts['TopAdapterFlange']; zz=(p.v[:,2].min()+p.v[:,2].max())/2
    scale=d['top_adapter_flange_diameter']/.100
    flange=solid(p.name)^Manifold.cube((.092*scale,.092*scale,.022*scale),True).translate((0,y,zz))
    flange_r=d['top_adapter_flange_diameter']/2; shaft_r=d['top_adapter_shaft_diameter']/2
    bolt_orbit=(flange_r+shaft_r)/2
    bolt_radius=min(.006*scale,(flange_r-shaft_r)/2-.001)
    for i in range(4):
        a=math.pi/4+i*math.pi/2; x=bolt_orbit*math.cos(a); yy=y+bolt_orbit*math.sin(a)
        flange=flange-cylinder(bolt_radius+.0005,.010*scale,(x,yy,model.top_under-.020*scale))
        remove('TopAdapterBolt'+str(i))
        bolt('TopAdapterBolt'+str(i),x,yy,model.top_under-.019*scale,radius=bolt_radius,height=.006*scale,underside=True)
    replace(p.name,flange)
    zz=model.fixed_top_adapter_bottom+.024*scale
    replace('TopAdapterSocket',solid('TopAdapterSocket')-cylinder(d['top_adapter_hole_diameter']/2,.080,(0,y,zz),'x')-cylinder(d['top_adapter_hole_diameter']/2,.080,(0,y,zz),'y'))
    remove('TopAdapterPin')

    # DSCK: eight mounting holes, lower fastener heads, rear plate and cable gland.
    p=parts['LoadCellBody']; z0,z1=p.v[:,2].min(),p.v[:,2].max(); cell=solid(p.name)
    for i in range(8):
        a=i*math.pi/4; x=d['loadcell_pcd']/2*math.cos(a); yy=y+d['loadcell_pcd']/2*math.sin(a)
        cell=cell-cylinder(d['loadcell_hole_diameter']/2,z1-z0+.002,(x,yy,(z0+z1)/2))
        remove('LoadCellBolt'+str(i));bolt('LoadCellBolt'+str(i),x,yy,z0-.007,underside=True,group='Crosshead',category='LoadCell')
        model.cyl('LoadCellWasher'+str(i),[x,yy,z0-.001],[x,yy,z0],.007,'steel','Crosshead','LoadCell',inner=.0045,collision=False)
    replace(p.name,cell)
    # The photographed rear nameplate is mounted upside down on this machine.
    parts['LoadCellLabel'].uv=1-parts['LoadCellLabel'].uv
    labely=parts['LoadCellLabel'].v[:,1].mean(); labelz=(z0+z1)/2
    model.box('LoadCellNameplateRim',[0,labely-.0007,labelz],[.064,.001,.032],'steel','Crosshead','LoadCell',collision=False,metal=.65)
    for x in (-.029,.029):
        for dz in (-.013,.013):
            tag=('L' if x<0 else 'R')+('B' if dz<0 else 'T')
            model.cyl('LoadCellPlateScrew'+tag,[x,labely,labelz+dz],[x,labely+.001,labelz+dz],.0016,'steel','Crosshead','LoadCell',n=16,collision=False)
    for i in range(3):
        model.cyl('LoadCellGlandRib'+str(i),[-.050+i*.004,y+d['loadcell_diameter']/2,labelz],[-.048+i*.004,y+d['loadcell_diameter']/2,labelz],.011,'black','Crosshead','LoadCell',collision=False,metal=0)
    cable('LoadCellLead',[[-.050,y+.059,labelz],[-.115,y+.13,labelz-.025],[-.16,y+.12,model.upper_stack-.015],[-.205,y+.104,model.upper_stack+.013]],.0032,group='Crosshead',category='LoadCell')

    # Close-ups30618/30619/30620 resolve the support as moulded castings,
    # stacked swivel housings and a short panel tilt fork, not round pipes.
    iw,ih,idp=d['indicator_width'],d['indicator_height'],d['indicator_depth']; iz=d['indicator_center_height']
    layout=model.indicator_layout();ix,iy=layout['x'],layout['y'];back=iy+idp/2
    ay=layout['elbow_y'];elbow=layout['elbow_x'];mount_y=layout['mount_y']
    elbow_z=layout['elbow_z'];upper_z=layout['elbow_upper_z'];mount_z=layout['mount_z']
    mx=layout['mount_x'];wrist_y=layout['tip_y']

    def cast_link(start,end,widths,heights,arch=0,underside=False):
        start,end=np.array(start),np.array(end)
        along=end-start;along[2]=0;along/=np.linalg.norm(along)
        side=np.array([-along[1],along[0],0.])
        rings=[]
        for t in np.linspace(0,1,9):
            half_w=np.interp(t,[0,.5,1],widths)
            half_h=np.interp(t,[0,.5,1],heights)
            center=start+(end-start)*t;center[2]+=arch*math.sin(math.pi*t)
            if underside:
                center[2]-=half_h+.0004;half_h=.0010;half_w*=.83
            ring=[]
            for angle in np.linspace(0,2*math.pi,32,endpoint=False):
                c,s=math.cos(angle),math.sin(angle)
                # Rounded rectangular sections produce the broad casting sides.
                ring.append(center+side*half_w*math.copysign(abs(c)**.5,c)+np.array([0,0,half_h*math.copysign(abs(s)**.5,s)]))
            rings.append(ring)
        shape=Manifold()
        for a,b in zip(rings,rings[1:]):shape=shape+Manifold.hull_points(a+b)
        return shape

    inner_start=[mx,mount_y,mount_z];inner_end=[elbow,ay,elbow_z]
    outer_start=[elbow,ay,upper_z];outer_end=[ix,wrist_y,iz]
    replace('IndicatorArmInner',cast_link(inner_start,inner_end,[.018,.015,.022],[.018,.014,.016],.004))
    replace('IndicatorArmOuter',cast_link(outer_start,outer_end,[.022,.016,.014],[.022,.014,.012],.006))
    add_shape('IndicatorInnerUnderCover',cast_link(inner_start,inner_end,[.018,.015,.022],[.018,.014,.016],.004,True),'black',category='Indicator',metal=0)

    # The rear plate is a broad, concave-sided square with rounded bolt ears.
    # It is not two narrow intersecting strips.
    remove('IndicatorRearBracketVertical','IndicatorRearBracketHorizontal',*[n for n in list(parts) if n.startswith('IndicatorBracketEar')])
    def bezier(a,b,c,dd,count=16):
        a,b,c,dd=map(np.array,(a,b,c,dd))
        return [(1-t)**3*a+3*(1-t)**2*t*b+3*(1-t)*t*t*c+t**3*dd for t in np.linspace(0,1,count,endpoint=False)]
    edge=bezier([-.038,.049],[-.018,.026],[.018,.026],[.038,.049])
    edge+=bezier([.038,.049],[.053,.053],[.053,.045],[.049,.038],8)
    outline=[]
    for i in range(4):
        a=-i*math.pi/2;rotation=np.array([[math.cos(a),-math.sin(a)],[math.sin(a),math.cos(a)]])
        outline.extend([rotation@p for p in edge])
    plate=CrossSection([outline[::-1]]).extrude(.004).rotate((90,0,0)).translate((ix,back+.005,iz))
    for bx in (-.038,.038):
        for bz in (-.038,.038):
            plate=plate-cylinder(.0026,.012,(ix+bx*.70,back+.003,iz+bz*.70),'y',32)
            tag=('L' if bx<0 else 'R')+('B' if bz<0 else 'T')
            head=cylinder(.0045,.003,(ix+bx,back+.0065,iz+bz),'y',32)
            for angle in (0,90):
                slot=Manifold.cube((.006,.003,.001),True).rotate((0,angle,0)).translate((ix+bx,back+.0085,iz+bz))
                head=head-slot
            replace('IndicatorBracketBolt'+tag,head)
    add_shape('IndicatorRearBracket',plate,'black',category='Indicator',metal=.15)
    # Circular hub behind the broad plate and a compact U fork. The pin is
    # inside the fork, with small side screw heads, not an exposed crossbar.
    hub=solid('IndicatorPanelPivotBase')+cylinder(.033,.003,(ix,back+.0065,iz),'y')
    replace('IndicatorPanelPivotBase',hub)
    for side,sign in [('Left',-1),('Right',1)]:
        xx=ix+sign*.019
        cheek=Manifold.hull_points(np.concatenate([
            cylinder(.013,.007,(xx,back+.018,iz),'x',40).to_mesh64().vert_properties[:,:3],
            cylinder(.013,.007,(xx,back+.033,iz),'x',40).to_mesh64().vert_properties[:,:3]]))
        replace('IndicatorTiltYoke'+side,cheek)
        end=ix+sign*.023
        screw=cylinder(.0045,.002,(end,back+.033,iz),'x',32)
        screw=screw-cylinder(.0022,.004,(end+sign*.001,back+.033,iz),'x',6)
        add_shape('IndicatorTiltScrew'+side,screw,'steel',category='Indicator')
    model.box('IndicatorTiltTongue',[ix,back+.036,iz],[.027,.026,.014],'black',category='Indicator')

    # The top cover follows the short arm as a teardrop, as in30618. A wide
    # white lip surrounds it; the housing below retains its round swivel seam.
    heading=math.atan2(wrist_y-ay,ix-elbow)
    def droplet(width,front,rear,height,bulge,thickness):
        points=[]
        for r in [0,.3,.6,.85,1]:
            for a in np.linspace(0,2*math.pi,48,endpoint=False):
                u=r*((front+rear)/2*math.cos(a)+(front-rear)/2)
                v=r*width*math.sin(a)*(1-.20*math.cos(a))
                base=height+.14*u
                xx=elbow+math.cos(heading)*u-math.sin(heading)*v
                yy=ay+math.sin(heading)*u+math.cos(heading)*v
                points.append([xx,yy,upper_z+base+bulge*(1-r*r)])
                points.append([xx,yy,upper_z+base-thickness])
        return Manifold.hull_points(points)
    replace('IndicatorElbowUpper',solid('IndicatorElbowUpper')+droplet(.022,.038,.022,.021,.007,.009))
    replace('IndicatorElbowCap',droplet(.019,.034,.019,.025,.008,.002))
    model.cyl('IndicatorElbowBottomSeam',[elbow,ay,elbow_z-.016],[elbow,ay,elbow_z-.0145],.0223,'black',category='Indicator',collision=False,metal=0)
    model.cyl('IndicatorElbowScrew',[elbow,ay+.021,upper_z-.005],[elbow,ay+.023,upper_z-.005],.0027,'steel',category='Indicator',n=32,collision=False)
    model.cyl('IndicatorWallPivotSeam',[mx,mount_y,mount_z-.025],[mx,mount_y,mount_z-.0235],.0183,'black',category='Indicator',collision=False,metal=0)
    replace('IndicatorWallPivotCap',Manifold.sphere(.016,40).scale((1,.85,.22)).translate((mx,mount_y,mount_z+.025)))
    model.cyl('IndicatorWallPivotScrew',[mx,mount_y-.017,mount_z],[mx,mount_y-.019,mount_z],.0023,'steel',category='Indicator',collision=False,n=32)
    # Small open terminal swivel blends into the end of the short casting.
    wrist=solid('IndicatorWristPivot')-cylinder(.006,.014,(ix,wrist_y,iz+.017))
    replace('IndicatorWristPivot',wrist)
    model.cyl('IndicatorWristSeam',[ix,wrist_y,iz-.012],[ix,wrist_y,iz-.0105],.0143,'black',category='Indicator',collision=False,metal=0)

    # Tall wall shoe: upper triangular inset, lower rounded inset and a shelf
    # beneath the wall swivel, all visible in30619.
    wall=d['frame_width']/2
    outline=[]
    for a in np.linspace(0,2*math.pi,64,endpoint=False):
        outline.append((.027*math.cos(a)*(1-.25*math.sin(a)),.067*math.sin(a)))
    shoe=CrossSection([outline]).extrude(.012).rotate((90,0,90)).translate((wall,mount_y,mount_z))
    replace('IndicatorWallMount',shoe)
    upper_outline=[[-.014,.010],[-.012,.019],[-.004,.051],[0,.055],[.004,.051],[.012,.019],[.014,.010]]
    inset=CrossSection([upper_outline[::-1]]).extrude(.001).rotate((90,0,90)).translate((wall+.012,mount_y,mount_z))
    add_shape('IndicatorWallInset',inset,'black',category='Indicator',metal=0)
    # Scale the inset locally so its centre remains on the shoe.
    lower=Manifold.cylinder(.001,.016,circular_segments=48,center=True).scale((.52,1,1)).rotate((0,90,0)).translate((wall+.012,mount_y,mount_z-.047))
    add_shape('IndicatorWallLowerInset',lower,'black',category='Indicator',metal=0)
    shelf=Manifold.hull_points(np.concatenate([
        Manifold.cube((.012,.045,.016),True).translate((wall+.015,mount_y,mount_z-.031)).to_mesh64().vert_properties[:,:3],
        cylinder(.021,.016,(mx,mount_y,mount_z-.031)).to_mesh64().vert_properties[:,:3]]))
    replace('IndicatorWallPivotLug',shelf)
    # Indicator cable, rear connector and column port omitted at user's request.
    # Front panel sits in a thin dark gasket; it remains a schematic face graphic.
    model.box('IndicatorFaceGasket',[ix,iy-idp/2-.0002,iz],[iw-.010,.0003,ih-.010],'rubber',category='Indicator',collision=False)
    parts['IndicatorFace'].v[:,1]-=.0005

    # Existing CC-BY-3.0 FreeCAD-library mesh, not a procedural substitute.
    ex=(d['frame_width']+d['column_clearance'])/4; fy=y-d['column_depth']/2-.003; ez=deck+.16
    remove('EmergencyButton','EmergencyHood','EmergencyBack')
    assetdir=Path(__file__).resolve().parent/'assets/emergency-stop'
    for file,name,color in [('red_cap.npz','EmergencyButton','red'),('dark_collar.npz','EmergencyCollar','black')]:
        with np.load(assetdir/file,allow_pickle=False) as asset:
            v=asset['vertices']*.001
            # Proper rotation: asset +Z becomes world -Y (outward), +Y becomes +Z.
            verts=np.column_stack((v[:,0]+ex,fy-.009-v[:,2],v[:,1]+ez))
            model.add(name,'Fixed','Frame',verts,asset['faces'],color,rough=.30)
    # Photo30607 has an upper/lower horseshoe guard, open at both sides.
    back=Manifold.cube((.060,.006,.078),True).translate((ex,fy-.005,ez))
    opening=cylinder(.016,.012,(ex,fy-.005,ez),'y')
    add_shape('EmergencyBack',back-opening,'yellow',category='Frame',metal=0)
    for sign,label in [(1,'Upper'),(-1,'Lower')]:
        # Rounded/chamfered front edge and short returns, rather than full side walls.
        outline=[(-.030,-.007),(.030,-.007),(.033,-.028),(.027,-.039),(-.027,-.039),(-.033,-.028)]
        hood=CrossSection([outline[::-1]]).extrude(.006).translate((ex,fy,ez+sign*.039-(.006 if sign<0 else 0)))
        add_shape('EmergencyGuard'+label,hood,'yellow',category='Frame',metal=0)
    # Source asset omits the white twist-release arrow. Add this separate photo detail.
    arrowpts=[]
    for a in np.linspace(-.5,1.35,28):arrowpts.append((.0125*math.cos(a),.0125*math.sin(a)))
    for a in np.linspace(1.35,-.5,28):arrowpts.append((.0111*math.cos(a),.0111*math.sin(a)))
    arrow=CrossSection([arrowpts]).extrude(.0002)
    arrow=arrow+CrossSection([[(.005, .0095),(.0035,.015),(-.001,.0105)]]).extrude(.0002)
    add_shape('EmergencyTwistArrow',arrow.rotate((90,0,0)).translate((ex,fy-.0331,ez)),'panel',category='Frame',metal=0)
    model.box('PowerSwitchBezel',[ex,fy-.0065,ez-.065],[.024,.001,.034],'steel',category='Frame',collision=False,metal=.7)
    # User requested plain front/right exterior panels; retain only door screws.
    for x in (-d['body_width']/2+.030,d['body_width']/2-.030):
        for zz in (d['caster_height']+.045,deck-.075):
            tag=('L' if x<0 else 'R')+('B' if zz<deck/2 else 'T')
            model.cyl('CabinetScrew'+tag,[x,-d['body_depth']/2-.0044,zz],[x,-d['body_depth']/2-.005,zz],.003,'steel',category='Cabinet',collision=False)
