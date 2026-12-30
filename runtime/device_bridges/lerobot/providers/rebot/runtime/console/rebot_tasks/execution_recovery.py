"""Read-only execution diagnosis; the existing ROS recovery services act on it."""
import math

OWNER_STATUS_MAX_AGE = 1.


def home_supported(value):
    """A powered, stationary home pose. This says nothing about external support."""
    def joints(side, field, count):
        values = value[field][side]
        if (not isinstance(values, list) or len(values) != count
                or any(type(v) not in (int,float) or not math.isfinite(v) for v in values)):
            raise ValueError('missing joint samples')
        return values[:6]

    try:
        if (value['input_source'] != 'direct'
                or any(value[k] is not True for k in ('controller_running','planning_support','enabled',
                                                       'gravity_compensation','gravity_ready'))
                or value['fault'] != '' or value['released_sides'] != []
                or value['feedback_errors'] != {} or value['side_errors'] != {}
                or value['teaching_rearm'] is not False or value['local_trajectory'] is not False
                or value['recovery']['busy'] is not False or value.get('recovery_rearm')
                or value.get('gravity_rearm') or value.get('gravity_waiting') or value.get('local_trajectories')):
            return False
        limit = math.radians(1)  # Measured/HOLD bound in home_motion.
        for side in ('left','right'):
            if (value['tracking'][side] is not False or value['isolated_motors'][side] != []
                    or value['teaching'][side]['phase'] != 'HOLD' or any(joints(side,'commanded_velocity',6))):
                return False
            measured = joints(side,'raw',7)
            target = joints(side,'last_submitted_arm_rad',6)
            if any(max(abs(q),abs(t),abs(q-t)) > limit for q,t in zip(measured,target)):
                return False
        return True
    except (KeyError,IndexError,ValueError,TypeError,OverflowError):
        return False


def execution_recovery(owner, received_at, backend, *, now, wall_time,
                       services_ready=False, pending=False):
    def result(state, message, recoverable=False):
        facts = {}
        if (state in ('hold','ready') and backend.get('mode') == 'planning'
                and owner.get('home_supported') is True and not backend.get('attachment')):
            facts['home_hold'] = True
            message = '양팔 HOME · 자세 유지 확인. ' + message
        return {'state': state, 'recoverable': recoverable, 'message': message, **facts}

    if pending or backend.get('busy') or backend.get('unresolved'):
        return result('busy', '작업 또는 정지·복구 응답이 진행 중입니다. 완료 후 복구할 수 있습니다.')
    if backend.get('mode') != 'planning':
        return result('ready' if backend.get('ready') else 'stale',
                      '모의 실행 준비됨.' if backend.get('ready') else '실행 환경 연결을 확인하세요.')
    stamp = owner.get('timestamp') if isinstance(owner, dict) else None
    if (not backend.get('connected') or type(stamp) not in (int, float)
            or not math.isfinite(stamp) or not 0 <= wall_time - stamp < OWNER_STATUS_MAX_AGE
            or not 0 <= now - received_at < OWNER_STATUS_MAX_AGE
            or type(owner.get('enabled')) is not bool
            or type(owner.get('hold_requested')) is not bool
            or not isinstance(owner.get('released_sides'), list)
            or 'fault' not in owner):
        return result('stale', '제어기 상태가 없거나 갱신이 끊겼습니다. 연결 상태를 확인하세요.')
    if any(not isinstance(owner.get(key, {}), dict)
           for key in ('tracking', 'recovery', 'teaching')):
        return result('stale', '제어기 상태 형식을 확인할 수 없습니다. 연결 상태를 확인하세요.')
    teaching = owner.get('teaching') or {}
    teaching_busy = any(isinstance(value, dict) and value.get('phase', 'HOLD') not in ('IDLE', 'HOLD')
                        for value in teaching.values())
    if (any((owner.get('tracking') or {}).values()) or (owner.get('recovery') or {}).get('busy')
            or teaching_busy or owner.get('teaching_rearm')):
        return result('busy', '로봇 이동·교시·복구가 진행 중입니다. 완료 후 복구할 수 있습니다.')
    if owner.get('off_unconfirmed'):
        if not isinstance(owner['off_unconfirmed'], list):
            return result('stale', 'Invalid motor status.')
        sides = ', '.join(str(side) for side in owner['off_unconfirmed'])
        return result('fault', 'Torque OFF unconfirmed on ' + sides + '. Check motor feedback before reset.')
    fault = owner.get('fault')
    feedback = owner.get('feedback_errors')
    if fault or feedback:
        if (fault and owner.get('feedback_reset_available') is True and owner.get('enabled')
                and owner.get('hold_requested') and not owner.get('released_sides')):
            return {**result('fault', 'Retry CAN feedback in HOLD. Torque stays on. ' + str(fault),
                             services_ready), 'feedback_reset_available': True}
        link = owner.get('link_recovery') or {}
        if (isinstance(link, dict) and not owner.get('link_recovery_blocked')
                and link.get('restored') is False and link.get('phase') in
                ('waiting_feedback', 'confirming_hold', 'confirming', 'reconnected')):
            progress = 'Confirming stationary HOLD' if link['phase']=='confirming_hold' else 'Waiting for fresh motor feedback'
            return {**result('fault', progress + '. ' + str(fault or feedback)),
                    'link_phase':link['phase'], 'samples':link.get('samples', 0)}
        if isinstance(feedback, dict):
            sides = [side for side in ('left','right')
                     if str(feedback.get(side,'')).startswith('Gripper encoder turn unresolved')]
            if sides:
                return result('fault', 'Gripper encoder turn unresolved on ' + ', '.join(sides)
                              + '. Check the wrist camera and the saved encoder reference.')
        detail = str(fault or feedback)
        errors = owner.get('side_errors') or {}
        if isinstance(errors, dict):
            for side in ('left','right'):
                if errors.get(side) and str(errors[side]) not in detail:
                    detail += f' / {side}: {errors[side]}'
        return result('fault', 'Motor or feedback fault. ' + detail + '. Resolve the fault before recovery.')
    if not owner['enabled'] or owner['released_sides']:
        if (owner['enabled'] is False and sorted(owner['released_sides'], key=str) == ['left','right']
                and backend.get('recovery_required')):
            return result('torque_off', 'Both arms are off. Recover clears the interrupted task and keeps torque off.',
                          services_ready)
        return result('torque_off', 'Enable both arms before execution. Recover keeps torque off.')
    if owner.get('gravity_compensation') and not owner.get('gravity_ready'):
        return result('fault', '중력 보상 피드백을 기다리고 있습니다. 제어기 상태를 확인하세요.')
    if owner['hold_requested'] or backend.get('recovery_required'):
        message = ('제어기가 HOLD 상태입니다.' if owner['hold_requested']
                   else '중단된 작업 상태가 남아 있습니다.')
        message += (' 복구하면 현재 자세를 유지한 채 실행 대기로 돌아갑니다.' if services_ready
                    else ' 복구 서비스 연결을 확인하세요.')
        return result('hold', message, services_ready)
    if backend.get('ready'):
        return result('ready', '실행 준비됨.')
    return result('stale', backend.get('message') or '실행 상태 갱신을 기다리고 있습니다.')
