"""Read a labelled mechanical reference band for an explicit operator-supplied test scope."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agents.analysis.research_protocols import PROTOCOLS
from app.research_advice import authored

CLARIFY = ("어떤 물성을 뜻하시나요? 정적 압축 응답(예: 방사 강성)과 진동·충격에 대한 동적 응답은 "
           "서로 다른 측정입니다. 측정량, 재료와 형상, 축, 설계 하중(N), 압축 속도(mm/min), 변형률 구간을 알려 주세요.")
NO_MATCH = "같은 물성·재료·형상·축·설계 하중·속도·측정 구간을 뒷받침하는 현재 검토 근거가 없어 범위를 보류합니다."
Text = Annotated[str, Field(min_length=1, max_length=64)]
Number = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Interval = Annotated[list[Number], Field(min_length=2, max_length=2)]
NUM = r"(?:0|[1-9]\d{0,7})(?:\.\d{1,6})?"


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Quotes(Record):
    property: Text
    label: Text
    material: Text
    geometry: Text
    axis: Text
    load: Text
    rate: Text
    window: Text


class Selection(Record):
    metric: Text | None
    quotes: Quotes | None


class Conditions(Record):
    material: Text
    geometry: Text
    axis: Literal["X", "Y", "Z"]
    load_n: Annotated[float, Field(gt=0)]
    rate_mm_min: Annotated[float, Field(gt=0)]
    strain_interval: Interval

    @model_validator(mode="after")
    def validate_window(self):
        lo, hi = self.strain_interval
        if not lo < hi <= 1:
            raise ValueError("Expected increasing engineering strain fractions")
        return self


class Anchor(Record):
    conditions: Conditions
    labels: Annotated[list[Text], Field(min_length=1, max_length=8)]
    range: Interval

    @model_validator(mode="after")
    def validate_range(self):
        if self.range[0] > self.range[1]:
            raise ValueError("Reversed reference band")
        return self


class Sheet(Record):
    schema_id: Literal["measurement_anchor.v1"] = Field(alias="schema")
    metric: Text
    method: Text
    unit: Text
    origin: Literal["reviewed_reference", "synthetic"]
    rows: Annotated[list[Anchor], Field(min_length=1, max_length=24)]


def numeric_scope(text, quotes):
    # A copied substring of a different number or identifier is not an operator-supplied condition.
    remainder = text
    for quote in sorted(quotes.model_dump().values(), key=len, reverse=True):
        pattern = (r"(?<![\w.+−-])" + re.escape(quote)
                   + r"(?=(?:으로|에서|은|는|이|가|을|를|의|로)?(?![\w-]|\.[\w]))")
        if not re.search(pattern, remainder):
            return None
        remainder = re.sub(pattern, " ", remainder)
    if re.search(r"[0-9A-Za-z]", remainder):
        return None
    load = re.fullmatch(rf"({NUM})\s*N", quotes.load)
    rate = re.fullmatch(rf"({NUM})\s*mm/min", quotes.rate)
    window = re.fullmatch(rf"({NUM})\s*[-–~]\s*({NUM})\s*%", quotes.window)
    axis = re.fullmatch(r"([XYZxyz])(?:축)?", quotes.axis)
    if not all((load, rate, window, axis)):
        return None
    return Conditions(material=quotes.material, geometry=quotes.geometry, axis=axis[1].upper(),
                      load_n=float(load[1]), rate_mm_min=float(rate[1]),
                      strain_interval=[float(window[1]) / 100, float(window[2]) / 100])


def unique_fields(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Ambiguous reference fields")
    return values


def reviewed_sheet(service, metric):
    if service is None:
        raise ValueError("No public knowledge service")
    topic = "preference-" + metric
    # A single complete, reviewed table prevents a top-k hit from hiding a conflicting band.
    page = service.query(None, "", consumer="orchestrator_agent", limit=2, model_target="none",
                         filters={"corpora": ["ax4lab_wiki"], "wiki": {"topic_id": topic}})
    if (page["status"] != "ok" or page["authority"] != "reference_only" or page["next_cursor"]
            or page["diagnostics"]["stale_wiki_excluded"] or len(page["items"]) != 1):
        raise ValueError("No unique current table")
    cid = "wiki:" + topic
    if page["items"][0]["citation_id"] != cid:
        raise ValueError("Unexpected public source")
    doc = service.read_context(None, cid)
    if not doc or doc["freshness"] != "fresh" or len(doc["content"].encode()) > 8192:
        raise ValueError("Invalid or oversized table")
    _, sep, raw = doc["content"].partition("\n")
    if not sep or not raw.startswith("{"):
        raise ValueError("Expected one complete reviewed JSON table below its heading")
    revisions = doc["source_revision"]
    if len(revisions) != 1 or not re.fullmatch(r"[\w./-]{1,160}", next(iter(revisions))):
        raise ValueError("Invalid source reference")
    digest = next(iter(revisions.values()))
    # Wiki rendering trims the final newline. Hash both exact source encodings, without normalizing JSON.
    if digest not in {hashlib.sha256(value.encode()).hexdigest() for value in (raw, raw + "\n")}:
        raise ValueError("Table bytes differ from the reviewed source")
    sheet = Sheet.model_validate(json.loads(raw, object_pairs_hook=unique_fields))
    return sheet, cid, revisions, digest


async def review_preference(ctx, text):
    clarify = {"status": "preference_clarification", "message": CLARIFY}
    hold = {"status": "preference_hold", "message": NO_MATCH}
    service = ctx.tools.resource("objective.service")
    if service is None or not 0 < len(text) <= 1500:
        return hold
    terms = {key: [key, service.registry.get(key).label, *registered.preference_terms]
             for key, registered in PROTOCOLS.items() if registered.preference_terms
             and registered.metadata_contract is None and key in service.registry}
    selection, _ = await authored(ctx, {
        "operation": "identify_measurement_preference", "operator_message": text, "registered_terms": terms,
        "instruction": "Select only an explicitly requested listed property and copy exact operator spans for all "
                       "fields. Use null for an ambiguous, missing, negated, conditional or competing interpretation. "
                       "Static working-load stiffness, dynamic comfort and peak force are distinct. Never infer a "
                       "number, substitute initial stiffness, suggest a target, or change an objective.",
    }, Selection)
    key = selection.metric
    q = selection.quotes
    if not key or not q:
        return clarify
    if ctx.tools.resource("objective.service") is not service:
        return hold
    if key not in terms or q.property not in terms[key]:
        return {"status": "preference_hold", "message": "요청한 물성과 시험 구간에 맞는 등록 측정법을 확인할 수 없습니다."}
    try:
        conditions = numeric_scope(text, q)
        if conditions is None:
            return clarify
        method = PROTOCOLS[key]
        protocol = method.parameters(None)
        if (protocol["strain_interval"] != conditions.strain_interval
                or protocol["coverage"] != "full_window_required"):
            return hold
        sheet, cid, revisions, digest = reviewed_sheet(getattr(ctx, "knowledge_service", None), key)
        unit = service.registry.get(key).unit
        if (sheet.metric, sheet.method, sheet.unit) != (key, method.method, unit) or method.unit != unit:
            return hold
        matching = [row for row in sheet.rows if row.conditions == conditions]
        bands = {tuple(row.range) for row in matching if q.label in row.labels}
        if len(bands) != 1 or any(label != q.label and label in text for row in matching for label in row.labels):
            return hold
        low, high = (service.registry.validate_metric_value(key, x) for x in bands.pop())
    except (ValueError, KeyError, OSError):
        return hold
    band = {"metric": key, "unit": unit, "range": [low, high], "protocol": protocol,
            "label": q.label, "conditions": conditions.model_dump(), "origin": sheet.origin, "citation_id": cid,
            "source_revision": revisions, "source_sha256": digest, "registry_version": service.registry.version_id}
    kind = "합성 예시" if sheet.origin == "synthetic" else "검토된 참고자료"
    message = (f"{kind}에서 ‘{q.label}’의 {q.property} 참고 범위는 {low:g}–{high:g} {unit}입니다.\n"
               f"{conditions.material} · {conditions.geometry} · {q.axis} · 설계 하중 {q.load} · 속도 {q.rate} · "
               f"변형률 {q.window} ({protocol['geometry_reference']}, 전 구간 압축).\n"
               f"측정법 {key} / {method.method}. 이 조건에 한한 검토 제안입니다. "
               f"출처 [{cid}] {next(iter(revisions))} SHA-256 {digest}.")
    return {"status": "preference_proposal", "band": band, "message": message}
