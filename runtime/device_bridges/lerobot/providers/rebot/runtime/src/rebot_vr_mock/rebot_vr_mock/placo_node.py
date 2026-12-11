"""Mock pose-topic adapter for the upstream Placo solver. No motor transport."""
import xml.etree.ElementTree as ET
import numpy as np
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from geometry_msgs.msg import PoseStamped
from sensor_msgs.msg import JointState
from scipy.spatial.transform import Rotation
from .placo_ik import PlacoIK


class PlacoPoseBridge(Node):
    def __init__(self):
        super().__init__('placo_pose_bridge', automatically_declare_parameters_from_overrides=True)
        urdf = self.get_parameter('robot_description').value
        plugins = ET.fromstring(urdf).findall('ros2_control/hardware/plugin')
        if len(plugins) != 2 or any(p.text != 'mock_components/GenericSystem' for p in plugins):
            raise ValueError('Placo bridge requires two GenericSystem mock arms')
        dt = self.get_parameter('command_duration_s').value
        sides = ('left', 'right')
        velocities = {f'{side}_joint{i}': self.get_parameter(
            f'robot_description_planning.joint_limits.{side}_joint{i}.max_velocity').value
            for side in sides for i in range(1,7)}
        self.solvers = {s: PlacoIK(urdf,s,velocities,dt) for s in sides}
        self.feedback, self.feedback_stamp = {}, -float('inf')
        self.mounts = {s: ik.robot.get_T_world_frame(s+'_base_link').copy() for s,ik in self.solvers.items()}
        self.outputs = {s:self.create_publisher(JointState,f'/{s}/ik_targets',1) for s in sides}
        self.create_subscription(JointState,'/joint_states',self.on_feedback,qos_profile_sensor_data)
        for side in sides:
            self.create_subscription(PoseStamped,f'/{side}/target_pose',lambda m,s=side:self.on_target(s,m),1)
        self.get_logger().info('MOCK: world pose -> Placo soft frame task -> joint targets; no physical backend')

    def now_s(self):
        return self.get_clock().now().nanoseconds/1e9

    @staticmethod
    def stamp_s(stamp):
        return stamp.sec+stamp.nanosec/1e9

    def fresh(self, stamp):
        return -.03 <= self.now_s()-stamp <= .1

    def on_feedback(self, msg):
        stamp=self.stamp_s(msg.header.stamp)
        if (not self.fresh(stamp) or stamp<self.feedback_stamp or len(msg.name)!=len(msg.position)
                or len(set(msg.name))!=len(msg.name) or not np.isfinite(msg.position).all()):
            return
        values=dict(zip(msg.name,msg.position))
        bounds=self.solvers['left'].bounds
        if not all(n in values and lo-1e-9<=values[n]<=hi+1e-9 for n,(lo,hi) in bounds.items()):
            return
        self.feedback,self.feedback_stamp=values,stamp

    def on_target(self, side, msg):
        result=JointState()
        result.header=msg.header  # Preserve the target lease, never refresh stale input.
        result.name=list(self.solvers[side].arm_names)
        if (self.fresh(self.stamp_s(msg.header.stamp)) and self.fresh(self.feedback_stamp)
                and msg.header.frame_id==side+'_base_link'):
            try:
                p=msg.pose.position;q=msg.pose.orientation
                quaternion=np.array([q.x,q.y,q.z,q.w])
                if not np.isfinite(quaternion).all() or abs(np.linalg.norm(quaternion)-1)>.001:
                    raise ValueError('invalid target quaternion')
                goal=np.eye(4);goal[:3,3]=[p.x,p.y,p.z]
                goal[:3,:3]=Rotation.from_quat(quaternion).as_matrix()
                solved=self.solvers[side].step(self.feedback,self.mounts[side]@goal)
                result.position=[solved[n] for n in result.name]
            except (ValueError,RuntimeError) as exc:
                self.get_logger().warning(f'{side} Placo target rejected: {exc}',throttle_duration_sec=5.)
        # Empty result holds only this arm using the existing supervisor contract.
        self.outputs[side].publish(result)


def main():
    rclpy.init()
    node=PlacoPoseBridge()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node();rclpy.shutdown()


if __name__=='__main__':
    main()
