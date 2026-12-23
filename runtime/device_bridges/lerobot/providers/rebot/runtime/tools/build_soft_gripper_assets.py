#!/usr/bin/env python3
"""Re-tessellate bundled official STEP sources using recorded rigid registrations.

Offline build dependency: cadquery-ocp (OCP). Runtime does not need CAD packages.
"""
from pathlib import Path
import hashlib,json,struct
import numpy as np
from OCP.STEPControl import STEPControl_Reader
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_FACE,TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.TopLoc import TopLoc_Location

ROOT=Path(__file__).resolve().parents[1]/'src/rebot_vr_mock/vendor/SoftGripper'


def tessellate(path):
    reader=STEPControl_Reader();reader.ReadFile(str(path));reader.TransferRoots();shape=reader.OneShape()
    BRepMesh_IncrementalMesh(shape,.08,False,.16,True).Perform()
    explorer=TopExp_Explorer(shape,TopAbs_FACE);vertices=[];triangles=[];offset=0
    face_cast=getattr(TopoDS,'Face',None) or TopoDS.Face_s
    while explorer.More():
        face=face_cast(explorer.Current());loc=TopLoc_Location();mesh=BRep_Tool.Triangulation_s(face,loc)
        if mesh:
            v=np.array([mesh.Node(i).Transformed(loc.Transformation()).Coord()for i in range(1,mesh.NbNodes()+1)])
            t=np.array([mesh.Triangle(i).Get()for i in range(1,mesh.NbTriangles()+1)])-1
            if face.Orientation()==TopAbs_REVERSED:t=t[:,[0,2,1]]
            vertices.append(v);triangles.append(t+offset);offset+=len(v)
        explorer.Next()
    return np.concatenate(vertices),np.concatenate(triangles)


def main():
    metadata=json.loads((ROOT/'import.json').read_text());tf=metadata['transforms_mm'];arrays={}
    for part in ('Mount','Finger'):
        source=ROOT/'source'/f'Soft_Gripper_{part}.step'
        assert hashlib.sha256(source.read_bytes()).hexdigest()==metadata['sha256'][source.name]
        v,t=tessellate(source)
        for key in (['finger_to_mount','mount_to_left_link'] if part=='Finger' else ['mount_to_left_link']):
            v=v@np.array(tf[key]['rotation']).T+np.array(tf[key]['translation'])
        v/=1000
        for jaw in ('left','right'):
            name=part.lower()+'_'+jaw;points=v if jaw=='left' else v@np.diag([-1,-1,1])
            triangles=points[t];normals=np.cross(triangles[:,1]-triangles[:,0],triangles[:,2]-triangles[:,0])
            normals/=np.maximum(np.linalg.norm(normals,axis=1)[:,None],1e-30)
            with (ROOT/metadata['parts'][name]['file']).open('wb') as stream:
                stream.write(b'Seeed official soft gripper; transformed to RS finger link; meters'.ljust(80,b' '))
                stream.write(struct.pack('<I',len(t)))
                for normal,triangle in zip(normals,triangles):stream.write(struct.pack('<12fH',*normal,*triangle.ravel(),0))
            arrays[name+'_vertices']=points;arrays[name+'_triangles']=t
            metadata['parts'][name]['bounds_m']=[points.min(0).tolist(),points.max(0).tolist()]
            metadata['parts'][name]['triangles']=len(t)
    np.savez_compressed(ROOT/'collision.npz',**arrays)
    (ROOT/'import.json').write_text(json.dumps(metadata,indent=2)+'\n')


if __name__=='__main__':main()
