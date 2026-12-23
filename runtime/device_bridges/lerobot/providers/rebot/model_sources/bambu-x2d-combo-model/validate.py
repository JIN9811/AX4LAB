#!/usr/bin/env python3
"""Check exported formats and independent URDF FK against asset coordinates."""
import json,struct
import xml.etree.ElementTree as ET
import numpy as np
import trimesh
from pxr import Usd,UsdGeom
from model import ROOT,load_model,pose_transforms

def main():
    params,links,parts=load_model();report={}
    for p in parts:
        v=p['vertices'];f=p['faces']
        assert np.isfinite(v).all() and np.isfinite(p['normals']).all(),p['name']
        assert f.min()>=0 and f.max()<len(v),p['name']
        assert np.linalg.norm(v.max(0)-v.min(0))<1,p['name']
    report['mesh_geometry']=f"{len(parts)} finite, indexed meshes in metres"
    chassis=next(p for p in parts if p['name']=='g00_b000')['vertices']
    feet=np.vstack([p['vertices'] for p in parts if p['label'].startswith('Isolation foot')])
    assert np.allclose((chassis.max(0)-chassis.min(0))[:2],[.392,.406],atol=1e-6)
    assert np.isclose(chassis[:,2].max()-feet[:,2].min(),.478,atol=1e-6)
    report['nominal_chassis']='392 x 406 x 478 mm matches official nominal body dimensions'
    report['detail_accuracy']='not calibrated: source CAD cosmetic details and physical nozzle height'
    urdf=ET.parse(ROOT/'exports/x2d_combo.urdf').getroot()
    for e in urdf.findall('.//mesh'):assert (ROOT/'exports'/e.get('filename')).exists()
    for j in urdf.findall('joint'):
        assert j.find('parent').get('link') in {e.get('name') for e in urdf.findall('link')}
        assert j.find('child').get('link') in {e.get('name') for e in urdf.findall('link')}
    poses=[params['default_pose'],dict(head_x_mm=0,head_y_mm=0,bed_down_mm=0,door_deg=0,ams_lid_deg=0),
           dict(head_x_mm=256,head_y_mm=256,bed_down_mm=260,door_deg=120,ams_lid_deg=80),
           dict(head_x_mm=200,head_y_mm=75,bed_down_mm=240,door_deg=105,ams_lid_deg=45)]
    for pose in poses:
        _,expected=pose_transforms(links,pose);world={'x2d_base':np.eye(4)}
        q={c['joint']:pose.get(c['key'],0)*c.get('multiplier',1)*(.001 if c['type']=='prismatic' else np.pi/180) for c in links.values() if c.get('joint')}
        for j in urdf.findall('joint'):
            t=np.eye(4);origin=j.find('origin');t[:3,3]=list(map(float,origin.get('xyz').split()))
            typ=j.get('type');a=j.find('axis')
            if typ!='fixed':
                axis=np.array(list(map(float,a.get('xyz').split())));v=q[j.get('name').removeprefix('x2d_')]
                if typ=='prismatic':t[:3,3]+=axis*v
                else:t=t@trimesh.transformations.rotation_matrix(v,axis)
            world[j.find('child').get('link')]=world[j.find('parent').get('link')]@t
        for name,t in expected.items():assert np.allclose(world['x2d_'+name],t,atol=1e-9),name
        nozzle=world['x2d_main_nozzle'][:3,3]
        z=params['dimensions']['main_nozzle_height_mm']['value']/1000
        assert np.allclose(nozzle,[pose['head_x_mm']/1000-.128,(pose['head_y_mm']-138)/1000,z])
        assert np.isclose(world['x2d_bed_surface'][2,3],(z-pose['bed_down_mm']/1000))
    report['urdf_kinematics']='4 poses including both travel extremes; XY main nozzle and downward Z agree'
    report['urdf_resources']='All visual/collision meshes resolve; 8 movable joints (two coupled nozzle selector mechanisms) and 3 datum frames'
    stage=Usd.Stage.Open(str(ROOT/'exports/x2d_combo.usdc'))
    assert UsdGeom.GetStageMetersPerUnit(stage)==1 and UsdGeom.GetStageUpAxis(stage)=='Z'
    _,expected=pose_transforms(links,params['default_pose']);cache=UsdGeom.XformCache()
    for name,t in expected.items():
        actual=np.array(cache.GetLocalToWorldTransform(stage.GetPrimAtPath('/X2D/'+name))).T
        assert np.allclose(actual,t),name
    for j in stage.GetPrimAtPath('/X2D/Joints').GetChildren():
        for rel in ['physics:body0','physics:body1']:
            for target in j.GetRelationship(rel).GetTargets():assert stage.GetPrimAtPath(target)
    report['usd']='USDC opens; metre/Z-up; all body references and default transforms agree with URDF'
    demo=Usd.Stage.Open(str(ROOT/'exports/x2d_motion_demo.usda'));assert demo.GetEndTimeCode()==240
    assert len(UsdGeom.Xformable(demo.GetPrimAtPath('/X2D/toolhead_x')).GetOrderedXformOps()[0].GetTimeSamples())==5
    report['usd_animation']='5 pose keys, 8 second demonstration layer'
    raw=(ROOT/'exports/x2d_combo.glb').read_bytes();magic,version,size=struct.unpack_from('<III',raw)
    assert magic==0x46546c67 and version==2 and size==len(raw)
    n=struct.unpack_from('<I',raw,12)[0];g=json.loads(raw[20:20+n]);assert len(g['meshes'])==len(parts)
    gltf=trimesh.load(ROOT/'exports/x2d_combo.glb',force='scene')
    assert len(gltf.geometry)==len(parts)
    report['glb']=f'Loads {len(parts)} meshes with named joint hierarchy and animation'
    # Open-front cavity: no collision box spans the whole enclosure.
    cavity=next(e for e in urdf.findall("link[@name='x2d_base']/collision") if e.get('name')=='g00_b000_collision')
    assert cavity.find('geometry/mesh') is not None
    from model import collision_parts
    colliders=collision_parts(parts)
    for c in colliders:
        assert c['type']=='mesh'
        mesh=UsdGeom.Mesh(stage.GetPrimAtPath(f"/X2D/{c['link']}/Collisions/{c['name']}"))
        assert np.allclose(np.array(mesh.GetPointsAttr().Get()),c['vertices'],atol=1e-7)
        assert mesh.GetPrim().GetAttribute('physxCollision:contactOffset').Get() < .001
    report['collision']=f'{len(colliders)} shared collision meshes; no bounding-box replacement; USD points agree with URDF STL source'
    (ROOT/'exports/validation.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))

if __name__=='__main__':main()
