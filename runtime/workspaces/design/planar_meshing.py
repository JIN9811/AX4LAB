"""One sampled XY section, hole-aware triangulation, exact axial extrusion."""
from utils.source_identity import attest_module_source
attest_module_source(__file__)

import numpy as np
from .meshing import MAX_GRID_POINTS


def validate_planar_shape(shape):
    if (len(shape) != 3 or any(type(n) is not int or n < 2 for n in shape)
            or (shape[0]+2)*(shape[1]+2) > MAX_GRID_POINTS):
        raise ValueError('Planar section exceeds sampling budget; increase minimum thickness or reduce diameter')
    return tuple(shape)


def _area(ring):
    return .5 * np.sum(ring[:,0]*np.roll(ring[:,1],-1)-ring[:,1]*np.roll(ring[:,0],-1))


def _improve_caps(vertices, faces):
    """Flip internal diagonals of numerical slivers; never move a contour point."""
    def signed_area(tri):
        a,b,c = vertices[tri]
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    def heights(triangles):
        pts = vertices[triangles]
        area = np.abs((pts[:,1,0]-pts[:,0,0])*(pts[:,2,1]-pts[:,0,1])
                      -(pts[:,1,1]-pts[:,0,1])*(pts[:,2,0]-pts[:,0,0]))
        lengths = np.linalg.norm(pts-np.roll(pts,1,axis=1),axis=2).max(axis=1)
        return area/np.maximum(lengths,1e-30)
    for _ in range(8):
        bad = np.flatnonzero(heights(faces) < 1e-7)
        if not len(bad):
            return faces
        edges = {}
        for index,tri in enumerate(faces):
            for a,b in zip(tri,np.roll(tri,1)):
                edges.setdefault(tuple(sorted((int(a),int(b)))),[]).append(index)
        changed = False
        for index in bad:
            tri = faces[index]
            for a,b in zip(tri,np.roll(tri,1)):
                owners = edges[tuple(sorted((int(a),int(b))))]
                if len(owners) != 2:
                    continue
                neighbor = next(j for j in owners if j != index)
                c = next(v for v in tri if v not in (a,b))
                d = next(v for v in faces[neighbor] if v not in (a,b))
                replacement = np.asarray([[c,d,a],[d,c,b]])
                signs = [signed_area(t) for t in replacement]
                if signs[0]*signs[1] <= 0 or min(heights(replacement)) < 1e-7:
                    continue
                before = abs(signed_area(tri))+abs(signed_area(faces[neighbor]))
                if not np.isclose(sum(abs(s) for s in signs),before,rtol=1e-9,atol=1e-10):
                    continue
                if signs[0]*signed_area(tri) < 0:
                    replacement = replacement[:,::-1]
                faces[[index,neighbor]] = replacement
                changed = True
                break
            if changed:
                break  # Rebuild adjacency after a flip.
        if not changed:
            break
    if np.any(heights(faces) < 1e-8):
        raise ValueError('Planar cap contains unresolved numerical slivers')
    return faces


def _extrude_contours(field, bounds, spacing, width):
    import mapbox_earcut
    import trimesh
    from matplotlib.path import Path
    from skimage.measure import find_contours, approximate_polygon
    contours = find_contours(np.pad(field, 1, constant_values=max(1., float(field.max()))),
                             0, fully_connected='low')
    rings = []
    for contour in contours:
        if not np.array_equal(contour[0], contour[-1]):
            raise ValueError('Planar section contains an open contour')
        ring = np.clip((contour[:-1]-1)*spacing+bounds[0,:2], bounds[0,:2], bounds[1,:2])
        ring = ring[np.any(ring != np.roll(ring,1,axis=0),axis=1)]
        # Discard only sub-STL-roundoff deviations from straight contour edges.
        # Otherwise ear clipping emits slivers which collapse on float32 export.
        tolerance = 2*np.finfo(np.float32).eps*float(np.max(bounds[1]-bounds[0]))
        ring = approximate_polygon(np.vstack([ring,ring[0]]), tolerance)[:-1]
        ring = ring.astype(np.float32).astype(float)
        if len(ring) < 3 or abs(_area(ring)) < 1e-12:
            raise ValueError('Planar section contains a degenerate contour')
        rings.append(ring)
    if not rings or sum(map(len,rings)) > 250_000 or len(rings) > 10_000:
        raise ValueError('Planar contour count is empty or exceeds mesh budget')
    # Contours cannot intersect: marching squares emits disjoint level loops.
    # Nest by containment, not winding, to retain holes and any islands inside.
    order = sorted(range(len(rings)), key=lambda i: abs(_area(rings[i])), reverse=True)
    parents, depths = {}, {}
    paths = [Path(ring) for ring in rings]
    for pos, i in enumerate(order):
        parent = next((j for j in reversed(order[:pos]) if paths[j].contains_point(rings[i][0])), None)
        parents[i] = parent
        depths[i] = 0 if parent is None else depths[parent]+1
    meshes = []
    for i in order:
        if depths[i] % 2:
            continue
        polygon = [rings[i]] + [rings[j] for j in order if parents[j] == i]
        vertices = np.concatenate(polygon)
        ends = np.cumsum([len(ring) for ring in polygon], dtype=np.uint32)
        triangles = _improve_caps(vertices,mapbox_earcut.triangulate_float64(vertices, ends).reshape(-1,3))
        tri = vertices[triangles]
        areas = np.abs((tri[:,1,0]-tri[:,0,0])*(tri[:,2,1]-tri[:,0,1])
                       -(tri[:,1,1]-tri[:,0,1])*(tri[:,2,0]-tri[:,0,0]))/2
        expected = abs(_area(polygon[0])) - sum(abs(_area(ring)) for ring in polygon[1:])
        if not np.isclose(areas.sum(), expected, rtol=1e-7, atol=1e-8):
            raise ValueError('Planar triangulation failed section-area verification')
        mesh = trimesh.creation.extrude_triangulation(vertices, triangles, width)
        mesh.apply_translation([0,0,-width/2])
        meshes.append(mesh)
    return trimesh.util.concatenate(meshes)


def mesh_planar(request, shape, provider, stl_path, *, _refinements=0):
    shape = validate_planar_shape(shape)
    size = np.asarray(request['specimen_size_mm'], dtype=float)
    if request['orientation_deg'][:2] != [0,0]:
        raise ValueError('Planar extrusion supports only Z orientation')
    bounds = np.array([-size/2,size/2])
    spacing = size[:2]/(np.asarray(shape[:2])-1)
    xx, yy = np.meshgrid(np.linspace(-size[0]/2,size[0]/2,shape[0]),
                        np.linspace(-size[1]/2,size[1]/2,shape[1]), indexing='ij')
    angle = np.deg2rad(request['orientation_deg'][2])
    grid = dict(x=(xx*np.cos(angle)+yy*np.sin(angle))[:,:,None],
                y=(-xx*np.sin(angle)+yy*np.cos(angle))[:,:,None],
                z=np.zeros((*shape[:2],1)), shape=(*shape[:2],1), units='mm',
                spacing_mm=[*spacing,0.], bounds_mm=bounds, planar_section=True)
    allowance=0.
    wall_check=None
    for attempt in range(5):
        grid['planar_wall_allowance_mm']=allowance
        result = provider(grid, request)
        field = np.asarray(result['field'],dtype=np.float32)
        if (field.shape != grid['shape'] or not np.isfinite(field).all() or not np.any(field < 0)
                or result.get('design_dimension') != '2d' or result.get('units') != 'mm'
                or not np.array_equal(result.get('bounds_mm'),bounds)):
            raise ValueError('Invalid planar provider field')
        mesh = _extrude_contours(field[:,:,0], bounds, spacing, size[2])
        constraints=result.pop('_planar_wall_constraints',None)
        if constraints is None:
            break
        def refine():
            if _refinements>=2:
                raise ValueError('Planar wall floor could not be established within refinement budget')
            finer=(2*(shape[0]-1)+1,2*(shape[1]-1)+1,shape[2])
            return mesh_planar(request,finer,provider,stl_path,_refinements=_refinements+1)
        if not mesh.is_watertight:
            return refine()
        from .planar_wall_guard import wall_clearance
        radius=constraints['radius_mm']
        clearance=wall_clearance(mesh,constraints['segments'],radius,
                                 annular_clip=constraints.get('annular_clip'))
        if clearance>=radius:
            wall_check=dict(status='passed',requested_minimum_mm=2*radius,
                verified_minimum_mm=2*clearance,spoke_allowance_mm=allowance,attempts=attempt+1,
                method='continuous_centerline_clearance_float32_section',
                annular_clip=constraints.get('annular_clip'),
                free_end_caps_excluded=constraints.get('free_end_caps_excluded',False),
                scope='planar_spokes_within_annular_envelope_not_printed_material')
            break
        allowance=float(allowance+radius-clearance+4*np.finfo(np.float32).eps*float(max(size)))
        if allowance>radius*.1:
            return refine()
    else:
        raise ValueError('Planar wall floor could not be established')
    mesh.export(stl_path)
    metadata = {k:v for k,v in result.items() if k not in ('field','bounds_mm')}
    metadata.update(sampling='single_section_extrusion', grid_shape=list(grid['shape']),
                    spacing_mm=[*spacing,0.], field_bounds_mm=bounds.tolist(),
                    sampled_solid_fraction=float(np.mean(field < 0)),
                    axial_extrusion_mm=float(size[2]), numerical_field_offset=0.,
                    contour_tolerance_mm=float(2*np.finfo(np.float32).eps*float(max(size))),
                    boundary_closure='hole_aware_planar_caps',
                    orientation='active_z_degrees_before_clipping')
    metadata['wall_floor_refinements']=_refinements
    if wall_check is not None:
        metadata['planar_wall_floor']=wall_check
    return metadata
