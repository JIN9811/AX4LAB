/* BO-owned report and dashboard composition; numerical rendering stays shared. */
(function installBOLiveReport(global) {
  "use strict";

  const escape = value => String(value ?? "").replace(/[&<>"']/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[char]));

  function createPlotHistory() {
    let runId = "";
    let entries = {posterior: [], lhs: []};
    let selected = {posterior: null, lhs: null}; // new steps resume latest
    function reset(run) {
      if (run === runId) return;
      runId = run;
      entries = {posterior: [], lhs: []};
      selected = {posterior: null, lhs: null};
    }
    function accept(artifacts) {
      const previousLatest = {posterior: entries.posterior.at(-1)?.key, lhs: entries.lhs.at(-1)?.key};
      for (const item of artifacts || []) {
        if (item.run_id !== runId || !item.url) continue;
        const name = String(item.name || item.path?.split('/').pop() || '');
        const posterior = name.match(/_bo_step_(\d+)_posterior(?:_(2d|3d))?\.png$/);
        const lhs = name.match(/_lhs_design_step_(\d+)\.png$/);
        if (!posterior && !lhs) continue;
        const kind = posterior ? 'posterior' : 'lhs';
        const key = posterior ? name.replace(/_(2d|3d)\.png$/, '.png') : name;
        const artifactKey = posterior?.[2] ? `surface_${posterior[2]}_url` : 'png_url';
        const entry = {...item, key, step: Number((posterior || lhs)[1]), artifacts: {[artifactKey]: item.url}};
        const index = entries[kind].findIndex(row => row.key === key);
        if (index < 0) entries[kind].push(entry);
        else if (item.execution_id || !entries[kind][index].execution_id) {
          const previous = entries[kind][index];
          const sameAttempt = !previous.execution_id || !item.execution_id || previous.execution_id === item.execution_id;
          entries[kind][index] = {...entry, artifacts: {...(sameAttempt ? previous.artifacts : {}), ...entry.artifacts}};
        }
      }
      for (const kind of ['posterior', 'lhs']) {
        entries[kind].sort((a, b) => a.step - b.step || a.key.localeCompare(b.key));
        if (entries[kind].at(-1)?.key !== previousLatest[kind]) selected[kind] = null;
      }
    }
    function status(kind) {
      const rows = entries[kind] || [];
      const index = selected[kind] === null ? rows.length - 1 : rows.findIndex(row => row.key === selected[kind]);
      return {index, total: rows.length, latest: selected[kind] === null};
    }
    function current(kind) { return entries[kind]?.[status(kind).index] || null; }
    function move(kind, direction) {
      if (!entries[kind] || ![-1, 1].includes(direction)) return false;
      const {index, total} = status(kind);
      const next = index + direction;
      if (next < 0 || next >= total) return false;
      selected[kind] = next === total - 1 ? null : entries[kind][next].key;
      return true;
    }
    return {reset, accept, current, status, move};
  }

  function createFrontend(host) {
    const history = createPlotHistory();
    let historyRun = "";
    let historyRequest = null;
    let historyFetchedAt = 0;
    let disposed = false;
    let equationCache = null;
    function refreshHistory(run) {
      if (run !== historyRun) {
        historyRun = run;
        history.reset(run);
        historyRequest = null;
        historyFetchedAt = 0;
        equationCache = null;
      }
      if (!run || !global.fetch || historyRequest || Date.now() - historyFetchedAt < 15000) return;
      const request = global.fetch(`/api/runs/${encodeURIComponent(run)}/artifacts`, {cache: "no-store"});
      historyRequest = request;
      request.then(response => response.ok ? response.json() : null).then(payload => {
        if (disposed || historyRun !== run || historyRequest !== request) return;
        if (payload?.run_id === run) history.accept(payload.artifacts);
        historyFetchedAt = Date.now();
        historyRequest = null;
        host.refreshBoReport?.();
      }).catch(() => {
        if (historyRequest === request) { historyRequest = null; historyFetchedAt = Date.now(); }
      });
    }
    function historyAction(kind) {
      const {index, total} = history.status(kind);
      const current = history.current(kind);
      const label = kind === 'posterior' ? 'Live Posterior' : 'LHS';
      return `<div class="bo-history-nav" aria-label="${label} history">
        <span aria-live="polite">${current ? `Step ${current.step} · ${index + 1}/${total}` : 'No steps'}</span>
        <button type="button" data-bo-history="${kind}" data-direction="-1" aria-label="Previous ${label} step" ${index <= 0 ? 'disabled' : ''}>&lt;</button>
        <button type="button" data-bo-history="${kind}" data-direction="1" aria-label="Next ${label} step" ${index >= total - 1 ? 'disabled' : ''}>&gt;</button>
      </div>`;
    }
    function historyBody(kind, fallback, latestStep, latestUrl) {
      const item = history.current(kind);
      // Archived steps retain both approved views even when compact live state
      // has no GP payload. Never route them through the legacy 1D PNG.
      if (kind === 'posterior' && item && !(history.status(kind).latest && Number(latestStep) > item.step)) {
        const surface = {run_id: historyRun, step: item.step, artifacts: item.artifacts};
        if (global.BOPosteriorSurface?.valid(surface)) return global.BOPosteriorSurface.render(surface);
      }
      // A new live step can arrive before its PNG is indexed. Keep it visible.
      if (!item || (history.status(kind).latest && (Number(latestStep) > item.step
          || (Number(latestStep) === item.step && latestUrl)))) return fallback;
      const prefix = kind === 'lhs' ? 'lhs' : 'bo';
      return `<figure class="${prefix}-viz-matplotlib-figure"><img class="${prefix}-viz-matplotlib-image" src="${escape(item.artifacts?.png_url || item.url)}" alt="${kind === 'lhs' ? 'LHS' : 'BO posterior and acquisition'} step ${item.step}"></figure>`;
    }
    const {
      latestReportBoResult,
      latestAnalysisPayload,
      latestKnowledgeReport,
      latestKnowledgeEvolutionProposal,
      latestReportPayload,
      resolveLiveBoVisualization,
      boOptimizationPhase,
      boInitialDesignStatus,
      boVisualization,
      renderBoInitialDesignBoard,
      renderBoGateState,
      renderBoRankingBoard,
      renderBoParameterChips,
      compactBoParams,
      renderRuntimeValue,
      runtimeRows,
      renderReportList,
      renderDashboardRows,
      renderDashboardCard,
      dashboardList,
    } = host;

    function catalogCurve(result, observed, point) {
      const search = result.catalog_search;
      const [low, high] = search?.bounds || [];
      const valid = x => Number.isFinite(x) && x >= low && x <= high;
      if (!Number.isFinite(low) || !Number.isFinite(high) || high <= low || !observed.length
        || !observed.every(row => valid(row.value) && Number.isFinite(row.score))) return "";
      const fit = result.projection;
      const showFit = Boolean(point && fit && fit.parameter === search.parameter &&
        Array.isArray(fit.x) && fit.x.length > 1 && fit.x.length <= 128 &&
        fit.x.every((v,i) => valid(v) && (!i || v > fit.x[i-1])) &&
        [fit.mean, fit.lower_95, fit.upper_95].every(a =>
          Array.isArray(a) && a.length === fit.x.length && a.every(Number.isFinite)) &&
        fit.mean.every((v,i) => fit.lower_95[i] <= v && v <= fit.upper_95[i]));
      const scores = observed.map(row => row.score);
      if (showFit) scores.push(...fit.lower_95, ...fit.upper_95);
      const min = Math.min(...scores), max = Math.max(...scores);
      const pad = min === max ? (Math.abs(max) || 1) * .05 : (max-min) * .08;
      const y0 = min - pad, y1 = max + pad;
      if (!Number.isFinite(y1 - y0) || y1 <= y0) return "";
      const x = value => (74 + 418 * (value-low)/(high-low)).toFixed(2);
      const y = score => (184 - 148 * (score-y0)/(y1-y0)).toFixed(2);
      const number = v => Number(v.toPrecision(5));
      const ticks = [y0, (y0+y1)/2, y1].map(score => `
        <path d="M74 ${y(score)}H492" stroke="currentColor" opacity=".18"/>
        <text x="66" y="${y(score)}" text-anchor="end" dy=".35em">${number(score)}</text>`).join("");
      let curve = "";
      if (showFit) {
        const coords = values => values.map((v,i) => x(fit.x[i])+","+y(v));
        curve = `<g data-catalog-fit><polygon fill="#4d8fe8" opacity=".17" points="${coords(fit.upper_95).concat(coords(fit.lower_95).reverse()).join(" ")}"/>
          <polyline fill="none" stroke="#518fe0" stroke-width="2" points="${coords(fit.mean).join(" ")}"/></g>`;
      }
      const marks = observed.map(item => `<circle data-catalog-point cx="${x(item.value)}" cy="${y(item.score)}" r="4.6"
        stroke="currentColor" stroke-width=".8" fill="#139682"><title>#${escape(item.ordinal)} · ${number(item.value)} ${escape(search.unit)} · ${number(item.score)} ${escape(item.unit)}</title></circle>`).join("");
      const marker = point && valid(point.value) ? `<g data-catalog-candidate stroke="#ce842e" stroke-width="2">
        <path d="M${x(point.value)} 33V184" stroke-dasharray="5 4"/><path fill="#ce842e" d="M${x(point.value)} 35l-5 -7h10Z"/></g>` : "";
      const axis = escape(search.parameter.replace(/_mm$/, "").replaceAll("_"," "));
      return `<figure style="margin:8px 0 14px">
        <svg viewBox="0 0 520 222" style="display:block;width:100%;fill:currentColor;font:13px system-ui" role="img"
          aria-label="Observation scores by ${axis}. Details in the rows below.">
          <text x="74" y="17">${escape(observed[0].unit)}</text>${ticks}${curve}${marker}${marks}
          <text x="74" y="208">${number(low)}</text><text x="492" y="208" text-anchor="end">${number(high)}</text>
          <text x="283" y="208" text-anchor="middle">${axis}${search.unit ? " ("+escape(search.unit)+")" : ""}</text>
        </svg><figcaption><small>● Observations${showFit ? " · Model mean and 95% interval" : ""}${marker ? " · ▼ Next candidate" : ""}</small></figcaption></figure>`;
    }

    function costRows(recommendation) {
      const cost = recommendation?.cost_aware;
      if (!cost) return [];
      const rows = [["Selection", cost.applied ? "Cost-aware BO" : "Performance only · no cost adjustment"]];
      const estimates = cost.estimates || {};
      const number = value => Number(value.toPrecision(4));
      if (Number.isFinite(estimates.print_s)) rows.push(["Estimated print time", number(estimates.print_s) + " s"]);
      if (Number.isFinite(estimates.material_g)) rows.push(["Estimated material", number(estimates.material_g) + " g"]);
      if (Number.isFinite(estimates.failure_probability)) {
        rows.push(["Estimated failure risk", number(100 * estimates.failure_probability) + "%"]);
      }
      return rows;
    }

    function measuredOutcome(result) {
      const phase = result.optimization_phase;
      const title = {
        awaiting_observations: "Awaiting measurements",
        scheduled_design: "Scheduled designs",
        final_report: "Final assessment",
        propose_design: result.catalog_search ? "Next catalog design" : null,
      }[phase];
      if (!title || result.ok !== true) return null;
      const decision = result.decision || {};
      const evidence = result.observation_integrity || {};
      const pending = Array.isArray(decision.pending_specimens) ? decision.pending_specimens : [];
      const best = result.best_observation || {};
      let chart = "";
      const rows = [["Observations", evidence.accepted_count ?? result.prior_summary?.measured_count ?? "—"]];
      if (pending.length && phase !== "final_report") rows.push(["In progress", pending.join(" · ")]);
      if (decision.assessment === "measurement_only") rows.push(["Training", "Excluded from training"]);
      if (decision.assessment === "catalog_measurements") {
        const observed = result.observations || decision.observations || [];
        const source = item => item?.synthetic === true || item?.fidelity === "synthetic" ? "synthetic"
          : item?.fidelity === "virtual" ? "virtual"
          : item?.fidelity === "simulation" ? "simulated"
          : item?.fidelity === "cae_mid" ? "CAE"
          : ["measured", "utm_high"].includes(item?.fidelity) ? "measured" : "";
        const kinds = new Set(observed.map(source));
        if (kinds.size === 1 && source(observed[0])) {
          rows[0][0] = {
            synthetic: "Synthetic results", virtual: "Virtual results", simulated: "Simulated results",
            CAE: "CAE results", measured: "Measured observations",
          }[source(observed[0])];
        }
        const search = result.catalog_search;
        const display = v => [Number(v.toPrecision(6)), search.unit].filter(Boolean).join(" ");
        const label = item => `#${item.ordinal} · ${item.geometry_type}` +
          (search && Number.isFinite(item.value) ? " · " + display(item.value) : "");
        if (search && typeof search.parameter === "string") {
          const point = phase === "propose_design" ? result.next_design_request : null;
          chart = catalogCurve(result, observed, point);
          rows.push(["Variable", search.parameter.replace(/_mm$/, "").replaceAll("_"," ")], ["Initial LHS", search.initial_design_size]);
          if (Number.isFinite(point?.value)) rows.push(["Candidate #" + point.index, display(point.value)]);
          if (point) rows.push(...costRows(result.recommendation));
        }
        if (best.ordinal != null) rows.push([`Best ${source(best) || "observed"}`, label(best)]);
        for (const item of observed) rows.push([label(item), `${item.score} ${item.unit}`]);
      } else if (best.score != null) {
        rows.push([best.metric_name || "Score", [best.score, best.unit].filter(v => v != null).join(" ")]);
      }
      if (decision.design_only) {
        const preview = decision.design_only;
        rows.push(["CAD preview", "Design only"], ["Seed", preview.seed ?? "—"]);
        if (preview.cell_size_mm != null) rows.push(["Cell", preview.cell_size_mm + " mm"]);
        if (preview.wall_thickness_mm != null) rows.push(["Wall", preview.wall_thickness_mm + " mm"]);
      }
      if (decision.reason) rows.push(["Decision", decision.reason]);
      return {title, rows, chart};
    }

    function renderReport(report) {
      const boResult = latestReportBoResult(report) || {};
      if (!boResult || typeof boResult !== "object" || !Object.keys(boResult).length) return "";
      const assessment = measuredOutcome(boResult);
      if (assessment) {
        return `<div class="runtime-section"><h5>${assessment.title}</h5>${assessment.chart}${runtimeRows(assessment.rows)}
          <h5>Artifacts</h5>${runtimeRows(Object.entries(boResult.artifacts || {}))}</div>`;
      }
      const reasoning = boResult.reasoning || {};
      const strategy = reasoning.strategy_recommendation || {};
      const recommendation = boResult.recommendation || {};
      const nextDesign = boResult.next_design_request || {};
      const prior = boResult.prior_summary || {};
      const hypotheses = Array.isArray(reasoning.hypotheses) ? reasoning.hypotheses.slice(0, 6) : [];
      const ranking = Array.isArray(boResult.candidate_ranking)
        ? boResult.candidate_ranking.slice(0, 8)
        : Array.isArray(boResult.candidate_pool) ? boResult.candidate_pool.slice(0, 8) : [];
      const artifacts = boResult.artifacts || {};
      const hypothesisItems = hypotheses.map((item) => `${item.id || "h"} · conf=${renderRuntimeValue(item.confidence)} · ${item.claim || ""}`);
      const rankingItems = ranking.map((item) => {
        const constraints = item.constraints || {};
        const llm = item.llm || {};
        return `${item.candidate_id || "candidate"} · combined=${renderRuntimeValue(item.combined_score)} · acq=${renderRuntimeValue((item.numeric || {}).acquisition_value)} · llm=${renderRuntimeValue(llm.preference_score)} · risk=${renderRuntimeValue(constraints.risk_score)} · valid=${renderRuntimeValue(constraints.valid)} · ${compactBoParams(item.parameters || {})}`;
      });
      const artifactRows = Object.entries(artifacts).map(([key, value]) => `${key} · ${renderRuntimeValue(value)}`);
      if (boOptimizationPhase(boResult) === "initial_design") {
        const initial = boInitialDesignStatus(boResult);
        return `
          <div class="live-agent-specific-report-detail live-agent-specific-bo-details">
            <h5>Initial Design / LHS</h5>
            ${runtimeRows([
              ["sampler", initial.sampler],
              ["progress", `${initial.completed}/${initial.target}`],
              ["next_point", `${initial.nextIndex}/${initial.target}`],
              ["backend", boResult.backend_active || "lhs"],
              ["selection_method", recommendation.selection_method || "latin_hypercube"],
              ["candidate_id", recommendation.candidate_id || "-"],
              ["parameters", recommendation.parameters || {}],
            ])}
            <h5>Phase Contract</h5>
            ${renderReportList([
              "Candidate ranking is disabled during the LHS initial design.",
              "LLM review does not alter the selected LHS point.",
              `GP posterior and the configured acquisition activate after ${initial.target} observed designs.`,
            ], "No initial-design contract recorded.", 6)}
            <h5>Artifacts</h5>
            ${renderReportList(artifactRows, "No BO artifact paths recorded.", 8)}
          </div>
        `;
      }
      return `
        <div class="live-agent-specific-report-detail live-agent-specific-bo-details">
          <h5>Evidence / Prior Intake</h5>
          ${runtimeRows([
            ["run_id", boResult.run_id || "-"],
            ["prior_count", prior.prior_count ?? "-"],
            ["Observations", prior.measured_count ?? "-"],
            ["failed_count", prior.failed_count ?? "-"],
            ["best_score", prior.best_score ?? "-"],
            ["knowledge_context", boResult.knowledge_context || {}],
          ])}
          <h5>Initial Design / Numerical Strategy</h5>
          ${runtimeRows([
            ["phase", boResult.optimization_phase || "-"],
            ["sampler", (boResult.initial_design || {}).sampler || "latin_hypercube"],
            ["strategy", boResult.strategy || "-"],
            ["acquisition", boResult.acquisition || strategy.acquisition || "-"],
            ["backend", boResult.backend_active || boResult.bo_backend || "-"],
            ["budget", boResult.budget ?? "-"],
          ])}
          <h5>Reasoning / Decision Audit</h5>
          ${runtimeRows([
            ["decision_status", (boResult.decision || {}).status || "-"],
            ["reasoning_schema", reasoning.schema_version || "-"],
            ["source", reasoning.source || "-"],
            ["strategy_recommendation", `${strategy.strategy || "-"} / ${strategy.acquisition || "-"}`],
            ["explore_exploit", `${renderRuntimeValue(strategy.exploration_weight)} / ${renderRuntimeValue(strategy.exploitation_weight)}`],
            ["operator_summary", reasoning.operator_summary || "-"],
          ])}
          ${renderReportList(hypothesisItems, "No BO hypotheses recorded.", 12)}
          <h5>Candidate Ranking</h5>
          ${renderReportList(rankingItems, "No candidate ranking recorded.", 16)}
          <h5>Recommendation / Handoff</h5>
          ${runtimeRows([
            ["candidate_id", recommendation.candidate_id || "-"],
            ["combined_score", recommendation.combined_score ?? "-"],
            ...costRows(recommendation),
            ["why_this_candidate", recommendation.why_this_candidate || recommendation.reason || "-"],
            ["why_not_best_exploitation_only", recommendation.why_not_best_exploitation_only || "-"],
            ["next_design_schema", nextDesign.schema || "-"],
            ["next_design_status", nextDesign.status || "-"],
            ["consumer_agent", nextDesign.consumer_agent || nextDesign.target_agent || "design_agent"],
            ["constraints", nextDesign.constraints || recommendation.parameters || {}],
          ])}
          <h5>Artifacts</h5>
          ${renderReportList(artifactRows, "No BO artifact paths recorded.", 8)}
        </div>
      `;
    }

    function renderDashboard(report, status, agentLabel, profile) {
      const boResult = latestReportBoResult(report) || {};
      refreshHistory(String(report.state?.run_id || boResult.run_id || ""));
      const renderer = boVisualization;
      const visualization = resolveLiveBoVisualization(report, boResult);
      const lhsVisualization = host.resolveLiveLhsVisualization?.(report)
        || report.state?.run_metadata?.lhs_visualization || boResult.lhs_visualization;
      for (const [kind, payload] of [['posterior', visualization], ['lhs', lhsVisualization]]) {
        if (!historyRun || payload?.run_id !== historyRun || !payload?.artifacts?.png_url) continue;
        const step = Number(payload.step);
        if (!Number.isFinite(step)) continue;
        const suffix = kind === 'posterior' ? `bo_step_${String(step).padStart(3, '0')}_posterior` : `lhs_design_step_${String(step).padStart(3, '0')}`;
        history.accept([{run_id: historyRun, name: `${historyRun}_${suffix}.png`, url: payload.artifacts.png_url}]);
      }
      const view = global.AX4LABLivePresentation;
      const layout = view?.current();
      const seriesOnly = layout?.coordinates?.length && !view.nativePlot(layout, visualization);
      const hasVisualization = !seriesOnly && Boolean(renderer && renderer.isValid(visualization));
      const objective = report.sections?.objective_display;
      const hasObjectiveReport = Object.prototype.hasOwnProperty.call(report.sections || {}, "objective_display");
      // Compact snapshots omit the run-bound objective. Do not alternate a
      // resolved equation with an empty/legacy one on each hydration cycle.
      const sameRunObjective = objective && (!objective.run_id || objective.run_id === historyRun);
      const equationPayload = sameRunObjective
        ? {schema: "bo_visualization.v1", objective,
            design_space: Object.keys(visualization?.design_space || {}).length
              ? visualization.design_space : equationCache?.payload.design_space || {}}
        : equationCache?.payload || (hasObjectiveReport ? null : visualization);
      if (equationPayload && renderer) {
        const signature = JSON.stringify(equationPayload);
        if (signature !== equationCache?.signature) {
          equationCache = {signature, payload: equationPayload, body: renderer.renderEquationCard(equationPayload)};
        }
      }
      const equationBody = equationCache?.body || '<div class="bo-viz-empty">Objective not configured for this run.</div>';
      const sameRun = payload => !payload?.run_id || payload.run_id === historyRun;
      const training = sameRun(visualization) && visualization?.training_observations;
      const initialPoints = sameRun(lhsVisualization)
        && (lhsVisualization?.initial_design?.points || lhsVisualization?.points);
      const posteriorBody = seriesOnly
        ? view.series(layout, training?.length ? training : report.state?.experiment_evaluations || [])
        : hasVisualization
        ? renderer.renderPlot(visualization, {preferArtifact: true, mode: "parameter_slice", parameter: visualization.view?.selected_parameter || ""})
        : '<div class="bo-viz-empty">Waiting for a completed BO step.</div>';
      const posteriorPanel = () => renderDashboardCard(seriesOnly ? "Observed coordinates" : "Live Posterior", `<div data-live-bo-posterior data-history-pinned="${!history.status('posterior').latest}">${history.status('posterior').latest && (seriesOnly || global.BOPosteriorSurface?.valid(visualization)) ? posteriorBody : historyBody('posterior', posteriorBody, visualization?.step, visualization?.artifacts?.png_url)}</div>`, {liveSlot:"posterior", span: 6, tone: "bo", eyebrow: seriesOnly ? "recorded observations" : "uncertainty + acquisition", className: "bo-posterior-card", action: historyAction('posterior')});
      const lhsPanel = () => renderDashboardCard("Initial Design / LHS", historyBody('lhs', seriesOnly ? view.series(layout, initialPoints || (sameRun(boResult) && boResult.initial_design?.points) || []) : renderBoInitialDesignBoard(report), lhsVisualization?.step, lhsVisualization?.artifacts?.png_url), { liveSlot:"initial_design", data:{"history-pinned":!history.status("lhs").latest}, span: 6, tone: "bo", eyebrow: "experimental design space", className: "ar-bo-lhs-card", action: historyAction('lhs')});
      const assessment = measuredOutcome(boResult);
      if (assessment) {
        const cards = [
          renderDashboardCard(assessment.title, assessment.chart + renderDashboardRows(assessment.rows),
            {span:6, cardId:"next", tone:"bo", eyebrow:"experiment results"}),
          renderDashboardCard("Objective Equation", `<div data-live-bo-equation>${equationBody}</div>`,
            {span:6, cardId:"objective", tone:"bo", eyebrow:"optimization objective", className:"bo-objective-summary-card"}),
        ];
        // Finish and pending snapshots can omit a model. Preserve the operator's
        // own selections in the same run's independent LHS and posterior histories.
        if (seriesOnly || hasVisualization || history.current("posterior")) cards.push(posteriorPanel());
        if (initialPoints?.length || history.current("lhs")) cards.push(lhsPanel());
        return cards.join("");
      }
      const visualizationCards = [
        renderDashboardCard("Objective Equation", `<div data-live-bo-equation>${equationBody}</div>`, {span: 12, cardId:"objective", tone: "bo", eyebrow: "optimization objective", className: "bo-objective-summary-card"}),
        posteriorPanel(), lhsPanel(),
      ].join("");
      const recommendation = boResult.recommendation || boResult.selected || {};
      const reasoning = boResult.reasoning || {};
      const prior = boResult.prior_summary || {};
      const next = boResult.next_design_request || {};
      const ranking = Array.isArray(boResult.candidate_ranking) ? boResult.candidate_ranking
        : Array.isArray(boResult.candidate_pool) ? boResult.candidate_pool : [];
      const analysis = latestAnalysisPayload(report) || {};
      const quality = analysis.quality_gate || analysis.data_quality_gate || {};
      const decision = boResult.decision || {};
      const trace = Array.isArray(decision.trace) ? decision.trace : [];
      const esc = (value) => String(value ?? "").replace(/[&<>"']/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[char]));
      const details = (label, body) => `<details class="bo-equation-details"><summary>${label}</summary>${body}</details>`;
      const optimizerCalls = trace.filter(item => item.request?.tool === "run_optimizer");
      const validCall = item => item.status === "valid" || item.result?.status === "completed";
      const terminalReview = ["accepted", "returned", "failed"].includes(decision.status);
      const stages = [
        {label:"Input Check", status: quality.ok_for_bo === false ? "blocked" : (trace.length || prior.measured_count !== undefined ? "done" : "waiting"), rows:[["Observations", prior.measured_count ?? "—"], ["Quality gate", quality.ok_for_bo ?? "Not recorded"]]},
        {label:"Strategy Decision", status: optimizerCalls.length && decision.llm_used ? "done" : "waiting", rows:[["Strategy", boResult.strategy || "—"], ["LLM used", decision.llm_used ?? "Not recorded"], ["Source", decision.provenance || reasoning.source || "—"]]},
        {label:"LHS / BoTorch", status: optimizerCalls.some(validCall) || recommendation.candidate_id ? "done" : "waiting", rows:[["Phase", boResult.optimization_phase || "—"], ["Backend", boResult.backend_active || "—"], ["Candidate", recommendation.candidate_id || "—"]]},
        {label:"Result Review", status: decision.status === "accepted" ? "done" : (terminalReview ? "blocked" : "waiting"), rows:[["Decision", decision.status || "Not recorded"], ["Reason", decision.reason || decision.failure_code || "—"]]},
        {label:"Design Handoff", status: next.status === "ready" ? "done" : (next.status === "blocked" ? "blocked" : "waiting"), rows:[["Target", next.consumer_agent || next.target_agent || "—"], ["Candidate", next.candidate_id || "—"], ["Status", next.status || "Not recorded"]]},
      ];
      const progress = `<div class="ar-spm-progress-steps"><div class="ar-spm-progress-node-rail bo-stage-rail" aria-label="BO workflow stages">${stages.map((step, index) => `
        <details class="bo-stage-detail">
          <summary class="ar-spm-progress-node tone-${step.status === "done" ? "success" : step.status === "blocked" ? "warning" : "info"} tone-${step.status === "done" ? "done" : step.status === "blocked" ? "blocked" : "idle"}">
            <i>${String(index + 1).padStart(2, "0")}</i><span>${esc(step.label)}</span><b class="ar-spm-progress-action">${step.status === "done" ? "Complete" : step.status === "blocked" ? "Blocked" : "Waiting"}</b>
          </summary><div class="bo-stage-evidence">${renderDashboardRows(step.rows)}</div>
        </details>${index < stages.length - 1 ? `<span class="ar-spm-progress-edge tone-${step.status === "done" ? "done" : "idle"}" aria-hidden="true"></span>` : ""}`).join("")}</div></div>`;
      return `
        ${visualizationCards}
        ${renderDashboardCard("Next Experiment", `
          ${renderDashboardRows([
            ["Candidate", recommendation.candidate_id || recommendation.id || "Not selected"],
            ["Objective value", recommendation.objective_score ?? recommendation.score ?? "—"],
            ["Uncertainty", recommendation.uncertainty ?? "—"],
            ...costRows(recommendation),
            ["Handoff", next.status || "Not recorded"],
            ["Target", next.consumer_agent || next.target_agent || "—"],
          ])}
          ${renderBoParameterChips(recommendation)}
          ${details("Handoff details", renderDashboardRows([
            ["Schema", next.schema || "—"], ["Candidate", next.candidate_id || "—"],
            ["Priority", next.priority || "—"], ["Source", recommendation.source_strategy || "—"],
          ]))}
        `, {span:4, cardId:"next", tone:"bo", eyebrow:"selected design"})}
        ${renderDashboardCard("Optimization Status", renderDashboardRows([
          ["Phase", boResult.optimization_phase || "Waiting"],
          ["Strategy", boResult.strategy || "—"],
          ["Acquisition", boResult.acquisition || "—"],
          ["Observations", prior.measured_count ?? "—"],
          ["Failed", prior.failed_count ?? "—"],
          ["Ready for BO", quality.ok_for_bo ?? "—"],
        ]) + details("Input details", renderDashboardRows([
          ["Budget", boResult.budget ?? "—"], ["Benchmark", boResult.benchmark_strategy || "—"],
          ["Constraints", boResult.constraints || "—"], ["Quality warnings", quality.warnings || []],
          ["Failure penalty", boResult.failure_penalty ?? "—"],
        ])), {span:4, cardId:"optimization",tone:"bo",eyebrow:"inputs + optimizer"})}
        ${renderDashboardCard("Selection Evidence", `
          ${renderDashboardRows([
            ["Decision", decision.status || "Not recorded"], ["Candidates", ranking.length],
            ["Source", reasoning.source || "—"], ["Selection rule", boResult.selection_rule || "—"],
          ])}
          ${renderBoRankingBoard(boResult)}
          ${details("Decision details", renderDashboardRows([
            ["Reason", decision.reason || reasoning.summary || "Not recorded"],
            ["Combined score", recommendation.combined_score ?? "—"],
            ["Constraint count", prior.constraint_count ?? "—"],
          ]))}
        `, {span:4, cardId:"selection",tone:"bo",eyebrow:"ranking + reasoning"})}
        ${renderDashboardCard("Agentic Progress", progress +
          (decision.schema === "bo_decision.v1" && renderer?.renderDecision
            ? details("Tool call details", renderer.renderDecision(decision)) : ""),
          {span:12, cardId:"stages",tone:"bo",eyebrow:"workflow stages · click for details",className:"bo-agentic-progress-card"})}
      `;
    }

    function movePlotHistory(kind, direction) { return history.move(kind, direction); }
    function dispose() { disposed = true; }
    return Object.freeze({renderReport, renderDashboard, movePlotHistory, dispose});
  }

  global.AX4LABBOUI = Object.freeze({createFrontend, createPlotHistory});
})(typeof window !== "undefined" ? window : globalThis);
