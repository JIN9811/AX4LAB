"""Read the selected QM worker's desktop diagnostics without moving the pointer."""
from typing import Any

TITLE = '압축시험 시험화면'


def input_readiness(health: dict[str, Any]) -> dict[str, Any]:
    """Report only the known target. A different foreground app cannot attest QM readiness."""
    d = health.get('desktop_input') or {}
    base = {'non_actuating':True,'ok':False,'blocked':False,'status':'unverified',
            'message':'QM 시험 화면의 입력 권한을 확인할 수 없습니다.'}
    if (health.get('ok') is not True or health.get('mode')!='live' or not isinstance(d,dict)
            or d.get('available') is not True or d.get('foreground_title')!=TITLE):
        return base
    if (d.get('session_connection_state')!='active' or d.get('window_station')!='WinSta0'
            or not d.get('input_desktop') or d['input_desktop']!=d.get('worker_desktop')):
        return dict(base,blocked=True,status='blocked',failure_code='QM_WINDOWS_DESKTOP_INACTIVE',
                    message='현재 QM 시험 화면과 Windows 작업기의 입력 데스크톱이 다르거나 비활성 상태입니다.')
    worker = d.get('worker_integrity') or {}
    target = d.get('foreground_integrity') or {}
    if not all(isinstance(proc,dict) and proc.get('available') is True
               and type(proc.get('integrity_rid')) is int and proc['integrity_rid']>0 for proc in (worker,target)):
        return base
    levels = {'worker_integrity':worker['integrity_rid'],'qm_integrity':target['integrity_rid']}
    if levels['worker_integrity'] < levels['qm_integrity']:
        return dict(base,**levels,blocked=True,status='blocked',failure_code='QM_WINDOWS_INPUT_LEVEL_MISMATCH',
                    message='시험 프로그램의 Windows 권한이 작업기보다 높습니다. 같은 권한으로 실행되는 승인된 환경을 확인하세요.')
    return dict(base,**levels,ok=True,status='compatible',message='Windows 입력 권한 확인 완료')


def inspect_input(bridge, worker):
    if not worker:
        return input_readiness({})
    return input_readiness(bridge.health(dict(runtime_mode='live',force_live_bridge=True,bridge_id=worker)))
