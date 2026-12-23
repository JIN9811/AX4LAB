"""Bound the catalog detail in a model turn. Full contracts remain authoritative."""

import json
import re

from workspaces.design.agent_inputs import ALIASES

_LOCAL_NAMES = {
    "자이로이드": "gyroid",
    "보로노이": "voronoi",
    "슈바르츠 p": "schwarz_p",
    "슈바르츠 d": "schwarz_d",
    "단순입방": "simple_cubic",
    "단순 입방": "simple_cubic",
    "벌집": "hexagonal_honeycomb",
    "허니콤": "hexagonal_honeycomb",
    "옥텟": "octet",
}
_DETAIL_BYTES = 22_000


def _named(text, name):
    word = r"[\s_-]+".join(map(re.escape, name.split("_")))
    return bool(re.search(r"(?<![a-z0-9_])" + word + r"(?![a-z0-9_])", text, re.I))


def relevant_fields(fields, message, current):
    """Keep registered names discoverable. Expand only shapes in this turn or plan."""
    parameters = fields["geometry_parameters"]
    names = fields["geometry_type"]["enum"]
    text = message + "\n" + json.dumps(current, ensure_ascii=False)
    selected = {name for name in names if _named(text, name)}
    for alias, canonical in {**ALIASES, **_LOCAL_NAMES}.items():
        if _named(text, alias):
            selected.add(canonical)
    variants = []
    for variant in parameters["variants"]:
        if variant["geometry_id"] not in selected:
            continue
        variants.append(
            {
                **variant,
                "fields": [
                    {
                        k: v
                        for k, v in f.items()
                        if k
                        in {
                            "key",
                            "type",
                            "unit",
                            "min",
                            "max",
                            "enum",
                            "options",
                            "default",
                            "role",
                        }
                    }
                    for f in variant["fields"]
                ],
            }
        )

    def size(value):
        return len(json.dumps(value, ensure_ascii=False).encode())

    if size(variants) > _DETAIL_BYTES:
        variants = [
            {k: v[k] for k in ("geometry_id", "representation")}
            | {"parameter_keys": [f["key"] for f in v["fields"]]}
            for v in variants
        ]
        if size(variants) > _DETAIL_BYTES:
            variants = []
    profiles = fields["design_profile_id"]
    saved = profiles["profiles"]
    if size(saved) > 4_000:
        saved = [p for p in saved if p["id"] in text or (p["name"] and p["name"] in text)]
        if size(saved) > 4_000:
            saved = []
    return {
        **fields,
        "geometry_parameters": {
            **parameters,
            "variants": variants,
            "scope": "Details shown only for selected geometries. Ask for the shape if unclear.",
        },
        "design_profile_id": {
            **profiles,
            "profiles": saved,
            "registered_count": len(profiles["profiles"]),
        },
    }


def compact_series(packet):
    """Index repeated designs once in the prompt. Never compact the review or executable inputs."""
    values = packet["agreed_inputs"]
    items = values.get("specimen_series")
    if not items:
        return
    pending = packet.get("pending") or {}
    request = pending.get("request") or {}
    review = request.get("review") or {}
    summary = review.get("specimen_series") or {}
    if len(json.dumps([items, summary])) < 8_000:
        return
    order = []
    designs = []
    positions = {}
    for item in items:
        spec = item.get("geometry_request", item)
        key = json.dumps(spec, sort_keys=True, ensure_ascii=False)
        if key not in positions:
            positions[key] = len(designs)
            designs.append(
                {
                    k: v
                    for k, v in spec.items()
                    if k not in {"quality", "specimen_size_mm", "provider_version", "module_id"}
                }
            )
        order.append(positions[key])
    omitted = []
    if len(json.dumps(designs, ensure_ascii=False).encode()) > 14_000:
        selected = {
            int(n) - 1
            for n in re.findall(r"\b(\d{1,3})\s*(?:번째|번|th|st|nd|rd|#)", packet["message"], re.I)
        }
        selected.update(
            int(n) - 1
            for n in re.findall(
                r"(?:시편|specimen|sample|#)\s*#?(\d{1,3})", packet["message"], re.I
            )
        )
        detail = {
            order[i]
            for i in ([n for n in selected if 0 <= n < len(order)] + [0, len(order) - 1])[:6]
        }
        for i, spec in enumerate(designs):
            if i not in detail or len(json.dumps(spec)) > 1500:
                designs[i] = {
                    k: v
                    for k, v in spec.items()
                    if k in {"geometry_id", "geometry_type", "representation", "design_profile_id"}
                }
                omitted.append(i)
    packet["agreed_inputs"] = {
        **values,
        "specimen_series": {
            "count": len(items),
            "order": order,
            "designs": designs,
            "details_omitted_for": omitted,
        },
    }
    if pending:
        want = {k: v for k, v in review.items() if k != "specimen_series"}
        packet["pending"] = {**pending, "request": {"review": want}}
    if (packet.get("selected_input") or {}).get("draft_values", {}).get("specimen_series"):
        packet["selected_input"]["draft_values"] = {"specimen_series": "See agreed_inputs"}
    packet["policy"] += (
        " specimen_series here is a read-only index of the full reviewed list. Each order entry is the "
        "zero-based index into designs. The first specimen is designs[order[0]]. Use count for the total. "
        "Never infer omitted details. Only an explicit replacement of the complete series uses an update "
        "with a new list. Never submit this index in updates."
    )


def workcell_readback(message, pending):
    """Answer from the reviewed request. Never report planning inputs as live device state."""
    from app import planning_trial
    trial = planning_trial.readback(message, pending)
    fallback = trial, "trial_review"
    if not pending or pending.get("purpose") != "run_review" or len(message) > 300:
        return fallback
    if not re.search(r"프린터|픽업\s*위치|베드|\b(?:printers?|pickup station|beds?)\b", message, re.I):
        return fallback
    if re.search(
        r"연결|온라인|상태|가용|가능|측정|비교|시간|차이|이유|왜|어떻게|추천|결과|기록|이전|지난|어제|변경|바꿔|수정|"
        r"\b(?:online|offline|status|available|measured|results?|previous|yesterday|last run|change|why|recommend)\b",
        message, re.I,
    ):
        return None, ""
    request = pending.get("request") or {}
    review = request.get("review") or {}
    agreed = request.get("agreed_inputs") or {}
    choice = review.get("requested_printer")
    if not choice or not isinstance(choice, dict) or choice != agreed.get("requested_printer"):
        return None, ""
    ko = bool(re.search("[가-힣]", message))
    names = []
    sides = {"printer_left": "왼쪽" if ko else "left", "printer_right": "오른쪽" if ko else "right"}
    for profile in choice.get("profiles", [choice] if "profile_id" in choice else []):
        if not isinstance(profile, dict) or not profile.get("label") or not profile.get("station"):
            return None, ""
        side = sides.get(profile["station"], profile["station"])
        names.append(f"{profile['label']} ({side})")
    if not names and choice == {"policy": "auto"}:
        names.append("자동 배정" if ko else "automatic assignment")
    if not names:
        return None, ""
    facts = [("검토 중인 프린터는 " if ko else "Proposed printers · ") + " + ".join(names)]
    counts = review.get("requested_schedule") or {}
    if re.search(r"수량|시편|총|몇|개수|병렬|LHS|\b(?:count|total|specimens?|samples?|how many|parallel)\b", message, re.I):
        total = counts.get("specimens")
        lhs = agreed.get("initial_design_size")
        width = counts.get("parallel_printers")
        if total:
            facts.append(f"시편 총 {total}개" if ko else f"{total} specimens")
        if lhs:
            facts.append(f"초기 LHS {lhs}개" if ko else f"{lhs} initial LHS points")
        if width:
            facts.append(f"프린터 {width}대" if ko else f"{width} printer(s)")
    if trial:
        facts.append(trial)
    return " · ".join(facts), "workcell_review"


def series_readback(message, pending, language):
    """Use the exact reviewed dimensions for a request to read back a fixed sequence."""
    if not pending or pending.get("purpose") != "run_review":
        return None
    request = pending["request"]
    review = request.get("review") or {}
    entries = (review.get("specimen_series") or {}).get("items") or []
    if not entries or not re.search(
        r"두께|시편\s*순서|형상|구조|기둥\s*지름|스트럿|셀\s*크기|"
        r"\b(?:shape|diameter|thickness|specimen order|cell size)\b",
        message,
        re.I,
    ):
        return None
    if re.search(
        r"이전|지난|바꿔|변경|차이|이유|왜|어떻게|근거|추천|측정|결과|"
        r"\b(?:previous|last run|why|different|difference|how to|best|optimal|measured|results?)\b",
        message,
        re.I,
    ):
        return None
    wanted = {int(n) for n in re.findall(r"(\d{1,3})\s*(?:번째|번|th|st|nd|rd)", message, re.I)}
    wanted.update(
        int(n)
        for n in re.findall(
            r"(?:시편|specimen|sample|#)\s*#?(\d{1,3})(?!\d|\s*(?:개|mm))", message, re.I
        )
    )
    if re.search(r"마지막|\blast\b", message, re.I):
        wanted.add(len(entries))
    if re.search(r"첫\s*(?:번째|시편)|\bfirst\b", message, re.I):
        wanted.add(1)
    if re.search(r"두\s*번째|\bsecond\b", message, re.I):
        wanted.add(2)
    rows = [x for x in entries if x["ordinal"] in wanted] if wanted else entries
    if not rows or len(rows) > 6 or (wanted and len(rows) != len(wanted)):
        return None
    ko = language == "ko"
    facts = []
    for row in rows:
        name = row["geometry_id"]
        name = {
            "simple_cubic": "Simple cubic",
            "schwarz_p": "Schwarz P",
            "schwarz_d": "Schwarz D",
            "bcc": "BCC",
            "fcc": "FCC",
        }.get(name, name.replace("_", " ").capitalize())
        dims = []
        for key, label, eng in (
            ("cell_size_mm", "셀", "cell"),
            ("strut_diameter_mm", "기둥 지름", "strut diameter"),
            ("wall_thickness_mm", "벽 두께", "wall thickness"),
        ):
            value = row["parameters"].get(key)
            if type(value) in (int, float):
                dims.append(f"{label if ko else eng} {value:g} mm")
        if not dims or (
            len(dims) == 1 and re.search(r"두께|지름|thickness|diameter", message, re.I)
        ):
            return None
        prefix = f"{row['ordinal']}번" if ko else f"Specimen {row['ordinal']}"
        facts.append(f"{prefix} · {name} {row['representation']} · {', '.join(dims)}")
    size = request["agreed_inputs"].get("specimen_size_mm")
    if size:
        facts.append(
            ("외형 치수 " if ko else "Outer dimensions ")
            + " × ".join(f"{x:g}" for x in size)
            + " mm"
        )
    return "\n".join(facts)
