<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [user, operator, researcher]
scope: [gui_tutorial, operator_workflow]
summary: Run one all-virtual cycle from Live, check its specimen and review recorded evidence.
source_of_truth:
  - runtime/web/templates/index.html
  - runtime/web/static/app.js
  - runtime/web/templates/planning.html
  - runtime/web/static/planning.js
  - runtime/utils/test_mode_execution_profiles.py
  - runtime/web/templates/test_mode_settings.html
  - runtime/web/static/run_review_picker.js
  - runtime/web/static/virtual_lab_progress.js
  - runtime/app/test_scenario.py
last_verified: 2026-12-22
verified_against: d6df050
related_docs:
  - system/runtime/gui/visual_structure.md
  - system/runtime/test_mode.md
supersedes: []
-->

# First Autonomous Run — Step by Step

[한국어](first_autonomous_run.ko.md) · [All tutorials](first_autonomous_run.md)

## Goal and prerequisites

Follow **one virtual specimen** from the Orchestrator (ORC) conversation to the final report. Keep three things to show that it worked — the run ID, the specimen ID and a result labeled with its virtual source.

You need an installed AX4LAB checkout, a reachable model backend and a browser. Start with [Requirements](../project/REQUIREMENTS.md) for installation. To check numerical analysis without a model, use the [compression rehearsal](experiment_recipes.en.md).

> **Test mode can operate real equipment.** Before sending a scenario command, verify the four device settings in Step 2. This exercise uses a dedicated idle session. Leave an active or paused experiment in its original session.

## Step 1 — Open the application

Use the running server if one is already available. To start an installed Linux checkout, run this from its outer root.

```bash
bash runtime/install/run_local.sh
```

Open [Main](http://localhost:7861). If the page is unreachable, read the launcher output. The optional `ax4lab up` alias must point to the intended checkout. After moving a checkout, rebuild its environment as described in [Install](../../runtime/install/README.md).

![Main with model status and Run Control](../gui/assets/screenshots/2026-12-22/main-dashboard.png)

Check **Runtime Backend**, **Current Models** and **Run Control**. If a model is only registered, check that the server actually offers it. See [model connections](user_manual.en.md#before-using-model-backed-controls).

## Step 2 — Choose the virtual execution profile

1. Open **Run Control → Test Mode Settings**. Record **Total Cycles** and the current profile settings so you can restore them after the exercise. The cycle count is shared by all three test paths.
2. Select **Virtual Bridge · Virtual Lab**. Under **Physical boundaries**, check **Preflight only** for **SpecimenMakingAgent**, **VisionAgent**, **ManipulationAgent** and **LabEquipmentAgent**.
3. Use `1` for **Total Cycles** in this exercise. If you changed a setting, choose **Save profile**. Select **Reload** and verify the stored revision, all four choices and the count. Active and resumed runs keep their own settings.

![Test Mode Settings with the four agent boundaries](../gui/assets/screenshots/2026-12-22/test-mode-settings.png)

The picture shows the built-in **15** before editing. For this exercise, verify **1** after reloading. Selecting a tab edits that path. The command in Step 4 specifies which path to run.

| Built-in test path | What to expect before any overrides |
|---|---|
| Virtual Bridge | All four device paths use virtual evidence or preflight. Agent stages still run. |
| Installed Printer | The real printer can receive an ejection-only job. The print body and cooling are skipped. Downstream devices can operate. |
| Physical Print | The real printer can print, cool and perform configured ejection. Downstream devices can operate. |

**Stop here** if any device is set to **Real device** or the saved profile cannot be verified. See [Test Mode](../../system/runtime/test_mode.md).

## Step 3 — Open the Live conversation

1. Return to Main. Choose the installed **AX4LAB Closed-Loop Autonomous Research Graph** under **Experimental Package** and check **Setup & requirements**. The screenshot in Step 1 shows **Not dry-run**. You can check the route without operating equipment by clicking **Dry run**. Verify the [selected package](../gui/gui.md#check-the-selected-package) if a hold remains.
2. Choose the configured **Inference** endpoint, set **Mode** to **live** and click **Open Live**. Allow pop-ups for this application if needed.
3. In Live, choose **Chat → ORC** to use the runtime conversation. Check **Orchestrator** as the target and **Ask** as the message type when the selectors are visible.

![Live conversation at Cycle 0 with Chat and ORC tabs](../gui/assets/screenshots/2026-12-22/live-chat.png)

The example shows the **Chat** tab. Select **ORC** beside it and look for **Message runtime…**. Check the package name in your own header.

**Open Live** opens a session. **Start test** on Main sends a direct test request without the name of the settings tab you last viewed. Use the ORC conversation below for this walkthrough. The ordinary **Chat** composer also supports discussion and drafting without sending a runtime instruction.

## Step 4 — Request and review the test plan

Verify that the saved **Total Cycles** from Step 2 is 1. In an idle ORC session, send this example once as the first message. It means “test mode, virtual bridge.”

```text
테스트 모드, 가상 브릿지
```

The test scenario can answer planning questions and supply normal review replies. It may proceed to execution. Follow the messages and switch to **ORC → Report** to see the **Research draft** or **Experiment Contract**. In the agent view, collapse the chat pane to inspect **Experimental Setup**.

![ORC report with the plan and route](../gui/assets/screenshots/2026-12-22/live-orchestrator.png)

This [report with the chat pane open](../gui/assets/screenshots/2026-12-22/live-overview.png) and the **Cycle 20/20** screenshot above come from a longer archived test. Check your own run ID, cycle count and outstanding inputs. Review any warning on your screen under [Operator Attention](../gui/gui.md#reading-operator-attention).

- Check the objective, units, material, outer dimensions and allowed variables. A Gyroid sheet uses cell size and wall thickness.
- Check for the virtual path and a single cycle. For a pending review, use **Review setup and route** to inspect the inputs, graph version and transitions. A draft marked **Planning · not started** still needs review.
- Open **Experiment details** in the Live header. Record the run ID when admitted and check that the stage advances. If asked to confirm physical placement, a motor, a printer or a UTM operation, leave it unconfirmed and recheck the selected path.

For a different virtual test, set [counts and optional boundary cleanup](user_manual.en.md#virtual-test) in the first message of a fresh idle session. To review the plan yourself, use the [ORC campaign exercise](user_manual.en.md#chat-campaign) in a separate planning session.

## Step 5 — Check design and specimen preparation

Select **DSN → Report** and identify the selected specimen. Compare its geometry, dimensions and parameter values with the contract. Open **Artifacts**, locate the candidate's STL when generated, and record the candidate ID, filename and digest where available.

![Design report for checking the selected specimen](../gui/assets/screenshots/2026-12-22/live-design.png)

Select **SPC → Report**. Match the specimen ID and check the preparation result. A thumbnail can precede constraint checks. A blank mass or print duration means the value is unavailable at that point. Keep any slicer estimate separate from a scale reading.

## Step 6 — Follow the agents without taking over their devices

![SPC report showing the preparation stage](../gui/assets/screenshots/2026-12-22/live-specimen.png)

1. Follow **VIS** for the observation source, **MAN** for the transfer record and **EQP** for the test result. Check the virtual source at each handoff. Leave standalone device controls untouched.
2. Open **Virtual Lab → Progress** from Main or **Experiment details → Virtual Lab** from Live. Choose the same run under **실험** and the specimen under **시편**. **최근 실험 따라가기** follows the latest run, which may change.
3. Select a station or move the slider to a saved event. **재생** steps through records. **마지막** returns to the latest point. Inspect **작업 이력** for the event time and status. Station drawings show the process sequence.

![Virtual Lab Progress with specimen selection, event history and curve controls](../gui/assets/screenshots/2026-12-22/virtual-lab.png)

**Checkpoint** — one specimen and one run link the handoffs. A stage that has no saved curve yet can display an empty chart. If progress stops, inspect that agent's **Timeline** before changing anything. See [Virtual Lab](../gui/gui.md#virtual-lab).

## Step 7 — Read analysis and BO

Select **ANL → Report**. Check the selected specimen, the force–displacement (N, mm) and stress–strain axes where available, the evaluation window and the mass source for specific energy absorption (SEA). Keep virtual SEA labeled as simulated.

![Analysis report for checking the response and units](../gui/assets/screenshots/2026-12-22/live-analysis.png)

Then open **BO → Report**. Initial Latin hypercube sampling (LHS) covers the allowed parameter ranges. Bayesian optimization (BO) uses accepted observations for later choices. A one-cycle budget can end with a final report and no new candidate.

![BO report for checking observations and proposal status](../gui/assets/screenshots/2026-12-22/live-bo.png)

Here **OBSERVATIONS 20** counts simulated observations in the longer example. A one-cycle exercise can finish before the posterior chart is available.

If a Gaussian process has been fitted, inspect the mean, uncertainty and acquisition views. For two variables, check both coordinates in the 2D or 3D view. A projection along one path does not cover the full search space. For a worked example of the two measurement windows, see [Audit a result](user_manual.en.md#measurement-audit).

## Step 8 — Find the files and review the session

1. Open **Artifacts** on the relevant agent. Use **All files** to clear filters. Check **Cycle** and **Attempt** before opening a file.
2. Record the run, specimen, candidate and attempt alongside the retained STL, curve data and BO outputs that exist. Follow references from `runs/<run-id>/` to any separately stored files under `artifacts/`.
3. On Main set **Mode → replay · read-only review**, choose the **Experiment session** by ID, then click **Open recording**.

![Artifact explorer with filters and file references](../gui/assets/screenshots/2026-12-22/live-artifacts.png)

![Main in replay mode with the recorded-session selector](assets/screenshots/2026-12-22/main-replay.png)

Look for **REPLAY** in the new window. Choose a recorded point and compare the same specimen's report. Only recorded points can be selected. If the session is missing, check archive availability. See [Replay](../gui/run_replay.md).

## Step 9 — Finish, or diagnose the first failure

Finish when the original run has a terminal result, one completed cycle and matching stage evidence. If automatic replies stop, check the pending request and **Timeline** in the same session. Investigate any hold or failure before proceeding. Do not resend the opening message.

| Symptom | First action |
|---|---|
| Live stays closed | Verify **live → Open Live** and pop-up permission. |
| ORC stays silent | Check backend, model availability, quota and the selected composer. |
| Draft stays idle | Check missing inputs, outstanding proposals and the current review. |
| `Invalid test BO settings` | Check the saved initial size and Gyroid bounds in the [BO workspace](../gui/gui.md#objective-and-bo-workspace). Keep **Total Cycles** at 1 for this exercise. |
| Unexpected physical prompt | Leave it unanswered and verify the saved profile and admitted path. |
| Stale or empty card | Check **Experiment details → Event stream / State sync**, run, cycle and **Timeline**. Use **Refresh runtime state** once. |
| Paused or failed run | Read the hold and use the [same-run recovery procedure](../gui/run_resume.md#saved-runs) when offered. |

## Next exercise

Restore any temporary test settings you changed and reload to verify them. If ending your own idle server, use its normal shutdown procedure or the correctly bound `ax4lab down` alias. Continue with [operator walkthroughs](user_manual.en.md) and [printer setup](device_workspace_3dp_usage.en.md).

## Verification scope

The 22 December 2026 instructions follow release `d6df050`. The figures illustrate an isolated installation and can show other run states. A separate 20-cycle TEST regression used one fixture followed by 19 generated STL designs, seven from LHS and twelve from BoTorch. Printing, transfer, weighing and compression in that regression were simulated. These counts describe that test only.
