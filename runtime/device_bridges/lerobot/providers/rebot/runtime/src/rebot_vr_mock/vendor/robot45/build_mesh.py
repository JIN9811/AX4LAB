"""Convert user STEP into robot-base coordinates; offline only, millimetres -> metres."""
from pathlib import Path
import sys

import json
import numpy as np
import struct
from OCP.STEPControl import STEPControl_Reader
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.TopLoc import TopLoc_Location
from OCP.BRepAdaptor import BRepAdaptor_Surface

ROOT=Path(__file__).resolve().parent
r=STEPControl_Reader()
r.ReadFile(str(ROOT/'robot45_FINAL.stp')); r.TransferRoots(); shape=r.OneShape()
BRepMesh_IncrementalMesh(shape, .08, False, .16, True).Perform()
ex=TopExp_Explorer(shape,TopAbs_FACE); vertices=[]; faces=[]; holes=[]; offset=0
while ex.More():
    f=TopoDS.Face(ex.Current()); loc=TopLoc_Location()
    mesh=BRep_Tool.Triangulation_s(f,loc)
    if mesh:
        v=np.array([mesh.Node(i).Transformed(loc.Transformation()).Coord() for i in range(1,mesh.NbNodes()+1)])
        t=np.array([mesh.Triangle(i).Get() for i in range(1,mesh.NbTriangles()+1)])-1
        if f.Orientation()==TopAbs_REVERSED: t=t[:,[0,2,1]]
        vertices.append(v);faces.append(t+offset);offset+=len(v)
    surface=BRepAdaptor_Surface(f)
    if str(surface.GetType()).endswith('Cylinder'):
        c=surface.Cylinder()
        if abs(c.Radius()-4.5)<1e-6:
            holes.append(np.array(c.Location().Coord()))
    ex.Next()
v=np.concatenate(vertices); f=np.concatenate(faces)
# Four 9 mm mounting holes: +/-85 mm across, 90 mm along sloped face.
center=np.mean(holes,axis=0)
h=np.sqrt(.5)
R_cad_from_robot=np.array([[0,-1,0],[h,0,h],[-h,0,h]])
old=json.loads((ROOT/'cad.json').read_text())
assert len(holes)==4 and np.allclose(center,old['mount_origin_cad_mm'],atol=1e-7)
assert np.allclose(R_cad_from_robot,old['R_cad_from_robot'],atol=1e-10)
local=(v-center)@R_cad_from_robot/1000
out=ROOT
def save_stl(path, verts):
    with path.open('wb') as fp:
        fp.write(b'robot45 sandbox STEP tessellation'.ljust(80,b'\0'));fp.write(struct.pack('<I',len(f)))
        for face in f:
            a,b,c=verts[face];n=np.cross(b-a,c-a);length=np.linalg.norm(n)
            if length:n/=length
            fp.write(struct.pack('<12fH',*n,*a,*b,*c,0))
save_stl(out/'robot45_FINAL.stl',local)

meta={'source_units':'mm','cad_bounds_mm':[v.min(0).tolist(),v.max(0).tolist()],
      'mount_hole_centers_mm':[p.tolist() for p in holes], 'mount_origin_cad_mm':center.tolist(),
      'mount_hole_spacing_mm':[170,90], 'R_cad_from_robot':R_cad_from_robot.tolist(),
      'table_contact_plane_cad':'y=0 (largest outer planar face)',
      'mount_center_above_table_m':float(center[1]/1000),'triangles':len(f),
      'mesh_frame':'robot base_link at mounting-hole rectangle center',
      'fit_note':'CAD mounting hole placement inferred from STEP; bolt/structural compatibility not certified'}
import hashlib
meta.update({k:old[k] for k in ('source_file','source_url','updated') if k in old})
meta.update(source_sha256=hashlib.sha256((ROOT/'robot45_FINAL.stp').read_bytes()).hexdigest(),mesh_file='robot45_FINAL.stl',mesh_sha256=hashlib.sha256((ROOT/'robot45_FINAL.stl').read_bytes()).hexdigest(),linear_deflection_mm=.08,angular_deflection_rad=.16)
(ROOT/'cad.json').write_text(json.dumps(meta,indent=2)+'\n');print('robot45_FINAL mesh:',len(f),'triangles')
