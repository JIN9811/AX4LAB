# Design workspace → agent input integration

## Intent

Make the existing installed geometry catalog usable through ordinary research
conversation and DesignAgent inputs, not only manually injected run metadata.
Preserve requested XYZ dimensions independently of the manufacturing envelope.

## Approach

Reuse the existing geometry request, provider validation, final-STL generation,
receipt, and Specimen handoff. Do not introduce another generator or change
device execution. A shared input adapter resolves catalog names, family fields,
or an explicitly selected saved profile into the existing geometry request.
Keeping a separate agent geometry list would repeat the current defect;
replacing the proven Gyroid BO loop wholesale is outside this repair.

## Scope

- Ordinary inputs expose installed shapes and representation-specific fields.
- Catalog requests and selected profiles survive orchestration and planning.
- Requested specimen dimensions are validated, never silently replaced by bounds.
- Legacy Gyroid wall/cell BO requests remain compatible; catalog inputs do not
  inherit unrelated Gyroid BO recommendations.
- Preserve final geometry identity and evidence through planning/report creation.
- Existing manufacturing review remains distinct from successful STL generation.
- Cover all 14 installed shapes at request/admission boundaries; run representative
  real STL generation without hardware access.

## Non-goals

No new geometry families, generic multi-family Bayesian optimization, arbitrary
LLM-written geometry code, hardware execution, production restart or auto-print
approval. New families require separate research and numerical validation.

## Acceptance

A 20×25×30 mm request remains exactly that size. Spinodoid and Voronoi requests
from ordinary input survive to the shared generator with their own parameters.
Unknown/disabled providers and wrong-family parameters fail explicitly. Saved
profiles are resolved only by explicit selection. Old Gyroid regression tests
remain green; no device tools are called by verification.
