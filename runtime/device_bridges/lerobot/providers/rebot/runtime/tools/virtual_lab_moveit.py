"""Private MoveIt Task Constructor planning for the synthetic lab."""

import json
import math
import os
from pathlib import Path
import subprocess
import sys

import yaml
from geometry_msgs.msg import Pose
from moveit_msgs.msg import (
    AllowedCollisionEntry,
    AttachedCollisionObject,
    CollisionObject,
    PlanningScene,
    RobotTrajectory,
)
from rclpy.serialization import deserialize_message, serialize_message
from shape_msgs.msg import SolidPrimitive


STATION_X = {"printer": .12, "scale": .42, "utm": .64, "table": .84}
SUPPORT_IDS = {
    "printer": "ax4lab_printer_right_bed_z",
    "scale": "cas_scale_pan",
    "utm": "qm100t_fixed",
    "table": "table_top",
}
CENTER_Y = -.30
SURFACE_Z = -.005
GRASP_OFFSET_X = .022
OPEN_FINGER = .039
# The 3 mm fingertips at ±10 mm touch the 14 mm fixture specimen.
CLOSED_FINGER = .002
SPECIMEN_SIZE = (.018, .014, .012)
SPECIMEN_ID = "grasp_search_specimen"
SUPPORT_SIZE = (.024, .04, .01)
CROSSHEAD_SIZE = (.044, .055, .01)
HOME_Z = .09


def _contacts(side):
    return [f"{side}_tcp", f"{side}_gripper_left", f"{side}_gripper_right"]


def _fixture_parameters():
    fixture_dir = Path(__file__).resolve().parents[1] / "src/rebot_bt_console/test"
    sys.path.insert(0, str(fixture_dir))
    try:
        from grasp_planning_smoke import fixture_robot
    finally:
        sys.path.remove(str(fixture_dir))
    urdf, srdf, names, extra = fixture_robot()
    links, groups = [], []
    for side in ("left", "right"):
        fingers = []
        for index, (link, direction) in enumerate(zip(_contacts(side)[1:], (1, -1), strict=True), 1):
            joint = f"{side}_gripper_joint{index}"
            links.append(
                f'<link name="{link}"><collision><geometry><sphere radius="0.003"/></geometry></collision></link>'
                f'<joint name="{joint}" type="prismatic"><parent link="{side}_tcp"/><child link="{link}"/>'
                f'<origin xyz="{GRASP_OFFSET_X} {direction * .008} 0"/><axis xyz="0 {direction} 0"/>'
                '<limit lower="0" upper="0.05" velocity="1" effort="10"/></joint>'
            )
            fingers.append(f'<joint name="{joint}"/>')
            names.append(joint)
        groups.append(f'<group name="{side}_gripper">{"".join(fingers)}</group>')
        home = "".join(f'<joint name="{side}_joint{i}" value="{HOME_Z if i == 3 else 0}"/>' for i in range(1, 7))
        groups.append(f'<group_state name="home" group="{side}_arm">{home}</group_state>')

    # The native planner treats the table as a rigid link and checks exact top-face contact.
    support_size = " ".join(map(str, SUPPORT_SIZE))
    support_center = SURFACE_Z - SUPPORT_SIZE[2] / 2
    links.append(
        f'<link name="table_top"><collision><geometry><box size="{support_size}"/></geometry></collision></link>'
        '<joint name="table_mount" type="fixed"><parent link="world"/><child link="table_top"/>'
        f'<origin xyz="{STATION_X["table"]} {CENTER_Y} {support_center}"/></joint>'
    )
    params = {
        "robot_description": urdf.replace("</robot>", "".join(links) + "</robot>"),
        "robot_description_semantic": srdf.replace("</robot>", "".join(groups) + "</robot>"),
        "planning_pipelines": ["ompl"],
        "ompl.planning_plugins": ["ompl_interface/OMPLPlanner"],
        **extra,
    }
    for joint in names:
        prefix = "robot_description_planning.joint_limits." + joint
        params[prefix + ".has_acceleration_limits"] = True
        params[prefix + ".max_acceleration"] = 1.
    return names, params


def _box(name, pose, dimensions, frame="world"):
    box = CollisionObject(id=name, operation=CollisionObject.ADD)
    box.header.frame_id = frame
    box.pose.orientation.w = 1.
    position = Pose()
    position.position.x, position.position.y, position.position.z = map(float, pose["position"])
    position.orientation.x, position.orientation.y, position.orientation.z, position.orientation.w = (
        map(float, pose["orientation"])
    )
    box.primitives = [SolidPrimitive(type=SolidPrimitive.BOX, dimensions=list(dimensions))]
    box.primitive_poses = [position]
    return box


def _station_pose(station, z):
    return {"position": [STATION_X[station], CENTER_Y, z], "orientation": [0., 0., 0., 1.]}


def _box_size(dimensions):
    dimensions = tuple(map(float, dimensions))
    if len(dimensions) != 3 or any(not math.isfinite(size) or size <= 0 for size in dimensions):
        raise ValueError("Virtual specimen requires three positive box dimensions")
    return dimensions


class VirtualMoveIt:
    """Serialize a fixture scene, run the native planner, and load its arm trajectories."""

    def __init__(self, binary, output, *, specimen_size=SPECIMEN_SIZE):
        self.binary = Path(binary).resolve()
        self.output = Path(output).resolve()
        self.output.mkdir(parents=True, exist_ok=True)
        self.joint_names, params = _fixture_parameters()
        self.specimen_size = _box_size(specimen_size)
        self.params = self.output / "params.yaml"
        self.params.write_text(yaml.safe_dump({"graspnet_pick_planner": {"ros__parameters": params}}))
        self._sequence = 0

    def initial_joints(self):
        return {
            name: OPEN_FINGER if "_gripper_" in name else HOME_Z if name.endswith("_joint3") else 0.
            for name in self.joint_names
        }

    @staticmethod
    def tcp(joints, side="right"):
        if side not in ("left", "right"):
            raise ValueError(f"Unknown fixture arm {side!r}")
        x, y, z, roll, pitch, yaw = (float(joints[f"{side}_joint{i}"]) for i in range(1, 7))
        home_y = CENTER_Y if side == "right" else -CENTER_Y
        sx, sy, sz = (math.sin(angle / 2) for angle in (roll, pitch, yaw))
        cx, cy, cz = (math.cos(angle / 2) for angle in (roll, pitch, yaw))
        # The fixture applies the X, Y, and Z rotations serially after the three translations.
        return {
            "position": [x, home_y + y, z],
            "orientation": [
                sx * cy * cz + cx * sy * sz,
                cx * sy * cz - sx * cy * sz,
                cx * cy * sz + sx * sy * cz,
                cx * cy * cz - sx * sy * sz,
            ],
        }

    def _scene(self, side, joints, specimen, attached_to_tcp, utm_gap_m, specimen_size):
        if specimen is not None and attached_to_tcp is not None:
            raise ValueError("Virtual specimen belongs to a station or the gripper")
        if not math.isfinite(utm_gap_m) or utm_gap_m < 0:
            raise ValueError("Invalid virtual crosshead gap")
        scene = PlanningScene(name="virtual_lab", robot_model_name="bt_teaching_fixture")
        scene.robot_state.joint_state.name = self.joint_names
        scene.robot_state.joint_state.position = [float(joints[name]) for name in self.joint_names]
        support_z = SURFACE_Z - SUPPORT_SIZE[2] / 2
        scene.world.collision_objects = [
            _box(SUPPORT_IDS[station], _station_pose(station, support_z), SUPPORT_SIZE)
            for station in ("printer", "scale", "utm")
        ]
        scene.world.collision_objects.append(
            _box("qm100t_crosshead", _station_pose("utm", SURFACE_Z + utm_gap_m + CROSSHEAD_SIZE[2] / 2), CROSSHEAD_SIZE)
        )
        contacts = _contacts(side)
        if specimen is not None:
            scene.world.collision_objects.append(_box(SPECIMEN_ID, specimen, specimen_size))
        if attached_to_tcp is not None:
            tcp = contacts[0]
            scene.robot_state.attached_collision_objects = [
                AttachedCollisionObject(
                    link_name=tcp,
                    object=_box(SPECIMEN_ID, attached_to_tcp, specimen_size, frame=tcp),
                    touch_links=contacts,
                )
            ]
        names = [SPECIMEN_ID, *contacts]
        matrix = scene.allowed_collision_matrix
        matrix.entry_names = names
        matrix.entry_values = [
            AllowedCollisionEntry(enabled=[(row == SPECIMEN_ID) != (column == SPECIMEN_ID) for column in names])
            for row in names
        ]
        return scene

    def solve(self, request, *, joints, specimen=None, attached_to_tcp=None, utm_gap_m=.15):
        """Return the native result and JointTrajectory messages for one private snapshot."""
        request = {"side": "right", **request}
        side, phase = request["side"], request["phase"]
        if side not in ("left", "right") or phase not in ("observe", "approach", "lift", "transfer", "home"):
            raise ValueError(f"Unsupported virtual planning request {side!r}, {phase!r}")
        specimen_size = _box_size(request.get("specimen_size", self.specimen_size))
        scene = self._scene(side, joints, specimen, attached_to_tcp, utm_gap_m, specimen_size)
        self._sequence += 1
        plan = self.output / f"{self._sequence:03d}-{phase}"
        plan.mkdir()
        (plan / "request.json").write_text(json.dumps(request, allow_nan=False, indent=2) + "\n")
        (plan / "scene.cdr").write_bytes(serialize_message(scene))
        command = [str(self.binary), str(plan), "--ros-args", "--params-file", str(self.params)]
        env = {**os.environ, "ROS_DOMAIN_ID": "179", "ROS_AUTOMATIC_DISCOVERY_RANGE": "OFF",
               "ROS_STATIC_PEERS": ""}
        log = plan / "planner.log"
        with log.open("w") as stream:
            process = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, env=env, timeout=85)
        if process.returncode:
            detail = log.read_text(errors="replace").strip().splitlines()
            raise RuntimeError(f"Native {phase} plan failed ({log})\n" + "\n".join(detail[-18:]))
        result = json.loads((plan / "result.json").read_text())
        paths = [
            deserialize_message((plan / f"segment-{i}.cdr").read_bytes(), RobotTrajectory).joint_trajectory
            for i in range(result["segments"])
        ]
        return result, paths
