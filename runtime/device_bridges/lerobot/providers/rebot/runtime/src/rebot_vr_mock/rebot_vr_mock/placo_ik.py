"""XRoboToolkit-style Placo frame-task IK, independent of ROS/actuators.

Reference: XR-Robotics/XRoboToolkit-Teleop-Sample-Python
79e5cb8a56e3455515ce1b476e993c764ec58739, BaseTeleopController._placo_setup.
Uses Placo itself; does not reimplement its numerical solver.
"""
import xml.etree.ElementTree as ET
import numpy as np
import placo


class PlacoIK:
    def __init__(self, urdf, side, velocity_limits, dt):
        if side not in ('left', 'right') or not np.isfinite(dt) or not 0 < dt <= .1:
            raise ValueError('invalid side or command duration')
        self.side, self.dt = side, dt
        self.arm_names = tuple(f'{side}_joint{i}' for i in range(1, 7))
        # This model is for IK only. The unmodified URDF remains in MoveIt/RViz.
        # Removing geometry avoids package:// mesh lookup in this private runtime.
        root = ET.fromstring(urdf)
        for link in root.findall('link'):
            for child in list(link):
                if child.tag in ('visual', 'collision'):
                    link.remove(child)
        self.robot = placo.RobotWrapper('.', placo.Flags.ignore_collisions,
                                       ET.tostring(root, encoding='unicode'))
        self.joint_names = tuple(self.robot.joint_names())
        self.bounds = {n: tuple(self.robot.get_joint_limits(n)) for n in self.joint_names}
        self.velocities = {}
        self.solver = placo.KinematicsSolver(self.robot)
        self.solver.dt = dt
        self.solver.mask_fbase(True)
        self.solver.enable_joint_limits(True)
        self.solver.enable_velocity_limits(True)
        for name in self.joint_names:
            if name not in self.arm_names:
                self.solver.mask_dof(name)
            else:
                value = float(velocity_limits[name])
                if not np.isfinite(value) or value <= 0:
                    raise ValueError('invalid joint velocity limit')
                self.velocities[name] = value
                self.robot.set_velocity_limit(name, value)
        self.robot.update_kinematics()
        self.frame = self.solver.add_frame_task(side+'_tcp', self.robot.get_T_world_frame(side+'_tcp'))
        # Local teleop tuning: prioritize keeping the TCP point over an
        # infeasible wrist rotation. Upstream's 1:1 uses metre/radian errors
        # and permitted ~28 mm peak drift on a 5-degree home rotation.
        self.frame.configure(side+'_tcp', 'soft', 1000.0, 1.0)
        self.manipulability = self.solver.add_manipulability_task(side+'_tcp', 'both', 1.0)
        self.manipulability.configure(side+'_manipulability', 'soft', 1e-2)

    def _feedback(self, feedback):
        for name in self.joint_names:
            if name not in feedback:
                raise ValueError('incomplete joint feedback')
            value = float(feedback[name]); lo, hi = self.bounds[name]
            if not np.isfinite(value) or value < lo-1e-9 or value > hi+1e-9:
                raise ValueError('invalid joint feedback: '+name)
            self.robot.set_joint(name, float(np.clip(value, lo, hi)))
        self.robot.update_kinematics()

    def forward(self, feedback):
        self._feedback(feedback)
        return self.robot.get_T_world_frame(self.side+'_tcp').copy()

    def step(self, feedback, world_target):
        target = np.asarray(world_target, dtype=float)
        if (target.shape != (4, 4) or not np.isfinite(target).all()
                or not np.allclose(target[3], [0, 0, 0, 1])
                or not np.allclose(target[:3,:3].T@target[:3,:3], np.eye(3), atol=1e-6)
                or not np.isclose(np.linalg.det(target[:3,:3]), 1., atol=1e-6)):
            raise ValueError('invalid target transform')
        # Always seed from measured joints. Never advance an unexecuted solution.
        self._feedback(feedback)
        self.frame.T_world_frame = target
        self.solver.solve(True)
        result = {name: float(self.robot.get_joint(name)) for name in self.arm_names}
        for name, value in result.items():
            lo, hi = self.bounds[name]
            if (not np.isfinite(value) or value < lo-1e-7 or value > hi+1e-7
                    or abs(value-feedback[name]) > self.velocities[name]*self.dt+1e-7):
                raise ValueError('IK result outside joint/velocity bounds')
            result[name] = float(np.clip(value, lo, hi))
        return result
