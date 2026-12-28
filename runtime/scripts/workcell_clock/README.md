# Virtual workcell timing

Run from the runtime directory in the AX4LAB Python environment. Use an
input directory containing the recorded timing samples in `inputs.json`
and the corresponding native ORC trace in `decisions.json`. To collect new
decisions, use the first command with the local model available in Test.
The remaining commands only replay recorded inference times and outcomes.

```sh
python -m scripts.workcell_clock.dispatch "$study"
python -m scripts.workcell_clock.sweep "$study" "$study/results" 1000
python -m scripts.workcell_clock.paired "$study" "$study/paired" 1000 "$study/results/summary.json"
```

The sweep compares rolling release, early LHS, early LHS plus BO and two
ORC request timings. Each policy receives the same seeded service times for
a trial. An additional delay affects the second printer after test four.
The paired run exercises both policies of the installed virtual dispatcher,
including its ownership, forecast, draft and BO handoffs. It charges the
same decision service time to both policies. The integrated path can reuse
a proposal prepared during the preceding handoff. The stand-alone early
release policies charge a fresh acquisition at the start of testing.

The replay uses an event clock with 7,200 seconds per print and 1,800 seconds
per compression. Rows in `inputs.json` supply earlier agent stage durations
and specimen data. The `mtc` array supplies measured load and unload times
by station. The acquisition function runs on the recorded initial responses
and an interpolation for unobserved coordinates. Use the replay for time
comparisons only. Run a separate native virtual campaign for model usage,
measured end-to-end time and synthetic specimen results.

The paired command can merge its timing statistics into a matching summary.
It writes the result to the paired directory. It never modifies the live
service. To publish, copy its summary to `memory/workcell_timing/summary.json`
under the configured memory root. Only include recorded wall times when both
real-model runs have finished. The Live API reads the published comparison
independently from active run state.

## Adaptive comparison

Use the same recorded inputs and ORC trace as the previous study. The final
arguments select 1,000 paired runs per scenario and 12 paired BO seeds.

```sh
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  python -m scripts.workcell_clock.adaptive "$study" "$study/adaptive" 1000 12
```

The command writes per-pair results for equal, delayed and mixed printer
durations and a separate `quality.json` with three results per seed in the
order one pending, two pending and two pending with a linear trend. Each
variant uses the same four initial LHS coordinates. The output includes a compact
`summary.json` with one representative Gantt pair per scenario. It reuses the
pickup solver and recorded inference durations. The replay assumes ORC releases
a successor and a worker is free to prepare it. It uses exact remaining times
for the bounded pickup comparison. To isolate the effect of this comparison,
call `replay(seed, True, "mixed", pickup_window_s=0)` for the previous adaptive
order and compare with the same seed using the default window. The replay
sends no hardware commands.

To publish the additional comparison, copy the adaptive summary to
`<memory_root>/workcell_timing/adaptive.json`. Keep the original
`<memory_root>/workcell_timing/summary.json`. The Live API includes the
adaptive study when both source identifiers match. Compare the two buttons
within **Adaptive**. Older policies use their own event clock.

See [Adaptive workcell scheduling](../../../docs/concepts/adaptive_scheduling.md)
for settings, operating limits and timing results.
