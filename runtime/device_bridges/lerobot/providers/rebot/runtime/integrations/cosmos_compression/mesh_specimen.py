"""Tetrahedralize the existing 50 mm specimen, without replacing its topology."""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--source', type=Path, default=Path(__file__).parents[1] / 'isaac_sim/assets/gyroid_50mm.npz')
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--vendor', type=Path)
    p.add_argument('--edge-mm', type=float, default=1.5)
    p.add_argument('--envelope', type=float, default=0.0005)
    p.add_argument('--iterations', type=int, default=20)
    p.add_argument('--surface', choices=['full', 'collision'], default='full')
    args = p.parse_args()
    if args.vendor:
        sys.path.append(str(args.vendor.resolve()))
    import pytetwild
    import trimesh
    import newton

    args.output.mkdir(parents=True, exist_ok=True)
    src = np.load(args.source)
    prefix = '' if args.surface == 'full' else 'collision_'
    m = trimesh.Trimesh(src[prefix+'vertices'], src[prefix+'faces'], process=True)
    m.update_faces(m.nondegenerate_faces())
    m.update_faces(m.unique_faces())
    m.remove_unreferenced_vertices()
    # fTetWild tolerates the source's non-manifold seams. Do not convexify/fill pores.
    start = time.monotonic()
    print(f'Meshing {len(m.faces)} triangles', flush=True)
    v, t = pytetwild.tetrahedralize(
        m.vertices, np.asarray(m.faces, np.int32), edge_length_abs=args.edge_mm/1000,
        epsilon=args.envelope, num_opt_iter=args.iterations, num_threads=8,
        optimize=True, simplify=True, quiet=False, loglevel=3,
    )
    t = np.asarray(t, np.int32)
    determinants = np.linalg.det(np.stack([v[t[:, i]]-v[t[:, 0]] for i in [1,2,3]], axis=-1))
    flip = determinants < 0
    t[flip, 1], t[flip, 2] = t[flip, 2].copy(), t[flip, 1].copy()
    assert np.min(np.abs(determinants)) > 0
    # Boundary extraction independent of optional Newton TetMesh API revisions.
    all_faces = t[:, [[0,2,1],[0,1,3],[0,3,2],[1,2,3]]].reshape(-1,3)
    _, first, counts = np.unique(np.sort(all_faces, axis=1), axis=0, return_index=True, return_counts=True)
    faces = all_faces[first[counts == 1]]
    volume = float(np.abs(determinants).sum()/6)
    metadata = dict(source=str(args.source.resolve()), source_sha256=hashlib.sha256(args.source.read_bytes()).hexdigest(),
        source_surface=args.surface, source_volume_m3=float(m.volume), source_watertight=bool(m.is_watertight),
        algorithm='fTetWild', pytetwild_version=pytetwild.__version__, edge_mm=args.edge_mm,
        envelope_relative_bbox_diagonal=args.envelope, nodes=len(v), tetrahedra=len(t), surface_triangles=len(faces),
        bounds_m=[v.min(axis=0).tolist(),v.max(axis=0).tolist()], volume_m3=volume,
        volume_change_fraction=volume/m.volume-1, wall_seconds=time.monotonic()-start,
        note='First reproduction mesh; mesh-convergence study has not been performed.')
    np.savez_compressed(args.output/'tetmesh.npz', vertices=v, tets=t, faces=faces)
    (args.output/'mesh.json').write_text(json.dumps(metadata, indent=2))
    print(json.dumps(metadata, indent=2), flush=True)


if __name__ == '__main__':
    main()
