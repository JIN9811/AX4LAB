"""Capture explicit quantities in an ORC plan and check the workcell readback."""

import re

FIELDS = {
    "specimen_count": {
        "type": "int",
        "description": "Total specimens over the entire run (1..100), including LHS. Never infer this from dimensions, phase sizes or printer IDs.",
    },
    "parallel_printers": {
        "type": "int",
        "description": "Requested concurrent printers, one or two. Only independent fabrication may overlap.",
    },
}
LHS = "initial_design_size"
TOTAL = "specimen_count"
WIDTH = "parallel_printers"
_INT = r"(?<![.\d,+\-−])([0-9]+)(?![.\d]|,\d)"
_COUNTER = r"(?:개(?!씩|에서)|회(?!씩)|점|사이클|specimens?\b|samples?\b|coupons?\b|cycles?\b|points?\b|designs?\b)"
_PHASE_SUFFIX = r"(?:\s*(?:시편|샘플|초기점|후보|단계|크기|개수|count|size|points?|designs?))?\s*(?:은|는|을|를|로|[=:])?\s*"
_LHS = r"(?:\bLHS|초기\s*(?:설계|탐색|표본)|latin\s+hypercube)"
_BO = r"(?:\bBO|베이즈\s*최적화|베이지안\s*최적화)"
_LEVELS = {"한": 1, "한대": 1, "두": 2, "두대": 2, "one": 1, "two": 2, "both": 2}
_NON_ACTION = r"(?:이전|지난|기존)\s*(?:실험|런|실행)|어제|취소|예시|예를\s*들|하지\s*마|말고|\b(?:previous|last run|cancel|example|instead of|not)\b"


def _one(matches, key):
    values = set(matches)
    if len(values) > 1:
        raise ValueError(f"Review conflicting quantities for {key}")
    return next(iter(values)) if values else None


def quantities(message, *, virtual=False):
    """Read only named units. The model still decides intent and review vs execution."""
    message = re.sub(r"기존\s*실험\s*(?:경로|루프|워크플로)(?:대로|로|에서|우로)", " ", message)
    if re.search(_NON_ACTION, message, re.I):
        # A new quantity can follow an explicit comparison to an older run.
        current = re.split(
            r"이번(?:에는|엔|\s*실험(?:은|에는)?)|\bthis (?:time|run)\b", message, flags=re.I
        )
        if len(current) < 2 or re.search(_NON_ACTION, current[-1], re.I):
            return {}
        message = current[-1]
    message = re.sub(
        r"(시편|샘플|총|전체|LHS|BO)\s*\d+\s*개에서\s*(\d+\s*개로)", r"\1 \2", message, flags=re.I
    )
    if not virtual:
        # Disambiguate adjacent count-first labels before looking for a number
        # after LHS. A named total such as "총 10개 LHS 4개" is never a phase.
        message = re.sub(
            r"(^|[,;:]\s*)(\d+)\s*(?:개|점|회)?\s*LHS\s+(\d+)\s*(?:개|점|회)?\s*BO\b",
            r"\1LHS \2개, BO \3개", message, flags=re.I,
        )
    result = {}

    def ints(pattern, *, before_phase=False):
        # A count has one owner. "LHS 4개 BO로 최적화" does not also specify four BO runs.
        return [int(m[1]) for m in re.finditer(pattern, message, re.I)
                if not before_phase or not re.search(
                    r"(?:" + _LHS + "|" + _BO + r"|총|전체|시편|샘플)" + _PHASE_SUFFIX + "$",
                    message[:m.start()], re.I)]

    # In a reviewed draft, "LHS 4 + BO 6" and "LHS 4, BO 6" label
    # both phases even when the counter is omitted. Virtual auto-start
    # continues to require its explicit scenario grammar.
    phase_number = _INT
    phase_end = r"(?=\s*(?:" + _COUNTER + r"|$|[,;+.]))"
    if not virtual:
        # Permit final punctuation and scheduling instructions after a bare
        # count, while rejecting decimals, dimensions and printer IDs.
        phase_number = r"(?<![.\d,+\-−])([0-9]+)(?!\d|[.,]\d)"
        phase_end = (r"(?=\s*(?:" + _COUNTER + r"|$|[,;.+)·]|이후|다음|후|then\b|" + _BO
                     + r"\b|(?:으)?로|진행|실행|시작|프린터|(?:한|두|\d+)\s*대|(?:with|using|on)\b))")
    # Do not count a phase-qualified specimen as the total.
    masked = re.sub(
        r"(?:" + _LHS + "|" + _BO + ")" + _PHASE_SUFFIX + _INT + r"\s*" + _COUNTER,
        " ",
        message,
        flags=re.I,
    )
    explicit = [
        int(m[1])
        for m in re.finditer(
            r"(?:총|전체|시편(?:은|을|수|\s*개수)?|샘플|표본|실험\s*횟수)\s*(?:총|[=:])?\s*"
            + _INT
            + r"\s*"
            + _COUNTER,
            masked,
            re.I,
        )
    ]
    explicit += [
        int(m[1])
        for m in re.finditer(
            _INT
            + r"\s*(?:개의?\s*(?:시편|샘플)|회\s*실험|사이클|specimens?\b|samples?\b|coupons?\b|cycles?\b)",
            masked,
            re.I,
        )
    ]
    total = _one(explicit, TOTAL)
    lhs = _one(
        ints(_LHS + _PHASE_SUFFIX + phase_number + phase_end)
        + ints(
            _INT
            + r"\s*(?:(?:개|점|회)(?:는|를|가)?\s*)?(?:initial\s+)?"
            + _LHS
            + r"(?!"
            + _PHASE_SUFFIX
            + r"\d)",
            before_phase=True,
        ),
        LHS,
    )
    bo = _one(
        ints(_BO + _PHASE_SUFFIX + phase_number + (r"\s*" + _COUNTER if virtual else phase_end))
        + ints(
            _INT
            + r"\s*(?:(?:개|점|회)(?:는|를|가)?\s*)?"
            + _BO
            + r"(?=\b|로|를|는)(?!"
            + _PHASE_SUFFIX
            + r"\d)",
            before_phase=True,
        ),
        "BO",
    )
    if lhs is not None:
        result[LHS] = lhs
        if bo is not None and (not virtual or re.search(
            r"이후|다음|후|이어|그다음|\+|then|followed by", message, re.I
        )):
            total = _one([lhs + bo] + ([total] if total is not None else []), TOTAL)
    if virtual and lhs is not None and total is not None:
        # Automatic approval must account for both phases even without "then".
        for size in ints(_BO + _PHASE_SUFFIX + _INT + r"(?=\s*(?:$|[,;.]))") + ([] if bo is None else [bo]):
            _one([total, lhs + size], TOTAL)
        # After phase-labelled counts, any remaining specimen quantity must
        # agree with N. Never discard an unparsed total or a later correction.
        remaining = re.sub(_INT + r"\s*(?:개|점|회)(?:는|를|가)?\s*(?:initial\s+)?(?:"
                           + _LHS + "|" + _BO + ")", " ", masked, flags=re.I)
        remaining = re.sub(r"(?<!\d),(?=\d)", " ", remaining)
        counts = [int(m[1]) for m in re.finditer(_INT + r"\s*" + _COUNTER, remaining, re.I)]
        _one([total, *counts], TOTAL)
    if total is not None:
        result[TOTAL] = total
    widths = []
    for pattern in (
        r"(?:프린터|병렬|동시)\s*(?:를|는|에|로|[=:])?\s*(두|한|\d+)\s*대",
        r"(두|한|\d+)\s*(?:대(?:의|로)?)?\s*프린터",
        r"(?<![.\d+\-−])(?<!\d,)(두|한|\d+)\s*대(?:로|를|가|에서)?\s*(?:병렬|동시\s*출력)",
        r"\b(both|two|one|\d+)\s+(?:parallel\s+)?printers?\b",
    ):
        for m in re.finditer(pattern, message, re.I):
            word = m[1].lower()
            widths.append(int(word) if word.isdigit() else _LEVELS[word])
    width = _one(widths, WIDTH)
    if width is not None:
        result[WIDTH] = width
    return result


def spoken(message, updates, *, paired=False):
    if "requested_printer" in updates:
        from app.planning_printer import hide_numbers
        message = hide_numbers(message)
    grounded = quantities(message)
    if paired:
        if grounded.get(WIDTH, 2) != 2:
            raise ValueError("Review the number of printers for the named pair")
        grounded[WIDTH] = 2
    # Keep the existing LHS-only short reply and positional value handed off
    # from the Workspace, provided no other count or unit competes for it.
    if (
        LHS in updates
        and not grounded
        and re.search(r"(?:^|\s)" + str(updates[LHS]) + r"\s*$", message)
        and not re.search(
            r"프린터|printer|시편|sample|specimen|횟수|총|전체|사이클|cycle", message, re.I
        )
    ):
        grounded[LHS] = updates[LHS]
    for k in (TOTAL, WIDTH, LHS):
        if k in updates and updates[k] != grounded.get(k):
            raise ValueError(
                "Use the requested total, initial LHS size and printer count with their units"
            )
    return grounded


def requested(values):
    """A partial request fills only the explicitly supplied controls."""
    count = values.get(TOTAL)
    width = values.get(WIDTH)
    if TOTAL in values and not (type(count) is int and 1 <= count <= 100):
        raise ValueError("Use an integer between 1 and 100 for total specimens")
    if WIDTH in values and not (type(width) is int and width in (1, 2)):
        raise ValueError("Select one or two printers")
    series = values.get("specimen_series")
    if series:
        if count is not None and count != len(series):
            raise ValueError("Review the exact number of listed specimens")
        count = len(series)
    if count is not None and width is not None and width > count:
        raise ValueError("Parallel printers exceed the specimen count")
    if TOTAL in values and LHS in values and values[LHS] > count:
        raise ValueError("Initial LHS specimens exceed the requested total")
    return {
        k: values[key]
        for key, k in ((TOTAL, "specimens"), (WIDTH, "parallel_printers"))
        if key in values
    }


def match(expected, count, width):
    actual = {"specimens": count, "parallel_printers": width}
    if any(actual.get(k) != v or type(actual.get(k)) is not int for k, v in expected.items()):
        raise ValueError("The workcell must match the schedule reviewed in Chat")


_VIRTUAL_PREFIX = r"^\s*(?:테스트\s*모드|test\s*mode)\s*,?\s*(?:가상\s*브(?:릿|리)지|virtual\s*bridge)\s*,"
_CLEANUP_FIELD = r"(?:경계\s*정리|boundary[ _]cleanup)"
_CLEANUP_CHOICE = _CLEANUP_FIELD + r"\s*(사용|해제|on|off)\s*$"


def cleanup_shortcut(message):
    """Match only a standalone operator choice for a virtual test."""
    return re.fullmatch(_VIRTUAL_PREFIX + r"\s*" + _CLEANUP_CHOICE, message, re.I) is not None


def virtual_test_options(message, constraints):
    """Keep cleanup opt-in and out of the model-generated conversation inputs."""
    options = {}
    if "boundary_cleanup" in constraints:
        choice = constraints["boundary_cleanup"]
        if type(choice) is not bool:
            raise ValueError("boundary_cleanup must be boolean")
        options["boundary_cleanup"] = choice
    if re.match(_VIRTUAL_PREFIX, message, re.I) and re.search(_CLEANUP_FIELD, message, re.I):
        match = re.search(r",\s*" + _CLEANUP_CHOICE, message, re.I)
        if not match or len(re.findall(_CLEANUP_FIELD, message, re.I)) != 1:
            raise ValueError("Specify boundary_cleanup once: 경계 정리 사용 / 경계 정리 해제")
        choice = match[1].lower() in {"사용", "on"}
        if options.get("boundary_cleanup", choice) is not choice:
            raise ValueError("Conflicting boundary_cleanup choices")
        options["boundary_cleanup"] = choice
    return options


def virtual_test_schedule(message):
    """Only an explicit virtual bridge may pair a scenario command with a schedule."""
    if not re.match(_VIRTUAL_PREFIX, message, re.I):
        return {}
    # A count of parallel virtual lanes is not a physical printer selection.
    intent = re.sub(r"(?:프린터\s*(?:2|두)\s*대\s*병렬|\b(?:2|two)\s+printers\s+in\s+parallel\b)", "", message, flags=re.I)
    if re.search(_NON_ACTION + r"|[?？]|실제|설치|출력|프린터|\b(?:physical|actual|print|printers?|real|installed)\b", intent, re.I):
        return {}
    if re.search(r"하지\s*(?:말|않|맙)|보류|금지|중지|정지|(?:계획|검토)\s*만|(?:실행|시작|진행)\s*(?:안|없이)|"
                 r"\b(?:no execution|without (?:starting|running)|plan only|don['’]t (?:start|run))\b", message, re.I):
        return {}
    schedule = quantities(message, virtual=True)
    if set(schedule) - {WIDTH} != {TOTAL, LHS}:
        return {}
    requested(schedule)
    from app.test_bo_settings import validate_initial_design_size
    validate_initial_design_size(schedule[LHS])
    return schedule
