import pytest


def test_overlap_budget_and_source_cost_control_selection():
    from learning.discrete_source_kg import choose
    widths = [1., 1.5, 2., 2.5, 3.]
    samples = [(0, 'utm', 1.0), (0, 'fem', 1.6), (4, 'fem', 1.9), (4, 'utm', 1.3)]
    def decision(rows, fem, fabrication, budget=20):
        return choose(widths, rows, {'fem': fem, 'fabrication': fabrication, 'utm': 1}, budget)
    assert decision(samples[:-1], 1, 3)['overlap_guard']
    assert decision(samples, 1, 3, 0)['stop'] == 'budget'
    cheap = decision(samples, .01, 9)
    costly = decision(samples, 12, .1)
    assert cheap['next']['source'] == 'fem' and costly['next']['source'] == 'utm'
    assert cheap['recommendation'] != decision([(i,s,3-v) for i,s,v in samples], .01, 9)['recommendation']


def test_collocated_fem_10_utm_20_preserves_target_fidelity():
    from experiments.benchmark import _botorch_observations
    from learning.botorch_backend import _validated_observations
    from learning.discrete_source_kg import choose
    from tests.unit.test_botorch_backend import _space, _observations
    space = _space()
    rows = [{**_observations()[0], "score":value, "fidelity":source}
            for value,source in [(10.,"fem"),(20.,"utm")]]
    legacy = _botorch_observations({"prior_evaluations":rows},space)
    assert _validated_observations(space,legacy)[1] == [15.]
    result = choose([1.,2.,3.],[(0,"fem",10.),(0,"utm",20.),(1,"fem",11.),(1,"utm",21.)],
                    {"fem":1,"utm":2,"fabrication":3},8)
    assert result["paired_designs"] == 2 and result["fem_offset_mpa"] == -10.
    assert result["target_means_mpa"][0] == pytest.approx(20.,abs=.1)


def test_equal_budget_target_only_baseline_and_oracle(tmp_path):
    """Use the synthetic target table only to evaluate recommendations after selection."""
    from experiments.airless_rehearsal_sources import fixture_value
    from learning.discrete_source_kg import choose
    import json
    from pathlib import Path
    import random
    widths = [1.,1.5,2.,2.5,3.]
    costs = {"fem":1,"fabrication":3,"utm":2}
    seed, budget = 17,11
    rows = [(i,s,fixture_value(i,s,seed)) for i in (0,4) for s in ("fem","utm")]
    cost_so_far = 6  # Both policies inherit the anchor and pay for the second matched design.
    result = choose(widths,rows,costs,budget-cost_so_far)
    action = result["next"]
    i,s = action["index"],action["source"]
    next_rows = rows+[(i,s,fixture_value(i,s,seed))]
    adaptive = choose(widths,next_rows,costs,budget-cost_so_far-action["cost"])
    def evaluate(i,cost):
        outcome = fixture_value(i,"utm",seed)
        return dict(index=i,width_mm=widths[i],utm_mpa=outcome,cost=cost,
                    regret_mpa=max(fixture_value(j,"utm",seed) for j in range(len(widths)))-outcome)
    trial = random.Random(seed).choice([1,2,3])
    target_rows = [(i,y) for i,s,y in rows if s=="utm"]+[(trial,fixture_value(trial,"utm",seed))]
    control = max(target_rows,key=lambda r:r[1])[0]
    report = dict(seed=seed,budget=budget,adaptive_actions=1, chosen_action=action,
                  finite_kg=evaluate(adaptive["recommendation"],cost_so_far+action["cost"]),
                  random_utm_best_observed=evaluate(control,cost_so_far+costs["utm"]+costs["fabrication"]))
    # Existing candidate-pool BoTorch with its default acquisition, constrained
    # to the same eligible grid and a UTM-only purchase for this comparison.
    from learning.botorch_backend import score_candidate_pool
    import torch
    remaining = [1, 2, 3]
    priors = [(i,y) for i,source,y in rows if source == "utm"]
    with torch.random.fork_rng(devices=[]):
        torch.manual_seed(seed)
        scored = score_candidate_pool(
            candidates=[{"spoke_thickness_mm": widths[i]} for i in remaining],
            vectors=[[widths[i]] for i in remaining],
            evaluated_vectors=[[widths[i]] for i,_ in priors], scores=[y for _,y in priors],
            acquisition="expected_improvement", kappa=2., xi=.01, exploration_weight=.35,
            exploitation_weight=.65, fit_max_iter=15)
    trial = remaining[max(range(len(scored)), key=lambda j: scored[j]["acquisition_value"])]
    best = max([*priors, (trial,fixture_value(trial,"utm",seed))], key=lambda row:row[1])
    report["plain_botorch_utm_pool"] = evaluate(best[0],cost_so_far+costs["utm"]+costs["fabrication"])
    report["plain_botorch_utm_pool"]["sampled_index"] = trial
    assert all(report[key]["cost"]<=budget for key in ("finite_kg","random_utm_best_observed","plain_botorch_utm_pool"))
    directory = Path("/snapshot/.verification")
    if directory.parent.is_dir():
        directory.mkdir(exist_ok=True)
        (directory/"source-comparison.json").write_text(json.dumps(report,indent=2))
