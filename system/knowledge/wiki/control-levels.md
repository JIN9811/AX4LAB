---
{"topic_id":"control-levels","owner":"documentation","source_refs":["system/runtime/three_level_control_model.md"],"source_revision":{"system/runtime/three_level_control_model.md":"581b7287f2423c0cb12f40453a02eed1e92697b08e7b22265d13631d6b9e151f"},"verified_at":"2026-12-13T00:00:00+09:00","applicability":"Public AX4LAB reference: control-levels","status":"reviewed"}
---

# High, Middle and Low — Control Levels

AX4LAB separates reasoning, software processing and physical execution by responsibility, not file location or whether functions share a file.

| Level | Responsibility | Examples |
|---|---|---|
| High | Bounded LLM reasoning and decisions | Design candidate review, Analysis result acceptance |
| Middle | Processes, APIs, computation and validation | Curve parsing, BO computation, tool dispatch |
| Low | Physical equipment and driver execution | Printer commands, robot motion, test-machine control |

## Example: a proposed specimen

A model can ask for a candidate review. The geometry tool computes the mesh and reports its checks. A printer bridge can act only on an admitted fabrication request. A model reply, successful STL export and accepted print job are therefore three different records; none proves that the specimen was tested.

## LLM versus LLM call

LLM denotes the actual model decision boundary. LLM call is the code-side relationship that constructs context, invokes the model and processes its response. Showing LLM call in Middle does not classify the model itself as Middle.

Low does not mean every small software function. Parsers, numerical optimizers and retrieval tools are Middle, not devices. Agents without physical actuation do not need an artificial Low stage.

## Cross-cutting areas

Guardian/Safety covers safety, approval and stop conditions across levels. Knowledge/Evidence preserves the basis for inputs, decisions, commands, observations and results. These five areas are not five sequential execution stages.

## Device workspaces and the IDE

Device workspaces support manual configuration, commissioning and diagnostics. They may use the same bridges, but manual success does not prove completion of an automatic agent handoff.

Distinguish execution transitions from call/reference relationships in Runtime IDE. A CODE box is an implementation reference, not an extra execution stage.

[Control-level reference](../../runtime/three_level_control_model.md), [packages and plans](packages-and-plans.md).
