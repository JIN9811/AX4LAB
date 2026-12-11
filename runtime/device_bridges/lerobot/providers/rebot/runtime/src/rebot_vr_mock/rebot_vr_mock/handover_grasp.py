"""Conservative geometric handover selection; not a friction/contact-force model."""
import itertools
from pathlib import Path
import numpy as np
from scipy.spatial.transform import Rotation
from .bimanual_reorient import rigid, finger_positions
from .grasp_geometry import fk

MIN_BITE_FRACTION = .60
MIN_CLEARANCE_M = .002
FRONT_LENGTH_M = .030


def rank_candidates(candidates):
    """Rank the bounded feasible pool, without claiming global optimality."""
    return sorted(candidates,key=lambda c:(-round(c['grasp_quality']['bite_fraction'],3),
        -c['grasp_quality']['finger_clearance_lower_bound_m']))


def bite_metrics(object_tcp, edge):
    t = np.linalg.inv(rigid(object_tcp))
    if not np.isfinite(edge) or not .001 < edge < .15:
        raise ValueError('Invalid specimen edge')
    corners = np.array(list(itertools.product((-.5, .5), repeat=3))) * edge
    x = (corners @ t[:3, :3].T + t[:3, 3])[:, 0]
    bite = max(0., min(0., x.max()) - max(-FRONT_LENGTH_M, x.min()))
    return {'bite_m': float(bite), 'bite_fraction': float(bite / np.ptp(x))}


def require_bite(object_tcp, edge):
    result = bite_metrics(object_tcp, edge)
    if result['bite_fraction'] < MIN_BITE_FRACTION - 1e-9:
        raise ValueError(f"Receiver bite {result['bite_fraction']:.3f} < {MIN_BITE_FRACTION}")
    return result


def box_gap(a, b):
    """Separating-axis lower bound on distance between enclosing oriented boxes."""
    ca, ra, ha = a; cb, rb, hb = b
    axes = np.vstack((ra.T, rb.T, np.cross(ra.T[:, None, :], rb.T[None, :, :]).reshape(-1, 3)))
    length = np.linalg.norm(axes, axis=1); axes = axes[length > 1e-8] / length[length > 1e-8, None]
    gaps = abs(axes @ (cb-ca)) - abs(axes @ ra) @ ha - abs(axes @ rb) @ hb
    return float(max(0., gaps.max()))


def swept_box(a, b):
    """Enclose a prismatic finger's entire opening/closing translation."""
    ca, r, half = a; cb, rb, hb = b
    if not np.allclose(r, rb, atol=1e-9) or not np.allclose(half, hb, atol=1e-9):
        raise ValueError('Sweep requires the same translating finger box')
    return ((ca+cb)/2, r, half + abs(r.T @ (cb-ca))/2)


def slab_bounds(triangles, lower, upper):
    """Exact vertex/edge intersections of a triangle mesh with an x slab."""
    inside=triangles[(triangles[:,:,0]>=lower)&(triangles[:,:,0]<=upper)]
    points=[inside]
    for a,b in ((0,1),(1,2),(2,0)):
        start=triangles[:,a]; end=triangles[:,b]; dx=end[:,0]-start[:,0]
        for plane in (lower,upper):
            crossing=(abs(dx)>1e-12)&((start[:,0]-plane)*(end[:,0]-plane)<=0)
            t=(plane-start[crossing,0])/dx[crossing]
            points.append(start[crossing]+t[:,None]*(end[crossing]-start[crossing]))
    points=np.concatenate(points)
    if not len(points):return None
    return points.min(0),points.max(0)


class HandoverGeometry:
    def __init__(self, model, package_root):
        zero = fk(model, {}); self.parts = {}
        for side, finger in itertools.product(('left', 'right'), ('left', 'right')):
            name = side+'_gripper_'+finger
            collision = model.find(f"link[@name='{name}']/collision")
            mesh = collision.find('geometry/mesh'); uri = mesh.get('filename')
            if uri.startswith('package://rebot_vr_mock/'):
                path = Path(package_root)/uri.split('package://rebot_vr_mock/', 1)[1]
            else:
                path = Path(uri.removeprefix('file://'))
            raw = path.read_bytes(); count = int.from_bytes(raw[80:84], 'little')
            if len(raw) != 84+count*50 or count == 0:
                raise ValueError('Expected pinned binary finger STL: '+str(path))
            dtype = np.dtype([('normal','<f4',(3,)), ('v','<f4',(3,3)), ('attribute','<u2')])
            v = np.frombuffer(raw, dtype=dtype, count=count, offset=84)['v'].astype(float)
            v *= np.fromstring(mesh.get('scale', '1 1 1'), sep=' ')
            origin = collision.find('origin'); local = np.eye(4)
            if origin is not None:
                local[:3,3] = np.fromstring(origin.get('xyz','0 0 0'), sep=' ')
                local[:3,:3] = Rotation.from_euler('xyz', np.fromstring(origin.get('rpy','0 0 0'), sep=' ')).as_matrix()
            t = np.linalg.inv(zero[side+'_tcp']) @ zero[name] @ local
            v = v @ t[:3,:3].T + t[:3,3]
            v = v[(v[:,:,0].max(1) >= -FRONT_LENGTH_M)]
            if not len(v) or not np.isfinite(v).all():raise ValueError('No finite finger front geometry')
            # Small enclosing slabs preserve the tapered finger geometry. One
            # box for the entire front would falsely include the wide rear.
            bounds=[slab_bounds(v,a,b) for a,b in zip(np.linspace(-FRONT_LENGTH_M,0,7)[:-1],np.linspace(-FRONT_LENGTH_M,0,7)[1:])]
            bounds=[b for b in bounds if b is not None]
            if not bounds:raise ValueError('Empty finger front')
            joint=side+'_gripper_joint'+('1' if finger=='left' else '2')
            moved=fk(model,{joint:.001})
            delta=(np.linalg.inv(zero[side+'_tcp']) @ moved[name])[:3,3] - (np.linalg.inv(zero[side+'_tcp']) @ zero[name])[:3,3]
            self.parts[side,finger]=([( (lo+hi)/2,(hi-lo)/2) for lo,hi in bounds],delta/.001)

    def boxes(self, side, object_tcp, fingers):
        t=rigid(object_tcp); result=[]
        if len(fingers)!=2 or not np.isfinite(fingers).all():raise ValueError('Invalid finger positions')
        for finger, value in zip(('left','right'), fingers):
            parts,axis=self.parts[side,finger]
            for center,half in parts:
                result.append((t[:3,:3]@(center+axis*value)+t[:3,3], t[:3,:3], half))
        return result

    def evaluate(self, donor, donor_tcp, receiver_tcp, donor_fingers, receiver_fingers, edge):
        result=require_bite(receiver_tcp,edge)
        receiver='left' if donor=='right' else 'right'
        dc=self.boxes(donor,donor_tcp,donor_fingers)
        rc=self.boxes(receiver,receiver_tcp,receiver_fingers)
        opened=finger_positions(edge+.025)
        do=self.boxes(donor,donor_tcp,opened); ro=self.boxes(receiver,receiver_tcp,opened)
        closing=[swept_box(a,b) for a,b in zip(ro,rc)]
        opening=[swept_box(a,b) for a,b in zip(dc,do)]
        clearance=min(box_gap(a,b) for aa,bb in ((dc,closing),(opening,rc)) for a in aa for b in bb)
        result['finger_clearance_lower_bound_m']=clearance
        if clearance < MIN_CLEARANCE_M-1e-9:
            raise ValueError(f'Finger clearance {clearance*1000:.2f} mm < {MIN_CLEARANCE_M*1000:.1f} mm')
        return result
