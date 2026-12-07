import pytest

from scripts import benchmark_sea_policies as bench


def test_paired_tables_keep_common_target_and_bound_startup_costs():
    seed = 0
    tables = [bench.fixture(seed, case) for case in bench.CASES]
    assert all(t["utm"] == tables[0]["utm"] for t in tables)
    assert tables[0]["fem"] != tables[1]["fem"]
    assert tables[0] == bench.fixture(seed, bench.CASES[0])
    for policy, expected in [("sea_mf", 12), ("utm_only", 10)]:
        run = bench.play(tables[0], policy)
        init = [a for a in run["events"] if a["phase"] == "initial"]
        assert init[-1]["spend"] == expected
        assert [a["index"] for a in init if a["source"] == "utm"] == [0, 14]
        assert len({(a["index"],a["source"]) for a in run["events"]}) == len(run["events"])
        assert all(0 < a["spend"] <= bench.BUDGET for a in run["events"])
        assert all(a["cost"] == (1 if a["source"] == "fem" else 5) for a in run["events"])
        assert sum(a["cost"] for a in run["events"]) == run["events"][-1]["spend"]
        if policy == "utm_only":
            assert len(run["events"]) == 6
            assert {a["source"] for a in run["events"]} == {"utm"}


def test_observed_target_curve_uses_only_purchased_utm_and_reports_unspent():
    trace = {"events":[{"spend":5,"source":"utm","value_j_per_g":.1},
                      {"spend":6,"source":"fem","value_j_per_g":.4},
                      {"spend":11,"source":"utm","value_j_per_g":.08}]}
    assert bench.at_spend(trace, 4) == {"best_utm":None,"utm_count":0,"spend":0}
    assert bench.at_spend(trace, 10) == {"best_utm":.1,"utm_count":1,"spend":6}
    assert bench.at_spend(trace, 30) == {"best_utm":.1,"utm_count":2,"spend":11}


def test_policy_calls_receive_only_paid_observations_and_retain_holds(monkeypatch):
    table = bench.fixture(0, "informative")
    seen = []
    def policy(widths, purchases, costs, remaining, **kwargs):
        seen.append(list(purchases))
        assert remaining == 18 and kwargs["unit"] == "j_per_g"
        raise ValueError("Two paired anchors need concordant source rankings for SEA transfer")
    monkeypatch.setattr(bench, "choose", policy)
    run = bench.play(table, "sea_mf")
    assert run["stop"] == "held_discordant_seeds"
    assert len(seen) == 1 and len(seen[0]) == 4
    assert all(row[2] == table[row[1]][row[0]] for row in seen[0])
    assert bench.at_spend(run, 30)["spend"] == 12
    def broken(*args, **kwargs):
        raise ValueError("unanticipated policy failure")
    monkeypatch.setattr(bench, "choose", broken)
    with pytest.raises(ValueError, match="unanticipated"):
        bench.play(table,"sea_mf")


def test_strict_matching_uses_a_debit_reached_by_both():
    def trace(costs, scores):
        return {"events":[{"spend":cost, "source":"utm", "value_j_per_g":score}
                          for cost,score in zip(costs,scores,strict=True)]}
    mf = trace([5,10,12], [.1,.13,.14])
    utm = trace([5,10,15,20], [.1,.13,.18,.22])
    strict = bench.last_common(mf, utm)
    assert strict["spend"] == 10 and strict["delta"] == 0
