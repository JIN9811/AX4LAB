"""Explicitly labelled QM100T values for review, never a device command or receipt."""

import math
import re

KEY = "requested_trial"
_SPEED = "speed_mm_min"
_TRAVEL = "end_displacement_mm"
_LOAD = "load_range_kgf"
_NUMBER = r"(?<![\d.,+\-−×*~])((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?![\d.]|,\d)"
_JOIN = r"\s*(?:(?:만|는|은|를|을|로|은요|at|of|is|to|=|:)\s*)?"
_PROTOCOL = r"UTM|QM100T|압축|시험|시험기|크로스헤드|compression|crosshead|test\b"
_SPECS = {
    _SPEED: (
        r"시험\s*속도|압축\s*속도|크로스헤드\s*속도|crosshead\s+speed|test\s+speed|compression\s+speed",
        r"mm\s*/\s*(?:min|분)(?![a-z])",
    ),
    _TRAVEL: (
        r"(?:종료|정지|끝)\s*(?:변위|이동량|거리|지점|조건)?|(?:end|stop|final)\s*(?:displacement|travel)|travel",
        r"mm(?![a-z/])",
    ),
    _LOAD: (r"하중\s*범위|로드\s*범위|load\s*range", r"kgf(?![a-z])"),
}
_EXCLUDE = (
    r"예시|예를\s*들|이전\s*(?:시험|실험)|어제|지난|말고|취소|하지\s*마|아니라|"
    r"\b(?:e\.g|example|instead|except|previous|yesterday|not|cancel|from)\b"
)


class TrialReview(ValueError):
    """Feedback about an explicit, unapproved parameter proposal."""


def requested(inputs):
    """Accept a subset. The workcell validates the complete parameters against its flow."""
    if KEY not in inputs:
        return {}
    req = inputs[KEY]
    if not isinstance(req, dict) or not req or set(req) - _SPECS.keys():
        raise TrialReview("Review the requested QM100T trial fields.")
    dim = inputs.get("specimen_size_mm") or (inputs.get("geometry_request") or {}).get(
        "specimen_size_mm"
    )
    for key, v in req.items():
        if type(v) not in (int, float) or not math.isfinite(v):
            raise TrialReview("Review the numeric QM100T trial values.")
        if key == _SPEED and not 0.1 <= v <= 600:
            raise TrialReview("QM100T trial speed must be 0.1–600 mm/min.")
        if key == _TRAVEL and (not 0 < v <= 10000 or (dim and v > dim[2])):
            raise TrialReview("Review the QM100T trial travel against the specimen height.")
        if key == _LOAD and (type(v) is not int or v not in (2000, 5000, 10000)):
            raise TrialReview("QM100T trial range must be 2000, 5000 or 10000 kgf.")
    return dict(req)


def spoken(message):
    if re.search(_EXCLUDE, message, re.I):
        return {}
    result = {}
    for key, (label, unit) in _SPECS.items():
        if key == _TRAVEL and not re.search(_PROTOCOL, message, re.I):
            label = (
                r"(?:종료|정지|끝)\s*(?:변위|이동량)|(?:end|stop|final)\s*(?:displacement|travel)"
            )
        if key == _SPEED and re.search(_PROTOCOL, message, re.I):
            label += r"|(?<!출력 )(?<!인쇄 )(?<!print )속도|(?<!print )\bspeed"
        if key == _LOAD and re.search(_PROTOCOL, message, re.I):
            label += r"|범위|\brange"
        value = _NUMBER + r"\s*" + unit
        expressions = [f"(?:{label}){_JOIN}{value}", f"{value}{_JOIN}(?:{label})"]
        if key == _SPEED:
            expressions.append(r"(?:압축|시험|UTM|QM100T|compression|test)" + _JOIN + value)
        matches = {
            float(m[1].replace(",", ""))
            for expr in expressions
            for m in re.finditer(expr, message, re.I)
        }
        if len(matches) > 1:
            raise TrialReview("Review the conflicting QM100T trial values.")
        if matches:
            (v,) = matches
            result[key] = int(v) if key == _LOAD and v.is_integer() else v
    return requested({KEY: result}) if result else {}


def filter_matching_echoes(updates, message, proposal):
    """A provider may repeat a labelled field. Only the operator's parsed value is used."""
    if not isinstance(updates, list):
        return updates
    retained = []
    for update in updates:
        field = update.get("field") if isinstance(update, dict) else None
        if not isinstance(field, str) or not (field == KEY or field.startswith(KEY + ".")):
            retained.append(update)
            continue
        quote = update.get("source_quote")
        if (
            set(update) != {"field", "value", "source_quote"}
            or not isinstance(quote, str)
            or not quote.strip()
            or quote.casefold() not in message.casefold()
        ):
            raise TrialReview("Check the quoted QM100T value and its unit.")
        repeated = update["value"] if field == KEY else {field[len(KEY) + 1 :]: update["value"]}
        for name, value in requested({KEY: repeated}).items():
            pattern = _NUMBER + r"\s*" + _SPECS[name][1]
            if proposal.get(name) != value or not any(
                float(m[1].replace(",", "")) == value for m in re.finditer(pattern, quote, re.I)
            ):
                raise TrialReview("Check the quoted QM100T value and its unit.")
    return retained


def readback(message, pending):
    """Quote pending protocol values without substituting defaults from the instrument."""
    if not pending or pending.get("purpose") != "run_review" or len(message) > 300:
        return None
    if not re.search(
        r"시험\s*(?:속도|조건|파라미터|설정)|압축\s*속도|하중\s*범위|종료\s*(?:변위|조건)|"
        r"(?:UTM|QM100T)\s*(?:속도|설정|파라미터|조건|계획)|"
        r"\b(?:(?:test|compression|crosshead) speed|load range|end displacement|(?:UTM|QM100T) (?:settings|parameters))\b",
        message,
        re.I,
    ):
        return None
    if re.search(
        r"이전|지난|기존|어제|바꿔|변경|차이|이유|왜|어떻게|근거|추천|측정|결과|실제|영향|비교|"
        r"\b(?:previous|yesterday|last run|change|why|difference|how|recommend|actual|measured|results?)\b",
        message,
        re.I,
    ):
        return None
    review = (pending.get("request") or {}).get("review") or {}
    if KEY not in review:
        return None
    try:
        values = requested(review)
    except TrialReview:
        return None
    ko = bool(re.search("[가-힣]", message))
    parts = []
    for key, label, en, unit in (
        (_SPEED, "압축 속도", "speed", "mm/min"),
        (_LOAD, "하중 범위", "load range", "kgf"),
        (_TRAVEL, "종료 변위", "end displacement", "mm"),
    ):
        value = values.get(key)
        text = (
            ("미지정" if ko else "unspecified")
            if value is None
            else ((f"{value:,}" if key == _LOAD else f"{value:g}") + " " + unit)
        )
        parts.append((label if ko else en) + " " + text)
    return ("검토 중인 UTM 조건" if ko else "Proposed UTM settings") + " · " + " · ".join(parts)


def match(expected, actual):
    if any(
        type(actual.get(k)) not in (float, int) or actual.get(k) != v for k, v in expected.items()
    ):
        raise TrialReview("Review the same QM100T trial values and units as the Chat plan.")
