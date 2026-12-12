#!/usr/bin/env python3
"""Rebuild USD, GLB, URDF and viewer data. Does not access hardware."""
import json
import math
import struct
import xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np
import trimesh
from pxr import Gf,Sdf,Usd,UsdGeom,UsdShade,UsdPhysics,UsdLux
from model import ROOT,load_model,pose_transforms,collision_parts

OUT=ROOT/'exports'
ATTRIBUTION='AX4LAB reconstruction: retained Walid Mafuj X2D Combo visual CAD, Bambu Studio plate mesh and photo-reconstructed X2D service parts. See SOURCES.md and photo_dimensions.json. Not manufacturer engineering CAD; unmeasured photo dimensions remain approximate.'


def rgb(c):return [int(c[i:i+2],16)/255 for i in (1,3,5)]
def linear_rgb(c):return [v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in rgb(c)]
def values(a):return ' '.join(f'{x:.10g}' for x in a)
def js_part(p):
    return {k:(np.round(v,8).tolist() if isinstance(v,np.ndarray) and v.dtype.kind=='f' else v.tolist() if isinstance(v,np.ndarray) else v) for k,v in p.items()}
def matrix_gf(t):return Gf.Matrix4d(*t.T.ravel().tolist())


def urdf(params,links,parts,colliders):
    root=ET.Element('robot',name='bambu_x2d_combo')
    root.append(ET.Comment(ATTRIBUTION))
    root.append(ET.Comment('Kinematic asset. Limits are preview travel; effort/velocity below are placeholders, NOT actuator ratings.'))
    elements={}
    for name,c in links.items():
        elements[name]=ET.SubElement(root,'link',name='x2d_'+name)
        if c['parent']:
            j=ET.SubElement(root,'joint',name='x2d_'+c['joint'],type=c['type'])
            ET.SubElement(j,'parent',link='x2d_'+c['parent']);ET.SubElement(j,'child',link='x2d_'+name)
            ET.SubElement(j,'origin',xyz=values(c['origin']),rpy='0 0 0')
            ET.SubElement(j,'axis',xyz=values(c['axis']))
            if c.get('mimic'):ET.SubElement(j,'mimic',joint='x2d_'+c['mimic'],multiplier=str(c['multiplier']),offset='0')
            ET.SubElement(j,'limit',lower=str(c['limit'][0]),upper=str(c['limit'][1]),effort='0',velocity='1')
    for p in parts:
        m=trimesh.Trimesh(vertices=p['vertices'],faces=p['faces'],process=False)
        (OUT/'meshes'/f"{p['name']}.stl").write_bytes(m.export(file_type='stl'))
        v=ET.SubElement(elements[p['link']],'visual',name=p['name'])
        ET.SubElement(ET.SubElement(v,'geometry'),'mesh',filename=f"meshes/{p['name']}.stl")
        mat=ET.SubElement(v,'material',name=p['name']+'_material')
        ET.SubElement(mat,'color',rgba=values(rgb(p['color'])+[p['opacity']]))
    for c in colliders:
        e=ET.SubElement(elements[c['link']],'collision',name=c['name']+'_collision');g=ET.SubElement(e,'geometry')
        if c['type']=='mesh':ET.SubElement(g,'mesh',filename=f"meshes/{c['name']}.stl")
        else:
            ET.SubElement(e,'origin',xyz=values(c['center']),rpy='0 0 0')
            ET.SubElement(g,'box',size=values(c['size']))
    aux=params['dimensions']['aux_nozzle_offset_x_mm']['value']/1000
    for name,parent,origin in [('main_nozzle','toolhead_x',[0,0,0]),('bed_surface','bed_z',[0,0,0]),('aux_nozzle_visual','aux_hotend',[aux,0,0])]:
        ET.SubElement(root,'link',name='x2d_'+name)
        j=ET.SubElement(root,'joint',name='x2d_'+name+'_fixed',type='fixed')
        ET.SubElement(j,'parent',link='x2d_'+parent);ET.SubElement(j,'child',link='x2d_'+name)
        ET.SubElement(j,'origin',xyz=values(origin),rpy='0 0 0')
    ET.indent(root,'  ')
    (OUT/'x2d_combo.urdf').write_bytes(ET.tostring(root,encoding='utf-8',xml_declaration=True))
    # A standalone URDF cannot toggle geometry at runtime. Keep the two fixed
    # base hinges while exporting an explicit door-removed variant as well.
    doorless=ET.fromstring(ET.tostring(root))
    door_link=doorless.find("link[@name='x2d_door']")
    for item in list(door_link):
        if item.tag in ('visual','collision'):door_link.remove(item)
    ET.indent(doorless,'  ')
    (OUT/'x2d_combo_door_removed.urdf').write_bytes(ET.tostring(doorless,encoding='utf-8',xml_declaration=True))
    state={c['joint']:params['default_pose'][c['key']]*c.get('multiplier',1)*(.001 if c['type']=='prismatic' else math.pi/180) for c in links.values() if c.get('joint')}
    (OUT/'joint_state_default.json').write_text(json.dumps({'names':['x2d_'+k for k in state],'positions':list(state.values()),'units':'metres/radians'},indent=2))


def usd(params,links,parts,colliders):
    stage=Usd.Stage.CreateNew(str(OUT/'x2d_combo.usda'))
    UsdGeom.SetStageMetersPerUnit(stage,1);UsdGeom.SetStageUpAxis(stage,'Z')
    root=UsdGeom.Xform.Define(stage,'/X2D');stage.SetDefaultPrim(root.GetPrim())
    root.GetPrim().SetCustomData({'attribution':ATTRIBUTION,'hardwareConnected':False,
        'modelStatus':params['status'],'kinematicOnly':True,'datumNote':'Evidence-derived dimensional chain; physical calibration pending.'})
    _,world=pose_transforms(links,params['default_pose'])
    # Flat rigid bodies avoid nested RigidBody APIs; joint relationships retain tree.
    transforms={}
    for name in links:
        x=UsdGeom.Xform.Define(stage,'/X2D/'+name)
        transforms[name]=x.AddTransformOp();transforms[name].Set(matrix_gf(world[name]))
        # The enclosure is static. Moving equipment is kinematic, so no
        # fictitious inertia/actuator constants are needed for robot contact.
        if name!='base':
            body=UsdPhysics.RigidBodyAPI.Apply(x.GetPrim());body.CreateKinematicEnabledAttr(True)
        x.GetPrim().SetCustomData({'jointParent':links[name]['parent'] or '', 'linkLocalGeometry':True})
    for name,c in links.items():
        if not c['parent']:continue
        jt=UsdPhysics.PrismaticJoint if c['type']=='prismatic' else UsdPhysics.RevoluteJoint
        j=jt.Define(stage,'/X2D/Joints/'+c['joint'])
        j.CreateBody0Rel().SetTargets(['/X2D/'+c['parent']]);j.CreateBody1Rel().SetTargets(['/X2D/'+name])
        axis=int(np.argmax(np.abs(c['axis'])));j.CreateAxisAttr('XYZ'[axis])
        j.CreateLocalPos0Attr(Gf.Vec3f(*c['origin']));j.CreateLocalPos1Attr(Gf.Vec3f(0,0,0))
        if c['axis'][axis]<0:
            q=Gf.Quatf(0,Gf.Vec3f(0,1,0) if axis==0 else Gf.Vec3f(1,0,0))
            j.CreateLocalRot0Attr(q);j.CreateLocalRot1Attr(q)
        limit=np.array(c['limit'])*(180/np.pi if c['type']=='revolute' else 1)
        j.CreateLowerLimitAttr(float(limit[0]));j.CreateUpperLimitAttr(float(limit[1]))
        # Both moving bodies are positioned by the equipment state adapter;
        # a physics constraint between kinematic bodies must not be enabled.
        j.CreateJointEnabledAttr(False)
        j.GetPrim().SetCustomData({'poseKey':c['key'],'limitsStatus':'preview_not_firmware','drivesConfigured':False})
    materials={}
    for p in parts:
        path=f"/X2D/{p['link']}/Visuals/{p['name']}"
        mesh=UsdGeom.Mesh.Define(stage,path);mesh.CreatePointsAttr(p['vertices'].tolist())
        mesh.CreateFaceVertexCountsAttr([3]*len(p['faces']));mesh.CreateFaceVertexIndicesAttr(p['faces'].ravel().tolist())
        mesh.CreateNormalsAttr(p['normals'].tolist());mesh.SetNormalsInterpolation('vertex')
        mesh.CreateSubdivisionSchemeAttr('none');mesh.CreateDoubleSidedAttr(True)
        mesh.CreateExtentAttr([Gf.Vec3f(*p['vertices'].min(0)),Gf.Vec3f(*p['vertices'].max(0))])
        mesh.GetPrim().SetCustomData({'sourcePartLabel':p['label'],'sourceComponent':p['source_group']})
        key=(p['color'],p['opacity'],p['metallic'],p['roughness'],p.get('emission_color'),p.get('emission_strength',0))
        if key not in materials:
            mat=UsdShade.Material.Define(stage,f'/X2D/Materials/m{len(materials)}')
            shader=UsdShade.Shader.Define(stage,str(mat.GetPath())+'/Surface');shader.CreateIdAttr('UsdPreviewSurface')
            shader.CreateInput('diffuseColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*linear_rgb(p['color'])))
            for a in ['opacity','metallic','roughness']:shader.CreateInput(a,Sdf.ValueTypeNames.Float).Set(p[a])
            if p.get('emission_strength'):
                shader.CreateInput('emissiveColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*[c*p['emission_strength'] for c in linear_rgb(p['emission_color'])]))
            if p.get('transmission'):
                shader.CreateInput('ior',Sdf.ValueTypeNames.Float).Set(p['ior'])
                mat.GetPrim().SetCustomData({'glassTransmission':p['transmission'],'renderFallback':'UsdPreviewSurface opacity; not calibrated optical glass'})
            mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(),'surface');materials[key]=mat
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(materials[key])
    # Renderer-specific intensity is deliberately tagged as uncalibrated.
    lighting=json.loads((ROOT/'interior_dimensions.json').read_text())['lighting']
    for i,spec in enumerate(lighting['emitters']):
        lamp=UsdLux.RectLight.Define(stage,'/X2D/base/ChamberLight'+('' if i==0 else str(i+1)))
        lamp.CreateWidthAttr(spec['width_m']);lamp.CreateHeightAttr(spec['height_m'])
        lamp.CreateIntensityAttr(lighting['usd_intensity']);lamp.CreateNormalizeAttr(False)
        lamp.CreateColorAttr(Gf.Vec3f(1,.94,.84))
        lamp.AddTranslateOp().Set(Gf.Vec3d(*spec['position_m']))
        lamp.AddRotateXYZOp().Set(Gf.Vec3f(*spec['rotation_xyz_deg']))
        lamp.GetPrim().SetCustomData({'calibrated':False,'purpose':'camera-visible chamber illumination; tune to real exposure'})
    for c in colliders:
        path=f"/X2D/{c['link']}/Collisions/{c['name']}"
        if c['type']=='box':
            proxy=UsdGeom.Cube.Define(stage,path);proxy.CreateSizeAttr(1)
            proxy.AddTranslateOp().Set(Gf.Vec3d(*c['center']));proxy.AddScaleOp().Set(Gf.Vec3f(*c['size']))
        else:
            proxy=UsdGeom.Mesh.Define(stage,path);proxy.CreatePointsAttr(c['vertices'].tolist())
            proxy.CreateFaceVertexCountsAttr([3]*len(c['faces']));proxy.CreateFaceVertexIndicesAttr(c['faces'].ravel().tolist());proxy.CreateSubdivisionSchemeAttr('none')
            UsdPhysics.MeshCollisionAPI.Apply(proxy.GetPrim()).CreateApproximationAttr('none')
        proxy.CreatePurposeAttr('guide');proxy.CreateVisibilityAttr('invisible')
        UsdPhysics.CollisionAPI.Apply(proxy.GetPrim())
        # Author the NVIDIA schema without requiring Isaac's binary package
        # in the offline build environment. Isaac resolves it on stage load.
        proxy.GetPrim().AddAppliedSchema('PhysxCollisionAPI')
        proxy.GetPrim().CreateAttribute('physxCollision:contactOffset',Sdf.ValueTypeNames.Float).Set(params['collision']['contact_offset_m'])
        proxy.GetPrim().CreateAttribute('physxCollision:restOffset',Sdf.ValueTypeNames.Float).Set(params['collision']['rest_offset_m'])
    aux=params['dimensions']['aux_nozzle_offset_x_mm']['value']/1000
    for name,parent,origin in [('main_nozzle','toolhead_x',[0,0,0]),('bed_surface','bed_z',[0,0,0]),('aux_nozzle_visual','aux_hotend',[aux,0,0])]:
        UsdGeom.Xform.Define(stage,f'/X2D/{parent}/{name}').AddTranslateOp().Set(Gf.Vec3d(*origin))
    stage.GetRootLayer().Save();stage.GetRootLayer().Export(str(OUT/'x2d_combo.usdc'))
    # Separate animated layer; static engineering reference does not start moving.
    demo=Usd.Stage.CreateNew(str(OUT/'x2d_motion_demo.usda'))
    demo.GetRootLayer().subLayerPaths=['x2d_combo.usdc']
    demo.SetStartTimeCode(0);demo.SetEndTimeCode(240);demo.SetTimeCodesPerSecond(30)
    for frame,pose in demo_poses(params):
        _,world=pose_transforms(links,pose)
        for name in links:
            UsdGeom.Xformable(demo.GetPrimAtPath('/X2D/'+name)).GetOrderedXformOps()[0].Set(matrix_gf(world[name]),frame)
        for p in parts:
            if not p.get('deform'):continue
            v=p['vertices']+np.array(p['deform']['dx'])*(pose['head_x_mm']-128)+np.array(p['deform']['dy'])*(pose['head_y_mm']-128)
            for folder in ('Visuals','Collisions'):
                mesh=UsdGeom.Mesh(demo.GetPrimAtPath(f"/X2D/{p['link']}/{folder}/{p['name']}"))
                mesh.GetPointsAttr().Set(v.tolist(),frame)
                mesh.GetExtentAttr().Set([Gf.Vec3f(*v.min(0)),Gf.Vec3f(*v.max(0))],frame)
    demo.GetRootLayer().Save()


def demo_poses(params):
    d=params['default_pose']
    return [(0,d),(60,d|dict(door_deg=100,ams_lid_deg=45)),
            (120,d|dict(head_x_mm=35,head_y_mm=210,bed_down_mm=240,door_deg=100,ams_lid_deg=45,nozzle_select_mm=20.5)),
            (180,d|dict(head_x_mm=220,head_y_mm=50,bed_down_mm=70,door_deg=100,ams_lid_deg=45)),(240,d)]


def glb(params,links,parts):
    data=bytearray();views=[];accessors=[];nodes=[];meshes=[];materials=[]
    def accessor(a,kind,component=5126,target=None):
        a=np.asarray(a,dtype='<f4' if component==5126 else '<u4');data.extend(b'\0'*((-len(data))%4))
        view=dict(buffer=0,byteOffset=len(data),byteLength=a.nbytes)
        if target:view['target']=target
        views.append(view);data.extend(a.tobytes())
        flat=a.reshape(len(a),-1)
        accessors.append(dict(bufferView=len(views)-1,componentType=component,count=len(a),type=kind,min=flat.min(0).tolist(),max=flat.max(0).tolist()))
        return len(accessors)-1
    def trq(t):
        q=trimesh.transformations.quaternion_from_matrix(t)
        return dict(translation=t[:3,3].tolist(),rotation=[*q[1:].tolist(),float(q[0])])
    nodes.append(dict(name='X2D_Z_up_to_glTF_Y_up',rotation=[-math.sqrt(.5),0,0,math.sqrt(.5)],children=[]))
    local,_=pose_transforms(links,params['default_pose']);ids={}
    for name,c in links.items():
        ids[name]=len(nodes);nodes.append(dict(name=name,children=[],**trq(local[name])))
        nodes[ids[c['parent']] if c['parent'] else 0]['children'].append(ids[name])
    for p in parts:
        attr=dict(POSITION=accessor(p['vertices'],'VEC3',target=34962),NORMAL=accessor(p['normals'],'VEC3',target=34962))
        mat=dict(name=p['name'],doubleSided=True,alphaMode='BLEND' if p['opacity']<1 else 'OPAQUE',pbrMetallicRoughness=dict(baseColorFactor=linear_rgb(p['color'])+[p['opacity']],metallicFactor=p['metallic'],roughnessFactor=p['roughness']))
        if p.get('transmission'):
            mat['alphaMode']='OPAQUE'
            mat['pbrMetallicRoughness']['baseColorFactor']=linear_rgb(p['glass_color'])+[1.]
            mat['extensions']={'KHR_materials_transmission':{'transmissionFactor':p['transmission']},'KHR_materials_ior':{'ior':p['ior']},'KHR_materials_volume':{'thicknessFactor':p['thickness_m']}}
        if p.get('emission_strength'):
            mat['emissiveFactor']=linear_rgb(p['emission_color'])
            mat.setdefault('extensions',{})['KHR_materials_emissive_strength']={'emissiveStrength':p['emission_strength']}
        materials.append(mat)
        meshes.append(dict(name=p['label'],primitives=[dict(attributes=attr,indices=accessor(p['faces'].ravel(),'SCALAR',5125,34963),material=len(materials)-1)]))
        if p.get('deform'):
            meshes[-1]['primitives'][0]['targets']=[{'POSITION':accessor(p['deform'][key],'VEC3',target=34962)} for key in ('dx','dy')]
            meshes[-1]['weights']=[0.,0.]
        nodes[ids[p['link']]]['children'].append(len(nodes));nodes.append(dict(name=p['name'],mesh=len(meshes)-1))
    poses=demo_poses(params);times=accessor([t/30 for t,_ in poses],'SCALAR');samplers=[];channels=[]
    seq=[pose_transforms(links,p)[0] for _,p in poses]
    for name in links:
        if name=='base':continue
        for path,kind in [('translation','VEC3'),('rotation','VEC4')]:
            a=accessor([trq(s[name])[path] for s in seq],kind)
            samplers.append(dict(input=times,output=a,interpolation='LINEAR'))
            channels.append(dict(sampler=len(samplers)-1,target=dict(node=ids[name],path=path)))
    for nodeid,node in enumerate(nodes):
        part=next((p for p in parts if p['name']==node.get('name') and p.get('deform')),None)
        if part:
            weights=accessor([q for _,pose in poses for q in (pose['head_x_mm']-128,pose['head_y_mm']-128)],'SCALAR')
            samplers.append(dict(input=times,output=weights,interpolation='LINEAR'))
            channels.append(dict(sampler=len(samplers)-1,target=dict(node=nodeid,path='weights')))
    doc=dict(asset=dict(version='2.0',generator='AX4LAB X2D articulated asset',copyright=ATTRIBUTION),
        scene=0,scenes=[dict(nodes=[0])],nodes=nodes,meshes=meshes,materials=materials,
        buffers=[dict(byteLength=len(data))],bufferViews=views,accessors=accessors,
        animations=[dict(name='Head XY, bed Z, door and AMS lid preview',samplers=samplers,channels=channels)])
    doc['extensionsUsed']=['KHR_materials_transmission','KHR_materials_ior','KHR_materials_volume','KHR_materials_emissive_strength']
    raw=json.dumps(doc,separators=(',',':')).encode();raw+=b' '*((-len(raw))%4);data+=b'\0'*((-len(data))%4)
    with (OUT/'x2d_combo.glb').open('wb') as f:
        f.write(struct.pack('<III',0x46546c67,2,28+len(raw)+len(data)))
        f.write(struct.pack('<II',len(raw),0x4e4f534a));f.write(raw)
        f.write(struct.pack('<II',len(data),0x004e4942));f.write(data)


def main():
    (OUT/'meshes').mkdir(parents=True,exist_ok=True)
    params,links,parts=load_model();colliders=collision_parts(parts)
    urdf(params,links,parts,colliders);usd(params,links,parts,colliders);glb(params,links,parts)
    scene=dict(parameters=params,links=links,parts=[js_part(p) for p in parts],collisions=[js_part(c) for c in colliders])
    temporary=ROOT/'scene.json.tmp'
    temporary.write_text(json.dumps(scene,separators=(',',':')))
    temporary.replace(ROOT/'scene.json')
    # A small common kinematic description lets runtime adapters avoid loading
    # all visual geometry merely to update head, bed or door coordinates.
    manifest=dict(parameters=params,links=links,
        deforming_parts=[dict(name=p['name'],link=p['link'],vertices=p['vertices'].tolist(),**p['deform']) for p in parts if p.get('deform')],
        colliders=[dict(name=c['name'],link=c['link'],mesh=f"meshes/{c['name']}.stl") for c in colliders])
    (OUT/'asset_manifest.json').write_text(json.dumps(manifest,indent=2))
    _,world=pose_transforms(links,params['default_pose'])
    allv=np.vstack([trimesh.transform_points(p['vertices'],world[p['link']]) for p in parts])
    report=dict(parts=len(parts),triangles=sum(len(p['faces']) for p in parts),colliders=len(colliders),
                full_default_envelope_mm=(1000*np.array([allv.min(0),allv.max(0)])).tolist(),
                source_CAD_details_unverified=True,main_nozzle_height_measured=False)
    (OUT/'build_report.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
    from publish_web_revision import publish
    publish()


if __name__=='__main__':main()
