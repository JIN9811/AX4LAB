<!-- atr-doc
doc_type: plan
subtype: implementation
status: active
authority: execution
audience: [developer, maintainer]
scope: [runtime, live_gui]
summary: Wire Experimental Package selection and execution evidence.
execution_status: completed
governing_design: docs/superpowers/specs/2026-12-15-experiment-packages-design.md
related_docs: [system/modularity.md]
supersedes: []
-->

# Experiment packages Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Choose existing and new experiments without replacing the installed graph.

**Architecture:** Immutable local records using the existing graph, package and admission services. Controller owns the selection. Graph, device, skill and scientific dependencies are checked at use.

**Tech Stack:** Python, FastAPI, pytest, JavaScript, Playwright.

### Task 1: Library and runtime
- [x] RED: add runtime/tests/unit/test_experiment_library.py for independent revisions, stale, busy, restricted and non-default handoff cases. Run pytest on this file.
- [x] GREEN: implement runtime/app/experiment_library.py and wire runtime/app/main.py and runtime/app/controller.py. Use the existing package validator and server-side review resolution. Verify the dry-run and Run paths with no device access.

### Task 2: Operator flow
- [x] RED: test operator interactions with a local isolated browser and a non-default graph.
- [x] GREEN: connect runtime/web/templates/index.html and runtime_ide.html, runtime/web/static/app.js, planning.js, runtime_ide.js and the ORC review card to the library. Verify selection, labels, launch, review holds and stale-window handling.
- [x] Update docs/gui/gui.md, runtime/distribution-files.json and system/maintenance/repository_layout_manifest.json; run targeted regressions and inspect the diff. No device actuation.
