# LLAMBO proposals

In **BO Workspace → Optimizer Settings**, choose **LLAMBO · model-guided proposal**. Edit the single-source study and select **Propose candidate**. The example is synthetic. The proposed parameters appear in the recommendation panel. The JSON result includes the original metric, units, source, provider receipts and, for an adaptive proposal, the predicted mean, spread and expected improvement.

The provider named in the study receives the description, bounds and observation values. Use `vllm` for the configured vLLM connection or `openai` for the configured OpenAI connection. A provider failure holds the proposal. A study remains in the open page and is not saved as a campaign strategy.

## API

Submit `POST /api/bo/benchmark` with this body for an initial proposal.

```json
{
  "strategy": "llambo",
  "mode": "test",
  "llambo_study": {
    "provider": "vllm",
    "description": "Select a unit cell size for the next compression coupon.",
    "metric": "loading_SEA",
    "unit": "J/g",
    "source": "synthetic",
    "direction": "maximize",
    "budget": 6,
    "parameter_space": {"cell_mm": [6, 9], "material": ["TPU"]},
    "observations": []
  }
}
```

For a subsequent proposal, include each observation with the full parameter set, score and matching metric, unit and source. For example:

```json
{"parameters":{"cell_mm":7,"material":"TPU"},"score":0.08,"metric":"loading_SEA","unit":"J/g","source":"synthetic"}
```

Use a singleton for a fixed parameter and two ascending numbers for a continuous interval. Other multi-value lists describe a finite set of choices. Each observation consumes one unit of the study budget. The API accepts up to 8 parameters and 24 observations. It does not read the current Run, certify operator-supplied observations or add a candidate to the Design or equipment queue.

## Selection

With no observations, the configured model suggests initial candidates. Once scores are available, one completion samples up to four candidates conditioned on a target beyond the best observed score. Three further serial completions predict candidate scores. The application ranks candidates by Gaussian expected improvement in the requested direction. Model spread describes variation between predictions, not measurement uncertainty. Repeated candidates, invalid coordinates, incomplete predictions and out-of-scope observations are rejected. Budget or finite-space exhaustion returns `stopped`.

This implementation adapts the discriminative surrogate from the LLAMBO paper to bounded AX4LAB studies. [ICLR paper](https://proceedings.iclr.cc/paper_files/paper/2024/hash/84b8d9fcb4e262fcd429544697e1e720-Abstract-Conference.html) · [Author implementation](https://github.com/tennisonliu/LLAMBO)
