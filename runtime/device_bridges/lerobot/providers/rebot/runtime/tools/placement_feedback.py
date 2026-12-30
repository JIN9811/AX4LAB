"""Passive placement diagnostics; no camera, scene fetch, waits or commands."""
import numpy as np


def measured_tcp(node, joints):
    from rebot_vr_mock.grasp_geometry import fk
    if not all(np.isfinite(joints.get(f'{node.side}_joint{i}', np.nan)) for i in range(1, 7)):
        raise ValueError('Incomplete measured arm positions')
    return fk(node.model, joints)[node.side+'_tcp']


def placement_height(target, actual, relative, dimensions, support_z):
    dims=np.asarray(dimensions,dtype=float)
    def bottom(tcp):
        box=tcp @ relative
        return float(box[2,3] - np.abs(box[2,:3]) @ dims / 2)
    return dict(planned_tcp_m=target[:3,3].tolist(), measured_fk_tcp_m=actual[:3,3].tolist(),
                tcp_error_mm=((actual[:3,3]-target[:3,3])*1000).tolist(),
                support_z_m=float(support_z),
                planned_bottom_gap_mm=(bottom(target)-support_z)*1000,
                measured_fk_bottom_gap_mm=(bottom(actual)-support_z)*1000)


def log_placement_feedback(node, stage, feedback, target, relative, dimensions, support_z):
    """Reuse the final trajectory check; these FK estimates are not physical metrology."""
    try:
        owner,joints=feedback
        actual=measured_tcp(node,joints)
        result=placement_height(target,actual,relative,dimensions,support_z)
        node.log('PLACEMENT_FEEDBACK',stage=stage,side=node.side,
                 feedback_timestamp=owner.get('timestamp'),
                 measured_joints={f'{node.side}_joint{i}':joints[f'{node.side}_joint{i}'] for i in range(1,7)},
                 estimate='joint_fk_with_registered_support',**result)
        return actual
    except Exception as error:
        # Diagnostics must never strand an arm at the release pose.
        try:node.log('PLACEMENT_FEEDBACK_UNAVAILABLE',stage=stage,reason=str(error))
        except Exception:pass
