#!/usr/bin/env python3
"""Selected-arm RGB-D search. Region editing never starts physical motion."""
import argparse, json, math, os, signal, subprocess, sys, threading, time, uuid
from contextlib import nullcontext
from contextvars import ContextVar
from pathlib import Path
import xml.etree.ElementTree as ET
import numpy as np
from scipy.spatial.transform import Rotation
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src/rebot_vr_mock'))
from rebot_vr_mock.grasp_search import Region, observation_poses, observation_candidates, detect_specimen, PreviewGate
from rebot_vr_mock.grasp_geometry import fk, grasp_targets, CAMERA_SERIALS
from rebot_vr_mock.grasp_fusion import fuse_clouds, world_to_camera
from rebot_vr_mock.table_registration import register_capture, METHOD as TABLE_REGISTRATION
from rebot_vr_mock.hardware_observation import positions_to_joints
from rebot_vr_mock.model import build_model
import rclpy
import moveit_motion
from rclpy.node import Node
from rclpy.action import ActionClient
from rclpy.executors import MultiThreadedExecutor
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.qos import QoSProfile, DurabilityPolicy
from geometry_msgs.msg import Pose, Point, Vector3
from visualization_msgs.msg import Marker, MarkerArray, InteractiveMarker, InteractiveMarkerControl
from interactive_markers.interactive_marker_server import InteractiveMarkerServer
from interactive_markers.menu_handler import MenuHandler
from moveit_msgs.msg import MotionPlanRequest, Constraints, PositionConstraint, OrientationConstraint, DisplayTrajectory
from moveit_msgs.srv import GetMotionPlan
from moveit_msgs.action import MoveGroup
from shape_msgs.msg import SolidPrimitive
from std_msgs.msg import String, ColorRGBA
from std_srvs.srv import Trigger

from scan_motion import pose, request
import scan_motion
from grasp_cameras import CameraControls, register_camera_service

from grasp_surface_selection import SurfaceSelection, SURFACE_LABELS, SURFACE_OPERATIONS, check_surface_work
from grasp_model_pool import ModelPool, SCRIPTS
from grasp_stl_selection import GraspStlSelection
from grasp_mtc_bridge import GraspMtcBridge, MTC_VISION_BACKENDS, require_stationary_feedback
from grasp_pick import PickMixin
from graspnet_mtc_pick import observation_plan, run_pick as run_mtc_pick
from pick_planner_worker import PickPlannerWorker


def platen_body(points, seeds, *, obstacles=None, accepted=None, obstacle_indices=None,
                off_mask_contact=None, optical_edges=None):
    """Return the dominant body mask and optionally collect unambiguous seed indices."""
    from scipy.spatial import cKDTree
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    if len(points) < 45 or not len(seeds):
        raise ValueError('No measured platen body for GraspNet contact')
    # Bound memory on repeated sensor returns; do not connect overlapping
    # pixels that are physically separated along the optical ray.
    distance, nearest = cKDTree(points).query(points, k=24, distance_upper_bound=.003)
    rows, columns = np.where(np.isfinite(distance))
    graph = coo_matrix((np.ones(len(rows), bool), (rows, nearest[rows, columns])),
                       shape=(len(points), len(points)))
    _, labels = connected_components(graph, directed=False)
    counts = np.bincount(labels)
    bodies = np.flatnonzero(counts >= 45)
    if not len(bodies):
        raise ValueError('Expected a single connected specimen on the platen')
    selected = labels == counts.argmax()
    primary = cKDTree(points[selected]).query(seeds)[0]
    supported = primary <= .02
    unambiguous = supported.copy()
    components = [np.flatnonzero(labels == body) for body in bodies if body != counts.argmax()]
    edges = optical_edges(components) if optical_edges and components else set()
    measured = counts.sum() - sum(len(components[i]) for i in edges)
    if counts.max() < .9 * measured:
        raise ValueError('Expected a single connected specimen on the platen')
    for index, indices in enumerate(components):
        other = points[indices]
        secondary = cKDTree(other).query(seeds)[0]
        nearby = secondary <= .02
        # A distinct contact on a second object still blocks the entire pick.
        # A seed spanning both neighbourhoods cannot justify a grasp on either.
        conflict = nearby & (secondary <= primary)
        # Contacts near an optical edge remain ambiguous even after its
        # depth fragments have been identified as a single reflection.
        if index in edges:
            unambiguous &= ~nearby
            continue
        if conflict.any():
            if (off_mask_contact is None or not np.all(primary[conflict] > .003)
                    or not off_mask_contact(indices, conflict)):
                raise ValueError('Multiple bodies have GraspNet contacts')
        unambiguous &= ~nearby
        if obstacles is not None:
            obstacles.append(other)
            if obstacle_indices is not None:
                obstacle_indices.append(indices)
    if not supported.any():
        raise ValueError('GraspNet contact not supported by specimen')
    if not unambiguous.any():
        raise ValueError('No unambiguous GraspNet contact on the platen specimen')
    if accepted is not None:
        accepted.extend(np.flatnonzero(unambiguous))
    return selected


def _platen_stereo_ramp(points, pixels, heights, color, plate, metal, ids, ring):
    """Identify a small depth streak continuous with the measured platen.

    A grey colour alone cannot distinguish metal from a separate obstacle.
    Require a rough 3-D return, missing depth around it, and several independent
    roots across the 6 mm foreground cutoff. Never bridge a gap in the image.
    """
    from scipy.spatial import cKDTree
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    body = points[ids]
    if heights[ids].min() > .007 or heights[ids].max() > .032:
        return False
    centered = body - body.mean(axis=0)
    normal = np.linalg.svd(centered, full_matrices=False)[2][-1]
    if np.percentile(np.abs(centered @ normal), 90) < .001:
        return False  # Planar face, even if tilted towards the camera.
    rgb = color.reshape(-1, 3)[pixels[ids]]
    tone = np.median(rgb, axis=0)
    if (np.ptp(tone) > 32 or tone.max() >= 248 or
            np.percentile(np.abs(rgb-tone).max(axis=1), 90) > 20):
        return False

    # Taller returns must also contradict the observed bare plate underneath.
    high = body[heights[ids] > .010]
    if len(high):
        measured = points[plate.ravel()[pixels], :2]
        if not len(measured) or np.mean(cKDTree(measured).query(high[:,:2])[0] <= .002) < .75:
            return False

    local = np.flatnonzero(metal & ring.ravel()[pixels])
    neighbours = color.reshape(-1, 3)[pixels[local]]
    local = local[np.abs(neighbours-tone).max(axis=1) <= 16]
    floor = plate.ravel()[pixels[local]]
    if floor.sum() < 45 or (~floor).sum() < 16:
        return False
    # Only link adjacent image pixels with consistent measured XYZ. Do not
    # propagate through the suspect body itself or a single touching pixel.
    index = np.r_[local, ids]
    uv = np.column_stack(np.unravel_index(pixels[index], plate.shape))
    pairs = cKDTree(uv).query_pairs(1.5, output_type='ndarray')
    a, b = pairs.T
    close = np.linalg.norm(points[index[a]] - points[index[b]], axis=1) <= .0025
    a, b = a[close], b[close]
    inside = b < len(local)
    graph = coo_matrix((np.ones(inside.sum(), bool), (a[inside], b[inside])),
                       shape=(len(local), len(local)))
    _, labels = connected_components(graph, directed=False)
    anchored = np.flatnonzero((np.bincount(labels, weights=floor) >= 45) &
                              (np.bincount(labels, weights=~floor) >= 16))
    # Demand a broad join at both ends of the transition. A single stray
    # point joining an otherwise separate object to the plate is not enough.
    u, v = a[inside], b[inside]
    floor_edge = floor[u] != floor[v]
    roots = np.where(floor[u], u, v)[floor_edge]
    edge = (a < len(local)) & ~inside
    for label in anchored:
        if len(np.unique(roots[labels[roots] == label])) < 5:
            continue
        linked = labels[a[edge]] == label
        if len(np.unique(a[edge][linked])) >= 5 and len(np.unique(b[edge][linked])) >= 5:
            return True
    return False


def _platen_edge_streak(body, y, x, valid, rgbd, heights, color, *, tall_edge=False):
    """Recognize a stereo depth ramp from bare metal into a silhouette edge."""
    # Rectified D405 disparities change along image rows. A small physical
    # surface with its own depth edge, colour edge or plane must stay solid.
    rows = np.unique(y)
    min_rows, max_width, span, residual = (8, 5, .004, .0007) if tall_edge else (6, 6, .005, .001)
    if len(rows) < min_rows or len(body) > max_width * len(rows) or np.ptp(body[:, 2]) < span:
        return False
    delta = body - body.mean(axis=0)
    normal = np.linalg.svd(delta, full_matrices=False)[2][-1]
    if np.percentile(np.abs(delta @ normal), 90) < residual:
        return False
    for direction in (-1, 1):
        count = 0
        for row in rows:
            cols = x[y == row]
            first, last = sorted((cols.min(), cols.max()), reverse=direction < 0)
            if len(cols) != abs(int(last)-int(first))+1 or len(cols) > 6:
                continue
            before = first - direction * np.arange(1, 12 if tall_edge else 10)
            after = last + direction * np.arange(1, 14 if tall_edge else 13)
            if min(before.min(), after.min()) < 0 or max(before.max(), after.max()) >= valid.shape[1]:
                continue
            # Require a depth break between the end of the ramp and the
            # measured specimen on this same scanline.
            targets = np.flatnonzero(rgbd[row, after])
            if not len(targets) or not targets[0]:
                continue
            if tall_edge and not heights[row,after[targets[0]]] >= .029:
                continue
            gap = after[:targets[0]]
            if valid[row, gap].all() and np.max(np.diff(heights[row, np.r_[last, gap]])) < .004:
                continue
            floor = np.flatnonzero(np.abs(heights[row, before]) <= .003)
            if not len(floor):
                continue
            strip = np.r_[before[:floor[0]+1][::-1], first]
            if not valid[row, strip].all() or rgbd[row, strip].any():
                continue
            step = np.diff(heights[row, strip])
            colors = color[row, np.r_[strip[:-1], cols]].astype(float)
            if step.min() < (-.0006 if tall_edge else -.0005):
                continue
            if floor[0] == 0 or step.max() > (.004 if tall_edge else .003):
                # A saturated plate can rise by a disparity step in a single
                # pixel. Require bare metal behind it and a second, taller,
                # contrasting target beyond a partially missing disparity ramp.
                if not tall_edge or step.max() > .0045 or colors.min() < 195:
                    continue
                base = before[floor[0]:floor[0]+3]
                if (len(base) < 3 or not np.all(np.abs(heights[row,base]) <= .003)
                        or valid[row,gap].all() or not (valid[row,gap]).any()):
                    continue
                tip = after[targets[0]]
                ramp = heights[row, np.r_[strip, gap, tip]]
                ramp = ramp[np.isfinite(ramp)]
                if (np.diff(ramp).min() < -.0006 or np.count_nonzero(np.diff(ramp) >= .002) < 4
                        or np.linalg.norm(colors.mean(0)-color[row,tip]) < 80):
                    continue
            if tall_edge and colors.min() < 110:
                continue
            if np.abs(colors - colors[0]).max() > (42 if tall_edge else 32):
                continue
            chroma = colors / np.maximum(colors.sum(axis=1, keepdims=True), 1.)
            if np.max(np.linalg.norm(chroma - chroma[0], axis=1)) <= (.046 if tall_edge else .04):
                count += 1
        if count >= .60 * len(rows):
            return True
    return False


def _platen_rgbd_edge(body, y, x, valid, target, heights, color):
    """Test if a narrow secondary body belongs to a single RGB-D depth edge.

    An interpolated D405 occlusion boundary can be higher than the clipped
    glare on bare metal. Trace through the return itself, up to the measured
    foreground. A separate colour edge, flat face or step back down breaks
    the trace. No fixed specimen colour or expected placement is used.
    """
    rows = np.unique(y)
    if (len(rows) < 8 or len(body) > 8 * len(rows)
            or np.ptp(body[:, 2]) < .008 or np.ptp(x) > 16):
        return False
    delta = body - body.mean(axis=0)
    normal = np.linalg.svd(delta, full_matrices=False)[2][-1]
    residual = np.percentile(np.abs(delta @ normal), 90)
    if residual < .0007:
        return False
    # A flare can fan out from a thin ramp across several scanlines.
    # Trace wider rows only on bright, rough metal with a tall silhouette.
    rgb = color[y, x]
    metal_fraction = np.mean((rgb.min(1) >= 165) & (np.ptp(rgb, axis=1) < 60))
    wide = len(rows) >= 16 and residual >= .0015 and metal_fraction >= .8
    # A short flare tapers across the silhouette. Its last rows may be
    # only one pixel wide. Require a continuous, fully observed rise on
    # two thirds of the rows, including the surface beyond that pixel.
    taper = (len(rows) < 16 and residual >= .001 and metal_fraction >= .9
             and np.ptp(x) <= 10 and np.ptp(body[:, 2]) >= .010
             and np.mean(rgb.max(1) >= 248) >= .5)
    if not (wide or taper) and len(body) > 4 * len(rows):
        return False
    width = 16 if wide else 8 if taper else 5
    offsets = np.arange(-12, 27 if wide else 17)
    for direction in (-1, 1):
        count = continuous = 0
        for row in rows:
            cols = x[y == row]
            if len(cols) > width or len(cols) != np.ptp(cols) + 1:
                continue
            first = int(cols.min() if direction > 0 else cols.max())
            span = first + direction * offsets
            if min(span[:29]) < 0 or max(span[:29]) >= valid.shape[1]:
                continue
            span = span[(span >= 0) & (span < valid.shape[1])]
            z = heights[row, span]
            floor = np.flatnonzero(np.abs(z[:12]) <= .003)
            foreground = np.flatnonzero(target[row, span] & (z >= .030))
            if not len(floor) or not len(foreground) or foreground[0] <= 12 + len(cols):
                continue
            a, b = floor[-1], foreground[0]
            if a > 10 or a < 2 or not np.all(np.abs(z[a-2:a+1]) <= .003):
                continue
            strip = span[a:12+len(cols)]
            if not valid[row, strip].all() or target[row, strip].any():
                continue
            ramp = z[a:b+1]
            steps = np.diff(ramp[np.isfinite(ramp)])
            if (steps.min() < (-.001 if wide else -.0006) or (steps > .001).sum() < 6
                    or np.max(steps) > (.022 if wide else .018) or np.count_nonzero(~np.isfinite(ramp)) > 3):
                continue
            metal = color[row, strip].astype(float)
            chroma = metal / np.maximum(metal.sum(axis=1, keepdims=True), 1.)
            if (metal.min() < 110 or np.linalg.norm(chroma - chroma.mean(0), axis=1).max() > .04
                    or np.linalg.norm(metal.mean(0) - color[row, span[b]]) < 80):
                continue
            if taper and (np.isfinite(ramp).all() and ramp[-1] >= .039
                          and steps.max() <= .010 and (steps > .001).sum() >= 8
                          and metal.min() >= 160
                          and np.linalg.norm(chroma - chroma.mean(0), axis=1).max() < .025):
                continuous += 1
            # Count a narrow strip even when only one measured pixel falls
            # between the flat plate and the 6 mm cut. The six rising steps
            # span the full depth transition into the foreground.
            if wide or (len(cols) <= 5 and len(body) <= 4 * len(rows)):
                count += 1
        if continuous >= 6 and continuous * 3 >= 2 * len(rows):
            return True
        if count >= 8 and (count > len(rows) / 2 or (wide and count * 2 == len(rows))):
            return True
    return False


def _platen_saturated_ramp(body, y, x, valid, target, heights, color, highlight, plate):
    """Resolve a flared disparity edge inside a single clipped platen highlight.

    An actual white face can clip too. Require depth returning smoothly to
    metal on one side and an independent, taller target on the other side
    of the same epipolar rows, in addition to a non-planar return.
    """
    rows = np.unique(y)
    if (len(rows) < 8 or max(np.ptp(y), np.ptp(x)) > 32 or
            np.mean(highlight[y, x]) < .9 or np.count_nonzero(highlight & plate) < 90):
        return False
    z = heights[y, x]
    if z.min() > .007 or z.max() > .020 or np.ptp(z) < .006:
        return False
    delta = body - body.mean(axis=0)
    normal = np.linalg.svd(delta, full_matrices=False)[2][-1]
    if np.percentile(np.abs(delta @ normal), 90) < .0015:
        return False
    for direction in (-1, 1):
        supported = count = 0
        for row in rows:
            cols = x[y == row]
            first, last = sorted((cols.min(), cols.max()), reverse=direction < 0)
            outside = first - direction * np.arange(19)
            inside = last + direction * np.arange(23)
            if min(outside.min(), inside.min()) < 0 or max(outside.max(), inside.max()) >= valid.shape[1]:
                continue
            base = np.flatnonzero(plate[row, outside])
            edge = np.flatnonzero(target[row, inside] & (heights[row, inside] >= .029))
            if not len(base) or not len(edge) or base[0] < 2:
                continue
            ramp = outside[:base[0]+1]
            if not valid[row, ramp].all() or target[row, ramp].any():
                continue
            slope = np.diff(heights[row, ramp])
            if slope.min() < -.004 or slope.max() > .0006:
                continue
            if np.count_nonzero(highlight[row, ramp]) < .5 * len(ramp):
                continue
            gap = inside[:edge[0]+1]
            if valid[row, gap].all() and np.max(np.diff(heights[row, gap])) < .004:
                continue
            if np.linalg.norm(color[row, gap[-1]].astype(float) - color[row, cols].mean(axis=0)) < 60:
                continue
            count += 1
            supported += len(cols)
        if count >= 6 and supported > len(body) / 2:
            return True
    return False


def filter_platen_glare(node, points, valid, color, rgbd, indices, *, preserved=(), traced=None):
    """Reject isolated stereo artifacts, not white objects or specimen points.

    indices refer to valid RGB-D pixels, before the scene cloud is voxelized.
    Only unclaimed secondary components reach this step. The original depth,
    grasp support, contact ranking and dominant body stay intact.
    """
    from scipy import ndimage

    if (not indices or node.region.surface != 'utm_platen' or not node.region.circle
            or valid.ndim != 2 or valid.dtype != bool or color.shape != valid.shape + (3,)
            or color.dtype != np.uint8 or len(points) != np.count_nonzero(valid)):
        return
    # Keep clipped highlights and non-saturated depth streaks separate.
    bright = (color.max(axis=2) >= 248) & (color.min(axis=2) >= 205)
    labels, _ = ndimage.label(bright, structure=np.ones((3,3), bool))
    pixels = np.flatnonzero(valid)
    heights = points[:,2] - node.region.z
    plate = np.zeros_like(valid)
    background = node.region.contains_xy(points) & ~rgbd
    plate.flat[pixels] = background & (np.abs(heights) <= .003)
    metal = background & (heights >= -.003) & (heights <= .006)
    target_image = np.zeros_like(valid)
    target_image[valid] = rgbd
    height_image = np.full(valid.shape, np.nan)
    height_image[valid] = heights
    kept = []
    for index, (body, ids) in enumerate(zip(node.platen_obstacles, indices, strict=True)):
        # No target pixels, large bodies, or coherent white surfaces.
        if rgbd[ids].any() or len(ids) > 320:
            kept.append(body)
            continue
        if _off_mask_plate_reflection(node, points, valid, color, rgbd, ids, streak=True):
            node.log('PLATEN_GLARE_FILTERED', kind='rough_specular_streak', points=len(ids))
            continue
        if index in preserved:
            kept.append(body)
            continue
        y, x = np.unravel_index(pixels[ids], valid.shape)
        if _platen_rgbd_edge(body, y, x, valid, target_image, height_image, color):
            if traced is not None:
                traced.add(index)
            node.log('PLATEN_GLARE_FILTERED', kind='rgbd_depth_edge', points=len(ids))
            continue
        counts = np.bincount(labels[y,x], minlength=2)
        highlight = counts[1:].argmax() + 1
        clipped = counts[highlight] >= .75 * len(ids)
        if clipped and _platen_saturated_ramp(body, y, x, valid, target_image, height_image,
                                               color, labels == highlight, plate):
            if traced is not None:
                traced.add(index)
            node.log('PLATEN_GLARE_FILTERED', kind='saturated_ramp', points=len(ids))
            continue
        # A thin stereo tail can span many rows. Do not widen the ordinary
        # 18-pixel glare filter or remove independent off-mask objects.
        # Saturated metal may continue into a narrow stereo tail. Require
        # a separate tall target, a depth break and a continuous bare-metal
        # ramp on the same rows before dropping that particular return.
        if (heights[ids].min() <= .007 and heights[ids].max() < .026 and (
                (not clipped and _platen_edge_streak(body, y, x, valid, target_image, height_image, color))
                or _platen_edge_streak(body, y, x, valid, target_image, height_image, color, tall_edge=True))):
            if traced is not None:
                traced.add(index)
            node.log('PLATEN_GLARE_FILTERED', kind='silhouette_edge', points=len(ids))
            continue
        if (np.any(np.ptp(body, axis=0) > [.014,.014,.026]) if clipped
                else max(np.ptp(x), np.ptp(y)) > 18):
            kept.append(body)
            continue
        footprint = np.zeros_like(valid)
        footprint[y,x] = True
        ring = ndimage.binary_dilation(footprint, iterations=9) & ~footprint
        if not clipped:
            if (np.count_nonzero(ring & ~valid) >= .40 * ring.sum() and
                    _platen_stereo_ramp(points, pixels, heights, color, plate, metal, ids, ring)):
                node.log('PLATEN_GLARE_FILTERED', kind='stereo_ramp', points=len(ids),
                         highlight_pixels=int(counts[highlight]),
                         min_z_m=float(body[:,2].min()), max_z_m=float(body[:,2].max()))
                continue
            kept.append(body)
            continue
        patch = labels == highlight
        if (np.count_nonzero(patch & plate) < 3 * len(ids)
                or np.count_nonzero(patch & ring & plate) < 45
                or np.count_nonzero(ring & ~valid) < .20 * ring.sum()):
            kept.append(body)
            continue
        # Even inside a highlight, retain a smooth or sloping physical face.
        design = np.column_stack((x, y, np.ones(len(ids))))
        fit, _, rank, _ = np.linalg.lstsq(design, heights[ids], rcond=None)
        residual = np.abs(heights[ids] - design @ fit)
        if rank < 3 or np.percentile(residual, 90) < .0007:
            kept.append(body)
            continue
        node.log('PLATEN_GLARE_FILTERED', points=len(ids), highlight_pixels=int(counts[highlight]),
                 min_z_m=float(body[:,2].min()), max_z_m=float(body[:,2].max()))
    node.platen_obstacles = kept


def _off_mask_plate_reflection(node, points, valid, color, rgbd, ids, *, streak=False):
    """A coarse 20 mm proposal on a reflection cannot identify a second target.

    Removing a collision return additionally requires an irregular bright
    streak rooted in the saturated plate, outside the specimen silhouette.
    """
    from scipy import ndimage

    if (node.region.surface != 'utm_platen' or not node.region.circle or
            valid.ndim != 2 or valid.dtype != bool or color.shape != valid.shape+(3,) or
            color.dtype != np.uint8 or len(points) != np.count_nonzero(valid) or
            not isinstance(rgbd, np.ndarray) or rgbd.dtype != bool or rgbd.shape != (len(points),)
            or len(ids) > 320 or rgbd[ids].any()):
        return False
    heights = points[:,2] - node.region.z
    if (heights[ids].min() > .007 or heights[ids].max() > .020
            or np.percentile(heights[ids], 90) > .014):
        return False
    pixels = np.flatnonzero(valid)
    y, x = np.unravel_index(pixels[ids], valid.shape)
    if max(np.ptp(x),np.ptp(y)) > 24:
        return False
    clipped = (color.max(axis=2) >= 248) & (color.min(axis=2) >= 205)
    labels, _ = ndimage.label(clipped, structure=np.ones((3,3),bool))
    counts = np.bincount(labels[y,x], minlength=2)
    label = counts[1:].argmax()+1
    # A saturated core can have a few near-white edge pixels.
    rgb = color[y,x]
    if counts[label] < (2/3) * len(ids) and (
            counts[label] < .50 * len(ids) or
            np.count_nonzero((rgb.min(1) >= 205) & (rgb.max(1) >= 235)) < .60 * len(ids)):
        return False
    if streak and (len(ids) > 200 or np.ptp(np.median(rgb,axis=0)) > 24
                   or np.max(np.ptp(points[ids,:2],axis=0)) > .023
                   or np.percentile(rgb.max(1),10) >= 248):
        return False
    plate = np.zeros_like(valid)
    plate.flat[pixels] = node.region.contains_xy(points) & ~rgbd & (np.abs(heights) <= .003)
    patch = (labels == label) & plate
    footprint = np.zeros_like(valid)
    footprint[y,x] = True
    if (patch.sum() < 3 * len(ids) or
            np.count_nonzero(patch & ndimage.binary_dilation(footprint, iterations=9)) < 45):
        return False
    design = np.column_stack((x,y,np.ones(len(ids))))
    fit, _, rank, _ = np.linalg.lstsq(design, heights[ids], rcond=None)
    residual = np.percentile(np.abs(heights[ids] - design @ fit), 90)
    return rank == 3 and residual >= (.0012 if streak else .0007)


def platen_edge_resolver(node, points, valid, color, target, within):
    from platen_rgbd import highlight_edges

    def resolve(components):
        edges = highlight_edges(node.region, points, valid, color, target, within, components)
        if edges:
            node.log('PLATEN_GLARE_FILTERED', kind='shared_rgbd_boundary',
                     points=sum(len(components[i]) for i in edges), components=len(edges))
        # Consult the original RGB-D streak tests before seed assignment,
        # too. Restrict this early decision to traced foreground boundaries.
        if len(edges) < len(components) and isinstance(target, np.ndarray):
            from types import SimpleNamespace
            groups = [within[c] for c in components]
            bodies = [points[ids] for ids in groups]
            traced = set()
            study = SimpleNamespace(region=node.region, platen_obstacles=bodies, log=lambda *a, **kw: None)
            filter_platen_glare(study, points, valid, color, target, groups, traced=traced)
            for i in traced - edges:
                node.log('PLATEN_GLARE_FILTERED', kind='traced_rgbd_boundary', points=len(bodies[i]))
            # A separately traced stereo tail can touch the metal rim in
            # image space. Re-label the remaining pixels once, without
            # letting the tail obscure the shape of the rim. A neighbour
            # still has to pass the full independent RGB-D boundary test.
            if traced - edges and len(traced | edges) < len(components):
                pending = sorted(set(range(len(components))) - traced - edges)
                confirmed = highlight_edges(node.region, points, valid, color, target, within,
                                            [components[i] for i in pending])
                for j in confirmed:
                    i = pending[j]
                    node.log('PLATEN_GLARE_FILTERED', kind='resolved_rgbd_boundary', points=len(bodies[i]))
                    edges.add(i)
            edges.update(traced)
        return edges
    return resolve


def register_platen_grasps(node, folder, metadata, grasps, *, registered=None):
    """Correct a single view after inference; retain all background for collision checks."""
    frame, = node.capture_frames
    source = Path(frame['source'])
    with np.load(source/'rgbd.npz') as data:
        meta = registered if registered is not None else register_capture(
            data['xyz'], data['color'], data['mask'], frame['meta'], node.region, platen_rim=True)
        valid = data['mask']
        color = data['color'] if registered is not None else None
    report = meta['table_registration']
    meta['registration'] = report['method']
    w = np.asarray(meta['world_camera'])
    points = frame['xyz'] @ w[:3,:3].T + w[:3,3]
    target = node.region.contains(points)
    seeds, rows = [], []
    for g in grasps:
        if not 0 < g[1] <= .08:
            continue
        try:
            tip,pre = grasp_targets(g,w,.08)
        except ValueError:
            continue
        if node.region.contains(tip[:3,3]) and node.region.approach_clear(tip,pre):
            seeds.append(w[:3,:3] @ g[13:16] + w[:3,3])
            rows.append(g)
    node.platen_obstacles = []
    accepted = []
    indices = []
    within = np.flatnonzero(target)
    preserved = set()

    def reject_background(ids, conflict):
        if not _off_mask_plate_reflection(node, points, valid, color, frame.get('target'), within[ids]):
            return False
        preserved.add(len(indices))
        node.log('PLATEN_OFF_MASK_CONTACT', rejected=int(conflict.sum()), obstacle_points=len(ids))
        return True

    target[target] = platen_body(points[target], seeds, obstacles=node.platen_obstacles,
                                 accepted=accepted, obstacle_indices=indices,
                                 off_mask_contact=reject_background if registered is not None else None,
                                 optical_edges=platen_edge_resolver(node, points, valid, color,
                                                                    frame.get('target'), within)
                                 if registered is not None else None)
    if registered is not None:
        # The printer detector already selected this specimen in RGB-D.
        # Check against the independent 3-D body, but never grow it back
        # onto connected plate returns after GraspNet has used the mask.
        rgbd = frame['target']
        if (rgbd.shape != target.shape or np.count_nonzero(rgbd & target) <
                max(45, .5 * np.count_nonzero(rgbd), .5 * np.count_nonzero(target))):
            raise ValueError('RGB-D specimen and measured platen body disagree')
        np.save(folder/'grasp-target-mask.npy',rgbd)
        target = rgbd.copy()
        for ids in indices:
            target[within[ids]] = False  # Independent bodies have their own geometry.
        frame['platen_contacts'] = points[target]
        filter_platen_glare(node, points, valid, color, rgbd, [within[idx] for idx in indices],
                            preserved=preserved)
    grasps = np.asarray(rows)[accepted]
    node.log('PLATEN_CONTACTS', eligible=len(seeds), accepted=len(accepted), specimen_points=int(target.sum()),
             obstacles=len(node.platen_obstacles))
    frame.update(world_camera=w, meta=meta, target=target)
    node.fused = fuse_clouds([frame])
    xyz, rgb, mask = node.fused
    with node.publish_lock:
        node.scene_points, node.scene_colors, node.scene_target = xyz.tolist(), (rgb/255.).tolist(), mask.tolist()
    image_target = np.zeros_like(valid)
    image_target[valid] = target
    np.save(source/'target-mask.npy', image_target)
    np.save(folder/'target-mask.npy', target)
    np.savez_compressed(folder/'world-cloud.npz', xyz=xyz, color=rgb, target=mask)
    (source/'registered-metadata.json').write_text(json.dumps(meta,indent=2))
    (folder/'metadata.json').write_text(json.dumps({**metadata, **meta},indent=2))
    node.log('PLATEN_REGISTRATION',view=0,**report)
    return grasps,w

from mtc_transfer import OPERATIONS as TRANSFER_OPERATIONS, register_transfer_service, run_transfer
from grasp_place import PlaceMixin

from grasp_display_capture import read_plan_cloud, save_display
from grasp_candidate_display import displayed_grasp, grasp_lines, select_planned_grasp
from specimen_reset import SpecimenReset
from scale_replay import ScaleReplayMenu
from place_target import PlaceTarget
from held_place import HeldPlace
from grasp_tri_view import TriViewCapture
from recovery_home import RecoveryHome

# Overrides are scoped to one vision worker thread. Status and legacy commands
# continue to see the selected backend while that worker runs.
_mtc_vision_backend = ContextVar("mtc_vision_backend", default=None)

def grasp_backend(node):
    return getattr(getattr(node,'a',None),'grasp_backend','graspnet')

def request_motion_stop(node):
    # The Stop button and the action exception share one controller request.
    with node.lock:
        moveit_motion.cancel_active_goal(node)
        if not node.moving:
            return None
        if getattr(node,'_hold_future',None) is None:
            node._hold_future=node.hold.call_async(Trigger.Request())
        return node._hold_future


class Search(SurfaceSelection,GraspStlSelection,GraspMtcBridge,RecoveryHome,TriViewCapture,PlaceTarget,HeldPlace,ScaleReplayMenu,SpecimenReset,PickMixin,PlaceMixin,Node):
    def __init__(self,a, *, camera_controls=None):
        super().__init__('grasp_search');self.side=getattr(a,'arm','left');self.other='right' if self.side=='left' else 'left';self.a=a;self.lock=threading.RLock();self.publish_lock=threading.Lock();self.scene_points=[];self.scene_colors=[];self.scene_target=[];self.capture_frames=[];self.preview_paths=[];self.recovery_required=False;self.stop_event=threading.Event();self.busy=False;self.moving=False;self.goal=None;self.child=None;self.worker=None;self.gate=PreviewGate();self.reports=[];self.candidates=[];self.phase='IDLE';self.detail='Move region, then Preview. No automatic motion.'
        self.init_stl_library(a)
        self.models = ModelPool.for_search(a)
        self.camera_controls = camera_controls if camera_controls is not None else CameraControls(a.output, a.runtime/'venv/bin/python')
        self.camera_controls.start_pinned()
        self.model_change = None
        self.mtc_run_id = None
        self.mtc_plan_only = False
        self.candidate_backend = None
        self.region=Region(**json.loads(a.region.read_text())['region']) if a.region.exists() else Region()
        self.init_surface_selection()
        urdf,_=build_model(ROOT/'src/rebot_vr_mock/vendor');self.model=ET.fromstring(urdf)
        fixed=fk(self.model,{})
        self.tcp_camera=np.linalg.inv(fixed[self.side+'_tcp'])@fixed[self.side+'_camera_color_optical_frame']
        group=ReentrantCallbackGroup();qos=QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.pub=self.create_publisher(MarkerArray,'/grasp_search/markers',qos);self.state_pub=self.create_publisher(String,'/grasp_search/status',qos)
        self.paths=self.create_publisher(DisplayTrajectory,'/display_planned_path',qos)
        self.plan=self.create_client(GetMotionPlan,'/plan_kinematic_path',callback_group=group)
        self.move=ActionClient(self,MoveGroup,'/move_action',callback_group=group)
        self.hold=self.create_client(Trigger,'/hardware/hold',callback_group=group)
        self.init_recovery_home(group)
        self.init_pick(group);self.init_place(group)
        self.server=InteractiveMarkerServer(self,'grasp_search_region');self.build_search_menu()
        self.search_services=[]
        self.init_grasp_services(group)
        self.register_surface_services(group)
        self.register_stl_service(group)
        for side in ('left','right'):
            for op in ('scan','pick','mtc_observe_plan','graspnet_mtc_plan','graspnet_mtc_pick'):
                def cb(req,res,op=op,side=side):res.success,res.message=self.command(op,side=side);return res
                self.search_services.append(self.create_service(Trigger,f'/grasp_search/{side}/{op}',cb,callback_group=group))
        from printer_alignment import register_service
        self.alignment = None
        self.search_services.append(register_service(self, group))
        for op in ['save','preview','start','stop','capture','pick','pick_plan','pick_place','pick_place_plan','place_held','place_held_plan','place_utm','place_utm_plan','place_held_face','place_held_face_plan','plan_all_held_faces','resume_lift','localize_scale','home_left','home_right','home_both']:
            def cb(req,res,op=op):res.success,res.message=self.command(op);return res
            self.search_services.append(self.create_service(Trigger,'/grasp_search/'+op,cb,callback_group=group))
        self.init_specimen_reset(group)
        self.init_scale_replay(group)
        self.init_place_target();self.init_held_place(group)
        self.mtc_transfer = {'phase': 'IDLE', 'busy': False}
        self.transfer_services = register_transfer_service(self, group)
        from contact_preparation import ContactPreparation
        self.contact_prep = ContactPreparation(self, group)
        self.camera_service = register_camera_service(self, group)
        self.register_display_service(group);self.draw_region();self.create_timer(.5,self.search_tick)
        self.a.output.mkdir(parents=True,exist_ok=True);self.search_tick()
    def register_display_service(self,group):
        from rcl_interfaces.srv import SetParametersAtomically
        from rcl_interfaces.msg import ParameterType
        from moveit_msgs.msg import DisplayTrajectory
        from rclpy.serialization import deserialize_message
        def show(req,res):
            try:
                if len(req.parameters)!=1 or req.parameters[0].name!='capture' or req.parameters[0].value.type!=ParameterType.PARAMETER_STRING:
                    raise ValueError('Expected a saved capture directory')
                folder=Path(req.parameters[0].value.string_value).resolve()
                points,colors,mask,source=read_plan_cloud(folder)
                trajectory=deserialize_message((folder/'display-trajectory.cdr').read_bytes(),DisplayTrajectory)
                if not trajectory.trajectory:raise ValueError('Saved plan has no trajectories')
                with self.lock:
                    if self.busy or self.recovery_required:raise RuntimeError('Search is busy')
                    if self.scene_has_payload is not False or self.attached_visual is not None:
                        raise RuntimeError('Scene attachment state is unknown or a payload is attached')
                    self.specimen_generation+=1
                    self.mtc_run_id=None;self.capture_frames=[];self.fused=None;self.specimen_model=None
                    self.clear_candidates();self.reports=[];self.preview_paths=[];self.gate.clear()
                    with self.publish_lock:
                        self.scene_points=points.tolist();self.scene_colors=colors.tolist();self.scene_target=mask.tolist()
                        self.attached_visual=None;self.specimen_world=None;self.cloud_source=source
                        save_display(self);self._publish()
                    self.paths.publish(trajectory)
                res.result.successful=True
            except Exception as exc:res.result.reason=str(exc)
            return res
        self.display_service=self.create_service(SetParametersAtomically,'/grasp_search/show_plan',show,callback_group=group)

    def build_search_menu(self):
        self.menu=MenuHandler()
        parent=self.menu.insert('Search surface')
        for name,label in SURFACE_LABELS.items():
            self.menu.insert(label,parent=parent,callback=lambda feedback,name=name:self.search_surface_menu(feedback,name))
        for side in ('left','right'):
            parent=self.menu.insert(side.title()+' arm')
            for label,op in [('3-view scan','scan'),('3-view scan and PICK','pick'),
                             ('MTC: plan view of search area','mtc_observe_plan'),
                             ('GraspNet MTC: preview at current wrist pose','graspnet_mtc_plan'),
                             ('GraspNet MTC: pick once and lift 50 mm','graspnet_mtc_pick')]:
                self.menu.insert(label,parent=parent,callback=lambda feedback,op=op,side=side:self.command(op,side=side))
        self.menu.insert('Stop search',callback=lambda feedback:self.command('stop'))
        self.menu.insert('Clear task specimen (no robot motion)',callback=lambda feedback:self.command('reset_specimen'))
    def select_arm(self,side):
        if side not in ('left','right'):raise ValueError('Unknown scan arm')
        if side==self.side:return
        self.assert_scan_empty()
        fixed=fk(self.model,{})
        self.side=side;self.other='right' if side=='left' else 'left'
        self.tcp_camera=np.linalg.inv(fixed[side+'_tcp'])@fixed[side+'_camera_color_optical_frame']
        self.pick_finger=self.pick_fingers[side];self.pick_gripper_model=self.pick_gripper_models[side]
        self.pick_contact=0.;self.held_cad=None;self.pick_cad_object=None
        self.gate.clear();self.reports=[];self.clear_candidates();self.refresh_place_face()
    def state(self,ready=False):
        check_surface_work(self, poll=True)
        return Search.motor_feedback(self,ready)
    def motor_feedback(self,ready=False):
        s=json.loads(self.a.status.read_text())
        if not 0<=time.time()-s['timestamp']<.75 or s.get('feedback_errors'):raise RuntimeError('Measured feedback unavailable/stale')
        if s.get('side_schema')!='operator_left_right_v2' or set(s.get('raw',{}))!={'left','right'}:raise RuntimeError('Invalid side mapping')
        q={}
        for side,raw in s['raw'].items():n,v=positions_to_joints(side,raw);q.update(zip(n,v))
        recovery=s.get('recovery',{})
        if ready and recovery.get('busy') and (not getattr(self,'recovery_attempt_id',None) or self.recovery_attempt_id!=recovery.get('attempt_id') or not recovery.get('homing_allowed')):raise RuntimeError('Motor recovery owns planning; normal motion is blocked')
        if ready and (not s.get('enabled') or s.get('fault') or s.get('hold_requested') or not s.get('gravity_ready') or any(s.get('tracking',{}).values())):raise RuntimeError('Owner not ready/idle; finish manual motion or restore planning first')
        return s,q
    def command(self,op,side=None,*,transfer=None,backend=None,alignment=None):
        with self.lock:
            if op=='stop':
                self.mtc_run_id = None
                self.stop_event.set();self.gate.clear()
                request_motion_stop(self)
                self.phase='STOP_REQUESTED' if self.busy else 'IDLE';return True,'Stop requested; no torque OFF'
            if getattr(self,'model_change',None):return False,'A model change is in progress'
            if self.busy or getattr(self,'recovery_attempt_id',None):return False,'Search worker busy; Stop first'
            if getattr(self,'route_cleanup_token',None):return False,'Previous route reservation is being released; retry after cleanup'
            if backend is not None:
                if op != 'mtc_capture' or backend not in MTC_VISION_BACKENDS:
                    return False, 'Unknown MTC vision source'
                if getattr(self,'route_lease_token',None):
                    return False, 'A route owns the robot; finish it before detecting'
            home_recovery = self.recovery_required and op in ('home_left', 'home_right', 'home_both')
            if self.recovery_required and op!='reset_specimen' and not home_recovery:
                self.phase='RECOVERY_REQUIRED'
                self.detail='Interrupted motion requires owner recovery, then rebot-planning start to restart search'
                self.get_logger().warning('Request rejected: '+self.detail)
                return False,self.detail
            if op=='save':
                self.a.region.parent.mkdir(parents=True,exist_ok=True);tmp=self.a.region.with_suffix('.tmp');tmp.write_text(json.dumps({'frame':'world','region':self.region.dump(),'table':[.9,.9,.05]},indent=2));tmp.replace(self.a.region)
                self.persist_search_surface(self.region)
                return True,str(self.a.region)
            printer_pick = (transfer is not None and transfer['destination'] == 'held_home'
                            and transfer['source'] != 'utm_platen')
            # This workflow explicitly pins the printer revisions and applies
            # its own fresh D405 bed measurement while holding the route lease.
            named = not printer_pick and not (transfer and 'contact' in transfer) and op in SURFACE_OPERATIONS and getattr(getattr(self,'region',None),'surface',None) is not None
            try:
                if home_recovery:
                    if self.moving or self.goal or self.point_release_pending:
                        raise RuntimeError('Finish the pending motion or specimen release before returning home')
                    self.state(True)
                if named:
                    self.refresh_search_surface()
                    self.require_current_surface()
                if op in ('graspnet_mtc_plan','graspnet_mtc_pick') and grasp_backend(self)!='graspnet':
                    raise RuntimeError('Select and load GraspNet before this MTC pick')
                if side is not None and op in ('scan','pick') and grasp_backend(self)!='yolo_foundationpose':
                    raise RuntimeError('Three-view menu requires --grasp-backend yolo_foundationpose; no one-view fallback')
                # Missing weights are prepared by the accepted worker before
                # any camera/motion stage, not rejected at the API boundary.
                if backend is not None:
                    feedback, q = self.state(ready=False)
                    require_stationary_feedback(feedback)
                if side is not None and op != 'mtc_capture':self.select_arm(side)
                if backend is None:
                    _,q=self.state(ready=op not in ('preview','reset_specimen','mtc_transfer_plan'))
                if op=='start' and not self.gate.valid(self.region,q,time.monotonic()):raise RuntimeError('Preview missing, older than 5min, or robot/region changed; Preview again')
            except Exception as e:
                self.detail=str(e);self.get_logger().warning('Request rejected: '+self.detail)
                return False,self.detail
            self.mtc_run_id = None
            if op == 'align_printers':
                self.alignment = alignment
            self.guard_surface = named
            self.busy=True;self.stop_event.clear()
            if transfer is not None:
                self.mtc_transfer = transfer
                self.phase, self.detail = transfer['phase'], transfer['detail']
            if op == 'mtc_capture':
                job = threading.Thread(target=self.run_mtc_vision, args=(backend, side), daemon=True)
            else:
                target = self.run_transfer_job if transfer is not None else self.run
                job = threading.Thread(target=target, args=(op,), daemon=True)
            self.worker=job;job.start()
            return True,op+' accepted; see /grasp_search/status for result'
    def draw_region(self):
        im=InteractiveMarker();im.header.frame_id='world';im.name='search_region';im.description=SURFACE_LABELS.get(self.region.surface,'');im.scale=.22
        im.pose.position.x=self.region.x;im.pose.position.y=self.region.y;im.pose.position.z=self.region.z+.003
        im.pose.orientation.z=math.sin(self.region.yaw/2);im.pose.orientation.w=math.cos(self.region.yaw/2)
        control=InteractiveMarkerControl();control.always_visible=True;control.interaction_mode=InteractiveMarkerControl.MENU
        m=Marker();m.type=Marker.CYLINDER if self.region.circle else Marker.CUBE;m.pose.orientation.w=1.;m.scale.x,m.scale.y=self.region.dimensions;m.scale.z=.005;m.color.r=.1;m.color.g=.8;m.color.b=.8;m.color.a=.08 if self.surface_error else .3;control.markers=[m];im.controls.append(control)
        for name,mode,quat in [('move_x',InteractiveMarkerControl.MOVE_AXIS,(1.,0.,0.,1.)),('move_y',InteractiveMarkerControl.MOVE_AXIS,(0.,0.,1.,1.)),('rotate_z',InteractiveMarkerControl.ROTATE_AXIS,(0.,1.,0.,1.))]:
            if self.region.surface is not None:break
            c=InteractiveMarkerControl();c.name=name;c.interaction_mode=mode;c.orientation.x,c.orientation.y,c.orientation.z,c.orientation.w=[v/math.sqrt(2) for v in quat];im.controls.append(c)
        self.server.insert(im,feedback_callback=self.edit);self.menu.apply(self.server,im.name);self.server.applyChanges()
    def edit(self,f):
        if f.event_type!=f.POSE_UPDATE:return
        with self.lock:
            if not self.busy and self.region.surface is None:
                try:
                    q=f.pose.orientation;yaw=Rotation.from_quat([q.x,q.y,q.z,q.w]).as_euler('xyz')[2]
                    self.region=Region(f.pose.position.x,f.pose.position.y,float(yaw),self.region.size);self.gate.clear();self.reports=[];self.preview_paths=[];self.clear_candidates()
                    if not self.recovery_required:self.phase='EDITED';self.detail='Preview required'
                except ValueError:self.detail='Rejected: region must stay on table'
            self.server.setPose('search_region',pose(self.region_transform()));self.server.applyChanges()
    def region_transform(self):
        t=np.eye(4);t[:2,:2]=self.region.rotation();t[:3,3]=[self.region.x,self.region.y,self.region.z+.003];return t
    def clear_candidates(self):
        self.mtc_run_id = None
        self.mtc_plan_only = False
        self.candidate_backend = None
        for i in range(len(self.candidates)):self.server.erase('grasp_'+str(i))
        self.candidates=[];self.display_candidate=0;self.planned_grasp_visual=None;self.candidate_menus=[];self.server.applyChanges()
    def await_future(self,f,timeout,ignore_stop=False):
        end=time.monotonic()+timeout
        completed=threading.Event()
        # The executor already receives completion. Wake immediately instead
        # of adding 20 ms to each of hundreds of sequential IK responses.
        def wake(_):completed.set()
        f.add_done_callback(wake)
        try:
            while rclpy.ok() and not f.done():
                if self.stop_event.is_set() and not ignore_stop:raise RuntimeError('Canceled')
                if f.cancelled():raise RuntimeError('Canceled')
                if time.monotonic()>end:raise RuntimeError('ROS request timed out')
                completed.wait(min(.02,max(0.,end-time.monotonic())))
            if not f.done():raise RuntimeError('ROS stopped')
            return f.result()
        finally:
            f.remove_done_callback(wake)
    def preview_one(self,target):
        if not self.plan.wait_for_service(timeout_sec=1.):raise RuntimeError('MoveIt plan service unavailable')
        req=GetMotionPlan.Request();req.motion_plan_request=request(target,getattr(self,'side','left'))
        check_surface_work(self)
        response=self.await_future(self.plan.call_async(req),12).motion_plan_response
        check_surface_work(self)
        return response
    def run_transfer_job(self, op):
        transfer = self.mtc_transfer
        platen = transfer.get('source') == 'utm_platen' and transfer.get('destination') == 'held_home'
        token = _mtc_vision_backend.set('graspnet') if platen else None
        try:
            self.run(op)
        except Exception as exc:
            # A failure creating the run directory or manifest precedes run's
            # ordinary recovery handler. Publish a terminal job in that case.
            self.phase, self.detail = 'FAILED', str(exc)
            self.mtc_transfer.update(phase=self.phase, detail=self.detail, busy=False)
            self.guard_surface = self.busy = False
            self.publish()
        finally:
            if platen:
                _mtc_vision_backend.reset(token)

    def run_mtc_vision(self, backend, side=None):
        token = _mtc_vision_backend.set(backend)
        try:
            # Selecting a different arm queries MoveIt's attached objects.
            # Keep that ROS wait outside command's lock so status callbacks
            # cannot occupy executor threads while waiting for the same lock.
            if side is not None:
                self.select_arm(side)
            self.run('mtc_capture')
        except Exception as exc:
            # Run setup can fail before the camera/inference cleanup block.
            with self.lock:
                if self.worker is threading.current_thread():
                    self.mtc_run_id = None
                    self.phase, self.detail = 'FAILED', str(exc)
                    self.guard_surface = self.busy = False
                    self.get_logger().error(self.detail)
        finally:
            _mtc_vision_backend.reset(token)

    def run(self,op):
        vision_backend = _mtc_vision_backend.get()
        held_pick = op in TRANSFER_OPERATIONS and self.mtc_transfer['destination'] == 'held_home'
        printer_pick = held_pick and self.mtc_transfer['source'] != 'utm_platen'
        backend = vision_backend or (self.mtc_transfer.get('vision_backend', 'graspnet') if held_pick else grasp_backend(self))
        held_continuation = op in TRANSFER_OPERATIONS and (self.mtc_transfer.get('source') == 'held' or 'contact' in self.mtc_transfer)
        self.verification=None
        self.run_dir=self.a.output/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6]);self.run_dir.mkdir()
        import hashlib
        manifest={'schema':'grasp_search_run.v1','region':self.region.dump(),'camera_serial':CAMERA_SERIALS[self.side],'arm':self.side,'calibrated':False,'observation_height_m':.25,'velocity_scale':.15,'source_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [Path(__file__).resolve(),ROOT/'tools/graspnet_infer.py',ROOT/'src/rebot_vr_mock/rebot_vr_mock/grasp_search.py']}}
        manifest['grasp_backend']=backend
        manifest['region_revision']=getattr(self,'surface_revision',None)
        if op in TRANSFER_OPERATIONS:
            manifest['mtc_transfer'] = self.mtc_transfer.copy()
            # A fallback may use the arm opposite the one selected in the GUI.
            if held_pick and self.mtc_transfer.get('side') in CAMERA_SERIALS:
                manifest['arm'] = self.mtc_transfer['side']
                manifest['camera_serial'] = CAMERA_SERIALS[manifest['arm']]
        if backend in ('yolo_obb','yolo_foundationpose'):
            manifest['yolo_config']=json.loads(self.a.yolo_config.read_text())
            for path in [ROOT/'tools/yolo_grasp_infer.py',ROOT/'src/rebot_vr_mock/rebot_vr_mock/yolo_grasp.py']:
                manifest['source_sha256'][str(path.relative_to(ROOT))]=hashlib.sha256(path.read_bytes()).hexdigest()
        if backend=='yolo_foundationpose':
            manifest['foundationpose_config']=json.loads(self.a.foundation_config.read_text())
            for path in [ROOT/'tools/foundationpose_infer.py',ROOT/'src/rebot_vr_mock/rebot_vr_mock/foundation_grasp.py',
                         ROOT/'tools/foundationpose_multiview.py',ROOT/'tools/grasp_tri_view.py',
                         ROOT/'src/rebot_vr_mock/rebot_vr_mock/tri_view.py']:
                manifest['source_sha256'][str(path.relative_to(ROOT))]=hashlib.sha256(path.read_bytes()).hexdigest()
        (self.run_dir/'manifest.json').write_text(json.dumps(manifest,indent=2))
        if not held_continuation and op in ('graspnet_mtc_plan','graspnet_mtc_pick','capture','mtc_capture','start','replay','scan','pick','pick_plan','pick_place','pick_place_plan',*TRANSFER_OPERATIONS):
            self.capture_frames=[];self.specimen_model=None;self.inference_reference=None;self.clear_candidates()
            self.multiview_result=None;self.multiview_candidates=[]
        self.log('START',operation=op,region=self.region.dump(),calibrated=False)
        self.wrist_capture = None
        self.grasp_goal_side = self.side if op in ('graspnet_mtc_pick','pick','pick_place','resume_lift','place_held','place_utm','place_held_face') else None
        try:
            planner = getattr(self, 'pick_planner', None)
            if planner is not None and op in ('mtc_observe_plan', 'graspnet_mtc_plan', 'graspnet_mtc_pick', *TRANSFER_OPERATIONS):
                self.phase = 'PLANNER_LOADING'
                self.detail = 'Preparing resident MoveIt planner before capture or motion'
                self.publish()
                self.log('PICK_PLANNER_PRELOAD_START', planner=planner.status())
                try:
                    planner.warm(self.stop_event.is_set)
                finally:
                    self.log('PICK_PLANNER_PRELOAD', planner=planner.status())
                if self.stop_event.is_set():
                    raise InterruptedError('Canceled before camera or motion preparation')
            if (hasattr(self,'models') and not held_continuation
                    and not (printer_pick and op=='mtc_transfer_plan')
                    and op in ('graspnet_mtc_plan','graspnet_mtc_pick','start','replay','scan','capture','mtc_capture',
                               'pick','pick_plan','pick_place','pick_place_plan','resume_lift','place_held','place_held_face',
                               *TRANSFER_OPERATIONS)):
                GraspMtcBridge.prepare_task_models(self,backend)
            if getattr(self,'guard_surface',False) and op not in ('mtc_observe_plan','graspnet_mtc_plan','graspnet_mtc_pick'):
                self.check_pick_surface_scene()
            if vision_backend is not None:
                self.assert_scan_empty()
            if not held_continuation and op in ('graspnet_mtc_plan','graspnet_mtc_pick','resume_lift','start','scan','capture','mtc_capture',
                      'pick','pick_plan','pick_place','pick_place_plan','place_held','place_utm','place_held_face',*TRANSFER_OPERATIONS):
                # Warm during observation planning and the first move. Scope
                # ownership to the operation so other tools can use idle cameras.
                requested = self.mtc_transfer.get('side') if held_pick else None
                cameras = ((requested,) if requested in ('left', 'right') else
                           (self.side,) if vision_backend is not None else (self.side, self.other))
                self.wrist_capture = self.camera_controls.open_session(cameras,self.run_dir/'worker.log')
            if op in ('home_left','home_right','home_both'):
                if self.recovery_required:
                    self.assert_scan_empty()
                self.go_home(op)
                self.recovery_required = False
            elif op=='align_printers':
                from printer_alignment import run_alignment
                run_alignment(self)
            elif op=='localize_scale':
                self.subprocess(['/usr/bin/python3',str(ROOT/'tools/scale_localize.py')],75)
                self.phase='SCALE_LOCALIZED';self.detail='Scale scene updated; no robot motion'
            elif op=='reset_specimen':
                self.reset_specimen()
            elif op=='mtc_observe_plan':
                observation_plan(self)
            elif op in ('graspnet_mtc_plan','graspnet_mtc_pick'):
                run_mtc_pick(self,preview=op=='graspnet_mtc_plan')
            elif op in TRANSFER_OPERATIONS:
                if held_pick and not printer_pick:
                    # Restore the capture mode before publishing an idle worker.
                    self.direct_platen_pick = True
                    try:
                        run_transfer(self, self.mtc_transfer)
                    finally:
                        self.direct_platen_pick = False
                else:
                    run_transfer(self, self.mtc_transfer)
            elif op=='resume_lift':
                self.resume_pick_lift()
            elif op in ('place_held','place_held_plan'):
                self.place_held_point(plan_only=op=='place_held_plan')
            elif op in ('place_utm','place_utm_plan'):
                self.place_held_point(plan_only=op=='place_utm_plan',support='utm_platen')
            elif op in ('place_held_face','place_held_face_plan'):
                self.place_held_point(plan_only=op=='place_held_face_plan',use_selected_face=True)
            elif op=='plan_all_held_faces':
                self.place_held_route(plan_only=True,all_faces=True)
            elif op in ('pick','pick_plan','pick_place','pick_place_plan'):
                self.single_pick(plan_only=op in ('pick_plan','pick_place_plan'),place=op in ('pick_place','pick_place_plan'))
            elif op=='scan':
                self.single_pick(scan_only=True)
            elif op=='preview':
                self.phase='PREVIEW';self.gate.clear();_,q=self.state();self.reports=[];self.preview_paths=[]
                for i in range(5):
                    report={'index':i,'reachable':False,'reason':'No observation clears this support'}
                    for attempt,cam in enumerate(observation_candidates(self.region,i)):
                        if self.stop_event.is_set():raise RuntimeError('Canceled')
                        self.detail=f'Checking view {i+1}/5, candidate {attempt+1}'
                        target=cam@np.linalg.inv(self.tcp_camera);r=self.preview_one(target)
                        ok=r.error_code.val==1 and bool(r.trajectory.joint_trajectory.points)
                        report={'index':i,'reachable':ok,'moveit_code':r.error_code.val,'camera':cam.tolist(),'tcp':target.tolist()}
                        self.log('PLAN_CANDIDATE',index=i,attempt=attempt,moveit_code=r.error_code.val,camera=cam.tolist())
                        if ok:
                            self.add_path(r);self.paths.publish(DisplayTrajectory(model_id='dual_rebot_rs',trajectory_start=r.trajectory_start,trajectory=[r.trajectory]))
                            break
                    self.reports.append(report)
                    self.log('PLAN',**report)
                _,after=self.state()
                if any(abs(after[k]-q[k])>.02 for k in q):raise RuntimeError('Robot changed during preview')
                good=[r['index'] for r in self.reports if r['reachable']]
                if not good:raise RuntimeError('All observation plans failed; inspect MoveIt start-state/goal errors (not proof that targets are unreachable)')
                self.gate.approve(self.region,after,good,time.monotonic());self.phase='PREVIEW_READY';self.detail=f'{len(good)}/5 reachable. Start explicitly; each move replans.'
            elif op=='replay':
                self.phase='REPLAY'
                for i,folder in enumerate(self.a.replay_capture):self.add_capture(folder,i)
                self.infer_fused()
            elif op in ('capture', 'mtc_capture'):
                self.phase='CAPTURE';self.capture(0)
                if op == 'mtc_capture' and vision_backend is None and self.candidates and backend != 'yolo_foundationpose':
                    self.pick_world_object()
            elif op=='start':
                _,q=self.state(True);indices=list(self.gate.approval[2]);right={k:v for k,v in q.items() if k.startswith(self.other+'_')};self.gate.clear();self.clear_candidates()
                deferred=backend=='yolo_foundationpose';captured=[]
                try:
                    for i in indices:
                        if self.stop_event.is_set():raise RuntimeError('Canceled')
                        _,current=self.state(True)
                        if any(abs(current[k]-v)>.02 for k,v in right.items()):raise RuntimeError('Other arm moved; stop search')
                        target=np.array(next(report['tcp'] for report in self.reports if report['index']==i and report['reachable']))
                        self.phase='MOVING';self.detail=f'Observation {i+1}; {self.side} only'
                        self.execute(target,right)
                        self.settle(right)
                        self.phase='CAPTURE'
                        captured.append((i,self.capture(i,infer=False,defer_analysis=deferred)))
                finally:
                    if deferred:self.return_scan_home()
                if deferred:
                    for i,folder in captured:self.add_capture(folder,i)
                self.infer_fused()
            # A completed transfer already checked its supports at the motion
            # boundaries. A later UI refresh must not erase its outcome.
            if op != 'mtc_transfer_run':
                check_surface_work(self)
            if op in ('capture', 'mtc_capture', 'start', 'scan') and self.candidates:
                with self.lock:
                    if not self.stop_event.is_set():
                        self.mtc_run_id = self.run_dir.name
                        self.mtc_plan_only = vision_backend is not None
        except Exception as e:
            self.phase='CANCELED' if self.stop_event.is_set() else 'FAILED';self.detail=str(e);self.get_logger().error(self.detail)
            if self.moving:
                self.recovery_required=True
                try:
                    response=self.await_future(request_motion_stop(self),3,ignore_stop=True)
                    self.detail+='; HOLD: '+response.message
                except Exception as hold_error:self.detail+='; HOLD unconfirmed: '+str(hold_error)
                self.phase='RECOVERY_REQUIRED'
            elif op in TRANSFER_OPERATIONS and self.recovery_required:
                self.phase='RECOVERY_REQUIRED'
            self.log('ERROR',message=str(e))
        finally:
            if self.wrist_capture is not None:
                try:
                    self.camera_controls.finish_session(self.wrist_capture)
                except Exception as exc:
                    self.get_logger().warning('Wrist capture cleanup failed: '+str(exc))
                finally:
                    self.wrist_capture = None
            if op == 'align_printers':
                self.alignment.update(status='succeeded' if self.phase=='ALIGNED' else 'error', message=self.detail)
            if op in TRANSFER_OPERATIONS:
                self.mtc_transfer.update(phase=self.phase, detail=self.detail, busy=False)
            with getattr(self, "lock", nullcontext()):
                self.moving=False;self.goal=None;self.guard_surface=False
                self._cancelled_goal=None;self._hold_future=None
                self.busy=False
            self.log('FINISH',phase=self.phase,detail=self.detail);self.publish()
    def wait_wrist_ready(self):
        wrist = getattr(self,'wrist_capture',None)
        if wrist is not None:
            wrist.wait_ready(self.side, self.stop_event.is_set)

    def execute(self,target,right):
        self.wait_wrist_ready()
        check_surface_work(self)
        return scan_motion.execute(self,target,right,getattr(self,'side','left'))
    def confirm_stopped(self,right):
        return scan_motion.confirm_stopped(self,right)
    def settle_handoff(self, right):
        return scan_motion.wait_settled(self.state, self.stop_event.is_set, time.sleep, right, for_capture=False)

    def settle(self,right):
        return scan_motion.wait_settled(self.state,self.stop_event.is_set,time.sleep,right)
    def subprocess(self,argv,timeout):
        script = Path(argv[1])
        wrist = getattr(self,'wrist_capture',None)
        if wrist is not None and script == ROOT/'tools/grasp_capture.py':
            return wrist.capture(self.side, argv[2:], timeout, self.stop_event.is_set)
        if script.parent == ROOT/'tools' and script.name in SCRIPTS:
            return self.models.infer(script.name, argv[2:], timeout, self.stop_event.is_set)
        with open(self.run_dir/'worker.log','a') as log:
            self.child=subprocess.Popen(argv,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,env={**os.environ,'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1'})
            end=time.monotonic()+timeout
            while self.child.poll() is None:
                if self.stop_event.is_set() or time.monotonic()>end:
                    os.killpg(self.child.pid,signal.SIGTERM)
                    try:self.child.wait(3)
                    except subprocess.TimeoutExpired:os.killpg(self.child.pid,signal.SIGKILL);self.child.wait()
                    raise RuntimeError('Camera/inference canceled or timed out')
                time.sleep(.05)
            if self.child.returncode:
                stage='MTC planning' if 'graspnet_pick_plan' in ' '.join(argv) else 'Camera/inference'
                raise RuntimeError(f'{stage} failed; see {self.run_dir / "worker.log"}')
            self.child=None
    def capture(self,index,infer=True,return_home=False,defer_analysis=False,*,publish_raw=True):
        self.clear_candidates();folder=self.run_dir/f'view-{index}';python=str(self.a.runtime/'venv/bin/python')
        try:
            check_surface_work(self)
            self.subprocess(scan_motion.capture_command(ROOT,python,self.side,self.a.status,folder),25)
            check_surface_work(self)
            if publish_raw:
                self.publish_capture(folder)
        finally:
            if return_home:self.return_scan_home()
        if defer_analysis:return folder
        self.add_capture(folder,index)
        if infer:self.infer_fused()
        return folder
    def publish_capture(self,folder,*,target_mask=None,world_camera=None):
        # Show measured color points immediately, before any learned inference.
        data=np.load(folder/'rgbd.npz');meta=json.loads((folder/'metadata.json').read_text())
        if world_camera is not None:
            meta={**meta,'world_camera':np.asarray(world_camera).tolist()}
        elif target_mask is None and getattr(self,'direct_platen_pick',False) is not True:
            meta=register_capture(data['xyz'],data['color'],data['mask'],meta,self.region)
        valid=data['mask'];xyz=data['xyz'][valid];rgb=data['color'][valid]
        target=np.zeros(len(xyz),bool) if target_mask is None else target_mask[valid]
        points,colors,target=fuse_clouds([dict(xyz=xyz,color=rgb,target=target,world_camera=np.array(meta['world_camera']))])
        with self.publish_lock:
            self.scene_points=points.tolist();self.scene_colors=(colors/255.).tolist();self.scene_target=target.tolist()
            self.cloud_source={'folder':str(folder.resolve()),'frame':meta.get('frame'),'time':meta.get('time')}
            self.specimen_world=None;self.attached_visual=None;save_display(self)
        self.detail='RGB-D captured; raw cloud available'
        self.log('CAPTURE_READY',source=str(folder),points=len(points));self.publish()
    def go_home(self,op):
        sides={'home_left':('left',),'home_right':('right',),'home_both':('left','right')}
        if op not in sides:raise ValueError('Unknown home selection')
        completed=[];started_at=time.time()
        for side in sides[op]:
            _,q=self.state(True)
            error=max(abs(q[f'{side}_joint{i}']) for i in range(1,7))
            if not math.isfinite(error):
                raise RuntimeError(f'{side} home feedback is invalid')
            if error>math.radians(3):
                self.return_scan_home(side=side)
                _,q=self.state(True)
                error=max(abs(q[f'{side}_joint{i}']) for i in range(1,7))
            self.log('MANUAL_HOME_MEASURED',side=side,max_error_deg=math.degrees(error))
            if not math.isfinite(error) or error>math.radians(3):
                raise RuntimeError(f'{side} home not reached within 3 degrees ({math.degrees(error):.2f} deg)')
            completed.append(side)
            self.home_completion={'started_at':started_at,'completed_at':time.time(),'sides':completed.copy(),'recovery_attempt_id':getattr(self,'recovery_attempt_id',None)}
            self.publish()
        self.phase='HOME_DONE';self.detail='Home reached: '+', '.join(sides[op])+'. Gripper and torque retained.'
    def return_scan_home(self,side=None,*,checked_home=None):
        # Use the same checked MoveGroup path and sole motor owner. Never reset
        # faults or move after Stop / unconfirmed execution to force a return.
        if self.stop_event.is_set():raise RuntimeError('Canceled; home return not started')
        if self.moving:raise RuntimeError('Motion not confirmed stopped; home return not started')
        side=side or self.side
        if side not in ('left','right'):raise ValueError('Unknown home arm')
        other='right' if side=='left' else 'left'
        _,q=self.state(True);unchanged={k:v for k,v in q.items() if k.startswith(other+'_')}
        import home_motion
        home=home_motion.home_request(side)
        self.phase='RETURN_HOME';self.detail=f'Returning {side} arm home with collision checks';self.publish()
        self.log('HOME_RETURN_START',side=side)
        try:
            if checked_home is not None:
                from grasp_pick import run_platen_segment
                if side != 'left' or side != self.side:
                    raise RuntimeError('Invalid platen return arm')
                run_platen_segment(self,checked_home)
            else:
                home_motion.execute(self,home,unchanged,side)
        except home_motion.NoHomeSeparation:
            if checked_home is not None or side != self.side or self.stop_event.is_set() or self.moving:
                raise
            # Recheck the complete scene in MTC. A placed box may just touch
            # the tabletop. All penetrating and arm contacts remain checked.
            from graspnet_mtc_pick import plan_segments
            self.pick_right = unchanged
            _, (path,) = plan_segments(self, "home")
            self.pick_run_trajectory(path, settle=False)
        getattr(self, 'settle_handoff', self.settle)(unchanged)
        _,self.inference_reference=self.state(True)
        self.log('HOME_RETURN_DONE',side=side)
    def add_capture(self,folder,index,estimate_pose=True):
        backend = _mtc_vision_backend.get() or grasp_backend(self)
        data=np.load(folder/'rgbd.npz');meta=json.loads((folder/'metadata.json').read_text())
        direct = getattr(self, 'direct_platen_pick', False) is True and backend == 'graspnet'
        if direct:
            meta=register_capture(data['xyz'],data['color'],data['mask'],meta,self.region,platen_rim=True)
            # The release-coordinate fallback uses this same registered view
            # even if grasp assignment fails before register_platen_grasps.
            (folder/'registered-metadata.json').write_text(json.dumps(meta,indent=2))
        else:
            meta=register_capture(data['xyz'],data['color'],data['mask'],meta,self.region)
            (folder/'registered-metadata.json').write_text(json.dumps(meta,indent=2))
            self.log('TABLE_REGISTRATION',view=index,**meta['table_registration'])
        yolo_candidates=[];specimen_model=None
        if backend in ('yolo_obb','yolo_foundationpose'):
            # Save the current dragged ROI, not the last manually saved ROI.
            roi=self.run_dir/'yolo-region.json';roi.write_text(json.dumps({'region':self.region.dump()}))
            output=folder/'yolo'
            self.subprocess([str(self.a.yolo_runtime/'venv/bin/python'),str(ROOT/'tools/yolo_grasp_infer.py'),
                '--capture',str(folder),'--output',str(output),'--upstream',str(self.a.yolo_upstream),
                '--config',str(self.a.yolo_config),'--region',str(roi)],90)
            detected=json.loads((output/'detection.json').read_text());mask=np.load(output/'target-mask.npy')
            if backend=='yolo_obb' and detected['detected']:
                yolo_candidates=json.loads((output/'candidates.json').read_text())
            elif backend=='yolo_foundationpose' and detected['detected'] and estimate_pose:
                self.phase='FOUNDATIONPOSE';self.detail='Estimating STL pose from this RGB-D capture'
                fp=self.run_dir/f'foundationpose-view-{index}'
                self.subprocess([str(self.a.foundation_runtime/'venv/bin/python'),str(ROOT/'tools/foundationpose_infer.py'),
                    '--capture',str(folder),'--mask',str(output/'target-mask.npy'),'--output',str(fp),
                    '--upstream',str(self.a.foundation_runtime/'FoundationPose'),
                    '--config',str(self.a.foundation_config),'--region',str(roi)],120)
                from rebot_vr_mock.foundation_grasp import load_result
                result=load_result(fp/'result.json',folder)
                specimen_model=result['geometry'];yolo_candidates=json.loads((fp/'candidates.json').read_text())
                self.log('FOUNDATIONPOSE',view=index,result=str(fp/'result.json'),object_world=result['object_world'],
                    depth_coverage=result['target_depth_coverage_within_5mm'],depth_residual_mm=result['overlapping_depth_residual_mm'])
        elif _mtc_vision_backend.get() == 'graspnet' and self.region.surface in ('printer_left', 'printer_right'):
            from printer_graspnet import target_mask
            bed = np.eye(4)
            bed[:2, :2] = self.region.rotation()
            bed[:3, 3] = (self.region.x, self.region.y, self.region.z)
            mask, _ = target_mask(data['xyz'], data['mask'], np.asarray(meta['world_camera']), bed,
                                  rgb=data['color'] if 'color' in data.files else None)
            detected = dict(detected=True, detector='printer_bed_depth', pixels=int(mask.sum()))
        elif direct:
            from printer_graspnet import target_mask
            # Same RGB-D silhouette and lattice completion as a printer, but
            # on the measured circular platen rather than a rectangular bed.
            camera=np.asarray(meta['world_camera'])
            surface=np.eye(4)
            surface[:3,3]=[self.region.x,self.region.y,self.region.z]
            points=data['xyz'] @ camera[:3,:3].T + camera[:3,3]
            inside=data['mask'] & self.region.contains_xy(points)
            mask,_=target_mask(data['xyz'],inside,camera,surface,rgb=data['color'])
            detected=dict(detector='platen_rgb_depth',pixels=int(mask.sum()))
        else:
            detected=detect_specimen(data['color'],data['xyz'],np.array(meta['world_camera']),self.region,
                                     require_unique=self.region.surface is not None)
            mask=detected.pop('mask')
        if getattr(self.region,'surface',None) is not None:
            # Apply the same support to every backend's selected pixels, before fusion.
            world=np.asarray(meta['world_camera'])
            mask=mask & self.region.contains(data['xyz']@world[:3,:3].T+world[:3,3])
            check_surface_work(self)
        if mask.dtype!=np.bool_ or mask.shape!=data['mask'].shape:raise ValueError('Invalid detector mask')
        np.save(folder/'target-mask.npy',mask);(folder/'detection.json').write_text(json.dumps(detected,indent=2));self.log('DETECTION',view=index,**detected)
        valid=data['mask']
        self.capture_frames.append(dict(xyz=data['xyz'][valid],color=data['color'][valid],target=mask[valid],world_camera=np.array(meta['world_camera']),meta=meta,source=str(folder),detection=detected,yolo_candidates=yolo_candidates,specimen_model=specimen_model))
        self.fused=fuse_clouds(self.capture_frames)
        xyz,rgb,target=self.fused
        with self.publish_lock:
            self.scene_points=xyz.tolist();self.scene_colors=(rgb/255.).tolist();self.scene_target=target.tolist()
            self.cloud_source={'folder':str(folder.resolve()),'frame':meta.get('frame'),'time':meta.get('time')}
            self.specimen_world=None;save_display(self)
        self.detail=f'{len(self.capture_frames)} views fused; {int(target.sum())} target points'
        self.log('FUSION',views=len(self.capture_frames),target_points=int(target.sum()),background_points=int((~target).sum()))
    def infer_fused(self, *, yaw_samples=1, sample_tilts=False, apply_scene=True):
        vision_backend = _mtc_vision_backend.get()
        backend = vision_backend or grasp_backend(self)
        self.specimen_model=None
        self.candidate_backend = None
        if not self.capture_frames:raise RuntimeError('No captured views')
        xyz,rgb,mask=self.fused;meta=dict(self.capture_frames[-1]['meta']);w=np.array(meta['world_camera'])
        folder=self.run_dir/'fused';folder.mkdir(exist_ok=True)
        np.savez_compressed(folder/'world-cloud.npz',xyz=xyz,color=rgb,target=mask)
        # Display decimation must not remove collision geometry used by inference.
        raw_world=np.concatenate([f['xyz']@f['world_camera'][:3,:3].T+f['world_camera'][:3,3] for f in self.capture_frames])
        raw_color=np.concatenate([f['color'] for f in self.capture_frames]);raw_target=np.concatenate([f['target'] for f in self.capture_frames])
        np.savez_compressed(folder/'rgbd.npz',xyz=world_to_camera(raw_world,w).astype(np.float32),color=raw_color,mask=np.ones(len(raw_world),bool))
        np.save(folder/'target-mask.npy',raw_target)
        meta.update(fusion_views=len(self.capture_frames),source_views=[f['source'] for f in self.capture_frames],target_voxel_m=.0004,background_voxel_m=.008,registration=meta.get('table_registration',{}).get('method',meta.get('registration',TABLE_REGISTRATION)))
        # Camera transforms keep the capture joints. Candidate preview freshness
        # uses the separately measured pose after the deliberate home return.
        reference=getattr(self,'inference_reference',None) or meta['joints']
        meta['planning_reference_joints']=reference
        (folder/'metadata.json').write_text(json.dumps(meta,indent=2))
        direct = getattr(self, 'direct_platen_pick', False) is True and backend == 'graspnet'
        if int(mask.sum())<45:
            self.phase='NOT_FOUND';self.detail=f'No specimen detected ({backend})';self.candidates=[];return
        if backend in ('yolo_obb','yolo_foundationpose'):
            # Official OBB poses already identify the TCP. Do not run them
            # through GraspNet's translation-to-fingertip correction.
            # Select one detection/view, then retain its approach alternatives.
            # Sorting all poses and taking [:1] discards every reachable variant.
            batches=[frame for frame in self.capture_frames if frame['yolo_candidates']]
            selected=max(batches,key=lambda frame:frame['yolo_candidates'][0]['grasp'][0]) if batches else None
            candidates=selected['yolo_candidates'] if selected else []
            multi=getattr(self,'multiview_result',None)
            if backend=='yolo_foundationpose' and multi:
                candidates=self.multiview_candidates
            if backend=='yolo_foundationpose' and candidates:
                self.specimen_model=multi['geometry'] if multi else selected['specimen_model']
                if vision_backend is None and apply_scene:
                    self.pick_world_object()
                (folder/'foundationpose-geometry.json').write_text(json.dumps(self.specimen_model,indent=2))
            self.candidates=[(np.array(c['grasp']),np.array(c['target']),np.array(c['pre']),reference) for c in candidates]
            (folder/'yolo-candidates.json').write_text(json.dumps(candidates,indent=2))
        else:
            self.phase='INFER';self.detail=f'GraspNet on {len(self.capture_frames)} fused views'
            python=str(self.a.runtime/'venv/bin/python')
            args = [python, str(ROOT/'tools/graspnet_infer.py'), '--runtime', str(self.a.runtime), '--capture', str(folder)]
            if direct:
                yaw_samples, sample_tilts = 12, True
            args.extend(['--target-mask', str(folder/'target-mask.npy')])
            if yaw_samples != 1:
                args.extend(['--yaw-samples', str(yaw_samples)])
            if sample_tilts:
                args.append('--sample-tilts')
            self.subprocess(args, 90)
            self.candidates=[]
            grasps=np.load(folder/'grasps.npy')
            if direct and len(grasps):
                grasps,w=register_platen_grasps(self, folder, meta, grasps, registered=meta)
            for g in grasps:
                try:
                    target,pre=grasp_targets(g,w,.08)
                except ValueError:
                    if not direct:raise
                    continue
                self.candidates.append((g,target,pre,reference))
        region = getattr(self,'region',None)
        if region is not None and region.surface is not None:
            self.candidates = [c for c in self.candidates if region.contains(c[1][:3,3]) and region.approach_clear(c[1],c[2])]
            check_surface_work(self)
        if self.candidates:
            self.candidate_backend = backend
        for i,(g,target,pre,joints) in enumerate(self.candidates):
            # Limit RViz clutter, not the collision-checked pick candidates.
            if i!=getattr(self,'display_candidate',0):continue
            im=InteractiveMarker();im.header.frame_id='world';im.name=f'grasp_{i}';im.description='';im.pose=pose(target);im.scale=.04
            c=InteractiveMarkerControl();c.always_visible=True;c.interaction_mode=InteractiveMarkerControl.MENU
            m=Marker();m.type=Marker.SPHERE;m.pose.orientation.w=1.;m.scale.x=m.scale.y=m.scale.z=.008;m.color.g=1.;m.color.a=1.;c.markers=[m];im.controls=[c]
            self.server.insert(im);menu=MenuHandler();menu.insert('Plan pregrasp ONLY (NO EXECUTE)',callback=lambda f,i=i:self.candidate_plan(i));menu.apply(self.server,im.name)
            if not hasattr(self,'candidate_menus'):self.candidate_menus=[]
            self.candidate_menus.append(menu)
        self.server.applyChanges();self.phase='FOUND' if self.candidates else 'FOUND_NO_GRASP'
        self.detail=('No GraspNet candidates' if direct and not self.candidates else
                     f'{len(self.candidates)} candidates; supporting plane registered; XY/yaw uncalibrated')
        return True
    def candidate_plan(self,index):
        with self.lock:
            if self.busy or index>=len(self.candidates):return
            named = getattr(getattr(self,'region',None),'surface',None) is not None
            try:
                if named:self.require_current_surface()
                g,t,pre,q=self.candidates[index]
                _,now=self.state()
                if any(abs(now[k]-v)>.02 for k,v in q.items()):raise RuntimeError('Robot moved since capture; recapture')
            except Exception as e:self.detail=str(e);return
            self.busy=True;self.guard_surface=named;self.stop_event.clear()
        backend = getattr(self, 'candidate_backend', None) or grasp_backend(self)
        def work():
            try:
                if named:self.check_pick_surface_scene()
                options=enumerate(self.candidates) if backend in ('yolo_obb','yolo_foundationpose') else [(index,self.candidates[index])]
                for chosen,(_,target,approach,_) in options:
                    if self.stop_event.is_set():raise RuntimeError('Canceled')
                    if backend in ('yolo_obb','yolo_foundationpose') and not self.pick_candidate_reachable(target,approach,joints=now):continue
                    r=self.preview_one(approach)
                    self.log('CANDIDATE_PLAN',index=chosen,code=r.error_code.val)
                    if r.error_code.val!=1 or not r.trajectory.joint_trajectory.points:continue
                    select_planned_grasp(self,chosen,target)
                    self.add_path(r);self.paths.publish(DisplayTrajectory(model_id='dual_rebot_rs',trajectory_start=r.trajectory_start,trajectory=[r.trajectory]))
                    self.detail=f'Candidate #{chosen} pregrasp planned; NOT executed';return
                self.detail='No reachable pregrasp; NOT executed'
            except Exception as e:self.detail=str(e)
            finally:self.guard_surface=False;self.busy=False
        self.worker=threading.Thread(target=work,daemon=True);self.worker.start()
    def add_path(self,r):
        q=dict(zip(r.trajectory_start.joint_state.name,r.trajectory_start.joint_state.position));points=[]
        trajectory=r.trajectory.joint_trajectory
        for point in trajectory.points[::max(1,len(trajectory.points)//80)]:
            q.update(zip(trajectory.joint_names,point.positions));points.append(fk(self.model,q)[self.side+'_tcp'][:3,3].tolist())
        self.preview_paths.append(points)
    def log(self,event,**data):
        if hasattr(self,'run_dir'):
            with open(self.run_dir/'events.jsonl','a') as f:f.write(json.dumps({'timestamp':time.time(),'event':event,**data})+'\n')
    def search_tick(self):
        with self.lock:
            if not self.busy and not self.recovery_required and not getattr(self,'recovery_attempt_id',None):
                self.camera_controls.recover_arrivals()
        self.refresh_search_surface()
        self.publish()
    def publish(self):
        with self.publish_lock:self._publish()
    def _publish(self):
        status={'arm':self.side,'grasp_backend':grasp_backend(self),'phase':self.phase,'detail':self.detail,'busy':self.busy,'recovery_required':self.recovery_required,'worker_pid':os.getpid(),'timestamp':time.time(),'region':self.region.dump(),'reachable':[r['index'] for r in self.reports if r['reachable']],'candidates':len(self.candidates),'calibrated':False,'grasp_execution_enabled':True}
        if getattr(self, 'alignment', None):
            status['alignment'] = self.alignment.copy()
            if self.alignment['status'] == 'capturing':
                status['alignment'].update(message=self.detail, phase=self.phase)
        status['region_revision']=getattr(self,'surface_revision',None)
        status['region_error']=getattr(self,'surface_error',None)
        if hasattr(self, 'models'):
            status['models'] = self.models.status()
        if getattr(self, 'pick_planner', None) is not None:
            status['pick_planner'] = self.pick_planner.status()
        if hasattr(self, 'camera_controls'):
            status['camera_status'] = self.camera_controls.status(getattr(self,'wrist_capture',None),
                                                                    self.side if self.busy else None)
        tracking=self.specimen_tracking()
        status['specimen_tracking']=tracking
        live_cloud=tracking['state']=='searching'
        status['cloud_attached']=tracking['link'] is not None
        status['d555_tracking_enabled']=live_cloud
        status['cloud_source']=getattr(self,'cloud_source',None)
        status['verification']=getattr(self,'verification',None)
        status['home_completion']=getattr(self,'home_completion',{})
        status['grasp_goal_side']=getattr(self,'grasp_goal_side',None) if self.busy else None
        transfer = {key: value for key, value in self.mtc_transfer.items() if key != 'mtc'}
        if transfer['busy']:
            transfer.update(phase=self.phase, detail=self.detail)
        status['mtc_transfer'] = transfer
        status['placement_point_m']=self.place_point.tolist()
        status['placement_up_face']=self.place_face
        self.state_pub.publish(String(data=json.dumps(status)))
        self.a.output.mkdir(parents=True,exist_ok=True);tmp=self.a.output/'status.tmp';tmp.write_text(json.dumps(status,indent=2));tmp.replace(self.a.output/'status.json')
        # Keep the status heartbeat alive, but do not delete/rebuild static scan
        # geometry every tick. Compare values (not list identity) so in-place
        # edits, attachment frames, colors and candidate changes still redraw.
        backend = getattr(self, 'candidate_backend', None) or grasp_backend(self)
        # Retain the full capture for inference; only serialize/render the
        # segmented specimen. D555 already supplies its own specimen-only layer.
        cloud_frame='world';cloud_locked=self.attached_visual is not None
        if cloud_locked:
            cloud_frame,points,colors=self.attached_visual
            samples=list(zip(points,colors))
        elif live_cloud:
            samples=[]
        else:
            samples=[(p,c) for p,c,target in zip(self.scene_points,self.scene_colors,self.scene_target) if target]
        visible_grasp=displayed_grasp(self)
        visual_key=json.dumps((self.reports,cloud_frame,cloud_locked,samples,
            self.preview_paths,visible_grasp,live_cloud,backend),
            default=lambda value:value.tolist(),separators=(',',':'))
        if visual_key==getattr(self,'_published_visual_key',None):return
        arr=MarkerArray();clear=Marker();clear.action=Marker.DELETEALL;arr.markers.append(clear)
        for report in list(self.reports):
            if not report['reachable']:continue
            i=report['index'];cam=np.array(report['camera'])
            m=Marker();m.header.frame_id='world';m.ns='views';m.id=i;m.type=Marker.ARROW;m.pose.orientation.w=1.;m.points=[Point(x=float(cam[0,3]),y=float(cam[1,3]),z=float(cam[2,3])),Point(x=float(cam[0,3]+.06*cam[0,2]),y=float(cam[1,3]+.06*cam[1,2]),z=float(cam[2,3]+.06*cam[2,2]))];m.scale=Vector3(x=.004,y=.01,z=.01);m.color.a=.8
            report=next((r for r in self.reports if r['index']==i),None);m.color.g=1. if report and report['reachable'] else .4;m.color.r=1. if report and not report['reachable'] else .1;m.color.b=.8;arr.markers.append(m)
        if samples:
            m=Marker();m.header.frame_id=cloud_frame;m.ns='specimen_cloud';m.id=0;m.type=Marker.POINTS;m.pose.orientation.w=1.;m.scale.x=m.scale.y=.0006;m.color.a=1.
            m.frame_locked=cloud_locked
            m.points=[Point(x=float(p[0]),y=float(p[1]),z=float(p[2])) for p,c in samples];m.colors=[ColorRGBA(r=float(c[0]),g=float(c[1]),b=float(c[2]),a=1.) for p,c in samples];arr.markers.append(m)
        for i,path in enumerate(list(self.preview_paths)):
            m=Marker();m.header.frame_id='world';m.ns='preview_paths';m.id=i;m.type=Marker.LINE_STRIP;m.pose.orientation.w=1.;m.scale.x=.003;m.color.g=.8;m.color.b=1.;m.color.a=.8;m.points=[Point(x=float(x),y=float(y),z=float(z)) for x,y,z in path];arr.markers.append(m)
        if visible_grasp is not None:
            i,t,width,depth,planned=visible_grasp
            m=Marker();m.header.frame_id='world';m.ns='grasps';m.id=i;m.type=Marker.LINE_LIST;m.pose.orientation.w=1.;m.scale.x=.0015;m.color.g=1.;m.color.a=1.
            if not planned:m.color.r=1.;m.color.g=.65
            p=grasp_lines(t,width,depth)
            m.points=[Point(x=float(x),y=float(y),z=float(z)) for x,y,z in p];arr.markers.append(m)
        static_ids={(m.ns,m.id) for m in arr.markers if m.action==Marker.ADD}
        if live_cloud and hasattr(self,'_static_marker_ids'):
            # The D555 writer refreshes its own namespace on this RViz display.
            # Changing a static layer must not erase the current tracking frame.
            arr.markers.pop(0)
            for ns,index in sorted(self._static_marker_ids-static_ids):
                arr.markers.append(Marker(ns=ns,id=index,action=Marker.DELETE))
        self.pub.publish(arr)
        self._static_marker_ids=static_ids
        # The transient-local publisher retains this scene for RViz reconnects.
        # Cache only after publish succeeds so an unsuccessful send is retried.
        self._published_visual_key=visual_key

def main():
    p=argparse.ArgumentParser();p.add_argument('--arm',choices=['left','right'],default='left');p.add_argument('--status',type=Path,required=True);p.add_argument('--runtime',type=Path,required=True);p.add_argument('--region',type=Path,help='Explicit search region, overriding the last selected surface');p.add_argument('--output',type=Path,default=ROOT/'.runtime/grasp-search');p.add_argument('--replay-capture',type=Path,nargs='+',help='Display and infer saved RGB-D only; no motor or camera access')
    p.add_argument('--grasp-backend',choices=['yolo_obb','yolo_foundationpose','graspnet'],default='yolo_foundationpose')
    p.add_argument('--no-preload', action='store_true', help='Start with all models unloaded for individual loading')
    p.add_argument('--yolo-runtime',type=Path);p.add_argument('--yolo-upstream',type=Path)
    p.add_argument('--yolo-config',type=Path,default=ROOT/'config/yolo-grasp.json')
    p.add_argument('--stl-library',type=Path,default=ROOT/'.runtime/task-console/stls')
    p.add_argument('--foundation-runtime',type=Path)
    p.add_argument('--foundation-config',type=Path,default=ROOT/'config/foundationpose.json');a=p.parse_args()
    a.use_saved_surface = a.region is None and not a.replay_capture
    a.region = a.region or ROOT/'config/search-region.json'
    if a.no_preload and a.replay_capture:
        p.error('--replay-capture requires startup model loading')
    a.yolo_runtime=a.yolo_runtime or a.runtime.parent/'yolo-grasp'
    a.yolo_upstream=a.yolo_upstream or a.runtime.parent/'seeed-yolo-grasp'
    a.foundation_runtime=a.foundation_runtime or a.runtime.parent/'foundationpose-spike'
    if os.environ.get('ROS_DOMAIN_ID')!='73':raise RuntimeError('Search uses physical planning domain 73; no other graph allowed')
    import fcntl
    a.output.mkdir(parents=True,exist_ok=True);lock=open(a.output/'owner.lock','w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    rclpy.init();n=Search(a);ex=MultiThreadedExecutor(num_threads=3);ex.add_node(n)
    n.pick_planner = None if a.replay_capture else PickPlannerWorker(a.output/'pick-planner.log')
    def preload_planner():
        # Recover a dead worker during idle time, not on the next exposure.
        # Do not poll MoveIt, touch hardware, or reload a healthy worker.
        planner = n.pick_planner
        delay = 2.
        while not planner.closing.is_set():
            status = planner.status()
            if not n.busy and status['state'] in ('unloaded', 'failed'):
                try:
                    planner.warm()
                except InterruptedError:
                    break
                except Exception as exc:
                    n.get_logger().error(f'MoveIt planner preload failed: {exc}')
                    delay = min(60., delay * 2)
                else:
                    delay = 2.
            elif not n.busy and status['ready'] and status['curobo']['state'] == 'unavailable':
                planner.retry_gpu()
            planner.closing.wait(delay)
    planner_loader = None
    if n.pick_planner is not None and not a.no_preload:
        planner_loader = threading.Thread(target=preload_planner, name='pick-planner-preload', daemon=True)
        planner_loader.start()
    def preload():
        if a.no_preload:
            return
        try:
            n.control_models('load')
        except Exception as exc:
            n.get_logger().error(f'Model preload failed: {exc}')
            return
        if a.replay_capture and not n.models.closing.is_set():
            with n.lock:
                n.busy=True;n.worker=threading.Thread(target=n.run,args=('replay',),daemon=True);n.worker.start()
    loader = threading.Thread(target=preload, name='grasp-model-preload', daemon=True)
    loader.start()
    try:ex.spin()
    except KeyboardInterrupt:pass
    finally:
        from grasp_lifecycle import merge_owned, search_owned, shutdown_search
        owned=search_owned(n)
        errors=shutdown_search(n,ex,rclpy,(planner_loader,loader))
        owned=merge_owned(owned,search_owned(n))
        report=dict(worker_pid=os.getpid(),timestamp=time.time(),errors=errors,owned=owned)
        temp=a.output/'shutdown.tmp';temp.write_text(json.dumps(report,indent=2));temp.replace(a.output/'shutdown.json')
        if errors:raise RuntimeError('Search cleanup incomplete: '+'; '.join(errors))
if __name__=='__main__':main()
