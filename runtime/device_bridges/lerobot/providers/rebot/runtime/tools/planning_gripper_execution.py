"""RViz gripper trajectories -> the existing CAN owner's impedance target service.

No independent CAN connection, torque switches, arm targets or global HOLD calls.
"""
import math,time
import rclpy
from functools import partial
from control_msgs.action import FollowJointTrajectory as FJT
from rclpy.action import ActionServer,ActionClient,GoalResponse,CancelResponse
from rcl_interfaces.srv import SetParameters
from rcl_interfaces.msg import Parameter,ParameterValue,ParameterType
from rebot_vr_mock.planning_gripper import trajectory_target, trajectory_position
from rclpy.task import Future
from teaching_replay import motor_target
from rebot_vr_mock.gripper_coordinates import finger_to_motor, model_finger_position

class GripperExecution:
    def init_gripper_execution(self):
        self.gripper_reserved=set();self.gripper_services={};self.gripper_samplers={}
        for side in ('left','right'):
            self.gripper_services[side]=self.create_client(SetParameters,f'/hardware/planning_gripper_position/{side}',callback_group=self.group)
            self.gripper_samplers[side]=ActionClient(self,FJT,f'/{side}_gripper_controller/follow_joint_trajectory',callback_group=self.group)
            self.servers.append(ActionServer(self,FJT,f'/physical_{side}_gripper_controller/follow_joint_trajectory',
                goal_callback=lambda g,s=side:self.gripper_goal(s,g),
                execute_callback=partial(self.execute_gripper_async,side),
                cancel_callback=lambda h,s=side:self.cancel_replay_goal(s,'gripper',h),callback_group=self.group))

    def gripper_goal(self,side,goal):
        try:
            if self.claim_replay_goal(side,'gripper',goal):return GoalResponse.ACCEPT
        except ValueError as exc:self.get_logger().warning(str(exc));return GoalResponse.REJECT
        with self.lock:
            try:
                if self.replay.busy or self.replay_validating or self.replay_pending_commands or self.replay_pending_samplers:raise ValueError('Gripper reserved by teaching replay or unresolved acknowledgement')
                if self.scan_lease.token is not None:raise ValueError('Gripper reserved by object scan')
                if not self.ready() or side in self.gripper_reserved or any(self.active.values()) or self.reserved:
                    raise ValueError('Gripper requires healthy idle planning')
                tr=goal.trajectory
                if not tr.points:raise ValueError('Empty gripper trajectory')
                previous=-1.
                for point in tr.points:
                    trajectory_position(side,tr.joint_names,point.positions)
                    stamp=point.time_from_start.sec+point.time_from_start.nanosec/1e9
                    if stamp<0 or stamp<=previous:raise ValueError('Invalid gripper timing')
                    previous=stamp
                # This endpoint executor sends only the final opening to the
                # impedance owner. MTC prefix points include actual feedback,
                # which may lie slightly beyond the command range. Keep those
                # coordinates; enforce the range on the command we will send.
                # Timed teaching replay is validated separately above.
                trajectory_target(side,tr.joint_names,tr.points[-1].positions)
                self.gripper_reserved.add(side)
                return GoalResponse.ACCEPT
            except ValueError as exc:
                self.get_logger().warning(str(exc));return GoalResponse.REJECT

    def execute_gripper(self,side,handle):
        with self.lock:cohort=self.replay_goals.get(f'physical_{side}_gripper_controller')
        if cohort:return self.execute_replay_gripper(side,handle,cohort)
        result=FJT.Result();result.error_code=FJT.Result.INVALID_GOAL
        try:
            tr=handle.request.trajectory;target=trajectory_target(side,tr.joint_names,tr.points[-1].positions)
            service=self.gripper_services[side]
            if not service.wait_for_service(timeout_sec=1.):raise RuntimeError('Physical gripper service unavailable')
            if handle.is_cancel_requested:
                handle.canceled();result.error_string='Canceled before command';return result
            with self.lock:
                if not self.ready():raise RuntimeError('Physical owner unavailable')
            request=SetParameters.Request(parameters=[Parameter(name='motor_radians',value=ParameterValue(type=ParameterType.PARAMETER_DOUBLE,double_value=target))])
            response=self.wait(service.call_async(request),2.)
            if len(response.results)!=1 or not response.results[0].successful:
                raise RuntimeError(response.results[0].reason if response.results else 'Gripper command rejected')
            duration=tr.points[-1].time_from_start.sec+tr.points[-1].time_from_start.nanosec/1e9
            deadline=time.monotonic()+max(2.,duration+2.)
            while time.monotonic()<deadline:
                if handle.is_cancel_requested:
                    handle.canceled();result.error_string='Canceled; existing gripper target retained, no torque release';return result
                with self.lock:
                    if not self.ready():raise RuntimeError('Physical owner unavailable during gripper execution')
                    actual=dict(self.actual)
                raw=finger_to_motor(side,actual.get(f'{side}_gripper_joint1',float('nan')))
                if math.isfinite(raw) and abs(raw-target)<=.08:
                    # Update the virtual finger geometry only AFTER real arrival.
                    from trajectory_msgs.msg import JointTrajectoryPoint
                    from builtin_interfaces.msg import Duration
                    goal=FJT.Goal();goal.trajectory.joint_names=list(tr.joint_names)
                    positions=[model_finger_position(side,actual[n]) for n in tr.joint_names]
                    # Physical arrival is established above. Only the virtual
                    # 100 Hz sampler needs to catch up before acknowledging.
                    goal.trajectory.points=[JointTrajectoryPoint(positions=positions,time_from_start=Duration(nanosec=20000000))]
                    sampler=self.gripper_samplers[side]
                    if not sampler.wait_for_server(timeout_sec=1.):raise RuntimeError('Gripper model sync unavailable')
                    sync=self.wait(sampler.send_goal_async(goal),2.)
                    if not sync.accepted:raise RuntimeError('Gripper model sync rejected')
                    done=self.wait(sync.get_result_async(),3.)
                    if done.status!=4 or done.result.error_code!=0:raise RuntimeError('Gripper model sync failed')
                    handle.succeed();result.error_code=0;result.error_string='Measured gripper target reached';return result
                time.sleep(.02)
            result.error_code=FJT.Result.GOAL_TOLERANCE_VIOLATED
            raise RuntimeError('Gripper did not reach requested opening (object/contact possible); target retained')
        except Exception as exc:
            self.get_logger().error(str(exc));handle.abort();result.error_string=str(exc);return result
        finally:
            with self.lock:self.gripper_reserved.discard(side)

    async def execute_gripper_async(self,side,handle):
        result=Future(executor=self.executor);job=self.action_workers.submit(self.execute_gripper,side,handle)
        def finished(future):
            try:result.set_result(future.result())
            except Exception as exc:result.set_exception(exc)
        job.add_done_callback(finished);return await result

    @staticmethod
    def replay_gripper_ack(response):
        if response is None or not hasattr(response,'results') or len(response.results)!=1 or not isinstance(response.results[0].successful,bool):
            raise RuntimeError('UNKNOWN: malformed replay gripper acknowledgement; replacement goals blocked')
        return response.results[0]
    def replay_gripper_acknowledged(self,future):
        try:self.replay_gripper_ack(future.result())
        except Exception:return  # A transport error is not proof of command rejection.
        with self.lock:self.replay_pending_commands.discard(future)
    def execute_replay_gripper(self,side,handle,cohort):
        controller=f'physical_{side}_gripper_controller';path=cohort.paths[controller]
        result=FJT.Result();result.error_code=FJT.Result.INVALID_GOAL
        try:
            service=self.gripper_services[side]
            if not service.wait_for_service(timeout_sec=1.):raise RuntimeError('Replay gripper service unavailable')
            self.replay_ready(cohort,controller);self.await_replay_activation(cohort,handle)
            deadline=time.monotonic()+path.duration+self.settle_timeout+2.;last_elapsed=-1.;target=None;sent_at=0.;done_at=None
            while rclpy.ok() and time.monotonic()<deadline:
                with self.lock:
                    if handle.is_cancel_requested:self.fail_replay_locked(cohort,'Replay canceled')
                    if cohort.state!='active' or not self.ready():raise RuntimeError(cohort.reason or 'Physical owner unavailable during replay gripper execution')
                    buffer=self.replay_clock(cohort,side);actual=dict(self.actual);actual_time=self.actual_time
                if buffer.get('id')!=cohort.arm_ids.get(side) or buffer.get('state') not in ('ready','running','done'):raise RuntimeError('Replay arm timing reference unavailable')
                if buffer.get('state')=='ready':time.sleep(.01);continue
                elapsed=buffer.get('elapsed')
                if isinstance(elapsed,bool) or not isinstance(elapsed,(int,float)) or not math.isfinite(elapsed) or elapsed<last_elapsed:raise RuntimeError('Invalid or backwards owner replay time')
                elapsed=min(elapsed,path.duration)
                if elapsed>last_elapsed:
                    target=motor_target(path.names,path.sample(elapsed))
                    request=SetParameters.Request(parameters=[Parameter(name='motor_radians',value=ParameterValue(type=ParameterType.PARAMETER_DOUBLE,double_value=target))])
                    with self.lock:
                        if cohort.state!='active':raise RuntimeError(cohort.reason or 'Replay stopped before gripper dispatch')
                        sent_at=time.monotonic();pending=service.call_async(request);self.replay_pending_commands.add(pending)
                    pending.add_done_callback(self.replay_gripper_acknowledged)
                    try:response=self.wait(pending,.5)
                    except Exception as exc:raise RuntimeError('UNKNOWN: replay gripper acknowledgement unavailable; replacement goals blocked') from exc
                    acknowledgement=self.replay_gripper_ack(response)
                    if not acknowledgement.successful:raise RuntimeError(acknowledgement.reason or 'Replay gripper command rejected')
                    if last_elapsed<0:self.replay_gripper_primed(cohort,side)
                    last_elapsed=elapsed
                if buffer.get('state')=='done':
                    if done_at is None:done_at=time.monotonic()
                    measured=finger_to_motor(side,actual.get(f'{side}_gripper_joint1',float('nan')))
                    if target is not None and actual_time>=sent_at and math.isfinite(measured) and abs(measured-target)<=.08:
                        handle.succeed();result.error_code=0;result.error_string='Measured timed replay gripper endpoint reached';return result
                    if time.monotonic()-done_at>self.settle_timeout:raise RuntimeError('Replay gripper endpoint not reached; target retained')
                time.sleep(.02)
            raise RuntimeError('Replay gripper execution deadline exceeded')
        except Exception as exc:
            with self.lock:self.fail_replay_locked(cohort,str(exc))
            self.get_logger().error(str(exc));result.error_string=str(exc)
            if handle.is_cancel_requested:handle.canceled()
            else:handle.abort()
            return result
        finally:self.finish_replay_goal(cohort,controller)
