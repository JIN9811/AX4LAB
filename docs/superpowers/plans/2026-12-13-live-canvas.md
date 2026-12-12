---
doc_type: plan
subtype: implementation
status: active
authority: execution
execution_status: completed
governing_design: docs/superpowers/specs/2026-12-13-live-canvas-design.md
related_docs: [system/modularity.md]
supersedes: []
audience: [developer]
scope: [live_gui, runtime]
summary: Implement the Live card shell, validated next-run layouts and Canvas Manager.
---

# Live Canvas Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let operators compose module reports without editing a graph or changing a run.

**Architecture:** Store a versioned presentation overlay outside the graph. Filter it through registered cards at admission, hash it with the existing run presentation and reuse that record for Replay. Use the existing host and a shared card shell.

**Tech Stack:** FastAPI, Python, native JS, CSS Grid, pytest, Node, Playwright.

**Spec:** docs/superpowers/specs/2026-12-13-live-canvas-design.md

## Global Constraints

- All paths below are relative to runtime. No equipment, model, server restart or execution changes.
- Desktop 12 columns, 10 px gap/radius, 6 px controls, 12 px padding, 14 px titles; narrow screens stack.
- No executable settings. Existing controls and unknown cards fail open to their native presentation.

## Review Focus

- Concurrent writers must never silently overwrite a profile.
- Corrupt or oversized layouts must not cancel admission.
- Old runs must not inherit new preferences.
- A hidden stream must not demand a feed.
- Dragging must have a keyboard alternative; small screens must keep controls reachable.

---

### Task 1: Registry, profiles and admission

**Files:** app/live_canvas.py, app/live_presentation.py, app/main.py, tests/unit/test_live_canvas.py.

**Interfaces:** GET /api/live-canvas returns installed cards and state; PUT stores {revision, name, pages}; POST /api/live-canvas/validate checks without saving. Each owner page is an ordered list of {id, span, hidden, density, label}. A pinned presentation optionally holds canvas {version, revision, name, pages}.

- [x] Exercise the routes and run projection with the existing isolated controller. Check stale saves, unsafe input, protected cards, malformed storage and retained snapshots.
- [x] Run python -m pytest tests/unit/test_live_canvas.py. Expect missing endpoints first.
- [x] Provide validated owner declarations, atomic bounded storage, revision check, and optional validated projection before digest creation. Never read today's profile into Replay.
- [x] Run python -m pytest tests/unit/test_live_canvas.py tests/unit/test_live_presentation.py. Expect pass.

### Task 2: Shared Live card contract

**Files:** web/static/live_cards.js, web/static/live_cards.css, web/static/live_presentation.js, web/static/planning.js, web/templates/planning.html, agents/*/frontend/live_report.js, agents/core/*/frontend/live_report.js, tests/js/live_canvas.test.cjs.

**Interfaces:** shared presentation helpers consume Task 1 pages by owner/ID. Keep slot evidence and selection keys independent of labels.

- [x] Test hiding against subscription demand, legacy fallback, ordering and escaped labels.
- [x] Run node --test tests/js/live_canvas.test.cjs; expect failure before implementation.
- [x] Add stable IDs, shared shell and scoped tokens. Apply display-only sizing, ordering and visibility to admitted cards.
- [x] Run node --test tests/js/live_canvas.test.cjs tests/js/live_presentation.test.cjs; expect pass.

### Task 3: Canvas workspace and distribution

**Files:** web/templates/{runtime_ide,index,live_canvas}.html, web/static/live_canvas.{css,js}, app/main.py, tests/ui/live_canvas.cjs, distribution-files.json, ../system/modularity.md and ../docs/gui/gui.md.

**Interfaces:** /ide/live-canvas consumes the same catalog, pages and card markup as Tasks 1 and 2.

- [x] Test the real editor on desktop and mobile, including keyboard move, history, preview, undo, validation and save. Run node --test tests/ui/live_canvas.cjs; expect failure before the UI exists.
- [x] Add launchers, toolbar, searchable library, reorder/resize, inspector, preview, profile history and conflict handling. Include operator and author documentation and package paths.
- [x] Repeat the browser test; expect pass without console errors. Run related Live, Replay, IDE and packaging regressions. Inspect screenshots and review only the in-scope changes.

## Delivery

Keep the work on the requested main checkout. Leave unrelated changes alone. Do not deploy or push without a separate request.
