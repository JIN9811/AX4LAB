---
{"topic_id":"design-role","owner":"design_agent","source_refs":["system/agents/design_agent.md","system/runtime/three_level_control_model.md","docs/gui/design_workspace.md"],"source_revision":{"system/agents/design_agent.md":"f9e7c1fbb95dcc09faeafa79ae365a10976e6a9ac340d0115cbf63b38864d14b","system/runtime/three_level_control_model.md":"4bd05dcc64417d56dc9f9d0a9e414a71774e96912720cd8a1777984116a7331d","docs/gui/design_workspace.md":"0d0a05359788470863d8b2ccc7c8cfb7cddb60eb1223352276a65e69c6a02b9e"},"verified_at":"2026-12-22T22:33:00+09:00","applicability":"Public AX4LAB reference: design-role","status":"reviewed"}
---

# Design Agent — Specifications and Candidate Review

## Runtime decision reference

Design reviews the supplied candidate and manufacturing evidence. The current validated request owns coordinates, parameter bounds, fixed conditions and required checks. Documentation examples are not candidate inputs, test results or additional constraints.

## Overview

Design (DSN) turns experiment requests and BO coordinates into a checked specimen specification. Code prepares candidates, checks and geometry; the LLM chooses further checks, acceptance or owner review from supplied evidence. Acceptance is neither fabrication success nor validated performance prediction.

## Reproducing a workspace design

**Plan with saved revision** uses the stored profile. Check the saved revision if the editor has changed. See [Design Workspace](../../../docs/gui/design_workspace.md).

A selected workspace geometry carries its normalized request, representation, seed and source fingerprint. The final mesh receipt and the preview rendered from that STL are separate artifacts. When comparing two specimens, check those identifiers before comparing images. A workspace preview alone does not authorize fabrication.

## Inputs and outputs

Inputs are objectives, constraints, fixed material/geometry settings, and BO's requested parameters and parameter space. Outputs are the experiment specification, design candidate and handoff packet consumed by Specimen Making.

Coordinates retain their precision: a requested cell size of 7.13789 mm must not become 7 mm for display convenience. Out-of-range values and manufacturing violations are rejected with reasons, not silently adjusted.

## Reading the report

| Section | Meaning |
|---|---|
| Design Space | Requested variables, ranges and fixed conditions |
| Candidate Comparison | Available evidence for comparing candidates |
| Constraint Checks | Compliance and missing evidence |
| Handoff | Exact specification for fabrication |

Historical scores remain historical evidence, not measured performance or physical validation of the current candidate. Suitability checks and measured objective evaluation are separate stages.

## Internal structure

High covers LLM decisions. Middle covers candidate generation, checks, previews and handoffs. There is no direct-device Low task. Runtime IDE explains the same execution definition; CODE boxes are not additional execution stages.

![Design inputs and Specimen Making handoff](../../agents/assets/figures/design_01_closed_loop_handoffs.svg)

[Design reference](../../agents/design_agent.md), [BO role](bo-role.md), [Specimen Making role](specimen-role.md).
