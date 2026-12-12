// Presentation only. Runtime decisions and command handlers stay in runtime_ide.js.
(() => {
  const root = document.getElementById("ide-workbench");
  if (!root) return;
  const one = selector => root.querySelector(selector);
  const all = selector => [...root.querySelectorAll(selector)];
  const byId = id => document.getElementById(id);
  const titles = {
    explorer: "Graph Explorer", modules: "Module Library", inspector: "Node Inspector",
    checks: "Checks", versions: "Version History", tools: "Graph tools", settings: "Graph settings",
  };
  const side = one(".wb-side");
  const rail = one(".wb-rail");
  const pin = one("[data-pin]");
  const fold = one("[data-fold]");
  const tray = byId("wb-tray");
  const menus = all(".wb-menus details");
  let pane = "inspector";
  let lastPane = pane;

  function select(group, name) {
    for (const button of all("[data-" + group + "]")) {
      const selected = button.dataset[group] === name;
      const panel = byId(button.getAttribute("aria-controls"));
      button.setAttribute("aria-selected", String(selected));
      button.tabIndex = selected ? 0 : -1;
      panel.hidden = !selected;
      panel.setAttribute("aria-label", button.textContent.trim());
      panel.tabIndex = 0;
      if (selected) {
        const nav = button.parentElement;
        if (button.offsetLeft < nav.scrollLeft) nav.scrollLeft = button.offsetLeft;
        if (button.offsetLeft + button.offsetWidth > nav.scrollLeft + nav.clientWidth)
          nav.scrollLeft = button.offsetLeft + button.offsetWidth - nav.clientWidth;
      }
    }
  }

  function collapse(value) {
    tray.hidden = value;
    fold.setAttribute("aria-expanded", String(!value));
    root.classList.toggle("wb-folded", value);
  }

  function dock(name) {
    collapse(false);
    select("dock", name);
    if (name === "tasks") byId("ide-task-panel").open = true;
    if (name === "detail") byId("dock-detail").scrollTop = 0;
  }

  function showPane(name) {
    if (name) lastPane = name;
    pane = name;
    side.hidden = !name;
    root.classList.toggle("wb-wide", !name);
    for (const button of rail.querySelectorAll("button"))
      button.setAttribute("aria-pressed", String(button.dataset.pane === name));
    for (const view of all("[data-view]")) view.hidden = view.dataset.view !== name;
    byId("wb-side-title").textContent = titles[name] || "";
    if (name === "versions") byId("ide-versions-btn").click();
    if (name === "tools" && activeGraph) renderMiniMap(activeGraph, graphViewBounds(activeGraph));
    if (name === "settings") one(".runtime-ide-json-drawer").open = true;
  }

  function inspect(section, automatic = false) {
    if (automatic && pin.getAttribute("aria-pressed") === "true" && pane !== "inspector") return;
    if (pane !== "inspector") showPane("inspector");
    if (section) select("section", section);
  }

  function dismissMenu(except) {
    for (const menu of menus) if (menu !== except) menu.open = false;
  }

  root.addEventListener("click", event => {
    const target = event.target.closest("button");
    const menu = event.target.closest(".wb-menus details");
    dismissMenu(target ? null : menu);
    if (!target) return;
    const {pane: name, section, dock: tab, showDock} = target.dataset;
    if (name) showPane(rail.contains(target) && name === pane ? "" : name);
    if (section) select("section", section);
    if (tab || showDock) dock(tab || showDock);
    if (target === fold) collapse(!tray.hidden);
    if (target === pin) pin.setAttribute("aria-pressed", String(pin.getAttribute("aria-pressed") !== "true"));
    if (target.hasAttribute("data-launcher")) {
      showPane("checks");
      const drawer = byId("ide-run-launcher-drawer");
      drawer.open = true;
      drawer.scrollIntoView({block:"start"});
      byId("ide-run-mode").focus();
    }
    if (target.hasAttribute("data-json")) byId("ide-settings-btn").click();
    if (target.hasAttribute("data-dismiss")) {
      byId("wb-message").textContent = "";
      byId("ide-control-feedback").textContent = "";
    }
    if (target.hasAttribute("data-close-side")) {
      showPane("");
      (one('.wb-rail [data-pane="' + lastPane + '"]') || one(".wb-rail button")).focus();
    }
    if (menu && document.activeElement === target) menu.querySelector("summary").focus();
  });

  root.addEventListener("keydown", event => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const menu = event.target.closest(".wb-menus details");
    if (event.key === "Escape" && menus.some(item => item.open)) {
      menus.find(item => item.open).querySelector("summary").focus();
      dismissMenu();
      return;
    }
    if (menu && ["ArrowDown", "ArrowUp"].includes(event.key)) {
      event.preventDefault();
      dismissMenu(menu);
      menu.open = true;
      const items = [...menu.querySelectorAll("button:enabled")].filter(b => b.offsetWidth);
      const current = items.indexOf(event.target);
      const index = current < 0 ? (event.key === "ArrowDown" ? 0 : -1) : current + (event.key === "ArrowDown" ? 1 : -1);
      items.at(index % items.length)?.focus();
      return;
    }
    if (event.target.getAttribute("role") !== "tab") return;
    const tabs = [...event.target.parentElement.querySelectorAll('[role="tab"]')];
    const index = tabs.indexOf(event.target);
    const destinations = {ArrowLeft:index-1, ArrowRight:(index+1)%tabs.length, Home:0, End:tabs.length-1};
    if (Object.hasOwn(destinations, event.key)) {
      event.preventDefault();
      const next = tabs.at(destinations[event.key]);
      if (next !== event.target) next.click();
      if (next.isConnected) next.focus();
      else one('#ide-graph-tabs [aria-selected="true"]')?.focus();
    } else if (event.key === "Delete" && event.target.hasAttribute("data-graph-tab")) {
      event.target.querySelector("[data-close-graph-tab]")?.click();
      one('#ide-graph-tabs [aria-selected="true"]')?.focus();
    }
  });
  root.addEventListener("focusin", event => dismissMenu(event.target.closest(".wb-menus details")));

  // Mirror existing validation evidence, not a second readiness calculation.
  const checks = byId("ide-activation-checklist");
  new MutationObserver(() => {
    const list = byId("wb-evidence");
    const rows = [...checks.querySelectorAll(".runtime-activation-step")];
    list.replaceChildren(...rows.map(step => {
      const row = document.createElement("div");
      const state = ["ok","error","warn"].find(key => step.classList.contains(key)) || "idle";
      row.className = state;
      row.textContent = step.querySelector("strong").textContent;
      const value = document.createElement("span");
      value.textContent = {ok:"Passed",error:"Failed",warn:"Review",idle:"Pending"}[state];
      row.append(value);
      row.title = step.querySelector("small")?.textContent || "";
      return row;
    }));
    if (!rows.length) list.textContent = checks.textContent || "No evidence";
  }).observe(checks, {childList:true});

  function node(item, graph) {
    const target = graph?.transitions?.[item?.stage];
    const info = byId("wb-node-info");
    const fields = item ? {
      Stage: item.stage || item.id, Handler: item.handler,
      Next: graph?.nodes?.find(other => other.stage === target && target)?.label || target,
    } : {};
    info.replaceChildren();
    for (const [key, value] of Object.entries(fields)) {
      const dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = key;
      dd.textContent = value || "—";
      info.append(dt, dd);
    }
    if (!item) info.textContent = "Select a graph node to inspect it.";
  }

  function revision(tab, dirty) {
    const label = byId("wb-revision");
    const version = tab?.graph?.version || tab?.graphDigest?.slice(0,8);
    const kind = tab?.agentReview ? "Review" : dirty ? "Draft" : tab?.kind === "main" ? "Main" : tab?.kind;
    label.textContent = [kind, version].filter(Boolean).join(" · ");
    label.title = tab?.graphDigest || label.textContent;
    label.classList.toggle("changed", !!dirty);
    if (tab?.kind === "packages") {
      if (["inspector","versions","settings","checks"].includes(pane)) showPane("explorer");
    } else if (tab?.kind === "bridges") {
      if (["versions","settings","checks"].includes(pane)) showPane("inspector");
    } else if (pane === "versions" && !byId("ide-version-panel").open) {
      byId("ide-versions-btn").click();
    }
    const active = one('#ide-graph-tabs [aria-selected="true"]');
    if (active) active.scrollIntoView({block:"nearest", inline:"nearest"});
  }

  let timer;
  function message(kind, title, details) {
    const text = byId("wb-message");
    clearTimeout(timer);
    text.dataset.kind = kind;
    const unsafe = /traceback|token|secret|password|api[_ -]?key|<[^>]+>/i.test(details);
    text.textContent = title + (unsafe ? " · Check the current configuration." : details ? " · " + details : "");
    text.title = text.textContent;
    if (!["warn","error"].includes(kind))
      timer = setTimeout(() => { text.textContent = ""; }, 3200);
  }

  function timeline(points, events, selected) {
    if (!points.length) return "";
    const span = points.at(-1).offset;
    const lanes = new Map();
    for (const {index, offset} of points) {
      const event = events[index];
      const label = eventNode(event)?.label || eventStage(event) || event.agent || "Runtime";
      const hint = escapeHtml(label + " · " + eventTypeName(event) + " · " + eventTimestamp(event));
      if (!lanes.has(label)) lanes.set(label, []);
      lanes.get(label).push(`<button type="button" data-event-index="${index}" title="${hint}"
        aria-label="${hint}" aria-pressed="${index === selected}" class="${eventSeverity(event)}"
        style="left:${span ? 100 * offset / span : 0}%"></button>`);
    }
    const format = ms => {
      const digits = span < 10000 ? 2 : 0;
      const seconds = Number((ms / 1000).toFixed(digits));
      return Math.floor(seconds / 60) + ":" + (seconds % 60).toFixed(digits).padStart(digits ? 5 : 2,"0");
    };
    const ticks = (span ? [0,1,2,3,4] : [0]).map(i => "<span>" + format(span*i/4) + "</span>");
    return `<div class="wb-tracks">
      <small>Event offsets</small><div class="wb-axis">${ticks.join("")}</div>
      ${[...lanes].map(([label,marks]) => `<strong title="${escapeHtml(label)}">${escapeHtml(label)}</strong>
        <div class="wb-lane">${marks.join("")}</div>`).join("")}
    </div>`;
  }

  function approvals(count) {
    const button = one('[data-dock="approvals"]');
    if (count) button.dataset.count = String(count);
    else delete button.dataset.count;
    button.setAttribute("aria-label", "Approvals" + (count ? " · " + count + " pending" : ""));
  }

  select("section","overview");
  dock("timeline");
  showPane(matchMedia("(max-width: 900px)").matches ? "" : "inspector");
  const runId = id => { byId("wb-run-id").textContent = id; };
  window.AX4LABWorkbench = {showPane, dock, inspect, node, revision, timeline, message, approvals, runId};
})();
