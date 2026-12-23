"""RGB-D foreground extraction for scale ICP; no device control."""
import cv2
import numpy as np
from position_registration import local_points


def segment_body(rgb, uv, valid, world, initial, camera, intr, reference):
    """Return native-point selection and color mask, with table-relative heights.

    CAD supplies only the probable foreground region. Depth seeds and observed
    RGB edges separate the scale from touching printer feet and table pixels.
    Missing reflective depth is never synthesized for ICP.
    """
    h, w = rgb.shape[:2]
    local = local_points(world, initial)
    c, s = np.cos(initial[2]), np.sin(initial[2])
    rotation = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    support = camera['support_plane_world']
    normal = np.asarray(support['normal'])
    color_from_world = np.linalg.inv(np.asarray(camera['world_from_color']))

    def in_camera(points):
        points = points.copy()
        points[:, 2] -= (points[:, :2] @ normal[:2] + support['d']) / normal[2]
        return points @ color_from_world[:3, :3].T + color_from_world[:3, 3]

    body = reference[(reference[:, 2] > .020) & (reference[:, 2] < .074)]
    projected = in_camera(body @ rotation.T + [*initial[:2], 0])
    projected = projected[projected[:, 2] > 0]
    if len(projected) < 3:
        raise ValueError('저울 본체가 카메라 시야 밖에 있습니다')
    k = np.array([[intr['fx'], 0, intr['ppx']], [0, intr['fy'], intr['ppy']], [0, 0, 1]])
    xy, _ = cv2.projectPoints(projected, np.zeros(3), np.zeros(3), k, np.asarray(intr['coeffs']))
    hull = cv2.convexHull(np.rint(xy[:, 0]).astype(np.int32))
    shape = np.zeros((h, w), np.uint8)
    cv2.fillConvexPoly(shape, hull, 1)
    expanded = cv2.dilate(shape, np.ones((9, 9), np.uint8))
    inside = cv2.erode(shape, np.ones((7, 7), np.uint8)).astype(bool)

    visible = valid & np.isfinite(uv).all(axis=1) & np.isfinite(world).all(axis=1)
    visible &= (uv[:, 0] >= 0) & (uv[:, 0] < w) & (uv[:, 1] >= 0) & (uv[:, 1] < h)
    pix = np.clip(np.nan_to_num(uv).astype(int), [0, 0], [w-1, h-1])
    ids = np.flatnonzero(visible & (abs(local[:, 0]) < .19) & (abs(local[:, 1]) < .14))
    # Several depth samples may project onto one RGB pixel. Keep the nearest
    # optical depth, not the highest world Z (the camera can change viewpoint).
    camera_z = in_camera(world[ids])[:, 2]
    ids = ids[np.argsort(camera_z)]
    pixel_ids = pix[ids, 1] * w + pix[ids, 0]
    ids = ids[np.unique(pixel_ids, return_index=True)[1]]
    height = np.full((h, w), np.nan, np.float32)
    height[pix[ids, 1], pix[ids, 0]] = world[ids, 2]
    foreground = (height > .026) & (height < .074) & inside
    if foreground.sum() < 80:
        raise ValueError('저울 본체의 RGB-D 전경점이 부족합니다')
    labels = np.full((h, w), cv2.GC_BGD, np.uint8)
    labels[expanded.astype(bool)] = cv2.GC_PR_BGD
    labels[shape.astype(bool)] = cv2.GC_PR_FGD
    labels[(height < .012) | (height > .115)] = cv2.GC_BGD
    labels[foreground] = cv2.GC_FGD
    ys, xs = np.nonzero(expanded)
    x0, x1 = max(0, xs.min()-2), min(w, xs.max()+3)
    y0, y1 = max(0, ys.min()-2), min(h, ys.max()+3)
    crop = labels[y0:y1, x0:x1].copy()
    cv2.grabCut(rgb[y0:y1, x0:x1].copy(), crop, None,
                np.zeros((1, 65)), np.zeros((1, 65)), 3, cv2.GC_INIT_WITH_MASK)
    labels[y0:y1, x0:x1] = crop
    mask = ((labels == cv2.GC_FGD) | (labels == cv2.GC_PR_FGD)).astype(np.uint8)
    # Remove one RGB border pixel to reject depth flying points at silhouettes.
    mask = cv2.erode(mask, np.ones((3, 3), np.uint8))
    keep = visible & mask[pix[:, 1], pix[:, 0]].astype(bool)
    keep &= (world[:, 2] > .020) & (world[:, 2] < .095)
    keep &= (abs(local[:, 0]) < .145) & (abs(local[:, 1]) < .103)
    if keep.sum() < 300:
        raise ValueError('저울 본체 마스킹 후 유효 깊이점이 부족합니다')
    return keep, mask
