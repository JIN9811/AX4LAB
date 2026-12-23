"""Read-only measured pose -> Pinocchio gravity torques. No CAN/motor commands."""
from pathlib import Path
import rclpy
from rclpy.node import Node
from sensor_msgs.msg import JointState
from rebot_vr_mock.model import build_model
from rebot_vr_mock.gravity_model import GravityModel
from rebot_vr_mock.gravity_feedforward import GravityBlend

class GravityPublisher(Node):
    def __init__(self):
        super().__init__('rebot_gravity_feedforward')
        root=Path(__file__).resolve().parents[1]
        xml,_=build_model(root/'src/rebot_vr_mock/vendor')
        self.model=GravityModel(xml)
        self.publisher=self.create_publisher(JointState,'/hardware/gravity_feedforward',1)
        self.create_subscription(JointState,'/hardware/joint_states',self.update,1)
        self.last_error=None
    def update(self,msg):
        try:
            age=self.get_clock().now().nanoseconds/1e9-(msg.header.stamp.sec+msg.header.stamp.nanosec/1e9)
            if not 0<=age<=.1:raise ValueError('Stale gravity observation')
            if len(msg.name)!=len(msg.position) or len(set(msg.name))!=len(msg.name):raise ValueError('Invalid observation')
            values=dict(zip(msg.name,msg.position));torque=self.model.compute(values)
            GravityBlend.valid(torque[:6]);GravityBlend.valid(torque[6:])
            out=JointState();out.header=msg.header;out.name=self.model.names
            out.position=[values[n] for n in out.name];out.effort=torque
            self.publisher.publish(out);self.last_error=None
        except ValueError as exc:
            if str(exc)!=self.last_error:self.get_logger().error(str(exc));self.last_error=str(exc)

def main():
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--ipc-address',help='Use local measured-pose datagrams instead of ROS state/display topics')
    args,ros_args=p.parse_known_args()
    if args.ipc_address:
        from rebot_vr_mock.gravity_ipc import GravityServer
        root=Path(__file__).resolve().parents[1]
        xml,_=build_model(root/'src/rebot_vr_mock/vendor');model=GravityModel(xml)
        with GravityServer(args.ipc_address,model.compute) as server:
            try:
                while True:server.step()
            except KeyboardInterrupt:pass
        return
    rclpy.init(args=ros_args);n=GravityPublisher()
    try:rclpy.spin(n)
    except KeyboardInterrupt:pass
    finally:
        n.destroy_node()
        if rclpy.ok():rclpy.shutdown()
if __name__=='__main__':main()
