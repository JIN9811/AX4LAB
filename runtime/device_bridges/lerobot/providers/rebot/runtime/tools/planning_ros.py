"""Bounded ROS service/status helper for the physical planning lifecycle CLI."""
import argparse
import json
import time
import rclpy
from std_srvs.srv import Trigger, SetBool
from rcl_interfaces.srv import GetParameters,SetParameters
from rcl_interfaces.msg import Parameter,ParameterValue,ParameterType


def read_model(node):
    client = node.create_client(GetParameters, '/move_group/get_parameters')
    if not client.wait_for_service(timeout_sec=5):
        raise RuntimeError('MoveIt model unavailable')
    # The first request can race ROS discovery. Only retry this read, never a
    # torque, reset, or rearm request.
    for _ in range(3):
        future = client.call_async(GetParameters.Request(names=['robot_description']))
        rclpy.spin_until_future_complete(node, future, timeout_sec=3)
        if future.done():
            urdf = future.result().values[0].string_value
            if not urdf:
                raise RuntimeError('MoveIt returned an empty robot model')
            return urdf
        client.remove_pending_request(future)
    raise RuntimeError('MoveIt model timed out')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('op',choices=['feedback-modes','reset-communication','hold','torque-on','torque-off','reset-errors','reset-hold','ready','operator-ready','rearm','model-state','teach-start','teach-stop','teach-save'])
    parser.add_argument('--arm',choices=['left','right','both'],default='both')
    parser.add_argument('--name')
    args=parser.parse_args()
    if args.op=='teach-save' and not args.name:parser.error('teach-save requires --name')
    rclpy.init();node=rclpy.create_node('planning_lifecycle_request')
    try:
        if args.op=='operator-ready':
            client=node.create_client(Trigger,'/planning/operator_rearm')
            if not client.wait_for_service(timeout_sec=8):raise RuntimeError('Planning operator service unavailable')
            print(json.dumps(dict(success=True)));return
        if args.op=='model-state':
            from sensor_msgs.msg import JointState
            from rebot_vr_mock.planning_model_state import check_held_bounds
            samples=[]
            node.create_subscription(JointState,'/hardware/accepted_targets',lambda msg:samples.append(msg),10)
            urdf=read_model(node)
            end=time.monotonic()+3;sample=None
            while time.monotonic()<end:
                rclpy.spin_once(node,timeout_sec=.02)
                if samples:
                    msg=samples[-1];age=(node.get_clock().now().nanoseconds-(msg.header.stamp.sec*1000000000+msg.header.stamp.nanosec))/1e9
                    if 0<=age<=.1:sample=msg;break
            if sample is None:raise RuntimeError('No fresh retained target; model not refreshed')
            if len(sample.name)!=len(sample.position) or len(set(sample.name))!=len(sample.name):raise RuntimeError('Invalid retained target message')
            print(json.dumps(check_held_bounds(urdf,dict(zip(sample.name,sample.position)))));return
        if args.op=='ready':
            kind=GetParameters;name='/move_group/get_parameters';request=kind.Request(names=['planning_pipelines'])
        elif args.op in ('teach-start','teach-stop'):
            kind=SetBool;name=f'/hardware/teach/{args.arm}';request=kind.Request(data=args.op=='teach-start')
        elif args.op=='teach-save':
            kind=SetParameters;name='/teaching/save'
            request=kind.Request(parameters=[Parameter(name=key,value=ParameterValue(
                type=ParameterType.PARAMETER_STRING,string_value=value))
                for key,value in [('state_name',args.name),('arm',args.arm)]])
        elif args.op.startswith('torque-'):
            kind=SetBool;name=f'/hardware/torque/{args.arm}';request=kind.Request(data=args.op=='torque-on')
        elif args.op=='reset-communication':
            kind=Trigger;name='/hardware/reset_communication';request=kind.Request()
        elif args.op=='feedback-modes':
            kind=Trigger;name='/hardware/feedback_modes';request=kind.Request()
        elif args.op in ('hold','rearm','reset-errors','reset-hold'):
            name={'hold':'/hardware/hold','rearm':'/planning/rearm',
                  'reset-hold':f'/planning/recovery/hold/{args.arm}',
                  'reset-errors':f'/hardware/reset_errors/{args.arm}'}[args.op]
            kind=Trigger
            request=kind.Request()
        else:
            raise ValueError('Unknown lifecycle request')
        client=node.create_client(kind,name)
        if not client.wait_for_service(timeout_sec=12):raise RuntimeError(f'Service unavailable: {name}')
        future=client.call_async(request);rclpy.spin_until_future_complete(node,future,timeout_sec=15)
        if not future.done():raise RuntimeError(f'Service timeout: {name}')
        response=future.result()
        if args.op=='teach-save':
            if len(response.results)!=1:raise RuntimeError('Invalid teaching save response')
            result=response.results[0]
            print(json.dumps(dict(success=result.successful,message=result.reason)))
            if not result.successful:raise RuntimeError(result.reason)
        elif args.op=='ready':
            from controller_manager_msgs.srv import ListControllers
            pipelines=list(response.values[0].string_array_value)
            if 'ompl' not in pipelines:raise RuntimeError('OMPL not loaded')
            from planning_components import missing_components
            controllers=node.create_client(ListControllers,'/controller_manager/list_controllers')
            end=time.monotonic()+15
            pending=None;states={};missing=['Controller manager unavailable']
            while time.monotonic()<end:
                rclpy.spin_once(node,timeout_sec=.1)
                if pending is not None and pending.done():
                    states={c.name:c.state for c in pending.result().controller};pending=None
                missing=missing_components(node.get_node_names(),
                    {n for n,_ in node.get_service_names_and_types()},states)
                if not missing:break
                if pending is None and controllers.service_is_ready():
                    pending=controllers.call_async(ListControllers.Request())
            if missing:raise RuntimeError('Planning components not ready: '+', '.join(missing))
            print(json.dumps(dict(success=True,pipelines=pipelines)))
        else:
            print(json.dumps(dict(success=response.success,message=response.message)))
            if not response.success:raise RuntimeError(response.message)
    finally:
        node.destroy_node();rclpy.shutdown()

if __name__=='__main__':main()
