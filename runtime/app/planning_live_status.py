"""Read-only progress answers from the current controller, with no device queries."""

import re
from orchestrator.cycle_progress import planned_cycles
from orchestrator.operator_followups import delivered, expiry


_STAGES = {
    "idle": ("대기", "Idle"),
    "design": ("설계", "Design"),
    "specimen": ("시편 제작·준비", "Specimen preparation"),
    "vision": ("비전 확인", "Vision"),
    "manipulation": ("로봇 이송", "Robot transfer"),
    "equipment": ("시험 장비", "Equipment"),
    "analysis": ("분석", "Analysis"),
    "knowledge": ("지식 정리", "Knowledge"),
    "bo": ("베이지안 최적화", "Bayesian optimization"),
    "guardian": ("Guardian 검토", "Guardian review"),
    "error": ("오류", "Error"),
    "complete": ("실험 완료", "Complete"),
}
_HOLDS = {
    "refresh_observation": ("새 관측 요청 대기", "Waiting for a new observation request"),
    "specimen": ("시편 확인 대기", "Waiting for specimen confirmation"),
    "planning_boundary": ("실험 계획 검토 대기", "Waiting for plan review"),
    "runtime_boundary": ("검토 대기", "Waiting for review"),
}
_KO = re.compile(
    r"(?:(?:지금|현재|이번|우리|지금까지|진행중인|돌아가는|이)(?:은|는)?){0,3}"
    r"(?:(?:실험|실험루프|런|사이클|작업)(?:은|는|이|의)?)?"
    r"(?:진행상황|진행상태|진척도|상태|상황|현재단계|어느단계|어떤단계|어디까지(?:진행|완료|왔|했|돌았)?|"
    r"얼마나진행|몇회차|몇사이클|진행률|어떻게진행|잘(?:돌아가|진행)|팔로업상태|메모전달상태)"
    r"(?:가|이|를|은|는|에서|까지|인지|야|어|에요|예요|인가요|야요|됐어|했어|됐나요|중이야|"
    r"중인가요|되고있어|하고있어|고있어|같아|어때|어떻게돼|뭐야|좀|만|알려|보여|요약해|설명해|줘|주세요|줄래|요){0,10}"
    r"(?:장비를?조작하지말고(?:알려|설명해|보여)(?:줘|주세요))?"
)
_EN = re.compile(
    r"(?:(?:please |what(?:'s| is) |show me |tell me |report |give me |check |how is |where is ){0,2})"
    r"(?:(?:this|my|the|our|active|current|latest|ongoing) ){0,3}"
    r"(?:(?:run|experiment|cycle|workflow) )?(?:progress|status|progressing|stage|doing|running)"
    r"(?: update| now| right now| so far| please){0,2}|"
    r"how far (?:along )?(?:is (?:the|this) (?:run|experiment)|are we)|where are we(?: now)?",
    re.I,
)


def progress_question(message):
    """Narrow the model's question intent to readback, excluding plan and device questions."""
    if not message or len(message) > 160:
        return False
    cleaned = re.sub(r"[\s,.?!。，？！]+", " ", message).strip()
    return bool(_KO.fullmatch(cleaned.replace(" ", "")) or _EN.fullmatch(cleaned))


def _note_counts(state):
    queue = state.run_metadata.get("operator_followup_queue")
    rows = queue if isinstance(queue, list) else []
    received = {
        r.get("followup_id")
        for r in delivered(state)
        if r.get("delivery") == "note" and isinstance(r.get("followup_id"), str)
    }
    queued = {
        r["followup_id"]
        for r in rows
        if isinstance(r, dict)
        and r.get("delivery") == "note"
        and isinstance(r.get("followup_id"), str)
        and r.get("status") == "queued"
        and not expiry(state, r)
    }
    return len(queued - received), len(received)


def status_message(state, scope, message):
    """Stage means controller progress. It makes no claims about hardware readiness."""
    lang = 0 if re.search("[가-힣]", message) else 1
    stage = _STAGES.get(scope["stage"], ("사용자 지정 단계", "Custom stage"))[lang]
    total = planned_cycles(state)
    contract = state.run_metadata.get("planning_cycle_contract") if total else {}
    mode = contract.get("mode")
    if mode not in ("live", "test"):
        mode = scope["mode"]
    # Printer assignment order and the order of accepted results can differ.
    pipeline = state.run_metadata.get("specimen_pipeline") or {}
    count = pipeline.get("completed", scope["loop"])
    if scope["stage"] == "complete" and (
        any(scope["stop_flags"]) or state.run_metadata.get("planning_tail_halted")
        or (not scope["running"] and total and count < total)
    ):
        stage = ("실험 중단", "Stopped")[lang]
    parts = [mode.upper(), stage]
    if any(scope["stop_flags"]):
        parts.append(("정지 요청됨", "Stop requested")[lang])
    if scope.get("paused"):
        parts.append(("일시정지", "Paused")[lang])
    elif not scope["running"] and scope["stage"] not in {"idle", "error", "complete"}:
        parts.append(("실행 중단", "Not running")[lang])
    held = _HOLDS.get((scope.get("pending") or {}).get("kind"))
    if held:
        parts.append(held[lang])
    if scope["stage"] != "idle":
        completed = str(count) + (f"/{total}" if total else "")
        parts.append((f"완료 {completed}회", f"Cycles completed {completed}")[lang])
        specimen = (scope.get("specimen") or {}).get("specimen_id")
        if isinstance(specimen, str) and re.fullmatch(
            r"[a-zA-Z0-9_][a-zA-Z0-9._-]{0,95}", specimen
        ):
            parts.append(("시편 ", "Specimen ")[lang] + specimen)
        queued, seen = _note_counts(state)
        if queued:
            parts.append((f"메모 전달 대기 {queued}건", f"Notes queued {queued}")[lang])
        if seen:
            parts.append((f"메모 전달 완료 {seen}건", f"Notes delivered {seen}")[lang])
    return " · ".join(parts)
