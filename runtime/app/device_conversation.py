"""Local selection cards. Never infer permission, profile IDs or motion from free text."""
import re

from app.device_selection import local

_SUBJECT = re.compile(
    r"(?:실험|사용|등록|선택|현재|지금|배정)\s*(?:중인\s*)?(?:장비|로봇|프린터|UTM)|"
    r"(?:장비|로봇|프린터|UTM)\s*(?:배정|선택|목록|관리)|"
    r"\b(?:experiment|assigned|selected|registered|current|available)\s+(?:devices?|equipment|robots?|printers?|utm)\b|"
    r"\bdevice\s+(?:assignment|selection|list|manager)\b", re.I)
_NAME = re.compile(r"(?<![a-z0-9])(?:rs|rebot|omx|qm[\s-]?100t|agx[\s-]?v)(?![a-z0-9])", re.I)
_CHANGE = re.compile(r"선택해|적용|변경|바꿔|바꾸|전환|할당|배정해|설정해|활성|켜|꺼|키고|끄고|"
                     r"\b(?:assign|switch|change|use|enable|disable|set|select|turn on|turn off)\b", re.I)


def device_reply(request, turn):
    service = getattr(request.app.state, "experiment_devices", None)
    if not service or turn.public_question or turn.attachment or turn.lookup:
        return None
    text = turn.message
    change = _CHANGE.search(text)
    if not (_SUBJECT.search(text) or (change and _NAME.search(text))):
        return None
    local(request)
    ko = bool(re.search("[가-힣]", text))
    view = service.snapshot()
    lines = []
    for role, label in (("robot", "Robot"), ("utm", "UTM"), ("printer", "Printer")):
        group = view["roles"][role]
        key = group["selected"]
        selected = next((r["label"] for r in group["options"] if r["profile_id"] == key), None)
        lines.append(f"{label}: {selected or ('Unavailable' if key else 'Off')}")
    if view["roles"]["robot"]["requires_task_binding"]:
        lines.append("RS는 별도 작업 연결이 필요해. 자동 정리 미지원." if ko else
                     "RS requires a bound transfer task. Automated clearance unavailable.")
    result = {"answer": "\n".join(lines), "device_summary": True}
    if turn.mode == "system":
        result["device_review"] = view
    elif change:
        result["handoff"] = {"destination": "system", "draft": text}
        result["answer"] += ("\nSystem에서 선택을 확인해 줘. 아직 변경되지 않았어." if ko else
                             "\nReview the selection in System. Nothing changed.")
    return result
