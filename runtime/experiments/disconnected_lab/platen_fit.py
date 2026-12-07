"""Static footprint and clearance on the two nominal QM100T contact faces."""
from contextlib import closing

import numpy as np
from scipy.spatial import ConvexHull, QhullError

# Numerical tolerance for a single-precision USD mesh compared with metre-valued source geometry.
TOLERANCE_M = 1e-6


def face_envelope(triangles, normal_sign):
    """Return outward half-spaces only for a fully tiled convex contact face."""
    if not len(triangles) or not np.isfinite(triangles).all():
        raise ValueError("No finite coplanar contact triangles")
    ab = triangles[:, 1] - triangles[:, 0]
    ac = triangles[:, 2] - triangles[:, 0]
    twice_area = ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]
    if np.any(normal_sign * twice_area <= 0):
        raise ValueError("Contact triangles have inconsistent orientation or zero area")
    xy, inverse = np.unique(triangles.reshape(-1, 2), axis=0, return_inverse=True)
    try:
        hull = ConvexHull(xy)
    except QhullError as exc:
        raise ValueError("Contact outline has no planar area") from exc

    faces = inverse.reshape(-1, 3)
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    pairs, edge_ids, counts = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True, return_counts=True)
    winding = np.bincount(edge_ids.ravel(), weights=np.where(edges[:, 0] < edges[:, 1], 1, -1))
    perimeter = np.sort(np.stack((hull.vertices, np.roll(hull.vertices, -1)), axis=1), axis=1)
    # A hull alone would fill a hole. Every interior edge must cancel and every exposed
    # edge must belong to the outer boundary before the hull can stand for the actual face.
    if (np.any(counts > 2) or np.any(winding[counts == 2])
            or not np.array_equal(pairs[counts == 1], np.unique(perimeter, axis=0))
            or not np.isclose(np.abs(twice_area).sum() / 2, hull.volume, rtol=1e-8, atol=1e-14)):
        raise ValueError("Contact face has a hole, overlap or unsupported boundary")
    return hull.equations


def _contact_face(fixture, cache, model, name, group, marker_path, contact):
    from pxr import UsdGeom, UsdPhysics

    marker = fixture.GetPrimAtPath(marker_path)
    collider = fixture.GetPrimAtPath(group + "/MoveItCollider")
    if not marker or not collider or not collider.IsA(UsdGeom.Mesh) or not collider.HasAPI(UsdPhysics.CollisionAPI):
        raise ValueError(f"Missing {name} contact frame or collision mesh")
    if not UsdPhysics.CollisionAPI(collider).GetCollisionEnabledAttr().Get():
        raise ValueError(f"Disabled {name} collision mesh")
    target = np.asarray(cache.GetLocalToWorldTransform(marker).ExtractTranslation())
    if not np.allclose(target, contact, atol=TOLERANCE_M, rtol=0):
        raise ValueError(f"{name} contact frame differs from MoveIt")
    mesh = UsdGeom.Mesh(collider)
    if mesh.GetOrientationAttr().Get() != UsdGeom.Tokens.rightHanded:
        raise ValueError(f"Unsupported {name} mesh orientation")
    if np.any(np.asarray(mesh.GetFaceVertexCountsAttr().Get()) != 3):
        raise ValueError(f"Expected triangles in {name} collision mesh")
    vertices, indices = model.collision_mesh(group, model.gap_mm)
    world = np.asarray(cache.GetLocalToWorldTransform(collider))
    points = np.asarray(mesh.GetPointsAttr().Get()) @ world[:3, :3] + world[3, :3]
    faces = np.asarray(mesh.GetFaceVertexIndicesAttr().Get()).reshape(-1, 3)
    if (points.shape != vertices.shape or not np.array_equal(faces, indices)
            or not np.allclose(points, vertices, atol=TOLERANCE_M, rtol=0)):
        raise ValueError(f"{name} collision mesh differs from MoveIt")
    on_plane = np.abs(points[:, 2] - target[2]) <= TOLERANCE_M
    envelope = face_envelope(points[faces[on_plane[faces].all(axis=1)], :2], 1 if name == "lower" else -1)
    if np.max(envelope[:, :2] @ target[:2] + envelope[:, 2]) >= 0:
        raise ValueError(f"{name} contact marker lies outside its face")
    return target[2], envelope


def _coupon_bounds(stage, cache, offset_mm):
    from pxr import UsdGeom

    cube = stage.GetDefaultPrim().GetChild("SyntheticSpecimen")
    if not cube or not cube.IsA(UsdGeom.Cube) or cube.GetCustomDataByKey("audit:synthetic") is not True:
        raise ValueError("Expected the scene's explicitly synthetic cube")
    offset = np.asarray(offset_mm)
    if offset.shape != (3,) or offset.dtype.kind not in "ifu" or not np.isfinite(offset).all():
        raise ValueError("Expected three finite world offsets in mm")
    world = np.asarray(cache.GetLocalToWorldTransform(cube))
    basis = world[:3, :3]
    size = UsdGeom.Cube(cube).GetSizeAttr().Get()
    if not np.isfinite(world).all() or not np.isfinite(size) or size <= 0 or np.linalg.det(basis) <= 0:
        raise ValueError("Invalid synthetic cube geometry")
    if (basis[2, 2] <= 0 or np.max(np.abs(basis[:2, 2])) > 1e-10
            or np.max(np.abs(basis[2, :2])) > 1e-10):
        raise ValueError("Only an upright cube with horizontal contact faces is supported")
    centre = world[3, :3] + offset.astype(float) / 1000
    signs = np.array([[-1, -1], [-1, 1], [1, -1], [1, 1]])
    corners = centre[:2] + signs @ basis[:2, :2] * (size / 2)
    half_height = basis[2, 2] * size / 2
    return corners, centre[2] - half_height, centre[2] + half_height


def _classify(bottom, top, lower, upper, margins):
    if min(margins.values()) < -TOLERANCE_M:
        return "footprint_exceeds_platen"
    if top <= lower + TOLERANCE_M or bottom >= upper - TOLERANCE_M:
        return "outside_gap"
    under = bottom < lower - TOLERANCE_M
    over = top > upper + TOLERANCE_M
    if under and over:
        return "intersects_both_planes"
    if under:
        return "intersects_lower_plane"
    if over:
        return "intersects_upper_plane"
    if upper - top <= TOLERANCE_M:
        return "touches_upper_plane"
    return "nominal_seat" if bottom - lower <= TOLERANCE_M else "lifted"


def assess_placement(stage, package, offset_mm):
    """Inspect a hypothetical world translation without moving a USD prim or changing run state."""
    from pxr import UsdGeom
    from rebot_vr_mock.utm_scene import UTMSceneModel
    from rebot_vr_mock.workcell import load_workcell

    if UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.z or UsdGeom.GetStageMetersPerUnit(stage) != 1.:
        raise ValueError("Expected a Z-up metre workcell")
    cache = UsdGeom.XformCache()
    corners, bottom, top = _coupon_bounds(stage, cache, offset_mm)
    fixture = stage.GetDefaultPrim().GetChild("QM100T")
    if not fixture:
        raise ValueError("Missing QM100T reference fixture")
    model = UTMSceneModel(config=load_workcell(package / "config/workcell.json"), assets=package / "assets/qm100t")
    heights, margins = {}, {}
    with closing(model.meshes):
        gap = stage.GetRootLayer().customLayerData.get("gapMm")
        if type(gap) not in (int, float) or not np.isfinite(gap) or abs(gap - model.gap_mm) > 1000 * TOLERANCE_M:
            raise ValueError("Reviewed gap differs from the selected workcell")
        contacts = model.contact_points(model.gap_mm)
        for name, group, marker in (("lower", "Fixed", "Frames/LowerContact"),
                                    ("upper", "Crosshead", "Crosshead/UpperContact")):
            height, outline = _contact_face(fixture, cache, model, name, group, marker, contacts[name])
            heights[name] = height
            margins[name] = -float(np.max(corners @ outline[:, :2].T + outline[:, 2]))
    lower, upper = heights["lower"], heights["upper"]
    if not upper > lower:
        raise ValueError("Invalid contact plane separation")
    return {"scope": "static_synthetic_coupon_between_platens",
            "status": _classify(bottom, top, lower, upper, margins),
            "offset_world_mm": list(map(float, offset_mm)), "gap_mm": (upper - lower) * 1000,
            "lower_clearance_mm": (bottom - lower) * 1000, "upper_clearance_mm": (upper - top) * 1000,
            "edge_margin_mm": {k: v * 1000 for k, v in margins.items()},
            "numerical_tolerance_mm": TOLERANCE_M * 1000}
