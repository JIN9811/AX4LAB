<!-- atr-doc
doc_type: guide
subtype: tutorial
status: active
authority: procedural
audience: [operator, researcher, developer]
scope: [experiment_recipes, live_gui, module_contracts]
summary: Rehearse a compression route and reproduce a result without equipment.
source_of_truth:
  - runtime/app/experiment_recipes.py
  - runtime/graphs/recipe_bindings.py
  - runtime/agents/analysis/compression_rehearsal.py
  - runtime/web/static/experiment_recipes.js
  - runtime/tests/unit/test_experiment_recipes.py
last_verified: 2026-12-14
verified_against: isolated numerical rehearsal and Live browser fixture
related_docs:
  - runtime/install/README.md
  - system/runtime/experiment_recipes.md
supersedes: []
-->

# Rehearse a compression experiment

[한국어](experiment_recipes.ko.md) · [All tutorials](first_autonomous_run.md)

Use a known curve to check the measurement and the handoffs between installed modules. The handoffs are simulated; the Analysis code calculates the result. You do not need a model, a printer, a robot or a testing machine.

## 1. Check the installation

On a new Linux machine, install Python and uv as described in [Install](../../runtime/install/README.md). From the root of the checkout that includes this feature, run the first two commands once. On an installed machine, start at `cd runtime`.

```bash
bash runtime/install/bootstrap_linux.sh --dry-run
bash runtime/install/bootstrap_linux.sh
cd runtime
../.venv/bin/python -m app.experiment_recipes --route transfer
```

Look for `status: rehearsed` and `source: synthetic`. The example load rises from zero to **200 N** over the first 10 mm of a 20 mm specimen. Expect `physical_ready: false`: this check does not qualify hardware.

## 2. Change the measurement in Live

Use the running server or launch it with `bash runtime/install/run_local.sh` from the repository root. Open [Live](http://127.0.0.1:7861/live). If Live is waiting for a model endpoint, you can still use the command above.

1. In **Chat** or **ORC**, open **Research brief → Experiment rehearsal**.
2. Choose **Before transfer** to include pickup detection, transfer and placement verification. Choose **Placed specimen** to start at compression or **Loading curve** for analysis only.
3. Choose **Peak force**, height **20**, axis **z**, then **Rehearse**. Before transfer, you should see six steps and 200 N. Enter the height along the selected axis; the form does not infer it from a mesh.
4. Select specific energy absorption (SEA) and enter a mass of **10 g**. The area under the triangular loading curve is 1,000 N·mm, or 1 J. The result is **0.1 J/g**. Maximize/minimize describes the objective and does not change a measurement.

![Live showing the six handoffs and the numerical result](assets/screenshots/2026-12-14/rehearsal-1920.png)

The screenshot uses a simulated Live session with the real rehearsal API. The header and equipment statuses are examples.

## 3. Recalculate with a curve

Under **Loading curve**, choose a JSON file like this one. Displacement (mm) must increase strictly, force (N) must be nonnegative and the first pair must be (0, 0). Include at least half the gauge height, with at most 16,384 points. Convert instrument CSV data to a loading branch first.

```json
[{"displacement_mm":0,"force_N":0},{"displacement_mm":5,"force_N":100},{"displacement_mm":15,"force_N":300}]
```

At a height of 20 mm, the interpolated endpoint at 10 mm is 200 N. The later 300 N peak lies outside the window. **Unverified input** identifies user data sent to this AX4LAB server for calculation.

## 4. Share or plan

- **Save recipe** stores settings and a checksum. **Load recipe** checks the recipe against the destination installation. Share your points separately and select them again. Compare the result hashes under **Reproduction details**.
- **Use in brief** fills in the question and conditions without copying synthetic measurements. Check the text before selecting **Create draft** to send it to the model. For a compatible ORC review, **Try in rehearsal** brings back the route and metric only. Recheck dimensions and objective.
- **Blocked** links to the missing configuration. Check the applied graph and active owners in Runtime IDE. **Before a physical run** lists separate checks. For a new Qmesys machine, select **Lab Equipment → New equipment profile → Equipment module → Qmesys QM100T**. Use **New Profile** to create it and **Apply** only when you intend to switch. Connections and skills are not cloned.
- A QM skill ID and version can belong to only one profile in a registry. A second profile cannot share those deployments. Use a separate registry for a second station that needs the same versions. Before running, check that both stop variants (0.5.2 and 0.5.3), the measurement and RAW collection use the same Windows worker.

Continue with [First autonomous run](first_autonomous_run.en.md) for the separate setup and approval procedure. **Test mode alone does not disable hardware.**

If fabrication reports `disconnected_components`, compare the original and final STL at the same dimensions in [Design Workspace](../gui/design_workspace.md). **Remove tiny boundary fragments (≤0.1%)** applies only to small detached pieces at the boundary. A rehearsal does not change an STL or automatically enable cleanup in existing campaigns.

**Gyroid → Sheet / wall** estimates the face count as you edit. After generation, check **Triangles** for the actual count. Above two million triangles, preflight runs in batches up to four million. For example, a 30 mm cube with a 5.8593 mm cell and a 0.6077 mm wall has about 2.13 million faces and shows **Batched**. No resizing is needed. `Mesh face budget exceeded` indicates an inspection limit, not detached fragments. Review the design and inspection requirements.

## 5. Check System

With a source checkout and a local model, open **Live → System** and ask: `When does currentLiveRuntimeMap in planning.js withhold the map?` This is a read-only question. External models can receive public questions only, not local source.

For a proposed change, read the diff and the test result. **Review only** cannot write to disk. **Apply to main** is limited to BO plot colors, stroke widths and selected font sizes on local main. Confirmation checks the session and source again. If the file has changed, request a fresh diff. Applying a change neither commits it nor restarts the server.
