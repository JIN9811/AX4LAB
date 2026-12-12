"""Compose the B601 native robot and an immutable AX4LAB layout revision in USD."""
import json
import os
from pathlib import Path
import sys as _path_sys
_path_sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from rebot_paths import resolve_paths
_rebot_paths = resolve_paths()

from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from urllib.request import urlopen
import xml.etree.ElementTree as ET

import numpy as np
from scipy.spatial.transform import Rotation


SCENE_URL = "http://127.0.0.1:7861/api/lerobot/b601/workcell-alignment/scene"
VIRTUAL_LAB = _rebot_paths.workcell_root
FIXED_MOUNTS = {"bench": "table_mount", "left_arm": "left_mount", "right_arm": "right_mount"}


def read_scene(url=SCENE_URL, revision=None, bed_revision=None):
    pins = {name: value for name, value in (("revision", revision), ("bed_revision", bed_revision))
            if value is not None}
    if pins:
        url += "?" + urlencode(pins)
    with urlopen(url, timeout=5) as response:
        snapshot = json.load(response)
    if (snapshot.get("schema") != "ax4lab.scene.v1" or snapshot.get("frame") != "world"
            or type(snapshot.get("revision")) is not int or not isinstance(snapshot.get("entities"), list)
            or revision is not None and snapshot["revision"] != revision
            or bed_revision is not None and snapshot.get("bed_revision", 0) != bed_revision):
        raise ValueError("Expected the requested AX4LAB workcell revision in the world frame.")
    return snapshot


def validate_mounts(entities, robot_urdf):
    model = ET.parse(robot_urdf)
    for entity, joint in FIXED_MOUNTS.items():
        origin = model.find(f"./joint[@name='{joint}']/origin")
        if origin is None:
            raise ValueError(f"Missing {joint} in the exported B601 robot.")
        expected = np.eye(4)
        expected[:3, 3] = np.fromstring(origin.get("xyz", "0 0 0"), sep=" ")
        expected[:3, :3] = Rotation.from_euler(
            "xyz", np.fromstring(origin.get("rpy", "0 0 0"), sep=" ")
        ).as_matrix()
        if not np.allclose(expected, entities[entity]["world_transform"], atol=1e-6):
            raise ValueError(f"{joint} differs from the native USD robot. Re-export the robot mounts.")


def write_stage(snapshot, virtual_lab, output):
    """Author only the transforms. The existing references own meshes and colliders."""
    from pxr import Gf, Usd, UsdGeom

    exports = virtual_lab / "exports"
    entities = {entity["id"]: entity for entity in snapshot["entities"]}
    validate_mounts(entities, exports / "isaac/robot.urdf")
    imported = json.loads((exports / "isaac/import-result.json").read_text())
    robot_usd = (virtual_lab / imported["robot_usd"]).resolve(strict=True)
    base = (exports / "workcell.usda").resolve(strict=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as working:
        staged = Path(working) / output.name
        stage = Usd.Stage.CreateNew(str(staged))
        UsdGeom.SetStageMetersPerUnit(stage, 1)
        UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
        world = UsdGeom.Xform.Define(stage, "/World").GetPrim()
        stage.SetDefaultPrim(world)
        world.GetReferences().AddReference(str(base), "/World")
        world.SetCustomDataByKey("ax4labSceneRevision", snapshot["revision"])
        world.SetCustomDataByKey("ax4labBedRevision", snapshot.get("bed_revision", 0))
        for name in FIXED_MOUNTS:
            stage.GetPrimAtPath(f"/World/{name}").SetActive(False)
        robot = UsdGeom.Xform.Define(stage, "/World/Robot")
        robot.GetPrim().GetReferences().AddReference(str(robot_usd))
        printer_index = json.loads((exports / "assets/printer/index.json").read_text())
        for name, entity in entities.items():
            if name in FIXED_MOUNTS:
                continue
            matrix = np.asarray(entity["world_transform"], dtype=float)
            if matrix.shape != (4, 4) or not np.isfinite(matrix).all():
                raise ValueError(f"Invalid world transform for {name}.")
            prim = stage.GetPrimAtPath(f"/World/{name}")
            if not prim:
                raise ValueError(f"Workcell export is missing {name}.")
            UsdGeom.Xformable(prim).MakeMatrixXform().Set(Gf.Matrix4d(*matrix.T.ravel()))
            if entity["asset"] == "printer":
                offset = entity["bed_offset_m"]
                for group, parts in printer_index.items():
                    for index, part in enumerate(parts):
                        if part.get("link") != "bed_z":
                            continue
                        bed = stage.GetPrimAtPath(f"/World/{name}/{group}/{group}_{index:04d}")
                        UsdGeom.Xformable(bed).MakeMatrixXform().Set(
                            Gf.Matrix4d().SetTranslate(Gf.Vec3d(0, 0, offset))
                        )
        stage.GetRootLayer().Save()
        os.replace(staged, output)
    return output
