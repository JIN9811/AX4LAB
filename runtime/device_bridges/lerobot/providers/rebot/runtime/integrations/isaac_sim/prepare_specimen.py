"""Build a compact metric visual from the user's exact 50 mm STL (Isaac python.sh)."""
import argparse, hashlib, json
from pathlib import Path
import numpy as np
import trimesh
p=argparse.ArgumentParser();p.add_argument("source",type=Path);p.add_argument("--out",type=Path,default=Path(__file__).parent/"assets")
a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True)
m=trimesh.load(a.source,force="mesh");original=len(m.faces)
if not np.allclose(m.extents,[50,50,50],atol=.01):raise ValueError("Expected the 50 mm STL, not an arbitrary scaled model")
m.apply_scale(.001);m.apply_translation(-m.bounds.mean(axis=0))
collision=m.simplify_quadric_decimation(face_count=30000)
collision.vertices=np.clip(collision.vertices,-.025,.025)
np.savez_compressed(a.out/"gyroid_50mm.npz",vertices=m.vertices.astype(np.float32),faces=m.faces.astype(np.int32),collision_vertices=collision.vertices.astype(np.float32),collision_faces=collision.faces.astype(np.int32))
metadata={"source":a.source.name,"sha256":hashlib.sha256(a.source.read_bytes()).hexdigest(),"source_units":"mm","scale_to_m":.001,"extents_m":m.extents.tolist(),"source_faces":original,"visual_faces":len(m.faces),"collision_input_faces":len(collision.faces),"collision":"PhysX convex decomposition; holes approximated","mass_kg":.03,"mass_source":"simulation assumption"}
(a.out/"gyroid_50mm.json").write_text(json.dumps(metadata,indent=2));print(json.dumps(metadata))
