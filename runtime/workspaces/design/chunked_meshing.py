"""Bounded, globally sampled slabs; no artificial caps at internal seams."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

import math
import time
import numpy as np
from .meshing import MAX_GRID_POINTS

MAX_TOTAL_POINTS = 192_000_000
MAX_FACES = 4_000_000
MAX_EVALUATED_POINTS = 384_000_000
MAX_SECONDS = 240


def validate_chunked_shape(shape):
    if (not isinstance(shape, (list,tuple)) or len(shape) != 3
            or any(type(n) is not int or n < 2 for n in shape)):
        raise ValueError('Sampling grid requires three integer axis counts >= 2')
    if math.prod(n+2 for n in shape) > MAX_TOTAL_POINTS:
        raise ValueError('Spatial grid exceeds unique-lattice resource budget; increase minimum thickness or reduce dimensions')
    if (shape[0]+2)*(shape[1]+2)*(4 if shape[2] == 2 else 3) > MAX_GRID_POINTS:
        raise ValueError('Spatial XY section exceeds slab memory budget; increase minimum thickness or reduce diameter')
    return tuple(shape)


def _grid(request, shape, start, stop):
    size = np.asarray(request['specimen_size_mm'], dtype=float)
    spacing = size/(np.asarray(shape)-1)
    axes = [np.linspace(-s/2,s/2,n) for s,n in zip(size,shape)]
    axes[2] = axes[2][start:stop]
    xx,yy,zz = np.meshgrid(*axes,indexing='ij')
    if request['orientation_deg'][:2] != [0,0]:
        raise ValueError('Annular slab meshing supports only Z orientation')
    angle = np.deg2rad(request['orientation_deg'][2])
    return dict(x=xx*np.cos(angle)+yy*np.sin(angle), y=-xx*np.sin(angle)+yy*np.cos(angle),
                z=zz, world_x=xx, world_y=yy, world_z=zz, shape=xx.shape, units='mm',
                spacing_mm=spacing.tolist(),
                bounds_mm=[[-size[0]/2,-size[1]/2,float(axes[2][0])],
                           [size[0]/2,size[1]/2,float(axes[2][-1])]])


def _clean(vertices, faces):
    import trimesh
    mesh = trimesh.Trimesh(vertices=vertices.astype(np.float32),faces=faces,process=True)
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.update_faces(mesh.unique_faces())
    mesh.remove_unreferenced_vertices()
    return mesh


def mesh_chunked(request, shape, provider, stl_path, *, slab_planes=None):
    from skimage.measure import marching_cubes
    shape = validate_chunked_shape(shape)
    size = np.asarray(request['specimen_size_mm'], dtype=float)
    bounds = np.array([-size/2,size/2])
    spacing = size/(np.asarray(shape)-1)
    max_planes = MAX_GRID_POINTS//((shape[0]+2)*(shape[1]+2))-1
    planes = min(shape[2],max_planes,slab_planes if slab_planes is not None else max_planes)
    if planes == shape[2] and (shape[0]+2)*(shape[1]+2)*(planes+2) > MAX_GRID_POINTS:
        planes -= 1
    if planes < 2:
        raise ValueError('Slab requires at least two sample planes')
    started = time.monotonic()
    processed = 0

    def extract(offset):
        nonlocal processed
        vertices, faces, vertex_count, face_count = [], [], 0, 0
        solid, samples, chunks, peak = 0, 0, 0, 0
        metadata = None
        for start in range(0,shape[2]-1,planes-1):
            if time.monotonic()-started > MAX_SECONDS:
                raise ValueError('Spatial meshing exceeds time budget')
            stop = min(start+planes,shape[2])
            processed += (shape[0]+2)*(shape[1]+2)*(stop-start+int(start == 0)+int(stop == shape[2]))
            if processed > MAX_EVALUATED_POINTS:
                raise ValueError('Spatial grid exceeds evaluated-work resource budget including slab overlap/retry')
            grid = _grid(request,shape,start,stop)
            result = provider(grid,request)
            field = np.asarray(result['field'],dtype=np.float32)
            if (field.shape != grid['shape'] or not np.isfinite(field).all()
                    or result.get('units') not in ('mm','dimensionless')
                    or not result.get('method')
                    or not np.array_equal(result.get('bounds_mm'),grid['bounds_mm'])):
                raise ValueError('Invalid spatial provider field')
            current = {k:v for k,v in result.items() if k not in ('field','bounds_mm')}
            if metadata is not None and current != metadata:
                raise ValueError('Provider calibration/metadata changed between slabs')
            metadata = current
            unique = field if start == 0 else field[:,:,1:]
            solid += int(np.count_nonzero(unique < 0)); samples += unique.size
            low, high = int(start == 0), int(stop == shape[2])
            padded = np.pad(field+offset, ((1,1),(1,1),(low,high)),constant_values=max(1.,float(field.max())+offset))
            chunks += 1; peak = max(peak,padded.size)
            if not np.any(padded < 0):
                continue
            vv, ff, _, _ = marching_cubes(padded,level=0,spacing=spacing,gradient_direction='descent')
            vv += bounds[0]+spacing*np.array([-1,-1,start-low])
            vv = np.clip(vv,bounds[0],bounds[1])
            snap = np.round((vv-bounds[0])/spacing)*spacing+bounds[0]
            vv = np.where(np.abs(vv-snap) <= np.finfo(np.float32).eps*size,snap,vv)
            face_count += len(ff)
            if face_count > MAX_FACES:
                raise ValueError('Spatial surface exceeds triangle budget; increase minimum thickness or reduce detail')
            vertices.append(vv.astype(np.float32)); faces.append(ff.astype(np.int64)+vertex_count)
            vertex_count += len(vv)
        if not vertices:
            raise ValueError('Spatial provider field is empty')
        mesh = _clean(np.concatenate(vertices),np.concatenate(faces))
        return mesh, metadata, dict(slab_count=chunks,peak_slab_points=peak,
                                   sampled_solid_fraction=solid/samples)

    mesh, metadata, stats = extract(0.)
    offset = 0.
    if not mesh.is_watertight and (metadata.get('regularize_nodal_zero_level') is True
                                  or metadata.get('regularize_ring_zero_level') is True):
        tolerance = 2*np.finfo(np.float32).eps*float(max(size))
        candidate, meta, candidate_stats = extract(tolerance)
        if candidate.is_watertight:
            mesh, metadata, stats, offset = candidate, meta, candidate_stats, float(tolerance)
    mesh.export(stl_path)
    metadata.update(stats, sampling='overlapping_z_slabs',grid_shape=list(shape),
                    spacing_mm=spacing.tolist(),field_bounds_mm=bounds.tolist(),
                    numerical_field_offset=offset,working_point_budget=MAX_GRID_POINTS,
                    unique_lattice_point_budget=MAX_TOTAL_POINTS,
                    evaluated_point_budget=MAX_EVALUATED_POINTS,evaluated_points=processed,
                    triangle_budget=MAX_FACES,
                    boundary_closure='external_only_padding_clamped_to_domain',
                    orientation='active_z_degrees_before_clipping')
    return metadata
