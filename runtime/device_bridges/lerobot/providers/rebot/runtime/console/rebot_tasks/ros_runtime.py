"""rclpy client for official btcpp_ros2_interfaces/ExecuteTree.

Only the ROS runtime executes tasks. Network loss is UNKNOWN, never simulated success.
"""
import json
import math
import os
import threading
import time
import rclpy
from rclpy.action import ActionClient
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
from action_msgs.msg import GoalStatus
from std_msgs.msg import String
from std_srvs.srv import Trigger, SetBool
from btcpp_ros2_interfaces.action import ExecuteTree
from rcl_interfaces.srv import SetParameters
from rclpy.parameter import Parameter
from .connector import (ConnectorUnavailable, GRASP_BACKENDS, GRASP_MODELS, GRASP_MODEL_CHANGES,
                        RecoveryState, capture_args, recovery_args)
from .model import MTC_HELD_HOME, MTC_HELD_SOURCES, MTC_TRANSFER_ZONES, valid_id
from .mtc_graph import validate_graph
from .contact import CONTACT_TYPES, FRAMES
from .recording_guard import RecordingGuard, valid_status
from .store import Conflict, PickupPreparationBusy
from .stl_library import valid_stl_id
from .runtime_build import expected_build_id, build_error
from .execution_recovery import execution_recovery, home_supported

RECOVERY_ACK_TIMEOUT = 10.
GRASP_MODEL_ACK_TIMEOUT = 300.
MTC_STATUS_MAX_AGE = 3.
MTC_TERMINAL = ('PLANNED', 'DONE', 'FAILED', 'CANCELED', 'RECOVERY_REQUIRED')

class RosRuntime:
    _pending_grasp_change = None  # (service client, future), set on dispatch under self.lock
    mtc_client = None
    _mtc_heartbeat = None
    _camera_heartbeat = None

    def __init__(self, mode):
        from rcl_interfaces.srv import SetParametersAtomically
        rclpy.init(args=[])
        self.expected_runtime_build = expected_build_id()
        self.mode = mode; self.lock = threading.RLock()
        self.info = {}; self.info_time = 0.; self.state_info = {'states': [], 'available': False, 'message': 'Runtime state service not connected.'}; self.state_time = 0.
        self._owner_status = {}; self._owner_received = 0.
        self.trajectory_info = {'trajectories': [], 'available': False, 'message': 'Recording service not connected.'}; self.trajectory_time = 0.
        self.pending_trajectories = None; self.trajectories_sent = 0.
        self.requests = {}; self.pending_info = None; self.pending_states = None; self.info_sent = 0.; self.states_sent = 0.
        self.node = Node('rebot_task_console_api')
        self.contact_hint = self.node.create_publisher(String, '/grasp_search/contact_hint', 1)
        self.action = ActionClient(self.node, ExecuteTree, '/bt_console/execute_tree')
        self.info_client = self.node.create_client(Trigger, '/bt_console/info')
        self.alignment_client = self.node.create_client(SetParametersAtomically, '/grasp_search/align_printers')
        self.specimen_reset_client = self.node.create_client(Trigger, '/grasp_search/reset_specimen')
        self.prepare_pick_client = self.node.create_client(Trigger, '/grasp_search/prepare_pick')
        self.empty_pick_client = self.node.create_client(SetParametersAtomically, '/grasp_search/prepare_empty_pick')
        self.mtc_recovery_clients = {step: self.node.create_client(Trigger, path) for step, path in (
            ('communication', '/hardware/reset_communication'),
            ('check', '/grasp_search/recovery_check'), ('rearm', '/planning/rearm'),
            ('search', '/grasp_search/reconcile'), ('native', '/bt_console/reconcile'))}
        self.pause_client = self.node.create_client(SetParametersAtomically, '/bt_console/pause')
        self.states_client = self.node.create_client(Trigger, '/bt_console/list_states')
        self.trajectories_client = self.node.create_client(Trigger, '/bt_console/list_trajectories')
        self.grasp_model_clients = {
            operation: self.node.create_client(Trigger, '/grasp_search/models/' + operation)
            for operation in ('status', *GRASP_MODEL_CHANGES)
        }
        self.stl_client = self.node.create_client(SetParametersAtomically, '/grasp_search/stls/apply')
        self.camera_client = self.node.create_client(SetParametersAtomically, '/grasp_search/cameras/config')
        # Use service discovery to distinguish a missing worker from a stale heartbeat.
        self.mtc_client = self.node.create_client(SetParametersAtomically, '/grasp_search/mtc_transfer')
        self.pose_client = self.node.create_client(SetParameters, '/teaching/save')
        self.record_client = self.node.create_client(SetParameters, '/teaching/trajectory')
        self.recording = RecordingGuard()
        self.record_status_client = self.node.create_client(Trigger, '/teaching/trajectory/status')
        self.pending_record_status = None; self.record_status_sent = 0.
        self.record_sub = self.node.create_subscription(String, '/teaching/trajectory/status', self._record_status, 10)
        self.recovery = RecoveryState()
        self.recovery_clients = {operation:self.node.create_client(SetBool if operation=='config' else Trigger, '/planning/recovery/'+operation)
                                 for operation in ('status','config','start','cancel')}
        self.pending_recovery_status = None; self.recovery_status_sent = 0.
        recovery_qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL, reliability=ReliabilityPolicy.RELIABLE)
        self.recovery_sub = self.node.create_subscription(String, '/planning/recovery/status', self._recovery_status, recovery_qos)
        self.mtc_sub = self.node.create_subscription(String, '/grasp_search/status', self._mtc_status_message, recovery_qos)
        self.subscription = self.node.create_subscription(String, '/bt_console/events', self._event, 100)
        self.owner_subscription = self.node.create_subscription(String, '/hardware/output_status', self._owner_status_message, 1)
        self.timer = self.node.create_timer(.5, self._poll)
        self.executor = MultiThreadedExecutor(num_threads=2); self.executor.add_node(self.node)
        self.thread = threading.Thread(target=self.executor.spin, daemon=True); self.thread.start()
    def can_restart_bt(self):
        with self.lock:
            return (self.info.get('busy') is not True and not self._mtc_blocks_workflow()
                    and all(request.get('finished') for request in self.requests.values()))
    def invalidate_bt_info(self):
        with self.lock:
            self.info = {}; self.info_time = 0.
            if self.pending_info is not None:
                self.pending_info.cancel()
                self.pending_info = None
    def health(self):
        with self.lock:
            backend = self._health()
            clients = getattr(self, 'mtc_recovery_clients', {})
            recording = getattr(self, 'recording', None)
            pending = bool(recording and recording.snapshot(False).get('recording'))
            pending = pending or any(not request.get('finished') for request in getattr(self, 'requests', {}).values())
            owner = getattr(self, '_owner_status', {})
            needs_rearm = owner.get('enabled') is True and owner.get('hold_requested') is True
            needs_feedback = owner.get('feedback_reset_available') is True
            backend['execution_recovery'] = execution_recovery(
                owner, getattr(self, '_owner_received', 0.), backend,
                now=time.monotonic(), wall_time=time.time(), pending=pending,
                services_ready=bool(self._recovery_services_ready(clients, needs_rearm)
                                    and (not needs_feedback or ('communication' in clients
                                         and clients['communication'].service_is_ready()))
                                    and self._mtc_fresh()))
            if backend['execution_recovery']['state'] in ('fault','torque_off','hold'):
                backend['ready'] = False
            return backend

    def _owner_status_message(self, message):
        try:
            def invalid_constant(value):
                raise ValueError(value)
            value = json.loads(message.data, parse_constant=invalid_constant)
            if not isinstance(value, dict):
                return
            # Keep only the latest six torques per side for the contact inspector.
            keys = ('timestamp', 'enabled', 'hold_requested', 'released_sides', 'off_unconfirmed', 'fault',
                    'feedback_errors', 'tracking', 'recovery', 'teaching', 'teaching_rearm',
                    'gravity_compensation', 'gravity_ready', 'side_errors', 'link_recovery',
                    'link_recovery_blocked', 'force_control_version', 'feedback_reset_available')
            with self.lock:
                samples = value.get('joint_torque')
                self._torques = {s: (row.get('stamp'),row.get('torque_nm'))
                                 for s,row in (samples.items() if isinstance(samples,dict) else ())
                                 if s in ('left','right') and isinstance(row,dict)}
                self._owner_status = {key: value[key] for key in keys if key in value}
                self._owner_status['home_supported'] = home_supported(value)
                self._owner_received = time.monotonic()
                # Only the owner can classify an idle, retained CAN read gap.
                # Track the incident through its asynchronous HOLD confirmation.
                link = value.get('link_recovery') or {}
                if value.get('feedback_reset_available') is True and value.get('fault'):
                    if getattr(self, '_idle_gap', None) != value['fault']:
                        self._idle_gap = value['fault']
                        self._gap_stamp = value.get('timestamp', 0.)
                        self._gap_retry_at = self._owner_received + .5
                elif (value.get('fault') or not isinstance(link, dict)
                      or link.get('phase') != 'hold_restored' or not link.get('restored')
                      or link.get('recovered_at', 0.) < getattr(self, '_gap_stamp', 0.)):
                    self._idle_gap = None
                if getattr(self, '_feedback_changed', None) is not None:
                    self._feedback_changed.notify_all()
        except (ValueError, TypeError):
            pass

    def _health(self):
        with self.lock:
            if self._mtc_recovery_waiting():
                return {'connected': True, 'ready': False, 'plan_ready': False, 'native_plan_ready': False,
                        'busy': True, 'mode': self.mode, 'recovery_required': True,
                        'message': '복구 응답을 기다리고 있습니다.'}
            match = self.info.get('mode') == self.mode
            connected = match and time.monotonic() - self.info_time < 3 and self.action.server_is_ready()
            if connected and hasattr(self, 'expected_runtime_build'):
                mismatch = build_error(self.info, self.expected_runtime_build)
                if mismatch:
                    return {'connected': True, 'ready': False, 'plan_ready': False, 'native_plan_ready': False,
                            'busy': self.info.get('busy', False), 'mode': self.mode,
                            'message': mismatch, 'plan_message': mismatch, 'native_plan_message': mismatch,
                            'runtime_build_id': self.info.get('runtime_build_id'),
                            'expected_runtime_build_id': self.expected_runtime_build}
            idle = connected and match and not self.info.get('busy', True)
            recovery_error = getattr(self, '_mtc_recovery_error', '')
            if recovery_error:
                return {'connected': connected, 'ready': False, 'plan_ready': False,
                        'native_plan_ready': False, 'busy': self.info.get('busy', False),
                        'mode': self.mode, 'recovery_required': True,
                        'unresolved': bool(self.info.get('unresolved')),
                        'message': recovery_error, 'plan_message': recovery_error}
            worker_recovery = bool((self._mtc_heartbeat or {}).get('recovery_required'))
            if connected and worker_recovery:
                return {'connected': True, 'ready': False, 'plan_ready': False, 'native_plan_ready': False,
                        'busy': self.info.get('busy', False), 'mode': self.mode, 'recovery_required': True,
                        'unresolved': bool(self.info.get('unresolved')),
                        'message': self.info.get('message') or '중단된 작업의 복구가 필요합니다.',
                        'plan_message': '중단된 작업의 복구가 필요합니다.'}
            native_ready = bool(idle and self.info.get('native_plan_ready') is True)
            native_message = '' if native_ready else self.info.get('native_plan_ready_message') or (
                'Waiting for the planning scene and current joint feedback.')
            if self._mtc_blocks_workflow():
                return {'connected': connected, 'ready': False, 'plan_ready': False, 'native_plan_ready': False,
                        'busy': True, 'mode': self.mode,
                        'message': 'An MTC transfer is active or its outcome is unresolved.'}
            if self._grasp_change_pending():
                camera = self._pending_grasp_change[0] is getattr(self, 'camera_client', None)
                return {'connected': connected, 'ready': False, 'plan_ready': False, 'native_plan_ready': False,
                        'busy': True, 'mode': self.mode,
                        'message': 'Awaiting confirmation of a camera change.' if camera else
                                   'Awaiting confirmation of a grasp model or STL change.'}
            worker_ready, worker_fresh = self._mtc_worker_ready(), self._mtc_fresh()
            worker_pending = worker_ready and not worker_fresh
            plan_ready = bool(idle and self.info.get('plan_ready') is True and worker_ready
                              and worker_fresh and not self._mtc_heartbeat['worker_busy'])
            message = self.info.get('message', '') if connected and match else 'Waiting for the matching BT.ROS2 runtime.'
            return {'connected': connected, 'runtime_build_id': self.info.get('runtime_build_id'),
                    'attachment': self._mtc_heartbeat.get('attachment') if worker_ready and worker_fresh else None,
                    'expected_runtime_build_id': getattr(self, 'expected_runtime_build', None),
                    'ready': bool(idle and self.info.get('ready') and not worker_pending),
                    'native_plan_ready': native_ready, 'native_plan_message': native_message,
                    'plan_ready': plan_ready,
                    'recovery_required': bool(self.info.get('recovery_required') or
                        (self._mtc_heartbeat or {}).get('recovery_required')),
                    'unresolved': bool(self.info.get('unresolved')),
                    'plan_message': '' if plan_ready else self.info.get('plan_ready_message') or
                        'Waiting for the MTC planner, current joint feedback and an idle search worker.',
                    'busy': self.info.get('busy', True) or worker_pending, 'mode': self.mode,
                    'message': 'Waiting for fresh MTC transfer worker status.' if worker_pending else message}

    @staticmethod
    def _recovery_services_ready(clients, needs_rearm):
        steps = ('check','search','native') + (('rearm',) if needs_rearm else ())
        return all(step in clients and clients[step].service_is_ready() for step in steps)

    def _mtc_recovery_waiting(self):
        future = getattr(self, '_mtc_recovery_pending', None)
        return future is not None and not future.done()

    def _recovery_trigger(self, client, step):
        future = client.call_async(Trigger.Request())
        self._mtc_recovery_pending = future
        done = threading.Event()
        future.add_done_callback(lambda _: done.set())
        try:
            if not done.wait(RECOVERY_ACK_TIMEOUT):
                # A restarted ROS service cannot answer its old request. Retire
                # only this local waiter; do not claim the remote step stopped
                # or succeeded. Retry starts with fresh hardware/worker checks.
                self._mtc_recovery_error = f'{step}: 복구 응답 시간이 초과됐습니다. 다시 복구하세요.'
                raise ConnectorUnavailable(self._mtc_recovery_error)
            if future.cancelled():
                raise ConnectorUnavailable(f'{step}: 연결이 끊겼습니다.')
            response = future.result()
            if not response.success:
                raise ConnectorUnavailable(f'{step}: {response.message}')
            return response
        except Exception as exc:
            # An earlier step may already have completed. Keep Retry available
            # until the owner, worker and native runtime have all reconciled.
            self._mtc_recovery_error = str(exc)
            raise
        finally:
            client.remove_pending_request(future)
            if not future.done():future.cancel()
            if self._mtc_recovery_pending is future:self._mtc_recovery_pending=None

    def idle_feedback_due(self):
        """Cheap notification for the console loop. No ROS calls or motor I/O."""
        return (self.mode == 'planning' and bool(getattr(self, '_idle_gap', None))
                and time.monotonic() >= self._gap_retry_at)

    def feedback_restored_since(self, started):
        """Require the owner's stationary HOLD receipt for this run."""
        with self.lock:
            link = self._owner_status.get('link_recovery') or {}
            return (link.get('phase') == 'hold_restored' and link.get('restored') is True
                    and started <= link.get('recovered_at', 0.) <= time.time())

    def settle_idle_feedback(self, stopping):
        """Resolve an idle read gap between episodes, before submitting any goal."""
        if not getattr(self, '_idle_gap', None):
            return
        deadline = time.monotonic() + RECOVERY_ACK_TIMEOUT
        while (self._idle_gap and not stopping.is_set() and time.monotonic() < deadline):
            try:
                self.recover_idle_feedback()
            except ConnectorUnavailable:
                # Planner and owner publish asynchronously. Recheck their
                # current status on the next tick, never replay the last goal.
                pass
            if self._idle_gap:
                stopping.wait(.1)

    def recover_idle_feedback(self):
        """Use the same recovery services as the button. Never resend an action."""
        with self.lock:
            if not self.idle_feedback_due():
                return False
            self._gap_retry_at = time.monotonic() + 1.
            backend = self.health()
            state = backend['execution_recovery']
            owner = self._owner_status
            if (backend.get('busy') or backend.get('unresolved') or backend.get('attachment')
                    or (self._mtc_heartbeat or {}).get('attachment')
                    or owner.get('enabled') is not True or owner.get('released_sides')
                    or owner.get('feedback_errors') or any(owner.get('tracking', {}).values())):
                return False
            if state['state'] == 'ready':
                self._idle_gap = None
                return False
            if not state['recoverable']:
                return False
            retry = state.get('feedback_reset_available') and owner.get('fault') == self._idle_gap
            # The planner status may trail a successful owner response. Only
            # reconcile this incident, never a user HOLD or a later fault.
            link = owner.get('link_recovery') or {}
            reconcile = (not owner.get('fault') and state['state'] == 'hold'
                         and link.get('phase') == 'hold_restored' and link.get('restored')
                         and link.get('recovered_at', 0.) >= self._gap_stamp)
            if not (retry or reconcile):
                return False
            stamp = self._gap_stamp
        self.recover_mtc()
        with self.lock:
            if self._gap_stamp == stamp and self.health()['execution_recovery']['state'] == 'ready':
                self._idle_gap = None
        return True

    def recover_mtc(self):
        """Reconcile an interrupted task in place; never retry it or move Home."""
        with self.lock:
            if (self.info.get('busy') or self.info.get('unresolved') or self._mtc_blocks_workflow()
                    or self._grasp_change_pending() or self._mtc_recovery_waiting()
                    or any(not request.get('finished') for request in self.requests.values())):
                raise Conflict('작업 또는 정지 응답이 진행 중입니다. 정지 완료 후 복구하세요.')
            # A second click after confirmed readiness is a read-only no-op.
            # Older owners without status still use the existing authoritative check.
            if (self.mode == 'planning' and getattr(self, '_owner_status', None)
                    and self.health()['execution_recovery']['state'] == 'ready'):
                return {'motion_executed': False, 'message': '이미 실행 준비 상태입니다. 현재 자세를 유지합니다.'}
            if self.mode != 'planning' or not self._recovery_services_ready(self.mtc_recovery_clients, False):
                raise ConnectorUnavailable('복구 서비스가 연결되지 않았습니다. MTC·비전·제어기 연결을 확인하세요.')
            retry_feedback = getattr(self, '_owner_status', {}).get('feedback_reset_available') is True
            if retry_feedback:
                recovery = self.health()['execution_recovery']
                if not (recovery.get('feedback_reset_available') and recovery['recoverable']):
                    raise ConnectorUnavailable('Waiting for the CAN feedback recovery service in HOLD.')
                if getattr(self, '_feedback_changed', None) is None:
                    self._feedback_changed = threading.Condition(self.lock)
                previous = self._owner_status['timestamp']
        if retry_feedback:
            # Acknowledging the retry only starts the owner's stationary feedback check.
            # Wait for its actual outcome before asking the planner to rearm.
            self._recovery_trigger(self.mtc_recovery_clients['communication'], 'communication')
            with self._feedback_changed:
                if not self._feedback_changed.wait_for(
                        lambda: self._owner_status.get('timestamp', 0.) > previous
                        and self._owner_status.get('fault') == '' and not self._owner_status.get('feedback_errors'),
                        timeout=RECOVERY_ACK_TIMEOUT):
                    raise ConnectorUnavailable('Waiting for confirmed CAN feedback. Torque unchanged.')
        checked=self._recovery_trigger(self.mtc_recovery_clients['check'], 'check')
        try:condition=json.loads(checked.message)
        except (ValueError,TypeError):condition={}  # Older worker: retain its rearm sequence.
        if not isinstance(condition,dict):
            raise ConnectorUnavailable('Invalid MTC recovery check response.')
        if condition.get('requires_rearm',True):
            if not self._recovery_services_ready(self.mtc_recovery_clients, True):
                raise ConnectorUnavailable('Planning rearm is not connected. Retry after reconnection.')
            self._recovery_trigger(self.mtc_recovery_clients['rearm'], 'rearm')
        for step in ('search','native'):
            self._recovery_trigger(self.mtc_recovery_clients[step], step)
        self.invalidate_bt_info()
        response = self._recovery_trigger(self.info_client, 'status')
        try:
            info = json.loads(response.message)
            if not isinstance(info,dict) or type(info.get('ready')) is not bool:
                raise ValueError('Invalid runtime status')
        except (TypeError,ValueError) as exc:
            self._mtc_recovery_error = 'Recovery status unavailable. Retry to refresh controller state.'
            raise ConnectorUnavailable(self._mtc_recovery_error) from exc
        with self.lock:
            self.info = info
            self.info_time = time.monotonic()
            if info.get('unresolved') or info.get('recovery_required'):
                self._mtc_recovery_error = info.get('message') or 'The runtime still requires recovery.'
                raise ConnectorUnavailable(self._mtc_recovery_error)
            self._mtc_recovery_error = ''
        message='Recovery complete. The current pose and specimen are preserved.'
        if condition.get('torque_enabled') is False:
            message+=' Torque remains off.'
        elif not info['ready']:
            message+=' ' + (info.get('message') or 'Waiting for execution readiness.')
        return {'motion_executed': False, 'message': message}
    def states(self):
        with self.lock:
            if time.monotonic() - self.state_time > 15:
                return {'states': [], 'available': False, 'message': 'Stored state service unavailable or stale.'}
            return dict(self.state_info)
    def trajectories(self):
        with self.lock:
            if time.monotonic() - self.trajectory_time > 15:
                return {'trajectories': [], 'available': False, 'message': 'Recording service unavailable or stale.'}
            return dict(self.trajectory_info)

    def _grasp_change_pending(self):
        # Called under self.lock. A vanished server cannot acknowledge its old request.
        if self._pending_grasp_change is None:
            return False
        client, future = self._pending_grasp_change
        if not future.done() and not future.cancelled():
            if client.service_is_ready():
                return True
            future.cancel()
        self._pending_grasp_change = None
        return False

    def prepare_pick(self, empty_pick=None):
        with self.lock:
            if (self.info.get('busy') or self.info.get('unresolved') or self._mtc_recovery_waiting()
                    or any(not request.get('finished') for request in self.requests.values())):
                raise Conflict('Previous task is not idle.')
        if empty_pick is not None:
            client = self.empty_pick_client
            request = client.srv_type.Request(parameters=[Parameter('empty_pick', value=empty_pick).to_parameter_msg()])
            reply = self._grasp_request(client, request, mutation=True, timeout=15.)
            if not reply or not reply.result.successful:
                raise Conflict(reply.result.reason if reply else 'Empty-hand pickup preparation unavailable.')
            return
        reply = self._grasp_request(self.prepare_pick_client, Trigger.Request(), mutation=True, timeout=15.)
        if not reply or reply.success is not True:
            if reply and reply.message == 'Specimen cleanup waits for completed, idle work':
                raise PickupPreparationBusy(reply.message)
            raise Conflict(reply.message if reply else 'Specimen preparation unavailable.')

    def reset_specimen(self):
        with self.lock:
            if (self.info.get('busy') or self.info.get('unresolved') or self._mtc_recovery_waiting()
                    or any(not request.get('finished') for request in self.requests.values())):
                raise Conflict('Finish stopping the active task before resetting its specimen.')
        reply = self._grasp_request(self.specimen_reset_client, Trigger.Request(), mutation=True, timeout=15.)
        if not reply or reply.success is not True:
            raise ConnectorUnavailable(reply.message if reply else 'Specimen reset response unavailable.')
        return {'cleared': True, 'motion_executed': False, 'message': reply.message}

    def _grasp_request(self, client, request, *, mutation, timeout=None):
        with self.lock:
            pending = self._grasp_change_pending()
            if self.mode != 'planning' or not client.service_is_ready():
                raise ConnectorUnavailable('Grasp search worker is not connected in planning mode.')
            if mutation and pending:
                raise Conflict('A grasp model or STL change is awaiting confirmation.')
            if mutation and self._mtc_blocks_workflow():
                raise Conflict('An MTC transfer is active or its outcome is unresolved.')
            try:
                future = client.call_async(request)
            except Exception as exc:
                raise ConnectorUnavailable('Could not send the request to grasp search.') from exc
            if mutation:
                self._pending_grasp_change = (client, future)
        done = threading.Event()
        future.add_done_callback(lambda _: done.set())
        if not done.wait(timeout if timeout is not None else GRASP_MODEL_ACK_TIMEOUT if mutation else 3.):
            # A timed-out mutation may still be running on the worker.
            if not mutation:
                future.cancel()
            raise ConnectorUnavailable('Grasp search response timed out. Check worker status.')
        if future.cancelled():
            raise ConnectorUnavailable('Grasp search disconnected before responding.')
        try:
            return future.result()
        except Exception as exc:
            raise ConnectorUnavailable('Grasp search response unavailable.') from exc

    def _grasp_model_response(self, operation):
        reply = self._grasp_request(self.grasp_model_clients[operation], Trigger.Request(),
                                    mutation=operation != 'status')
        if not reply or reply.success is not True:
            raise ConnectorUnavailable(reply.message if reply and reply.message else 'Grasp model service response unavailable.')
        try:
            value = json.loads(reply.message)
            if (not isinstance(value, dict) or value.get('backend') not in GRASP_BACKENDS
                    or value.get('state') not in ('unloaded', 'loading', 'partial', 'ready', 'unloading', 'error')
                    or not isinstance(value.get('models'), dict)):
                raise ValueError()
            for name, model in value['models'].items():
                if (name not in GRASP_MODELS or not isinstance(model, dict) or type(model.get('loaded')) is not bool
                        or (model.get('version') is not None and not isinstance(model['version'], str))
                        or (model.get('pid') is not None and type(model['pid']) is not int)):
                    raise ValueError()
            if 'backends' in value:
                backends = value['backends']
                if (not isinstance(backends, dict) or value['backend'] not in backends
                        or not all(backend in GRASP_BACKENDS and isinstance(dependencies, list) and dependencies
                                   and all(name in value['models'] for name in dependencies)
                                   for backend, dependencies in backends.items())):
                    raise ValueError()
        except (ValueError, TypeError) as exc:
            raise ConnectorUnavailable('Invalid grasp model status from worker.') from exc

        if operation in ('load', 'unload'):
            confirmed = value['state'] == ('ready' if operation == 'load' else 'unloaded')
        elif operation.startswith('backend/'):
            confirmed = value['backend'] == operation.split('/')[1]
        elif operation != 'status':
            model, action = operation.split('/')
            confirmed = value['models'].get(model, {}).get('loaded') is (action == 'load')
        else:
            confirmed = True
        if not confirmed:
            raise ConnectorUnavailable(value.get('error') or 'Worker did not confirm the requested grasp model change.')
        return {**value, 'available': True}

    def grasp_model_status(self):
        try:
            return self._grasp_model_response('status')
        except ConnectorUnavailable as exc:
            return {'available': False, 'message': str(exc)}

    def change_grasp_model(self, operation):
        if operation not in GRASP_MODEL_CHANGES:
            raise ValueError('Unsupported grasp model change.')
        return self._grasp_model_response(operation)

    def alignment_status(self):
        with self.lock:
            if not self._mtc_fresh():
                raise ConnectorUnavailable('Printer alignment worker unavailable')
            return {'job': self._mtc_heartbeat.get('alignment'), 'busy': self._mtc_heartbeat['worker_busy']}

    def align_printers(self, payload):
        with self.lock:
            if (not self._mtc_fresh() or self._mtc_heartbeat['worker_busy']
                    or self._mtc_heartbeat['recovery_required'] or self.info.get('busy')
                    or self.info.get('unresolved') or self._mtc_recovery_waiting()
                    or any(not r.get('finished') for r in self.requests.values())):
                raise Conflict('Finish or recover the current motion before printer alignment')
        arg = Parameter('alignment', value=json.dumps(payload, allow_nan=False)).to_parameter_msg()
        response = self._grasp_request(self.alignment_client,
            self.alignment_client.srv_type.Request(parameters=[arg]), mutation=True, timeout=5.)
        if not response or not response.result.successful:
            raise Conflict(response.result.reason if response else 'Alignment acknowledgement unavailable')
        return {'job': json.loads(response.result.reason)}

    def camera_status(self):
        with self.lock:
            status = self._camera_heartbeat
            if self.mode != 'planning' or not self._mtc_fresh() or not status:
                return {'available': False, 'message': 'Waiting for live camera status from grasp search.'}
            return {**status, 'busy': self._mtc_heartbeat['worker_busy']}

    def configure_camera(self, camera, mode):
        from .connector import camera_args
        camera_args(camera, {'mode': mode})
        client = self.camera_client
        request = client.srv_type.Request(parameters=[
            Parameter(key, value=value).to_parameter_msg() for key, value in (('camera', camera), ('mode', mode))
        ])
        response = self._grasp_request(client, request, mutation=True)
        if not response.result.successful:
            raise Conflict(response.result.reason or 'The camera change was rejected.')
        try:
            status = json.loads(response.result.reason)
            if not isinstance(status.get('cameras'), dict) or camera not in status['cameras']:
                raise ValueError()
        except (AttributeError, TypeError, ValueError) as exc:
            raise ConnectorUnavailable('Invalid camera change acknowledgement.') from exc
        return status

    def apply_grasp_stl(self, ident):
        valid_stl_id(ident)
        client = self.stl_client
        request = client.srv_type.Request(parameters=[Parameter('stl_id', value=ident).to_parameter_msg()])
        response = self._grasp_request(client, request, mutation=True)
        try:
            result = response.result
            details = json.loads(result.reason)
            if not isinstance(details, dict) or type(result.successful) is not bool:
                raise ValueError()
        except Exception as exc:
            raise ConnectorUnavailable('Invalid STL change acknowledgement from grasp search.') from exc
        if not result.successful:
            message = details.get('error')
            if not isinstance(message, str) or not message.strip():
                raise ConnectorUnavailable('Grasp search rejected the STL change without an error message.')
            code = details.get('code')
            if code == 409:
                raise Conflict(message)
            if code == 404:
                raise FileNotFoundError(message)
            if code == 400:
                raise ValueError(message)
            raise ConnectorUnavailable(message)
        if (details.get('active_id') != ident or not isinstance(details.get('item'), dict)
                or details['item'].get('id') != ident):
            raise ConnectorUnavailable('Grasp search did not confirm the selected STL.')
        return details

    def _mtc_blocks_workflow(self):
        return self.mode == 'planning' and bool(self._mtc_heartbeat and (
            self._mtc_heartbeat['job']['busy'] or (self._mtc_heartbeat.get('alignment') or {}).get('status') == 'capturing'))

    def _mtc_worker_ready(self):
        return self.mode == 'planning' and self.mtc_client is not None and self.mtc_client.service_is_ready()

    def _mtc_fresh(self):
        heartbeat = self._mtc_heartbeat
        return (heartbeat is not None and 0 <= time.time() - heartbeat['timestamp'] < MTC_STATUS_MAX_AGE
                and time.monotonic() - heartbeat['received'] < MTC_STATUS_MAX_AGE)

    def _mtc_status_message(self, message):
        try:
            def invalid_constant(value):
                raise ValueError(value)
            status = json.loads(message.data, parse_constant=invalid_constant)
            stamp, job = status['timestamp'], status['mtc_transfer']
            if (type(stamp) not in (int, float) or not math.isfinite(stamp)
                    or not 0 <= time.time() - stamp < MTC_STATUS_MAX_AGE
                    or type(status['busy']) is not bool or not isinstance(job, dict)
                    or type(job['busy']) is not bool or not isinstance(job['phase'], str) or not job['phase']
                    or not isinstance(job.get('detail', ''), str) or job.get('assigned_side') not in (None, 'left', 'right')):
                return
            if job['phase'] == 'IDLE':
                if job['busy'] or job.get('job_id'):
                    return
            else:
                if not isinstance(job.get('job_id'), str) or not job['job_id']:
                    return
                if not job['busy'] and job['phase'] not in MTC_TERMINAL:
                    return
                valid_id(job['project_id'])  # ROS field carries the saved task ID.
                if 'node_id' in job:
                    valid_id(job['node_id'])
                source, destination = job['source'], job['destination']
                if destination in CONTACT_TYPES:
                    valid_route = source in FRAMES and job['side'] in ('left','right')
                elif source == 'held':
                    valid_route = job['side'] in ('left', 'right') and destination in ('utm_platen', 'printer_' + job['side'])
                elif destination == MTC_HELD_HOME:
                    valid_route = source in MTC_HELD_SOURCES
                    if 'run_id' in job:
                        valid_id(job['run_id'])
                else:
                    valid_route = (source in MTC_TRANSFER_ZONES and destination in MTC_TRANSFER_ZONES
                                   and source != destination
                                   and (job['side'] != 'auto' or 'table' in (source, destination)))
                if (type(job['revision']) is not int or not 1 <= job['revision'] < 2**63
                        or job['side'] not in ('left', 'right', 'auto') or job['operation'] not in ('plan', 'run')
                        or not valid_route):
                    return
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
            return
        graph = job.pop('mtc_graph', None)
        if graph is not None and job.get('assigned_side') is not None:
            try:
                graph = validate_graph(graph)
                if graph.get('arm') == job['assigned_side'] and 'candidate' in graph:
                    job['mtc_graph'] = graph
            except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
                pass  # A malformed optional report must not discard the execution heartbeat.
        with self.lock:
            if self._mtc_heartbeat and stamp <= self._mtc_heartbeat['timestamp']:
                return
            self._mtc_heartbeat = {'timestamp': stamp, 'received': time.monotonic(), 'worker_busy': status['busy'], 'job': job, 'alignment': status.get('alignment'),
                                   'recovery_required': status.get('recovery_required') is True}
            tracking = status.get('specimen_tracking')
            if (isinstance(tracking, dict) and tracking.get('state') in ('busy','held','searching','disabled')
                    and tracking.get('link') in (None,'left_tcp','right_tcp')
                    and isinstance(tracking.get('epoch'),str) and tracking['epoch'].isdigit()
                    and isinstance(tracking.get('enabled'),bool)):
                self._mtc_heartbeat['specimen_tracking'] = {
                    k:tracking.get(k) for k in ('state','link','enabled','epoch')}
                key = tracking.get('attachment')
                if (tracking['state']=='held' and tracking.get('link') and isinstance(key,str)
                        and key.startswith(tracking['link']+':') and len(key.split(':',1)[1])==64):
                    self._mtc_heartbeat['attachment']=key
                observed=tracking.get('observed_at')
                targets=tracking.get('targets')
                if (tracking['state']=='searching' and tracking['enabled'] and tracking.get('link') is None
                        and tracking.get('frame')=='world' and type(observed) in (int,float)
                        and 0<=time.time()-observed<MTC_STATUS_MAX_AGE and isinstance(targets,dict)):
                    self._mtc_heartbeat['specimen_tracking'].update(
                        observed_at=observed,frame='world',targets={
                            name:xyz for name,xyz in targets.items() if name in MTC_TRANSFER_ZONES
                            and isinstance(xyz,list) and len(xyz)==3
                            and all(type(v) in (float,int) and -10<v<10 for v in xyz)})
            camera_status = status.get('camera_status')
            if isinstance(camera_status, dict) and isinstance(camera_status.get('cameras'), dict):
                self._camera_heartbeat = camera_status
            else:
                self._camera_heartbeat = None

    def mtc_transfer_status(self):
        with self.lock:
            heartbeat = self._mtc_heartbeat
            connected = self._mtc_worker_ready()
            available = connected and self._mtc_fresh()
            job = heartbeat['job'] if heartbeat and self.mode == 'planning' else {}
            active = self._mtc_blocks_workflow()
            unknown = not available and (active or connected)
            result = {'job_id': None, 'project_id': None, 'revision': None, 'operation': None,
                      'side': None, 'assigned_side': None, 'source': None, 'destination': None,
                      'phase': 'UNAVAILABLE', **job}
            if self.mode == 'planning' and getattr(self,'_torques',None):
                result['joint_torque'] = {
                    s: {'stamp': stamp, 'torque_nm': values}
                    for s,(stamp,values) in self._torques.items()
                    if type(stamp) in (int,float) and 0 <= time.time()-stamp < .75
                    and isinstance(values,list) and len(values)==6
                    and all(type(v) in (int,float) and math.isfinite(v) for v in values)}
            if available and heartbeat.get('specimen_tracking'):
                track = heartbeat['specimen_tracking'].copy()
                if 'observed_at' in track and not 0<=time.time()-track['observed_at']<MTC_STATUS_MAX_AGE:
                    for key in ('targets','observed_at','frame'):
                        track.pop(key,None)
                result['specimen_tracking'] = track
            if unknown:
                phase, detail = 'UNKNOWN', 'Waiting for fresh MTC transfer worker status.'
            elif not available:
                phase, detail = result['phase'], 'MTC transfer worker or status unavailable.'
            else:
                phase, detail = result['phase'], result.get('detail', '')
            return {**result, 'phase': phase, 'message': detail, 'available': available,
                    'busy': bool(active or unknown or (available and heartbeat['worker_busy'])),
                    'unknown': unknown, 'timestamp': heartbeat['timestamp'] if heartbeat else None}

    def connector(self):
        health = self.health(); planning = self.mode == 'planning'
        return {'api_version': 1, 'id': 'ros2_moveit' if planning else 'bt_simulation',
                'label': 'ROS 2 / MoveIt' if planning else 'BT Simulation', 'transport': 'ros2',
                'mode': self.mode, 'ros_domain': int(os.environ.get('ROS_DOMAIN_ID', '0')),
                'connected': health['connected'], 'ready': health['ready'],
                'capabilities': {'workflow': health['connected'], 'stored_poses': planning and self.states_client.service_is_ready(),
                                 'trajectory_replay': planning and self.trajectories_client.service_is_ready(),
                                 'pose_capture': planning and self.pose_client.service_is_ready(),
                                 'trajectory_recording': planning and self.record_client.service_is_ready(),
                                 'error_recovery': self.recovery_status()['available']}}
    def recovery_status(self):
        connected = self.mode == 'planning' and all(client.service_is_ready() for client in self.recovery_clients.values())
        return self.recovery.snapshot(connected)
    def _recovery_status(self, message):
        try: self.recovery.observe(json.loads(message.data))
        except (ValueError, TypeError): pass
    def _recovery_command(self, operation, request):
        client = self.recovery_clients[operation]
        if self.mode != 'planning' or not client.service_is_ready():
            raise ConnectorUnavailable('Recovery coordinator is not connected in this environment.')
        command = self.recovery.begin(operation, request.data if operation == 'config' else None)
        try:
            future = client.call_async(request)
            self.recovery.bind(command, future)
        except Exception as exc:
            self.recovery.unknown(command)
            raise command['error'] from exc
        if not command['ready'].wait(RECOVERY_ACK_TIMEOUT):
            # Never cancel/retry a mutation. The late response still settles it.
            raise ConnectorUnavailable('Recovery acknowledgement unavailable; inspect status before retrying.')
        if command['error']: raise command['error']
        return command['response']
    def configure_recovery(self, enabled):
        recovery_args({'enabled': enabled}, config=True)
        return self._recovery_command('config', SetBool.Request(data=enabled))
    def start_recovery(self):
        return self._recovery_command('start', Trigger.Request())
    def cancel_recovery(self):
        return self._recovery_command('cancel', Trigger.Request())
    def _recovery_read_done(self, future, epoch):
        try:
            response = future.result()
            if response.success: self.recovery.reconcile(json.loads(response.message), epoch)
        except Exception: pass
    def _record_status(self, message):
        try: self.recording.observe(json.loads(message.data))
        except (ValueError, TypeError): pass
    def teaching_status(self):
        return self.recording.snapshot(self.mode == 'planning' and self.record_client.service_is_ready())
    def _capture_request(self, client, fields, recording_action=None):
        if self.mode != 'planning' or not client.service_is_ready():
            raise ConnectorUnavailable('Capture service is not connected in this environment.')
        request = SetParameters.Request(parameters=[Parameter(k, value=v).to_parameter_msg() for k, v in fields.items()])
        token = self.recording.begin(recording_action, fields.get('name', ''), fields.get('arm', '')) if recording_action else None
        ready = threading.Event()
        try: future = client.call_async(request)
        except Exception as exc:
            if token is not None: self.recording.uncertain(token)
            raise ConnectorUnavailable('Capture dispatch outcome unavailable; inspect capture status before retrying.') from exc
        if token is not None: self.recording.bind(token, future)
        future.add_done_callback(lambda _: ready.set())
        if not ready.wait(10):
            # The future and its guard callback stay alive. A late accepted start
            # continues blocking workflows until its actual result is known.
            raise ConnectorUnavailable('Capture acknowledgement unavailable; inspect capture status and saved items before retrying.')
        if token is not None: self.recording.settle(token, future)
        try: response = future.result()
        except Exception as exc: raise ConnectorUnavailable('Capture response unavailable: ' + str(exc)) from exc
        if len(response.results) != 1: raise ConnectorUnavailable('Invalid capture acknowledgement; inspect saved items.')
        result = response.results[0]
        if not result.successful: raise ValueError(result.reason)
        return {'success': True, 'message': result.reason}
    def save_pose(self, name, arm):
        capture_args({'name': name, 'arm': arm})
        return self._capture_request(self.pose_client, {'state_name': name, 'arm': arm})
    def record_trajectory(self, action, name='', arm=''):
        fields = {'action': action}
        if action == 'start': fields.update(name=name, arm=arm)
        capture_args(fields, recording=True)
        result = self._capture_request(self.record_client, fields, recording_action=action)
        try:
            status = json.loads(result['message'])
            if valid_status(status) and status['recording'] == (action == 'start'):
                return {**status, 'success': True, 'message': status.get('message', '')}
        except (ValueError, TypeError): pass
        raise ConnectorUnavailable('Invalid recording acknowledgement; recording state remains unknown.')
    def _record_read_done(self, future, epoch):
        try:
            response = future.result()
            if response.success: self.recording.reconcile(json.loads(response.message), epoch)
        except Exception: pass
    def _result_lost(self, req, now):
        if req.get('finished') or not req.get('handle') or req.get('disconnected'):
            return False
        future = req.get('result_future')
        if future is not None and future.done():
            return False
        if now - self.info_time <= 3:
            return False
        # The BT holds its status lock during final specimen cleanup (2 s
        # discovery + 10 s service). A live action with recent BT progress
        # still owns its terminal result. Never dispatch a replacement goal.
        if not self.action.server_is_ready():
            return True
        return now - max(self.info_time, req.get('last_event', req['started'])) > 15

    def _poll(self):
        now = time.monotonic()
        with self.lock:
            self._grasp_change_pending()
            # rclpy cancelled futures are NOT done(). Retire read-only requests
            # from both the client and our slot so a delayed reply cannot freeze
            # status polling after an otherwise completed task.
            for slot, client, sent, timeout in (
                    ('pending_recovery_status', self.recovery_clients['status'] if self.pending_recovery_status else None, 'recovery_status_sent', 3),
                    ('pending_record_status', self.record_status_client, 'record_status_sent', 3),
                    ('pending_info', self.info_client, 'info_sent', 3),
                    ('pending_states', self.states_client, 'states_sent', 10),
                    ('pending_trajectories', self.trajectories_client, 'trajectories_sent', 10)):
                pending = getattr(self, slot)
                if pending is not None and (pending.cancelled() or
                        (not pending.done() and now - getattr(self, sent) > timeout)):
                    setattr(self, slot, None)
                    client.remove_pending_request(pending)
                    pending.cancel()
            recovery_status = self.recovery_status()
            if (self.mode == 'planning' and not recovery_status['pending'] and not recovery_status['available']
                    and self.recovery_clients['status'].service_is_ready()
                    and (self.pending_recovery_status is None or self.pending_recovery_status.done())):
                epoch = self.recovery.epoch; self.recovery_status_sent = now
                try:
                    self.pending_recovery_status = self.recovery_clients['status'].call_async(Trigger.Request())
                    self.pending_recovery_status.add_done_callback(lambda future, epoch=epoch:self._recovery_read_done(future, epoch))
                except Exception: pass
            record_status = self.teaching_status()
            if (not record_status['pending'] and (self.recording.needs_reconcile or record_status['unknown'])
                    and self.record_status_client.service_is_ready()
                    and (self.pending_record_status is None or self.pending_record_status.done())):
                epoch = self.recording.epoch; self.record_status_sent = now
                self.pending_record_status = self.record_status_client.call_async(Trigger.Request())
                self.pending_record_status.add_done_callback(lambda future, epoch=epoch: self._record_read_done(future, epoch))
            if self.info_client.service_is_ready() and (self.pending_info is None or self.pending_info.done()):
                self.info_sent = now; self.pending_info = self.info_client.call_async(Trigger.Request()); self.pending_info.add_done_callback(self._info_done)
            if self.states_client.service_is_ready() and now - self.state_time > 5 and (self.pending_states is None or self.pending_states.done()):
                self.states_sent = now; self.pending_states = self.states_client.call_async(Trigger.Request()); self.pending_states.add_done_callback(self._states_done)
            if self.trajectories_client.service_is_ready() and now - self.trajectory_time > 5 and (self.pending_trajectories is None or self.pending_trajectories.done()):
                self.trajectories_sent = now; self.pending_trajectories = self.trajectories_client.call_async(Trigger.Request()); self.pending_trajectories.add_done_callback(self._trajectories_done)
            overdue = [r for r in self.requests.values() if not r.get('finished') and not r.get('handle') and not r.get('expired') and now - r['started'] > 10]
            for r in overdue: r['expired'] = True; r['cancel'] = True
            lost = [r for r in self.requests.values() if self._result_lost(r, now)]
            for r in lost: r['disconnected'] = True
        for r in lost: r['done']('UNKNOWN', 'Runtime connection lost before a terminal action result.')
        for r in overdue: r['done']('UNKNOWN', 'Goal acceptance timed out. A late accepted goal will be canceled.')
    def _info_done(self, future):
        try:
            response = future.result(); value = json.loads(response.message)
            with self.lock:
                if future is not self.pending_info or not response.success or not isinstance(value, dict):
                    return
                self.info = value
                self.info_time = time.monotonic()
                run_id = value.get('run_id')
                req = self.requests.get(run_id) if isinstance(run_id, str) else None
            if req and value.get('busy') is True:
                req['event']({'event': 'pause', 'status': value.get('pause_state'),
                              'pause_revision': value.get('pause_revision')})
        except Exception: pass
    def _states_done(self, future):
        try:
            response = future.result(); value = json.loads(response.message)
            with self.lock:
                self.state_info = {'states': value.get('states', []) if response.success else [], 'available': response.success, 'message': value.get('message', '')}; self.state_time = time.monotonic()
        except Exception: pass
    def _trajectories_done(self, future):
        try:
            response = future.result(); value = json.loads(response.message)
            if not isinstance(value, dict) or not isinstance(value.get('trajectories', []), list): return
            with self.lock:
                self.trajectory_info = {'trajectories': value.get('trajectories', []) if response.success else [], 'available': response.success, 'message': value.get('message', '')}; self.trajectory_time = time.monotonic()
        except Exception: pass
    def _event(self, message):
        try:
            value = json.loads(message.data)
            with self.lock:
                req = self.requests.get(value.get('run_id'))
                if req:
                    req['last_event'] = time.monotonic()
            if req: req['event'](value)
        except (ValueError, TypeError): pass
    def start(self, run_id, task_id, xml, event, done, accepted):
        # Give the read-only contact worker the resolved parameters before
        # the observation move. The BT remains the only execution authority.
        try:
            from xml.etree import ElementTree
            from .mtc_spec import decode_spec
            for transfer in ElementTree.fromstring(xml).iter('MtcTransfer'):
                if transfer.get('operation') == 'run' and transfer.get('mtc_spec'):
                    task = decode_spec(transfer.get('mtc_spec'), physical=True).get('during_grasp')
                    if isinstance(task, dict):
                        self.contact_hint.publish(String(data=json.dumps(task['params'])))
                        break
        except Exception as exc:
            self.node.get_logger().warning(f'Contact preparation unavailable: {exc}')
        req = {'event': event, 'done': done, 'accepted': accepted, 'cancel': False, 'handle': None, 'started': time.monotonic()}
        with self.lock: self.requests[run_id] = req
        goal = ExecuteTree.Goal(); goal.target_tree = task_id; goal.payload = json.dumps({'run_id': run_id, 'xml': xml})
        future = self.action.send_goal_async(goal)
        future.add_done_callback(lambda f: self._accepted(run_id, f))
    def _accepted(self, run_id, future):
        with self.lock: req = self.requests.get(run_id)
        if not req: return
        try:
            handle = future.result()
            if not handle.accepted:
                req['accepted'](False, 'BT runtime rejected the task (busy, invalid or not ready).')
                with self.lock: self.requests.pop(run_id, None)
                return
            with self.lock: req['handle'] = handle
            req['accepted'](True, '')
            result = handle.get_result_async()
            with self.lock: req['result_future'] = result
            result.add_done_callback(lambda f: self._result(run_id, f))
            if req['cancel']: self.cancel(run_id)
        except Exception as exc: req['done']('UNKNOWN', 'Goal acceptance error: ' + str(exc))
    def _result(self, run_id, future):
        with self.lock: req = self.requests.get(run_id)
        if not req: return
        try:
            wrapped = future.result(); result = wrapped.result; message = result.return_message
            if message.startswith('UNKNOWN:'): state = 'UNKNOWN'
            elif wrapped.status == GoalStatus.STATUS_CANCELED: state = 'CANCELED'
            elif wrapped.status == GoalStatus.STATUS_SUCCEEDED and result.node_status.status == 2: state = 'SUCCEEDED'
            else: state = 'FAILED'
            with self.lock:
                req['finished'] = state != 'UNKNOWN'; req['handle'] = None
            req['done'](state, message)
            # Action results and status topics use different DDS queues. Keep
            # bounded completed callbacks so late final node events are retained.
            with self.lock:
                finished = [key for key, item in self.requests.items() if item.get('finished')]
                for key in finished[:-100]: self.requests.pop(key, None)
        except Exception as exc: req['done']('UNKNOWN', 'Result unavailable: ' + str(exc))
    def cancel(self, run_id):
        with self.lock:
            req = self.requests.get(run_id)
            if not req: raise RuntimeError('Action handle unavailable.')
            req['cancel'] = True; handle = req['handle']
        if handle: handle.cancel_goal_async().add_done_callback(lambda f: self._cancel_response(run_id, f))
    def set_paused(self, run_id, paused):
        with self.lock:
            request = self.requests.get(run_id)
            if not request or request['cancel'] or request['handle'] is None:
                raise Conflict('The runtime has no accepted, running task to pause or resume.')
            if not self.pause_client.service_is_ready():
                raise ConnectorUnavailable('Task pause service is unavailable.')
            call = self.pause_client.srv_type.Request()
            call.parameters = [Parameter('run_id', value=run_id).to_parameter_msg(),
                               Parameter('paused', value=paused).to_parameter_msg()]
            future = self.pause_client.call_async(call)
        complete = threading.Event()
        future.add_done_callback(lambda _: complete.set())
        if not complete.wait(3):
            self.pause_client.remove_pending_request(future)
            raise ConnectorUnavailable('Pause response unavailable. Check the current run status.')
        try:
            response = future.result()
        except Exception as exc:
            raise ConnectorUnavailable('Pause response unavailable. Check the current run status.') from exc
        if response is None:
            raise ConnectorUnavailable('Pause response unavailable. Check the current run status.')
        if not response.result.successful:
            raise Conflict(response.result.reason or 'The runtime rejected this pause request.')
        try:
            result = json.loads(response.result.reason)
            allowed = ('PAUSING', 'PAUSED') if paused else ('RUNNING',)
            if (result['run_id'] != run_id or result['pause_state'] not in allowed
                    or type(result['pause_revision']) is not int or result['pause_revision'] < 0):
                raise ValueError('Invalid pause acknowledgement')
        except (ValueError, TypeError, KeyError) as exc:
            raise ConnectorUnavailable('Pause response invalid. Check the current run status.') from exc
        return result
    def _cancel_response(self, run_id, future):
        try: future.result()  # Acceptance is not completion; only get_result resolves the run.
        except Exception as exc:
            with self.lock: req = self.requests.get(run_id)
            if req: req['done']('UNKNOWN', 'Cancel response unavailable: ' + str(exc))
    def can_cancel(self, run_id):
        with self.lock: return run_id in self.requests and not self.requests[run_id].get('finished')
    def can_reconcile(self, run_id):
        with self.lock:
            if any(not r.get('finished') for r in self.requests.values()) or not self.info_client.service_is_ready(): return False
        completed = threading.Event()
        future = self.info_client.call_async(Trigger.Request())
        future.add_done_callback(lambda _: completed.set())
        if not completed.wait(3):
            future.cancel(); return False
        try:
            response = future.result(); info = json.loads(response.message)
            with self.lock: return bool(not any(not r.get('finished') for r in self.requests.values()) and response.success and info.get('mode') == self.mode and info.get('busy') is False)
        except Exception: return False
    def close(self):
        self.executor.shutdown(timeout_sec=3)
        self.thread.join(timeout=3); self.node.destroy_node()
        if rclpy.ok(): rclpy.shutdown()
