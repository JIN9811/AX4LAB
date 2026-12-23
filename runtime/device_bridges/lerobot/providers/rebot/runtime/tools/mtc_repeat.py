"""MTC panel Exec -> bounded repetition of the official MTC execution action.
No CAN, enable/disable, reset, gain or joint-target publishers.
"""
import copy,hashlib,json,threading,time
from pathlib import Path
import rclpy
from rclpy.node import Node
from rclpy.action import ActionServer,ActionClient,GoalResponse,CancelResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.qos import QoSProfile,DurabilityPolicy
from rosidl_runtime_py.convert import message_to_ordereddict
from moveit_task_constructor_msgs.action import ExecuteTaskSolution as Execute
from moveit_task_constructor_msgs.msg import Solution
from std_msgs.msg import String
from std_srvs.srv import Trigger
from rebot_vr_mock.mtc_repeat import cycle_solution,RepeatClock

def digest(message):
    return hashlib.sha256(json.dumps(message_to_ordereddict(message),sort_keys=True,separators=(",",":")).encode()).digest()

def matches_panel_solution(request, prepared):
    """Match the execution payload, not metadata discarded by RViz fillMessage.

    RViz reconstructs duration through floating point, losing at most 1 ns.
    Forward the stored original after validation, never the panel's scene diff.
    """
    if prepared is None or (request.task_id and request.task_id != prepared.task_id):return False
    if len(request.sub_trajectory)!=len(prepared.sub_trajectory):return False
    for incoming,original in zip(request.sub_trajectory,prepared.sub_trajectory):
        if incoming.execution_info!=original.execution_info:return False
        trajectory=copy.deepcopy(incoming.trajectory)
        for field in ('joint_trajectory','multi_dof_joint_trajectory'):
            a=getattr(trajectory,field);b=getattr(original.trajectory,field)
            if len(a.points)!=len(b.points):return False
            for x,y in zip(a.points,b.points):
                delta=(x.time_from_start.sec-y.time_from_start.sec)*10**9+x.time_from_start.nanosec-y.time_from_start.nanosec
                if abs(delta)>1:return False
                x.time_from_start=copy.deepcopy(y.time_from_start)
        if trajectory!=original.trajectory:return False
    return True

class Repeat(Node):
    def __init__(self):
        super().__init__('mtc_state_repeat')
        self.declare_parameter('duration_s',600.)
        self.declare_parameter('manifest_path','/workspace/.runtime/planning/mtc-repeat.json')
        self.duration=float(self.get_parameter('duration_s').value)
        if not 0<self.duration<=600.:raise ValueError('duration_s must be in (0,600]')
        self.lock=threading.Lock();self.busy=False;self.uncertain=False
        self.stop_event=threading.Event();self.approved=None;self.output={};self.received=0.
        self.group=ReentrantCallbackGroup()
        self.client=ActionClient(self,Execute,'/mtc_native/execute_task_solution',callback_group=self.group)
        self.server=ActionServer(self,Execute,'/execute_task_solution',self.execute,
            goal_callback=self.goal,cancel_callback=self.cancel,callback_group=self.group)
        self.create_subscription(Solution,'/solution',self.solution,
            QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL),callback_group=self.group)
        self.create_subscription(String,'/hardware/output_status',self.status,10,callback_group=self.group)
        self.create_subscription(String,'/trajectory_execution_event',self.stop_topic,10,callback_group=self.group)
        self.create_service(Trigger,'/mtc_repeat/stop',self.stop,callback_group=self.group)
        self.progress=self.create_publisher(String,'/mtc_repeat/status',10)
        self.get_logger().info('MTC Exec repeat ready; no motion until user presses Exec')
    def status(self,msg):
        try:self.output=json.loads(msg.data);self.received=time.monotonic()
        except ValueError:pass
    def healthy(self):
        o=self.output
        return time.monotonic()-self.received<1. and o.get('enabled') and not o.get('fault') and not o.get('hold_requested') and not o.get('recovery',{}).get('busy') and (not o.get('gravity_compensation') or o.get('gravity_ready'))
    def solution(self,msg):
        try:
            manifest=json.loads(Path(self.get_parameter('manifest_path').value).read_text())
            if msg.task_id!=manifest['task_id']:return
            cycle_solution(msg)
            with self.lock:
                if not self.busy:self.approved=copy.deepcopy(msg)
            self.get_logger().info('Complete State 1 / State 2 repeat solution available in MTC panel')
        except (ValueError,KeyError,OSError) as exc:self.get_logger().warning(str(exc))
    def goal(self,request):
        with self.lock:
            matched=matches_panel_solution(request.solution,self.approved)
            if self.busy or self.uncertain or not matched or not self.healthy() or not self.client.server_is_ready():
                self.get_logger().error(f'Exec rejected: busy={self.busy}, uncertain={self.uncertain}, complete_solution={matched}, healthy={bool(self.healthy())}, native_ready={self.client.server_is_ready()}')
                return GoalResponse.REJECT
            self.selected=copy.deepcopy(self.approved)
            self.busy=True;self.stop_event.clear();return GoalResponse.ACCEPT
    def cancel(self,handle):self.stop_event.set();return CancelResponse.ACCEPT
    def stop_topic(self,msg):
        if msg.data=='stop':self.stop_event.set()
    def stop(self,req,res):
        self.stop_event.set();res.success=True;res.message='Repeat cancellation requested; torque unchanged';return res
    def wait(self,future,timeout):
        end=time.monotonic()+timeout
        while rclpy.ok() and not future.done() and time.monotonic()<end:time.sleep(.02)
        if not future.done():raise TimeoutError('MTC action response timeout')
        return future.result()
    def late_cancel(self,future):
        try:
            handle=future.result()
            if handle and handle.accepted:handle.cancel_goal_async()
        except Exception:pass
    def publish(self,phase,clock,cycles):
        self.progress.publish(String(data=json.dumps(dict(phase=phase,remaining_s=clock.remaining(time.monotonic()),cycles=cycles))))
    def execute(self,handle):
        clock=RepeatClock(time.monotonic(),self.duration);cycles=0;active=None;future=None
        result=Execute.Result();result.error_code.val=-4
        try:
            full=copy.deepcopy(self.selected);cycle=cycle_solution(full)
            while not clock.expired(time.monotonic()) and not self.stop_event.is_set():
                if not self.healthy():raise RuntimeError('Physical owner is faulted/HOLD/stale')
                pending=self.client.send_goal_async(Execute.Goal(solution=full if cycles==0 else cycle))
                try:active=self.wait(pending,5.)
                except Exception:
                    pending.add_done_callback(self.late_cancel);self.uncertain=True;raise
                if not active.accepted:raise RuntimeError('Official MTC execution rejected')
                future=active.get_result_async()
                reason=None
                while not future.done():
                    if self.stop_event.is_set() or handle.is_cancel_requested:reason='stopped'
                    elif clock.expired(time.monotonic()):reason='completed'
                    elif not self.healthy():reason='fault'
                    if reason:
                        self.wait(active.cancel_goal_async(),5.)
                        terminal=self.wait(future,10.)
                        if reason=='fault':raise RuntimeError('Motor fault/HOLD/stale feedback; repeat canceled')
                        # No new trajectory after deadline; cancel must be terminal.
                        break
                    self.publish('running',clock,cycles);time.sleep(.1)
                terminal=self.wait(future,1.)
                active=None;future=None
                if reason:
                    if terminal.status not in (4,5) or terminal.result.error_code.val not in (1,-7):
                        raise RuntimeError('Native execution failed during stop: '+str(terminal.result.error_code.val))
                    break
                if terminal.status!=4 or terminal.result.error_code.val!=1:raise RuntimeError('Official MTC execution failed: '+str(terminal.result.error_code.val))
                cycles+=1
                handle.publish_feedback(Execute.Feedback(sub_id=cycles,sub_no=0))
            result.error_code.val=1
            self.publish('stopped' if self.stop_event.is_set() else 'completed',clock,cycles)
            if handle.is_cancel_requested:result.error_code.val=-7;handle.canceled()
            else:handle.succeed()
        except Exception as exc:
            self.get_logger().error(str(exc));self.publish('failed: '+str(exc),clock,cycles)
            if active is not None and future is not None and not future.done():
                try:self.wait(active.cancel_goal_async(),5.);self.wait(future,10.)
                except Exception:self.uncertain=True
            handle.abort()
        finally:
            with self.lock:self.busy=False
        return result

def main():
    rclpy.init();node=Repeat();ex=MultiThreadedExecutor(num_threads=4);ex.add_node(node)
    try:ex.spin()
    finally:
        node.stop_event.set()
        # Process shutdown does not send any torque command.
        ex.shutdown(timeout_sec=20.);node.destroy_node();rclpy.shutdown()
if __name__=='__main__':main()
