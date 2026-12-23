---
{"topic_id":"bo-visualization","owner":"documentation","source_refs":["system/agents/bo_agent.md","system/agents/analysis_agent.md"],"source_revision":{"system/agents/bo_agent.md":"1342e802dcbe10d2e719716dc86ecac61fc63b3606949b785511a36b4bef521a","system/agents/analysis_agent.md":"beef195dbae4a39860e9a95cacf014d67f3eb7a7760359667b297a250dd826b6"},"verified_at":"2026-12-22T22:33:00+09:00","applicability":"Public AX4LAB reference: bo-visualization","status":"reviewed"}
---

# BO Visualization — LHS, Live Posterior and Objective

The BO Report shows which points are being explored and what is being optimized. A new plot does not itself establish a new measurement or performance improvement.

## Reading an acquisition maximum

A peak in expected improvement is a model-based opportunity, not a measured result. Compare it with the observed markers, uncertainty and units. In a final report the acquisition plot can remain visible even though no further candidate is requested. For a finite campaign, compare the iteration and observation count before reading consecutive plots.

## LHS

LHS shows initial points within the parameter space and their progress. Assigning a point differs from accepting a valid measurement for it. The initial plot can appear before any measurement.

Read the completed count, target count and next index together. Failed or ineligible observations do not count as successful initial experiments. An explicit-coordinate experiment retains its requested coordinates rather than being forced through LHS.

## Live Posterior

The Gaussian process (GP) estimates a response and model uncertainty from eligible observations. An early cycle may have no fitted posterior. Use the measurement record to assess instrument error or repeatability.

For a two-variable Gyroid study, inspect cell size and wall thickness on the physical axes. Saved 2D and 3D views can show the prediction, uncertainty and the selected acquisition. Read each color scale and check the acquisition label. A signed upper confidence bound (UCB) has different semantics from expected improvement (EI).

**Live Posterior** and **Initial Design / LHS** have independent histories. In the documented 20-cycle simulation, the supplied specimen and 19 generated designs account for 20 observations. Seven generated designs came from LHS and twelve from BoTorch. Use the recorded source for each candidate. See the [BO report](../../agents/bo_agent.md).

## EI / LogEI

Acquisition is the numerical criterion for choosing the next observation. Default Expected Improvement uses LogExpectedImprovement. LogEI and measured objective values have different axes, units and meanings; do not compare them directly. Other acquisitions may be configured.

## Objective Equation

The top equation describes the actual run-bound objective. SEA, energy density and load are distinct targets, not interchangeable objective scores. Display rounding must not alter stored candidate coordinates.

When reading historical results, check the run, loop and candidate identity. Plot inspection reads saved results; it does not rerun optimization or equipment.

[BO reference](../../agents/bo_agent.md), [measurement metrics](measurement-metrics.md), [artifact explorer](artifacts.md).
