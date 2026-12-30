/* B601 profile editor and live controls. All device access stays on the LeRobot bridge. */
const B601Panel = (() => {
  const profileId = "rebot_b601_rs";
  const sides = ["left", "right"];
  const labels = ["Left", "Right"];
  const joints = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_yaw", "wrist_roll", "gripper"];
  const cameras = [["Front", "front"], ["Left wrist", "wrist"], ["Right wrist", "wrist"]];
  const byId = id => document.getElementById(id);
  const sideKey = i => sides[i] + "_arm_config";
  const cameraHost = (config, i) => i ? config.robot[sideKey(i - 1)] : config.robot;
  const cameraAt = (config, i) => cameraHost(config, i)?.cameras?.[cameras[i][1]];
  const defaultCamera = i => ({
    type: "intelrealsense", serial_number_or_name: "", width: i ? 640 : 896, height: i ? 480 : 504,
    fps: 30, use_rgb: true, use_depth: true, depth_min_m: i ? 0.07 : 0.5, depth_max_m: i ? 0.5 : 1.5,
  });

  function readFrame(text) {
    // A tail may end in the middle of the next print. Never mix adjacent frames.
    const block = String(text || "").split(/NAME\s*\|\s*SENT/).reverse()
      .find(frame => /Teleop loop time:/.test(frame)) || "";
    const rate = block.match(/Teleop loop time:\s*([\d.]+)ms\s*\(([\d.]+) Hz\)/);
    const values = new Map();
    for (const [, key, num] of block.matchAll(/(\w+)\.pos\s*\|\s*(-?[\d.]+)/g)) {
      if (Number.isFinite(Number(num))) values.set(key, Number(num));
    }
    return { rate:rate && rate[2], ms:rate && rate[1], values };
  }

  function summary(config) {
    const roles = cameras.filter((_, i) => cameraAt(config, i)).map(([role]) => role);
    const ports = sides.map((_, i) => config.robot[sideKey(i)]?.port || "auto");
    return [config.teleop.swap_arms ? "Crossed" : "Direct", ports.join(" / "),
      roles.length ? roles.join(" + ") : "No assigned cameras", (config.fps || 30) + " FPS"].join(" · ");
  }

  function mount(api) {
    const editor = byId("lerobot-rebot-config");
    const hardware = byId("b601-hardware");
    const live = byId("b601-teleop");
    const saveRow = byId("b601-save-row");
    const note = byId("b601-editor-note");
    const routers = [...document.querySelectorAll("[data-b601-routing]")];
    let selected = false, saved, pending = false, writable = false, session, timer, polling = false;
    const disabledCameras = new Map();
    for (const router of routers) {
      router.innerHTML = `
        <div class="b601-heading">
          <h3>Leader routing <span class="b601-badge"></span></h3>
          <button type="button" class="btn b601-swap">⇄ &nbsp; Swap arms</button>
        </div>
        <div class="b601-routes">${labels.map((label, i) => `<div>
          <span>${label} leader</span><span aria-hidden="true">→</span><strong></strong>
        </div>`).join("")}</div>
        <div class="hint b601-route-note" role="status"></div>`;
      const button = router.querySelector(".b601-swap");
      button.addEventListener("click", swap);
    }
    const arms = byId("b601-arm-fields");
    arms.innerHTML = labels.map((label, i) => `<div>
      <div class="b601-heading"><strong>${label} side</strong><span class="hint" data-ports></span></div>
      <label>Star Arm · USB port<input data-arm="${i}" data-device="teleop" list="b601-leader-ports" placeholder="auto" spellcheck="false"></label>
      <label>B601 · SocketCAN<input data-arm="${i}" data-device="robot" placeholder="auto" spellcheck="false"></label>
    </div>`).join("");
    const cameraFields = byId("b601-camera-fields");
    cameraFields.innerHTML = cameras.map(([name], i) => `<section data-slot="${i}">
      <div class="b601-heading"><strong>${name}</strong>
        <label class="checkbox-line"><input type="checkbox" data-enable aria-label="Enable ${name} camera">Enabled</label>
      </div>
      <fieldset aria-label="${name} camera">
        <label>Device serial<input type="text" data-property="serial_number_or_name" list="b601-camera-serials" spellcheck="false"></label>
        <div class="b601-sizes">${["width","height","fps"].map((key, k) => `<label>${["Width","Height","FPS"][k]}
          <input type="number" min="1" data-property="${key}"></label>`).join("")}</div>
        <div class="b601-streams">
          <label class="checkbox-line"><input type="checkbox" data-property="use_rgb">RGB</label>
          <label class="checkbox-line"><input type="checkbox" data-property="use_depth">Depth</label>
        </div>
        <div class="b601-range">
          <label>Min depth (m)<input type="number" step="0.01" min="0" data-property="depth_min_m"></label>
          <label>Max depth (m)<input type="number" step="0.01" min="0" data-property="depth_max_m"></label>
        </div>
      </fieldset>
    </section>`).join("");
    const commands = byId("b601-commands");
    commands.innerHTML = labels.map((label, i) => `<div class="b601-axis-row"><strong>${label}</strong>
      ${joints.map((joint, j) => `<div title="${joint.replaceAll("_"," ")}"><span>${j === 6 ? "Gripper" : "J" + (j + 1)}</span>
        <output data-axis="${sides[i]}_${joint}">—</output></div>`).join("")}</div>`).join("");
    const outputs = [...commands.querySelectorAll("output")];

    function read() {
      const config = JSON.parse(editor.value);
      if (!config.robot || !config.teleop) throw new Error("Missing robot or teleop");
      return config;
    }
    function write(config) {
      editor.value = JSON.stringify(config, null, 2);
      editor.dispatchEvent(new Event("input", {bubbles:true}));
    }
    function paintForm() {
      if (!selected) return;
      let config;
      try { config = read(); }
      catch {
        note.textContent = "Check the advanced configuration before editing devices.";
        arms.hidden = cameraFields.hidden = true;
        return;
      }
      note.textContent = "Save to use device changes on the next start. Automatic ports follow the paired USB sockets and CAN adapters.";
      arms.hidden = cameraFields.hidden = false;
      const inputs = arms.querySelectorAll("input");
      for (const input of inputs) {
        const value = config[input.dataset.device][sideKey(input.dataset.arm)]?.port || "auto";
        input.title = value;
        if (input.value !== value) input.value = value;
      }
      let count = 0;
      for (const slot of cameraFields.children) {
        const i = Number(slot.dataset.slot);
        const active = cameraAt(config, i);
        const camera = active || disabledCameras.get(i) || defaultCamera(i);
        const custom = camera.type !== "intelrealsense";
        count += Number(Boolean(active));
        const toggle = slot.querySelector("[data-enable]");
        toggle.checked = !!active;
        toggle.disabled = custom;
        slot.querySelector("fieldset").disabled = !active || custom;
        for (const input of slot.querySelectorAll("[data-property]")) {
          const key = input.dataset.property;
          if (input.type === "checkbox") input.checked = camera[key] ?? (key === "use_rgb");
          else if (input.value !== String(camera[key] ?? "")) input.value = camera[key] ?? "";
          if (key.startsWith("depth_")) input.disabled = !camera.use_depth;
        }
      }
      byId("b601-camera-summary").textContent = count + " of 3 assigned";
      const rates = new Set(cameras.map((_, i) => cameraAt(config, i)?.fps).filter(Boolean));
      const cameraRate = byId("lerobot-camera-fps-input");
      cameraRate.value = rates.size === 1 ? String([...rates][0]) : "";
      cameraRate.placeholder = rates.size > 1 ? "Mixed" : "No cameras";
      cameraRate.disabled = rates.size === 0;
      api.fps.value = String(config.fps ?? 30);
      api.display.checked = !!config.display_data;
    }
    function edit(mutate) {
      if (!selected) return;
      let config;
      try { config = read(); } catch { return; }
      for (let i = 0; i < 2; i++) {
        config.robot[sideKey(i)] ??= {motor_family:"rs", can_adapter:"socketcan", port:"auto"};
        config.teleop[sideKey(i)] ??= {port:"auto"};
      }
      mutate(config);
      write(config);
      byId("b601-save-status").textContent = "Unsaved changes";
    }
    editor.addEventListener("input", () => {
      paintForm();
      if (selected) byId("b601-save-status").textContent = "Unsaved changes";
    });
    byId("b601-save").addEventListener("click", () => byId("btn-lerobot-save-profile").click());
    byId("b601-scan-ports").addEventListener("click", () => byId("btn-lerobot-find-ports").click());
    byId("b601-auto-ports").addEventListener("click", () => edit(c => {
      for (const i of [0,1]) c.robot[sideKey(i)].port = c.teleop[sideKey(i)].port = "auto";
    }));
    arms.addEventListener("change", ({target:t}) => edit(c => {
      c[t.dataset.device][sideKey(t.dataset.arm)].port = t.value.trim() || "auto";
    }));
    api.fps.addEventListener("change", () => edit(c => { c.fps = Number(api.fps.value); }));
    byId("lerobot-camera-fps-input").addEventListener("change", ({target}) => {
      if (!selected || !target.value || !target.validity.valid) return;
      edit(c => cameras.forEach((_, i) => {
        const camera = cameraAt(c, i);
        if (camera?.type === "intelrealsense") camera.fps = Number(target.value);
      }));
    });
    api.display.addEventListener("change", () => edit(c => { c.display_data = api.display.checked; }));
    cameraFields.addEventListener("change", ({target:t}) => edit(c => {
      const i = Number(t.closest("[data-slot]").dataset.slot);
      const host = cameraHost(c, i);
      const key = cameras[i][1];
      if (t.hasAttribute("data-enable")) {
        if (!t.checked) {
          disabledCameras.set(i, host.cameras[key]);
          delete host.cameras[key];
        } else {
          host.cameras ??= {};
          host.cameras[key] = disabledCameras.get(i) || defaultCamera(i);
        }
      } else {
        cameraAt(c, i)[t.dataset.property] = t.type === "checkbox" ? t.checked :
          t.type === "number" ? Number(t.value) : t.value.trim();
      }
    }));

    function paintRouting(message) {
      const crossed = !!saved?.config?.teleop?.swap_arms;
      const running = api.active(session);
      for (const router of routers) {
        router.querySelector(".b601-badge").textContent = crossed ? "Crossed" : "Direct";
        router.querySelectorAll(".b601-routes strong").forEach((node, i) => {
          node.textContent = labels[crossed ? 1 - i : i] + " arm + gripper";
        });
        const button = router.querySelector("button");
        button.disabled = pending || !writable;
        button.title = "Switch to " + (crossed ? "direct" : "crossed") + " control";
        router.querySelector(".b601-route-note").textContent = message || (!writable
          ? "Save the dual-leader profile to enable switching."
          : running ? "Swaps both arms and grippers during live teleoperation. Camera assignments stay fixed."
          : "Saves the pairing for the next teleoperation or recording.");
      }
    }
    async function swap() {
      if (pending || !selected || !writable) return;
      const requested = !saved.config.teleop.swap_arms;
      pending = true;
      paintRouting("Updating pairing…");
      let message;
      try {
        // Only publish the saved profile's routing flag, never a pending port or camera edit.
        const fresh = await api.load();
        const settings = fresh.rebot_native_settings?.[profileId];
        if (!settings?.config?.teleop || !selected) throw new Error("Refresh the profile to switch arms.");
        settings.config.teleop.swap_arms = requested;
        const result = await api.save(profileId, settings, fresh.selected_observation_pipeline_id);
        if (!result?.ok) throw new Error(result?.message || result?.error || "Pairing was not saved.");
        saved = result.rebot_native_settings?.[profileId] || settings;
        api.syncRoute(profileId, saved);
      } catch (error) {
        message = error.message;
      } finally {
        pending = false;
        if (selected) paintRouting(message);
      }
    }

    function paintSession(data) {
      const previous = api.active(session);
      session = data;
      const running = api.active(session);
      if (running !== previous) paintRouting();
      const status = byId("b601-loop-status");
      const frame = readFrame(running ? session.log_tail : "");
      status.dataset.live = String(running && !!frame.rate);
      status.textContent = [data?.status || "Idle", frame.rate && frame.rate + " Hz", frame.ms && frame.ms + " ms"].filter(Boolean).join(" · ");
      commands.hidden = !frame.values.size;
      byId("b601-monitor-title").textContent = commands.hidden ? "Teleop status" : "Follower commands · degrees";
      for (const output of outputs) {
        const value = frame.values.get(output.dataset.axis)?.toFixed(1) ?? "—";
        if (output.textContent !== value) output.textContent = value;
      }
      const action = byId("lerobot-teleop-action-status");
      if (data?.session_id && (action.classList.contains("idle") || action.dataset.b601 === "true")) {
        action.textContent = [data.session_id, data.status, data.pid && "PID " + data.pid].filter(Boolean).join(" · ");
        action.dataset.b601 = "true";
      }
    }
    function schedule() {
      clearTimeout(timer);
      if (!selected || !api.active(session)) return;
      timer = setTimeout(poll, session.status === "STOPPING" ? 400 : 1200);
    }
    async function poll() {
      if (polling || !selected || !api.active(session)) return;
      if ((document.hidden || !live.getClientRects().length) && session.status !== "STOPPING") return schedule();
      polling = true;
      const current = session;
      try {
        const result = await api.status(current);
        if (!selected || current !== session) return;
        if (result.session_id !== current.session_id || !result.status) throw new Error("Status missing");
        paintSession(result);
        if (current.status !== result.status) api.sessionResult(result);
      } catch {
        if (selected && current === session) {
          const status = byId("b601-loop-status");
          status.dataset.live = "false";
          status.textContent = "Status unavailable · Retrying";
        }
      } finally {
        polling = false;
        schedule();
      }
    }
    return {
      render(settings, sessions, ports) {
        selected = api.selected() === profileId;
        hardware.hidden = live.hidden = saveRow.hidden = !selected;
        if (!selected) {
          clearTimeout(timer);
          const action = byId("lerobot-teleop-action-status");
          if (action.dataset.b601) {
            action.textContent = "Waiting for teleoperation action.";
            delete action.dataset.b601;
          }
          return;
        }
        saved = settings;
        writable = !!saved?.config?.teleop;
        arms.querySelectorAll("[data-ports]").forEach((node, i) => {
          const pair = ports?.[sides[i]];
          node.textContent = pair ? ["leader", "follower"].map(role =>
            pair[role].split("/").pop() + (pair[role + "_present"] ? "" : " missing")).join(" · ") : ports?.message || "";
        });
        paintForm();
        paintSession(sessions.findLast(s => s.profile_id === profileId && s.workflow === "teleoperate" && s.mode === "live"));
        paintRouting();
        schedule();
      },
      sessionResult(result) {
        if (!selected || result.profile_id !== profileId || result.workflow !== "teleoperate" || result.mode !== "live" || !result.session_id) return;
        paintSession(result);
        schedule();
      }
    };
  }
  return {mount, readFrame, summary};
})();
