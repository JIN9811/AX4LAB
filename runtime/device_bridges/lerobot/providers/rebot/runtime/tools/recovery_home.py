"""Scoped entry into the existing checked Home worker; never a CAN writer."""
import threading
import json
import os
from std_srvs.srv import Trigger
from moveit_msgs.msg import PlanningSceneComponents
from moveit_msgs.srv import GetPlanningScene


class RecoveryHome:
    def init_recovery_home(self, group):
        self.recovery_attempt_id = None
        inherited = os.environ.get('REBOT_SEARCH_INHERITED_RECOVERY')
        if inherited:
            self.recovery_required = True
            self.phase = 'RECOVERY_REQUIRED'
            self.detail = inherited
        self.create_service(Trigger, '/grasp_search/recovery_home', self.recovery_home, callback_group=group)
        self.create_service(Trigger, '/grasp_search/recovery_check', self.check_interrupted, callback_group=group)
        self.create_service(Trigger, '/grasp_search/reconcile', self.reconcile_interrupted, callback_group=group)

    def interrupted_state(self, armed=False):
        if (self.busy or self.moving or self.goal is not None or self.recovery_attempt_id
                or getattr(self, 'route_cleanup_token', None) or getattr(self, 'route_lease_token', None)):
            raise RuntimeError('작업 또는 정지 처리가 진행 중입니다. 정지 완료 후 복구하세요.')
        state, _ = self.state()
        if any(state.get('tracking', {}).values()):
            raise RuntimeError('로봇이 움직이고 있습니다. 정지 완료 후 복구하세요.')
        if state.get('fault') or state.get('feedback_errors'):
            raise RuntimeError('모터 오류가 남아 있습니다. 오류 리셋 후 복구하세요.')
        off = not state.get('enabled') and set(state.get('released_sides', [])) == {'left','right'}
        if not off and (not state.get('enabled') or state.get('released_sides') or not state.get('gravity_ready')):
            raise RuntimeError('양팔 토크 상태가 전환 중이거나 서로 다릅니다. 토크 상태를 확인하세요.')
        if state.get('recovery', {}).get('busy'):
            raise RuntimeError('모터 복구가 진행 중입니다.')
        if armed and not off and state.get('hold_requested'):
            raise RuntimeError('HOLD 해제가 완료되지 않았습니다.')
        return state

    def reconcile_release_pending(self):
        if not getattr(self, 'point_release_pending', False):return
        # A release may have committed in MoveIt before its reply timed out.
        # Recover that acknowledged world disposition without deleting the
        # specimen, touching tool attachments, or repeating a gripper command.
        if not self.pick_scene.wait_for_service(timeout_sec=1.):
            raise RuntimeError('MoveIt 장면 연결 후 다시 복구하세요.')
        request=GetPlanningScene.Request()
        request.components.components=(PlanningSceneComponents.WORLD_OBJECT_NAMES
                                       |PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS)
        future=self.pick_scene.call_async(request)
        try:
            scene=self.await_future(future,4.,ignore_stop=True).scene
        finally:
            if not future.done():
                self.pick_scene.remove_pending_request(future);future.cancel()
        ident='grasp_search_specimen'
        attached=any(a.object.id==ident for a in scene.robot_state.attached_collision_objects)
        released=sum(o.id==ident for o in scene.world.collision_objects)==1
        if attached or not released:
            raise RuntimeError('시편의 놓기 결과가 불명확합니다. 실제 시편을 회수했다면 시편 리셋 후 복구하세요.')
        (self.a.output/'placement-release-pending.json').unlink(missing_ok=True)
        self.point_release_pending=False

    def check_interrupted(self, request, response):
        try:
            with self.lock:
                state=self.interrupted_state()
                self.reconcile_release_pending()
            response.success=True;response.message=json.dumps({
                'torque_enabled':bool(state.get('enabled')),
                'requires_rearm':bool(state.get('enabled') and state.get('hold_requested')),
                'motion_executed':False})
        except Exception as exc:response.success=False;response.message=str(exc)
        return response

    def reconcile_interrupted(self, request, response):
        try:
            with self.lock:
                self.interrupted_state(armed=True)
                self.reconcile_release_pending()
                self.recovery_required=False
                self.stop_event.clear()
                self.gate.clear()
                getattr(self, 'prepared_continuations', {}).clear()
                self.mtc_run_id=None
                self.phase='IDLE'
                self.detail='복구 완료. 현재 자세·시편 유지; 이전 작업은 재개하지 않음'
                # Retain the terminal job and attached specimen; discard only
                # execution readiness/cache from the interrupted operation.
                self.publish()
            response.success=True;response.message=json.dumps({'recovery_required':False,'motion_executed':False})
        except Exception as exc:response.success=False;response.message=str(exc)
        return response

    def recovery_home(self, request, response):
        with self.lock:
            try:
                state, _ = self.state()
                recovery = state.get('recovery', {})
                attempt = recovery.get('attempt_id')
                if self.busy or self.recovery_attempt_id or getattr(self, 'route_cleanup_token', None):
                    raise RuntimeError('Search is still busy or releasing its reservation')
                if not attempt or not recovery.get('busy') or not recovery.get('homing_allowed') or recovery.get('phase') != 'READY':
                    raise RuntimeError('Verified motor recovery is required before Home')
                self.recovery_attempt_id = attempt
                try:self.state(True)
                except Exception:
                    self.recovery_attempt_id = None
                    raise
                self.recovery_required = False
                self.busy = True
                self.stop_event.clear()
                self.worker = threading.Thread(target=self.run_recovery_home, daemon=True)
                self.worker.start()
                response.success = True
                response.message = attempt
            except Exception as exc:
                response.success = False
                response.message = str(exc)
            return response

    def run_recovery_home(self):
        try:
            self.run('home_both')
        finally:
            with self.lock:self.recovery_attempt_id = None
