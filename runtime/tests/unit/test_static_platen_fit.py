"""Static mesh evidence for the reviewed synthetic coupon; no simulation or device calls."""
import json
import os
from pathlib import Path

import numpy as np
import pytest

pytestmark = pytest.mark.skipif(not os.getenv("AX4LAB_WORKCELL_FIXTURE"),
                                reason="requires isolated MoveIt package and reviewed USDZ")
PACKAGE = Path("/robot/vr-moveit/src/pkg")
SCENE = Path("/review/workcell.usdz")
SCENE_SHA = "28901994d41ba4af94ec42ac747fc8962a588942128e4b0d4bf9fb31bac6a094"


@pytest.fixture(scope="module", autouse=True)
def disconnected_only():
    from tools.repository_layout.sandbox import require_boundary

    require_boundary()


@pytest.fixture
def stage():
    from pxr import Usd
    opened = Usd.Stage.Open(str(SCENE))
    opened.SetEditTarget(opened.GetSessionLayer())
    return opened


def test_existing_replay_option_adds_independent_fixture_check():
    from experiments.disconnected_lab.workcell_replay import check_transfer
    data = json.loads(Path("/review/canonical-transfer.json").read_text())
    result = check_transfer(SCENE, SCENE_SHA, data, PACKAGE, Path("/review/gripper-assets.json"),
                            specimen_offset_mm=(0., 0., 0.))
    assert result["collision_checked"] is False and result["physics_stepped"] is False
    fit = result["fixture"]["static_fit"]
    assert fit["status"] == "nominal_seat"
    assert fit["lower_clearance_mm"] == pytest.approx(0, abs=.001)
    assert fit["upper_clearance_mm"] == pytest.approx(20, abs=.001)
    assert 65 < fit["edge_margin_mm"]["lower"] < 67


@pytest.mark.parametrize("offset,status,clearances", [
    ((0, 0, 2), "lifted", (2, 18)),
    ((0, 0, -1), "intersects_lower_plane", (-1, 21)),
    ((0, 0, 20), "touches_upper_plane", (20, 0)),
    ((0, 0, 21), "intersects_upper_plane", (21, -1)),
    ((0, 0, 40), "outside_gap", (40, -20)),
    ((0, 0, -15), "outside_gap", (-15, 35)),
    ((65, 0, 0), "nominal_seat", (0, 20)),
    ((69, 0, 0), "footprint_exceeds_platen", (0, 20)),
    ((51, 51, 0), "footprint_exceeds_platen", (0, 20)),
])
def test_static_pose_variants_use_the_full_footprint(stage, offset, status, clearances):
    from experiments.disconnected_lab.platen_fit import assess_placement
    fit = assess_placement(stage, PACKAGE, offset)
    assert fit["status"] == status
    assert (fit["lower_clearance_mm"], fit["upper_clearance_mm"]) == pytest.approx(clearances, abs=.001)
    assert fit["gap_mm"] == pytest.approx(30., abs=.001)
    if status == "footprint_exceeds_platen":
        assert fit["edge_margin_mm"]["lower"] < 0


@pytest.mark.parametrize("defect", ["disabled", "wrong_mesh", "marker", "coupon_tilt", "nonfinite", "wrong_units", "nonsynthetic"])
def test_inconsistent_or_unsupported_geometry_fails_closed(stage, defect):
    from pxr import Gf, UsdGeom, UsdPhysics
    from experiments.disconnected_lab.platen_fit import assess_placement
    collider = stage.GetPrimAtPath("/World/QM100T/Fixed/MoveItCollider")
    cube = stage.GetPrimAtPath("/World/SyntheticSpecimen")
    offset = (0., 0., 0.)
    if defect == "disabled":
        UsdPhysics.CollisionAPI(collider).GetCollisionEnabledAttr().Set(False)
    if defect == "wrong_mesh":
        points = UsdGeom.Mesh(collider).GetPointsAttr().Get()
        points[0] += Gf.Vec3f(.01, 0, 0)
        UsdGeom.Mesh(collider).GetPointsAttr().Set(points)
    if defect == "marker":
        marker = stage.GetPrimAtPath("/World/QM100T/Frames/LowerContact")
        UsdGeom.Xformable(marker).MakeMatrixXform().Set(Gf.Matrix4d().SetTranslate(Gf.Vec3d(0., 0., .02)))
    if defect == "coupon_tilt": UsdGeom.Xformable(cube).AddRotateXOp().Set(15.)
    if defect == "nonfinite": offset = (np.nan, 0., 0.)
    if defect == "wrong_units": UsdGeom.SetStageMetersPerUnit(stage, .01)
    if defect == "nonsynthetic": cube.SetCustomDataByKey("audit:synthetic", False)
    with pytest.raises(ValueError):
        assess_placement(stage, PACKAGE, offset)


@pytest.mark.parametrize("dz", [-10., 30.])
def test_coupon_tangent_from_outside_has_no_volume_between_platens(stage, dz):
    from experiments.disconnected_lab.platen_fit import assess_placement
    assert assess_placement(stage, PACKAGE, (0., 0., dz))["status"] == "outside_gap"


def test_accepts_yaw_and_detects_simultaneous_intersection(stage):
    from pxr import Gf, UsdGeom
    from experiments.disconnected_lab.platen_fit import assess_placement
    coupon = UsdGeom.Xformable(stage.GetDefaultPrim().GetChild("SyntheticSpecimen"))
    coupon.AddRotateZOp().Set(37.)
    assert assess_placement(stage, PACKAGE, (0, 0, 0))["status"] == "nominal_seat"
    coupon.AddScaleOp().Set(Gf.Vec3f(1, 1, 5))
    fit = assess_placement(stage, PACKAGE, (0, 0, 10))
    assert fit["status"] == "intersects_both_planes"
    assert (fit["lower_clearance_mm"], fit["upper_clearance_mm"]) == pytest.approx((-10, -10), abs=.001)


def test_nonfinite_authored_gap_is_ineligible(stage):
    from pxr import Sdf, Usd, UsdGeom
    from experiments.disconnected_lab.platen_fit import assess_placement
    # An anonymous wrapper isolates corrupt layer metadata from the read-only package.
    layer = Sdf.Layer.CreateAnonymous()
    layer.subLayerPaths = [stage.GetRootLayer().identifier]
    layer.defaultPrim = "World"
    layer.customLayerData = {"gapMm": float("nan")}
    wrapper = Usd.Stage.Open(layer)
    UsdGeom.SetStageMetersPerUnit(wrapper, 1.)
    UsdGeom.SetStageUpAxis(wrapper, UsdGeom.Tokens.z)
    with pytest.raises(ValueError, match="gap"):
        assess_placement(wrapper, PACKAGE, (0, 0, 0))


def test_requires_exact_triangle_topology(stage):
    from pxr import UsdGeom
    from experiments.disconnected_lab.platen_fit import assess_placement
    mesh = UsdGeom.Mesh(stage.GetPrimAtPath("/World/QM100T/Crosshead/MoveItCollider"))
    topo = list(mesh.GetFaceVertexIndicesAttr().Get())
    topo[0], topo[1] = topo[1], topo[0]
    mesh.GetFaceVertexIndicesAttr().Set(topo)
    with pytest.raises(ValueError, match="upper collision mesh"):
        assess_placement(stage, PACKAGE, (0, 0, 0))
