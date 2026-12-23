---
{"topic_id":"artifacts","owner":"documentation","source_refs":["system/runtime/loop_artifact_archiving.md","system/knowledge/publication.md","docs/gui/artifact_preservation.md"],"source_revision":{"system/runtime/loop_artifact_archiving.md":"ab518252acdab7a55856011d633dbe5759947a1acd116540e45f1677dc57003a","system/knowledge/publication.md":"5d40b6a58030721fc0017dbcf787c2ab67ec811544a5786ad9518446f6774aa4","docs/gui/artifact_preservation.md":"099473695c85f457b15d2df3f4ca3740990ff9553052274bc3b3511aa6c6241e"},"verified_at":"2026-12-22T22:33:00+09:00","applicability":"Public AX4LAB reference: artifacts","status":"reviewed"}
---

# Artifacts — Run Outputs and Records

Artifacts preserve inputs, outputs, events and files by run, loop, agent and attempt. They are not temporary dashboard illustrations. New loops and retries retain previous invocation records.

## Finding a missing curve

Open **Live → Artifacts → Outputs** for the agent that produced the result. The initial view includes **All cycles** for that agent. Select **Cycle** and **Attempt**, then search by specimen ID or filename. **All files** clears the filters within the selected session and includes older files without an owner. Check the session again after switching runs.

## Finding a result

1. Check the run and loop.
2. Open Artifacts from the relevant agent.
3. Select its report, plot or original file in the folder/file explorer.
4. Distinguish earlier attempts by identity and status.

Use **Folders** for the archive tree. **Reset** returns to the current session and agent. Files without a recorded cycle stay unassigned. See [artifact preservation](../../../docs/gui/artifact_preservation.md).

| File type | Contents |
|---|---|
| Input/result JSON | Conditions received and results returned |
| Events/tool records | Call order, observations and failures |
| Measurement CSV | Original equipment export |
| Reports/curves/figures | Derived interpretation and visualization |
| Manifest | Invocation/file identity and archival metadata |

Folders reflect the archive hierarchy, typically loop, agent and attempt under runtime/loops. Short display labels do not change original paths.

## Preview limits

CSV previews show at most 100 data rows and 40 columns. Large text and binary files use original-file links. Preview row counts are not measurement counts, and preview limits do not truncate original experimental data.

Chat-linked files can appear under Linked references in the same explorer. Reading files does not rerun past calculations or necessarily create new artifacts. Failure and cancellation records are retained; archival completion is separate from experiment success.

Original experiment files and private context do not belong in the public Wiki.

[Artifact reference](../../runtime/loop_artifact_archiving.md), [publication boundary](../publication.md).
