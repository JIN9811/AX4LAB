"""Isolated ROS integration: fake native MTC only; never run on physical domain."""
import os,sys,json,time,threading,tempfile,copy
assert os.environ['ROS_DOMAIN_ID']=='178'
sys.path.insert(0,'/workspace/tools')
import rclpy
from rclpy.node import Node
from rclpy.executors import MultiThreadedExecutor
from rclpy.action import ActionServer,ActionClient,CancelResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from std_msgs.msg import String
from moveit_task_constructor_msgs.action import ExecuteTaskSolution as Execute
from moveit_task_constructor_msgs.msg import Solution,SubTrajectory
from trajectory_msgs.msg import JointTrajectoryPoint
from mtc_repeat import Repeat

path='/tmp/rebot-repeat-test.json';open(path,'w').write(json.dumps({'task_id':'test-repeat'}))
rclpy.init(args=['--ros-args','-p','duration_s:=0.5','-p','manifest_path:='+path])
n=Node('repeat_test');group=ReentrantCallbackGroup();calls=[];cancels=[];fail=[False]
def native(h):
 assert h.request.solution.task_id=="test-repeat", "Forward canonical prepared solution"
 calls.append(len(h.request.solution.sub_trajectory));end=time.monotonic()+(.05 if len(calls)==1 else 1.)
 while time.monotonic()<end and not h.is_cancel_requested:time.sleep(.005)
 r=Execute.Result()
 if h.is_cancel_requested:cancels.append(True);h.canceled();r.error_code.val=-7
 elif fail[0]:h.abort();r.error_code.val=-4
 else:h.succeed();r.error_code.val=1
 return r
server=ActionServer(n,Execute,'/mtc_native/execute_task_solution',native,cancel_callback=lambda _:CancelResponse.ACCEPT,callback_group=group)
r=Repeat();ex=MultiThreadedExecutor(num_threads=8);ex.add_node(n);ex.add_node(r)
pub=n.create_publisher(String,'/hardware/output_status',10)
timer=n.create_timer(.02,lambda:pub.publish(String(data=json.dumps({'enabled':True,'fault':'','hold_requested':False}))))
spin=threading.Thread(target=ex.spin);spin.start()
client=ActionClient(n,Execute,'/execute_task_solution',callback_group=group)
def wait(f,t=8):
 end=time.monotonic()+t
 while not f.done() and time.monotonic()<end:time.sleep(.01)
 assert f.done(),'future timeout'
 return f.result()
s=Solution(task_id='test-repeat')
for a,b in [(0.,1.),(1.,2.),(2.,1.)]:
 st=SubTrajectory();st.trajectory.joint_trajectory.joint_names=['j'];st.trajectory.joint_trajectory.points=[JointTrajectoryPoint(positions=[a]),JointTrajectoryPoint(positions=[b])];s.sub_trajectory.append(st)
try:
 assert client.wait_for_server(timeout_sec=5.)
 time.sleep(.2);r.solution(s)
 canonical=copy.deepcopy(s);s.task_id="";s.sub_solution=[]
 bad=Solution(task_id='wrong');assert not wait(client.send_goal_async(Execute.Goal(solution=bad))).accepted
 h=wait(client.send_goal_async(Execute.Goal(solution=s)));assert h.accepted
 assert not wait(client.send_goal_async(Execute.Goal(solution=s))).accepted
 result=wait(h.get_result_async());assert result.status==4 and result.result.error_code.val==1
 assert calls[0]==3 and all(c==2 for c in calls[1:]) and len(calls)>=2 and cancels
 print('PASS: native forwarding, no overlapping Exec, approach once, closed-cycle repeat, deadline cancellation')
 calls.clear();cancels.clear();fail[0]=True
 h=wait(client.send_goal_async(Execute.Goal(solution=s)));assert h.accepted
 result=wait(h.get_result_async());assert result.status==6 and len(calls)==1
 print('PASS: native failure stops repetition')
 fail[0]=False;calls.clear()
 h=wait(client.send_goal_async(Execute.Goal(solution=s)));assert h.accepted
 wait(h.cancel_goal_async());result=wait(h.get_result_async());assert result.status==5
 print('PASS: user cancellation')
finally:
 r.stop_event.set();ex.shutdown();spin.join();r.destroy_node();n.destroy_node();rclpy.shutdown()
