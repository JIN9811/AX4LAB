"""Resolve the MoveIt planning model and the source identities used by a rehearsal."""
import hashlib
from pathlib import Path
from xml.etree import ElementTree


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def planning_model(package):
    from rebot_vr_mock import model, workcell

    package = Path(package).resolve()
    source = package / "rebot_vr_mock/model.py"
    if Path(model.__file__).resolve() != source or workcell.data_root().resolve() != package:
        raise ValueError("Loaded MoveIt module and selected package differ")
    # The planning launch assigns removable jaws to the workcell rather than the base URDF.
    urdf, srdf = model.build_model(package / "vendor", hardware="mock", managed_grippers=True)
    robot = ElementTree.fromstring(urdf)
    meshes = {}
    for mesh in robot.iter("mesh"):
        uri = mesh.attrib["filename"]
        relative = uri.removeprefix("package://rebot_vr_mock/")
        path = (package / relative).resolve()
        if relative == uri or not path.is_relative_to(package):
            raise ValueError("Unresolved B601 mesh")
        if uri not in meshes:
            meshes[uri] = file_digest(path)
    identity = {"urdf_sha256": hashlib.sha256(urdf.encode()).hexdigest(),
                "srdf_sha256": hashlib.sha256(srdf.encode()).hexdigest(),
                "model_source_sha256": file_digest(source), "mesh_hashes": meshes,
                "workcell_sha256": file_digest(package / "config/workcell.json")}
    return robot, ElementTree.fromstring(srdf), identity
