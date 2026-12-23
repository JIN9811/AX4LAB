"""Photographed stationary furniture. Tabletop remains the existing world datum."""
import json
import math
from pathlib import Path
import xml.etree.ElementTree as E


def data_root():
    source=Path(__file__).resolve().parents[1]
    if (source/'config/workcell.json').is_file():
        return source
    from ament_index_python.packages import get_package_share_directory
    return Path(get_package_share_directory('rebot_vr_mock'))


def load_workcell(path=None):
    config=json.loads(Path(path or data_root()/'config/workcell.json').read_text())
    if config.get('schema')!='rebot.workcell.v1':
        raise ValueError('Unsupported workcell schema')
    t=config['table']
    for name,value in t.items():
        if name.endswith('_m') and (isinstance(value,bool) or not isinstance(value,(int,float))
                or not math.isfinite(value) or value<0 or (value==0 and name!='leg_inset_m')):
            raise ValueError('Invalid table dimension: '+name)
    if 2*(t['leg_inset_m']+t['profile_m'])>=min(t['depth_m'],t['width_m']):
        raise ValueError('Table profiles do not fit the footprint')
    if not t['wheel_diameter_m']<t['lower_rail_bottom_m']<t['height_m']-t['wood_thickness_m']-t['profile_m']:
        raise ValueError('Table underframe does not fit')
    return config


def _shape(link,name,center,shape,attributes,color,collision=True,rpy=(0,0,0)):
    for kind in ('visual','collision') if collision else ('visual',):
        element=E.SubElement(link,kind,name=name)
        E.SubElement(element,'origin',xyz=' '.join(map(str,center)),rpy=' '.join(map(str,rpy)))
        geometry=E.SubElement(element,'geometry')
        E.SubElement(geometry,shape,**{k:str(v) for k,v in attributes.items()})
        if kind=='visual':
            mat=E.SubElement(element,'material',name='workcell_'+name)
            E.SubElement(mat,'color',rgba=color)


def _box(link,name,center,size,color,collision=True):
    _shape(link,name,center,'box',{'size':' '.join(map(str,size))},color,collision)


def append_table(root,sem,config=None):
    t=(config or load_workcell())['table']
    depth,width,wood,height,p=[t[k] for k in ('depth_m','width_m','wood_thickness_m','height_m','profile_m')]
    wood_color='0.68 0.44 0.22 1';silver='0.67 0.70 0.72 1';slot='0.16 0.19 0.20 1'
    table=E.SubElement(root,'link',name='table_top')
    _box(table,'wood_top',[depth/2,0,-wood/2],[depth,width,wood],wood_color)
    frame=E.SubElement(root,'link',name='table_underframe')
    floor=E.SubElement(root,'link',name='workcell_floor')
    for child,parent in [('table_top','world'),('table_underframe','table_top'),('workcell_floor','world')]:
        j=E.SubElement(root,'joint',name='table_mount' if child=='table_top' else child+'_mount',type='fixed')
        E.SubElement(j,'parent',link=parent);E.SubElement(j,'child',link=child)
    inset=t['leg_inset_m'];xs=[inset+p/2,depth-inset-p/2];ys=[-width/2+inset+p/2,width/2-inset-p/2]
    bottom=-height+t['wheel_diameter_m'];top=-wood

    def extrusion(name,center,size,axis):
        _box(frame,name,center,size,silver)
        # Recessed dark slots are visual only; conservative solid profile collisions.
        for normal in [i for i in range(3) if i!=axis]:
            for sign in (-1,1):
                pos=list(center);pos[normal]+=sign*(p/2+.0002)
                dims=list(size)
                for i in range(3):
                    if i!=axis:dims[i]=.0005 if i==normal else .006
                _box(frame,name+'_slot_'+str(normal)+'_'+str(sign),pos,dims,slot,False)

    for i,(x,y) in enumerate((x,y) for x in xs for y in ys):
        extrusion('leg_'+str(i),[x,y,(top+bottom)/2],[p,p,top-bottom],2)
        _shape(frame,'wheel_'+str(i),[x,y,-height+t['wheel_diameter_m']/2],'cylinder',
               {'radius':t['wheel_diameter_m']/2,'length':.026},'0.12 0.13 0.14 1',rpy=(math.pi/2,0,0))
        _box(frame,'wheel_fork_'+str(i),[x,y,bottom-.008],[.045,.038,.022],silver,False)
    for level,z in [('top',-wood-p/2),('lower',-height+t['lower_rail_bottom_m']+p/2)]:
        for i,y in enumerate(ys):
            extrusion('rail_'+level+'_x'+str(i),[depth/2,y,z],[xs[1]-xs[0]-p,p,p],0)
        for i,x in enumerate(xs):
            extrusion('rail_'+level+'_y'+str(i),[x,0,z],[p,ys[1]-ys[0]-p,p],1)
    shelf=t['shelf_thickness_m']
    shelf_z=-height+t['lower_rail_bottom_m']+p+shelf/2
    # Three flush pieces describe one shelf with leg-sized corner cutouts.
    _box(frame,'lower_shelf',[depth/2,0,shelf_z],
         [xs[1]-xs[0]-p,ys[1]-ys[0]+p,shelf],wood_color)
    for i,x in enumerate(xs):
        _box(frame,'lower_shelf_side_'+str(i),[x,0,shelf_z],
             [p,ys[1]-ys[0]-p,shelf],wood_color)
    _box(floor,'floor',[.1,0,-height-.005],[3,3,.01],'0.43 0.45 0.44 1')
    for a,b in [('table_top','table_underframe'),('table_underframe','workcell_floor')]:
        E.SubElement(sem,'disable_collisions',link1=a,link2=b,reason='Adjacent')
