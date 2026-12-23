"""Articulate the converted source CAD; all exported geometry is in metres."""
import json
from pathlib import Path
import numpy as np
import trimesh

ROOT = Path(__file__).resolve().parent


def crease_mesh(mesh):
    """Do not average a flat plate's normals with its perpendicular edges."""
    v=np.asarray(mesh.vertices);f=np.asarray(mesh.faces);tri=v[f]
    cross=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
    normal=cross/np.maximum(np.linalg.norm(cross,axis=1)[:,None],1e-30)
    adjacency=[[] for _ in v]
    for fi,face in enumerate(f):
        for corner,vi in enumerate(face):adjacency[vi].append((fi,corner))
    corners=np.empty((len(f),3,3));threshold=np.cos(np.deg2rad(35))
    for attached in adjacency:
        if not attached:continue
        idx=np.array([a[0] for a in attached]);n=normal[idx]
        smooth=(n@n.T>=threshold).astype(float)@cross[idx]
        smooth/=np.maximum(np.linalg.norm(smooth,axis=1)[:,None],1e-30)
        for (fi,c),s in zip(attached,smooth):corners[fi,c]=s
    packed=np.round(np.c_[tri.reshape(-1,3),corners.reshape(-1,3)],9)
    unique,inverse=np.unique(packed,axis=0,return_inverse=True)
    return unique[:,:3],inverse.reshape(-1,3),unique[:,3:]


def material(label, group):
    s = label.lower()
    # Product photos show charcoal housings and clear smoked glass. A translucent
    # diffuse grey surface (the old material) looks like frosted plastic.
    if 'display' in s or 'status card' in s or 'touch tile' in s:
        return dict(color='#151719' if 'frame' in s else '#080b0d', opacity=1., metallic=.05, roughness=.24)
    if 'inset cover glass' in s:
        return dict(color='#030405', opacity=1., metallic=0., roughness=.12)
    if 'glaz' in s or 'cover panel' in s or 'arched cover' in s or 'translucent' in s:
        return dict(color='#424847', opacity=.12, metallic=0., roughness=.015,
                    transmission=.96, ior=1.49, glass_color='#c4cbc7', thickness_m=.0028)
    if 'clear cover' in s or 'cover glass' in s:
        return dict(color='#3e4543', opacity=.15, metallic=0., roughness=.025,
                    transmission=.94, ior=1.49, glass_color='#bcc6c0', thickness_m=.002)
    if 'filament' in s:
        colors=['#5c6366','#5175b3','#79a555','#c67749']
        c=colors[int(group[-1])-1] if group.startswith('Filament spool') else '#454d50'
    elif any(w in s for w in ['rod','screw','guide','roller','silver','fastener','nozzle']): c='#a6afb1'
    elif 'textured' in s: c='#afa16f'
    elif 'heater plate' in s: c='#666e70'
    elif 'door pull' in s or 'top cover pull' in s: c='#939d9e'
    elif 'marking' in s: c='#b9c0bd' if 'AMS' in group else '#555d5c'
    elif 'indicator' in s: c='#63b47d'
    elif 'display content' in s or 'status card' in s: c='#193537'
    elif 'touch icon' in s or 'status mark' in s: c='#d4e8db'
    elif 'flange' in s or 'raised rim' in s: c='#bfc1bd'
    elif any(w in s for w in ['seal','gasket','sock','belt','hub','tile','socket']): c='#171e20'
    else: c='#252628'
    return dict(color=c,opacity=1.,metallic=.65 if c=='#a6afb1' else .12,roughness=.35 if c=='#a6afb1' else .65)


def load_model():
    params=json.loads((ROOT/'parameters.json').read_text())
    d={k:v['value'] for k,v in params['dimensions'].items()}
    z=d['main_nozzle_height_mm']/1000;cy=d['bed_center_y_mm']/1000
    bed_y_offset=d.get('bed_assembly_y_offset_mm',0)/1000
    if 'top_glass_thickness_mm' in d:
        derived=d['top_glass_upper_z_mm']-d['top_glass_thickness_mm']-d['nozzle_to_lid_mm']
        if not np.isclose(d['main_nozzle_height_mm'],derived):
            raise ValueError('Nozzle datum disagrees with the documented dimension chain')
    rod_correction=d['nozzle_to_lower_rod_mm']-(360.6-316)
    lid=np.array(d['ams_lid_hinge_source_mm'],dtype=float)
    ams_scale=np.array([1,1,226/226.2])
    def ams(v):
        return (v-np.array([0,0,481]))*ams_scale+np.array([0,0,d['ams_base_height_mm']])
    lid=ams(lid)/1000
    links={
        'base':dict(parent=None,origin=[0,0,0]),
        'gantry_y':dict(parent='base',origin=[0,cy-.128,z],axis=[0,1,0],joint='head_y',key='head_y_mm',type='prismatic',limit=[0,.256]),
        'toolhead_x':dict(parent='gantry_y',origin=[-.128,0,0],axis=[1,0,0],joint='head_x',key='head_x_mm',type='prismatic',limit=[0,.256]),
        'bed_z':dict(parent='base',origin=[0,cy+bed_y_offset,z],axis=[0,0,-1],joint='bed_down',key='bed_down_mm',type='prismatic',limit=[0,.260]),
        'door':dict(parent='base',origin=(np.array(d['door_hinge_mm'])/1000).tolist(),axis=[0,0,-1],joint='door_open',key='door_deg',type='revolute',limit=[0,float(np.deg2rad(120))]),
        'ams_lid':dict(parent='base',origin=lid.tolist(),axis=[-1,0,0],joint='ams_lid_open',key='ams_lid_deg',type='revolute',limit=[0,float(np.deg2rad(80))])
    }
    links['aux_hotend']=dict(parent='toolhead_x',origin=[0,0,.004],axis=[0,0,-1],joint='aux_lift',key='nozzle_select_mm',type='prismatic',limit=[0,.008],multiplier=8/20.5,mimic='nozzle_select')
    links['blocker_height']=dict(parent='toolhead_x',origin=[0,0,.004],axis=[0,0,-1],joint='blocker_cam_lift',key='nozzle_select_mm',type='prismatic',limit=[0,.004],multiplier=4/20.5,mimic='nozzle_select')
    links['nozzle_blocker']=dict(parent='blocker_height',origin=[.0205,0,0],axis=[-1,0,0],joint='nozzle_select',key='nozzle_select_mm',type='prismatic',limit=[0,.0205])
    parts=[]
    detail_dir=ROOT/'sources/photo-reconstruction'
    detail_meta=json.loads((detail_dir/'manifest.json').read_text()) if (detail_dir/'manifest.json').exists() else {'parts':[],'replaces':[]}
    assembly_dir=ROOT/'sources/assembly-reconstruction'
    assembly_meta=json.loads((assembly_dir/'manifest.json').read_text()) if (assembly_dir/'manifest.json').exists() else {'parts':[],'replaces':[]}
    interior_dir=ROOT/'sources/interior-reconstruction'
    interior_meta=json.loads((interior_dir/'manifest.json').read_text()) if (interior_dir/'manifest.json').exists() else {'parts':[],'replaces':[]}
    window=json.loads((ROOT/'interior_dimensions.json').read_text())['side_window']
    replacements=set(detail_meta['replaces'])|set(assembly_meta['replaces'])|set(interior_meta['replaces'])
    for item in json.loads((ROOT/'sources/converted/manifest.json').read_text()):
        # The vendor slicer mesh already includes the outline and pull tab.
        if item['id'] in {'g07_b002','g07_b003'} or item['id'] in replacements:
            continue
        raw=json.loads((ROOT/'sources/converted'/f"{item['id']}.json").read_text())
        v=np.array(raw['vertices_mm']);f=np.array(raw['faces'],dtype=np.int32)
        group=item['group'];label=item['label'];gi=int(item['id'][1:3]);link='base'
        if item['id']=='g00_b002':
            floor=json.loads((ROOT/'interior_dimensions.json').read_text())['floor']
            v[:,2]+=floor['top_z_mm']-37.
        if item['id']=='g00_b000':
            # Registered front crossbar edge: change the aperture lip, not
            # the official body envelope or the independent side windows.
            front_lip=(v[:,1]<-190)&np.isclose(v[:,2],410.)
            v[front_lip,2]=d.get('front_opening_top_z_mm',410.)
            # Only the two side-window aperture loops: preserve the rest of the
            # original wrap, including its solid rear panel and front opening.
            mask=(np.abs(v[:,0])>=190.49)&(np.abs(v[:,1])<=148.01)&(v[:,2]>=335.49)&(v[:,2]<=438.51)
            lo,hi=window['aperture_z_mm']
            v[mask,2]=lo+(v[mask,2]-335.5)*(hi-lo)/(438.5-335.5)
        elif item['id'] in {'g01_b000','g02_b000'}:
            lo,hi=window['glass_z_mm']
            v[:,2]=lo+(v[:,2]-336.5)*(hi-lo)/(437.5-336.5)
        # Preserve the original circular AMS arch and end trims. The front
        # opening is closed by a separate clear panel below, not by stretching Y.
        if gi>=10:v=ams(v)
        if gi==6:
            if item['id'] in {'g06_b016','g06_b017'}:
                v[:,0]+=d['aux_nozzle_offset_x_mm']-26
            link='toolhead_x';v-=np.array([-11,-78,316])
        elif gi==7 or gi==5 and label.startswith('Bed support'):
            link='bed_z';v-=np.array([0,d['bed_center_y_mm'],d['source_heater_top_mm']+d['plate_mesh_thickness_mm']])
        elif gi==5 and any(label.startswith(x) for x in ['X guide rod','X carriage end block','CoreXY belt span']):
            link='gantry_y';v-=np.array([0,-78,316]);v[:,2]+=rod_correction
        elif gi==5 and label.startswith('Y linear guide'):
            v[:,2]+=d['main_nozzle_height_mm']-316+rod_correction
        elif gi in [3,4] and not label.startswith('Door hinge'):
            link='door';v-=np.array(d['door_hinge_mm'])
        elif gi==20 or gi==10 and (label.startswith('Lid end trim') or label=='Front lid latch'):
            link='ams_lid';v-=lid*1000
        if item['id']=='g00_b012':
            v[:,2]=d['top_glass_upper_z_mm']+(v[:,2]-481)*d['top_glass_thickness_mm']/4
        elif item['id']=='g00_b011':
            v[:,2]+=d['top_glass_upper_z_mm']-d['top_glass_thickness_mm']-477
        elif item['id']=='g00_b013':
            v[:,2]+=d['top_glass_upper_z_mm']-481
        mesh=trimesh.Trimesh(vertices=v/1000,faces=f,process=False)
        # OCP gives a few repeated seam vertices; remove degenerate triangles.
        mesh.update_faces(mesh.nondegenerate_faces(height=1e-12));mesh.remove_unreferenced_vertices()
        vertices,faces,normals=crease_mesh(mesh)
        parts.append(dict(name=item['id'],label=label,source_group=group,link=link,
                          vertices=vertices,faces=faces,normals=normals,**material(label,group)))
    # The AMS front ledge was absent from the source CAD. Close that gap at
    # gasket height while retaining every original dome vertex and the hinge.
    front=d['ams_front_infill_mm']
    w=front['half_width'];yf=front['front_y'];yr=front['rear_y'];r=front['corner_radius']
    outline=[[-w,yr],[-w,yf+r]]
    outline += [[-w+r+r*np.cos(a),yf+r+r*np.sin(a)] for a in np.linspace(np.pi,1.5*np.pi,9)[1:]]
    outline += [[w-r,yf]]
    outline += [[w-r+r*np.cos(a),yf+r+r*np.sin(a)] for a in np.linspace(1.5*np.pi,2*np.pi,9)[1:]]
    outline += [[w,yr]]
    n=len(outline);top=front['top_z'];thickness=front['thickness']
    v=np.array([[x,y,z] for z in (top-thickness,top) for x,y in outline])
    faces=[[0,i+1,i] for i in range(1,n-1)]+[[n,n+i,n+i+1] for i in range(1,n-1)]
    for i in range(n):
        j=(i+1)%n;faces.extend([[i,j,n+j],[i,n+j,n+i]])
    mesh=trimesh.Trimesh(vertices=ams(v)/1000-lid,faces=faces,process=False)
    vertices,faces,normals=crease_mesh(mesh)
    parts.append(dict(name='ams_front_infill',label='AMS front clear cover panel',
        source_group='Front gap closure; original circular dome retained',link='ams_lid',
        vertices=vertices,faces=faces,normals=normals,collide=True,
        geometry_status='photo_proportioned_unmeasured',**material('cover panel','AMS')))
    plate=trimesh.load(ROOT/'sources/bambustudio/bbl-3dp-X1.stl',force='mesh',process=False)
    # Bambu Studio coordinates are the printable square's lower-left origin.
    # Preserve the vendor mesh at scale 1, including its asymmetric tabs.
    plate.vertices=(plate.vertices-np.array([128.,128.,0.]))/1000
    vertices,faces,normals=crease_mesh(plate)
    parts.append(dict(name='official_build_plate',label='Bambu Studio X2D build plate',
                      source_group='Official Bambu Studio bed geometry',link='bed_z',
                      vertices=vertices,faces=faces,normals=normals,
                      color='#afa16f',opacity=1.,metallic=.45,roughness=.75))
    for directory,meta in [(detail_dir,p) for p in detail_meta['parts']]+[(assembly_dir,p) for p in assembly_meta['parts']]+[(interior_dir,p) for p in interior_meta['parts']]:
        if directory!=interior_dir and meta['name'] in interior_meta['replaces']:continue
        raw=json.loads((directory/(meta['name']+'.json')).read_text())
        vertices=np.array(raw['vertices_mm'])/1000
        # Shift the fixed Z hardware with its moving bed, not the XY gantry
        # or enclosure. Bed-local meshes follow their corrected joint origin.
        if meta['link']=='base' and meta['name'].startswith((
                'interior_z_leadscrew_', 'interior_z_guide_', 'interior_lead_',
                'interior_guide_')):
            vertices[:,1]+=bed_y_offset
        mesh=trimesh.Trimesh(vertices=vertices,faces=raw['faces'],process=False)
        mesh.update_faces(mesh.nondegenerate_faces(height=1e-12));mesh.remove_unreferenced_vertices()
        vertices,faces,normals=crease_mesh(mesh)
        if meta['name'] in {'g06_b017','photo_hotend_sock_1','photo_hotend_break_1','photo_hotend_heatsink_1','photo_hotend_warning_1'}:
            meta=dict(meta,link='aux_hotend')
        parts.append(dict(meta,vertices=vertices,faces=faces,normals=normals))
    from drive_geometry import belt_mesh
    for side in ('A','B'):
        v,f=belt_mesh(side);vx,_=belt_mesh(side,256,128);vy,_=belt_mesh(side,128,256)
        normals=np.zeros_like(v);tri=v[f];face_normals=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
        for corner in range(3):np.add.at(normals,f[:,corner],face_normals)
        normals/=np.maximum(np.linalg.norm(normals,axis=1)[:,None],1e-30)
        parts.append(dict(name='photo_drive_belt_'+side,label='CoreXY continuous belt '+side,
            link='base',source_group='Photo-derived CoreXY route; hidden offsets provisional',
            vertices=v/1000,faces=f,normals=normals,
            color='#15191b',opacity=1.,metallic=0.,roughness=.6,collide=True,inspection_group='gantry',
            deform=dict(reference=[128,128],dx=((vx-v)/128000).tolist(),dy=((vy-v)/128000).tolist())))
    return params,links,parts


def pose_transforms(links, pose):
    local={};world={}
    for name,c in links.items():
        t=np.eye(4);t[:3,3]=c['origin']
        if c.get('type'):
            q=float(pose.get(c['key'],0))*c.get('multiplier',1)*(.001 if c['type']=='prismatic' else np.pi/180)
            if not c['limit'][0]-1e-12<=q<=c['limit'][1]+1e-12:
                raise ValueError(f"{c['key']} outside {c['limit']}")
            if c['type']=='prismatic':t[:3,3]+=np.array(c['axis'])*q
            else:t=t@trimesh.transformations.rotation_matrix(q,c['axis'])
        local[name]=t
        world[name]=world[c['parent']]@t if c['parent'] else t
    return local,world


def collision_parts(parts):
    """Use the same surfaces in both engines, preserving holes and curved edges.

    Cosmetic lettering, fan vanes and AMS filament internals are not contact
    surfaces for robot access. No AABB replaces a physical part's outline.
    """
    collisions=[]
    for p in parts:
        if 'collide' in p:
            if p['collide']:collisions.append(dict(name=p['name'],link=p['link'],type='mesh',vertices=p['vertices'],faces=p['faces']))
            continue
        s=p['label'].lower()
        if any(x in s for x in ['marking','vane','turn','icon','tile','socket','status','fastener']):continue
        if p['source_group'].startswith(('Filament spool','Feeder channel')):continue
        collisions.append(dict(name=p['name'],link=p['link'],type='mesh',vertices=p['vertices'],faces=p['faces']))
    return collisions
