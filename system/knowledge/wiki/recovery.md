---
{"topic_id":"recovery","owner":"documentation","source_refs":["system/agents/equipment_agent.md","system/agents/vision_agent.md","system/agents/analysis_agent.md","system/device_bridges/plc_safety_bridge.md","docs/gui/run_resume.md"],"source_revision":{"system/agents/equipment_agent.md":"f10c462d7895eff1157739cc567d1eefa289082ca9e18f93071aabcf764e6886","system/agents/vision_agent.md":"7964840b7c54eb9ed34570ce84fdb4ca9182c1ddbe71c7e27ce4e032994ba268","system/agents/analysis_agent.md":"beef195dbae4a39860e9a95cacf014d67f3eb7a7760359667b297a250dd826b6","system/device_bridges/plc_safety_bridge.md":"1be2617c3324e3ed88230d023fba8eef8c04f8b2fda6186d817c0741f4bf4f4c","docs/gui/run_resume.md":"c41246759ecf3507ae6e98faf09fd06d241c88259899704aac6093d4637dc309"},"verified_at":"2026-12-22T22:33:00+09:00","applicability":"Public AX4LAB reference: recovery","status":"reviewed"}
---

# Recovery — Resume and Archived Evidence

Recovery establishes what actually completed and what may continue without replay. It does not simply relabel failure as success. Device stop state and data postprocessing are separate decisions.

Open **Live → Chat → Saved runs** and match the original run, cycle, specimen and next action. **View run** or Replay lets you inspect the record. When Live is idle, **Restore paused** loads an eligible, unused checkpoint. Optional support-program loading can start services. Recheck the workcell, device state, PLC and open approvals before deciding how to continue.

**Resume** can continue physical work. At a specialized hold, follow the saved step. **Review completed test** checks retained measurement evidence. **Review disposal** opens a separate review. Starting pickup and disposal can move the robot. For a new experiment with similar inputs, use **Setups → Load as draft**. See [saved runs](../../../docs/gui/run_resume.md#saved-runs).

| State | Review path |
|---|---|
| Paused | Resume under existing conditions |
| Test completed; terminal review failed | Revalidate run, specimen, CSV hash and completed tasks |
| Requested archived-image review | Non-actuating review of the historical scene |
| Partial execution or unknown effects | Hold; do not repeat automatically |

Original compression CSV, completed Skills/replays and image timestamps/hashes are evidence. Preserve them; do not overwrite old decisions or give historical images a current timestamp.

## Before interpreting a retry

Identify the last confirmed effect and the evidence still missing. A completed test with a failed export review differs from an interrupted test with uncertain progress. Match the original scope, block order and export hash. A review retry is not permission to run the physical sequence a second time.

## Historical images

Explicit archived review assesses the scene at capture time. It is not current physical clearance. A scoped path may retain the safety hold while continuing saved-data Analysis, Knowledge, BO and limited next Design. This is separate from resuming physical experiments.

Stopping at the next Design is a one-off recovery scope, not a permanent experiment rule or fabrication permission.

## Server and code application

Checkpoint restoration and limited hot reload do not actuate equipment. Hot reload validates supported modules at an inactive boundary; it cannot replace active/paused work or arbitrary modules. A controlled server update may still be required.

Recovery does not automatically clear PLC latches, operator stops or owner approvals. Past success cannot authorize new actuation when current effects are unknown.

[Equipment recovery contract](../../agents/equipment_agent.md), [Vision historical review](../../agents/vision_agent.md), [PLC safety boundary](../../device_bridges/plc_safety_bridge.md).
