# Chat Research Tools Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Search, compare and understand AX4LAB evidence in Chat; transfer a visible draft in one click without sending it.

**Architecture:** Extend the registered Chat tool contract with a scoped read broker and explicit handoff proposals. Render server-validated evidence in the existing thread and use the actual destination composers.

**Tech Stack:** Python, FastAPI, Pydantic, httpx, Jinja, browser JS, pytest and Playwright.

**Spec:** [Chat research tools](../specs/2026-12-13-chat-research-tools.md)

## Global Constraints

- Preserve the two-slot scheduler, endpoint pin, memory consent and session/run checks.
- No equipment commands, hidden submits, arbitrary URLs, write dispatch, or experimental loop edits.
- Read-only actions in text Chat only. Use the existing English UI, existing desktop and mobile layouts.

## Review Focus

1. A casual reply after a research request must not search again.
2. A fake source or a redirected document must not be treated as evidence.
3. A private run must not reach an external model by default.
4. A session or provider change must invalidate requests in flight.
5. Moving to an occupied composer must preserve the unsent text.

---

### Task 1: Source adapters and local evidence

**Files:** Create `runtime/knowledge/chat_research.py`, `runtime/app/chat_evidence.py`, and `runtime/tests/unit/test_chat_research.py`.

- [ ] Test public source normalization, identifier mismatch, denied external routes, scope limits, empty and zero-valued records: `assert result["status"] == "unavailable"` when credentials are missing; `assert not result["items"]` on a denied read.
- [ ] From runtime, run `pytest tests/unit/test_chat_research.py -q` and confirm missing behavior.
- [ ] Implement `async search_public(kind: str, query: str) -> dict` with provider-specific fixed destinations, bounded results and no redirects; reuse the existing web provider configuration. Implement `local_evidence(owner, kind: str, query: str) -> dict` using scope-checked sources and retained records only.
- [ ] Repeat tests and check recorded outbound requests contain only the reviewed search terms, never context.

### Task 2: Native tool selection and response boundary

Automatically search for public research needs; review mixed or ambiguous queries first. Support configured API endpoints without native tools via bounded structured intent.

**Files:** Modify `runtime/backends/chat_cards.py`, `runtime/app/live_conversation.py`, `runtime/tests/unit/test_live_conversation.py`.

- [ ] Test actual adapter wire results for both backends: `assert "handoff" not in ordinary`, `assert stale.status_code == 409`, and that arbitrary function calls never reach devices.
- [ ] Run `pytest tests/unit/test_live_conversation.py -q` and verify the new cases fail.
- [ ] Extend the immutable display-only request with validated read operations and lane suggestions. Resolve evidence outside leases; recheck before returning and before a bounded synthesis call. Preserve plain text, cards, memory and file behavior.
- [ ] Rerun with `tests/unit/test_native_tool_calls.py` and `tests/unit/test_primary_planning_backend.py`. Verify nothing is sent on a lane shift.

### Task 3: Inline review and one-click handoffs

**Files:** Modify `runtime/web/static/live_conversation.js`, `runtime/web/static/route_review.js`, `runtime/web/static/live_conversation.css`, `runtime/web/templates/planning.html`, `runtime/tests/ui/live_conversation.cjs`, and both `docs/tutorials/user_manual.{en,ko}.md` guides.

- [ ] Add browser cases: select a source; preview a change; move to System and ORC; return to Chat; verify `assert.equal(posts.length, before)` across each move and preserve occupied editors. Start with Design + Approval selected and verify an ORC handoff targets Orchestrator + Ask instead.
- [ ] Run `node tests/ui/live_conversation.cjs` in runtime. Expect the new actions to be absent initially.
- [ ] Render plain-text evidence, visible queries and handoff drafts with explicit buttons. Reuse existing lane switching and real editor input events, and never send on navigation. Document external search, unsupported actions and evidence limits.
- [ ] Repeat desktop and mobile checks, run the focused and project suites, review the scoped diff and report failures. Keep unrelated working changes and the existing branch intact; do not push as part of this task.
