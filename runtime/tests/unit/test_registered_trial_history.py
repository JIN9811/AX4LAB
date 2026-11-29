"""Published trial evidence is bounded, retrieval-scoped and tied to the sealed planning input."""
from copy import deepcopy
import json
from pathlib import Path
import shutil

import pytest

from app import gyroid_study, inverse_route
from app.planning_dialogue import dialogue_for
from app.route_authoring import inventory
from orchestrator.approval_binding import fingerprint
from tests.unit.test_inverse_live import CLARIFY, REQUESTS, live_route, pending


STUDY = "E-INSPECT-CAMPAIGN-001"
PUBLIC = Path("system/runtime/evidence/2026-09-28-campaign-archive-summary.json")


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
@pytest.mark.parametrize("message,matched", [
    (REQUESTS["gyroid"], True),
    ("염 농도에 따른 용액의 전도도를 측정할 실험 경로를 설계해 줘.", False),
])
async def test_registered_knowledge_lookup_gives_author_only_observed_trial_facts(monkeypatch, tmp_path, message, matched):
    if not matched:
        monkeypatch.setattr(gyroid_study, "trial_history", lambda *_: pytest.fail("Read unrelated campaign evidence"))
    async with live_route(monkeypatch, tmp_path, lambda packet: CLARIFY) as live:
        draft = pending(await live.post(message))["request"]["draft"]
        packet, = live.packets
        studies = packet["inputs"]["studies"]
        if not matched:
            assert studies == {} and not draft["knowledge_evidence"]["sources"]
            return
        history = studies[STUDY]["historical_campaign"]
        assert history["status"] == "verified" and history["completed_observations"] == 15
        assert history["observations_by_phase"] == {
            "initial_design": {"count": 5, "next_candidate_present": 5},
            "acquisition": {"count": 9, "next_candidate_present": 9},
            "final_report": {"count": 1, "next_candidate_present": 0},
        }
        assert history["last_observation"] == {"iteration": 15, "phase": "final_report", "next_candidate_present": False}
        assert history["identity_matches"] == history["design_fabrication_stl_hash_matches"] == 15
        assert history["curve_and_metric_hash_matches"] == history["sea_formula_matches"] == 15
        assert history["physical_fabrication_independently_audited"] is False
        assert history["source_sha256"] == "bf1c396ab8326caacf07699fc697c57e82f7b1d379a035e87b58e17f4107030a"
        assert draft["knowledge_evidence"]["sources"][0]["facts"]["historical_campaign"] == history
        assert draft["inverse_design"]["study_evidence_version"] == 1
        for field in ("artifacts_sha256", "source_graph", "stage_dispatch", "max_cycles", "sea_J_per_g"):
            assert field not in json.dumps(history)
        assert packet["inputs"]["setup"] == {}
        # An old seal must compare exactly the facts its original author saw.
        inputs = deepcopy(packet["inputs"])
        del inputs["planning_brief"]
        del inputs["studies"][STUDY]["historical_campaign"]
        old = deepcopy(draft)
        del old["inverse_design"]["study_evidence_version"]
        old["inverse_design"]["inputs_digest"] = fingerprint(inputs)
        _, context, _ = inventory(live.controller)
        setup = dialogue_for(live.controller).values()
        inverse_route.verify_scope(live.controller, old, context, setup)
        inverse_route.verify_scope(live.controller, draft, context, setup)
        monkeypatch.setattr(gyroid_study, "trial_history", lambda *args: {"status": "unavailable"})
        inverse_route.verify_scope(live.controller, old, context, setup)
        with pytest.raises(ValueError, match="changed"):
            inverse_route.verify_scope(live.controller, draft, context, setup)


def test_missing_or_modified_audit_has_no_observation_counts(tmp_path):
    runtime = Path(__file__).resolve().parents[2]
    ref = gyroid_study.references(runtime)[STUDY]
    read = getattr(gyroid_study, "trial_history", None)
    assert callable(read), "Registered Knowledge has no content-verified trial history projection"
    dest = tmp_path / PUBLIC
    dest.parent.mkdir(parents=True)
    local = tmp_path / "runtime"
    local.mkdir()
    assert read(local, {"sha256": "foreign"}) is None
    invalid = deepcopy(ref)
    invalid["history"]["sources"] = [{"path": str(PUBLIC), "sha256": "invalid"}]
    assert read(local, invalid) == {"status": "unavailable"}
    del invalid["history"]["sources"]
    assert read(local, invalid) == {"status": "unavailable"}
    missing = read(local, ref)
    assert missing["status"] == "unavailable" and "completed_observations" not in missing
    shutil.copyfile(runtime.parent / PUBLIC, dest)
    assert read(local, ref)["completed_observations"] == 15
    with dest.open("ab") as output:
        output.write(b" ")
    changed = read(local, ref)
    assert changed["status"] == "unavailable" and "observations_by_phase" not in changed
