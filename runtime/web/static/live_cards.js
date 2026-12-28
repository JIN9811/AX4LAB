/* Display-only shared shell. HTML arguments below come from installed renderers, never profiles. */
(function install(root) {
  "use strict";
  const escape = value => String(value ?? "").replace(/[&<>"']/g,
    c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

  // Enlarge the original card in the browser's top layer. Moving or cloning it
  // would interrupt video streams and discard the chart's current selection.
  const livePanel = root.document?.querySelector?.("#live-frame #live-report-panel");
  const cardSelector = ".ar-report-grid > .ar-report-card";
  let expanded = null;
  let inspect = null;
  let expandedDetails = true;
  let autoOpened = null;
  const cardKey = card => card.dataset.canvasId || card.dataset.reportSectionKey;

  function inspector(card, page) {
    if (!inspect || !root.AX4LABCardInspector) return;
    const key = cardKey(card);
    const related = [...page.querySelectorAll(cardSelector)]
      .filter(peer => peer !== card && !peer.closest(".runtime-support-content") &&
        peer.querySelector(":scope > .ar-report-card-head .live-card-zoom"))
      .map(peer => ({key:cardKey(peer),
        title:peer.querySelector(":scope > .ar-report-card-head h4")?.textContent.trim() || peer.dataset.reportSectionTitle}));
    const html = root.AX4LABCardInspector.render(inspect(key), key, related, card.hasAttribute("data-awaiting-evidence"));
    card.insertAdjacentHTML("beforeend", html);
  }

  function setZoom(card, open) {
    const button = card.querySelector(":scope > .ar-report-card-head .live-card-zoom");
    card.classList.toggle("live-card-expanded", open);
    if (open || card.isConnected) for (const field of card.querySelectorAll(":scope > .ar-report-card-body dd[title]")) {
      if (field.childElementCount) continue;
      if (open && field.textContent.includes("…") && field.title.length>field.textContent.length) {
        field.dataset.compactValue = field.textContent;
        field.textContent = field.title;
      } else if (!open && field.dataset.compactValue) {
        field.textContent = field.dataset.compactValue;
        delete field.dataset.compactValue;
      }
    }
    const toggle = card.querySelector(":scope > .ar-report-card-head .live-card-disclosure");
    if (toggle) setDetails(card, toggle, open ? expandedDetails : shownDetails.has(toggle.dataset.detailKey));
    if (!open) card.querySelectorAll(":scope > .lc-inspect, :scope > .lc-rail").forEach(n => n.remove());
    if (open && card.showPopover) card.popover = "auto";
    if (!open) card.removeAttribute("popover");
    if (!button) return;
    const label = (open ? "Restore " : "Expand ") + (card.dataset.reportSectionTitle || "card");
    button.title = label;
    button.setAttribute("aria-label", label);
    button.setAttribute("aria-expanded", String(open));
  }

  // Keep report metadata available without repeating identifiers and pending
  // skill names on every refresh. Leave operator actions and alerts in place.
  const shownDetails = new Set();
  const metadataKeys = new Set([
    "endpoint", "platform", "desktop", "pyautogui", "profile", "schema",
    "checksum", "signal_id", "zone_id", "topic", "recovery model"
  ]);

  function prepareDetails(page, card, head) {
    const body = card.querySelector(":scope > .ar-report-card-body");
    if (!body || card.closest(".runtime-support-content")) return;
    const key = card.dataset.canvasId || card.dataset.reportSectionKey;
    if (!key) return;
    const id = page.dataset.liveReportContext + "/" + key;
    const rows = [...body.querySelectorAll(
      "[data-report-meta], " +
      ".ar-vis-agentic-step.is-waiting > small, .ar-vis-agentic-step.is-complete > small"
    )];
    for (const row of body.querySelectorAll(":scope > .ar-report-kv > div, :scope > .ar-vis-summary-stack > .ar-report-kv > div")) {
      const name = row.querySelector("dt")?.textContent.trim().toLowerCase();
      if (metadataKeys.has(name) || (row.closest(".ar-vis-summary-stack") && ["-", "—"].includes(row.querySelector("dd")?.textContent.trim()))) rows.push(row);
    }
    // Keep empty field labels discoverable without filling the brief with dashes.
    const facts = body.querySelector(":scope > .ar-design-brief-layout > dl, :scope > dl.ar-report-kv");
    if (facts && ["contract", "next", "selection", "optimization"].includes(key)) {
      const missing = Array.from(facts.children).filter(row =>
        ["-", "—"].includes(row.querySelector("dd")?.textContent.trim()));
      if (missing.length >= 2 && missing.length < facts.childElementCount) {
        const emptyBrief = facts.closest(".ar-design-brief-layout") && missing.length === facts.childElementCount - 1
          && Array.from(facts.children).some(row => row.querySelector("dt")?.textContent === "Priors"
            && row.querySelector("dd")?.textContent.trim() === "0");
        if (emptyBrief) rows.push(facts);
        else rows.push(...missing);
      }
    }
    const checklist = key.endsWith("-module-checklist");
    if (checklist) rows.push(body);
    const secondary = rows.filter(row => !row.querySelector("button, a, input, select, textarea, [role=alert], .tone-danger, .tone-warning"));
    // Reuse the owner's buttons, including pending action and disabled states.
    const controls = head.querySelector(".ar-vis-runtime-actions:has([data-equipment-live-action])");
    if (controls) {
      body.prepend(controls);
      secondary.unshift(controls);
    }
    if (!secondary.length) return;
    secondary.forEach(row => row.classList.add("live-card-extra"));
    const button = root.document.createElement("button");
    button.type = "button";
    button.className = "live-card-disclosure";
    button.dataset.detailKey = id;
    button.textContent = "Details";
    if (checklist) {
      card.classList.add("live-card-checklist");
      const title = head.querySelector("h4");
      if (title && !title.childElementCount) title.textContent = "Module checklist";
    }
    head.append(button);
    setDetails(card, button, shownDetails.has(id));
  }

  function setDetails(card, button, open) {
    card.classList.toggle("show-details", open);
    button.setAttribute("aria-expanded", String(open));
    if (card.classList.contains("live-card-checklist")) button.textContent = open ? "Hide" : "Show";
    const name = card.dataset.reportSectionTitle || "card";
    button.setAttribute("aria-label", (open ? "Hide" : "Show") + " details for " + name);
  }

  // A section keeps its meaning (and color) when it moves between agents.
  const headings = [
    ["hardware", "workcell_setup bridge printer_status print_connection", "M3 4h18v12H3zM8 20h8m-4-4v4M6 12h2l2-5 3 6 2-4h3"],
    ["hardware", "camera active_cam observation print_monitor", "M3 6h4l2-3h6l2 3h4v14H3zM16 13a4 4 0 1 1-8 0 4 4 0 1 1 8 0"],
    ["hardware", "specimens printing specimen geometry", "M12 2l9 5v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10"],
    ["plan", "route handoff orchestration-route stages stage-progress program workflow next-action next supply interlocks", "M3 3h6v6H3zM15 15h6v6h-6zM6 9v6a3 3 0 0 0 3 3h6m-3-3 3 3-3 3"],
    ["plan", "design_space initial_design learned_patterns", "M3 7h9m4 0h5M3 17h4m4 0h10M16 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0M11 17a2 2 0 1 1-4 0 2 2 0 1 1 4 0"],
    ["review", "pending-approvals unread-alerts verification approvals approvals-decisions decisions decision constraints recovery warnings", "M12 2l8 3v6c0 6-5 9-8 11-3-2-8-5-8-11V5zM8 11l3 3 5-5"],
    ["signal", "progress measured_response metrics optimization posterior candidate_comparison runtime-signals outcomes", "M3 3v17h18M6 14l4-5 4 3 6-7"],
    ["signal", "backend runtime_support backend-trace execution traces", "M8 6l-6 6 6 6m8-12 6 6-6 6M14 3l-4 18"],
    ["record", "artifacts library selection execution_evidence audit", "M3 6V4h7l2 3h9v13H3zM3 10h18"],
    ["record", "activity incidents timeline event", "M21 12a9 9 0 1 1-9-9 9 9 0 0 1 9 9M12 7v5l3 2"],
    ["signal", "response agent-questions", "M3 4h18v13H9l-6 4zM7 9h10m-10 4h6"],
    ["plan", "objective", "M21 12a9 9 0 1 1-9-9 9 9 0 0 1 9 9M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0"],
    ["signal", "contract", "M5 3h9l5 5v13H5zM14 3v6h5M9 13h6M9 17h5"],
    ["record", "checklist gates", "M3 6l2 2 3-4m3 2h10M3 13l2 2 3-4m3 2h10M3 20h5m3 0h10"]
  ];
  const titles = new Map(headings.flatMap(([tone, keys, path]) =>
    keys.split(" ").map(key => [key, {tone, path}])));
  function headingIcon(key) {
    const {tone, path} = titles.get(key) || titles.get("checklist");
    return '<svg class="live-title-icon" data-tone="' + tone + '" aria-hidden="true" viewBox="0 0 24 24" width="17" height="17" stroke="currentColor" fill="none" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"><path d="' + path + '"/></svg>';
  }

  function prepareZoom(page, context) {
    inspect = context;
    for (const header of page.querySelectorAll(".anl-specimen > header:not(:has(.live-title-icon))")) {
      header.insertAdjacentHTML("afterbegin", headingIcon("specimen"));
    }
    const current = expanded?.closest("[data-live-report-context]")?.dataset.liveReportContext;
    for (const card of page.querySelectorAll(cardSelector)) {
      const head = card.querySelector(":scope > .ar-report-card-head");
      if (!head || head.querySelector(".live-card-zoom")) continue;
      prepareDetails(page, card, head);
      head.querySelector("h4")?.insertAdjacentHTML("afterbegin",
        headingIcon(card.dataset.canvasId || card.dataset.reportSectionKey));
      head.insertAdjacentHTML("beforeend",
        '<button type="button" class="live-card-zoom"><svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="M15 3h6v6M21 3l-7 7M9 21H3v-6M3 21l7-7"/><path d="M21 9h-6V3m0 6 6-6M3 15h6v6m0-6-6 6"/></svg></button>');
      // The host diffs the newly rendered attributes against the mounted tree.
      setZoom(card, Boolean(expanded?.isConnected && current === page.dataset.liveReportContext &&
        cardKey(card) === cardKey(expanded)));
    }
  }

  function restoreCard(next) {
    if (!expanded) return;
    const card = expanded;
    expanded = null;
    if (card.isConnected) setZoom(card, false);
    if (autoOpened && !autoOpened.contains(next || null)) {
      autoOpened.open = false;
      autoOpened = null;
    }
  }

  livePanel?.addEventListener("click", event => {
    const toggle = event.target.closest(".live-card-disclosure");
    if (toggle) {
      event.stopPropagation();
      if (expanded && toggle.closest(cardSelector) === expanded) {
        expandedDetails = !expandedDetails;
        setDetails(expanded, toggle, expandedDetails);
        return;
      }
      const id = toggle.dataset.detailKey;
      if (shownDetails.has(id)) shownDetails.delete(id);
      else shownDetails.add(id);
      setDetails(toggle.closest(cardSelector), toggle, shownDetails.has(id));
      return;
    }
    const jump = event.target.closest("[data-inspect-card]");
    if (jump && expanded?.contains(jump)) {
      const page = expanded.closest("[data-live-report-context]");
      const target = [...page.querySelectorAll(cardSelector)].find(peer =>
        cardKey(peer) === jump.dataset.inspectCard);
      const zoom = target?.querySelector(":scope > .ar-report-card-head .live-card-zoom");
      if (zoom) openCard(target, zoom);
      event.stopPropagation();
      return;
    }
    const button = event.target.closest(".live-card-zoom");
    if (!button) return;
    event.stopPropagation();
    const card = button.closest(cardSelector);
    if (expanded === card) return restoreCard();
    openCard(card, button);
  });

  function openCard(card, button, details=true) {
    restoreCard(card);
    expanded = card;
    expandedDetails = details;
    setZoom(card, true);
    const detail = card.querySelector(":scope > .ar-report-card-body details:is(.runtime-support-detail,.ar-vis-card-details,.knp-supply-details,[data-anl-details]):not([open])");
    if (detail) {
      autoOpened = detail;
      detail.open = true;
    }
    if (!card.querySelector(":scope > .lc-rail")) inspector(card, card.closest("[data-live-report-context]"));
    card.scrollTop = 0;
    if (card.showPopover) card.showPopover();
    button.focus({preventScroll:true});
  }

  // Esc and outside clicks close the native popover first. Removing its
  // attribute during beforetoggle can re-enter the browser's close steps.
  livePanel?.addEventListener("toggle", event => {
    if (event.target === expanded && event.newState === "closed") restoreCard();
  }, true);

  // A new queue or device card can shift every section during a refresh.
  // A DOM clone retains the class but loses the browser's open popover.
  function resumeZoom(previous, next) {
    if (!expanded || expanded.isConnected) return;
    const initialFleet = previous?.dataset.liveReportContext === "agent:specimen" &&
      next.dataset.liveReportContext.startsWith("agent:specimen:");
    if (previous !== next && !initialFleet) return restoreCard();
    const card = Array.from(next.querySelectorAll(cardSelector)).find(item =>
      cardKey(item) === cardKey(expanded));
    const button = card?.querySelector(":scope > .ar-report-card-head .live-card-zoom");
    if (button) {
      const top = expanded.scrollTop;
      openCard(card, button, expandedDetails);
      card.scrollTop = top;
    }
    else restoreCard();
  }

  livePanel?.addEventListener("keydown", event => {
    if (event.key === "Escape" && expanded && !expanded.showPopover) restoreCard();
  });

  function arrange(list, rows, identify = card => card.id) {
    const order = new Map(rows.map((row, index) => [row.id, index]));
    const peers = list.filter(item => order.has(identify(item)));
    peers.sort((a, b) => order.get(identify(a)) - order.get(identify(b)));
    let index = 0;
    return list.map(item => order.has(identify(item)) ? peers[index++] : item);
  }

  function applyPage(container, rows, context) {
    if (livePanel && container.matches?.(".ar-live-report-page")) prepareZoom(container, context);
    if (rows?.length) applyOrder(container, rows);
    // Build only the open section, after applying the user's visible card list.
    const open = container.querySelector?.(".live-card-expanded");
    if (open) inspector(open, container);
  }

  function applyOrder(container, rows) {
    const hidden = new Set(rows.filter(row => row.hidden).map(row => row.id));
    const groups = new Set(Array.from(container.querySelectorAll("[data-canvas-id]"), el => el.parentElement));
    const id = node => node.dataset?.canvasId;
    for (const parent of groups) {
      // This is the detached render tree, not the mounted graph/video elements.
      const sorted = arrange(Array.from(parent.childNodes), rows, id);
      parent.replaceChildren(...sorted.filter(item => !hidden.has(id(item))));
    }
  }

  function shell({id, title, span, density, body, attributes = "", className = "",
                  headingHtml, eyebrowHtml = "", metaHtml = "", actionHtml = ""}) {
    const width = Number.isInteger(span) && span > 0 && span <= 12 ? span : 4;
    const identity = id ? ` data-canvas-id="${escape(id)}" style="--canvas-width:${width};--canvas-narrow:${width <= 6 ? 3 : 6}"` : "";
    const compact = density === "compact" ? " density-compact" : "";
    return `<section class="ar-report-card live-report-section ar-span-${width}${compact} ${className}"${identity} ${attributes}>
      <div class="ar-report-card-head">
        <div>${eyebrowHtml}<h4>${headingHtml ?? escape(title)}</h4>${metaHtml}</div>
        ${actionHtml}
      </div>
      <div class="ar-report-card-body">${body}</div>
    </section>`;
  }

  // Scope current readings without pruning the underlying run, queue, gallery or timeline.
  // Older records can be untagged. Only reject a conflicting identity.
  function currentRecord(state, record, spec = state.current_experiment_spec) {
    const specimen = spec?.specimen_id;
    const count = state.loop_count;
    for (const row of [record, record?.payload, record?.data, record?.payload?.data, record?.digital_thread, record?.workflow_agentic_task]) {
      if (!row || typeof row !== "object") continue;
      if (row.run_id && state.run_id && row.run_id !== state.run_id) return false;
      if (row.specimen_id && (specimen || state.stage === "idle") && row.specimen_id !== specimen) return false;
      if (row.loop_id == null || count == null) continue;
      const loop = String(row.loop_id).replace(/^loop-/, "");
      if (!/^\d+$/.test(loop) || Number(loop) === count) continue;
      // Closeout can increment the cycle counter while retaining the last specimen.
      if (state.stage === "complete" && Number(loop) === count - 1 && specimen &&
          [row, record, record.payload, record.digital_thread, record.workflow_agentic_task].some(r => r?.specimen_id === specimen)) continue;
      return false;
    }
    return true;
  }

  const currentFields = new Set([
    "last_stage_payload", "design_agent_payload", "design_report", "design_agent_report", "latest_design_agent_report",
    "specimen_agent_payload", "specimen_result", "specimen_fabricated", "specimen_fabrication_report",
    "specimen_agent_report", "latest_specimen_agent_report", "fabrication_report",
    "vision_agent_payload", "vision_report", "vision_agent_report", "latest_vision_agent_report",
    "vision_signal", "latest_vision_observation", "latest_active_cam_artifact",
    "manipulation_agent_payload", "manipulation_report", "manipulation_result", "manipulation_agent_report",
    "latest_manipulation_agent_report", "robot_task_result", "equipment_agent_payload", "equipment_report",
    "equipment_result", "equipment_skill_execution", "equipment_skill_exception", "equipment_handoff", "utm_data_ready",
    "analysis_agent_payload", "analysis_report", "latest_analysis", "analysis"
  ]);
  function reportState(state) {
    const metadata = state.run_metadata || {};
    // Copy on change. Never walk potentially large arrays of trials, points or files.
    function project(source, envelope = false) {
      let result = source;
      for (const key of Object.keys(source)) {
        if (!currentFields.has(key) && !(envelope && key === "data")) continue;
        const value = source[key];
        if (!value || typeof value !== "object" || Array.isArray(value)) continue;
        const next = currentRecord(state, value) ? project(value, key.endsWith("_payload")) : null;
        if (next === value) continue;
        if (result === source) result = {...source};
        if (next) result[key] = next;
        else delete result[key];
      }
      return result;
    }
    const current = project(metadata);
    const view = current === metadata ? state : {...state, run_metadata:current};
    if (state.rs_workcell && !scopedWorkcell(state)) return {...view, rs_workcell:null};
    return view;
  }

  function scopedWorkcell(state) {
    const rs = state.rs_workcell;
    const specimen = state.current_experiment_spec?.specimen_id;
    if (!rs || !currentRecord(state, rs) || (rs.run_id && rs.run_id !== state.run_id) ||
        (rs.specimen && rs.specimen !== specimen) ||
        (!rs.specimen && state.stage !== "design")) return null;
    return rs;
  }

  function placementRequest(state) {
    if (state.mode !== "live" || state.stage !== "vision" || !state.is_paused || !state.run_id) return null;
    const record = state.run_metadata?.vision_operator_intervention;
    if (record?.schema !== "vision_operator_intervention.v1" || record.checkpoint !== "existing_specimen" ||
        record.reason !== "manual_placement_required" || record.status !== "waiting_for_specimen" ||
        !record.placement_id || record.run_id !== state.run_id || record.loop_id !== state.loop_count ||
        (record.experiment_id && state.experiment_id && record.experiment_id !== state.experiment_id)) return null;
    // Restored records may predate rs_workcell. Keep a real wait visible but
    // never reuse a request belonging to a different specimen or task.
    const spec = state.current_experiment_spec || {};
    const rs = state.rs_workcell;
    const task = rs || spec.mtc_task;
    if ((spec.specimen_id && record.specimen_id !== spec.specimen_id) ||
        (task?.task_id && (task.task_id !== record.task_id || task.revision !== record.revision)) ||
        (rs?.run_id && rs.run_id !== state.run_id) || (rs?.specimen && rs.specimen !== record.specimen_id) ||
        (rs?.station && rs.station !== record.station) || (rs?.printer && rs.printer !== record.printer_profile_id) ||
        (rs?.camera && rs.camera !== record.camera_key)) return null;
    return record;
  }

  function workcellStage(state) {
    if (state.mode !== "live" || state.stage !== "vision" || !state.run_id ||
        state.stop_requested || state.safe_stop_requested || state.emergency_stop_requested) return "";
    if (placementRequest(state)) return "Awaiting placement";
    const rs = scopedWorkcell(state);
    if (!rs?.task_id || !rs.specimen) return "";
    // An acquisition request is neither a capture nor a camera diagnosis.
    return !state.is_paused && rs.observation === "requested" ? "Awaiting task observation" : "";
  }

  // A synchronous planning handoff holds the request lock without a run task.
  // Keep startup evidence separate from agent execution and motion status.
  function activity(session) {
    const state = session?.state || {};
    const stage = state.stage;
    if (!["design","specimen","vision"].includes(stage) || !state.run_id || state.mode === "replay" ||
        state.stop_requested || state.safe_stop_requested || state.emergency_stop_requested) return null;
    const step = workcellStage(state);
    if (step) return {phase:"Waiting", label:step, step};
    const rs = scopedWorkcell(state);
    const prep = stage !== "vision" && typeof rs?.phase === "string" ? rs.phase.replaceAll("_", " ") : "";
    const busy = session.is_planning_busy === true;
    const record = state.agent_status?.[stage + "_agent"];
    const current = record && (!record.run_id || record.run_id === state.run_id)
      && (record.loop_id == null || record.loop_id === state.loop_count) ? record.state : "";
    const waiting = state.pending_request || session.pending || session.pending_request ||
      ["waiting","waiting_approval"].includes(current);
    if (!busy && !session.is_running && !prep) return null;
    const runningAgent = (session.is_running || busy) && !waiting && !state.is_paused &&
      current === "running" ? stage : "";
    const phase = state.is_paused ? "Paused" : waiting ? "Waiting"
      : ["failed","blocked","error"].includes(current) ? "Blocked"
      : runningAgent ? "Running" : prep === "blocked" ? "Blocked"
      : busy && prep && prep !== "ready" ? "Preparing"
      : busy ? (stage === "design" ? "Planning" : "Handoff") : "";
    const label = runningAgent === "design" ? "Design running" : phase;
    return {runningAgent, phase, prep, label:[label, prep && "RS " + prep].filter(Boolean).join(" · ")};
  }

  function queueKey(queue) {
    if (!queue) return "";
    const f = queue.coordination?.forecast;
    // Include visible state changes even when the event count stays constant.
    // Exclude optimizer telemetry and the full per-stage timing history.
    return JSON.stringify([queue.run_id, queue.completed, queue.limit, queue.width, queue.unassigned,
      queue.hold, queue.waiting_for, f?.next_pickup, f?.bottleneck, f?.engine, f?.finish_s,
      queue.items?.map(r => [r.ordinal, r.specimen_id, r.print_job_id, r.station, r.printer,
        r.status, r.geometry_type, r.accepted_order, r.fabrication_started, r.fabrication_finished, r.testing_started])]);
  }

  function queueMessage(queue) {
    if (queue.hold) return queue.hold;
    if (queue.items?.some(r => r.status === "waiting_input")) return "Waiting for printer input";
    if (queue.items?.some(r => r.status === "waiting_approval")) return "Waiting for approval";
    return ({
      monitor_recovery:"Rechecking the original print job",
      available_lane:"Waiting for an available printer",
      measurements:"Waiting for test results before the next design",
      print_completion:"Waiting for print completion"
    })[queue.waiting_for] || "";
  }

  function workcell(state, agent, render) {
    const rs = scopedWorkcell(state);
    const queue = state.specimen_pipeline;
    const lane = station => ({printer_left:"Left",printer_right:"Right"})[station] || station || "—";
    const item = (label, value, tone="") =>
      '<div class="wc-fact '+tone+'"><small>'+escape(label)+'</small><strong>'+escape(value ?? "—")+'</strong></div>';
    const strip = parts => '<div class="wc-facts">'+parts.join("")+'</div>';
    let html = "";
    if (queue && (!queue.run_id || queue.run_id === state.run_id) && ["orchestrator","specimen","bo","guardian"].includes(agent)) {
      const message = queueMessage(queue);
      const items = [...(queue.items || [])].sort((a,b) =>
        Number(a.status === "accepted") - Number(b.status === "accepted") ||
        (b.accepted_order || 0) - (a.accepted_order || 0));
      const entries = items.map(r => item("#"+r.ordinal+" · "+lane(r.station)+" · "+r.printer,
        [String(r.status || "pending").replaceAll("_"," "), r.geometry_type?.replaceAll("_"," "),
          r.print_job_id, r.accepted_order ? "Test "+r.accepted_order : ""].filter(Boolean).join(" · "),
        r.status === "accepted" ? "ok" : "")).join("");
      const count = queue.completed+" / "+queue.limit;
      html += render("Specimen queue", '<div class="wc-track"><strong>'+escape(count)+'</strong><progress max="'+
        Number(queue.limit)+'" value="'+Number(queue.completed)+'"></progress><span>'+Number(queue.width)+
        (Number(queue.width) === 1 ? ' printer' : ' printers max')+(Number.isInteger(queue.unassigned) ? " · "+queue.unassigned+" unassigned" : "")+
        '</span></div>'+
        (message ? '<p class="'+(queue.hold ? 'wc-hold' : 'wc-wait')+'">'+escape(message)+'</p>' : "")+
        '<div class="wc-lanes">'+entries+'</div>'+
        (root.AX4LABWorkcellTiming ? '<button type="button" class="wc-open-schedule" data-open-schedule>Workcell schedule ↗</button>' : ''),
        {span:12, eyebrow:"Printer assignments", cardId:"workcell_queue"});
    }
    if (!rs) return html;
    const station = item("Pickup",lane(rs.station));
    const task = item("Transfer",rs.task_id ? rs.task_id+" v"+rs.revision : "Not bound");
    const mass = item("CAS · net mass",Number.isFinite(rs.mass_g) ? rs.mass_g+" g" : "Pending",rs.mass_g > 0 ? "ok":"");
    const observation = item("Task camera",({requested:"Observation requested",executed:"Step executed"})[rs.observation] || "Pending");
    const placement = item("Platen",rs.placed ? "Placement recorded" : "Pending");
    const outcome = item("MTC",rs.execution || "Pending");
    const phase = item("RS preparation",(rs.phase || "Pending").replaceAll("_"," "),rs.phase==="blocked"?"warn":"");
    const fields = {
      orchestrator:[station,phase,observation,outcome,mass,placement],
      specimen:[item("Printer",rs.printer),station,item("Camera",rs.camera),task],
      manipulation:[phase,task,station,observation,outcome,mass,placement],
      vision:[station,item("Camera",rs.camera),task,observation],
      equipment:[item("Specimen",rs.specimen),placement,mass],
      analysis:[item("Specimen",rs.specimen),mass,placement],
      bo:[item("Specimen",rs.specimen),mass],
    }[agent];
    if (!fields) return html;
    let body = strip(fields);
    if (agent === "manipulation") {
      body += strip(Object.entries(rs.connected || {}).map(([key,v]) => item("Preflight · "+key,
        v ? "Connected" : "Offline", v ? "ok":"warn")));
      body += strip((rs.nodes || []).map(([key,v]) => item(key,v,v === "SUCCESS"?"ok":"")));
    }
    return html + render("RS · "+(rs.specimen || "Workcell"),body,
      {span:12, eyebrow:"Reviewed transfer",cardId:"workcell_transfer"});
  }

  const api = Object.freeze({headingIcon, arrange, applyPage, resumeZoom, resumePrinterZoom:resumeZoom, shell, escape, workcell, scopedWorkcell, queueMessage, queueKey, activity, workcellStage, placementRequest, currentRecord, reportState});
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.AX4LABLiveCards = api;
})(globalThis);
