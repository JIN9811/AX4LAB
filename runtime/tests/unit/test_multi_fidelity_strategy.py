from copy import deepcopy

import pytest


def study():
    return {
        "widths_mm": [1., 1.5, 2., 2.5, 3.],
        "condition_id": "tpu68d-radial-20pct",
        "costs": {"fem": 1., "utm": 2., "fabrication": 3.},
        "remaining_budget": 5.,
        "observations": [
            {"width_mm": width, "source": source, "strength_mpa": value,
             "condition_id": "tpu68d-radial-20pct", "provenance": "synthetic_" + source}
            for width, source, value in [(1., "fem", 10.), (1., "utm", 20.),
                                         (3., "fem", 11.), (3., "utm", 21.)]
        ],
    }


def benchmark(packet):
    from experiments.benchmark import run_benchmark
    return run_benchmark({"strategies": ["multi_fidelity_bo"], "multi_fidelity_study": packet},
                         evaluator=lambda *_: pytest.fail("a recommendation cannot dispatch an experiment"))


def test_only_explicit_strategy_selects_discrete_sources():
    from agents.bo.agent import BOAgent
    assert BOAgent.normalize_settings({})[0]["benchmark_strategy"] == "bo"
    assert BOAgent.normalize_settings({"strategy":"multi_fidelity_bo"})[0]["benchmark_strategy"] == "multi_fidelity_bo"
    reply = benchmark(study())
    assert reply["ok"] and list(reply["strategies"]) == ["multi_fidelity_bo"]
    choice = reply["strategies"]["multi_fidelity_bo"]
    assert choice["backend_active"] == "botorch"
    assert choice["target_means_mpa"][0] == pytest.approx(20, abs=.1)
    assert choice["next"]["source"] in {"fem","utm"} and choice["next"]["width_mm"] in study()["widths_mm"]


@pytest.mark.parametrize("mutation",["foreign_condition","foreign_source","missing","capacity","outside_design"])
def test_bad_study_fails_before_optimization(mutation):
    packet = study()
    if mutation == "foreign_condition":
        packet["observations"][0]["condition_id"] = "different"
    elif mutation == "foreign_source":
        packet["observations"][0]["provenance"] = "synthetic_utm"
    elif mutation == "capacity":
        packet["widths_mm"] = list(range(1, 67))
    elif mutation == "outside_design":
        packet["observations"][0]["width_mm"] = 8.
    else:
        packet = None
    reply = benchmark(packet)
    assert reply["ok"] is False and not reply["strategies"]


def test_zero_budget_recommends_target_without_acquiring():
    packet = study()
    packet["remaining_budget"] = 0.
    trace = benchmark(packet)["strategies"]["multi_fidelity_bo"]
    assert trace["next"] is None and trace["stop"] == "budget"
    assert trace["recommended_width_mm"] in packet["widths_mm"]


def test_coherent_negative_source_correlation_disables_transfer():
    packet = study()
    packet["observations"][-2]["strength_mpa"] = 1.
    packet["observations"] += [
        {**packet["observations"][i], "width_mm": 2., "strength_mpa": v}
        for i,v in [(0,5.),(1,20.5)]]
    trace = benchmark(packet)["strategies"]["multi_fidelity_bo"]
    assert trace["source_correlation"] < 0 and trace["overlap_guard"]
    assert all(action["source"] == "utm" for action in trace["scores"])


def test_default_and_explicit_plain_bo_keep_same_deterministic_candidates():
    from agents.bo.agent import BOAgent
    from experiments.benchmark import run_benchmark
    def run(settings):
        normalized,_ = BOAgent.normalize_settings(settings)
        result = run_benchmark({"strategies":[normalized["benchmark_strategy"]],
            "budget":2, "seed":7, "bo_backend":"lightweight_pool",
            "parameter_space":{"wall_thickness_mm":[.6,1.2],"cell_size_mm":[5.,10.]},
            "multi_fidelity_study":study()}, evaluator=lambda request: {
                "ok":True, "candidate_id":request.get("candidate_id","fixture"),"objective_score":1.})
        return result["strategies"]["bo"]["curve"]
    assert run({}) == run({"strategy":"bo"})
