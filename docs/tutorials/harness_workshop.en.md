<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [researcher, developer, instructor]
scope: [agent_harness, recorded_review, design_handoff, experiment_recipes, optimization, recovery]
summary: Build the harness in Jupyter and follow a Gyroid through analysis, optimization, recovery and MCP review.
source_of_truth:
  - runtime/workshops/harness/01_Build_the_harness.ipynb
  - runtime/workshops/harness/02_Audit_the_trace.ipynb
  - runtime/workshops/harness/03_Design_handoff.ipynb
  - runtime/workshops/harness/04_Plan_and_build.ipynb
  - runtime/workshops/harness/05_Workcell_route.ipynb
  - runtime/workshops/harness/06_Measure_and_score.ipynb
  - runtime/workshops/harness/07_Optimization_loop.ipynb
  - runtime/workshops/harness/08_Memory_and_recovery.ipynb
  - runtime/workshops/harness/09_Review_the_campaign.ipynb
  - runtime/workshops/harness/10_Set_up_a_lab.ipynb
  - runtime/workshops/harness/11_Virtual_campaign.ipynb
  - runtime/workshops/harness/12_Reproduce_a_report.ipynb
  - runtime/workshops/harness/start.py
  - runtime/workshops/harness/requirements.lock
  - runtime/workshops/harness/lab.py
  - runtime/workshops/harness/lab_profile.py
  - runtime/workshops/harness/virtual_campaign.py
  - runtime/workshops/harness/compare.py
  - runtime/reporting/bundle.py
  - runtime/reporting/reproduce.py
  - runtime/workshops/harness/campaign.py
  - runtime/app/planning_schedule.py
  - runtime/mcp_tools/tpms_geometry.py
  - runtime/experiments/workcell.py
  - runtime/utils/utm_specimen_presence.py
  - runtime/graphs/recipe_bindings.py
  - runtime/app/experiment_recipes.py
  - runtime/utils/utm_csv.py
  - runtime/agents/analysis/loading_curve.py
  - runtime/experiments/benchmark.py
  - runtime/policies/guardian_recovery.py
  - runtime/app/run_recovery.py
  - runtime/knowledge/rag.py
  - runtime/app/routes/tutorials.py
  - runtime/web/templates/tutorial_workshop.html
  - runtime/workshops/harness/launch.py
  - runtime/workshops/harness/workshop.py
  - runtime/workshops/harness/data/cycle.json
  - runtime/agents/harness/profiles.py
  - runtime/agents/harness/native_session.py
  - runtime/agents/harness/turn_trace.py
  - runtime/mcp_tools/recorded_review.py
  - runtime/agents/design/execution.py
  - runtime/graphs/modules/design/module.yaml
last_verified: 2026-12-28
verified_against: cc2fab9 working tree, workshop source manifest 2026-12-28
related_docs:
  - docs/concepts/agent_harness.en.md
  - system/runtime/agent_harness.md
  - docs/tutorials/harness_workshop.ko.md
  - docs/tutorials/user_manual.en.md
supersedes: []
-->

# Build the harness and review an experiment in Jupyter

[Korean instructor guide](harness_workshop.ko.md) · [Agent harness concepts](../concepts/agent_harness.en.md) · [Runtime reference](../../system/runtime/agent_harness.md)

## Goal

Can you trace **31.32 g** from a sentence to a measurement? In 30 minutes you will assemble a recorded review and challenge the evidence behind it. A 15-minute extension lets you change one model proposal and see whether Design releases a specimen.

In the second track, **04–09**, build a Gyroid, trace the transfer, analyze its synthetic data and propose the next design. Bring your own result back through MCP.

The **40-minute lab** in **10–12** begins with a room profile. Run ten virtual trials, exchange a report ZIP with another group and test how mass changes the result. You can start here.

## Start the workshop

Open **Main → Run Control → Tutorials**. Select a lesson. AX4LAB opens a new workshop tab and starts Jupyter on demand with the same Python environment and source checkout as the main server. Reopening a lesson reuses the session. The workshop runs on the operator computer. Open the main UI through `127.0.0.1` or `localhost`.

The default room is `~/AX4LAB-Workshop`. Save changes before stopping AX4LAB. A server shutdown closes the managed kernels. AX4LAB keeps edited working copies and updates unedited lessons on a subsequent launch. Drag the divider or use its arrow keys. On a small screen switch between **Notebook** and **Workcell**.

### Teaching on another computer

Download **Offline kit** from Tutorials and extract it. From the folder containing `start.py`, run `python start.py` with Python 3.11–3.13. The first launch needs network access or a populated package cache. It installs the locked dependencies in a separate environment using uv or pip. Run `doctor` once on each computer before a class without internet. To use a dedicated room, run these commands in order.

```sh
python start.py init --room ./class --name "Materials lab" --printers Atlas Boreas
python start.py doctor --room ./class
python start.py workshop --room ./class
```

The last command starts Jupyter. Add `--port 8932` for another class on the same computer. Open the launcher's private URL in the same browser if prompted. Use a new room name to start over. Keep the original kit intact. Its executed notebooks are reference copies.

### From a lab profile to a reproducible study

1. **Set up the room.** In `class/lab.json`, edit the station names, seed, trial counts and durations. The default schedule uses two printers, 120 minutes per print, two per transfer and 30 per test. The first four designs use Latin hypercube sampling (LHS). Printing can overlap. One shared station handles transfer and testing. Each Bayesian optimization (BO) proposal uses the previous score. The default schedule spans 1,218 simulated minutes.
2. **Run 11.** Set `DOMAIN` to `"gyroid"` or `"airless_straight"`. Inspect the geometry, six graph steps per specimen and the equipment timeline. The CPU exercise uses AX4LAB geometry, optimization, CSV analysis and scoring. It estimates mass from volume at 1.24 g/cm³ and generates a synthetic force curve for teaching. These values cannot establish physical performance. The exercise requires no solver, model inference or device commands.
3. **Exchange the ZIP.** Run 12 with `ARCHIVE = None` to read the latest study from 11 or the packaged example on a fresh machine. To review another group's Phase 6 export, copy its ZIP into the notebook directory and set `ARCHIVE` to its filename. The installed analysis reads the archived inputs and compares output hashes without running any Python from the received ZIP. Inspect `comparison.json` and, for eligible trials, `mass-sensitivity.csv`. With `MASS_FACTOR = 1.10`, work stays fixed and specific energy absorption (SEA) falls by 9.09%. The original observations stay unchanged.

To repeat the exercise from a terminal, run the following from the extracted folder. The last command uses the bundled example. Substitute a run's `reproduction.zip` to check your own results.

```sh
python start.py run --room ./class --lhs 4 --bo 6
python start.py run --room ./class --domain airless_straight
python start.py replay runtime/workshops/harness/data/examples/reproduction.zip --room ./class --mass-factor 1.10
```

CLI outputs go to `class/results/`. Notebooks write to `class/runtime/workshops/harness/results/`. Each study has its own directory with `report.html`, `cycles.csv` and `reproduction.zip`. Add `--meshes` to `run` to include STL files. Open **Example study** in Tutorials for an immediate report preview.

**Optional connections.** `doctor` lists visible processors and the installed graph. To check a model, set `model` and `base_url` ending in `/v1` in `lab.json`, supply any token via `AX4LAB_WORKSHOP_TOKEN` and run `python start.py doctor --room ./class --check-model`. This checks only the model inventory. To make a new request see **Run a new question**.

**Full installation.** The ZIP contains the teaching modules. For device integration, prepare a full Linux checkout with `bash runtime/install/bootstrap_linux.sh`, then run `python runtime/workshops/harness/start.py control --room ./class` from the checkout root. Use an absolute room path when switching directories. `bindings.json` selects the room's private stores. `installation.json` supplies installation resources. Configure real devices through the existing control plane and Device Bridge. Teaching station names never select a physical device.

## Procedure

| Notebook | Try this in a cell | Expected observation |
|---|---|---|
| [01 · Build the harness](../../runtime/workshops/harness/01_Build_the_harness.ipynb) · 18 min | Set `ROLE` to `"manipulation"`. Then change the manual tool and compare questions A, B and C. | The coordinator can delegate. A specialist sees only its own read. The manual read is separate from the model calls. |
| [02 · Audit the trace](../../runtime/workshops/harness/02_Audit_the_trace.ipynb) · 12 min | Pause after three events. Reverse completion order. Swap a receipt ID in a copy. | Reordering results preserves ownership. The copied ID yields `receipt call_id`. Missing mass remains unknown while zero remains numeric. |
| [03 · Design handoff](../../runtime/workshops/harness/03_Design_handoff.ipynb) · 15 min | Compare acceptance, return and an unknown ID. Change the requested wall thickness and rerun from preparation. | The task can complete on all branches. Only a valid acceptance produces a Specimen handoff. |
| [04 · Plan and build](../../runtime/workshops/harness/04_Plan_and_build.ipynb) · 15 min | Set `LANES` to 1 and 2. Change the LHS seed and render a Gyroid from the first point. | Eight coupons give four initial points and four later trials. The minimum initial batch count drops from four to two. The first design produces an STL and a PNG. |
| [05 · Workcell transfer](../../runtime/workshops/harness/05_Workcell_route.ipynb) · 15 min | Switch `SIDE` from right to left. Compare an occupied platen with an empty one. Remove one graph binding in a copy. | The route changes. Vision distinguishes the frames. The unmodified recipe traces six operations. The incomplete copy identifies the missing owner before its first step. |
| [06 · Measure and score](../../runtime/workshops/harness/06_Measure_and_score.ipynb) · 15 min | Perturb one balance sample. Change `gross_g` from 12 to 22 with a 2 g tare. Hold the compression CSV fixed. | An unstable series is held. Doubling the net mass halves SEA. Both peaks stay fixed. |
| [07 · Optimization loop](../../runtime/workshops/harness/07_Optimization_loop.ipynb) · 15 min | Change `acquisition` and track the best score under matched trial budgets. | The next proposal and the best observation can be different. Trial scores come from an explicit teaching function anchored to the first curve. |
| [08 · Memory and recovery](../../runtime/workshops/harness/08_Memory_and_recovery.ipynb) · 10 min | Compare the best and latest results. Change one byte in a temporary CSV, restore the backup and attempt a second claim. | Guardian distinguishes a lost response from a missing session. The checkpoint detects a changed CSV. Only the first claim succeeds. |
| [09 · Review the campaign](../../runtime/workshops/harness/09_Review_the_campaign.ipynb) · 15 min | Compare three MCP calls with their resources. Search the guide and remove the window peak from a copy. | The review retains the specimen ID and digest. A missing interval peak stays unknown even when the full peak is available. |
| [10 · Set up a lab](../../runtime/workshops/harness/10_Set_up_a_lab.ipynb) · 10 min | Inspect the room, graph and two design packages. | Gyroid loads along Z and the tire along Y. |
| [11 · Virtual campaign](../../runtime/workshops/harness/11_Virtual_campaign.ipynb) · 20 min | Run four LHS and six BO trials. Compare one and two printers. | The shared transfer and UTM lanes serialize. The report contains ten synthetic scores. |
| [12 · Reproduce a report](../../runtime/workshops/harness/12_Reproduce_a_report.ipynb) · 10 min | Replay the ZIP. Set the mass factor to 1.10, then 1. | The curves stay fixed. The second comparison recovers the original scores. |

Press **Shift + Enter** for each cell. In **Harness**, select a delegation and follow its MCP call to **Evidence**. **Source** opens the installed function and line number. The built-in example has no measured arm side or pose. The Virtual Lab scene shows a reference layout. Its HUD annotates only linked readings. Without the local scene service, the same values appear in a compact panel.

## Carry one specimen through the experiment

Start at **04** for an 85-minute workshop. For a 45-minute lab run **04 → 05 → 06**. For a 30-minute data session run **06 → 07**. Each notebook reads the previous handoff on its first cell and prints either **Room handoff** or **Bundled example**. Choose `USE_ROOM = False` in 05–09 to reproduce a bundled input. For your own experiment, leave it true and rerun each downstream notebook in order after changing a parameter. Separate kernels do not update each other automatically.

**Follow the bytes.** In JupyterLab open `runtime/workshops/harness/results/campaign/`. The STL and PNG belong to `coupon-01`. The camera reads that PNG. The selected route and recipe travel in `05.json`. The balance series and compression curve are synthetic inputs. The 06 handoff stores the raw CSV alongside the mass, the interval and the derived score. The optimizer carries the score forward. The review in 09 reads the study record from 08 through a local MCP connection. Its JSON includes the retrieved guide passages. **Steps** shows each calculation. **Evidence** lists all outputs from that notebook. **Source** opens the installed implementation.

### Compression protocol

The evaluation window covers the first half of the specimen height. For a 20 mm coupon the displacement limit is 10 mm. Linear interpolation between 8 and 12 mm gives the endpoint. The window peak force is **166.71305 N**. The full curve reaches **372.6527 N** beyond the limit. Integrate load against displacement in the window and divide N·mm by 1,000 to obtain joules. At 10 g the result is 1.01008495 J / 10 g = **0.101008495 J/g** of specific energy absorption (SEA).

**Try a counterexample.** Change `last_load_kgf` from 38 to 45 and rerun 06–09. The CSV hash and full peak change. The interval peak and SEA stay fixed. Check the fields returned by Analysis and the source digest from Equipment. A retrieved guide paragraph explains the method. Your MCP result supplies the number for your run.

**Scope.** Real AX4LAB modules parse the schedule, generate geometry, inspect synthetic frames, execute the rehearsal graph, analyze data and serve review tools. The synthetic curve is independent of the geometry. The transfer recipe has its own reference ramp. There is no physical print, robot trajectory or test. The CPU `lightweight_pool` benchmark compares acquisition strategies using an illustrative response surface. It cannot establish material performance. The teaching archive in 01 and the supplementary 15-cycle campaign remain separate.

## Run a new question

The default `MODE = "replay"` needs no model once dependencies are installed. The small training snapshot is distinct from the 15-cycle campaign under Supplementary studies. The three filtered traces came from real local model turns on that snapshot. A and B named roles. C removed the role names. All three saw the same coordinator instruction.

To change a question, set `MODE = "native"` in 01 and rerun from Setup. This needs the installed native review CLI and one configured local inference endpoint. The notebook can read the local selection from AX4LAB on port 7861. To choose a specific compatible local endpoint, set `AX4LAB_WORKSHOP_BASE_URL` including `/v1` and `AX4LAB_WORKSHOP_MODEL` before launch. Use `AX4LAB_AGENT_CLI` for a nonstandard executable path. Keep credentials out of cells and screenshots. To review a local archive, also set `ARCHIVE` to a runs directory, run ID and one-based cycle. Select a record appropriate for the class. The chosen endpoint receives the question and delegated evidence.

For an optional comparison, set `COMPARE_CATALOG = True` in the last code cell of 01. The app returns its installed roles from `/api/workbench/recorded/catalog`. Set `SERVER_CYCLE` to a recorded run ID and cycle to inspect the specimen with the HUD endpoint. A nonempty `SERVER_QUESTION` sends one new turn to that server. This independent path uses its full roster. Leave the question empty to inspect only.

## Source map

- [Profiles](../../runtime/agents/harness/profiles.py) defines the coordinator instruction, roster and tool projection. [Archive tools](../../runtime/mcp_tools/recorded_review.py) binds the cycle and reads owner fields.
- [Native review](../../runtime/agents/harness/native_session.py) observes delegation IDs. [Gateway](../../runtime/agents/harness/native_gateway.py) grounds the summary. [Turn trace](../../runtime/agents/harness/turn_trace.py) supplies activity during a fresh turn.
- [Design graph](../../runtime/graphs/modules/design/module.yaml) declares the branches. [Execution](../../runtime/agents/design/execution.py) binds the revision. [Decision](../../runtime/agents/design/decision.py) uses the [MCP checkpoint](../../runtime/mcp_tools/operation_checkpoint.py). [Classroom transport](../../runtime/workshops/harness/owner.py) supplies controlled replies. The graph stops before physical dispatch.
- [Scheduling](../../runtime/app/planning_schedule.py) · [Gyroid geometry](../../runtime/mcp_tools/tpms_geometry.py) · [Routing](../../runtime/experiments/workcell.py) · [Vision](../../runtime/utils/utm_specimen_presence.py)
- [Graph bindings](../../runtime/graphs/recipe_bindings.py) · [Rehearsal](../../runtime/app/experiment_recipes.py) · [CSV parsing](../../runtime/utils/utm_csv.py) · [Interpolation](../../runtime/agents/analysis/loading_curve.py)
- [Benchmark](../../runtime/experiments/benchmark.py) · [Retry policy](../../runtime/policies/guardian_recovery.py) · [Checkpoint](../../runtime/app/run_recovery.py) · [Guide retrieval](../../runtime/knowledge/rag.py)

## Prepare another class

From a source checkout, use the workshop Python environment to run `python runtime/workshops/harness/build.py` after changes to the notebooks, guides or AX4LAB modules. It builds the guide pages, executes fresh copies against the selected files in `sources.txt` and writes `runtime/web/static/tutorials/AX4LAB-Harness.zip`. Keep the ZIP and its `SOURCE_MANIFEST.json` together. The manifest records the base commit and hashes of the actual working files, including uncommitted changes. Launch with a new `--room` for a new edition. The launcher preserves previous student edits.

## Instructor notes and recovery

Ask why Analysis has one attempt while Manipulation has four. Both fields are called `attempts`. The owner and call ID resolve the ambiguity. Compare 49.03325 N in the 25 mm window with 4805.2585 N over the entire curve. A source link validates provenance, not every sentence in an answer.

If new inference is unavailable, select replay explicitly and restore the captured questions. To start over, restart the kernel or launch with another `--room`. For the optional offline launcher, Ctrl+C in its terminal stops that workshop. The audit exports a new comparison JSON under the notebook's `results/`. The Jupyter server runs your code locally. This exercise uses no experiment controller or device dispatch.

On 28 December 2026 all twelve notebooks ran in fresh kernels. On 26 December the local model completed A, B and C with one, two and two owner reads respectively. New turns can differ. The portable package includes a source manifest and executed examples.
