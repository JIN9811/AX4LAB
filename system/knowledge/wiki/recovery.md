---
{"topic_id":"recovery","owner":"documentation","source_refs":["system/agents/equipment_agent.md","system/agents/vision_agent.md","system/agents/analysis_agent.md","system/device_bridges/plc_safety_bridge.md"],"source_revision":{"system/agents/equipment_agent.md":"bd3f0aa3a8aaccb5f763b48feaeb3b85b921e875c8f4006e63d784dc5d646361","system/agents/vision_agent.md":"9d3623a8d9c7b2f394557ddfcdf14ce6c4f321a77192e81bfb157467c2adcbab","system/agents/analysis_agent.md":"b11a92a43d9dc61492b7e7030d5908dc9c120acf3259b5d4051b010a079c6ae7","system/device_bridges/plc_safety_bridge.md":"cb6f97857c97f14ec59919cc77700e8b55ba4e2da660a445aaab8181ef881588"},"verified_at":"2026-12-13T00:00:00+09:00","applicability":"Public AX4LAB reference: recovery","status":"reviewed"}
---

# Recovery — Resume and Archived Evidence

Recovery establishes what actually completed and what may continue without replay. It does not simply relabel failure as success. Device stop state and data postprocessing are separate decisions.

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
