/* Projection of the current cycle. Execution and graph editing stay with planning.js. */
(() => {
  "use strict";
  const escape = value => window.AX4LABLiveCards.escape(value);
  const label = value => String(value || "").replace(/\.v\d+$/, "").replaceAll("_"," ")
    .replace(/\b(bo|utm|stl|cad|fea|fem)\b/gi, word => word.toUpperCase()).replace(/^./, c => c.toUpperCase());
  const icon = path => '<svg viewBox="0 0 24 24" aria-hidden="true" width="17" height="17" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" fill="none"><path d="' + path + '"/></svg>';
  const arrow = icon("M12 4v16m-7-7 7 7 7-7");
  const check = icon("M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M8 12l3 3 5-6");
  const expand = icon("M15 3h6v6M21 3l-7 7M9 21H3v-6M3 21l7-7");
  const restore = icon("M21 9h-6V3m0 6 6-6M3 15h6v6m0-6-6 6");

  function execution({state, events, graph, agents, status}) {
    const meta = state.run_metadata || {};
    const scoped = item => item && (!item.run_id || item.run_id === state.run_id) &&
      (item.loop_id == null || item.loop_id === state.loop_count);
    const control = meta.latest_orchestrator_control_plane || meta.orchestrator_control_plane;
    const plan = meta.latest_orchestration_plan;
    const route = scoped(control) && control.route_state?.route;
    const planned = scoped(plan) && plan.route;
    const modules = new Map(agents.filter(a => a.id !== "objective").map(a => [a.stage || a.id,a]));
    const nodes = (graph.nodes || []).filter(n => n.stage && modules.has(n.stage));
    const configured = Array.isArray(route) && route.length ? route :
      Array.isArray(planned) && planned.length ? planned : nodes;
    const steps = new Map();
    const records = events.filter(e => {
      const loop = e.loop_index ?? e.payload?.loop_index ?? e.state?.loop_count;
      return ["agent_started","agent_result","agent_failed"].includes(e.event_type) &&
        scoped(e) && scoped(e.payload || {}) && (loop == null || loop === state.loop_count);
    });
    // Recent SSE and history may both contain the same invocation. Preserve
    // first execution order, but project only the latest result for each stage.
    records.sort((a,b) => String(a.ts || a.timestamp || "").localeCompare(String(b.ts || b.timestamp || "")));
    for (const e of records) {
      const stage = e.payload?.node_id || e.node_id;
      if (!modules.has(stage)) continue;
      const result = e.event_type === "agent_failed" ? "error" :
        e.payload?.status || (e.event_type === "agent_started" ? "running" : "done");
      const stamp = e.ts || e.timestamp;
      const started = e.event_type === "agent_started";
      steps.set(stage, {stage, status:result, detail:e.payload?.failure_code,
        started:started ? stamp : steps.get(stage)?.started, finished:started ? null : stamp});
    }
    const observed = steps.size;
    for (const step of configured) {
      const stage = step.stage || step.to_stage;
      if (!modules.has(stage)) continue;
      if (!observed || steps.has(stage) || !["complete","error"].includes(state.stage)) {
        steps.set(stage, {...step, ...steps.get(stage), stage});
      }
    }
    const rows = Array.from(steps.values(), step => {
      const agent = modules.get(step.stage);
      const current = status(agent.id);
      const raw = current !== "idle" ? current : step.status || "pending";
      const badge = ["done","completed","success"].includes(raw) ? "complete" : raw;
      const detail = step.detail || step.required_outputs?.[0] || (step.purpose !== step.stage && step.purpose);
      return {agent, badge, step, detail:typeof detail === "string" ? label(detail) : ""};
    });
    return {rows, observed};
  }

  function stageInfo(step) {
    const stamp = value => {
      const date = value && new Date(value);
      return date && Number.isFinite(date.getTime()) ? date.toLocaleTimeString("en-GB") : "";
    };
    const outputs = Array.isArray(step.required_outputs) ?
      step.required_outputs.filter(v=>typeof v==="string").map(label).join(" · ") : "";
    const details = [["Started",stamp(step.started)],["Finished",stamp(step.finished)],
      ["Purpose",step.purpose !== step.stage && typeof step.purpose==="string" && label(step.purpose)],["Required outputs",outputs]];
    return details.filter(([,v])=>v && typeof v==="string").map(([k,v])=>
      '<span class="workflow-info"><span>'+k+'</span>'+escape(v)+'</span>').join("");
  }

  function mount(panel, focusNode) {
    const card = document.createElement("section");
    card.className = "workflow-card";
    card.setAttribute("aria-label", "Execution graph");
    card.innerHTML = '<div class="workflow-bar"><strong>' + (window.AX4LABLiveCards?.headingIcon?.("workflow") || "") + 'Execution graph</strong><small></small>' +
      '<button type="button" class="workflow-toggle" aria-controls="live-route-planning live-runtime-graph-content">Graph tools</button>' +
      '<button type="button" class="workflow-expand"></button></div><ol aria-label="Execution order"></ol>';
    panel.prepend(card);
    const toggle = card.querySelector(".workflow-toggle");
    const zoom = card.querySelector(".workflow-expand");
    const flow = card.querySelector("ol");
    function size(open) {
      zoom.innerHTML = open ? restore : expand;
      zoom.title = (open ? "Restore" : "Expand") + " execution graph";
      zoom.setAttribute("aria-label",zoom.title);
      zoom.setAttribute("aria-expanded",String(open));
      if (!open) card.removeAttribute("popover");
    }
    size(false);
    zoom.hidden = !card.showPopover;
    zoom.onclick = () => {
      if (card.matches(":popover-open")) return card.hidePopover();
      card.popover = "auto";
      card.showPopover();
      size(true);
      zoom.focus();
    };
    card.addEventListener("toggle", e => { if (e.newState === "closed") size(false); });
    flow.addEventListener("click", () => { if (card.popover) card.hidePopover(); });
    function tools(open) {
      if (card.popover) card.hidePopover();
      panel.classList.toggle("workflow-tools",open);
      toggle.setAttribute("aria-expanded",String(open));
      toggle.textContent = open ? "Show flow" : "Graph tools";
      zoom.hidden = open || !card.showPopover;
      flow.hidden = open;
      if (open) requestAnimationFrame(focusNode);
    }
    toggle.onclick = () => { tools(!flow.hidden); panel.scrollTop = 0; };
    const route = panel.querySelector("#orc-graph-slot");
    route?.addEventListener("toggle", event => {
      if (event.target.open && !event.target.hidden) tools(true);
    },true);
    tools(location.hash === "#live-route-planning" || !!route?.querySelector("details[open]:not([hidden])"));
    return card;
  }

  function render(panel, data) {
    const card = panel.querySelector(".workflow-card") || mount(panel, data.focusNode);
    const {rows, observed} = execution(data);
    const flow = card.querySelector("ol");
    const count = rows.length;
    card.querySelector(".workflow-bar small").textContent = observed ?
      count + (count === 1 ? " stage" : " stages") : "Configured order";
    // Preserve focus during polling and leave the existing authoring DOM intact.
    const markup = rows.map(({agent, badge, detail, step}, index) =>
      '<li>' + (index ? arrow : "") + '<button type="button" class="workflow-step live-context-action" data-context-action="open_report" data-agent-id="' +
      escape(agent.id) + '" title="Open ' + escape(agent.label) + ' report">' +
      '<span class="workflow-name">' + data.icon(agent) + '<b>' + escape(agent.id === "bo" ? "Optimization" : data.name(agent.id)) + '</b></span>' +
      '<small>' + escape(detail) + '</small><span class="workflow-state" data-status="' + escape(badge) + '">' +
      (badge === "complete" ? check : "") + escape(label(badge)) + '</span>'+stageInfo(step)+'</button></li>').join("") ||
      "<li>Waiting for the execution route.</li>";
    if (card.lastFlow !== markup) {
      const selected = flow.contains(document.activeElement) && document.activeElement.dataset.agentId;
      flow.innerHTML = card.lastFlow = markup;
      if (selected) Array.from(flow.querySelectorAll("button")).find(b=>b.dataset.agentId===selected)?.focus({preventScroll:true});
    }
  }
  // Store the viewed point in graph coordinates so a live update can replace
  // the two drawing layers without resetting the viewport.
  let mapView, mapResize;
  function attachMap(host, graphId, bounds) {
    mapResize?.disconnect();
    const canvas = host.querySelector(".live-graph-mini-canvas");
    const world = canvas?.querySelector(".live-graph-scroll-world");
    if (!world || !bounds.width || !bounds.height) return;
    if (mapView?.graphId !== graphId) mapView = {graphId, fit:true};
    const view = mapView;
    const layers = world.querySelectorAll(".langgraph-cells, .langgraph-nodes");
    const bar = document.createElement("div");
    bar.className = "map-controls";
    const action = (key, name, face) =>
      '<button type="button" data-map="'+key+'" title="'+name+'" aria-label="'+name+'">'+face+'</button>';
    bar.innerHTML = action("left","Pan left",icon("M20 12H4m7 7-7-7 7-7")) +
      action("right","Pan right",icon("M4 12h16m-7-7 7 7-7 7")) +
      '<span></span>'+action("out","Zoom out",icon("M5 12h14")) +
      action("actual","Actual size","100%") + action("in","Zoom in",icon("M5 12h14M12 5v14")) +
      action("fit","Fit graph","Fit") + action("expand","Expand graph",expand);
    canvas.tabIndex = 0;
    canvas.setAttribute("aria-label","Runtime graph. Drag to pan, scroll to zoom, or use arrow keys and plus or minus.");
    canvas.before(bar);
    const legend = world.querySelector(".live-runtime-map-legend");
    if (legend) canvas.after(legend);
    const tool = name => bar.querySelector('[data-map="'+name+'"]');
    const expanded = () => host.matches(":popover-open");
    function expandIcon() {
      const name = expanded() ? "Restore graph" : "Expand graph";
      tool("expand").innerHTML = expanded() ? restore : expand;
      tool("expand").setAttribute("aria-label", name);
      tool("expand").title = name;
    }
    tool("expand").hidden = !host.showPopover;
    if (host.showPopover) {
      host.ontoggle = () => {
        if (!expanded()) host.removeAttribute("popover");
        expandIcon();
      };
      expandIcon();
    }
    let width, height, zoom, drag, moved;
    function remember() {
      if (!canvas.clientWidth || !zoom) return;
      view.x = canvas.scrollWidth<=width ? bounds.width/2 : (canvas.scrollLeft+width/2) / zoom;
      view.y = canvas.scrollHeight<=height ? bounds.height/2 : (canvas.scrollTop+height/2) / zoom;
      tool("left").disabled = canvas.scrollLeft < 1;
      tool("right").disabled = canvas.scrollWidth-width-canvas.scrollLeft < 1;
    }
    function draw(factor, px, py) {
      if (!canvas.clientWidth) return;
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      const fit = Math.min(1, width/bounds.width, height/bounds.height);
      const x = px == null ? view.x : (canvas.scrollLeft+px-world.offsetLeft)/zoom;
      const y = py == null ? view.y : (canvas.scrollTop+py-world.offsetTop)/zoom;
      zoom = view.zoom = view.fit ? fit : Math.min(2,Math.max(fit,factor ?? view.zoom));
      canvas.dataset.liveGraphScale = zoom;
      world.style.width = Math.ceil(bounds.width*zoom)+"px";
      world.style.height = Math.ceil(bounds.height*zoom)+"px";
      world.style.top = Math.max(0,(height-bounds.height*zoom)/2)+"px";
      for (const layer of layers) layer.style.transform = "scale("+zoom+")";
      canvas.scrollLeft = view.fit ? 0 : x*zoom-(px ?? width/2);
      canvas.scrollTop = view.fit ? 0 : y*zoom-(py ?? height/2);
      tool("actual").textContent = Math.round(zoom*100)+"%";
      tool("in").disabled = zoom >= 2;
      tool("out").disabled = zoom <= fit;
      tool("fit").setAttribute("aria-pressed",String(view.fit));
      remember();
    }
    function change(key) {
      if (key==="expand") {
        if (!host.popover) host.popover = "auto";
        return host.togglePopover();
      }
      if (key==="left" || key==="right") {
        canvas.scrollLeft += (key==="left" ? -1 : 1)*width*.65;
        return remember();
      }
      view.fit = key==="fit";
      draw(key==="actual" ? 1 : zoom*(key==="in" ? 1.25 : .8));
    }
    bar.onclick = e => {
      const key = e.target.closest("button")?.dataset.map;
      if (key) change(key);
    };
    canvas.addEventListener("wheel", e => {
      if (!e.deltaY || e.shiftKey || Math.abs(e.deltaX)>Math.abs(e.deltaY)) return;
      const delta = e.deltaMode ? e.deltaY*16 : e.deltaY;
      if (delta>0 && tool("out").disabled) return;
      e.preventDefault();
      const rect = canvas.getBoundingClientRect();
      view.fit = false;
      draw(zoom * Math.exp(-Math.max(-180, Math.min(180,delta))*.0025),
        e.clientX-rect.left-canvas.clientLeft,e.clientY-rect.top-canvas.clientTop);
    }, {passive:false});
    canvas.onkeydown = e => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const key = ({"+":"in","=":"in","-":"out","0":"fit"})[e.key];
      if (key) {e.preventDefault();change(key);}
    };
    canvas.onscroll = remember;
    canvas.onpointerdown = e => {
      moved = false;
      if (e.pointerType==="touch" || e.button>1 || e.target.closest("button")) return;
      if (e.target===canvas && (e.offsetX>=width || e.offsetY>=height)) return;
      drag = {id:e.pointerId,x:e.clientX,y:e.clientY,left:canvas.scrollLeft,top:canvas.scrollTop};
      canvas.setPointerCapture(e.pointerId);
    };
    canvas.onpointermove = e => {
      if (drag?.id !== e.pointerId) return;
      if (!moved && Math.hypot(e.clientX-drag.x,e.clientY-drag.y)<3) return;
      moved = true;
      canvas.scrollTo(drag.left+drag.x-e.clientX,drag.top+drag.y-e.clientY);
    };
    canvas.onlostpointercapture = () => {drag=null;};
    canvas.onclick = e => {if (moved && e.detail) e.stopPropagation();};
    mapResize = new ResizeObserver(()=>draw());
    mapResize.observe(canvas);
    draw();
  }
  window.AX4LABLiveWorkflow = {render, attachMap};
})();
