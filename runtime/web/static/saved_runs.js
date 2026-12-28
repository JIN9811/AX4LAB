(() => {
  "use strict";
  const box = document.getElementById("saved-runs");
  if (!box) return;
  const view = key => document.getElementById("sr-" + key);
  const list = view("list"), action = view("action"), checks = view("checks");
  const base = "/api/saved-runs";
  const url = rid => base + "/" + encodeURIComponent(rid);
  let generation = 0, posting = false;
  const message = (text, error = false) => {
    view("message").textContent = text;
    view("message").classList.toggle("sr-error", error);
  };
  async function request(path, body) {
    const options = {cache: "no-store"};
    if (body !== undefined) Object.assign(options, {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
    });
    const response = await fetch(path, options);
    const result = await response.json();
    if (!response.ok || result.ok === false) {
      const reason = result.detail || result.message;
      throw Error(typeof reason === "string" ? reason : "Check the run status before trying again.");
    }
    return result;
  }
  const time = value => new Date(value * 1000).toLocaleString("en-GB", {
    month:"short", day:"numeric", year:"numeric", hour:"2-digit", minute:"2-digit", hour12:false
  });
  function field(name, value, target = "fields") {
    if (value == null || value === "") return;
    const term = document.createElement("dt"), entry = document.createElement("dd");
    term.textContent = name;
    entry.textContent = value;
    view(target).append(term, entry);
  }
  function reset() {
    view("return-checks")?.remove();
    for (const el of box.querySelectorAll("input")) el.checked = false;
    for (const id of ["card", "next", "devices", "prepare-note", "load", "pan-note", "checks", "action"]) {
      view(id).hidden = true;
    }
    action.onclick = checks.onchange = view("load").onclick = null;
    action.disabled = false;
    action.classList.remove("sr-motion");
    message("");
  }
  function button(label, fn) {
    action.textContent = label;
    action.hidden = false;
    action.onclick = fn;
  }
  function explain(title, text) {
    view("next").hidden = false;
    view("next-title").textContent = title;
    view("note").textContent = text;
  }
  async function submit(fn) {
    if (posting) return;
    posting = true;
    const controls = [...box.querySelectorAll("button, input, select")];
    controls.forEach(el => el.disabled = true);
    try {
      await fn();
    } catch (err) {
      reset();
      message(err.message + " Refresh to check the current state.", true);
    } finally {
      posting = false;
      controls.forEach(el => el.disabled = false);
    }
  }
  function reviewHold(row, incident, seq, side) {
    if (side !== undefined && !["left", "right"].includes(side)) {
      message("Controller recovery scope changed. Refresh the run.", true);
      return;
    }
    const panel = document.createElement("div");
    panel.id = "sr-return-checks";
    const flags = [
      "Both arms are empty.",
      side ? `The ${side} arm is independently supported through torque loss.` :
        "Both arms are independently supported through torque loss.",
      "People and hands are clear of both arms.",
      "I am attending at the cell.",
      side ? `Allow the Manipulation Agent to turn torque off, clear the fault and restore the measured HOLD on the ${side} arm only.` :
        "Allow the Manipulation Agent to turn both torques off, clear the fault and restore the measured HOLD only."
    ].map(text => {
      const label = document.createElement("label"), input = document.createElement("input");
      input.type = "checkbox";
      label.append(input, text);
      panel.append(label);
      return input;
    });
    checks.after(panel);
    explain("Controller recovery", side
      ? `The ${side === "left" ? "right" : "left"} arm stays in HOLD. This does not start specimen pickup or disposal.`
      : "Supports stay in place. This does not start specimen pickup or disposal.");
    action.classList.add("sr-motion");
    const current = () => seq === generation && box.open && list.value === row.run_id &&
      panel.isConnected && flags.every(input => input.checked);
    action.disabled = true;
    panel.onchange = () => action.disabled = !current();
    button("Submit to Manipulation Agent", () => submit(async () => {
      if (!current()) throw Error("Review the current controller incident.");
      message("Manipulation Agent reviewing the controller…");
      const result = await request(url(row.run_id) + "/hold-review", {
        version:row.version, incident, empty:true, support:true, hands:true, attending:true, restore_hold:true
      });
      if (!result.ok || result.run_id !== row.run_id || !result.result?.hold_verified)
        throw Error("Check the controller result before continuing.");
      reset();
      message("HOLD verified. Review the workcell separately before disposal.");
    }));
  }
  function review(row) {
    checks.hidden = false;
    action.classList.add("sr-motion");
    button(row.continue_results ? "Start disposal & finish results" : "Start pickup & disposal", () => submit(async () => {
      if (!["path","bin","consent"].every(key => view(key).checked)) throw Error("Review the workcell.");
      message("Submitting one disposal request…");
      const result = await request("/api/runs/" + encodeURIComponent(row.run_id) + "/recovery/start-qm-disposal", {
        ...row.binding, arms_and_path_clear:true, platen_and_bin_ready:true, confirm_disposal:true,
        ...(row.continue_results ? {continue_results:true} : {})
      });
      if (!result.ok) throw Error("Check the saved run.");
      box.close();
      location.reload();
    }));
    action.disabled = true;
    checks.onchange = () => action.disabled = !["path","bin","consent"].every(key => view(key).checked);
    checks.scrollIntoView({block:"nearest"});
  }
  function reviewPickup(row, seq) {
    const {robot_run_id, placement_id} = row.recovery_binding;
    const panel = document.createElement("fieldset");
    panel.id = "sr-return-checks";
    const heading = document.createElement("legend");
    heading.textContent = "Confirm the workcell before retrying";
    panel.append(heading);
    const flags = [
      "The robot returned empty-handed. Both arms are ready.",
      "The specimen is at the pickup position on the lowered printer bed.",
      "The scale pan is empty.",
      "The UTM platen is empty and clear.",
      "People, hands and obstructions are clear of the robot and press.",
      "I authorize the reviewed transfer, compression and removal to the prepared disposal bin for this run."
    ].map(text => {
      const label = document.createElement("label"), input = document.createElement("input");
      input.type = "checkbox";
      label.append(input, text);
      panel.append(label);
      return input;
    });
    checks.after(panel);
    action.classList.add("sr-motion");
    const confirmed = () => seq === generation && box.open && list.value === row.run_id &&
      panel.isConnected && flags.every(input => input.checked);
    button("Retry pickup & resume run", () => submit(async () => {
      if (!confirmed()) throw Error("Review the current workcell.");
      message("Submitting one pickup retry…");
      const result = await request("/api/runs/" + encodeURIComponent(row.run_id) + "/recovery/retry-empty-return", {
        robot_run_id, placement_id, empty_return_confirmed:true, removal_confirmed:true, specimen_placed:true,
        empty_pan:true, clear_platen:true, hands_clear:true
      });
      if (result.ok !== true || result.run_id !== row.run_id || result.status !== "resuming")
        throw Error("Could not verify the selected run.");
      box.close();
      location.reload();
    }));
    action.disabled = true;
    panel.onchange = () => action.disabled = !confirmed();
    panel.scrollIntoView({block:"nearest"});
  }
  async function loadPrograms(row) {
    message("Loading missing programs. This may take several minutes…");
    const result = await request(url(row.run_id) + "/programs", {version:row.version});
    if (result.run_id !== row.run_id || result.version !== row.version || result.actuation_performed !== false)
      throw Error("Could not verify program status.");
  }
  async function programs(row, seq) {
    message("Checking programs…");
    const result = await request(url(row.run_id) + "/programs");
    if (seq !== generation) return;
    if (result.run_id !== row.run_id || result.version !== row.version) throw Error("Refresh to check the selected run.");
    message("");
    const report = result.programs, container = view("program-list");
    container.replaceChildren();
    view("devices").hidden = false;
    for (const [key,label] of Object.entries({model:"AI model", camera:"Camera", plc:"PLC", can:"CAN", platen:"UTM platen", robot:"Robot"})) {
      if (!report[key]) continue;
      const line = document.createElement("span");
      line.id = "sr-" + key;
      line.textContent = label + " · " + report[key].note;
      line.className = report[key].ready ? "sr-good" : "sr-warn";
      container.append(line);
    }
    const connected = report.robot?.connected;
    const waiting = connected ? Object.entries({workcell:"workcell",controller:"controller",planning:"MoveIt",
      tasks:"task console",vision:"grasp vision"}).filter(([key]) => !connected[key]).map(([,label]) => label) : [];
    view("service-note").textContent = waiting.length ? "Offline · " + waiting.join(", ") : "";
    if (Object.values(report).some(value => value.loadable)) {
      view("load").hidden = false;
      view("load").onclick = () => submit(async () => {
        await loadPrograms(row);
        await details();
      });
    }
    if (row.kind === "qm_result" && row.review_binding && result.ready) {
      button("Review completed test", () => submit(async () => {
        message("Checking the original test and its measurement file…");
        await request("/api/runs/" + encodeURIComponent(row.run_id) + "/recovery/retry-qm-result", {
          ...row.review_binding, confirm_review_only:true
        });
        box.close();
        location.reload();
      }));
    }
    if (row.kind === "qm_disposal") {
      if (report.robot?.next_action === "return_receipt_unverified")
        message("Robot return is unverified. The previous test result is preserved.");
      else if (report.robot?.next_action === "home_hold_unverified")
        message("HOME and HOLD are unverified. The experiment is paused at the saved step.");
      else if (row.binding && row.robot_ready && result.ready) button("Review disposal", () => review(row));
      else if (row.held && row.binding && row.robot_ready === false && /^[a-f0-9]{64}$/.test(report.robot?.incident || ""))
        button("Review controller HOLD", () => reviewHold(row, report.robot.incident, seq, report.robot.reset_side));
      else if (report.robot?.next_action === "controller_offline")
        message("Controller offline. The experiment is paused at the saved step.");
      else message("Waiting for the robot and its services to become ready.");
    }
    if (row.kind === "return_review" && row.held === true && row.recovery_binding) {
      const valid = ["robot_run_id", "placement_id"].every(key =>
        typeof row.recovery_binding[key] === "string" && /^[a-f0-9]{32}$/.test(row.recovery_binding[key]));
      if (valid && row.robot_ready === true && result.ready === true)
        button("Review pickup retry", () => reviewPickup(row, seq));
      else message("Refresh after the controller and support programs are ready to recheck the pickup.");
    }
  }
  async function details() {
    const seq = ++generation, id = list.value;
    reset();
    view("link").href = "/replay?run_id=" + encodeURIComponent(id);
    view("link").textContent = "View run ↗";
    message("Checking the saved record…");
    try {
      const row = await request(url(id));
      if (seq !== generation) return;
      if (id !== row.run_id) throw Error("The selected run changed. Refresh the list.");
      message("");
      view("card").hidden = false;
      view("step").textContent = row.label;
      view("badge").textContent = row.held ? "Paused" : row.can_restore ? "Saved" : "In use";
      view("id").textContent = id;
      view("fields").replaceChildren();
      field("Saved", time(Number(list.selectedOptions[0].dataset.time)));
      field("Mode", row.mode.toUpperCase());
      field("Cycle", row.total_cycles ? row.cycle + " of " + row.total_cycles : row.cycle);
      field("Specimen", row.specimen_id);
      field("Test", row.test_no);
      field("Robot task", row.task_id && (row.task_id + " · v" + row.revision));
      if (row.progress) {
        field("Last completed", row.progress.last_completed);
        field(row.progress.partial_tail ? "Last readable operation" : "Latest operation", row.progress.operation);
        field("Run record", row.progress.status);
        field("Device record", row.progress.workcell_status);
      }
      if (row.followup) {
        field("Server checks", row.followup.checks);
        field("Last check", time(row.followup.checked_at));
        for (const [owner, facts] of Object.entries(row.followup.owners || {})) {
          field(owner.replace(/_agent$/, ""), facts.next_action || facts.status);
        }
      }
      if (row.kind === "interrupted") {
        view("badge").textContent = "Interrupted";
        explain("Check the original operation",
          row.progress?.partial_tail ? "The last log entry was cut short. Only earlier records can be shown." : row.progress?.reconciled ? "The device recorded completion before the run closed. The original result is preserved." : "The last receipt is shown above. The device may still be working. No commands have been repeated.");
        return;
      }
      if (!row.held && !row.can_restore) {
        explain("Live is occupied", "Restore is available when Live is idle. The current session will be preserved.");
        return;
      }
      if (row.kind === "qm_disposal")
        explain("Compression complete", row.continue_results
          ? "Pick up and discard the tested specimen. After the camera confirms the platen is clear, finish the planned results. Printing stays on hold."
          : "Next step · Pick up the tested specimen from the UTM and discard it.");
      else if (row.kind === "qm_result")
        explain("Review the existing measurement", "Check the original CSV and capture the test screen. Compression and robot motion stay on hold.");
      else if (row.kind === "return_review" && row.held === true && row.mode === "live" && row.recovery_binding)
        explain("Robot returned without a specimen", "Review the pickup position before restarting. The same experiment can continue through weighing, compression and disposal as approved.");
      else if (row.held) {
        const standard = ["queue","equipment_selection","printer_wait","checkpoint"].includes(row.kind);
        explain("Restored in Live", standard ? "Use Resume in Live to review and continue the original run." :
          "Use the matching recovery procedure for this stage. The original operation is still on hold.");
        button("Back to Live", () => box.close());
      } else explain("Restore to Live", "The original experiment and cycle settings will open for review.");
      if (row.held && row.mode === "live") await programs(row, seq);
      if (seq !== generation || !row.can_restore) return;
      view("prepare-note").hidden = row.mode !== "live";
      view("prepare").checked = row.mode === "live";
      view("pan-note").hidden = row.kind !== "printer_wait";
      button("Restore paused", () => submit(async () => {
        message("Restoring the selected run…");
        const result = await request(url(id) + "/restore", {
          version:row.version, empty_pan_confirmed:row.kind === "printer_wait" && view("pan").checked
        });
        if (result.ok !== true || result.run_id !== id || result.actuation_performed !== false)
          throw Error("Unable to verify restoration.");
        if (view("prepare").checked) {
          try {
            await loadPrograms(row);
          } catch (err) {
            sessionStorage.setItem("ax4lab.prepareError", "Run restored. " + err.message);
          }
        }
        sessionStorage.setItem("ax4lab.restored", id);
        location.reload();
      }));
    } catch (err) {
      if (seq === generation) message(err.message, true);
    }
  }
  async function refresh(prefer) {
    const seq = ++generation;
    reset();
    list.replaceChildren();
    view("selector").hidden = true;
    view("link").href = "/replay";
    view("link").textContent = "Run archive ↗";
    message("Looking for saved runs…");
    try {
      const data = await request(base);
      if (seq !== generation) return;
      if (!data.items.length) {
        message("No unused checkpoints. Open the archive to view experiment history.");
        return;
      }
      for (const item of data.items) {
        const option = new Option(item.run_id + " · " + item.label, item.run_id);
        option.dataset.time = item.saved;
        list.add(option);
      }
      const selected = prefer || data.current;
      if (data.items.some(item => item.run_id === selected)) list.value = selected;
      view("selector").hidden = data.items.length === 1;
      await details();
      const error = sessionStorage.getItem("ax4lab.prepareError");
      sessionStorage.removeItem("ax4lab.prepareError");
      if (error && seq + 1 === generation) message(error, true);
    } catch (err) {
      if (seq === generation) message(err.message, true);
    }
  }
  // One bounded owner snapshot while this dialog is visible. Never probe a device here.
  let observer = 0, timer = 0;
  async function updateDevices() {
    clearTimeout(timer);
    const id = ++observer;
    const section = view("recovery");
    if (!section || !box.open) return;
    try {
      const data = await request("/api/runtime/device-recovery");
      if (id !== observer || !box.open) return;
      const {restart, connections, calibration, robots} = data;
      const lines = view("observations");
      lines.replaceChildren();
      const row = (key, text) => field(key, text, "observations");
      const label = state => ({
        observing:"Monitoring", reconnecting:"Reconnecting", running:"Printing",
        complete:"Print finished", review_required:"Review needed", recovered:"Reconnected", held:"Held"
      }[state] || state);
      const marker = restart?.status;
      view("watch").textContent = label(marker) || (data.observing ? "Monitoring" : "");
      view("watch").className = ["review_required", "reconnecting"].includes(marker) ? "sr-warn" : "sr-good";
      view("owner").textContent = restart?.run_id || data.run_id || "";
      for (const item of restart?.printers || []) {
        const progress = Number.isFinite(item.progress_percent) ? " · " + Math.round(item.progress_percent) + "%" : "";
        row(item.printer, item.specimen_id + " · " + label(item.status) + progress);
      }
      for (const [name, value] of Object.entries(connections || {})) {
        row(name, label(value.status) + " · " + value.retries + (value.retries === 1 ? " retry" : " retries"));
      }
      for (const [key, value] of Object.entries(robots || {})) {
        row(key === "mtc_execution" ? "Transfer" : "Removal", label(value.status) + " · " + value.attempts + (value.attempts === 1 ? " check" : " checks"));
      }
      for (const [name, item] of Object.entries(calibration?.printers || {})) {
        if (item.samples) row(name + " ETA", item.duration_factor.toFixed(2) + "× slicer · " + item.samples + (item.samples === 1 ? " sample" : " samples"));
      }
      const {scale, utm} = calibration || {};
      if (scale) row("Scale", scale.mass_g.toFixed(3) + " g net · " + scale.tare_offset_g.toFixed(3) + " g tare");
      if (utm) row("UTM · " + utm.test_no, utm.offset_kgf.toFixed(3) + " kgf zero" +
        (Number.isFinite(utm.load_above_zero_kgf) ? " · " + utm.load_above_zero_kgf.toFixed(3) + " kgf relative" : ""));
      if (restart?.restored) row("Next", "Review in Live before resuming.");
      section.hidden = !lines.childElementCount && !marker && !data.observing;
      if (!section.hidden) timer = setTimeout(updateDevices, 5000);
    } catch {
      if (id === observer) section.hidden = true;
    }
  }
  function open(id) {
    const popover = document.getElementById("live-run-details");
    if (popover?.matches(":popover-open")) popover.hidePopover();
    box.showModal();
    updateDevices();
    refresh(id);
  }
  list.onchange = details;
  view("refresh").onclick = () => { updateDevices(); refresh(list.value); };
  view("close").onclick = () => box.close();
  box.oncancel = event => { if (posting) event.preventDefault(); };
  box.onclose = () => {
    ++generation; ++observer; clearTimeout(timer); reset();
    if (view("recovery")) view("recovery").hidden = true;
  };
  document.querySelectorAll("[data-open-saved-runs]").forEach(el => el.onclick = () => open());
  const restored = sessionStorage.getItem("ax4lab.restored");
  if (restored) {
    sessionStorage.removeItem("ax4lab.restored");
    open(restored);
  }
})();
