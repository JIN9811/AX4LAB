# Held specimen complete route implementation plan

> **For agentic workers:** Use superpowers:executing-plans, inline execution.

**Goal:** Plan and connect direct/one-transfer/two-transfer placement from the actual held specimen to numbered-face Place.
**Architecture:** Existing planner in isolated domain 177 receives a live snapshot. Physical bridge executes validated stages with measured receiver contact and retained motor targets. Normal Place is preserved.
**Tech Stack:** Python, ROS 2 Jazzy, MoveIt, existing Docker runtime.
**Spec:** ../specs/2026-11-06-held-route-design.md

## Global constraints
No fake joint publication to domain 73; no new CAN writers, torque release, collision bypass or unrelated parameter changes. Keep runtime/deployment copies synchronized. Do not restart motor owner or RViz. Preserve held attachment through search worker reload. No push/commit requested; save scoped files and evidence, leaving existing changes intact.

## Review focus
Wrong scene/attachment reused; first receiver fails and donor opens; one-way candidate fails without trying return transfer; physical drift invalidates remaining stages; interruption during dual hold/release. Tests cover these failure modes.

## Tasks
- [x] 1. RED tests for live-seed continuity, domain isolation and direct/one/two-transfer fallback; implement isolated held planner and snapshot runner; GREEN + actual snapshot plan.
- [x] 2. RED route/ownership/contact tests; implement physical stage executor and persistent held CAD context; GREEN. Guard all opening and scene transfer transitions.
- [x] 3. Connect numbered Place/Plan and all-six plan menu; preserve ordinary Place; deploy idle worker only. Verify current face 3 complete route and six-face outcomes without motor motion. Document exact results and limitations.
- [x] 4. Independent code review, fix significant findings, final focused regression and runtime hashes.

## Ledger
- Scope: user asks full routes; no guarantee of feasibility for every XYZ. All failed alternatives are reported rather than accepted without collision checks.

- Completed: recorded actual held seed, all six full routes passed; 0/2 transfer selection depending on face. Result paths under work/placement-failure-20261106/all-six.
- Reviewer found and implementation fixed measured-vs-command transfer FK, contact freshness at donor open, exact released retreat/home audit, full physical closing sweep, and durable reservation cleanup. Final narrow review found no remaining blocker.
- Development and live runtime regression: 129 passed each. Measured attachment perturbation +0.1mm audited through remaining transfer/place/home; release scene audited through exact retreat/home.
- Deployment: 24 scoped files synchronized. Search worker 575875 -> 671031; motor owner and RViz untouched. No actual bimanual transfer run this turn. Owner currently has both sides released; no automatic torque enable performed.
