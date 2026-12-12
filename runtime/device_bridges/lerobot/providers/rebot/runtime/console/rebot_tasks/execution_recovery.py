"""Read-only execution diagnosis; the existing ROS recovery services act on it."""
import math

OWNER_STATUS_MAX_AGE = 1.


def execution_recovery(owner, received_at, backend, *, now, wall_time,
                       services_ready=False, pending=False):
    def result(state, message, recoverable=False):
        return {'state': state, 'recoverable': recoverable, 'message': message}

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
    fault = owner.get('fault')
    feedback = owner.get('feedback_errors')
    if fault or feedback:
        detail = str(fault or feedback)
        return result('fault', '모터 또는 피드백 오류: ' + detail + '. 오류를 해제한 뒤 복구하세요.')
    if not owner['enabled'] or owner['released_sides']:
        return result('torque_off', '토크가 꺼진 팔이 있습니다. 토크 ON 후 실행하세요. 복구는 토크를 켜지 않습니다.')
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
