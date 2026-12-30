"""Frame conversion and local Cartesian contact grid for the installed fingertip meshes."""
from functools import lru_cache
import json
import math
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation

from rebot_vr_mock.grasp_geometry import fk
from rebot_vr_mock.gripper_assets import AssetConfig, collision_mesh
from rebot_vr_mock.workcell import data_root
from grasp_search_surfaces import BED_CENTER_Y, BED_SIZE, load_bed_kinematics
from force_control import command_travel, force_projection, search_travel


def _housing_vertices(part):
    data = (data_root()/'vendor/RS/meshes/visual'/(part+'.STL')).read_bytes()
    count = int.from_bytes(data[80:84], 'little')
    return np.ndarray((count,3,3), dtype='<f4', buffer=data, offset=96,
                      strides=(50,12,4)).reshape(-1,3).astype(float)


@lru_cache(maxsize=1)
def body_edge():
    """Endpoints of the lower cross edge on CNC7 in the fixed gripper_end/TCP frame."""
    vertices = _housing_vertices('cnc7')
    bottom = vertices[vertices[:,2] < vertices[:,2].min()+1.e-6]
    edge = bottom[bottom[:,0] < bottom[:,0].min()+1.e-6]
    return edge[[edge[:,1].argmin(),edge[:,1].argmax()]]


@lru_cache(maxsize=1)
def _motor_foot():
    vertices = _housing_vertices('motor_7')
    return np.unique(vertices[vertices[:,2] < body_edge()[0,2]],axis=0)


@lru_cache(maxsize=1)
def _motor_boxes():
    # Bin whole triangles, including all their vertices even across bin edges.
    tris = _housing_vertices('motor_7').reshape(-1, 3, 3)
    _, bins = np.unique(np.floor(tris.mean(1)/.005), axis=0, return_inverse=True)
    lo = np.full((int(bins.max())+1, 3), np.inf)
    hi = -lo
    np.minimum.at(lo, bins.ravel(), tris.min(1))
    np.maximum.at(hi, bins.ravel(), tris.max(1))
    return (lo+hi)/2, (hi-lo)/2


@lru_cache(maxsize=1)
def _bed_bounds():
    triangles = _bed_triangles()
    lo, hi = triangles.min(1), triangles.max(1)
    order = lo[:,1].argsort()
    return lo[order], hi[order], lo.min(0), hi.max(0)


def motor_clear(tr, plane):
    # Work in the calibrated bed frame. A motor below the thin front tab
    # and a motor striking its edge have the same projection onto XY.
    centers, radii = _motor_boxes()
    c = centers @ tr[:3,:3].T + tr[:3,3]
    c[:,2] -= plane
    r = radii @ np.abs(tr[:3,:3].T)
    lower, upper = c-r, c+r
    lo, hi, minimum, maximum = _bed_bounds()
    mask = ((lower <= maximum) & (upper >= minimum)).all(axis=1)
    for a, b in zip(lower[mask], upper[mask]):
        n = np.searchsorted(lo[:,1], b[1], side='right')
        if np.any(((lo[:n] <= b) & (hi[:n] >= a)).all(axis=1)):
            return False
    return True


def housing_clear(tr,edge,low,high,*,plane=None):
    if plane is None:
        if np.max(_motor_foot() @ tr[1,:3] + tr[1,3]) >= BED_CENTER_Y - BED_SIZE/2 - .010:
            return False
    elif not motor_clear(tr,plane):
        return False
    xy = edge[:,:2]
    return not np.any(np.all((high >= xy.min(axis=0)) & (low <= xy.max(axis=0)),axis=1))


def support_tips(frames, side, orientation, surface='fingers'):
    if surface == 'body_edge':
        return body_edge()
    # The TCP is on the carriage assembly. Resolve the distal support vertex on
    # each installed finger rather than contacting with the bracket or camera.
    kind = AssetConfig().read()['arms'][side]
    tips = []
    for jaw in ('left','right'):
        transform = np.linalg.inv(frames[side+'_tcp']) @ frames[side+'_gripper_'+jaw]
        mesh,_ = collision_mesh(kind,jaw)
        vertices = mesh @ transform[:3,:3].T + transform[:3,3]
        tips.append(vertices[(vertices @ orientation[2]).argmin()])
    return np.asarray(tips)


def fingertip(frames, side, orientation, surface='fingers'):
    tips = support_tips(frames,side,orientation,surface)
    center = tips.mean(axis=0)
    # Pivot about the fingers. Keep the jaws centred in XY and use the
    # lower support vertex for Z even for unequal fingertip assets.
    return center + orientation[2] * ((tips-center) @ orientation[2]).min()


def bed_plane(printer, p):
    return printer[1] + p.get('bed_correction_mm', 0.) / 1000.


@lru_cache(maxsize=1)
def _bed_triangles():
    assets = Path(__file__).resolve().parents[1] / 'assets/ax4lab-scene'
    [key] = [part['key'] for part in json.loads((assets/'index.json').read_text())['printer']
             if part['group'] == 'bed_z']
    datum = load_bed_kinematics()
    surface = (datum['bed_zero_surface_height_mm'] - datum['packed_bed_down_mm']) / 1000.
    with np.load(assets/(key+'.npz')) as mesh:
        triangles = mesh['vertices'][mesh['faces']]
    triangles[:,:,2] -= surface
    return triangles


@lru_cache(maxsize=1)
def raised_bed_features():
    """XY bounds of the bed assembly protruding above the printable face."""
    triangles = _bed_triangles()
    features = triangles[triangles[:,:,2].max(axis=1) > 1e-6, :, :2]
    return features.min(axis=1), features.max(axis=1)


def within_bed_contact(model, joints, p, printer, contacts):
    """Resolve only nominal finger/bed contacts against the local calibrated top.

    The global scene stays unchanged. Mesh intersection depths from the nominal
    bed are not distances to the taught surface. Check both complete finger
    meshes, including their separation from raised hardware, in the bed frame.
    """
    if not printer or not contacts or not p.get('bed_correction_mm'):
        return False
    side = p['arm']
    bed = 'ax4lab_' + p['frame'] + '_bed_z'
    jaws = ('left', 'right')
    body = p.get('contact_surface') == 'body_edge'
    pairs = ([{bed, f'{side}_gripper_end'}] if body else
             [{bed, f'{side}_gripper_{jaw}_asset'} for jaw in jaws])
    if any({c.contact_body_1, c.contact_body_2} not in pairs for c in contacts):
        return False
    frames = fk(model, joints)
    local = np.linalg.inv(printer[0])
    kind = AssetConfig().read()['arms'][side]
    low, high = raised_bed_features()
    # The extra millimetre is available only for a measured, force-seeking
    # level stroke. Ordinary contact programs keep the original floor.
    tracked = p.get('tracking_mm') and p.get('level_sweep') and 'touchdown_mm_s' in p
    endpoint = max(-2. if tracked else -1., p['z_offset_mm'])
    # The servo limits measured motion to the physical endpoint. The
    # additional grid rows are commands for tracking error only.
    command_margin = command_travel(p) - p['travel_mm']
    floor = bed_plane(printer, p) + (endpoint-command_margin) / 1000.
    if body:
        # Only the fixed edge is a contact tool. Keep the rear motor foot
        # outside the front plate tab and the moving jaws above the bed.
        tr = local @ frames[side+'_gripper_end']
        edge = body_edge() @ tr[:3,:3].T + tr[:3,3]
        if edge[:,2].min() < floor-.00008:
            return False
        if not housing_clear(tr,edge,low,high,plane=bed_plane(printer,p)):
            return False
        floor = bed_plane(printer,p)
    for jaw in jaws:
        transform = local @ frames[side+'_gripper_'+jaw]
        mesh, _ = collision_mesh(kind, jaw)
        vertices = mesh @ transform[:3,:3].T + transform[:3,3]
        if vertices[:,2].min() < floor - .00008:
            return False
        xy = vertices[:,:2]
        if np.any(np.all((high >= xy.min(axis=0)) & (low <= xy.max(axis=0)), axis=1)):
            return False
    return True


def contact_frame(model, joints, p, printer=None):
    side = p['arm']
    frames = fk(model,joints)
    pose = frames[side+'_tcp'].copy()
    angle = math.radians(p.get('direction_deg',0.))
    basis = np.eye(3)
    tip = np.zeros(3)
    if printer is not None:
        body, height = printer[0], bed_plane(printer, p)
        surface = p.get('contact_surface','fingers')
        pitch = math.radians(p['pitch_deg']) * (-1 if surface == 'body_edge' else 1)
        c,s = math.cos(pitch),math.sin(pitch)
        basis = body[:3,:3]
        pose[:3,:3] = basis @ [[0.,-1.,0.],[c,0.,s],[-s,0.,c]]
        if p.get('displacement_mm'):
            # XYZ intrinsic tool offsets expressed as extrinsic bed-frame ZYX.
            pose[:3,:3] = basis @ Rotation.from_euler(
                'ZYX', [90.+p.get('yaw_deg',0.), -p['pitch_deg'], p.get('roll_deg',0.)],
                degrees=True).as_matrix()
        tip = fingertip(frames,side,pose[:3,:3],surface)
        point = body @ [p['x_mm']/1000-BED_SIZE/2, BED_CENTER_Y+p['y_mm']/1000-BED_SIZE/2,
                        height+(p['travel_mm']+p['z_offset_mm'])/1000,1.]
        pose[:3,3] = point[:3] - pose[:3,:3] @ tip
    elif p['frame'] == 'tool':
        basis = pose[:3,:3] @ np.array([[0.,0.,-1.],[1.,0.,0.],[0.,1.,0.]])
    normal = -basis[:,2]
    tangent = basis @ [math.cos(angle), math.sin(angle), 0.]
    return pose,tip,normal,tangent


def plan_grid(model,joints,p,tip,normal,tangent,check,*,depth_rows=None,jaw_rows=None,
              leveling=None,printer=None):
    """Continuous IK from the planned hover. Check grid samples against MoveIt."""
    side = p['arm']
    names = [f'{side}_joint{i}' for i in range(1,7)]
    axes = []
    for name in names:
        joint = model.find(f'joint[@name="{name}"]')
        axes.append((joint.find('child').get('link'),np.fromstring(joint.find('axis').get('xyz'),sep=' ')))
    def kinematics(q):
        frames = fk(model,dict(joints,**dict(zip(names,q))))
        tcp = frames[side+'_tcp']
        pos = tcp[:3,3]+tcp[:3,:3] @ tip
        w = np.array([frames[link][:3,:3] @ axis for link,axis in axes])
        r = np.array([pos-frames[link][:3,3] for link,axis in axes])
        return pos,tcp[:3,:3],np.column_stack((np.cross(w,r),w)).T
    q0 = np.array([joints[n] for n in names])
    start,orientation,_ = kinematics(q0)
    if jaw_rows is not None:
        left,right = support_tips(fk(model,joints),side,orientation,p.get('contact_surface','fingers'))
        # Half the difference of the two translational Jacobians is the
        # angular Jacobian crossed with this lever. The grid holds pitch.
        lever = orientation @ (left-right) * .5
        if leveling is not None:
            # Rotate about the contact midpoint, not about the TCP. The row
            # measures half the signed depth difference in millimetres.
            axis = np.cross(lever, normal)
            radius = np.linalg.norm(axis)
            if radius > .001:
                leveling.update(bias_mm=float(1000. * lever @ normal), delta=[])
                twist = np.r_[np.zeros(3), axis/radius * math.radians(1.)]
    if p.get('displacement_mm'):
        bed_frame,plane = printer[0],bed_plane(printer,p)
    travel = command_travel(p)
    depths = np.linspace(0.,travel,1+math.ceil(travel/1.5))
    reserve = p.get('press_mm', 0.) and leveling is not None and 'delta' in leveling
    length = p.get('stroke_mm',0.)
    grid, projections = [],[]
    checked_depths = []
    for x in np.linspace(0.,length,1+math.ceil(length/2)):
        q = grid[-1][0].copy() if grid else q0.copy()
        row,project = [],[]
        if depth_rows is not None:
            depth_rows.append([])
        if jaw_rows is not None:
            jaw_rows.append([])
        if leveling:
            leveling['delta'].append([])
        for index,z in enumerate(depths):
            goal = start + (x*tangent+z*normal)/1000
            for _ in range(6):
                pos,R,J = kinematics(q)
                error = np.r_[goal-pos,Rotation.from_matrix(orientation @ R.T).as_rotvec()]
                if np.linalg.norm(error) < .00001:
                    break
                q += np.linalg.lstsq(J,error,rcond=1.e-5)[0]
            else:
                raise ValueError('Cannot follow contact stroke at this pitch')
            values = dict(zip(names,q.tolist()))
            # A restriction on this cross-section does not truncate unrelated
            # sections of the stroke. Never append a colliding configuration.
            if p.get('displacement_mm'):
                # The only planned bed contact is the fixed edge, not the motor.
                local = np.linalg.inv(bed_frame) @ fk(model,dict(joints,**values))[side+'_gripper_end']
                if not motor_clear(local, plane):
                    raise ValueError('Gripper motor intersects the plate tab')
            if reserve and index and depths[index-1] >= search_travel(p):
                if check(values, optional=True) is False:
                    break
            else:
                check(values)
            row.append(q.copy())
            project.append(force_projection(J[:3],normal))
            if depth_rows is not None:
                # mm of motion towards the surface per radian of tracking error.
                depth_rows[-1].append((1000. * normal @ J[:3]).tolist())
            if jaw_rows is not None:
                jaw_rows[-1].append((1000. * np.cross(lever,normal) @ J[3:]).tolist())
            if leveling:
                # Leave hover/handoff and both hard depth endpoints unchanged.
                # Check the two bounded roll extremes during planning, never
                # invoke MoveIt from the force loop.
                delta = np.zeros(6)
                if 0 < z < travel:
                    turn = np.linalg.lstsq(J, twist, rcond=1.e-5)[0]
                    if np.linalg.norm(J @ turn - twist) < 1.e-5:
                        delta = turn * min(1., .02 / max(abs(turn)), z/4., (travel-z)/4.)
                        for candidate in (q-delta, q+delta):
                            if check(dict(zip(names,candidate.tolist())), optional=True) is False:
                                delta[:] = 0.
                                break
                leveling['delta'][-1].append(delta.tolist())
        grid.append(row)
        projections.append(project)
        checked_depths.append(float(depths[len(row)-1]))
    if min(checked_depths) < travel:
        # Rectangular storage for the servo. Pad only with the last valid
        # sample. The servo uses the two local rows for interpolation.
        width = max(map(len,grid))
        leveling['grid_travel_mm'] = max(checked_depths)
        leveling['checked_depths_mm'] = checked_depths
        for row in leveling['delta']:
            row[-1] = [0.] * 6
        for rows in (grid, projections, depth_rows, jaw_rows, leveling['delta']):
            for row in rows:
                row.extend([row[-1]] * (width-len(row)))
    return np.array(grid).tolist(), np.array(projections).tolist()
