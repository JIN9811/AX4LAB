<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [operator, researcher, developer]
scope: [experiment_recipes, live_gui, module_contracts]
summary: Rehearse three compression routes, reproduce five 0–50% strain metrics and hand the settings to ORC without starting equipment.
source_of_truth:
  - runtime/app/experiment_recipes.py
  - runtime/graphs/recipe_bindings.py
  - runtime/agents/analysis/compression_rehearsal.py
  - runtime/web/static/experiment_recipes.js
  - runtime/agents/analysis/research_protocols.py
  - runtime/experiments/disconnected_lab/sea.py
  - runtime/web/templates/planning.html
  - runtime/web/static/route_review.js
  - runtime/web/static/research_setups.js
  - runtime/app/system_changes.py
  - runtime/mcp_tools/mesh_quality.py
  - runtime/agents/equipment/qm100t_cycle.py
last_verified: 2026-12-22
verified_against: d6df050
related_docs:
  - runtime/install/README.md
  - system/runtime/experiment_recipes.md
supersedes: []
-->

# Rehearse a compression experiment

[한국어](experiment_recipes.ko.md) · [All tutorials](first_autonomous_run.md)

Check whether installed modules can hand off a specimen, a loading curve and a measurement. The rehearsal simulates those exchanges and runs the Analysis calculation. You can reproduce the numbers without an LLM or devices. For a simulated multi-cycle campaign with design and optimization, use the [Virtual Lab tutorial](first_autonomous_run.en.md).

## 1. Check the installation

On a new Linux machine, follow [Install](../../runtime/install/README.md) for Python and uv. From the checkout root, preview the installation, inspect the proposed changes and install once.

```bash
bash runtime/install/bootstrap_linux.sh --dry-run
bash runtime/install/bootstrap_linux.sh
```

On an installed machine, start here from the checkout root.

```bash
cd runtime
../.venv/bin/python -m app.experiment_recipes --route transfer
```

Find `status: rehearsed`, `source: synthetic` and a `measurement` of **200 N** in the JSON. Count six entries in `trace`. Both `physical_ready` and `execution_enabled` remain `false`. The command uses the packaged closed-loop graph. Live checks the applied graph and active modules, so a difference between these two checks can help locate a missing binding.

## 2. Change the measurement in Live

Use the existing server. On an idle installation, you can start it from the checkout root with `bash runtime/install/run_local.sh`. Open [Live on the default local port](http://127.0.0.1:7861/live) or your configured address. If Live is waiting for a model endpoint, the CLI exercise remains available.

1. In **Chat** or **ORC**, open **Research brief → Experiment rehearsal**. If an ORC review is open, finish that review or use **Try in rehearsal** when offered.
2. Set **Starting point** to **Before transfer**. Choose **Peak force (N)**, **Gauge height (mm)** 20 and **Loading axis** z. Enter the height along the loading direction. There is no mesh lookup here.
3. Click **Rehearse**. Read **Synthetic curve**, **No device commands**, the six operations and **200 N**. Hover over an operation to see its owner, graph node and type.
4. Change the measurement to **Specific energy absorption to 50% compressive strain (J/g)**, enter **Mass (g)** 10 and rehearse again. Expect **0.1 J/g**. Changing an input clears the old result and disables export until a successful recalculation.

![Before transfer with six simulated steps and a calculated peak force of 200 N](assets/screenshots/2026-12-22/rehearsal-1920.png)

The 22 December 2026 capture uses the local rehearsal API and a synthetic curve. The equipment indicators belong to the isolated example session.

| Starting point | CLI route | Expected sequence |
|---|---|---|
| **Before transfer** | `transfer` | Pickup detection → transfer → placement verification → compression → Analysis → Guardian review |
| **Placed specimen** | `compression` | Compression → Analysis → Guardian review |
| **Loading curve** | `analysis` | Analysis → Guardian review. Only this route accepts your JSON points |

### Check the arithmetic

The example contains (0 mm, 0 N), (5 mm, 100 N) and (10 mm, 200 N) for a 20 mm gauge height. The window ends at 50% engineering strain, or 10 mm. The triangular area is ½ × 10 mm × 200 N = 1,000 N·mm = 1,000 mJ = 1 J. Divide by 10 g to obtain 0.1 J/g. This is loading work. A loading branch alone cannot determine dissipation over an unloading cycle.

| Measurement | Expected result | CLI metric |
|---|---|---|
| Peak force | 200 N | `peak_force_n` |
| Displacement at peak | 10 mm | `displacement_at_peak_mm` |
| Strain at peak | 0.5, dimensionless | `strain_at_peak` |
| Energy absorption to 50% specimen height | 1,000 mJ | `energy_absorption_50pct_mj` |
| Specific energy absorption to 50% compressive strain | 0.1 J/g at 10 g | `specific_energy_absorption_j_per_g` |

Peak location uses the first occurrence of a tied maximum. **Maximize** and **Minimize** set the requested objective. The measurement calculation stays the same. Rehearsal offers five numerical checks. The planning protocols here cover peak force and specific energy absorption (SEA). Confirm the proposed metric, method, units and route again in ORC.

## 3. Recalculate with a curve

Select **Loading curve** and choose a file under **Loading points · optional JSON**. Save this example as `points.json` if you want to repeat it offline.

```json
[
  {"displacement_mm": 0, "force_N": 0},
  {"displacement_mm": 5, "force_N": 100},
  {"displacement_mm": 15, "force_N": 300}
]
```

- Provide 2–16,384 finite numeric pairs in order. The browser accepts a points file up to 4,000,000 bytes. Start at (0, 0), strictly increase displacement, keep force nonnegative and cover at least half the gauge height.
- Convert instrument CSV data to the zero-referenced loading branch first. Keep the original data, units and conversion record. Preserve a real force drop. Reject repeated displacement or a return stroke in this input.
- With 20 mm, z and **Peak force (N)**, click **Rehearse**. The endpoint at 10 mm is interpolated between 5 and 15 mm. Expect **200 N**. The 300 N point is outside the window.

**Unverified input** identifies points sent to this AX4LAB server for calculation. **Use example** clears the file. Run **Rehearse** again to return to the synthetic curve. A matching number on two curves does not establish identical data or an instrument reading.

From `runtime/`, repeat the calculation with your file path.

```bash
../.venv/bin/python -m app.experiment_recipes --route analysis --points points.json
../.venv/bin/python -m app.experiment_recipes --route analysis --metric specific_energy_absorption_j_per_g --points points.json
```

The second command uses the example mass of 10 g. For a different mass or gauge height, save the adjusted recipe in Live and use `--recipe`.

## 4. Share or plan

### Reproduce the calculation

1. After a successful result, expand **Reproduction details**. Keep the method and **Result SHA-256**. Use **Save recipe** to download the settings and recipe checksum as JSON. Send any points file separately through an approved channel.
2. In another installation, select **Load recipe**. The browser checks the document and checksum. Loading replaces the rehearsal and clears selected points. **Before transfer** and **Placed specimen** rehearse again using local bindings. **Loading curve** waits for you to select points or use the example, then click **Rehearse**.
3. Compare source, metric, unit and result hash. A different route, objective, graph, module binding, input point or source label can change the digest even if the displayed value is the same.

For CLI reproduction, from `runtime/` use `../.venv/bin/python -m app.experiment_recipes --recipe recipe.json --points points.json` with an analysis recipe. Substitute the downloaded filename. Omit `--points` for the built-in example. A sealed recipe cannot be combined with `--route` or `--metric` overrides. `--export` prints only a portable recipe document.

### Move from rehearsal to planning

| Goal | Use |
|---|---|
| Prepare an ORC question | **Use in brief** fills the question and conditions. Recheck the axis, strain window, mass source and units. Only **Create draft** sends the brief for planning. The synthetic result stays out of the brief. |
| Test a proposed route | **Try in rehearsal** appears for compatible single-metric ORC reviews. It imports only the route and metric. Recheck the example dimensions, objective and required mass. |
| Compare another specimen or schedule | Use the [campaign walkthrough](user_manual.en.md#chat-campaign). In **Experiment setups**, **Save setup** stores research inputs tied to a graph version. **Load as draft** reopens them for review. |
| Continue an interrupted run | Inspect [Saved runs](../gui/run_resume.md#saved-runs) for the original checkpoint and allowed recovery. Loading a recipe or setup creates no continuation. |

### Resolve blockers before considering hardware

- **Blocked → Resolve before rehearsal** identifies missing operations. Check the applied graph, stage and active owner in Runtime IDE. For SEA, supply a positive mass in grams. For a checksum mismatch, export a fresh recipe from the original installation.
- **Before a physical run** lists separate checks. For a new Qmesys machine, choose **Lab Equipment → New equipment profile → Equipment module → Qmesys QM100T**. **New Profile** creates the record. **Apply** changes the selected equipment. Connections and skills must be configured separately.
- Each QM skill ID and version belongs to one profile in a registry. Use a separate registry for a second station requiring identical versions. Check both stop variants (0.5.2 and 0.5.3), measurement and RAW collection on the same Windows worker.
- **Test mode alone can still use hardware.** Check the selected [device boundaries](first_autonomous_run.en.md) before leaving rehearsal. For a measured result, follow the [evidence from specimen to analysis](user_manual.en.md#measurement-audit). Keep synthetic, imported and measured values distinct.

### If the planned design needs fabrication

For `disconnected_components`, compare original and final STL at the same dimensions in [Design Workspace](../gui/design_workspace.md). **Remove tiny boundary fragments (≤0.1%)** applies only to small detached pieces at the boundary. The rehearsal leaves the STL and existing cleanup settings unchanged.

**Gyroid → Sheet / wall** estimates face count as you edit. After generation, check **Triangles**. Above two million triangles and up to four million, printability inspection runs in batches. A 30 mm cube with a 5.8593 mm cell and a 0.6077 mm wall is an example with about 2.13 million faces and **Batched** inspection. `Mesh face budget exceeded` indicates an inspection limit. Review resolution and inspection requirements before changing physical dimensions.

## 5. Check System

This optional exercise requires a source checkout and a local model. In **Live → System**, ask `When does currentLiveRuntimeMap in planning.js withhold the map?` Compare the answer with the checked-out function. It requires a session, map geometry, a matching graph ID and nodes. A recorded graph hash must match. Keep local source in the local workflow and use only public questions with external models.

For a proposed change, inspect the diff and test result. **Review only** leaves the checkout unchanged. **Apply to main** is limited to BO plot colors, stroke widths and selected font sizes on local main. Confirmation checks the session and source again. If the review expired or the file changed, request a fresh diff. Applying does not commit or restart the server.

See [Experiment recipe contracts](../../system/runtime/experiment_recipes.md) for the interfaces behind this exercise.
