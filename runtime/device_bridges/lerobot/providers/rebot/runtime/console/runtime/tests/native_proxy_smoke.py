#!/usr/bin/env python3
"""Real MTC MoveGroup -> physical proxy -> synthetic owner. No hardware/network."""
import copy
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import unittest
import yaml
from rclpy.action import ActionClient
from sensor_msgs.msg import JointState
from moveit_task_constructor_msgs.action import ExecuteTaskSolution
from moveit_task_constructor_msgs.msg import SubTrajectory
from trajectory_msgs.msg import JointTrajectoryPoint
from check_teaching_replay_ros import AdapterReplay
from test_teaching_replay import request

JOINTS = [f'{side}_'+('joint' if i<6 else 'gripper_joint')+str(i+1 if i<6 else i-5)
          for side in ('left','right') for i in range(8)]
URDF = '<robot name="native_proxy_fixture"><link name="base"/>'
for i,name in enumerate(JOINTS):
    grip='gripper' in name
    URDF += f'<link name="link{i}"/><joint name="{name}" type="{"prismatic" if grip else "revolute"}"><parent link="base"/><child link="link{i}"/><axis xyz="0 0 1"/><limit lower="0" upper="{.047 if grip else 2.}" velocity="{.1 if grip else 1.}" effort="10"/></joint>'
URDF += '</robot>'
SRDF='<robot name="native_proxy_fixture">'
for side in ('left','right'):
    for kind in ('arm','gripper'):
        names=[n for n in JOINTS if n.startswith(side) and ('gripper' in n)==(kind=='gripper')]
        SRDF+=f'<group name="{side}_{kind}">'+''.join(f'<joint name="{n}"/>' for n in names)+'</group>'
    SRDF+=f'<group name="{side}_teaching"><group name="{side}_arm"/><group name="{side}_gripper"/></group>'
SRDF+='<group name="both_arms"><group name="left_arm"/><group name="right_arm"/></group><group name="both_teaching"><group name="left_teaching"/><group name="right_teaching"/></group></robot>'

class NativeProxy(AdapterReplay):
    # Base cases run independently in check_teaching_replay_ros.py.
    test_four_goals_wait_and_grippers_follow_owner_time=None
    test_missing_peer_and_mismatch_have_zero_movement=None
    test_cancel_revokes_whole_cohort_and_wrong_id_does_not=None
    test_ordinary_arm_completion_manual_gripper_and_arm_cancel_are_preserved=None
    test_late_valid_ack_blocks_replacement_until_authoritative_result=None
    test_malformed_ack_keeps_unknown_latched=None

    def setUp(self):
        super().setUp()
        self.temp=tempfile.TemporaryDirectory(prefix='native-proxy-')
        self.root=Path(self.temp.name)
        self.native=ActionClient(self.node,ExecuteTaskSolution,'/mtc_native/execute_task_solution',callback_group=self.group)
        names={name:path['joint_names'] for name,path in request(('left','right'))['controllers'].items()}
        params=dict(robot_description=URDF,robot_description_semantic=SRDF,planning_pipelines=['ompl'],default_planning_pipeline='ompl',
                    capabilities='move_group/ExecuteTaskSolutionCapability',allow_trajectory_execution=True,moveit_manage_controllers=False,
                    moveit_controller_manager='moveit_simple_controller_manager/MoveItSimpleControllerManager')
        params['ompl']=dict(planning_plugins=['ompl_interface/OMPLPlanner'])
        params['trajectory_execution']=dict(allowed_goal_duration_margin=3.,allowed_start_tolerance=0.)
        params['moveit_simple_controller_manager']={'controller_names':list(names)}
        for name,joints in names.items():
            params['moveit_simple_controller_manager'][name]=dict(type='FollowJointTrajectory',action_ns='follow_joint_trajectory',default=True,joints=joints)
        config=self.root/'move_group.yaml';config.write_text(yaml.safe_dump({'move_group':{'ros__parameters':params}}))
        self.log=(self.root/'move_group.log').open('w+')
        self.move_group=subprocess.Popen(['/opt/ros/jazzy/lib/moveit_ros_move_group/move_group','--ros-args','--params-file',str(config),
                                         '-r','execute_task_solution:=/mtc_native/execute_task_solution','-r','joint_states:=/hardware/joint_states'],stdout=self.log,stderr=subprocess.STDOUT)
        self.addCleanup(self.native_cleanup)
        self.assertTrue(self.native.wait_for_server(timeout_sec=10))
        time.sleep(.5)
        self.native_fail_gripper=False

    def native_cleanup(self):
        self.move_group.send_signal(signal.SIGINT)
        try:self.move_group.wait(timeout=8)
        except subprocess.TimeoutExpired:self.move_group.kill();self.move_group.wait()
        print('Native MoveGroup teardown exit:',self.move_group.returncode,'(installed MoveIt destructor fault if -11)')
        self.native.destroy();self.log.seek(0);print(self.log.read());self.log.close();self.temp.cleanup()

    def gripper(self,side,req,res):
        if getattr(self,'native_fail_gripper',False):
            from rcl_interfaces.msg import SetParametersResult
            res.results=[SetParametersResult(successful=False,reason='synthetic service failure')];return res
        return super().gripper(side,req,res)

    def begin_native(self):
        body=request(('left','right'));self.assertTrue(self.rpc(body).successful)
        goal=ExecuteTaskSolution.Goal();sub=SubTrajectory();sub.execution_info.controller_names=list(body['controllers'])
        sub.trajectory.joint_trajectory.joint_names=JOINTS
        for index in range(2):
            q={};v={}
            for path in body['controllers'].values():
                q.update(zip(path['joint_names'],path['points'][index]['positions']));v.update(zip(path['joint_names'],path['points'][index]['velocities']))
            point=JointTrajectoryPoint(positions=[q[n] for n in JOINTS],velocities=[v[n] for n in JOINTS]);point.time_from_start.sec=index
            sub.trajectory.joint_trajectory.points.append(point)
        sub.scene_diff.is_diff=True;sub.scene_diff.robot_state.is_diff=True
        sub.scene_diff.robot_state.joint_state.name=JOINTS;sub.scene_diff.robot_state.joint_state.position=[.02]*len(JOINTS)
        goal.solution.sub_trajectory=[sub]
        handle=self.wait(self.native.send_goal_async(goal));self.assertTrue(handle.accepted)
        self.until(lambda:len(self.commands)>=2,timeout=10)
        return handle

    def test_real_native_split_executes_all_four_paths_on_owner_clock(self):
        handle=self.begin_native()
        self.assertEqual(set(self.adapter.replay.joined),set(request(('left','right'))['controllers']))
        self.assertTrue(all(row['left'] and row['right'] for row in self.started))
        with self.lock:self.elapsed=.25
        self.until(lambda:sum(abs(value-.3125)<1e-8 for _,value,_ in self.commands)>=2)
        time.sleep(.1);self.assertTrue(all(value<=.3125+1e-8 for _,value,_ in self.commands))
        with self.lock:self.elapsed=1.
        result=self.wait(handle.get_result_async(),10)
        self.assertEqual(result.status,4);self.assertEqual(result.result.error_code.val,1)
        self.until(lambda:not any(self.allowed.values()))
        for side in ('left','right'):self.assertTrue(any(s==side and abs(v-2.)<1e-8 for s,v,_ in self.commands))

    def test_native_cancel_revokes_whole_prepared_cohort(self):
        handle=self.begin_native()
        self.wait(handle.cancel_goal_async());result=self.wait(handle.get_result_async(),10)
        self.assertNotEqual(result.status,4);self.assertNotEqual(result.result.error_code.val,1)
        self.until(lambda:not any(self.allowed.values()))
        count=len(self.commands);time.sleep(.1);self.assertEqual(count,len(self.commands))
        self.assertEqual(self.adapter.replay.state,'failed')

    def test_gripper_service_failure_aborts_native_and_revokes_arm_paths(self):
        handle=self.begin_native()
        self.native_fail_gripper=True
        with self.lock:self.elapsed=.25
        result=self.wait(handle.get_result_async(),10)
        self.assertNotEqual(result.status,4);self.assertNotEqual(result.result.error_code.val,1)
        self.until(lambda:not any(self.allowed.values()))
        count=len(self.commands);time.sleep(.1);self.assertEqual(count,len(self.commands))

# Only this module's native integration cases belong in this subclass.
for _name in dir(AdapterReplay):
    if _name.startswith('test_') and _name not in NativeProxy.__dict__:setattr(NativeProxy,_name,None)

class RealJtcNativeProxy(NativeProxy):
    """Actual installed ros2_control/JTC timing, with simulated hardware only."""
    test_real_native_split_executes_all_four_paths_on_owner_clock=None
    test_native_cancel_revokes_whole_prepared_cohort=None
    test_gripper_service_failure_aborts_native_and_revokes_arm_paths=None

    def setUp(self):
        super().setUp()
        self.assertFalse(self.local,'Real JTC test requires sampler backend')
        for server in [*self.arm_servers,*self.virtual]:server.destroy()
        self.arm_servers=[];self.virtual=[]
        self.node.destroy_publisher(self.samples)
        class Sink:
            def publish(self,message):pass
        self.samples=Sink()
        self.command_timing=[]
        feedback=self.adapter.replay_sampler_feedback
        def trace_feedback(cohort,side,message):
            point=message.feedback.desired;stamp=message.feedback.header.stamp
            elapsed=point.time_from_start.sec+point.time_from_start.nanosec/1e9
            if -.05<elapsed<.05 or elapsed>=1.:
                print('REAL_JTC_FEEDBACK',side,'desired',point.time_from_start.sec,point.time_from_start.nanosec,
                      'stamp',stamp.sec,stamp.nanosec,'now',self.node.get_clock().now().nanoseconds,'start',cohort.sampler['start_ns'],flush=True)
            return feedback(cohort,side,message)
        self.adapter.replay_sampler_feedback=trace_feedback
        self.virtual_states=self.node.create_subscription(JointState,'/joint_states',self.follow_jtc,10,callback_group=self.group)
        from std_msgs.msg import String
        from rclpy.qos import QoSProfile,DurabilityPolicy
        self.description=self.node.create_publisher(String,'/robot_description',QoSProfile(depth=1,durability=DurabilityPolicy.TRANSIENT_LOCAL))
        controlled='<ros2_control name="synthetic_only" type="system"><hardware><plugin>mock_components/GenericSystem</plugin></hardware>'
        for name in JOINTS:
            controlled+=f'<joint name="{name}"><command_interface name="position"/><state_interface name="position"><param name="initial_value">0</param></state_interface><state_interface name="velocity"><param name="initial_value">0</param></state_interface></joint>'
        controlled+='</ros2_control>'
        description=URDF.replace('</robot>',controlled+'</robot>')
        control={'controller_manager':{'ros__parameters':{'update_rate':100,'joint_state_broadcaster':{'type':'joint_state_broadcaster/JointStateBroadcaster'}}}}
        controllers=[]
        for side in ('left','right'):
            for kind in ('arm','gripper'):
                name=f'{side}_{kind}_controller';controllers.append(name)
                control['controller_manager']['ros__parameters'][name]={'type':'joint_trajectory_controller/JointTrajectoryController'}
                control[name]={'ros__parameters':{'joints':[n for n in JOINTS if n.startswith(side) and ('gripper' in n)==(kind=='gripper')],
                                                'command_interfaces':['position'],'state_interfaces':['position','velocity']}}
        config=self.root/'controllers.yaml';config.write_text(yaml.safe_dump(control))
        self.control_log=(self.root/'control.log').open('w+')
        self.control=subprocess.Popen(['/opt/ros/jazzy/lib/controller_manager/ros2_control_node','--ros-args','--params-file',str(config)],stdout=self.control_log,stderr=subprocess.STDOUT)
        self.addCleanup(self.control_cleanup)
        self.description.publish(String(data=description))
        spawn=subprocess.run(['/opt/ros/jazzy/lib/controller_manager/spawner','joint_state_broadcaster',*controllers,'--controller-manager-timeout','10'],capture_output=True,text=True,timeout=30)
        self.assertEqual(spawn.returncode,0,spawn.stdout+spawn.stderr)
        time.sleep(.25)

    def follow_jtc(self,msg):
        with self.lock:
            for name,q in zip(msg.name,msg.position):
                if 'gripper' not in name and self.allowed[name.split('_')[0]]:self.actual[name]=q

    def gripper(self,side,req,res):
        if hasattr(self,'command_timing'):
            sampler=getattr(self.adapter.replay,'sampler',None)
            clock=sampler['clocks'].get(side,{}) if sampler else {}
            self.command_timing.append((side,req.parameters[0].value.double_value,time.monotonic(),clock.get('elapsed')))
        return super().gripper(side,req,res)

    def control_cleanup(self):
        self.control.send_signal(signal.SIGINT)
        try:self.control.wait(timeout=5)
        except subprocess.TimeoutExpired:self.control.kill();self.control.wait()
        self.control_log.seek(0);print(self.control_log.read());self.control_log.close()

    def test_real_jtc_desired_time_drives_native_grippers_until_success(self):
        handle=self.begin_native();result=self.wait(handle.get_result_async(),10)
        self.assertEqual(result.status,4);self.assertEqual(result.result.error_code.val,1)
        self.until(lambda:not any(self.allowed.values()))
        for side in ('left','right'):
            rows=[row for row in self.command_timing if row[0]==side]
            self.assertGreater(len(rows),10)
            self.assertGreater(rows[-1][2]-rows[0][2],.8)
            self.assertAlmostEqual(rows[-1][1],2.)
            self.assertTrue(any(.1<row[1]<1.9 for row in rows))
            clocks=[row[3] for row in rows if row[3] is not None]
            self.assertTrue(all(a<=b for a,b in zip(clocks,clocks[1:])))
            print(side,'real JTC elapsed range:',rows[0][3],rows[-1][3],'commands:',len(rows))

    def test_bt_recording_runs_native_approach_and_real_jtc_replay(self):
        from btcpp_ros2_interfaces.action import ExecuteTree
        from std_srvs.srv import Trigger
        import hashlib,sqlite3
        binary=os.environ.get('BT_CONSOLE_BINARY','/build/install/rebot_bt_console/lib/rebot_bt_console/bt_console')
        self.assertTrue(Path(binary).is_file(),'Mount isolated BT build for full-chain test')
        directory=self.root/'recordings';directory.mkdir()
        data=dict(schema_version=1,id='full-chain',name='Native full chain',arm='both',robot='native_proxy_fixture',
                  model_sha256=hashlib.sha256((URDF+'\0'+SRDF).encode()).hexdigest(),source='/hardware/joint_states',units='ros_joint',
                  created_at='2026-11-17T10:00:00Z',joint_names=JOINTS,joint_units=['m' if 'gripper' in n else 'rad' for n in JOINTS],
                  points=[dict(time_from_start_s=t,positions=[q]*len(JOINTS)) for t,q in [(0.,0.),(.5,.01),(1.,.02)]])
        (directory/'full-chain.json').write_text(json.dumps(data))
        database=self.root/'warehouse.sqlite3'
        with sqlite3.connect(database) as db:
            db.executescript('CREATE TABLE WarehouseIndex (MangledTableName TEXT PRIMARY KEY, MessageMD5 BLOB NOT NULL, WarehouseCollectionName TEXT NOT NULL, WarehouseDatabaseName TEXT NOT NULL, MessageDataType TEXT NOT NULL); CREATE TABLE "T_moveit_robot_states@robot_states" (Data BLOB NOT NULL, M_id INTEGER PRIMARY KEY AUTOINCREMENT, M_creation_time INTEGER, M_robot_id BLOB, M_state_id BLOB); PRAGMA user_version=10;')
            db.execute('INSERT INTO WarehouseIndex VALUES (?,?,?,?,?)',('T_moveit_robot_states@robot_states',bytes.fromhex('fe4c0055306d1f60803220bb92cb9097'),'robot_states','moveit_robot_states','moveit_msgs::msg::RobotState'))
        params=dict(mode='planning',groot2_port=1688,tick_frequency=50,robot_description=URDF,robot_description_semantic=SRDF,
                    teaching_trajectory_directory=str(directory),planning_pipelines=['ompl'],warehouse_host=str(database),warehouse_port=0,
                    warehouse_plugin='warehouse_ros_sqlite::DatabaseConnection')
        params['ompl.planning_plugins']=['ompl_interface/OMPLPlanner']
        params['ompl.response_adapters']=['default_planning_response_adapters/AddTimeOptimalParameterization']
        for name in JOINTS:
            params[f'robot_description_planning.joint_limits.{name}.has_acceleration_limits']=True
            params[f'robot_description_planning.joint_limits.{name}.max_acceleration']=1.
        config=self.root/'bt.yaml';config.write_text(yaml.safe_dump({'bt_console':{'ros__parameters':params}}))
        log=(self.root/'bt.log').open('w+');process=subprocess.Popen([binary,'--ros-args','--params-file',str(config)],stdout=log,stderr=subprocess.STDOUT)
        def cleanup_bt():
            process.send_signal(signal.SIGINT)
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:process.kill();process.wait()
            log.seek(0);print(log.read());log.close()
        self.addCleanup(cleanup_bt)
        client=ActionClient(self.node,ExecuteTree,'/bt_console/execute_tree',callback_group=self.group)
        info=self.node.create_client(Trigger,'/bt_console/info',callback_group=self.group)
        self.assertTrue(client.wait_for_server(timeout_sec=10));self.assertTrue(info.wait_for_service(timeout_sec=5))
        self.until(lambda:json.loads(self.wait(info.call_async(Trigger.Request())).message)['ready'])
        xml='<root BTCPP_format="4"><BehaviorTree ID="fixture"><ReplayTrajectory name="replay" trajectory="full-chain" speed="1"/></BehaviorTree></root>'
        handle=self.wait(client.send_goal_async(ExecuteTree.Goal(target_tree='fixture',payload=json.dumps(dict(run_id='native-full',xml=xml)))))
        self.assertTrue(handle.accepted);result=self.wait(handle.get_result_async(),30)
        self.assertEqual(result.status,4,result.result.return_message)
        self.until(lambda:not any(self.allowed.values()))
        for name in JOINTS:self.assertAlmostEqual(self.actual[name],.02,places=5)
        self.assertTrue(any(0.<value<2. for _,value,_ in self.commands),'Grippers did not follow timed recorded path')
        client.destroy();self.node.destroy_client(info)

    def test_real_jtc_native_cancel_revokes_arm_and_gripper(self):
        handle=self.begin_native();self.until(lambda:any(value>.05 for _,value,_ in self.commands))
        self.wait(handle.cancel_goal_async());result=self.wait(handle.get_result_async(),10)
        self.assertNotEqual(result.status,4);self.until(lambda:not any(self.allowed.values()))
        count=len(self.commands);time.sleep(.1);self.assertEqual(count,len(self.commands))

if __name__=='__main__':unittest.main(verbosity=2)
