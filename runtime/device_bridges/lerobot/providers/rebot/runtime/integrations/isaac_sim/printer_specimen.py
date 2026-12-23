"""Metric gyroid spawn on the current composed printer bed, simulation only."""
import json
from pathlib import Path
import numpy as np
from scene_setup import LAB, STATE

def spawn(printer="printer_right",front_inset_m=.075):
    from pxr import Gf,UsdGeom,UsdPhysics,PhysxSchema,UsdShade,Vt
    import omni.usd
    if printer not in ("printer_left","printer_right"):raise ValueError("Unknown printer")
    stage=omni.usd.get_context().get_stage()
    index=json.loads((LAB/"exports/assets/printer/index.json").read_text())
    number=next(i for i,p in enumerate(index["parts"]) if p["name"]=="official_build_plate")
    plate=stage.GetPrimAtPath(f"/World/{printer}/parts/parts_{number:04d}")
    bounds=UsdGeom.BBoxCache(0,["default"]).ComputeWorldBound(plate).ComputeAlignedBox()
    low=np.array(bounds.GetMin());high=np.array(bounds.GetMax())
    xyz=(low+high)/2;xyz[0]=low[0]+front_inset_m;xyz[2]=high[2]+.0255
    data=np.load(Path(__file__).parent/"assets/gyroid_50mm.npz")
    if stage.GetPrimAtPath("/World/TestSpecimen"):stage.RemovePrim("/World/TestSpecimen")
    root=UsdGeom.Xform.Define(stage,"/World/TestSpecimen")
    mesh=UsdGeom.Mesh.Define(stage,"/World/TestSpecimen/Visual")
    mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(data["vertices"]))
    mesh.CreateFaceVertexCountsAttr([3]*len(data["faces"]))
    mesh.CreateFaceVertexIndicesAttr(data["faces"].ravel().tolist())
    mesh.CreateSubdivisionSchemeAttr("none");mesh.CreateDisplayColorAttr([Gf.Vec3f(.72,.025,.045)])
    root.AddTranslateOp().Set(Gf.Vec3d(*xyz));prim=root.GetPrim()
    UsdPhysics.RigidBodyAPI.Apply(prim);UsdPhysics.MassAPI.Apply(prim).CreateMassAttr(.03)
    collider=UsdGeom.Mesh.Define(stage,"/World/TestSpecimen/Collision")
    collider.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(data["collision_vertices"]))
    collider.CreateFaceVertexCountsAttr([3]*len(data["collision_faces"]))
    collider.CreateFaceVertexIndicesAttr(data["collision_faces"].ravel().tolist())
    collider.CreatePurposeAttr("guide");collision_prim=collider.GetPrim()
    UsdPhysics.CollisionAPI.Apply(collision_prim)
    UsdPhysics.MeshCollisionAPI.Apply(collision_prim).CreateApproximationAttr("convexDecomposition")
    cook=PhysxSchema.PhysxConvexDecompositionCollisionAPI.Apply(collision_prim)
    cook.CreateMaxConvexHullsAttr(48);cook.CreateHullVertexLimitAttr(64)
    collision=PhysxSchema.PhysxCollisionAPI.Apply(collision_prim)
    collision.CreateContactOffsetAttr(.0005);collision.CreateRestOffsetAttr(0.)
    PhysxSchema.PhysxRigidBodyAPI.Apply(prim).CreateEnableCCDAttr(True)
    UsdShade.MaterialBindingAPI.Apply(collision_prim).Bind(UsdShade.Material(stage.GetPrimAtPath("/World/ContactMaterial")),materialPurpose="physics")
    metadata=json.loads((Path(__file__).parent/"assets/gyroid_50mm.json").read_text())
    metadata.update(printer=printer,position=xyz.tolist(),bed_top_m=float(high[2]),bed_bounds=[low.tolist(),high.tolist()],prim="/World/TestSpecimen")
    (STATE/"printer-specimen.json").write_text(json.dumps(metadata,indent=2))
    return metadata
