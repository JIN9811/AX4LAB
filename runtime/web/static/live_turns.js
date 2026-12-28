// One journal per Live scope. The browser stores IDs only. Reconnect is a read.
(() => {
  "use strict";
  const base = "/api/planning/chat";
  const uid = () => [...crypto.getRandomValues(new Uint8Array(16))].map(n => n.toString(16).padStart(2,"0")).join("");
  const documentHidden = () => typeof document !== "undefined" && document.hidden;
  const terminal = status => ["answered","failed","cancelled"].includes(status);
  const key = (scope, savedId) => "ax4lab.turns.v1." + JSON.stringify([
    scope.session_id, scope.run_id, scope.route_revision, savedId || ""
  ]);
  function connect(scope, {savedId, temporary, fresh, change, warning}) {
    let storage, thread;
    try {
      storage = temporary ? sessionStorage : localStorage;
      thread = !fresh && storage.getItem(key(scope, savedId));
    } catch { /* A private window can still use a session in memory. */ }
    function remember(id) {
      try { storage?.setItem(key(scope, id), thread); } catch { /* Storage unavailable. */ }
    }
    if (!thread) { thread = uid(); remember(savedId); }
    const waiting = new Map(), current = new Map();
    let cursor = 0, flight = null, timer, closed = false, more = false;

    async function request(path, data) {
      const res = await fetch(base + path, {
        mode:"same-origin", redirect:"error", cache:"no-store",
        ...(data && {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)})
      });
      const body = await res.json();
      if (!res.ok) throw Object.assign(new Error(typeof body.detail === "string"
        ? body.detail : "The conversation request was not accepted."), {status:res.status});
      return body;
    }

    function notify(row) {
      if (closed) return;
      const prior = current.get(row.turn_id);
      if (prior && (terminal(prior.status) || (prior.status === row.status &&
          (!row.trace || row.trace.revision === prior.revision)))) return;
      const pending = waiting.get(row.client_turn_id);
      // Do not keep an entire planning snapshot, file or settings proposal in the journal client.
      current.set(row.turn_id, {status:row.status, target:row.target, revision:row.trace?.revision});
      if (pending && terminal(row.status)) {
        waiting.delete(row.client_turn_id);
        if (row.status === "answered") pending.resolve(row);
        else pending.reject(Object.assign(new Error(row.error?.detail ||
          (row.status === "cancelled" ? "Request cancelled." : "Request failed.")), {status:row.error?.status}));
      }
      if (pending?.inputs && row.result?.ok && !row.result.duplicate) row = {...row,inputs:pending.inputs};
      change(row, !!pending);
    }

    async function catchUp() {
      do {
        more = false;
        const page = await request("/threads/" + encodeURIComponent(thread) + "/events?after=" + cursor);
        if (closed) return;
        const latest = new Map();
        for (const event of page.events) {
          if (event.thread_id === thread && event.seq > cursor) latest.set(event.turn_id, event);
        }
        // Skip intermediate states when a page already includes the final receipt.
        for (const row of latest.values()) {
          if (closed) return;
          if (terminal(current.get(row.turn_id)?.status)) continue;
          if (!terminal(row.status)) { notify(row); continue; }
          try {
            notify({timestamp:row.timestamp, ...await request("/turns/" + encodeURIComponent(row.turn_id))});
          } catch (err) {
            if (![404,410].includes(err.status)) throw err;
            notify({...row, status:"failed", error:{detail:"Temporary turn expired."}});
          }
        }
        // Snapshots never replace a terminal row, even if a response races a final event.
        if (!page.has_more) for (const row of page.active || []) {
          if (row.thread_id === thread && row.status === "running") notify(row);
        }
        cursor = page.next_cursor;
        if (page.has_more) more = true;
      } while (!closed && more);
      if (!closed) warning("");
    }
    function wake() {
      if (closed) return;
      if (flight) { more = true; return flight; }
      clearTimeout(timer);
      let retry = false;
      flight = catchUp().catch(error => {
        retry = true;
        if (!closed) warning(error.status === 403 ? "This conversation belongs to another browser session." :
          "Reconnecting to conversation…");
      }).finally(() => {
        flight = null;
        if (!closed && (retry || waiting.size || [...current.values()].some(v => !terminal(v.status))))
          timer = setTimeout(wake, retry ? 3000 : documentHidden() ? 1800 : 550);
      });
      return flight;
    }
    const ready = wake();

    async function submit(target, payload, clientId=uid()) {
      await ready;
      if (closed) throw Error("The active conversation changed.");
      if (waiting.has(clientId)) return waiting.get(clientId).promise;
      let resolve, reject;
      const promise = new Promise((ok, fail) => {resolve = ok; reject = fail;});
      waiting.set(clientId, {resolve, reject, promise,
        inputs:target==="operation" ? payload.arguments : undefined});
      request("/turns", {...scope, thread_id:thread, client_turn_id:clientId, target, payload}).then(async row => {
        if (closed || !waiting.has(clientId)) return;
        // The same reviewed action can return an already completed turn.
        if (terminal(row.status)) {
          const result = await request("/turns/" + encodeURIComponent(row.turn_id));
          if (terminal(current.get(row.turn_id)?.status)) {
            waiting.delete(clientId);
            if (result.status === "answered") resolve(result);
            else reject(new Error(result.error?.detail || "Request failed."));
          } else notify(result);
        } else notify(row);
        wake();
      }).catch(async err => {
        // If the acknowledgement was lost, look for the original client ID. Never repost an action.
        if (!err.status || err.status >= 500) await wake();
        if (waiting.has(clientId)) {
          waiting.delete(clientId);
          reject(err.status ? err : Error("Delivery unconfirmed. Check Harness before resending."));
        }
      });
      return promise;
    }

    return {
      ready, wake, submit, remember,
      cancel: async id => {await request("/turns/" + encodeURIComponent(id) + "/cancel", {}); wake();},
      close() {
        closed = true;
        clearTimeout(timer);
        for (const task of waiting.values()) task.reject(Error("The active conversation changed."));
        waiting.clear();
      }
    };
  }
  if (typeof module !== "undefined") module.exports = {connect};
  else window.LiveTurns = {connect};
})();
