"""Parametric reconstruction of the photographed UTM. Metres, Z up.

Part vertices are local to their group. Crosshead group origin is the upper
compression contact plane; its Z translation is lower_surface_z + gap.
Bellows group geometry has a unit height and is stretched only for display.
"""
from dataclasses import dataclass
import json
import math
from pathlib import Path

import numpy as np

COLORS = {
    'ivory': '#d5d6d3', 'panel': '#eeefeb', 'dark': '#24282d',
    'bellows': '#292c30', 'steel': '#aeb4bc', 'polished': '#d3d8de',
    'black': '#10151b', 'blue': '#24465b', 'yellow': '#edb81c',
    'red': '#ca2e27', 'teal': '#5b9c91', 'rubber': '#41464c',
}


@dataclass
class Part:
    name: str
    group: str
    category: str
    v: np.ndarray
    f: np.ndarray
    color: str
    metallic: float = 0.0
    roughness: float = .45
    collision: dict | None = None
    texture: str | None = None
    uv: np.ndarray | None = None
    normals: np.ndarray | None = None

    def json(self):
        result = dict(name=self.name, group=self.group, category=self.category,
                      vertices=np.round(self.v, 7).ravel().tolist(),
                      indices=self.f.ravel().tolist(), color=self.color,
                      metallic=self.metallic, roughness=self.roughness)
        if self.texture:
            result.update(texture=self.texture, uv=self.uv.ravel().tolist())
        if self.normals is not None:
            result['normals'] = np.round(self.normals, 7).ravel().tolist()
        return result


class UTM:
    def __init__(self, path):
        self.params = json.loads(Path(path).read_text())
        self.d = {k: float(v['value']) / 1000 for k, v in self.params['dimensions'].items()}
        self.preview = self.params['preview']
        self.min_gap = self.preview['min_gap_mm'] / 1000
        self.max_gap = self.preview['max_gap_mm'] / 1000
        self.default_gap = self.preview['default_gap_mm'] / 1000
        if not math.isfinite(self.preview['animation_seconds']) or self.preview['animation_seconds'] <= 0:
            raise ValueError('animation_seconds must be positive and finite')
        d = self.d
        self.lower_surface = d['deck_height'] + d['lower_fixture_height']
        self.upper_stack = sum(d[k] for k in ('upper_platen_thickness', 'upper_collar_height',
                              'upper_shaft_height', 'upper_connector_height', 'loadcell_height'))
        self.frame_top = d['body_height'] - d['top_screw_projection']
        self.top_under = self.frame_top - d['top_beam_thickness']
        self.fixed_top_adapter_bottom = self.top_under - d['top_adapter_height']
        self.geometric_max_gap = (self.fixed_top_adapter_bottom - d['upper_adapter_clearance']
            - d['crosshead_adapter_height'] - d['crosshead_thickness']
            - self.upper_stack - self.lower_surface)
        if not 0 <= self.min_gap <= self.default_gap <= self.max_gap <= self.geometric_max_gap:
            raise ValueError('Preview gaps exceed the geometric adapter clearance or are invalid')
        self.parts = []

    def pose(self, gap):
        if not math.isfinite(gap) or not self.min_gap <= gap <= self.max_gap:
            raise ValueError(f'gap must be in [{self.min_gap}, {self.max_gap}] metres')
        bottom = self.lower_surface + gap + self.upper_stack
        top = bottom + self.d['crosshead_thickness']
        return dict(gap=gap, lower_surface_z=self.lower_surface,
                    upper_surface_z=self.lower_surface + gap,
                    crosshead_bottom_z=bottom, crosshead_top_z=top,
                    upper_adapter_top_z=top + self.d['crosshead_adapter_height'],
                    bellows_lower_height=bottom - self.d['deck_height'],
                    bellows_upper_height=self.top_under - top)

    def groups(self, gap):
        p = self.pose(gap)
        groups = {'Fixed': {'translation': [0, 0, 0], 'scale': [1, 1, 1]},
                  'Crosshead': {'translation': [0, 0, p['upper_surface_z']], 'scale': [1, 1, 1]}}
        for side in ('Left', 'Right'):
            groups['BellowsLower' + side] = dict(translation=[0, 0, self.d['deck_height']], scale=[1, 1, p['bellows_lower_height']])
            groups['BellowsUpper' + side] = dict(translation=[0, 0, p['crosshead_top_z']], scale=[1, 1, p['bellows_upper_height']])
        return groups

    def indicator_layout(self):
        """Wall pivot, lower inner-link knuckle, then coaxial upper knuckle."""
        d = self.d
        wall = d['frame_width']/2
        mount_y = d['frame_y_offset'] + d['indicator_mount_y_offset']
        reach_y = d['indicator_rear_pivot_offset']
        inner_dy = d['indicator_elbow_rear_offset']
        outer_dy = reach_y - inner_dy
        inner_dz = d['indicator_arm_inner_rise']
        outer_dz = d['indicator_arm_outer_rise']
        inner_dx = math.sqrt(d['indicator_arm_inner_length']**2 - inner_dy**2 - inner_dz**2)
        outer_dx = math.sqrt(d['indicator_arm_outer_length']**2 - outer_dy**2 - outer_dz**2)
        mount_x = wall + d['indicator_wall_pivot_offset']
        elbow_x = mount_x + inner_dx
        upper_z = d['indicator_center_height']-outer_dz
        lower_z = upper_z-d['indicator_elbow_stack_height']
        return dict(x=elbow_x + outer_dx, y=mount_y,
                    elbow_x=elbow_x, elbow_y=mount_y+inner_dy,
                    tip_y=mount_y+reach_y, mount_y=mount_y, mount_x=mount_x,
                    mount_z=lower_z-inner_dz, elbow_z=lower_z,
                    elbow_upper_z=upper_z)

    def add(self, name, group, category, v, f, color, metal=0, rough=.45, collision=None, texture=None, uv=None):
        p = Part(name, group, category, np.asarray(v, float), np.asarray(f, int),
                 COLORS.get(color, color), metal, rough, collision, texture,
                 None if uv is None else np.asarray(uv, float))
        self.parts.append(p)
        return p

    def box(self, name, center, size, color='ivory', group='Fixed', category='Frame', collision=True, metal=0):
        signs = np.array([[-1,-1,-1],[1,-1,-1],[1,1,-1],[-1,1,-1],[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]])
        v = signs * np.array(size)/2 + center
        f = [[0,2,1],[0,3,2],[4,5,6],[4,6,7],[0,1,5],[0,5,4],
             [1,2,6],[1,6,5],[2,3,7],[2,7,6],[3,0,4],[3,4,7]]
        c = dict(type='box', center=list(center), size=list(size)) if collision else None
        return self.add(name,group,category,v,f,color,metal,collision=c)

    def cyl(self, name, p0, p1, radius, color='steel', group='Fixed', category='Fixtures',
            inner=0, n=64, collision=True, metal=.8, rough=.28):
        p0,p1 = np.asarray(p0,float),np.asarray(p1,float)
        direction=p1-p0; length=np.linalg.norm(direction); w=direction/length
        u=np.cross([0,1,0] if abs(w[1]) < .9 else [1,0,0],w);u/=np.linalg.norm(u);v=np.cross(w,u)
        t=np.arange(n)*2*np.pi/n; circle=np.cos(t)[:,None]*u + np.sin(t)[:,None]*v
        verts=[p0+radius*circle,p1+radius*circle];faces=[]
        for i in range(n):
            j=(i+1)%n;faces.extend([[i,j,n+j],[i,n+j,n+i]])
        if inner:
            verts.extend([p0+inner*circle,p1+inner*circle])
            for i in range(n):
                j=(i+1)%n
                faces.extend([[i,2*n+j,j],[i,2*n+i,2*n+j],
                              [n+i,n+j,3*n+j],[n+i,3*n+j,3*n+i],
                              [2*n+i,3*n+j,2*n+j],[2*n+i,3*n+i,3*n+j]])
        else:
            verts.append(np.array([p0,p1]))
            for i in range(n):
                j=(i+1)%n;faces.extend([[2*n,j,i],[2*n+1,n+i,n+j]])
        rpy=[0,0,0]
        if abs(w[2]-1)<1e-9: pass
        elif abs(w[2]+1)<1e-9: rpy=[math.pi,0,0]
        elif abs(w[0]) > .999: rpy=[0, math.copysign(math.pi/2,w[0]),0]
        elif abs(w[1]) > .999: rpy=[-math.copysign(math.pi/2,w[1]),0,0]
        else: rpy=[0, math.acos(float(np.clip(w[2],-1,1))), math.atan2(w[1],w[0])]
        c = dict(type='cylinder', center=((p0+p1)/2).tolist(),radius=radius,length=length,rpy=rpy) if collision else None
        return self.add(name,group,category,np.concatenate(verts),faces,color,metal,rough,collision=c)

    def face(self,name,x,y,z,width,height,texture,group='Fixed',category='Indicator',rear=False):
        p = self.add(name,group,category,
            [[x-width/2,y,z-height/2],[x+width/2,y,z-height/2],
             [x+width/2,y,z+height/2],[x-width/2,y,z+height/2]],
            [[0,1,2],[0,2,3]],'#ffffff',texture=texture,uv=[[0,0],[1,0],[1,1],[0,1]])
        if rear:
            p.f=p.f[:,::-1].copy()
            p.uv[:,0]=1-p.uv[:,0]
        return p

    def build_parts(self):
        self.parts=[];d=self.d; y=d['frame_y_offset'];deck=d['deck_height'];W=d['body_width'];D=d['body_depth'];H=self.frame_top
        F=d['frame_width'];gap=d['column_clearance'];colw=(F-gap)/2
        cap=self.params['rendering_assumptions']['top_plate_thickness_mm']/1000
        column_top=H-cap; colz=(deck+column_top)/2
        # Cabinet and casters: reference photo base on the floor, not on the robot table.
        self.box('Cabinet', [0,0,(d['caster_height']+deck-d['deck_thickness'])/2],
                 [W,D,deck-d['deck_thickness']-d['caster_height']], category='Cabinet')
        self.box('BaseDeck',[0,0,deck-d['deck_thickness']/2],[W,D,d['deck_thickness']], 'dark',category='Cabinet')
        self.box('CabinetDoor',[0,-D/2-.002,(deck+d['caster_height'])/2-.016],[W-.036,.004,deck-d['caster_height']-.068], 'panel',category='Cabinet',collision=False)
        for sx in (-1,1):
            for sy in (-1,1):
                x,yy=sx*(W/2-.065),sy*(D/2-.060);tag=f'{sx}_{sy}'.replace('-','n')
                self.cyl('CasterStem'+tag,[x,yy,.044],[x,yy,d['caster_height']+.005],.014,category='Cabinet')
                self.cyl('CasterWheel'+tag,[x-.021,yy,.032],[x+.021,yy,.032],.032,'rubber',category='Cabinet',metal=0)
                self.cyl('CasterHub'+tag,[x-.023,yy,.032],[x+.023,yy,.032],.012,category='Cabinet',collision=False)
        for sx,side in [(-1,'Left'),(1,'Right')]:
            x=sx*(gap/2+colw/2)
            self.box(side+'Column',[x,y,colz],[colw,d['column_depth'],column_top-deck],'ivory')
            self.box(side+'FrontLip',[sx*(gap/2+.006),y-d['column_depth']/2-.001,colz],[.012,.004,column_top-deck],'panel',collision=False)
            self.cyl(side+'ScrewWasher',[x,y,H],[x,y,H+.008],.033,'dark',category='Frame')
            self.cyl(side+'ScrewTop',[x,y,H+.008],[x,y,H+d['top_screw_projection']],.027,'dark',n=6,category='Frame')
            # Each bellows is a closed pleated strip along the inward column wall.
            for portion,folds in [('Upper',42),('Lower',20)]:
                group='Bellows'+portion+side;zs=np.linspace(0,1,2*folds+1)
                profile=[]
                for i,z in enumerate(zs):
                    xx=sx*(gap/2 - (.001 if i%2==0 else d['bellows_relief']))
                    profile.append([xx,z])
                verts=[]
                for xx,z in profile:verts.extend([[xx,y-d['bellows_depth']/2,z],[xx,y+d['bellows_depth']/2,z]])
                faces=[]
                for i in range(len(profile)-1):
                    a=2*i;faces.extend([[a,a+1,a+3],[a,a+3,a+2]])
                if sx>0:faces=[f[::-1] for f in faces]
                self.add(group,group,'Bellows',verts,faces,'bellows',rough=.78)
        # One full-width black top surface covers both columns and the centre beam.
        # From the front, the deeper beam still sits between the white casings.
        self.box('TopBeam',[0,y,H-(d['top_beam_thickness']+cap)/2],[gap,d['column_depth'],d['top_beam_thickness']-cap],'dark')
        self.box('TopPlate',[0,y,H-cap/2],[F,d['column_depth'],cap],'dark')
        # Fixed upper attachment socket and flange.
        flange_height=.020*d['top_adapter_flange_diameter']/.100
        self.cyl('TopAdapterFlange',[0,y,self.top_under-flange_height],[0,y,self.top_under],d['top_adapter_flange_diameter']/2,inner=d['top_adapter_socket_diameter']/2)
        self.cyl('TopAdapterSocket',[0,y,self.fixed_top_adapter_bottom],[0,y,self.top_under-flange_height],d['top_adapter_shaft_diameter']/2,inner=d['top_adapter_socket_diameter']/2)
        self.cyl('TopAdapterPin',[0,y-.031,self.fixed_top_adapter_bottom+.024],[0,y+.031,self.fixed_top_adapter_bottom+.024],.007,'dark',collision=False)
        for i in range(4):
            a=i*np.pi/2+np.pi/4;xx=.039*np.cos(a);yy=y+.039*np.sin(a)
            self.cyl('TopAdapterBolt'+str(i),[xx,yy,self.top_under-.023],[xx,yy,self.top_under-.019],.006,'black',n=6,collision=False)
        # Lower compression fixture. Datum is the top plane of LowerPlaten.
        lower_top=self.lower_surface;pr=d['platen_diameter']/2;pt=d['platen_thickness'];cl=d['fixture_collar_height']
        self.cyl('LowerFlange',[0,y,deck],[0,y,deck+d['lower_flange_height']],d['lower_flange_diameter']/2)
        self.cyl('LowerShaft',[0,y,deck+d['lower_flange_height']],[0,y,lower_top-pt-cl],d['fixture_shaft_diameter']/2)
        self.cyl('LowerCollar',[0,y,lower_top-pt-cl],[0,y,lower_top-pt],d['fixture_collar_diameter']/2)
        self.cyl('LowerPlaten',[0,y,lower_top-pt],[0,y,lower_top],pr,'polished',n=128)
        for i in range(4):
            a=np.pi/4+i*np.pi/2;xx=.039*np.cos(a);yy=y+.039*np.sin(a)
            self.cyl('LowerBoltSocket'+str(i),[xx,yy,deck+.019],[xx,yy,deck+.0203],.007,'black',n=32,collision=False)
            self.cyl('LowerBoltHead'+str(i),[xx,yy,deck+.0195],[xx,yy,deck+.0205],.004,'dark',n=6,collision=False)
        pinz=deck+.046
        self.cyl('LowerLockPin',[0,y-.047,pinz],[0,y-.020,pinz],.009,'steel')
        for i in range(4):
            self.cyl('LowerPinRidge'+str(i),[0,y-.047+i*.004,pinz],[0,y-.045+i*.004,pinz],.010,'polished',collision=False)
        # Moving fixture, built relative to its compression contact plane.
        g='Crosshead'
        pt=d['upper_platen_thickness'];pr=d['upper_platen_diameter']/2;cl=d['upper_collar_height']
        self.cyl('UpperPlaten',[0,y,0],[0,y,pt],pr,'polished',g,n=128)
        self.cyl('UpperCollar',[0,y,pt],[0,y,pt+cl],d['upper_collar_diameter']/2,group=g)
        z=pt+cl
        self.cyl('UpperShaft',[0,y,z],[0,y,z+d['upper_shaft_height']],d['upper_shaft_diameter']/2,group=g)
        self.cyl('UpperLockPin',[0,y-.045,z+.030],[0,y-.020,z+.030],.009,group=g)
        for i in range(4):
            self.cyl('UpperPinRidge'+str(i),[0,y-.045+i*.004,z+.030],[0,y-.043+i*.004,z+.030],.010,'polished',g,collision=False)
        z+=d['upper_shaft_height']
        # Photo30590: narrow neck, broad hex nut, then a separate cell-side boss.
        neck=d['upper_connector_neck_height'];nut=d['upper_connector_nut_height']
        self.cyl('UpperThread',[0,y,z],[0,y,z+neck],d['upper_connector_neck_diameter']/2,group=g)
        self.cyl('UpperNut',[0,y,z+neck],[0,y,z+neck+nut],d['upper_connector_nut_diameter']/2,group=g,n=6)
        self.cyl('UpperConnectorSpigot',[0,y,z+neck+nut],[0,y,z+d['upper_connector_height']],d['upper_connector_spigot_diameter']/2,group=g)
        z+=d['upper_connector_height'];lch=d['loadcell_height'];lcr=d['loadcell_diameter']/2
        self.cyl('LoadCellBody',[0,y,z],[0,y,z+lch],lcr,'blue',g,'LoadCell',inner=.012,rough=.45)
        self.box('LoadCellTerminal',[0,y+lcr+.007,z+lch/2],[.070,.030,.040],'blue',g,'LoadCell')
        self.cyl('LoadCellConnector',[-.050,y+lcr,z+lch/2],[-.035,y+lcr,z+lch/2],.010,'black',g,'LoadCell')
        self.face('LoadCellLabel',0,y+lcr+.0222,z+lch/2,.060,.028,'textures/loadcell.png',g,'LoadCell',rear=True)
        for i in range(8):
            a=i*np.pi/4;xx=d['loadcell_pcd']/2*np.cos(a);yy=y+d['loadcell_pcd']/2*np.sin(a)
            self.cyl('LoadCellBolt'+str(i),[xx,yy,z-.008],[xx,yy,z+.001],.006,'black',g,'LoadCell',n=6,collision=False)
        z=self.upper_stack
        self.box('CrossheadBeam',[0,y,z+d['crosshead_thickness']/2],[gap,d['crosshead_depth'],d['crosshead_thickness']],'dark',g,'Crosshead')
        z+=d['crosshead_thickness']
        self.cyl('CrossheadAdapter',[0,y,z],[0,y,z+d['crosshead_adapter_height']],d['crosshead_adapter_diameter']/2,group=g,inner=d['crosshead_adapter_socket_diameter']/2)
        self.cyl('CrossheadAdapterPin',[0,y-.041,z+.029],[0,y+.041,z+.029],.008,'dark',g,collision=False)
        for i in range(6):
            a=i*np.pi/3;xx=.054*np.cos(a);yy=y+.054*np.sin(a)
            self.cyl('CrossheadMountHole'+str(i),[xx,yy,z],[xx,yy,z+.0002],.0035,'black',g,collision=False)
        # Machined concentric markings, flush visual details, never collision geometry.
        for prefix,group,z0 in [('Lower','Fixed',lower_top+.00001),('Upper',g,.00001)]:
            for i,r in enumerate([.012,.024,.036,.048,.060]):
                self.cyl(prefix+'Ring'+str(i),[0,y,z0],[0,y,z0+.00002],r,'steel',group,inner=r-.00025,n=96,collision=False,rough=.6)
        # Limit switch rail, stops and emergency control on column front faces.
        railx=-(gap/2+colw/2);fy=y-d['column_depth']/2-.003
        self.box('LimitRail',[railx,fy,(deck+self.top_under)/2],[.005,.004,self.top_under-deck-.100],'black',collision=False)
        for i,zz in enumerate([deck+.16,self.top_under-.22]):
            self.cyl('LimitStop'+str(i),[railx,fy-.004,zz],[railx,fy-.014,zz],.016,'dark',category='Frame',metal=0,collision=False)
            self.cyl('LimitStopCap'+str(i),[railx,fy-.014,zz],[railx,fy-.017,zz],.012,'red',category='Frame',metal=0,collision=False)
        ex=-railx;ez=deck+.16
        self.box('EmergencyBack',[ex,fy-.003,ez],[.060,.010,.075],'yellow',category='Frame')
        self.box('EmergencyHood',[ex,fy-.024,ez+.039],[.066,.055,.008],'yellow',category='Frame')
        self.cyl('EmergencyButton',[ex,fy-.009,ez],[ex,fy-.033,ez],.022,'red',category='Frame',metal=0)
        self.box('PowerSwitch',[ex,fy-.007,ez-.065],[.018,.012,.027],'black',category='Frame',collision=False)
        self.box('PowerRocker',[ex,fy-.014,ez-.065],[.011,.003,.018],'red',category='Frame',collision=False)
        # Side-mounted indicator and articulated support arm.
        iw,ih,idp=d['indicator_width'],d['indicator_height'],d['indicator_depth'];iz=d['indicator_center_height']
        layout=self.indicator_layout();ix,iy=layout['x'],layout['y']
        mount_y=layout['mount_y'];arm_y=layout['elbow_y'];tip_y=layout['tip_y']
        elbow=layout['elbow_x'];back_y=iy+idp/2
        mount_z=layout['mount_z'];elbow_z=layout['elbow_z'];upper_z=layout['elbow_upper_z']
        mount_x=layout['mount_x']
        self.box('IndicatorWallMount',[F/2+.006,mount_y,mount_z],[.012,.065,.120],'ivory',category='Indicator')
        self.box('IndicatorWallPivotLug',[(F/2+.012+mount_x)/2,mount_y,mount_z-.021],[mount_x-F/2-.012,.036,.014],'ivory',category='Indicator')
        self.cyl('IndicatorWallPivot',[mount_x,mount_y,mount_z-.025],[mount_x,mount_y,mount_z+.025],.018,'ivory',category='Indicator',metal=.1)
        self.cyl('IndicatorWallPivotCap',[mount_x,mount_y,mount_z+.025],[mount_x,mount_y,mount_z+.029],.0165,'black',category='Indicator',collision=False)
        self.cyl('IndicatorArmInner',[mount_x,mount_y,mount_z],[elbow,arm_y,elbow_z],.017,'ivory',category='Indicator',metal=.1)
        half_stack=d['indicator_elbow_stack_height']/2
        self.cyl('IndicatorElbowLower',[elbow,arm_y,elbow_z-.016],[elbow,arm_y,elbow_z+half_stack-.001],.022,'ivory',category='Indicator',metal=.1)
        self.cyl('IndicatorElbowBearing',[elbow,arm_y,elbow_z+half_stack-.001],[elbow,arm_y,elbow_z+half_stack+.001],.0223,'black',category='Indicator')
        self.cyl('IndicatorElbowUpper',[elbow,arm_y,elbow_z+half_stack+.001],[elbow,arm_y,upper_z+.024],.022,'ivory',category='Indicator',metal=.1)
        self.cyl('IndicatorElbowCap',[elbow,arm_y,upper_z+.024],[elbow,arm_y,upper_z+.029],.019,'black',category='Indicator',collision=False,metal=0)
        self.cyl('IndicatorArmOuter',[elbow,arm_y,upper_z],[ix,tip_y,iz],.017,'ivory',category='Indicator',metal=.1)
        # The panel end also swivels vertically. The rear black yoke carries
        # a separate transverse tilt hinge; it is not a solid axial spacer.
        self.cyl('IndicatorWristPivot',[ix,tip_y,iz-.012],[ix,tip_y,iz+.018],.014,'ivory',category='Indicator',metal=.1)
        self.cyl('IndicatorPanelPivotBase',[ix,back_y+.005,iz],[ix,back_y+.015,iz],.030,'black',category='Indicator',metal=0)
        for side,sign in [('Left',-1),('Right',1)]:
            self.box('IndicatorTiltYoke'+side,[ix+sign*.019,back_y+.025,iz],[.007,.035,.026],'black',category='Indicator')
        self.cyl('IndicatorTiltJoint',[ix-.023,back_y+.033,iz],[ix+.023,back_y+.033,iz],.0045,'black',category='Indicator',metal=0)
        self.box('IndicatorRearBracketVertical',[ix,back_y+.002,iz],[.042,.005,.100],'black',category='Indicator')
        self.box('IndicatorRearBracketHorizontal',[ix,back_y+.002,iz],[.100,.005,.042],'black',category='Indicator')
        for bx in (-.038,.038):
            for bz in (-.038,.038):
                tag=('L' if bx<0 else 'R')+('B' if bz<0 else 'T')
                self.box('IndicatorBracketEar'+tag,[ix+bx,back_y+.002,iz+bz],[.024,.005,.024],'black',category='Indicator',collision=False)
                self.cyl('IndicatorBracketBolt'+tag,[ix+bx,back_y+.004,iz+bz],[ix+bx,back_y+.007,iz+bz],.004,'steel',category='Indicator',collision=False,n=6)
        self.box('IndicatorCase',[ix,iy,iz],[iw,idp,ih],'ivory',category='Indicator')
        self.face('IndicatorFace',ix,iy-idp/2-.0001,iz,iw-.014,ih-.014,'textures/indicator.png')
        from details import refine
        refine(self)
        return self.parts
