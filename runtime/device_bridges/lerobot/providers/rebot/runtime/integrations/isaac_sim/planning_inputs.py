"""Isolated whole-route reservation and HOLD for the existing MTC worker."""
import json
import os
import time


def install(runtime):
    if os.environ.get('ROS_DOMAIN_ID')!='75':raise RuntimeError('Isaac route adapter requires ROS75')
    from rebot_vr_mock.object_lease import ScanLease
    from std_msgs.msg import String
    from std_srvs.srv import Trigger
    from control_msgs.action import FollowJointTrajectory as FJT
    runtime.scan_lease=ScanLease()
    publisher=runtime.node.create_publisher(String,'/planning/scan_lease/status',10)
    def lease(message):
        try:
            request=json.loads(message.data)
            result=runtime.scan_lease.request(request.get('op'),request.get('token'),time.monotonic(),bool(runtime.active))
            result.update(request_id=request.get('request_id'),simulation=True,domain=75)
            publisher.publish(String(data=json.dumps(result)))
        except (ValueError,TypeError):return
    subscription=runtime.node.create_subscription(String,'/planning/scan_lease/request',lease,10)
    def hold(request,response):
        for key in list(runtime.active):runtime.finish(key,FJT.Result.PATH_TOLERANCE_VIOLATED,'PhysX HOLD requested')
        runtime.target.update({n:q for n,q in runtime.actual.items() if '_gripper_' not in n})
        response.success=True;response.message='PhysX measured arm pose held; gripper target retained'
        return response
    service=runtime.node.create_service(Trigger,'/hardware/hold',hold)
    return publisher,subscription,service
