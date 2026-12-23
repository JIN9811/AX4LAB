# Create an Equipment Skill from a demonstration

Open **Main → Windows Automation** (`/equipment/windows`). Confirm the profile, Worker and equipment module before recording. **Generic · Skill Flow** and **Qmesys QM100T** have different inputs. Inspect the active profile in [Experiment devices](gui.md#register-devices) when the workflow is intended for an experiment.

The human demonstrates the procedure; the selected vision-capable Local/API model interprets the recording afterward. It does not compete with the operator for mouse control. Normal execution uses the reviewed, compiled Skill rather than asking the model to choose every click.

## Record and interpret

Before recording, use **Manuals & References** in Skill Recording to drop a manual or choose files. Originals go to the shared Knowledge Source Library; Equipment does not parse PDFs independently. Files are limited to 64 MiB each. Re-uploading the same file is harmless; different content with the same name requires renaming and never overwrites the original.

Uploading and publishing are separate. If Knowledge processing is off, open **Source Library** and enable automatic curation. Wait for **Ready for reference** before building a draft that should use the manual. The VLM receives relevant Knowledge-published notes, source references and applicability conditions. No matching or unavailable references are recorded explicitly; a successful upload alone is not evidence that the manual was consulted. Reference text cannot replace recorded actions or bypass review.

1. In **Windows Automation**, select the instrument profile and its paired Worker.
2. Record the procedure in the Windows bridge console. Capture targets **15 FPS**. Screen acquisition and encoding/storage are separate; timestamped keyboard/mouse events and their before/after images are retained alongside the full timeline.
3. Stop and save the recording. Finalization waits for pending writes. Check `evidence_complete`: disk errors, dropped evidence or capture failures must not be mistaken for a complete demonstration. Missed sampling deadlines are reported separately as `capture_timing_degraded` and require review; they do not mean a file write failed.
4. Select the saved recording and choose **Create Draft**. The selected vision-capable endpoint analyzes event/transition frames and creates an editable Skill. Keyboard shortcuts retain their full-resolution event images, and Windows Ctrl-key characters are normalized without changing the original evidence. If the model exhausts its output budget, authoring retries once with a larger bounded budget; a truncated response is never accepted as a completed Skill.
5. Open the workflow editor. Expand each step to review its intent, target, preconditions, expected outcome and success/failure evidence. Correct uncertain interpretations before saving the review.

The VLM sees at most 128 selected frames per recording, not every frame of the 15 FPS stream. Full original files remain available. Missing action coverage is disclosed and requires review; long demonstrations may be easier to review as separate Skills.

## Coach a draft in Expert Teaching

Open **Skill Recording → Expert Teaching** (`/equipment/teaching`) to turn an existing scenario into a Progress proposal. For a single recording, **Create Draft** in Skill Recording remains the direct path.

![Expert Teaching with source evidence, coaching and draft review](assets/screenshots/2026-12-22/equipment-teaching.png)

1. Choose **Import scenario** or a saved session. Inspect the source evidence and coaching history. Identify any required observation missing from the demonstration.
2. Enter a **New instruction**. Choose whether it replaces an earlier instruction, then **Save coaching**. Check the session revision before generating a new draft.
3. Select the authoring model and **Generate draft**. Compare saved attempts and review proposed policies, editable parameters and evidence gaps. Download the draft for inspection. A policy proposal leaves the active Progress unchanged.
4. In **Open Agent Manager** (`/equipment/agent-manager`), verify the intended profile and exact Skill versions. Review the branch conditions and terminal evidence before any deployment.

## Split a long demonstration

In the workflow editor, save your changes and choose **Split Skills → Generate Proposal**. The selected Local/API model uses the existing action annotations, up to 12 recorded images and applicable Knowledge references to suggest task boundaries. It does not record again or operate the device. A single-purpose workflow may return **no split recommended**.

- Review each part's steps, purpose, and before/after conditions. The proposal must cover every saved step exactly once in order, including waits; it cannot rewrite actions.
- **Create Drafts** asks for confirmation and creates separate, review-required Skill versions. The original Skill and the active equipment flow stay unchanged. Open the child links to review each draft before compilation, validation and deployment.
- Possible branches not demonstrated are marked **Needs demonstration**. They are saved as a non-executable composition proposal, not installed as runtime routes. Record the alternative before connecting it through the existing Skill Flow editor.
- Refreshing and reopening **Split Skills** restores the latest proposal and created-draft links. If the source workflow, annotations or recording changed before confirmation, generate a new proposal. Repeating the same confirmation does not create duplicates.

Proposals and composition records live in `memory/equipment_skill_splits/`; child packages live in the normal `memory/equipment_skills/` registry. Each child retains its source step IDs, source revision, and full original recording as evidence. Whole-recording evidence is context, not proof that the child is independently validated. A split does not itself make a Skill safe to execute.

## Review before deployment

- The recorded actions remain authoritative. A model cannot silently replace them.
- Proposed variables are suggestions, not automatic substitutions into commands.
- Proposed image locators require separate explicit approval. Approving only the description does not apply a target change.
- Use **Reject Locator & Save Review** to keep the recorded or manually corrected target instead of accepting a model proposal.
- Applying a locator invalidates old compiled programs. Annotation changes also invalidate previous validation/deployment: compile when needed, validate, test in the intended environment, then deploy again.
- A completed authoring job can still require review. **Review required** does not mean ready for execution.

## Visual error restoration

For a GUI failure proven to occur before the failed segment performed any action, the Equipment agent can examine a fresh screenshot and choose a bounded restoration: focus the configured window, wait briefly, or dismiss a non-operating transient dialog with one Escape.

After restoration it captures another screen and checks readiness before retrying the unexecuted segment/block. Completed steps are not replayed. Unknown action effects, missing/corrupted screen evidence, an unresolved dialog, or an active stop request require operator attention. This is GUI restoration, not permission to acknowledge arbitrary warnings or repeat a physical test.

Recovery decisions, before/after evidence and verification results stay in the execution record. They are candidates for later review, not automatically promoted changes to the deployed Skill. Existing end-of-workflow measurement and handoff checks still apply.

## Follow execution after deployment

**Deploy** builds, verifies and transfers the Skill. **Agentic Progress Run** is a separate execution control. Inspect **Execution details** for the resolved profile, program, Worker and mode. An execution can involve model selection and terminal review while approved intermediate steps follow the compiled workflow.

For a completed QM100T test, match the original test number, screen evidence and exported file before accepting the result. Use [Saved runs](run_resume.md#saved-runs) for a held result review. If selection failed before execution, use [Equipment selection recovery](equipment_selection_recovery.md). When the effect is uncertain, preserve the original attempt and reconcile it first.

## Deployment and limits

The Windows host needs the updated bridge source/package; Linux-only changes do not update a running Windows Worker. Both the Linux authoring/runtime process and the Windows recorder must load the new code before these behaviors are active.

Recording uses JPEG/PNG evidence, not an MP4 codec. Disk use depends on screen content and duration. The 15 FPS target is not a native-Windows performance guarantee. Use a short supervised demonstration to confirm capture rate and evidence completeness on the actual Windows host before recording a long procedure.
