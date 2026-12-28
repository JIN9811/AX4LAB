/* Read-only B601 monitor. Device samples are separate from experiment receipts. */
(function install(root) {
  "use strict";
  const sides = ["left", "right"];
  const fresh = (time, now) => Number.isFinite(time) && time >= now - 2 && time <= now + 1;
  const human = value => String(value || "").replaceAll("_"," ").toLowerCase().replace(/^./, c=>c.toUpperCase());
  const reading = (n, axis) => Number.isFinite(n) ? n.toFixed(2) + (axis < 6 ? "°" : " mm") : "—";

  function measure(packet) {
    const row = {time:packet?.timestamp};
    if (packet?.state !== "streaming") return row;
    for (const side of sides) {
      const arm = packet.arms?.[side];
      if (arm?.angles_rad?.length !== 6 || !arm.angles_rad.every(Number.isFinite)) continue;
      // Match LeRobot's single gripper channel (per-finger travel, not tip gap).
      const travel = arm.jaw_travel_m?.find(Number.isFinite);
      row[side] = arm.angles_rad.map(q=>q*180/Math.PI).concat(Number.isFinite(travel) ? travel*1000 : null);
    }
    return row;
  }

  function motion(status, mtc, now) {
    const backend = status?.backend;
    const connected = backend?.connected === true;
    const active = connected && mtc?.available && !mtc.unknown && fresh(mtc.timestamp,now);
    const running = active && mtc.busy;
    const tracking = active && mtc.specimen_tracking;
    const recovery = backend?.execution_recovery;
    return {
      controller:!backend ? "Unavailable" : !connected ? "Offline" : backend.recovery_required ? "Recovery required" :
        backend.ready ? "Ready" : "Connected",
      mode:connected ? human(backend.mode) : "",
      motion:running ? human(mtc.phase) : connected ? backend.busy ? "Busy" : "Idle" : "",
      arm:running ? human(mtc.assigned_side || mtc.side) : "",
      tracking:tracking ? human(tracking.state) : "",
      home:connected && typeof recovery?.home_hold === "boolean" ? recovery.home_hold ? "At HOME" : "Not held" : "",
    };
  }

  function camera(row, now) {
    if (!row) return "Unavailable";
    if (row.state !== "streaming") return human(row.state || row.mode);
    if (!fresh(row.last_frame_at, now)) return "Stale";
    return row.in_use ? "In use" : "Streaming";
  }

  function mount(panel, active) {
    const history = [];
    const field = (key, value) => {
      const el = panel.querySelector('[data-rs-value="'+key+'"]');
      if (el && el.textContent !== (value || "—")) el.textContent = value || "—";
    };
    function draw() {
      const select = panel.querySelector("[data-rs-axis]");
      if (!select) return;
      const axis = Number(select.value);
      const last = history.at(-1);
      const values = history.flatMap(sample=>sides.map(side=>sample[side]?.[axis])).filter(Number.isFinite);
      const min = Math.min(...values), max = Math.max(...values);
      const mid = (min+max)/2, span = Math.max(1,(max-min)*1.15);
      field("range",values.length ? reading(mid-span/2,axis)+" … "+reading(mid+span/2,axis) : "");
      const plot = panel.querySelector('[data-rs-value="plot"]');
      plot.hidden = values.length > 1 && history.length > 1;
      plot.textContent = values.length ? "Collecting samples" : "No measurements";
      for (const side of sides) {
        field(side,reading(last?.[side]?.[axis],axis));
        let path = "", prev;
        for (const sample of history) {
          const y = sample[side]?.[axis];
          if (!Number.isFinite(y)) { prev = null; continue; }
          const x = 300 - (last.time - sample.time) * 10;
          path += (prev && sample.time-prev<2 ? "L" : "M")+x.toFixed(1)+" "+(60-(y-mid)*120/span).toFixed(1);
          prev = sample.time;
        }
        panel.querySelector('[data-rs-trace="'+side+'"]').setAttribute("d", path);
      }
    }
    function joints(packet) {
      const row = measure(packet);
      const online = row.left || row.right;
      if (!online || row.time < history.at(-1)?.time) history.length = 0;
      if (online && row.time !== history.at(-1)?.time) history.push(row);
      while (history.length > 90 || history[0]?.time < row.time-30) history.shift();
      field("joints",online ? row.left && row.right ? "Streaming" : (row.left ? "Right at model HOME" : "Left at model HOME")
        : packet?.state === "stale" ? "Stale · model HOME" : "Offline · model HOME");
      field("sample",online ? new Date(row.time*1000).toLocaleTimeString("en-GB") : "");
      for (const side of sides) for (let i=0;i<7;i++) field(side+i,reading(row[side]?.[i],i));
      updatePose?.(row);
      draw();
    }
    const controller = new AbortController();
    const updatePose = root.ATRRobotTelemetryCards?.mountB601?.(
      panel.querySelector("[data-rs-pose]"),panel.querySelector("[data-rs-fit]"),controller.signal);
    const read = async path => {
      try {
        const response = await root.fetch("/api/manipulation/"+path, {cache:"no-store",
          signal:AbortSignal.any([controller.signal,AbortSignal.timeout(2000)])});
        return response.ok ? await response.json() : null;
      } catch { return null; }
    };
    const timers = new Set();
    const visible = () => !controller.signal.aborted && !root.document.hidden && active()
      && panel.querySelector("[data-rs-monitor]");
    function poll(selector, paths, paint, delay) {
      const tick = async () => {
        if (!visible()) return stop();
        if (panel.querySelector(selector)) {
          const data = await Promise.all(paths.map(read));
          if (!visible()) return stop();
          paint(...data,Date.now()/1000);
        }
        const timer = setTimeout(()=>{timers.delete(timer);tick();},delay);
        timers.add(timer);
      };
      tick();
    }
    function stop() {
      controller.abort();
      timers.forEach(clearTimeout);
      timers.clear();
      history.length = 0;
    }
    panel.addEventListener("change",event=>{
      if (event.target.matches("[data-rs-axis]")) draw();
    },{signal:controller.signal});
    poll("[data-rs-axis], [data-rs-value=joints]",["workcell/joints"],joints,450);
    poll("[data-rs-value=controller]",["status","mtc/status"],(status,mtc,now)=>{
      for(const [key,value] of Object.entries(motion(status,mtc,now))) field(key,value);
    },1300);
    poll("[data-rs-value=d555]",["grasp/cameras"],(data,now)=>{
      for(const id of ["d555","d405_left","d405_right"])
        field(id,camera(data?.available ? data.cameras?.[id] : null,now));
    },1800);
    return {stop,signal:controller.signal};
  }

  let subscription;
  function sync(panel, scope, active) {
    const mountPoint = panel?.querySelector("[data-rs-pose]") || panel?.querySelector("[data-rs-monitor]");
    if (mountPoint && subscription?.element === mountPoint && !subscription.signal.aborted && subscription.scope === scope) return;
    subscription?.stop();
    subscription = mountPoint && active() && !root.document.hidden ?
      {...mount(panel,active),element:mountPoint,scope} : null;
  }
  if (typeof module === "object" && module.exports) module.exports={measure,motion,camera,mount};
  else root.AX4LABRobotMonitor={sync,stop:()=>subscription?.stop()};
})(globalThis);
