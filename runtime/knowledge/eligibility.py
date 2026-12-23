"""Keep Analysis decisions authoritative when recording BO eligibility."""
import argparse
import json
from pathlib import Path
from typing import Any, Iterator


def bo_eligibility(analysis: dict, evaluation: dict, failures: list) -> dict[str, Any]:
    # Only use the legacy flag if there is no observation packet at all.
    observation = analysis.get("bo_observation", analysis)
    reasons = []
    if not isinstance(observation, dict) or "ok_for_bo" not in observation:
        reasons.append("missing_eligibility")
    elif type(observation["ok_for_bo"]) is not bool:
        reasons.append("invalid_eligibility")
    elif not observation["ok_for_bo"]:
        reasons.append("analysis_excluded")
    if analysis.get("ok_for_bo", True) is not True or analysis.get("ok", True) is not True:
        reasons.append("analysis_blocked")
    if isinstance(observation, dict) and observation.get("feasible", True) is not True:
        reasons.append("observation_not_feasible")
    if evaluation and evaluation.get("feasible") is not True:
        reasons.append("objective_not_feasible")
    if failures:
        reasons.append("failure_tags")
    return {"ok_for_bo": not reasons, "eligibility_rule": "analysis_observation.v2",
            "exclusion_reasons": reasons}


def audit_ledger(path: Path) -> Iterator[dict[str, Any]]:
    """Read historical experiment/performance JSONL. Never infer an approval."""
    with path.open(encoding="utf-8") as rows:
        for number, line in enumerate(rows, 1):
            if not line.strip():
                continue
            ref = {"file": path.name, "line": number, "audit_rule": "knowledge-review.v2"}
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                item = None
            if not isinstance(item, dict):
                yield {**ref, "reason": "invalid_record"}
                continue
            ref.update(record_id=item.get("record_id"), run_id=item.get("run_id"))
            if item.get("stage"):
                signals = item.get("signals")
                missing = signals.get("missing_required_fields") if isinstance(signals, dict) else None
                retired = "evolution_evidence_packs"
                if item["stage"] == "knowledge" and isinstance(missing, list) and retired in missing:
                    yield {**ref, "reason": "retired_output",
                           "remaining_missing": [key for key in missing if key != retired]}
                continue
            quality = item.get("quality")
            flag = quality.get("ok_for_bo") if isinstance(quality, dict) else None
            evaluation = item.get("objective_evaluation")
            feasible = evaluation.get("feasible") if isinstance(evaluation, dict) else None
            if type(flag) is not bool:
                yield {**ref, "reason": "missing_or_invalid_eligibility"}
            elif flag and feasible is False:
                yield {**ref, "reason": "infeasible_but_eligible"}
            elif flag and (feasible is not True or quality.get("warnings")):
                yield {**ref, "reason": "eligibility_requires_review"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=audit_ledger.__doc__)
    parser.add_argument("ledger", nargs="+", type=Path)
    for ledger in parser.parse_args().ledger:
        for finding in audit_ledger(ledger):
            print(json.dumps(finding, ensure_ascii=False))
