"""Level a held box face onto a world XYZ support point; no ROS or motor IO."""
import numpy as np
from .foundation_grasp import model_geometry


TOUCHDOWN_MARGIN_M = .0005
TOUCHDOWN_TRAVEL_M = .006


def validate_point(point, *, support_radius=None, support=None):
    p=np.asarray(point,float)
    if p.shape!=(3,) or not np.isfinite(p).all():raise ValueError('Placement XYZ must be finite metres')
    if support_radius is not None and not (np.isfinite(support_radius) and support_radius > 0):
        raise ValueError('Invalid placement support radius')
    if support is not None:
        if not support.contains_xy(p) or abs(p[2]-support.z)>1e-6:
            raise ValueError('Placement point is outside the registered support plane')
    elif support_radius is None and (not 0<=p[0]<=.9 or not -.45<=p[1]<=.45 or p[2]<0):
        raise ValueError('Placement point must be over the table, Z >= 0')
    return p.copy()


def support_contains(support, points, margin=0.):
    local=(np.asarray(points)[...,:2]-[support.x,support.y])@support.rotation()
    half=np.asarray(support.dimensions)/2-margin
    if support.circle:
        return bool(np.all(np.linalg.norm(local,axis=-1)<=half[0]))
    return bool(np.all(np.abs(local)<=half))


def placement_targets(tcp_box,reference_world,dimensions,point,yaw=0.,up_face=None,*,support_radius=None,pre_height=.055,support=None,release_clearance=TOUCHDOWN_MARGIN_M):
    point=validate_point(point,support_radius=support_radius,support=support);dims=np.asarray(dimensions,float)
    if dims.shape!=(3,):raise ValueError('Expected three box dimensions')
    bounds=np.array([-dims/2,dims/2])
    relative=np.array(model_geometry(tcp_box,bounds,margin_m=0.)['object_world'])
    reference=np.array(model_geometry(reference_world,bounds,margin_m=0.)['object_world'])
    if not np.isfinite(yaw):raise ValueError('Invalid placement yaw')
    if not np.isfinite(release_clearance) or release_clearance < 0:raise ValueError('Invalid release clearance')
    if up_face is not None:
        from .placement_selection import face_number
        from .bimanual_reorient import face_rotation
        face=face_number(up_face);axis=(face-1)//2;sign=1 if face%2 else -1
        level=face_rotation(face,yaw)
    else:
        # Retain the face that was against the table when captured, even after the
        # robot has returned home and changed the held object's world orientation.
        rotation=reference[:3,:3];axis=int(np.argmax(abs(rotation[2])))
        sign=1 if rotation[2,axis]>=0 else -1
        up=rotation[:,axis]*sign;cross=np.cross(up,[0.,0.,1.]);c=up[2]
        x,y,z=cross;k=np.array([[0,-z,y],[z,0,-x],[-y,x,0.]])
        level=(np.eye(3)+k+k@k/(1+c))@rotation
        cy,sy=np.cos(yaw),np.sin(yaw)
        level=np.array([[cy,-sy,0],[sy,cy,0],[0,0,1.]])@level
    settled=np.eye(4);settled[:3,:3]=level
    settled[:3,3]=point+[0,0,dims[axis]/2]
    corners=np.array(model_geometry(settled,bounds,margin_m=0.)['corners_world'])
    if support is not None:
        if not support_contains(support,corners,.003):
            raise ValueError('Specimen footprint extends beyond the placement support')
    elif support_radius is not None:
        if np.max(np.linalg.norm(corners[:,:2]-point[:2],axis=1))>support_radius-.003:
            raise ValueError('Specimen footprint extends beyond the placement support')
    elif (corners[:,0].min()<0 or corners[:,0].max()>.9 or
            corners[:,1].min()<-.45 or corners[:,1].max()>.45):
        raise ValueError('Specimen footprint extends beyond table')
    reached=settled.copy();reached[2,3]+=release_clearance
    final=reached@np.linalg.inv(relative)
    hover=final.copy();hover[2,3]+=TOUCHDOWN_TRAVEL_M
    pre=final.copy();pre[2,3]+=pre_height
    return dict(final=final,pre=pre,hover=hover,object_final=reached,object_settled=settled,
                face_axis=axis,face_sign=sign,yaw=float(yaw))


def release_check(actual_tcp,tcp_box,dimensions,point,face_axis,face_sign,*,contact=False,support_radius=None,support=None):
    point=validate_point(point,support_radius=support_radius,support=support);dims=np.asarray(dimensions,float)
    if dims.shape!=(3,) or face_axis not in (0,1,2) or face_sign not in (-1,1):
        raise ValueError('Invalid held-face geometry')
    bounds=np.array([-dims/2,dims/2])
    actual=np.array(model_geometry(actual_tcp,bounds,margin_m=0.)['object_world'])
    relative=np.array(model_geometry(tcp_box,bounds,margin_m=0.)['object_world'])
    box=actual@relative
    tilt=float(np.arccos(np.clip(box[2,face_axis]*face_sign,-1,1)))
    if tilt>(.025 if contact else .08):raise ValueError('Specimen face is not level at release')
    local=np.array([[x,y,z] for x in bounds[:,0] for y in bounds[:,1] for z in bounds[:,2]])
    bottom=local[np.isclose(local[:,face_axis],-face_sign*dims[face_axis]/2)]
    world=bottom@box[:3,:3].T+box[:3,3];gaps=world[:,2]-point[2]
    low,high=(-.0015,.0025) if contact else (.001,.010)
    if gaps.min()<low or gaps.max()>high:raise ValueError('Measured specimen bottom is outside release clearance')
    if support_radius is not None and np.max(np.linalg.norm(world[:,:2]-point[:2],axis=1))>support_radius:
        raise ValueError('Measured specimen footprint extends beyond the placement support')
    if support is not None and not support_contains(support,world):
        raise ValueError('Measured specimen footprint extends beyond the placement support')
    xy_error=float(np.linalg.norm(world[:,:2].mean(0)-point[:2]))
    if xy_error>.008:raise ValueError('Measured specimen missed placement XY')
    return dict(minimum_gap_m=float(gaps.min()),maximum_gap_m=float(gaps.max()),
                tilt_rad=tilt,xy_error_m=xy_error)
