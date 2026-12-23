// Display only: the library owns the route, the device registry owns display names.
(() => {
  "use strict";
  const icons = {
    scale: "M4 25h24v4H4ZM16 25V14M6 14h20l3-6H3ZM12 21h8",
    printer: "M5 28V5h22v23H5ZM5 10h22M13 10v4l3 3 3-3v-4M9 25h14M12 25v-5h8v5M8 7.5h1",
    robot: "M3 28h17M6 28v-4h11v4M8 24l-2-7a4 4 0 0 1 1-4l9-8a4 4 0 0 1 6 1l4 7-4 2-4-5-5 7 2 7M26 13l2 4-1 4M22 15l1 4 2 2M9 16h1M18 8h1",
    utm: "M4 28h24M7 28V5h18v23M4 9h24M16 9v6M12 15h8M10 24h12M13 24v-5h6v5M5 5h22",
    removal: "M4 19v8h24v-8M10 22h12M8 7l7-3 7 3-7 3-7-3Zm0 0v8l7 3 7-3V7M15 10v8M26 5v9m-2-2 2 2 2-2",
    next: "M2 16h27m-5-5 5 5-5 5",
    expand: "M8 12l8 8 8-8"
  };

  function node(tag, cls, text) {
    const el = document.createElement(tag);
    el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  }
  function icon(name) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    const path = document.createElementNS(svg.namespaceURI, "path");
    svg.setAttribute("viewBox", "0 0 32 32");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "wc-" + name);
    path.setAttribute("d", icons[name]);
    svg.append(path);
    return svg;
  }

  function routeSteps(stages, ctx) {
    const {devices, workcell: cell} = ctx;
    const has = reason => cell.reasons.includes(reason);
    const steps = [];
    const moving = stages.includes("manipulation");
    const testing = stages.includes("equipment");
    if (stages.includes("specimen") || moving) {
      const assigned = devices.printer || cell.routes.length;
      const check = !cell.routes.length || has("NO_VERIFIED_PICKUP");
      const sites = cell.routes.map(r => r.source.replaceAll("_", " ") + (r.occupied ? " (reserved)" : ""));
      steps.push({key:"printer", title:moving ? "Pickup" : "Print",
        status:!assigned ? "Not assigned" : !moving ? "Profile selected" :
          has("PICKUP_OCCUPIED") ? "Pickup reserved" : check ? "Not verified" : "Pickup verified",
        warning:!assigned || (moving && (check || has("PICKUP_OCCUPIED"))),
        description:!moving ? "Review the printer assignment before printing." :
          sites.length ? "Pickup: " + sites.join(" / ") : "Assign and verify a pickup station in the printer workspace."});
    }
    if (moving) {
      const mismatch = has("ROBOT_PROFILE_MISMATCH");
      const pinned = has("CHECK_TRANSFER_REVISION_AND_FIT");
      steps.push({key:"robot", title:"Transfer",
        status:!devices.robot ? "Not assigned" : mismatch ? "Profile mismatch" : pinned ? "Check task & fit" : "Verify placement",
        warning:!devices.robot || mismatch || pinned,
        description:(!devices.robot ? "Select a robot. " : mismatch ? "The saved policy uses a different robot. " : "") +
          (pinned ? "Match the pickup station, task revision and specimen size. Use the CAS scale for net mass. " : "") +
          "Verify placement on the platen."});
      if (pinned) steps.push({key:"scale", title:"Weigh", name:"CAS MWII Plus", status:"Net mass",
        description:"MAN records the empty pan and loaded readings. Analysis uses the verified difference."});
    }
    if (testing) {
      const held = has("FIXTURE_RESERVED");
      steps.push({key:"utm", title:"Test",
        status:!devices.utm ? "Not assigned" : held ? "Platen reserved" : "Profile selected",
        warning:!devices.utm || held,
        description:!devices.utm ? "Select a test machine." : held ? "The platen is reserved." :
          "Confirm trial parameters and the equipment preflight before testing."});
    }
    if (moving && testing) {
      const unsupported = cell.clearance?.status === "unsupported" || has("RS_CLEARANCE_TASK_REQUIRED");
      steps.push({key:"removal", title:"Removal", name:"UTM platen",
        status:has("RS_CLEARANCE_TASK_REQUIRED") ? "Review in Live" : unsupported ? "Not supported" : "Verify clearance", warning:unsupported,
        description:has("RS_CLEARANCE_TASK_REQUIRED") ? "Check the saved RS removal task in Live before scheduling repeat tests." :
          unsupported ? "No automatic removal for this setup. Unattended repetition is unavailable." :
          "A removal task and a fresh empty-platen check are required."});
    }
    return steps;
  }

  function render(host, stages, ctx) {
    host.hidden = true;
    host.replaceChildren();
    if (!ctx.workcell) return;
    const steps = routeSteps(stages, ctx);
    if (!steps.length) return;

    const heading = node("div", "wc-heading");
    heading.append(node("strong", "", "Workcell"), node("span", "", "Planned route"));
    const row = node("div", "wc-flow");
    const detail = node("div", "wc-detail");
    detail.id = "workcell-detail";
    detail.hidden = true;
    const names = {};
    const fleet = node("div", "wc-fleet");
    let expanded;
    for (const step of steps) {
      if (row.childElementCount) row.append(icon("next"));
      const button = node("button", "wc-step");
      button.type = "button";
      button.setAttribute("aria-expanded", "false");
      button.setAttribute("aria-controls", detail.id);
      const copy = node("span", "wc-copy");
      const name = node("strong", "", step.name || ctx.devices[step.key] || "Unassigned");
      names[step.key] = name;
      copy.append(node("span", "wc-title", step.title), name,
        node("span", step.warning ? "wc-alert" : "wc-state", step.status));
      button.append(icon(step.key), copy, icon("expand"));
      button.onclick = () => {
        expanded?.setAttribute("aria-expanded", "false");
        detail.hidden = expanded === button;
        expanded = detail.hidden ? null : button;
        if (expanded) {
          button.setAttribute("aria-expanded", "true");
          detail.replaceChildren(node("strong", "", step.title), node("span", "", step.description));
          if (step.key === "printer") detail.append(fleet);
        }
      };
      row.append(button);
    }
    host.append(heading, row, detail);
    host.hidden = false;

    // Never block loading, launch or approval on the optional label lookup.
    if (!ctx.device_revision) return;
    fetch(names.scale ? "/api/experiment/devices/capabilities" : "/api/experiment/devices", {cache:"no-store", mode:"same-origin", redirect:"error",
      signal:AbortSignal.timeout(5000)}).then(res => res.ok ? res.json() : null).then(view => {
      if (!view || !row.isConnected) return;
      if (view.revision !== ctx.device_revision) {
        host.replaceChildren(node("div", "wc-alert", "Devices changed. Reload experiments to review the route."));
        return;
      }
      if (names.scale && window.AXExperimentDevices?.summary) {
        heading.lastChild.textContent = window.AXExperimentDevices.summary(view);
        if (names.removal) {
          const task = view.clearance?.task;
          names.removal.nextElementSibling.textContent = task ? "Review v" + task.revision :
            view.clearance?.candidate ? "Saved only" : "No verified task";
        }
      }
      for (const [key, group] of Object.entries(view.roles)) {
        if (!names[key]) continue;
        const match = group.options.find(o => o.profile_id === ctx.devices[key]);
        if (match?.label) names[key].textContent = match.label;
        if (key !== "printer") continue;
        if (group.policy === "auto") names.printer.textContent = "Automatic selection";
        for (const item of group.options) {
          const state = item.read_only ? "Read only" : !item.enabled ? "Disabled" :
            group.policy === "fixed" && group.selected === item.profile_id ? "Selected" :
            group.policy === "auto" && group.allowed.includes(item.profile_id) ? "In pool" : "Not selected";
          const profile = window.AXPrinterFleet;
          const label = profile ? profile.printerName(item, group.options) : item.label;
          const target = node("a", "", label + " · " + state);
          target.href = profile ? profile.workspace(item.profile_id) : "/printer";
          target.target = "_blank";
          target.rel = "noopener";
          fleet.append(target);
        }
      }
    }).catch(() => { /* Keep the exact identifiers in the experiment snapshot. */ });
  }
  window.AXWorkcellRoute = {render};
})();
