// B601 and Quest use the shared workcell. The OMX mirror has its own receiver.
(() => {
  const byId = id => document.getElementById("b601-" + id);
  const panel = byId("workcell");
  if (!panel) return;
  const api = "/api/manipulation";
  const message = byId("scene-message");
  const start = byId("scene-start");
  const actions = [...panel.querySelectorAll("[data-b601-isaac]")];
  let visible = false, busy = false, timer, reading, connected = false;
  let supportsIsaac = false;

  async function request(path, method = "GET") {
    const timeout = path.endsWith("/isaac-lab") ? 100000 : method === "GET" ? 6000 : 30000;
    const options = {cache: "no-store", method, signal: AbortSignal.timeout(timeout)};
    if (method === "POST") {
      options.headers = {"Content-Type":"application/json"};
      options.body = "{}";
    }
    const result = await fetch(api + path, options);
    const data = await result.json();
    if (!result.ok || data.success === false || data.ok === false)
      throw new Error(data.detail || data.message || "Workcell request failed. Check the service in Operations.");
    return data;
  }

  function status(name, text, ok) {
    const node = byId(name + "-status");
    node.textContent = text;
    node.dataset.connected = String(Boolean(ok));
  }

  function drawJoints(sample) {
    const box = byId("scene-joints");
    box.replaceChildren();
    const streaming = sample?.state === "streaming";
    status("joint", streaming ? "Streaming" : sample?.state === "stale" ? "Stale" : "No sample", streaming);
    if (!streaming) return;
    for (const side of ["left","right"]) {
      const arm = sample.arms?.[side];
      if (!arm) continue;
      const row = document.createElement("div");
      row.className = "b601-axis-row";
      const label = document.createElement("strong");
      label.textContent = side === "left" ? "Left" : "Right";
      row.append(label);
      arm.angles_rad.forEach((rad, i) => {
        const item = document.createElement("div");
        const key = document.createElement("span");
        key.textContent = "J" + (i + 1);
        item.append(key, (rad * 180 / Math.PI).toFixed(1) + "°");
        row.append(item);
      });
      box.append(row);
    }
  }

  function controls() {
    start.hidden = connected;
    start.disabled = busy;
    for (const button of actions) {
      button.disabled = busy || !supportsIsaac || (!connected && button.dataset.b601Isaac === "start");
    }
  }

  async function readStatus() {
    if (!connected) {
      const [catalog, health] = await Promise.all([request("/capabilities"), request("/services")]);
      supportsIsaac = catalog.services.some(s => s.id === "isaac" && s.actions?.includes("start"));
      connected = health.services.workcell?.connected === true;
      if (!connected) {
        status("scene", "Offline");
        status("isaac", health.services.isaac?.connected ? "Connected" : "Offline", health.services.isaac?.connected);
        status("moveit", health.services.planning?.connected ? "Connected" : "Offline", health.services.planning?.connected);
        drawJoints(null);
      }
    }
    if (connected) {
      const [world, joints] = await Promise.all([request("/workcell"), request("/workcell/joints").catch(() => null)]);
      status("scene", "Layout " + world.revision + " · Beds " + world.bed_revision, true);
      for (const name of ["isaac", "moveit"]) {
        const env = world.environments[name];
        const online = env.state === "connected";
        status(name, env.state === "pending" ? "Updating" : !online ? "Offline" :
          env.current && env.beds_current ? "In sync" : "Connected · syncing", online);
      }
      drawJoints(joints);
    }
    if (!busy && !message.dataset.action) {
      message.textContent = !supportsIsaac ? "Restart the AX4LAB server to enable Isaac Sim controls." :
        connected ? "Joint feedback comes from the shared workcell." : "Start the workcell to connect Isaac Sim.";
    }
  }

  function refresh() {
    clearTimeout(timer);
    if (reading) return reading;
    reading = readStatus().catch(error => {
      connected = false;
      for (const id of ["scene", "isaac", "moveit"]) status(id, "Unavailable");
      drawJoints(null);
      message.textContent = error.message;
    }).finally(() => {
      reading = null;
      controls();
      if (visible && !document.hidden) timer = setTimeout(refresh, connected ? 2000 : 8000);
    });
    return reading;
  }

  async function action(service, verb) {
    busy = true;
    controls();
    message.dataset.action = "1";
    const name = service === "isaac" ? "Isaac Sim" : "Workcell";
    message.textContent = name + " · Requesting " + verb + "…";
    try {
      await request("/services/" + service + "/" + verb, "POST");
      await reading;
      message.textContent = name + " · " + verb + " requested.";
      await refresh();
      delete message.dataset.action;
    } catch (error) {
      message.textContent = error.message;
    } finally {
      busy = false;
      controls();
    }
  }

  start.onclick = () => action("workcell", "start");
  for (const button of actions) button.onclick = () => action("isaac", button.dataset.b601Isaac);
  byId("scene-refresh").onclick = () => {
    delete message.dataset.action;
    return refresh();
  };
  const stageButtons = document.querySelectorAll("[data-b601-stage]");
  for (const button of stageButtons) button.onclick = async () => {
    const selected = document.getElementById("lerobot-profile-select");
    const profile = selected.value;
    const feedback = text => document.querySelectorAll("[data-b601-export-status]").forEach(node => {
      node.textContent = text;
    });
    stageButtons.forEach(node => { node.disabled = true; });
    feedback("Building the B601 USD stage…");
    try {
      const scene = await request("/workcell/isaac-lab", "POST");
      if (selected.value !== profile) {
        feedback("Scene exported. The profile changed, so the stage was not switched.");
        return;
      }
      const input = document.getElementById("isaac-synthetic-stage-path");
      input.value = scene.stage_path;
      input.dispatchEvent(new Event("change", {bubbles: true}));
      feedback("Stage selected · Layout " + scene.revision + " · Beds " + scene.bed_revision);
    } catch (error) {
      feedback(error.message);
    } finally {
      stageButtons.forEach(node => { node.disabled = false; });
    }
  };
  for (const button of document.querySelectorAll("[data-b601-export]")) {
    button.onclick = async () => {
      const feedback = button.parentElement.querySelector("[data-b601-export-status]") || message;
      button.disabled = true;
      try {
        const scene = await request("/workcell/scene");
        const link = document.createElement("a");
        link.href = URL.createObjectURL(new Blob([JSON.stringify(scene, null, 2)], {type:"application/json"}));
        link.download = "b601-layout-" + scene.revision + "-beds-" + (scene.bed_revision ?? 0) + ".json";
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        feedback.textContent = link.download;
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        button.disabled = false;
      }
    };
  }
  controls();
  function sync() {
    clearTimeout(timer);
    if (visible && !document.hidden) refresh();
  }
  new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    sync();
  }).observe(panel);
  document.addEventListener("visibilitychange", sync);
})();
