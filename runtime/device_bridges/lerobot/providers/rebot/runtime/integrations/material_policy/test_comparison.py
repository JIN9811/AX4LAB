import torch


def test_known_oracle_and_wrong_policy():
    from .compare import grade
    from .learning import utility

    curves = torch.stack([torch.ones(361), torch.ones(361) * 3])
    scores = utility(curves, curves)
    correct = grade(scores, scores)
    assert correct["match_fraction"] == 1
    assert correct["mean_regret_kN2"] == 0
    assert grade(scores.flip(1), scores)["mean_regret_kN2"] > 4
