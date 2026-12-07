"""Only synthetic observations and a recording publisher are available in this workcell."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from experiments.schemas import UTMRecord
from utils.utm_csv import parse_utm_csv_bytes

PACKAGE = Path("/robot/vr-moveit/src/pkg")


def print_fixture(root, run, specimen):
    from device_bridges.printer_fleet.bridge import PrinterDeviceBridgeManager
    bridge = PrinterDeviceBridgeManager.from_devices_config({}, repo_root=root)
    result = bridge.prepare({"run_id":run, "specimen_id":specimen, "runtime_mode":"test",
                             "printer_profile_id":"bambulab_x2d_lab_01"})
    if result.get("status") != "VIRTUAL_BAMBU_READY" or result.get("physical_transport") is not False:
        raise ValueError("X2D virtual profile did not reach readiness")
    return {"provider":"bambulab_x2d", "stage_receipt":result["status"], "trace":result["step_trace"],
            "specimen_available":"synthetic_fixture", "physical_transport":False}


def transfer_fixture(run, specimen, commands):
    from control_msgs.action import FollowJointTrajectory
    from trajectory_msgs.msg import JointTrajectoryPoint
    from planning_execution import PhysicalExecution
    from rebot_vr_mock.local_trajectory import Trajectory
    from rebot_vr_mock.model import build_model
    urdf, srdf = build_model(PACKAGE/"vendor", hardware="mock")
    robot, semantic = ET.fromstring(urdf), ET.fromstring(srdf)
    mesh_hashes={}
    for mesh in robot.iter("mesh"):
        uri=mesh.attrib["filename"]
        relative=uri.removeprefix("package://rebot_vr_mock/")
        if relative==uri or not (PACKAGE/relative).resolve().is_relative_to(PACKAGE):
            raise ValueError("Unresolved B601 mesh")
        if uri not in mesh_hashes:
            with (PACKAGE/relative).open("rb") as stream:
                mesh_hashes[uri]=hashlib.file_digest(stream, "sha256").hexdigest()
    captured={}
    for side in ("left","right"):
        group=semantic.find(f"group_state[@group='{side}_arm'][@name='home']")
        if group is None:
            raise ValueError("B601 SRDF home unavailable")
        home={j.attrib["name"]:float(j.attrib["value"]) for j in group}
        names=[f"{side}_joint{i}" for i in range(1,7)]
        positions=[home[n] for n in names]
        goal=FollowJointTrajectory.Goal()
        goal.trajectory.joint_names=names
        for t in (0,1):
            targets=list(positions)
            targets[0]+=t*.005
            for name,q in zip(names,targets):
                limit=robot.find(f"joint[@name='{name}']/limit")
                if not float(limit.attrib["lower"])<=q<=float(limit.attrib["upper"]):
                    raise ValueError("Fixture exceeds B601 model limit")
            point=JointTrajectoryPoint(positions=targets, velocities=[0.]*6)
            point.time_from_start.sec=t
            goal.trajectory.points.append(point)
        rows=PhysicalExecution.trajectory_rows(goal.trajectory)
        Trajectory(rows)
        messages=[]
        sink=SimpleNamespace(trajectory_pub=SimpleNamespace(publish=lambda message:messages.append(message.data)))
        owner_id = f"{run}-{specimen}-{side}"
        commands.call("b601", "b601.transfer", "recorded_command",
                      lambda: PhysicalExecution.local_send(sink, side, owner_id, "load", stamp=0., names=names, points=rows),
                      command_id=owner_id)
        if len(messages)!=1: raise ValueError("Expected a single recorded B601 owner command")
        captured[side]={"job_id":commands.jobs[-1]["job_id"], "action_type":"control_msgs/action/FollowJointTrajectory",
                        "controller":f"/physical_{side}_arm_controller/follow_joint_trajectory",
                        "owner_topic":"/planning/trajectory_command", "serialized_owner_json":messages[0]}
    return {"recorded_goals":captured,"mesh_hashes":mesh_hashes,
            "urdf_sha256":hashlib.sha256(urdf.encode()).hexdigest(), "srdf_sha256":hashlib.sha256(srdf.encode()).hexdigest(),
            "model_source_sha256":hashlib.sha256((PACKAGE/"rebot_vr_mock/model.py").read_bytes()).hexdigest(),
            "workcell_sha256":hashlib.sha256((PACKAGE/"config/workcell.json").read_bytes()).hexdigest(),
            "frame": "world","placement":"synthetic_fixture_on_scale","transmitted":False,
            "collision_checked":False,"physical_seating_verified":False}


class MassHold(ValueError):
    """Only a new, explicitly submitted synthetic balance sample can clear this wait."""


def weigh_fixture(reading, run, specimen):
    from device_bridges.serial_communication.modules.cas_mwii_plus.protocol import create_protocol
    if not reading or (reading.run_id,reading.specimen_id,reading.cycle)!=(run,specimen,1):
        raise MassHold("Missing mass or mismatched run, cycle or specimen")
    kg_per_unit={"kg":1.,"g":.001,"mg":1e-6}[reading.unit]
    def stable_kg(values):
        if len(values)<3 or min(values)<0:
            raise MassHold("Three nonnegative readings required for tare and gross")
        parser=create_protocol("print_text")
        samples=[]
        for i,value in enumerate(values):
            rows=parser.feed(f"12:00:{i:02d} W: {value:.12f} {reading.unit}\n".encode("ascii"))
            if len(rows)!=1 or not rows[0]["valid"]: raise MassHold("CAS fixture could not decode mass")
            samples.append(rows[0]["values"]["weight"]*kg_per_unit)
        if max(samples)-min(samples)>1e-6: raise MassHold("CAS fixture window is unstable")
        return sum(samples)/len(samples)
    tare,gross=stable_kg(reading.tare),stable_kg(reading.gross)
    if gross<=tare: raise MassHold("Net specimen mass must be positive")
    return {"instrument":"CAS virtual balance","tare_kg":tare,"gross_kg":gross,"net_kg":gross-tare,
            "unit":"kg","stability":"synthetic repeatability window","span_limit_kg":1e-6,
            "source":"synthetic_cas","input":reading.model_dump(),"physical_model_verified":False}


SYNTHETIC_COMPRESSION_CSV = b"Time,Load,Disp,Table\r\nsec,kgf,mm,mm\r\n0,0,0,10\r\n1,2,1,11\r\n2,3,2,12\r\n"


def compress_fixture(root, run, specimen, mass, *, sea_context_sha256=None):
    if mass["source"]!="synthetic_cas" or mass["net_kg"]<=0:
        raise ValueError("Positive bound synthetic specimen mass is required")
    raw = SYNTHETIC_COMPRESSION_CSV
    rows,probe=parse_utm_csv_bytes(raw)
    if not probe["ok"]: raise ValueError("Synthetic QM curve failed the production CSV parser")
    raw_path=root/"compression.csv"
    with raw_path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        import os
        os.fsync(stream.fileno())
    record=UTMRecord(test_id=f"{run}-compression",specimen_id=specimen,
        time_s=[r["time_s"] for r in rows],force_n=[r["force_N"] for r in rows],
        displacement_mm=[r["displacement_mm"] for r in rows],
        machine_meta={"requested_model":"QMESYS QM 100TE","reference_geometry":"QM100T","match_verified":False},
        provenance={"source":"synthetic_qmesys_csv","specimen_mass_kg":mass["net_kg"],"run_id":run})
    if sea_context_sha256 is not None:
        record.provenance["sea_context_sha256"] = sea_context_sha256
    return {"utm":record.model_dump(),"raw_file":raw_path.name,"raw_sha256":probe["sha256"],
            "transmitted":False,"calibration_verified":False}
