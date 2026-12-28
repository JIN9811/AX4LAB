/* Recorded owner results are independent from the point-in-time LIVE renderer. */
(() => {
  "use strict";
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const number = (n, digits = 3) => Number.isFinite(n)
    ? n.toLocaleString("en-US", Math.abs(n) < 1 ? {maximumSignificantDigits:6} : {maximumFractionDigits:digits}) : "—";
  const value = (n, unit, digits) => Number.isFinite(n) ? number(n, digits) + " " + unit : "—";
  const pretty = name => name?.replaceAll("_", " ") || "—";
  const metricName = {
    energy_density_50pct_MJ_per_m3:"Energy density at 50% strain",
    specific_energy_absorption_J_per_g:"Specific energy absorption"
  };
  const modes = {live:"Live", test:"Test", simulator:"Simulation"};
  const clearance = {
    terminal_disposal:"Disposal recorded · UTM clear",
    clear:"UTM clear",
    simulated:"Simulated removal",
    unconfirmed:"Removal unconfirmed"
  };
  const parameters = v => [
    v?.cell_size_mm != null && "Cell " + value(v.cell_size_mm, "mm", 5),
    v?.wall_thickness_mm != null && "Wall " + value(v.wall_thickness_mm, "mm", 5)
  ].filter(Boolean).join(" · ");
  const stamp = iso => {
    const time = new Date(iso);
    return iso && Number.isFinite(time.getTime()) ? time.toLocaleString("en-GB", {
      year:"numeric", month:"short", day:"numeric", hour:"2-digit", minute:"2-digit", second:"2-digit",
      timeZoneName:"short"
    }) : "";
  };
  const stat = (label, primary, caption) => {
    const cell = el("div");
    cell.append(el("dt",label), el("dd",primary), el("dd",caption,"result-note"));
    return cell;
  };

  function render(content, data) {
    const {measurement:m, design, bo} = data;
    content.replaceChildren(el("p", data.run_id,"result-run"));
    if (data.cycle == null) {
      content.append(el("p","No cycle records are available for this run."));
      return;
    }
    const links = el("div",null,"study-links");
    const report = el("a","Run report ↗"), archive = el("a","Reproduction ZIP ↓");
    const path = "/api/review/" + encodeURIComponent(data.run_id) + "/";
    report.href = path + "report";
    report.target = "_blank";
    report.rel = "noopener noreferrer";
    archive.href = path + "reproduction.zip";
    archive.download = "";
    links.append(report,archive);
    content.append(links);
    const context = [stamp(data.recorded_at), data.later_than_replay && "Recorded after the last replay point"];
    content.append(el("p",context.filter(Boolean).join(" · "),"result-note"));
    if (data.preview_cycle != null && data.cycle === data.preview_cycle) {
      content.append(el("h3",data.specimen_id || "Next design"));
      content.append(el("p",[pretty(design?.geometry),parameters(design)].filter(Boolean).join(" · ")));
      content.append(el("p","Design preview · print not scheduled","result-note"));
      return;
    }
    const subject = el("section",null,"result-subject");
    subject.append(el("h3",m?.test_no || data.specimen_id || "Partial record"));
    if (m) subject.append(el("span",(modes[m.mode] || m.mode) + " equipment","result-mode"));
    content.append(subject);
    if (m?.test_no && data.specimen_id) content.append(el("p",data.specimen_id,"result-note"));
    if (m) {
      const metrics = el("dl",null,"result-measures");
      const metric = Object.hasOwn(metricName,m.metric) ? metricName[m.metric] : pretty(m.metric);
      metrics.append(stat(metric, value(m.score,m.unit.replace("m3","m³"),6), "Experiment objective"),
        stat("Specimen mass",value(m.mass_g,"g",4),
          m.mass_source==="cas_received_tare_corrected" ? "CAS · tare corrected" : pretty(m.mass_source)));
      if (m.peak_force_N != null) {
        const limit = m.peak_force_limit_mm;
        metrics.append(stat(limit != null ? "Peak through " + value(limit,"mm") : "Analysis peak",
          value(m.peak_force_N,"N",2), "At " + value(m.displacement_at_peak_mm,"mm")));
      }
      if (m.full_curve_peak_force_N != null) {
        metrics.append(stat("Full curve peak",value(m.full_curve_peak_force_N,"N",2),
          "At " + value(m.full_curve_displacement_at_peak_mm,"mm")));
      }
      content.append(metrics);
    } else {
      content.append(el("p","Measurement unavailable. The archive has no matching set of equipment, CSV and analysis records.","result-incomplete"));
    }
    const facts = el("dl",null,"result-facts");
    const row = (label, detail) => facts.append(el("dt",label),el("dd",detail));
    if (design) row("Design", [modes[design.mode] || design.mode, pretty(design.geometry),
      design.existing_specimen && "Supplied specimen", parameters(design)].filter(Boolean).join(" · "));
    if (m?.peak_force_limit_reached === false) row("Peak interval", "Target travel not reached");
    if (m?.energy_absorption_limit_reached === false) row("Absorbed energy","Target travel not reached");
    else if (m?.energy_absorption_50pct_mJ != null)
      row("Absorbed energy",value(m.energy_absorption_50pct_mJ,"mJ") + " · 50% strain · baseline corrected");
    if (m?.energy_absorption_mJ != null) row("Raw work",value(m.energy_absorption_mJ,"mJ")+" · full travel");
    if (m?.specific_energy_absorption_J_per_g != null && m.metric !== "specific_energy_absorption_J_per_g") {
      row("Specific energy",value(m.specific_energy_absorption_J_per_g,"J/g",6)
        + (m.energy_absorption_limit_mm != null ? " through " + value(m.energy_absorption_limit_mm,"mm") : ""));
    }
    row("Removal",clearance[data.clearance] || clearance.unconfirmed);
    const previewReady = Number.isInteger(data.preview_cycle) && data.preview_cycle === data.cycle + 1;
    if (bo) row("Optimization", [pretty(bo.phase), bo.proposal ? "Proposed " + (parameters(bo) || "next design")
      : previewReady ? "Next design ready · print not scheduled" : "No next design"].join(" · "));
    if (data.guardian) row("Guardian decision",pretty(data.guardian));
    content.append(facts);
    if (data.clear_frame && ["clear", "terminal_disposal"].includes(data.clearance)) {
      const frame = window.AX4LABReplayFiles.safeUrl(data.clear_frame.url);
      if (frame?.startsWith("/api/review/" + data.run_id + "/files/")) {
        const picture = el("figure", null, "result-clear-frame");
        const img = el("img");
        img.alt = "Verification 2 · UTM clear";
        img.src = frame;
        const link = el("a");
        link.href = frame;
        link.append(img);
        picture.append(link, el("figcaption",
          [img.alt, stamp(data.clear_frame.captured_at)].filter(Boolean).join(" · "), "result-note"));
        content.append(picture);
      }
    }
    if (m) {
      const file = el("div", null, "result-source");
      const url = window.AX4LABReplayFiles.safeUrl(m.csv_url);
      if (url && url.startsWith("/api/review/" + data.run_id + "/files/")) {
        const link = el("a","Download CSV");
        link.href = url;
        link.download = "";
        file.append(link);
      }
      file.append(el("code","SHA-256  " + m.csv_sha256));
      content.append(file);
    }
    const details = el("details",null,"result-stages");
    const stages = Object.entries(data.stages);
    const done = stages.filter(([,x]) => x.status === "completed").length;
    details.append(el("summary","Latest module records · " + done + " of " + stages.length + " completed"));
    const list = el("dl",null,"result-facts");
    for (const [name, s] of stages) {
      list.append(el("dt",name==="bo" ? "BO" : pretty(name)), el("dd",s.status +
        (s.attempts>1 ? " · " + s.attempts + " attempts" : "")));
    }
    details.append(list);
    details.open = done !== stages.length;
    content.append(details);
  }

  function attach(api) {
    const dialog = document.getElementById("replay-results");
    const content = document.getElementById("replay-results-content");
    const trigger = document.getElementById("replay-results-open");
    const picker = document.getElementById("replay-cycle");
    let run = "", revision = 0;
    function selectRun(id) {
      revision++;
      if (dialog.open) dialog.close();
      content.replaceChildren();
      picker.replaceChildren();
      picker.hidden = true;
      run = id;
      trigger.disabled = !run;
    }
    async function open(cycle) {
      if (!run) return;
      const token = ++revision;
      if (!dialog.open) dialog.showModal();
      picker.disabled = true;
      content.replaceChildren(el("p","Reading archived module results…"));
      content.scrollTop = 0;
      try {
        const query = cycle == null ? "" : "?cycle=" + encodeURIComponent(cycle);
        const data = await api(encodeURIComponent(run) + "/outcomes" + query);
        if (token !== revision || !dialog.open) return;
        if (!data.read_only || data.run_id !== run || (cycle != null && data.cycle !== Number(cycle))) {
          throw new Error("Archive selection changed");
        }
        const options = data.cycles.map(n => new Option("Cycle " + n,n));
        if (data.preview_cycle != null) options.push(new Option("Next design",data.preview_cycle));
        picker.replaceChildren(...options);
        picker.value = String(data.cycle);
        picker.hidden = !options.length;
        picker.disabled = options.length < 2;
        render(content,data);
      } catch {
        if (token !== revision || !dialog.open) return;
        picker.disabled = false;
        content.replaceChildren(el("p","Cycle results unavailable. The recorded timeline is still available."));
      }
    }
    trigger.addEventListener("click",()=>open());
    picker.addEventListener("change",()=>open(picker.value));
    document.getElementById("replay-results-close").addEventListener("click",()=>dialog.close());
    dialog.addEventListener("close",()=>{if (!dialog.open) revision++;});
    return {selectRun,open};
  }
  window.AX4LABOutcomes = Object.freeze({attach});
})();
