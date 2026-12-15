(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else {
    root.DesignWorkspace = api;
    document.addEventListener("DOMContentLoaded", api.boot);
  }
})(globalThis, function () {
  "use strict";
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const designTypes = (geometries) => ['2d', '3d'].filter(type => geometries.some(g => g.design_dimension === type));
  const geometriesForType = (geometries, type) => type ? geometries.filter(g => g.design_dimension === type) : geometries;
  const derivedSize = (geometry, values) => geometry.dimension_mode === 'annular'
    ? [values.outer_diameter_mm, values.outer_diameter_mm, values.width_mm] : null;
  const parameters = (geometry, representation) =>
    geometry.representation_parameters?.[representation] || {
      fields: geometry.fields || [],
      defaults: geometry.defaults || {},
    };
  const orientationAxes = (geometry, representation) =>
    geometry.representation_orientation_axes?.[representation] ||
    geometry.orientation_axes || ["x", "y", "z"];
  const structureLabel = (geometry, mode) => geometry.representation_labels?.[mode] || ({
    cylindrical_sheet: 'Sheet / wall', sheet: 'Sheet / wall',
    network_positive: 'Solid network (+)', network_negative: 'Solid network (−)',
    strut: 'Strut / beam', planar_extruded: 'Extruded wall', extruded_wall: 'Extruded wall',
    spatial: 'Spatial web / strut',
  }[mode] || mode.replaceAll('_', ' '));
  function parameterGroups(geometry, representation) {
    const groups = {design: [], settings: []};
    for (const field of parameters(geometry, representation).fields) {
      const role = geometry.parameter_roles?.[field.key] || "design";
      groups[role === "design" ? "design" : "settings"].push(field.key);
    }
    return groups;
  }
  function parameterSections(geometry, representation) {
    const remaining = new Set(parameterGroups(geometry, representation).design);
    const sections = [];
    for (const section of geometry.parameter_sections || []) {
      const fields = section.fields.filter(key => remaining.delete(key));
      if (fields.length) sections.push({...section, fields});
    }
    if (remaining.size) sections.push({id:"design", label:"Design variables", fields:[...remaining]});
    return sections;
  }
  function parameterColumns(geometry, representation) {
    const result = {unit: [], tire: []};
    for (const section of parameterSections(geometry, representation)) {
      const column = geometry.dimension_mode === 'annular' && ['tire', 'placement', 'assembly'].includes(section.id)
        ? 'tire' : 'unit';
      result[column].push(section);
    }
    return result;
  }
  function sameDesign(left, right) {
    if (!left || !right) return false;
    if (Boolean(left.boundary_cleanup) !== Boolean(right.boundary_cleanup)) return false;
    const ordered = value => Array.isArray(value) ? value.map(ordered)
      : value && typeof value === 'object'
        ? Object.fromEntries(Object.keys(value).sort().map(key => [key, ordered(value[key])])) : value;
    return ['module_id','geometry_id','provider_version','representation','parameters',
      'specimen_size_mm','orientation_deg','seed','quality','resolution'].every(key =>
      JSON.stringify(ordered(left[key])) === JSON.stringify(ordered(right[key])));
  }
  const normalizeColor = (value) => typeof value === "string" && /^#[0-9a-f]{6}$/i.test(value)
    ? value.toLowerCase() : "#3d94b8";
  const colorRGB = (value) => normalizeColor(value).slice(1).match(/../g).map(v => parseInt(v, 16) / 255);
  function samplingLabel(job) {
    const shape = job.receipt?.provider_metadata?.grid_shape || job.grid_shape;
    return shape?.length === 3 && shape.some(n => n !== job.request.resolution)
      ? ` · Grid ${shape.join('×')}` : '';
  }
  function layoutLabel(layout) {
    if (!layout) return '';
    const parts = [];
    for (const [key, label] of [['circumferential','Circumferential'],['radial','Radial'],['axial','Axial']]) {
      const pitch = layout[key + '_pitch_mm'], count = layout[key + '_count'];
      if (Number.isFinite(pitch)) parts.push(`${label} ${Number.isFinite(count) ? Number(count.toFixed(3)) + ' × ' : ''}${pitch.toFixed(2)} mm`);
    }
    if (Number.isFinite(layout.radial_rows)) parts.push(`${layout.radial_rows.toFixed(2)} radial rows`);
    return parts.join(' · ');
  }
  function placementPreviewLabel(mesh) {
    const label = {labelled_assembly:'Zone A / B & joining band',
      placement_only:'Envelope & cell placement'}[mesh.kind] || 'Envelope & rings';
    return label + ' · not an STL';
  }
  function createLayoutValidator(validate, show) {
    let token = 0;
    return {
      invalidate() { token++; },
      async update(request) {
        const own = ++token;
        try {
          const response = await validate(request);
          if (own === token) show(layoutLabel(response.effective_layout), false, response);
        } catch (error) {
          if (own === token) show(error.message, true);
        }
      },
    };
  }
  async function selectSubmittedJob(pending, isCurrent, select) {
    const job = await pending;
    if (isCurrent()) select(job.id);
    return job;
  }
  function errorMessage(body) {
    const d = body?.detail ?? body;
    return typeof d === "string"
      ? d
      : Array.isArray(d)
        ? d.map((e) => `${(e.loc || []).join(".")}: ${e.msg}`).join("; ")
        : d?.message || "Request failed";
  }
  function createGenerationTracker(now = () => Date.now()) {
    let job = null;
    const pending = state => ['submitting', 'queued', 'running'].includes(state);
    return {
      begin(request) {
        job = {state:'submitting', request, startedAt:now(), confirmedAt:now(), connected:true};
      },
      accept(value) {
        if (job?.id && job.id !== value.id) return;
        job = {...job, ...value, connected:true, confirmedAt:now()};
        if (!pending(value.state) && job.finishedAt == null) job.finishedAt = now();
      },
      fail(error) {
        job = {...job, state:'failed', error:{message:error}, finishedAt:now(), connected:true};
      },
      disconnected() { if (job) job.connected = false; },
      loading(id) { if (job?.id === id) job.loading = true; },
      loaded(id, error = '') {
        if (job?.id === id) {job.loading = false; job.viewError = error;}
      },
      view() {
        if (!job) return null;
        const busy = pending(job.state) || Boolean(job.loading);
        const offline = pending(job.state) && job.id &&
          (!job.connected || now() - job.confirmedAt > 10000);
        const labels = {submitting:'Submitting…', queued:'Queued', running:'Generating STL…',
          succeeded:'STL ready', failed:'Generation failed', cancelled:'Generation cancelled',
          interrupted:'Generation interrupted'};
        const seconds = job.startedAt == null ? null :
          Math.max(0, Math.floor(((job.finishedAt ?? now()) - job.startedAt) / 1000));
        return {...job, busy, label:offline ? 'Reconnecting…' : job.loading ? 'Loading STL…' : labels[job.state] || job.state,
          elapsed:seconds == null ? '' : `${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, '0')}s`,
          error:job.error?.message || (job.viewError ? `Viewer: ${job.viewError}. STL remains available in Jobs.` : '')};
      },
    };
  }
  function createArtifactLoader(fetcher) {
    const pending = new Map();
    return (key) => {
      if (!pending.has(key)) {
        const promise = fetcher(key).finally(() => pending.delete(key));
        pending.set(key, promise);
      }
      return pending.get(key);
    };
  }
  function createModel() {
    let selection = 0,
      poll = 0;
    const representations = new Map();
    const crops = new Map();
    const cropKey = draft => JSON.stringify([draft.module_id,draft.geometry_id,draft.provider_version]);
    const representationKey = (draft, representation = draft.representation) =>
      JSON.stringify([
        draft.module_id,
        draft.provider_version,
        draft.geometry_id,
        representation,
      ]);
    function stateFor(draft, geometry, representation) {
      const key = representationKey(draft, representation);
      if (!representations.has(key)) {
        representations.set(key, {
          parameters: clone(parameters(geometry, representation).defaults),
          orientation_deg: [0, 0, 0],
        });
      }
      return clone(representations.get(key));
    }
    return {
      moduleId: null,
      geometry: null,
      geometries: [],
      draft: null,
      jobs: [],
      invalidateSelection() {
        selection++;
      },
      async selectModule(id, fetcher, beforeSwitch) {
        const token = ++selection;
        const data = await fetcher(id);
        if (token !== selection) return false;
        beforeSwitch?.();
        const same = this.moduleId === id;
        this.moduleId = id;
        this.geometries = data.geometries;
        const previous =
          same &&
          this.geometries.find(
            (g) =>
              g.id === this.geometry?.id &&
              g.version === this.geometry?.version,
          );
        if (previous) {
          this.geometry = previous;
        } else this.selectGeometry(geometriesForType(this.geometries, designTypes(this.geometries)[0])[0]?.id);
        return true;
      },
      rememberRepresentation() {
        if (!this.draft) return;
        const d = this.draft;
        representations.set(representationKey(d), {
          parameters: clone(d.parameters), orientation_deg: clone(d.orientation_deg),
        });
        crops.set(cropKey(d), {
          specimen_size_mm: clone(d.specimen_size_mm), seed: d.seed,
          resolution: d.resolution, boundary_cleanup: Boolean(d.boundary_cleanup),
        });
      },
      selectRepresentation(representation) {
        this.rememberRepresentation();
        Object.assign(
          this.draft,
          stateFor(this.draft, this.geometry, representation),
          { representation },
        );
      },
      selectGeometry(id) {
        this.rememberRepresentation();
        this.geometry = this.geometries.find((g) => g.id === id) || null;
        const g = this.geometry;
        this.draft = g
          ? {
              module_id: this.moduleId,
              geometry_id: g.id,
              provider_version: g.version,
              representation: g.default_representation,
              parameters: clone(
                parameters(g, g.default_representation).defaults,
              ),
              specimen_size_mm: [30, 30, 30],
              orientation_deg: [0, 0, 0],
              seed: g.default_seed ?? (g.stochastic ? 42 : null),
              quality: "final",
              resolution: 128,
              boundary_cleanup: true,
            }
          : null;
        if (this.draft)
          Object.assign(
            this.draft,
            crops.get(cropKey(this.draft)),
            stateFor(this.draft, g, g.default_representation),
          );
        if (this.draft && derivedSize(g, this.draft.parameters))
          this.draft.specimen_size_mm = derivedSize(g, this.draft.parameters);
      },
      beginJobs() {
        return ++poll;
      },
      acceptJobs(jobs, token = poll) {
        if (token !== poll) return false;
        this.jobs = clone(jobs).slice(0, 20);
        return true;
      },
    };
  }
  function selectedPrintCheck(records, profileId, sha256) {
    if (!profileId || !sha256) return null;
    return records.find(r => typeof r.current === 'boolean' &&
      r.identity?.profile_id === profileId && r.identity.geometry_sha256 === sha256) || null;
  }
  function printCheckLabel(record) {
    if (!record) return 'Not checked';
    if (record.current === false) return 'Stale — run a new check';
    const result = record.result || {}, r = result.printing_requirements;
    if (!r) return result.error || result.failure_code || 'Unavailable';
    return `${r.printable === true ? 'Passed' : r.printable === false ? 'Failed' : 'Unassessed'} · Support: ${r.support_required === true ? 'Required' : r.support_required === false ? 'Not required' : 'Unassessed'}${r.reasons?.length ? ' · ' + r.reasons.join(', ') : ''}`;
  }
  function createIntroMotion({fit, savedContext}) {
    let fitted=Boolean(savedContext), context=savedContext;
    return {
      context: () => context,
      show(key) {
        if (!fitted || key !== context) {fit(); fitted=true; context=key;}
      },
    };
  }
  function pinnedReview(query, profiles) {
    if (!query.has("profile") && !query.has("revision")) return null;
    const profile = profiles.find(item => item.id === query.get("profile"));
    if (!profile?.review_pending || profile.available === false || String(profile.revision) !== query.get("revision"))
      throw Error("This Design review revision changed or is unavailable.");
    return profile;
  }

  function meshPlanLabel(plan) {
    if (!plan) return '';
    const suffix = plan.inspection === 'over_limit'
      ? 'Above print check limit (' + plan.limit.toLocaleString('en-US') + ')'
      : plan.inspection === 'batched' ? 'Batched print check' : 'Standard print check';
    return 'Grid ' + plan.samples_per_axis + '³ · ≈ ' + plan.estimated_triangles.toLocaleString('en-US') + ' triangles · ' + suffix;
  }
  function receiptMetrics(receipt) {
    const {checks, provider_metadata: meta} = receipt;
    const rows = [['Watertight', checks.watertight ? 'Yes' : 'No']];
    const percent = x => (100*x).toFixed(2) + '%';
    if (checks.component_count != null) rows.push(['Bodies', checks.component_count]);
    if (Number.isInteger(checks.triangle_count)) rows.push(['Triangles', checks.triangle_count.toLocaleString('en-US')]);
    if (checks.inspection) rows.push(['Inspection', {direct:'Standard', batched:'Batched', over_limit:'Over limit'}[checks.inspection]]);
    if (Number.isFinite(receipt.volume_mm3)) rows.push(['Volume', receipt.volume_mm3.toFixed(1) + ' mm³']);
    if (Number.isFinite(receipt.volume_fraction)) rows.push(['Envelope VF', percent(receipt.volume_fraction)]);
    const d = meta?.density, c = meta?.boundary_cleanup;
    if (d?.mode === 'volume_fraction') {
      rows.push(['Core VF · target', percent(d.target)]);
      if (Number.isFinite(d.sampled_final_core)) rows.push(['Core VF · sampled', percent(d.sampled_final_core)]);
      else if (Number.isFinite(d.sampled_achieved)) rows.push(['Core VF · pre-join', percent(d.sampled_achieved)]);
    }
    if (c?.removed_components) rows.push(['Fragments removed', c.removed_components],
      ['Volume removed', c.removed_volume_mm3.toFixed(4) + ' mm³']);
    return rows;
  }
  function wallLabel(result) {
    if (!Number.isFinite(result.minimum_sampled_mm)) return 'Unverified · ' + (result.reason || 'No measurement');
    const bound = result.minimum_sampled_mm >= result.search_limit_mm ? '≥ ' : '';
    const prefix = result.status === 'fail' ? 'Below limit · ' : '';
    return prefix + 'Sampled min ' + bound + result.minimum_sampled_mm.toFixed(3) +
      ' mm · ' + result.sample_count + ' rays · not a global minimum';
  }
  function boot() {
    const $ = (id) => document.getElementById(id);
    if (!$("design-page")) return;
    const model = createModel();
    const generation = createGenerationTracker();
    let modules = [],
      profiles = [],
      profile = null,
      fields = null,
      common = null,
      desiredJob = null,
      loadedJob = null,
      assetToken = 0,
      catalogToken = 0,
      profileToken = 0,
      profileContext = 0,
      editGeneration = 0,
      fieldGeneration = 0,
      viewer = null;
    let lastStl = null, loadingProfile = false, printToken = 0, jobOffset = 0;
    let wallToken = 0, wallMarkers = null;
    const viewers = new Map();
    const message = (text, error = false) => {
      const el = $("design-message");
      el.textContent = text;
      el.hidden = !text;
      el.dataset.error = String(error);
    };
    function renderGeneration() {
      const status = generation.view();
      $('generation-feedback').hidden = !status || (!status.busy && status.state === 'succeeded'
        && status.id !== loadedJob && status.id !== desiredJob);
      if (status) {
        $('generation-feedback').dataset.state = status.state;
        $('generation-status').textContent = status.label;
        $('generation-elapsed').textContent = status.elapsed ? `Elapsed ${status.elapsed}` : '';
        $('generation-detail').textContent = status.id === loadedJob && !status.busy && !status.error ? '' : [status.request?.geometry_id,
          status.id?.slice(0, 8), status.error].filter(Boolean).join(' · ');
        // Indeterminate: the worker reports lifecycle states, not a measured percentage.
        $('generation-progress').hidden = !status.busy;
      }
      updateAvailability();
    }
    async function api(path, method = "GET", body) {
      const response = await fetch("/api/design" + path, {
        method,
        headers: body ? { "Content-Type": "application/json" } : {},
        body: body ? JSON.stringify(body) : undefined,
      });
      const data = await response.json();
      if (!response.ok) throw Error(errorMessage(data));
      return data;
    }
    let layoutTimer;
    const layoutValidator = createLayoutValidator(
      request => api('/layout', 'POST', {request}),
      (text, error, response) => {
        const el = $('effective-layout');
        el.textContent = text ? `${error ? 'Layout: ' : 'Effective layout: '}${text}` : '';
        el.dataset.error = String(error);
        el.hidden = !text;
        if (error) clearLayout('Invalid parameters');
        else if (response?.layout_mesh) showLayout(response);
      },
    );
    const plan = $('mesh-plan');
    const planValidator = createLayoutValidator(
      request => api('/validate', 'POST', {request}),
      (message, error, response) => {
        plan.textContent = error ? message : meshPlanLabel(response?.mesh_plan);
        plan.dataset.warning = String(error || response?.mesh_plan?.inspection === 'over_limit');
        plan.hidden = !plan.textContent;
      },
    );
    function resetPlan() {
      planValidator.invalidate();
      plan.hidden = true;
      plan.textContent = '';
    }
    function scheduleLayout() {
      resetPlan();
      clearTimeout(layoutTimer);
      layoutValidator.invalidate();
      desiredJob = null;
      assetToken++;
      const el = $('effective-layout');
      el.textContent = '';
      el.hidden = true;
      const annular = model.geometry?.dimension_mode === 'annular';
      markResultCurrent();
      const sheet = model.geometry?.engine === 'legacy_gyroid' && model.draft?.representation === 'sheet';
      clearLayout(annular ? 'Updating preview…' : 'Select a tire pattern');
      if (!annular && !sheet) return;
      layoutTimer = setTimeout(() => {
        try {
          const request = readDraft();
          request.resolution = Number($('final-resolution').value);
          void (annular ? layoutValidator : planValidator).update(request);
        } catch (error) {
          if (!annular) {
            plan.hidden = false; plan.dataset.warning = 'true'; plan.textContent = error.message;
            return;
          }
          el.hidden = false; el.dataset.error = 'true'; el.textContent = error.message;
          clearLayout('Invalid layout');
        }
      }, 250);
    }
    function markResultCurrent() {
      if (!lastStl || sameDesign(lastStl.request, model.draft && {...readDraft(), quality:'final',
          resolution:Number($('final-resolution').value)})) return;
      clearResult();
      $('result-stale').textContent = 'Inputs changed · previous STL in Jobs';
      $('result-stale').hidden = false;
    }
    function clearResult() {
      resetWall();
      printToken++;
      loadedJob = lastStl = null;
      const view = viewers.get('design-viewer');
      if (view) {
        view.actor.setVisibility(false);
        view.win.getRenderWindow().render();
      }
      delete $('design-viewer').dataset.jobId;
      $('viewer-empty').hidden = false;
      $('result-title').textContent = '';
      $('result-checks').replaceChildren();
      for (const id of ['result-download','result-original','section-download']) {
        $(id).hidden = true;
        $(id).removeAttribute('href');
      }
      $('section-image').removeAttribute('src');
      $('section-result').hidden = $('print-check-controls').hidden = true;
      $('print-check-status').textContent = 'Not checked';
      $('generation-feedback').hidden = !generation.view()?.busy;
    }
    const action = (fn) => async (event) => {
      try {
        await fn(event);
      } catch (error) {
        message(error.message, true);
      }
    };
    const button = (label, fn) => {
      const el = document.createElement("button");
      el.className = "btn mini";
      el.textContent = label;
      el.type = "button";
      el.onclick = action(fn);
      return el;
    };
    function options(el, items, value) {
      el.replaceChildren();
      for (const [id, label] of items) {
        const option = document.createElement("option");
        option.value = id;
        option.textContent = label;
        el.append(option);
      }
      if (value != null) el.value = value;
    }
    function readDraft() {
      if (!model.draft) throw Error("Select an available geometry");
      model.draft.resolution = numberValue('final-resolution');
      if ($('boundary-cleanup').checked) model.draft.boundary_cleanup = true;
      else delete model.draft.boundary_cleanup;
      if (fields) model.draft.parameters = fields.read();
      if (common) {
        const values = common.read();
        model.draft.specimen_size_mm = values.specimen_size_mm;
        model.draft.orientation_deg = values.orientation_deg;
        model.draft.seed = values.seed;
      }
      if (derivedSize(model.geometry, model.draft.parameters))
        model.draft.specimen_size_mm = derivedSize(model.geometry, model.draft.parameters);
      return clone(model.draft);
    }
    function dirty(event) {
      editGeneration++;
      $("save-state").textContent = "Unsaved";
      updateAvailability();
      if (event?.target?.id !== 'profile-name') scheduleLayout();
    }
    function changeProfileContext() {
      model.invalidateSelection();
      loadingProfile = false;
      profileContext++;
      editGeneration = 0;
      $("save-state").textContent = "";
    }
    for (const id of ["profile-name", "final-resolution", "boundary-cleanup"])
      $(id).addEventListener("input", dirty);
    $('expand-inputs').onclick = () => {
      const all = $('design-columns').dataset.expanded !== 'true';
      $('design-columns').dataset.expanded = String(all);
      $('expand-inputs').setAttribute('aria-expanded', String(all));
      $('expand-inputs').textContent = all ? 'Compact parameters' : 'Show all parameters';
    };
    function renderFields() {
      resetPlan();
      clearTimeout(layoutTimer); layoutValidator.invalidate();
      $('effective-layout').hidden = true;
      const generation = ++fieldGeneration;
      const g = model.geometry,
        d = model.draft;
      $('boundary-cleanup').checked = Boolean(d?.boundary_cleanup);
      $("design-editor").hidden = !g;
      const annular = g?.dimension_mode === 'annular';
      $('design-columns').dataset.annular = String(Boolean(annular));
      $('tire-editor').hidden = !annular;
      $('expand-inputs').hidden = !annular;
      $('unit-preview-pane').hidden = !annular;
      $('editor-title').textContent = annular ? 'Unit cell' : 'Geometry';
      $(annular ? 'tire-common-slot' : 'result-common-slot').append($('design-common'));
      if (!g) return;
      $('final-resolution').value = d.resolution;
      const types = designTypes(model.geometries);
      $('design-type-row').hidden = !types.length;
      options($('design-type'), types.map(t => [t, t === '2d' ? '2D / Planar' : '3D / Spatial']), g.design_dimension);
      $('geometry-label').textContent = types.length ? 'Pattern' : 'Geometry';
      $('representation-row').hidden = false;
      $('representation-select').disabled = g.representations.length < 2;
      options(
        $("geometry-select"),
        geometriesForType(model.geometries, g.design_dimension).map((g) => [g.id, g.label]),
        g.id,
      );
      options(
        $("representation-select"),
        g.representations.map((r) => [r, structureLabel(g, r)]),
        d.representation,
      );
      const schema = parameters(g, d.representation);
      fields = WorkspaceFields.render(
        $("design-fields"),
        schema.fields,
        d.parameters,
        (values) => {
          if (generation !== fieldGeneration) return;
          d.parameters = values;
          if (derivedSize(g, values)) d.specimen_size_mm = derivedSize(g, values);
          dirty();
        },
      );
      const groups = parameterGroups(g, d.representation);
      $("design-settings").replaceChildren();
      $('tire-fields').replaceChildren();
      for (const key of groups.settings) $("design-settings").append(fields.rows[key]);
      $("design-settings-panel").hidden = !groups.settings.length;
      const columns = parameterColumns(g, d.representation);
      for (const [column, sections] of Object.entries(columns)) for (const section of sections) {
        const panel = document.createElement("section");
        panel.className = "design-parameter-section";
        panel.dataset.section = section.id;
        const heading = document.createElement("h3"); heading.textContent = section.label;
        const inputs = document.createElement("div"); inputs.className = "workspace-fields";
        for (const key of section.fields) inputs.append(fields.rows[key]);
        panel.append(heading, inputs);
        $(column === 'tire' ? 'tire-fields' : 'design-fields').append(panel);
      }
      for (const field of schema.fields) {
        if (field.description) fields.rows[field.key].title = field.description;
      }
      renderGuide(g, schema);
      common = WorkspaceFields.render(
        $("design-common"),
        [
          {
            key: "specimen_size_mm",
            label: "Specimen size",
            type: "vector",
            length: 3,
            min: 0.001,
            max: 1000,
            unit: "mm",
          },
          {
            key: "orientation_deg",
            label: "Orientation · X / Y / Z",
            type: "vector",
            length: 3,
            min: -360,
            max: 360,
            unit: "deg",
          },
          {
            key: "seed",
            label: "Seed",
            type: "integer",
            min: 0,
            max: 4294967295,
          },
        ],
        d,
        (values) => {
          if (generation !== fieldGeneration) return;
          Object.assign(d, values);
          dirty();
        },
      );
      const axes = orientationAxes(g, d.representation);
      common.rows.specimen_size_mm.hidden = g.dimension_mode === 'annular';
      common.controls.orientation_deg.forEach((el, i) => {
        el.disabled = !axes.includes(["x", "y", "z"][i]);
      });
      common.rows.seed.hidden = !g.stochastic && !("defect_ratio" in d.parameters);
      updateAvailability();
      scheduleLayout();
    }
    function renderGuide(g, schema) {
      const root = $("parameter-guide");
      root.replaceChildren();
      for (const text of [g.default_basis, ...(g.design_notes || [])].filter(Boolean)) {
        const p = document.createElement("p"); p.textContent = text; root.append(p);
      }
      const list = document.createElement("dl");
      for (const field of schema.fields) {
        const term = document.createElement("dt"); term.textContent = field.label;
        const detail = document.createElement("dd");
        detail.textContent = `${field.description || ""} Default: ${JSON.stringify(schema.defaults[field.key])}${field.unit ? " " + field.unit : ""}.`;
        list.append(term, detail);
      }
      root.append(list);
      for (const source of g.research_sources || []) {
        if (!/^https:\/\//i.test(source.url || "")) continue;
        const link = document.createElement("a");
        link.href = source.url; link.textContent = source.title;
        link.target = "_blank"; link.rel = "noopener noreferrer";
        const p = document.createElement("p"); p.append(link); root.append(p);
      }
    }
    function updateAvailability() {
      const module = modules.find((m) => m.id === model.moduleId);
      const available = !loadingProfile &&
        module?.state.enabled &&
        Boolean(model.geometry);
      $("save-profile").disabled = !available || !module.actions?.includes("generate");
      const progress = generation.view();
      $("generate-design").disabled = !available || profile?.available === false || !module.actions?.includes("generate")
        || Boolean(profile?.review_pending || progress?.busy);
      $("generate-design").textContent = progress?.busy ? progress.label : 'Generate STL';
      $("generate-design").setAttribute('aria-busy', String(Boolean(progress?.busy)));
      const selectedProfile =
        profiles.find((p) => p.id === profile?.id) || profile;
      const source = profile?.sea_proposal;
      $("sea-design-evidence").hidden = !source;
      $("sea-design-lineage").textContent = source ? JSON.stringify(source, null, 2) : "";
      $("sea-design-summary").textContent = source
        ? `Synthetic SEA proposal · ${source.value_mm} mm spoke · proposed ${source.source.toUpperCase()}` : "";
      $("save-profile").textContent = profile?.review_pending ? "Save reviewed profile" : "Save profile";
      const handoff = $("profile-to-live");
      $('delete-profile').disabled = !profile || loadingProfile;
      const canPlan = available && editGeneration === 0 && profile?.planning_url &&
        selectedProfile?.available && profile.revision === selectedProfile.revision;
      handoff.hidden = !canPlan;
      if (canPlan) {
        handoff.href = profile.planning_url;
        handoff.textContent = `Plan with saved revision ${selectedProfile.revision}`;
      } else {
        handoff.removeAttribute("href");
      }
      if (selectedProfile?.available === false)
        $("save-profile").disabled = true;
      $("selection-state").textContent = loadingProfile ? 'Loading profile…' : available
        ? model.geometry.agent_handoff === true
          ? module.actions?.includes("generate")
            ? "Agent handoff supported · geometry checks required"
            : "Unavailable · requires Generate"
          : "Manual only · no agent handoff"
        : model.moduleId
          ? "Module unavailable"
          : modules.some(m => m.state.enabled) ? "Select a module to begin." : "Enable a module first.";
    }
    // Module drafts are tab-local. Never restore a saved profile's write target.
    const moduleEdits = new Map();
    function acceptsDraft(geometries, request) {
      return geometries.some(g => g.id === request.geometry_id &&
        g.version === request.provider_version && g.representations.includes(request.representation));
    }
    async function selectModule(id) {
      if (id === model.moduleId && !loadingProfile) {
        model.invalidateSelection();
        return;
      }
      const accepted = await model.selectModule(
        id, moduleId => api(`/modules/${encodeURIComponent(moduleId)}/geometries`),
        () => {
          readIfPresent();
          if (model.draft && editGeneration) {
            moduleEdits.set(model.moduleId, {request: clone(model.draft), name: $("profile-name").value});
          }
        },
      );
      if (!accepted) return;
      changeProfileContext();
      profile = null;
      $("profile-select").value = "";
      $("profile-name").value = "";
      const edited = moduleEdits.get(id);
      moduleEdits.delete(id);
      if (edited && acceptsDraft(model.geometries, edited.request)) {
        model.selectGeometry(edited.request.geometry_id);
        model.draft = edited.request;
        $("profile-name").value = edited.name;
        editGeneration = 1;
        $("save-state").textContent = "Unsaved";
      }
      renderFields();
      renderModules();
    }
    function readIfPresent() {
      if (model.draft && fields) readDraft();
    }
    function renderModules() {
      const root = $("design-modules");
      root.replaceChildren();
      for (const module of modules) {
        const card = document.createElement("article");
        card.className = "workspace-card design-module";
        const select = button(module.label, () => selectModule(module.id));
        select.className = "workspace-launch";
        select.disabled = !module.state.enabled;
        select.setAttribute(
          "aria-pressed",
          String(model.moduleId === module.id),
        );
        const image = document.createElement("img");
        image.src = module.icon_url;
        image.alt = "";
        image.width = 72;
        image.height = 72;
        const label = document.createElement("strong");
        label.textContent = module.label;
        select.replaceChildren(image, label);
        const toggle = button(
          module.state.enabled ? "Disable" : "Enable",
          async () => {
            await api(`/modules/${module.id}/state`, "PUT", {
              enabled: !module.state.enabled,
              revision: module.state.revision,
            });
            await refresh();
          },
        );
        toggle.setAttribute(
          "aria-label",
          `${module.state.enabled ? "Disable" : "Enable"} ${module.label}`,
        );
        card.append(select, toggle);
        root.append(card);
      }
      updateAvailability();
    }
    async function refreshProfiles() {
      const token = ++profileToken;
      const data = await api("/profiles");
      if (token !== profileToken) return;
      profiles = data.profiles;
      options(
        $("profile-select"),
        [
          ["", "New profile"],
          ...profiles.map((p) => [
            p.id,
            p.name + (p.available ? "" : " · Unavailable"),
          ]),
        ],
        profile?.id || "",
      );
    }
    async function refresh() {
      const token = ++catalogToken;
      readIfPresent();
      const data = await api("/modules/refresh", "POST");
      if (token !== catalogToken) return;
      modules = data.modules;
      renderModules();
      await refreshProfiles();
      if (data.errors.length)
        message(data.errors.map((e) => e.message).join("; "), true);
      if (model.moduleId && modules.some((m) => m.id === model.moduleId)) {
        if (
          await model.selectModule(model.moduleId, (id) =>
            api(`/modules/${id}/geometries`),
          )
        )
          renderFields();
      }
      updateAvailability();
    }
    $("refresh-modules").onclick = action(refresh);
    $('design-type').onchange = () => {
      readIfPresent();
      model.selectGeometry(geometriesForType(model.geometries, $('design-type').value)[0]?.id);
      renderFields(); dirty();
    };
    $("geometry-select").onchange = () => {
      readIfPresent();
      model.selectGeometry($("geometry-select").value);
      renderFields();
      dirty();
    };
    $("representation-select").onchange = () => {
      readDraft();
      model.selectRepresentation($("representation-select").value);
      renderFields();
      dirty();
    };
    $("profile-select").onchange = action(async () => {
      const id = $("profile-select").value;
      const prevDirty = editGeneration, prevState = $('save-state').textContent;
      changeProfileContext();
      const context = profileContext;
      const chosen = profiles.find((p) => p.id === id);
      if (!id || !chosen?.available) {
        profile = chosen || null;
        $("profile-name").value = chosen?.name || "";
        if (id) message(chosen?.unavailable_reason || "Profile unavailable", true);
        updateAvailability();
        return;
      }
      // Do not change the write target until the entire draft can be bound.
      loadingProfile = true;
      updateAvailability();
      try {
        const request = chosen.request;
        const accepted = await model.selectModule(request.module_id, async moduleId => {
          const data = await api(`/modules/${encodeURIComponent(moduleId)}/geometries`);
          if (!acceptsDraft(data.geometries, request))
            throw Error("Profile provider unavailable");
          return data;
        });
        if (!accepted || context !== profileContext) return;
        moduleEdits.delete(request.module_id);
        model.selectGeometry(request.geometry_id);
        const upgrade = request.quality !== 'final' || request.resolution < 96;
        model.draft = {...clone(request), quality: 'final', resolution: upgrade ? 128 : request.resolution};
        profile = chosen;
        $("profile-select").value = chosen.id;
        $("profile-name").value = chosen.name;
        editGeneration = upgrade ? 1 : 0;
        $('save-state').textContent = upgrade ? 'Unsaved' : 'Saved';
        renderFields();
        renderModules();
        message(upgrade ? "Loaded as high-resolution STL draft. Save to update profile." : "");
      } catch (error) {
        if (context !== profileContext) return;
        $("profile-select").value = profile?.id || "";
        editGeneration += prevDirty;
        $('save-state').textContent = editGeneration ? 'Unsaved' : prevState;
        throw error;
      } finally {
        if (context === profileContext) {
          loadingProfile = false;
          updateAvailability();
        }
      }
    });
    $("new-profile").onclick = () => {
      changeProfileContext();
      profileToken++;
      profile = null;
      $("profile-select").value = "";
      $("profile-name").value = "";
      $("save-state").textContent = "";
      updateAvailability();
    };
    $("save-profile").onclick = action(async () => {
      if (loadingProfile || profile?.available === false) return;
      const context = profileContext,
        generation = editGeneration;
      const request = readDraft();
      const module = modules.find((m) => m.id === model.moduleId);
      if (!module?.actions?.includes("generate")) throw Error("Module requires Generate");
      request.quality = "final";
      request.resolution = numberValue("final-resolution");
      const body = { name: $("profile-name").value, request };
      const saved = await api(
        profile ? `/profiles/${profile.id}` : "/profiles",
        profile ? "PUT" : "POST",
        profile ? { ...body, revision: profile.revision } : body,
      );
      if (context !== profileContext) return;
      profile = saved;
      await refreshProfiles();
      if (context !== profileContext) return;
      if (generation === editGeneration) editGeneration = 0;
      $("save-state").textContent = editGeneration ? "Unsaved" : "Saved";
      updateAvailability();
      if (!editGeneration) message("");
    });
    $("delete-profile").onclick = action(async () => {
      if (!profile || loadingProfile) return;
      if (!confirm(`Delete profile “${profile.name}”?`)) return;
      const target = profile, context = profileContext;
      await api(`/profiles/${target.id}`, "DELETE", {
        revision: target.revision,
        confirmed: true,
      });
      if (context === profileContext && profile?.id === target.id) {
        changeProfileContext();
        profile = null;
        $("profile-name").value = "";
        message("Profile deleted");
      }
      await refreshProfiles();
      updateAvailability();
    });
    function numberValue(id) {
      const raw = $(id).value;
      return raw.trim() === "" ? null : Number(raw);
    }
    async function submit() {
      const module = modules.find((m) => m.id === model.moduleId);
      if (!module?.state.enabled || !module.actions?.includes("generate"))
        throw Error("Module does not support this action");
      const request = readDraft();
      request.quality = "final";
      request.resolution = numberValue("final-resolution");
      const viewRevision = assetToken, context = profileContext;
      const job = await selectSubmittedJob(api("/jobs", "POST", {
        request,
        idempotency_key: crypto.randomUUID(),
      }), () => viewRevision === assetToken && context === profileContext,
      id => { desiredJob = id; });
      generation.accept(job);
      jobOffset = 0;
      renderGeneration();
      message("");
      clearTimeout(timer);
      timer = setTimeout(tick, 1500);
      try { await pollJobs(); }
      catch (error) { generation.disconnected(); renderGeneration(); message(error.message, true); }
    }
      $("generate-design").onclick = action(async () => {
        if (generation.view()?.busy || loadingProfile || profile?.available === false || profile?.review_pending) return;
        if (lastStl) clearResult();
        $('result-stale').hidden = true;
        generation.begin(model.draft);
        renderGeneration();
        try {
          await submit();
        } catch (error) {
          generation.fail(error.message);
          message(error.message, true);
        } finally {
          renderGeneration();
        }
      });
    const attribution = (job) =>
      `${job.request.geometry_id} · ${job.request.representation} · ${job.request.quality} ${job.request.resolution}${samplingLabel(job)} · ${job.id.slice(0, 8)}`;
    function renderJobs() {
      const root = $("design-jobs");
      const focused = document.activeElement?.dataset.jobAction;
      root.replaceChildren();
      if (!model.jobs.length) {
        const empty = document.createElement("p");
        empty.className = "hint";
        empty.textContent = "No jobs";
        root.append(empty);
      }
      for (const job of model.jobs) {
        const row = document.createElement("article");
        row.className = "design-job";
        row.dataset.jobId = job.id;
        const text = document.createElement("span");
        text.textContent = attribution(job);
        const state = document.createElement("span");
        state.className = "serial-status";
        state.textContent = job.state;
        row.append(text, state);
        if (job.state === "queued" || job.state === "running") {
          const cancel = button("Cancel", async () => {
            await api(`/jobs/${job.id}/cancel`, "POST");
            await pollJobs();
          });
          cancel.dataset.jobAction = `cancel-${job.id}`;
          row.append(cancel);
        }
        if (job.state === "succeeded") {
          const show = button(
            job.request.quality === "preview" ? "View legacy preview" : "View STL",
            () => {
              desiredJob = job.id;
              return showJob(job);
            },
          );
          show.dataset.jobAction = `view-${job.id}`;
          const link = document.createElement("a");
          link.className = "btn mini";
          link.textContent = "Download STL";
          link.href = job.artifact_urls.stl;
          link.dataset.jobAction = `download-${job.id}`;
          row.append(show, link);
        }
        if (job.error) {
          const error = document.createElement("small");
          error.textContent = job.error.message;
          error.className = "design-job-error";
          row.append(error);
        }
        root.append(row);
      }
      if (focused)
        Array.from(root.querySelectorAll("[data-job-action]"))
          .find((e) => e.dataset.jobAction === focused)
          ?.focus({ preventScroll: true });
    }
    $('jobs-newer').onclick = action(async () => {
      jobOffset = Math.max(0, jobOffset - 20);
      await pollJobs();
    });
    $('jobs-older').onclick = action(async () => {
      jobOffset += 20;
      await pollJobs();
    });
    let lastPage = '';
    async function pollJobs() {
      const token = model.beginJobs();
      const { jobs, total = jobs.length } = await api(`/jobs?limit=20&offset=${jobOffset}`);
      const tracked = generation.view();
      const watched = tracked?.busy && tracked.id && !jobs.some(j => j.id === tracked.id)
        ? await api('/jobs/' + tracked.id) : null;
      if (!model.acceptJobs(jobs, token)) return;
      $('jobs-range').textContent = total ? `${jobOffset + 1}–${jobOffset + jobs.length} of ${total}` : '0 jobs';
      $('jobs-newer').disabled = jobOffset === 0;
      $('jobs-older').disabled = jobOffset + jobs.length >= total;
      const signature = JSON.stringify(model.jobs);
      if (signature !== lastPage) { renderJobs(); lastPage = signature; }
      const progressJob = tracked?.id ? watched || jobs.find(j => j.id === tracked.id)
        : !tracked ? jobs.find(j => ['queued', 'running'].includes(j.state)) : null;
      if (progressJob) {
        generation.accept(progressJob);
        if (!tracked && !model.moduleId) desiredJob = progressJob.id;
      }
      renderGeneration();
      if (progressJob?.state === 'succeeded' && !desiredJob && !lastStl && tracked?.busy) {
        $('result-stale').textContent = 'Previous inputs finished · view STL in Jobs';
        $('result-stale').hidden = false;
      }
      const selected = watched?.id === desiredJob ? watched : jobs.find((j) => j.id === desiredJob);
      if (selected?.state === "succeeded" && !tracked?.loading) await showJob(selected);
    }
    function savedCamera(key) {
      try {
        const saved = JSON.parse(localStorage.getItem(key));
        return saved && ['position','focalPoint','viewUp'].every(k =>
          Array.isArray(saved[k]) && saved[k].length === 3 && saved[k].every(Number.isFinite))
          && Number.isFinite(saved.parallelScale) && saved.parallelScale > 0 ? saved : null;
      } catch {
        return null;
      }
    }
    let viewerColor;
    try { viewerColor = normalizeColor(localStorage.getItem("ax4lab.design.color")); }
    catch { viewerColor = normalizeColor(null); }
    $("stl-color").value = viewerColor;
    $("stl-color").oninput = () => {
      viewerColor = normalizeColor($("stl-color").value);
      try { localStorage.setItem("ax4lab.design.color", viewerColor); } catch {}
      for (const view of viewers.values()) {
        view.actor.getProperty().setColor(...colorRGB(viewerColor));
        view.win.getRenderWindow().render();
      }
    };
    function makeViewer(id) {
      const win = vtk.Rendering.Misc.vtkGenericRenderWindow.newInstance({
        background: [0.97, 0.98, 1],
      });
      win.setContainer($(id));
      const renderer = win.getRenderer(),
        mapper = vtk.Rendering.Core.vtkMapper.newInstance(),
        actor = vtk.Rendering.Core.vtkActor.newInstance();
      // Binary STL facet attributes must not override the user's solid color.
      mapper.setScalarVisibility(false);
      actor.setMapper(mapper);
      actor.getProperty().setColor(...colorRGB(viewerColor));
      renderer.addActor(actor);
      const camera = renderer.getActiveCamera();
      const cameraKey = id === 'design-viewer' ? 'ax4lab.design.camera' : `ax4lab.design.camera.${id}`;
      const saved = savedCamera(cameraKey);
      if (saved) {
        const {position, focalPoint, viewUp, parallelScale} = saved;
        camera.set({position, focalPoint, viewUp, parallelScale});
      }
      else {
        camera.setPosition(1, -1, 1);
        camera.setViewUp(0, 0, 1);
      }
      const save = () => {
        try {
          localStorage.setItem(
            cameraKey,
            JSON.stringify({
              geometryKey: motion.context(),
              position: camera.getPosition(),
              focalPoint: camera.getFocalPoint(),
              viewUp: camera.getViewUp(),
              parallelScale: camera.getParallelScale(),
            }),
          );
        } catch {}
      };
      win.getInteractor().onEndAnimation(save);
      window.addEventListener("pagehide", save);
      const element=$(id);
      const motion=createIntroMotion({
        savedContext:saved?.geometryKey,
        fit:()=>{win.resize(); renderer.resetCamera();},
      });
      const resize=new ResizeObserver(()=>win.resize());
      resize.observe(element);
      window.addEventListener('pagehide',()=>{
        resize.disconnect();
      });
      return { win, renderer, mapper, actor, camera, save, motion, poly: null };
    }
    function clearPreview(id, text) {
      const view = viewers.get(id);
      if (view) {
        view.actor.setVisibility(false);
        view.win.getRenderWindow().render();
      }
      $(id + '-empty').hidden = false;
      $(id + '-empty').textContent = text;
      delete $(id).dataset.requestHash;
    }
    function clearLayout(text) {
      clearPreview('unit-viewer',text); clearPreview('tire-viewer',text);
      $('unit-preview-label').textContent = '';
      $('tire-preview-label').textContent = '';
    }
    function displayPoly(poly, request, id = 'design-viewer') {
      if (!viewers.has(id)) viewers.set(id, makeViewer(id));
      const view = viewers.get(id), previous = view.poly;
      // A fresh mapper clears VTK's cached facet-normal shader when switching
      // between STL triangles and line-only placement data. Keep the camera.
      const oldMapper = view.mapper;
      view.mapper = vtk.Rendering.Core.vtkMapper.newInstance();
      view.mapper.setScalarVisibility(false);
      view.mapper.setInputData(poly);
      view.actor.setMapper(view.mapper);
      oldMapper.delete();
      view.poly = poly;
      if (previous && previous !== poly) previous.delete();
      view.actor.setVisibility(true);
      view.motion.show(JSON.stringify([request.module_id,request.geometry_id,request.representation,request.specimen_size_mm]));
      view.renderer.resetCameraClippingRange();
      view.win.resize(); view.win.getRenderWindow().render();
      $(id === 'design-viewer' ? 'viewer-empty' : id+'-empty').hidden = true;
      return view;
    }
    function displayPreview(mesh, request, id) {
      const poly = vtk.Common.DataModel.vtkPolyData.newInstance();
      poly.getPoints().setData(new Float32Array(mesh.points),3);
      if (mesh.lines?.length) poly.getLines().setData(new Uint32Array(mesh.lines));
      if (mesh.polys?.length) poly.getPolys().setData(new Uint32Array(mesh.polys));
      displayPoly(poly, request, id);
    }
    function showLayout(response) {
      displayPreview(response.layout_mesh, response.request, 'tire-viewer');
      $('tire-preview-label').textContent = placementPreviewLabel(response.layout_mesh);
      $('tire-viewer').dataset.requestHash = response.request_sha256;
      if (response.unit_cell_mesh?.points?.length) {
        displayPreview(response.unit_cell_mesh, response.request, 'unit-viewer');
        $('unit-viewer').dataset.requestHash = response.request_sha256;
        $('unit-preview-label').textContent = response.unit_cell_mesh.label || 'Reference unit cell · not an STL';
      } else {
        clearPreview('unit-viewer', response.unit_cell_error || 'Unit-cell preview unavailable');
      }
    }
    const loadArtifact = createArtifactLoader(async (url) => {
      const response = await fetch(url);
      if (!response.ok) {
        let error;
        try {
          error = await response.json();
        } catch {}
        throw Error(error ? errorMessage(error) : "Artifact unavailable");
      }
      return response.arrayBuffer();
    });
    async function showJob(job) {
      if (loadedJob === job.id) return;
      generation.loading(job.id);
      renderGeneration();
      try {
        await displayJob(job);
        generation.loaded(job.id);
      } catch (error) {
        generation.loaded(job.id, error.message);
        throw error;
      } finally { renderGeneration(); }
    }
    async function displayJob(summary) {
      const token = ++assetToken;
      const job = summary.receipt ? summary : await api('/jobs/' + summary.id);
      if (token !== assetToken || desiredJob !== job.id) return;
      const data = await loadArtifact(job.artifact_urls.stl);
      if (token !== assetToken || desiredJob !== job.id) return;
      const reader = vtk.IO.Geometry.vtkSTLReader.newInstance();
      reader.parseAsArrayBuffer(data);
      const poly = reader.getOutputData();
      if (!poly?.getNumberOfPoints()) throw Error("Empty STL");
      resetWall();
      viewer = displayPoly(poly, job.request);
      lastStl = job;
      $('result-stale').textContent = 'Viewing a saved STL · differs from current inputs';
      $('result-stale').hidden = !model.draft || sameDesign(job.request,{...readDraft(),quality:'final'});
      $('design-viewer').dataset.view = 'stl';
      delete $('design-viewer').dataset.requestHash;
      viewer.save();
      reader.delete();
      loadedJob = job.id;
      $("result-title").textContent = attribution(job);
      $("design-viewer").dataset.jobId = job.id;
      $("result-download").href = job.artifact_urls.stl;
      $("result-download").hidden = false;
      const original = job.receipt.provider_metadata?.boundary_cleanup?.removed_components
        ? job.artifact_urls.original_stl : null;
      $('result-original').href = original || '';
      $('result-original').hidden = !original;
      const section = job.artifact_urls.section_svg;
      $('section-result').hidden = !section;
      $('section-download').hidden = !section;
      $('section-image').src = section || '';
      $('section-download').href = section || '';
      $("viewer-empty").hidden = true;
      $('result-checks').replaceChildren(...receiptMetrics(job.receipt).map(([name, value]) => {
        const row = document.createElement('div');
        const term = document.createElement('dt'), detail = document.createElement('dd');
        term.textContent = name;
        detail.textContent = value;
        row.append(term,detail);
        return row;
      }));
      $('print-check-controls').hidden = false;
      $('print-check-status').textContent = 'Not checked';
      await refreshPrintCheck();
    }
    function resetWall() {
      wallToken++;
      $('wall-status').textContent = '';
      $('wall-status').dataset.state = '';
      $('check-wall').disabled = false;
      if (!wallMarkers) return;
      const {actor, mapper, poly} = wallMarkers;
      viewer.renderer.removeActor(actor);
      actor.delete(); mapper.delete(); poly.delete();
      wallMarkers = null;
      viewer.win.getRenderWindow().render();
    }
    function markThinSamples(samples) {
      const poly = vtk.Common.DataModel.vtkPolyData.newInstance();
      poly.getPoints().setData(new Float32Array(samples.flatMap(x => x.slice(0,3))),3);
      poly.getVerts().setData(new Uint32Array(samples.flatMap((_,i) => [1,i])));
      const mapper = vtk.Rendering.Core.vtkMapper.newInstance();
      mapper.setScalarVisibility(false); mapper.setInputData(poly);
      const actor = vtk.Rendering.Core.vtkActor.newInstance();
      actor.setMapper(mapper);
      actor.getProperty().setColor(1,.06,.12);
      actor.getProperty().setPointSize(8);
      actor.getProperty().setLighting(false);
      wallMarkers = {actor, mapper, poly};
      viewer.renderer.addActor(actor);
      viewer.win.getRenderWindow().render();
    }
    $('wall-limit').oninput = resetWall;
    $('check-wall').onclick = async () => {
      if (!lastStl || !$('wall-limit').reportValidity()) return;
      resetWall();
      const token = wallToken, job = lastStl, el = $('wall-status');
      $('check-wall').disabled = true;
      el.textContent = 'Sampling STL…';
      try {
        const result = await api('/jobs/' + job.id + '/thickness', 'POST',
          {minimum_mm:Number($('wall-limit').value)});
        if (token !== wallToken || job !== lastStl) return;
        if (result.stl_sha256 !== job.receipt.artifacts.stl.sha256) throw Error('STL mismatch');
        el.dataset.state = result.status;
        el.textContent = wallLabel(result);
        if (result.thin_samples?.length) markThinSamples(result.thin_samples);
      } catch (error) {
        if (token === wallToken) el.textContent = error.message;
      } finally {
        if (token === wallToken) $('check-wall').disabled = false;
      }
    };
    async function refreshPrintCheck() {
      const token = ++printToken, jobId = loadedJob, profileId = $('printer-profile').value;
      const checks = lastStl?.receipt?.checks;
      if (checks?.inspection === 'over_limit') {
        $('check-print').disabled = true;
        $('print-check-status').textContent = 'Above print check limit (' + checks.inspection_limit.toLocaleString('en-US') + ' triangles). STL available.';
        return;
      }
      $('print-check-status').textContent = 'Not checked';
      $('check-print').disabled = !jobId || !profileId;
      if (!jobId || !profileId) return;
      try {
        const {checks} = await api(`/jobs/${jobId}/print-checks`);
        if (token !== printToken) return;
        const record = selectedPrintCheck(checks,profileId,lastStl?.receipt.artifacts.stl.sha256);
        $('print-check-status').textContent = printCheckLabel(record);
      } catch (error) {
        if (token === printToken) $('print-check-status').textContent = 'Check history unavailable';
      }
    }
    $('printer-profile').onchange = action(refreshPrintCheck);
    $('check-print').onclick = action(async () => {
      const jobId = loadedJob, profileId = $('printer-profile').value;
      if (!jobId || !profileId) throw Error('Select a printer profile');
      const token = ++printToken;
      $('check-print').disabled = true;
      $('print-check-status').textContent = 'Checking local slice…';
      try {
        const result = await api(`/jobs/${jobId}/print-checks`, 'POST', {
          profile_id:profileId, idempotency_key:crypto.randomUUID()});
        if (token === printToken && result.identity?.profile_id === profileId &&
            result.identity.geometry_sha256 === lastStl?.receipt.artifacts.stl.sha256)
          $('print-check-status').textContent = printCheckLabel(result);
      } catch (error) {
        if (token === printToken) $('print-check-status').textContent = error.message;
      } finally { if (token === printToken) $('check-print').disabled = false; }
    });
    function fitView(id) {
      const view = viewers.get(id);
      if (view) {
        view.camera.setPosition(1, -1, 1);
        view.camera.setFocalPoint(0, 0, 0);
        view.camera.setViewUp(0, 0, 1);
        view.renderer.resetCamera();
        view.win.getRenderWindow().render();
        view.save();
      }
    }
    function cameraKey(event, id) {
      const view = viewers.get(id);
      if (!view) return;
      const c = view.camera;
      if (event.key === "ArrowLeft" || event.key === "ArrowRight")
        c.azimuth(event.key === "ArrowLeft" ? -15 : 15);
      else if (event.key === "ArrowUp" || event.key === "ArrowDown")
        c.elevation(event.key === "ArrowUp" ? 15 : -15);
      else if (event.key === "+" || event.key === "=") c.dolly(1.15);
      else if (event.key === "-") c.dolly(1 / 1.15);
      else if (event.key.toLowerCase() === "r") {
        fitView(id);
        return;
      } else return;
      event.preventDefault();
      c.orthogonalizeViewUp();
      view.renderer.resetCameraClippingRange();
      view.win.getRenderWindow().render();
      view.save();
    }
    let expanded = null;
    function expandView(id, title, trigger) {
      const dialog = $('viewer-dialog'), wrapper = $(id).parentElement;
      if (expanded) dialog.close();
      expanded = {id, wrapper, parent:wrapper.parentElement, next:wrapper.nextSibling, trigger};
      $('expanded-viewer-title').textContent = title;
      $('expanded-viewer-content').append(wrapper);
      dialog.showModal();
      viewers.get(id)?.win.resize();
    }
    $('viewer-dialog').addEventListener('close', () => {
      if (!expanded) return;
      const {id, wrapper, parent, next, trigger} = expanded;
      parent.insertBefore(wrapper,next);
      expanded = null;
      viewers.get(id)?.win.resize();
      trigger.focus({preventScroll:true});
    });
    $('close-expanded-viewer').onclick = () => $('viewer-dialog').close();
    $('expanded-fit').onclick = () => {if (expanded) fitView(expanded.id);};
    for (const [id, fit, expand, title] of [
      ['unit-viewer','reset-unit-camera','expand-unit-viewer','Unit cell'],
      ['tire-viewer','reset-tire-camera','expand-tire-viewer','Tire layout'],
      ['design-viewer','reset-camera','expand-final-viewer','Final result'],
    ]) {
      $(fit).onclick = () => fitView(id);
      $(expand).onclick = () => expandView(id,title,$(expand));
      $(id).onkeydown = event => cameraKey(event,id);
    }
    action(async () => {
      const data = await api("/modules");
      modules = data.modules;
      renderModules();
      await refreshProfiles();
      const review = pinnedReview(new URLSearchParams(window.location.search), profiles);
      if (review) {
        $("profile-select").value = review.id;
        await $("profile-select").onchange();
      }
      await pollJobs();
      const printers = await api('/printer-profiles');
      options($('printer-profile'), printers.profiles.map(p=>[p.id,p.label]), printers.profiles[0]?.id);
      await refreshPrintCheck();
      if (data.errors.length)
        message(data.errors.map((e) => e.message).join("; "), true);
    })();
    let timer;
    async function tick() {
      try {
        if (!document.hidden) await pollJobs();
      } catch (error) {
        generation.disconnected();
        renderGeneration();
        message(error.message, true);
      }
      clearTimeout(timer);
      timer = setTimeout(tick, generation.view()?.busy || model.jobs.some(j=>['running','queued'].includes(j.state)) ? 1500 : 15000);
    }
    timer = setTimeout(tick, 1500);
    let progressTimer;
    function refreshElapsed() {
      if (!document.hidden && generation.view()?.busy) renderGeneration();
      progressTimer = setTimeout(refreshElapsed, 1000);
    }
    progressTimer = setTimeout(refreshElapsed, 1000);
    window.addEventListener("pagehide", () => {
      resetPlan();
      clearTimeout(timer); clearTimeout(progressTimer); clearTimeout(layoutTimer); layoutValidator.invalidate();
    });
  }
  return {
    createGenerationTracker,
    createIntroMotion,
    layoutLabel, placementPreviewLabel, createLayoutValidator, selectSubmittedJob,
    samplingLabel, meshPlanLabel,
    printCheckLabel, selectedPrintCheck, receiptMetrics, wallLabel,
    designTypes, geometriesForType, derivedSize,
    parameterGroups,
    parameterSections,
    parameterColumns, sameDesign,
    normalizeColor,
    colorRGB,
    parameters,
    orientationAxes,
    errorMessage,
    createModel,
    createArtifactLoader,
    pinnedReview,
    boot,
  };
});
