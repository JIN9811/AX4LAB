import numpy as np
import pytest
from rebot_vr_mock.bimanual_reorient import grasp_frames
from rebot_vr_mock.handover_grasp import bite_metrics, require_bite, box_gap, swept_box, slab_bounds, HandoverGeometry


def grasp(insertion):
    return np.array(grasp_frames(.0256, (insertion,))[0]['object_tcp'])


def test_recorded_shallow_grasp_rejected_deeper_grasp_accepted():
    assert bite_metrics(grasp(-.004), .0256)['bite_m'] == pytest.approx(.0088)
    with pytest.raises(ValueError, match='bite'):
        require_bite(grasp(-.004), .0256)
    assert require_bite(grasp(.0064), .0256)['bite_fraction'] == pytest.approx(.75)


def test_rotated_grasp_and_nonfinite_transform():
    for g in grasp_frames(.0256, (.0064,)):
        assert require_bite(g['object_tcp'], .0256)['bite_fraction'] == pytest.approx(.75)
    bad=grasp(.0064);bad[0,3]=np.nan
    with pytest.raises(ValueError):require_bite(bad,.0256)


def test_box_gap_is_conservative_and_frame_invariant():
    a=(np.array([0.,0,0]),np.eye(3),np.array([.01,.01,.01]))
    b=(np.array([.023,0,0]),np.eye(3),np.array([.01,.01,.01]))
    assert box_gap(a,b)==pytest.approx(.003)
    assert box_gap(a,a)==0.
    from scipy.spatial.transform import Rotation
    r=Rotation.from_euler('xyz',[.4,.6,.2]).as_matrix();p=np.array([1.,2.,3.])
    def world(box):return (r@box[0]+p,r@box[1],box[2])
    assert box_gap(world(a),world(b))==pytest.approx(.003)


def test_swept_box_catches_intermediate_finger_crossing():
    a=(np.array([0.,-.03,0]),np.eye(3),np.array([.005]*3))
    b=(np.array([0.,.03,0]),np.eye(3),np.array([.005]*3))
    obstacle=(np.zeros(3),np.eye(3),np.array([.005]*3))
    assert box_gap(a,obstacle)>.002 and box_gap(b,obstacle)>.002
    assert box_gap(swept_box(a,b),obstacle)==0.


def test_slab_intersects_long_triangles_instead_of_using_wide_rear_vertices():
    triangles=np.array([[[-.06,-.02,-.02],[0.,0.,0.],[0.,.01,.01]]])
    lo,hi=slab_bounds(triangles,-.01,0.)
    np.testing.assert_allclose(lo,[-.01,-.02/6,-.02/6])
    np.testing.assert_allclose(hi,[0.,.01,.01])


def test_pinned_fingers_accept_deep_cross_jaw_grasp_but_reject_same_jaw_overlap():
    import xml.etree.ElementTree as ET
    from pathlib import Path
    from rebot_vr_mock.model import build_model
    from rebot_vr_mock.bimanual_reorient import finger_positions
    package=Path(__file__).resolve().parents[1]/'src/rebot_vr_mock'
    model=ET.fromstring(build_model(package/'vendor')[0])
    geometry=HandoverGeometry(model,package)
    frames=grasp_frames(.0256,(0.,.0064))
    def select(axis,insertion):
        return next(g['object_tcp'] for g in frames if g['approach_axis']==0 and g['approach_sign']==1
                    and g['jaw_axis']==axis and g['jaw_sign']==1 and g['insertion_m']==insertion)
    donor=select(1,0.);fingers=finger_positions(.0256)
    quality=geometry.evaluate('right',donor,select(2,.0064),fingers,fingers,.0256)
    assert quality['bite_fraction']==pytest.approx(.75)
    assert quality['finger_clearance_lower_bound_m']>=.002
    with pytest.raises(ValueError,match='clearance'):
        geometry.evaluate('right',donor,select(1,.0064),fingers,fingers,.0256)


def test_shallow_achieved_fk_stops_before_transfer():
    from types import SimpleNamespace
    from reorient_task import ReorientTask
    def reject(*args):raise ValueError('Receiver bite too shallow')
    n=SimpleNamespace(q={'j':0.},holder='right',relative=np.eye(4),check_handover_grasp=reject,stages=[])
    with pytest.raises(RuntimeError,match='Handover grasp'):
        ReorientTask.transfer(n,'left')
    assert n.holder=='right' and n.stages==[]


def test_feasible_pool_prefers_depth_then_clearance_regardless_of_discovery_order():
    from rebot_vr_mock.handover_grasp import rank_candidates
    candidates=[{'id':name,'grasp_quality':{'bite_fraction':bite,'finger_clearance_lower_bound_m':gap}}
                for name,bite,gap in [('shallow',.65,.01),('deep',.75,.003),('deep_clear',.75,.005)]]
    assert [c['id'] for c in rank_candidates(candidates)]==['deep_clear','deep','shallow']
    assert candidates[0]['id']=='shallow'


def test_physical_quality_rejects_measured_arm_clearance_even_when_target_passes(monkeypatch):
    import xml.etree.ElementTree as ET
    from pathlib import Path
    from types import SimpleNamespace
    from scipy.spatial.transform import Rotation
    import held_route_bridge as bridge
    from rebot_vr_mock.model import build_model
    from rebot_vr_mock.bimanual_reorient import finger_positions
    package=Path(__file__).resolve().parents[1]/'src/rebot_vr_mock'
    model=ET.fromstring(build_model(package/'vendor')[0])
    geometry=HandoverGeometry(model,package)
    frames=grasp_frames(.0256,(0.,.0064))
    def select(jaw,depth):
        return np.array(next(g['object_tcp'] for g in frames if g['approach_axis']==0 and g['approach_sign']==1
                             and g['jaw_axis']==jaw and g['jaw_sign']==1 and g['insertion_m']==depth))
    donor=select(1,0.);receiver=select(2,.0064);rotation=np.eye(4)
    rotation[:3,:3]=Rotation.from_rotvec([.04,0,0]).as_matrix()
    measured={s+'_gripper_joint'+str(i):v for s in ('left','right') for i,v in enumerate(finger_positions(.0256),1)}
    ops=object.__new__(bridge.PhysicalRoute);ops._grasp_geometry=geometry;ops.dims=np.array([.0256]*3)
    ops.n=SimpleNamespace(model=model,log=lambda *a,**k:None)
    monkeypatch.setattr(bridge,'fk',lambda model,q:{'right_tcp':donor,'left_tcp':receiver})
    good=ops.check_grasp_quality('right','left',np.linalg.inv(receiver),measured=measured)
    assert good['finger_clearance_lower_bound_m']>.002
    monkeypatch.setattr(bridge,'fk',lambda model,q:{'right_tcp':rotation@donor,'left_tcp':receiver})
    actual_relative=np.linalg.inv(receiver)@rotation
    with pytest.raises(RuntimeError,match='Measured handover grasp: Finger clearance'):
        ops.check_grasp_quality('right','left',actual_relative,measured=measured)
