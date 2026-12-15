<!-- atr-doc
doc_type: plan
subtype: implementation
status: review
authority: execution
audience: [developer, maintainer]
scope: [runtime, live_gui, device_bridges]
summary: Read-only device capability evidence across Chat, System and ORC.
execution_status: planned
governing_design: docs/superpowers/specs/2026-12-15-device-capability-review-design.md
related_docs: [system/modularity.md]
supersedes: []
-->

# Device capability review Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Answer real specimen transfer and clearance questions before execution.

**Architecture:** One evidence projection with live read-only and offline sources. Share it with planning without changing motion or selection.

**Tech Stack:** FastAPI, Python, JS, pytest.

**Spec:** docs/superpowers/specs/2026-12-15-device-capability-review-design.md

## Global Constraints

No actuation, no raw task data in model prompts, no privileged writes. Use existing main checkout.

## Review Focus

- A generic replay is not disposal.
- Offline records do not prove service readiness.
- No side inference from printer names.
- Follow-ups retain the question and lookup source without treating an old answer as current state.
- Model decides intent and writes the answer; identical words may be a request for translation.
- Public and proxy calls do not expose the private catalog.

---

### Task 1: Read-only handling evidence

**Files:** runtime/app/{device_selection,device_capabilities,device_conversation,live_conversation,route_equipment,planning_dialogue}.py, runtime/backends/chat_cards.py, runtime/web/static/live_conversation.js, runtime/tests/unit/test_device_conversation.py.

**Interfaces:** Local GET /api/experiment/devices/capabilities and a descriptive planning projection. Chat requests this evidence through native or compatible model lookup and synthesizes its own answer.

- [ ] Add tests for transfer, clearance, station, planning, privacy and follow-ups; assert `response["non_actuating"] is True` and no execution path for a generic replay.
- [ ] Run pytest on test_device_conversation.py. Expected: FAIL, missing route or missing response.
- [ ] Add capability index, contextual local replies, scoped follow-ups, ORC review hints, and model lookup.
- [ ] Run pytest on test_device_conversation.py, test_device_selection.py, test_route_equipment.py, test_live_conversation.py. Expected: PASS.
- [ ] Review only the scoped diff; preserve unrelated edits.
