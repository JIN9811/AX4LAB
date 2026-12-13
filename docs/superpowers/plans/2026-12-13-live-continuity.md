# Live continuity implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox notation.

**Goal:** Resume research in another local browser without restoring authority.
**Architecture:** A server-owned local thread store with optimistic revisions. Browser controllers serialize text, derive bounded extracts and leave ORC in charge of execution.
**Tech Stack:** Python, SQLite, FastAPI, vanilla JS, pytest, node:test, Playwright.
**Spec:** [Live continuity](../specs/2026-12-13-live-continuity.md)

## Global Constraints

Single trusted workstation user. No new dependencies, device actions, implicit model calls or new experiment commands. All file paths below relative to runtime.

## Review Focus

- Concurrent saves must not overwrite another window.
- Restoring text must not deliver it to a changed endpoint or resurrect authority.
- Bound both earlier excerpts and recent questions; keep originals on disk.
- Separate measured, requested and unavailable values.
- Distinguish disk, deployment and browser refresh.

### Task 1: Private Chat sessions and context

**Files:** app/live_threads.py, app/live_conversation.py, web/static/live_threads.js,
web/static/live_conversation.js, web/templates/planning.html, web/static/live_conversation.css,
tests/unit/test_live_threads.py, tests/js/live_threads.test.cjs, tests/ui/live_conversation.cjs.

**Interface:** POST /api/planning/chat/threads for list, read, save and delete.
Thread id plus expected revision. Snapshot consists of plain turns, draft,
brief and alternatives. Context function returns up to four History records.

- [x] Fail closed on bad origin, forwarded requests, oversized or executable data and conflicting revisions in pytest.
- [x] Verify Chat prompts retain measurements and recent text after a long conversation in node:test.
- [x] Implement local SQLite transactions, credential guards, status and conflict UI, temporary and saved threads.
- [x] Run targeted pytest, Node and two-browser checks. Verify no restore sends anything.

### Task 2: Research and ORC review

**Files:** web/static/route_review.js, web/static/live_conversation.css,
app/live_canvas.py, web/static/live_canvas.js, web/static/live_canvas.css,
web/templates/live_canvas.html, tests/unit/test_experimental_planning.py,
tests/ui/live_canvas.cjs, tests/ui/live_conversation.cjs.

**Interface:** ORCReview snapshot/restore text, review projection with hold codes,
verified values and recorded information. Existing validate URL remains authoritative.

- [x] Exercise reload of four fields, six alternatives and stale review; check Preview shows holds, sources and ORC link.
- [x] Implement durable projections with no approval fields, navigation by stage, preview data and comparison.
- [x] Run both node tests/ui scripts for PC and mobile; inspect screenshots.

### Task 3: System and deployment

**Files:** web/static/live_conversation.js, app/live_conversation.py,
scripts/check_live_deployment.py, tests/unit/test_live_threads.py,
distribution-files.json, ../system/maintenance/repository_layout_manifest.json,
../docs/gui/gui.md, ../docs/tutorials/user_manual.{en,ko}.md.

**Interface:** verified content digest after application; offline CLI takes an explicit target runtime.

- [x] Test missing asset, route and template and mismatching bytes; distinguish an unverified served file.
- [x] Implement digest verification and deterministic deployment checks. Document retention and boundaries.
- [x] Compare public files, run offline tests and review changes; preserve unrelated work.
