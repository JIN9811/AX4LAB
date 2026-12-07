// Stage events invalidate the view. Only the backend can establish approval and completion.
(() => {
  const panel = document.getElementById("disconnected-run-trace");
  if (!panel) return;
  const content = panel.querySelector("[data-trace-content]");
  const status = panel.querySelector("[data-trace-status]");
  const url = panel.dataset.traceUrl;
  const run = panel.dataset.run;
  let stream;
  let active;
  let queued = false;
  let submitting = false;
  let uncertainDigest = null;
  const feedback = panel.querySelector("[data-trace-feedback]");

  function notify(message) {
    feedback.hidden = !message;
    feedback.textContent = message;
  }

  async function refresh() {
    if (!panel.open || document.hidden) return;
    if (active) {
      queued = true;
      return;
    }
    const request = new AbortController();
    active = request;
    try {
      const response = await fetch(url, {signal: request.signal, cache: "no-store"});
      if (!response.ok) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.detail === "Wrong run" ? "The active run has changed. Reload this page."
          : `Trace unavailable (HTTP ${response.status}).`);
      }
      const html = await response.text();
      if (request.signal.aborted) return;
      // This same-origin fragment is rendered by the autoescaped run-trace template.
      const expanded = new Set(Array.from(content.querySelectorAll("details[open]"), item => item.dataset.traceDetail));
      const focus = document.activeElement?.closest("summary")?.parentElement?.dataset.traceDetail;
      const draft = content.querySelector("form[data-mass-resume]");
      const editing = draft?.contains(document.activeElement) ? document.activeElement : null;
      content.innerHTML = html;
      const updated = content.querySelector("form[data-mass-resume]");
      // Keep input only for the same approved route and the same CAS attempt.
      if (updated && draft && updated.dataset.digest === draft.dataset.digest &&
          updated.dataset.attempt === draft.dataset.attempt) {
        updated.replaceWith(draft);
      }
      if (uncertainDigest && content.querySelector("[data-completed-route]")?.dataset.completedRoute === uncertainDigest) {
        notify("Completion confirmed from stored stage receipts.");
        uncertainDigest = null;
      }
      const submit = content.querySelector("form[data-mass-resume] button[type=submit]");
      if (submit) submit.disabled = submitting || Boolean(uncertainDigest);
      for (const item of content.querySelectorAll("details[data-trace-detail]")) {
        item.open = expanded.has(item.dataset.traceDetail);
        if (focus && item.dataset.traceDetail === focus) item.querySelector("summary").focus({preventScroll: true});
      }
      if (editing?.isConnected) editing.focus({preventScroll: true});
      status.textContent = stream && stream.readyState === EventSource.OPEN ? "" : "Snapshot loaded.";
    } catch (error) {
      if (request.signal.aborted) return;
      content.replaceChildren();
      status.textContent = `${error.message} Refresh to retry.`;
    } finally {
      if (active === request) {
        active = null;
        if (queued) {
          queued = false;
          refresh();
        }
      }
    }
  }

  function disconnect() {
    stream?.close();
    stream = null;
    active?.abort();
    active = null;
    queued = false;
  }

  function connect() {
    if (!panel.open || document.hidden) return disconnect();
    if (stream) return;
    refresh();
    if (!window.EventSource) return;
    stream = new EventSource("/api/events/stream");
    stream.addEventListener("update", event => {
      let data;
      try { data = JSON.parse(event.data); } catch { return; }
      const type = data.event_type || data.type || "";
      if (type === "stream.connected" || (data.run_id === run && type.startsWith("lab."))) refresh();
    });
    stream.onerror = () => { status.textContent = "Live updates interrupted. Refresh for the latest snapshot."; };
  }

  content.addEventListener("submit", async event => {
    const form = event.target;
    if (!form.matches("form[data-mass-resume]")) return;
    event.preventDefault();
    if (submitting || uncertainDigest) return;
    const fields = new FormData(form);
    const readings = name => {
      const parts = fields.get(name).split(",").map(part => part.trim());
      if (parts.some(part => !part || !Number.isFinite(Number(part)))) throw new Error("Enter comma-separated numbers.");
      return parts.map(Number);
    };
    let mass;
    try {
      mass = {run_id: run, specimen_id: form.dataset.specimen, cycle: Number(form.dataset.cycle),
        unit: fields.get("unit"), tare: readings("tare"), gross: readings("gross")};
    } catch (error) {
      form.querySelector("[data-resume-status]").textContent = error.message;
      return;
    }
    submitting = true;
    form.querySelector("button[type=submit]").disabled = true;
    notify("Submitting corrected mass…");
    try {
      const response = await fetch(form.action, {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({digest: form.dataset.digest, mass_attempt: Number(form.dataset.attempt), mass})});
      if (!response.ok) throw new Error((await response.json()).detail || "Submission could not be confirmed.");
      notify("Correction submitted. Check the recorded stage outcome below.");
    } catch (error) {
      uncertainDigest = form.dataset.digest;
      notify(`${error.message} Refresh the trace to check the outcome before another submission.`);
    } finally {
      submitting = false;
      refresh();
    }
  });
  panel.querySelector("[data-trace-refresh]").addEventListener("click", () => {
    if (!submitting) {
      uncertainDigest = null;
      notify("");
    }
    refresh();
  });
  panel.addEventListener("toggle", connect);
  document.addEventListener("visibilitychange", connect);
  window.addEventListener("pagehide", disconnect);
  window.addEventListener("pageshow", connect);
  connect();
})();
