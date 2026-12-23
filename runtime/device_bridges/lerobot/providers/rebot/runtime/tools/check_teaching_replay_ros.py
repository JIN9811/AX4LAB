"""Isolated ROS adapter integration; synthetic owner only, no hardware access."""
import copy,json,os,threading,time,unittest
from functools import partial
import rclpy
from rclpy.action import ActionClient,ActionServer,GoalResponse,CancelResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from control_msgs.action import FollowJointTrajectory as FJT
from trajectory_msgs.msg import JointTrajectoryPoint
from sensor_msgs.msg import JointState
from std_msgs.msg import String
from rcl_interfaces.srv import SetParameters
from rcl_interfaces.msg import Parameter,ParameterValue,ParameterType,SetParametersResult
from planning_execution import PhysicalExecution
from teaching_replay import ReplayPath
from test_teaching_replay import request,controller
from rebot_vr_mock.side_identity import SIDE_SCHEMA


class AdapterReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('ROS_DOMAIN_ID')!='181':raise RuntimeError('Requires isolated domain181')
        cls.local=os.environ.get('TEACHING_REPLAY_BACKEND','sampler')=='local'
        rclpy.init(args=['--ros-args','-p',f'local_trajectory:={str(cls.local).lower()}'])
    @classmethod
    def tearDownClass(cls):rclpy.shutdown()
    def setUp(self):
        self.adapter=PhysicalExecution();self.node=rclpy.create_node('synthetic_replay_owner');self.group=ReentrantCallbackGroup();self.lock=threading.RLock()
        self.arm_servers=[];self.arm_handles={};self.gripper_delay=0.;self.malformed_ack=False
        self.buffers={};self.paths={};self.allowed={'left':False,'right':False};self.started=[];self.commands=[];self.elapsed=0.;self.cancel_events={};self.virtual_goals=[]
        self.actual={name:0. for side in ('left','right') for name in [*(f'{side}_joint{i}' for i in range(1,7)),*(f'{side}_gripper_joint{i}' for i in range(1,3))]}
        self.states=self.node.create_publisher(JointState,'/hardware/joint_states',10);self.targets=self.node.create_publisher(JointState,'/hardware/accepted_targets',10)
        self.samples=self.node.create_publisher(JointState,'/joint_states',10)
        self.health=self.node.create_publisher(String,'/hardware/output_status',10)
        self.node.create_subscription(String,'/planning/trajectory_command',self.load,10,callback_group=self.group)
        self.node.create_subscription(String,'/vr/status',self.authorization,10,callback_group=self.group)
        self.services=[]
        self.virtual=[]
        for side in ('left','right'):
            self.arm_servers.append(ActionServer(self.node,FJT,f'/{side}_arm_controller/follow_joint_trajectory',execute_callback=partial(self.sampler,side),goal_callback=lambda _:GoalResponse.ACCEPT,cancel_callback=lambda _:CancelResponse.ACCEPT,callback_group=self.group))
            self.services.append(self.node.create_service(SetParameters,f'/hardware/planning_gripper_position/{side}',lambda req,res,s=side:self.gripper(s,req,res),callback_group=self.group))
            self.virtual.append(ActionServer(self.node,FJT,f'/{side}_gripper_controller/follow_joint_trajectory',execute_callback=self.sync_gripper,goal_callback=lambda _:GoalResponse.ACCEPT,cancel_callback=lambda _:CancelResponse.ACCEPT,callback_group=self.group))
        self.timer=self.node.create_timer(.01,self.publish,callback_group=self.group)
        self.prepare=self.node.create_client(SetParameters,'/planning/prepare_teaching_replay',callback_group=self.group)
        self.clients={controller(s,k):ActionClient(self.node,FJT,f'/{controller(s,k)}/follow_joint_trajectory',callback_group=self.group) for s in ('left','right') for k in ('arm','gripper')}
        self.executor=MultiThreadedExecutor(num_threads=4);self.executor.add_node(self.adapter);self.executor.add_node(self.node)
        self.thread=threading.Thread(target=self.executor.spin);self.thread.start();self.addCleanup(self.cleanup)
        self.assertTrue(self.prepare.wait_for_service(timeout_sec=4))
        for client in self.clients.values():self.assertTrue(client.wait_for_server(timeout_sec=4))
        self.until(lambda:self.adapter.ready());time.sleep(1.1)
    def cleanup(self):
        with self.adapter.lock:
            if self.adapter.replay.busy:self.adapter.fail_replay_locked(self.adapter.replay,'Test cleanup')
        deadline=time.monotonic()+3
        while (self.adapter.replay.inflight or self.arm_handles) and time.monotonic()<deadline:time.sleep(.01)
        time.sleep(.1)
        self.adapter.action_workers.shutdown(wait=True);self.executor.shutdown(timeout_sec=3);self.thread.join(3)
        for server in [*self.adapter.servers,*self.virtual,*self.arm_servers]:server.destroy()
        for client in [*self.clients.values(),*self.adapter.sampler_clients.values(),*self.adapter.gripper_samplers.values()]:client.destroy()
        self.adapter.destroy_node();self.node.destroy_node()
    def until(self,predicate,timeout=5):
        deadline=time.monotonic()+timeout
        while not predicate() and time.monotonic()<deadline:time.sleep(.01)
        self.assertTrue(predicate(),'Synthetic replay condition timed out')
    def wait(self,future,timeout=5):self.until(future.done,timeout);return future.result()
    def rpc(self,body):
        p=Parameter(name='request',value=ParameterValue(type=ParameterType.PARAMETER_STRING,string_value=json.dumps(body)))
        return self.wait(self.prepare.call_async(SetParameters.Request(parameters=[p]))).results[0]
    def goal(self,name,path):
        goal=FJT.Goal();goal.trajectory.joint_names=path['joint_names']
        for row in path['points']:
            p=JointTrajectoryPoint(positions=row['positions'],velocities=row['velocities']);ns=round(row['time_from_start_s']*1e9)
            p.time_from_start.sec=ns//1000000000;p.time_from_start.nanosec=ns%1000000000;goal.trajectory.points.append(p)
        return self.wait(self.clients[name].send_goal_async(goal))
    def load(self,msg):
        command=json.loads(msg.data);side=command['side']
        with self.lock:
            if command['op']=='load':
                self.buffers[side]={'id':command['id'],'state':'ready','elapsed':0.}
                self.paths[side]=ReplayPath(controller(side,'arm'),{'joint_names':command['names'],'points':[{'time_from_start_s':p['t'],'positions':p['q'],'velocities':p['v']} for p in command['points']]})
            elif side in self.buffers and self.buffers[side]['id']==command['id']:self.buffers[side]['state']='canceled'
    def authorization(self,msg):
        data=json.loads(msg.data)
        with self.lock:
            self.allowed=data['allowed']
            self.cancel_events.update(data.get('planning_cancel_ids',{}))
            if any(self.allowed.values()):self.started.append(dict(self.allowed))
            for side,allowed in self.allowed.items():
                if allowed and side in self.buffers and self.buffers[side]['id']==data['trajectory_ids'].get(side) and self.buffers[side]['state']=='ready':self.buffers[side]['state']='running'
    def gripper(self,side,req,res):
        value=req.parameters[0].value.double_value
        time.sleep(self.gripper_delay)
        with self.lock:
            self.commands.append((side,value,self.elapsed))
            for i in (1,2):self.actual[f'{side}_gripper_joint{i}']=value/100.
        res.results=[] if self.malformed_ack else [SetParametersResult(successful=True,reason='synthetic')];return res
    async def sampler(self,side,handle):
        from rclpy.task import Future
        future=Future(executor=self.executor)
        with self.lock:self.arm_handles[side]=(handle,future)
        return await future
    def sync_gripper(self,handle):
        self.virtual_goals.append(handle.request);handle.succeed();result=FJT.Result();result.error_code=0;return result
    def publish(self):
        with self.lock:
            sampled=dict(self.actual)
            for side,(handle,future) in list(self.arm_handles.items()):
                tr=handle.request.trajectory;last=tr.points[-1];duration=last.time_from_start.sec+last.time_from_start.nanosec/1e9
                stamp=tr.header.stamp.sec+tr.header.stamp.nanosec/1e9
                seed=duration<=.051;started=stamp==0 or self.node.get_clock().now().nanoseconds/1e9>=stamp
                elapsed=duration if seed else self.elapsed
                if handle.is_cancel_requested:
                    handle.canceled();future.set_result(FJT.Result(error_code=0));del self.arm_handles[side];continue
                if started:
                    if seed:positions=list(last.positions)
                    else:
                        path=ReplayPath(controller(side,'arm'),{'joint_names':list(tr.joint_names),'points':[{'time_from_start_s':p.time_from_start.sec+p.time_from_start.nanosec/1e9,'positions':list(p.positions),'velocities':list(p.velocities)} for p in tr.points]})
                        positions=path.sample(elapsed)
                    sampled.update(zip(tr.joint_names,positions))
                    if self.allowed[side]:self.actual.update(zip(tr.joint_names,positions))
                    feedback=FJT.Feedback();feedback.header.stamp=self.node.get_clock().now().to_msg();feedback.joint_names=list(tr.joint_names)
                    feedback.desired.positions=positions;ns=round(elapsed*1e9);feedback.desired.time_from_start.sec=ns//1000000000;feedback.desired.time_from_start.nanosec=ns%1000000000
                    handle.publish_feedback(feedback)
                    if elapsed>=duration:
                        handle.succeed();future.set_result(FJT.Result(error_code=0));del self.arm_handles[side]
            for side,buffer in self.buffers.items():
                if buffer['state'] in ('running','done'):
                    buffer['elapsed']=self.elapsed;buffer['state']='done' if self.elapsed>=1. else 'running'
                    self.actual.update(zip(self.paths[side].names,self.paths[side].sample(self.elapsed)))
            state={'enabled':True,'fault':'','hold_requested':False,'local_trajectory':self.local,'feedback_errors':{},'planning_support':True,'side_schema':SIDE_SCHEMA,'local_trajectories':copy.deepcopy(self.buffers)}
            sample=JointState(name=list(self.actual),position=list(self.actual.values()));sample.header.stamp=self.node.get_clock().now().to_msg()
        self.states.publish(sample);self.targets.publish(sample);
        virtual_sample=JointState(name=list(sampled),position=list(sampled.values()));virtual_sample.header=sample.header;self.samples.publish(virtual_sample);
        self.health.publish(String(data=json.dumps(state)))
    def test_four_goals_wait_and_grippers_follow_owner_time(self):
        body=request(('left','right'));self.assertTrue(self.rpc(body).successful);handles=[]
        items=list(body['controllers'].items())
        for name,path in items[:3]:
            handle=self.goal(name,path);self.assertTrue(handle.accepted);handles.append(handle)
        time.sleep(.15);self.assertFalse(self.started);self.assertFalse(self.commands)
        handles.append(self.goal(*items[3]));self.assertTrue(handles[-1].accepted)
        self.until(lambda:len(self.commands)>=2);self.assertTrue(all(row['left'] and row['right'] for row in self.started))
        with self.lock:self.elapsed=.25
        self.until(lambda:sum(abs(value-.3125)<1e-8 for _,value,_ in self.commands)>=2)
        time.sleep(.12);self.assertTrue(all(value<=.3125+1e-8 for _,value,_ in self.commands))
        if not self.local:
            from types import SimpleNamespace
            feedback=FJT.Feedback();feedback.joint_names=[f'left_joint{i}' for i in range(1,7)]
            source_ns=self.adapter.replay.sampler['start_ns']-5000000
            feedback.header.stamp.sec=source_ns//1000000000;feedback.header.stamp.nanosec=source_ns%1000000000
            feedback.desired.time_from_start.sec=-1;feedback.desired.time_from_start.nanosec=995000000
            self.adapter.replay_sampler_feedback(self.adapter.replay,'left',SimpleNamespace(feedback=feedback))
            self.assertEqual(self.adapter.replay.state,'active')
        with self.lock:self.elapsed=1.
        for handle in handles:self.assertEqual(self.wait(handle.get_result_async()).status,4)
        self.until(lambda:not any(self.allowed.values()));self.assertTrue(any(abs(value-2.)<1e-8 for _,value,_ in self.commands))
    def test_missing_peer_and_mismatch_have_zero_movement(self):
        body=request();body['ttl_s']=.35;self.assertTrue(self.rpc(body).successful)
        handle=self.goal(controller('left','arm'),body['controllers'][controller('left','arm')]);self.assertTrue(handle.accepted)
        self.assertEqual(self.wait(handle.get_result_async()).status,6);self.assertFalse(self.started);self.assertFalse(self.commands)
        late=self.goal(controller('left','gripper'),body['controllers'][controller('left','gripper')]);self.assertFalse(late.accepted)
        body=request();body['id']='take-2';self.assertTrue(self.rpc(body).successful)
        handle=self.goal(controller('left','arm'),body['controllers'][controller('left','arm')]);self.assertTrue(handle.accepted)
        bad=copy.deepcopy(body['controllers'][controller('left','gripper')]);bad['points'][-1]['positions']=[.021,.021]
        self.assertFalse(self.goal(controller('left','gripper'),bad).accepted)
        self.assertEqual(self.wait(handle.get_result_async()).status,6);self.assertFalse(self.started);self.assertFalse(self.commands)
    def test_cancel_revokes_whole_cohort_and_wrong_id_does_not(self):
        body=request(('left','right'));self.assertTrue(self.rpc(body).successful)
        handles=[self.goal(name,path) for name,path in body['controllers'].items()];self.assertTrue(all(h.accepted for h in handles))
        self.until(lambda:len(self.commands)>=2)
        self.assertFalse(self.rpc({'op':'cancel','id':'unrelated'}).successful);self.assertEqual(self.adapter.replay.state,'active')
        self.assertTrue(self.rpc({'op':'cancel','id':'take-1'}).successful)
        for handle in handles:self.assertEqual(self.wait(handle.get_result_async()).status,6)
        self.until(lambda:not any(self.allowed.values()));count=len(self.commands);time.sleep(.1);self.assertEqual(len(self.commands),count)
    def test_exceptional_ack_remains_unknown_but_authoritative_rejection_clears(self):
        from rclpy.task import Future
        failed=Future();self.adapter.replay_pending_commands.add(failed)
        failed.set_exception(RuntimeError('synthetic transport failure'));self.adapter.replay_gripper_acknowledged(failed)
        self.assertIn(failed,self.adapter.replay_pending_commands)
        rejected=Future();self.adapter.replay_pending_commands.add(rejected)
        rejected.set_result(SetParameters.Response(results=[SetParametersResult(successful=False,reason='rejected')]))
        self.adapter.replay_gripper_acknowledged(rejected);self.assertNotIn(rejected,self.adapter.replay_pending_commands)
        self.assertIn(failed,self.adapter.replay_pending_commands)
    def test_late_valid_ack_blocks_replacement_until_authoritative_result(self):
        self.gripper_delay=.8;body=request();self.assertTrue(self.rpc(body).successful)
        handles=[self.goal(name,path) for name,path in body['controllers'].items()]
        for handle in handles:self.assertEqual(self.wait(handle.get_result_async()).status,6)
        self.assertTrue(self.adapter.replay_pending_commands)
        next_body=request();next_body['id']='take-2';self.assertFalse(self.rpc(next_body).successful)
        self.until(lambda:not self.adapter.replay_pending_commands)
        self.assertTrue(self.rpc(next_body).successful)
    def test_malformed_ack_keeps_unknown_latched(self):
        self.malformed_ack=True;body=request();self.assertTrue(self.rpc(body).successful)
        handles=[self.goal(name,path) for name,path in body['controllers'].items()]
        results=[self.wait(handle.get_result_async()) for handle in handles]
        self.assertTrue(all(r.status==6 for r in results));self.assertTrue(self.adapter.replay_pending_commands)
        self.assertTrue(any('UNKNOWN' in r.result.error_string for r in results))
        if not self.local:self.assertFalse(self.started)
        next_body=request();next_body['id']='take-2';self.assertFalse(self.rpc(next_body).successful)
        self.assertFalse(self.goal(controller('left','arm'),body['controllers'][controller('left','arm')]).accepted)
    def test_ordinary_arm_completion_manual_gripper_and_arm_cancel_are_preserved(self):
        body=request();name=controller('left','arm');arm=self.goal(name,body['controllers'][name]);self.assertTrue(arm.accepted)
        self.until(lambda:self.allowed['left'])
        with self.lock:self.elapsed=1.
        self.assertEqual(self.wait(arm.get_result_async()).status,4);self.until(lambda:not any(self.allowed.values()))
        grip_name=controller('left','gripper');grip=self.goal(grip_name,body['controllers'][grip_name]);self.assertTrue(grip.accepted)
        self.assertEqual(self.wait(grip.get_result_async()).status,4);self.assertEqual(len(self.commands),1);self.assertAlmostEqual(self.commands[0][1],2.)
        self.assertEqual(len(self.virtual_goals),1)
        path=copy.deepcopy(body['controllers'][name]);path['points'][0]['positions']=[.02]*6;path['points'][-1]['positions']=[.04]*6
        with self.lock:self.elapsed=0.
        arm=self.goal(name,path);self.assertTrue(arm.accepted);self.until(lambda:self.allowed['left'])
        with self.lock:self.elapsed=.25
        self.until(lambda:self.actual['left_joint1']>.02)
        self.wait(arm.cancel_goal_async());self.assertEqual(self.wait(arm.get_result_async()).status,5)
        self.until(lambda:bool(self.cancel_events.get('left')) and not self.allowed['left'])
        with self.lock:held=list(self.actual.values())
        time.sleep(.1)
        with self.lock:self.assertEqual(list(self.actual.values()),held)


if __name__=='__main__':unittest.main(verbosity=2)
