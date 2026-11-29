// Keep the file in this composer until Send and bind it to the displayed destination.
window.LiveChatAttachment = (() => {
  const input = document.getElementById("live-chat-file");
  const notice = document.getElementById("live-chat-file-status");
  const remove = document.getElementById("live-chat-file-remove");
  const pick = document.getElementById("live-chat-file-pick");
  const chip = document.getElementById("live-chat-file-chip");
  const name = document.getElementById("live-chat-file-name");
  const meta = document.getElementById("live-chat-file-meta");
  const thumbnail = document.getElementById("live-file-thumb");
  const feedback = document.getElementById("live-chat-file-feedback");
  const label = pick?.querySelector(".composer-attach-label");
  const ko = document.documentElement.lang.startsWith("ko");
  const copy = (korean, english) => ko ? korean : english;
  const pickerLabel = copy("사진 및 파일 추가", "Add photos & files");
  if (label) label.textContent = pickerLabel;
  pick?.setAttribute("aria-label", pickerLabel);
  let previewFile = null;
  let previewUrl = "";

  // Only preview the selected local blob. A session change or removal releases its URL.
  function updateThumbnail(file) {
    if (!thumbnail || file === previewFile) return;
    thumbnail.hidden = true;
    thumbnail.removeAttribute("src");
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewFile = file;
    previewUrl = file ? URL.createObjectURL(file) : "";
    if (previewUrl) thumbnail.src = previewUrl;
  }
  thumbnail?.addEventListener("load", () => {
    thumbnail.hidden = !previewUrl || thumbnail.currentSrc !== previewUrl;
  });
  let current = null;
  let selected = null;

  function clear() {
    selected = null;
    if (input) input.value = "";
    show();
  }

  function problem() {
    if (!current?.options.available) return current?.options.reason || "Waiting for the Live session.";
    if (!selected) return "";
    if (selected.scope !== current.scope) return "Session or model changed. Remove the file and select it again.";
    const format = current.options.formats[selected.extension];
    if (!format) return copy("이 모델이 지원하지 않는 형식입니다.", "This model does not support this file type.");
    if (!selected.file.size) return copy("빈 파일입니다.", "The file is empty.");
    if (selected.file.size > format.max_bytes) {
      const limit = format.max_bytes >= 1048576 ? `${format.max_bytes / 1048576} MiB` : `${format.max_bytes / 1024} KiB`;
      return copy(`최대 ${limit}까지 첨부할 수 있습니다.`, `The file limit is ${limit}.`);
    }
    return "";
  }

  function show() {
    if (!input) return;
    const options = current?.options;
    const formats = options?.formats || {};
    const busy = selected?.phase === "reading" || selected?.phase === "sending";
    input.disabled = !options?.available || busy;
    input.accept = Object.keys(formats).join(",");
    const error = problem();
    if (!pick) {
      remove.hidden = !selected;
      notice.textContent = error || (selected ? selected.file.name : "");
      return;
    }
    pick.disabled = input.disabled;
    pick.title = error && !options?.available ? error : `${pickerLabel} (${input.accept})`;
    remove.disabled = busy;
    chip.hidden = !selected;
    const file = selected?.file;
    const ext = selected?.extension || "";
    const filename = file?.name || "";
    name.textContent = filename;
    name.title = filename;
    chip.dataset.kind = formats[ext]?.mime_type?.startsWith("image/") ? "image" : "document";
    updateThumbnail(!error && file?.type === formats[ext]?.mime_type && chip.dataset.kind === "image" ? file : null);
    const removeLabel = copy("파일 제거", "Remove file");
    remove.title = removeLabel;
    remove.setAttribute("aria-label", filename ? `${removeLabel} · ${filename}` : removeLabel);
    const phase = selected?.phase;
    const issue = error || selected?.feedback || "";
    chip.dataset.state = issue ? "attention" : phase || "";
    const stageLabel = phase === "reading" ? copy("파일 읽는 중", "Reading file")
      : phase === "sending" ? copy("전송 중", "Sending")
      : phase === "unconfirmed" ? copy("수신 미확인", "Delivery unconfirmed")
      : phase === "failed" ? copy("전송 보류", "On hold")
      : copy("선택됨", "Selected");
    const destination = [options?.provider, options?.model].filter(Boolean).join(" / ");
    meta.textContent = file ? [ext.slice(1).toUpperCase(), stageLabel, destination].filter(Boolean).join(" · ") : "";
    meta.title = meta.textContent;
    if (feedback) {
      feedback.hidden = !file || !issue;
      feedback.textContent = file ? issue : "";
    }
    const message = issue || (file ? `${filename} · ${stageLabel} · ${destination}` : "");
    notice.classList.toggle("composer-sr-only", !issue || Boolean(file && feedback));
    if (notice.textContent !== message) notice.textContent = message;
  }

  input?.addEventListener("change", () => {
    const file = input.files[0];
    selected = file ? {file, extension: file.name.match(/\.[^.]+$/)?.[0].toLowerCase(), scope: current?.scope} : null;
    show();
  });
  pick?.addEventListener("click", () => input.click());
  remove?.addEventListener("click", () => {
    clear();
    (pick && !pick.disabled ? pick : document.getElementById("planning-message-input"))?.focus();
  });

  function sync(session) {
    const id = session.planning_session_id;
    const run = session.state?.run_id;
    const options = session.attachment_options;
    if (!input || !id || !run) return;
    if (!options && current?.id === id && current.run === run) return;
    if (current && (current.id !== id || current.run !== run)) clear();
    current = {id, run, messageTotal: session.message_total, options: options || {available:false, reason:"Attachment support is unavailable."},
      scope: JSON.stringify([id, run, options?.route_revision])};
    show();
    window.LiveSessionContext?.sync(current);
  }

  function capture() {
    if (!selected) return null;
    const pending = selected;
    const destination = current;
    function update(phase, message = "") {
      if (selected !== pending || current?.scope !== pending.scope) return;
      Object.assign(pending, {phase, feedback: message});
      show();
    }
    return {
      sending() { update("sending"); },
      failed(message) {
        update("failed", message || copy("파일을 전송하지 못했습니다.", "The file could not be sent."));
      },
      unconfirmed() {
        update("unconfirmed", copy("다시 보내기 전에 대화 기록을 확인하세요.", "Check the conversation before resending."));
      },
      rejected(status) {
        const message = status === 413 ? copy("파일이 전송 한도를 넘었습니다.", "The file exceeds the request limit.")
          : status === 422 ? copy("파일 형식과 내용을 확인하세요.", "Check the file type and contents.")
          : status === 409 ? copy("세션 또는 전송 대상을 확인하세요.", "Check the session and destination.")
          : copy("파일 요청이 거절됐습니다.", "The file request was rejected.");
        update("failed", message);
      },
      async body(message) {
        const error = problem();
        if (error) throw new Error(error);
        update("reading");
        const file = pending.file;
        const data = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.onerror = () => reject(new Error("The selected file could not be read."));
          reader.readAsDataURL(file);
        });
        if (selected !== pending || current?.scope !== pending.scope) throw new Error("File or destination changed.");
        const format = destination.options.formats[pending.extension];
        return {message, session_id: destination.id, attachment: {run_id:destination.run,
          route_revision:destination.options.route_revision, filename:file.name,
          mime_type:file.type || format.mime_type, content_b64:data.slice(data.indexOf(",") + 1)}};
      },
      sent() { if (selected === pending) clear(); }
    };
  }
  return {sync, capture};
})();

// The server owns the selection. Open the disclosure to fetch the current view.
window.LiveSessionContext = (() => {
  const panel = document.getElementById("live-session-context");
  const status = document.getElementById("live-context-status");
  const list = document.getElementById("live-context-sources");
  let destination = null;
  let generation = 0;

  function line(text) {
    const node = document.createElement("p");
    node.textContent = text;
    list.append(node);
    return node;
  }

  function render(view) {
    list.replaceChildren();
    status.textContent = "Exclusions apply to earlier attachment answers. Your conversation history is preserved.";
    const shown = new Set();
    function source(key, name, state, preview) {
      if (shown.has(key)) return;
      shown.add(key);
      const row = line(name + " · " + state + (preview ? " — " + preview : ""));
      const button = document.createElement("button");
      const allow = state === "excluded";
      button.type = "button";
      button.className = "btn";
      button.textContent = allow ? "Allow" : "Exclude";
      button.setAttribute("aria-label", button.textContent + " " + name);
      button.onclick = () => load({source_key:key, action:allow ? "include" : "exclude",
        expected_revision:view.revision, route_revision:view.route_revision});
      row.append(" ", button);
    }
    for (const item of view.sources) source(item.key, item.filename, item.status, item.preview);
    for (const key of view.excluded_keys) source(key, "Earlier file " + key.slice(0, 12), "excluded", "");
    if (!shown.size) line("No recent attachment answers.");
    if (view.cleared_before > 0) line("Earlier context was cleared. Subsequent messages can be reused.");
    if (view.message_total > view.cleared_before) {
      const actions = document.createElement("div");
      list.append(actions);
      function button(label, click) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn";
        btn.textContent = label;
        btn.onclick = click;
        actions.append(btn);
        return btn;
      }
      function showClear(focus = false) {
        actions.replaceChildren();
        const clear = button("Clear earlier context", () => {
          actions.replaceChildren();
          const hint = document.createElement("p");
          hint.textContent = "Stop reusing earlier turns and attachment answers in this session. New turns can be reused. History, files, exclusions and pending approvals are kept.";
          actions.append(hint);
          button("Cancel", () => showClear(true)).focus();
          button("Confirm clear", () => load({action:"clear", expected_revision:view.revision,
            expected_message_total:view.message_total, route_revision:view.route_revision}));
        });
        if (focus) clear.focus();
      }
      showClear();
    }
    if (view.sources.some(item => item.status === "held")) line("Held answers may depend on an excluded attachment.");
    if (view.recent_turns.length) {
      const info = document.createElement("details");
      const title = document.createElement("summary");
      title.textContent = "Recent conversation turns (" + view.recent_turns.length + ")";
      info.append(title);
      for (const turn of view.recent_turns) {
        const p = document.createElement("p");
        p.textContent = turn.role + " · " + turn.preview;
        info.append(p);
      }
      list.append(info);
    }
    line("Public Wiki references are retrieved per question. Private long-term memory is managed separately.");
    if (view.recent_wiki_citations.length) line("Recently cited Wiki items: " + view.recent_wiki_citations.join(", "));
  }

  async function load(change) {
    const current = destination;
    const token = ++generation;
    list.replaceChildren();
    status.textContent = change ? "Saving context setting…" : "Loading session context…";
    if (!current?.options?.local_recall) {
      status.textContent = "Attachment reuse settings require the local model for this session.";
      return;
    }
    const scope = {session_id:current.id, run_id:current.run};
    const path = "/api/planning/session";
    try {
      const response = change
        ? await fetch(path, {method:"PATCH", headers:{"Content-Type":"application/json"}, body:JSON.stringify({...scope, ...change})})
        : await fetch(path + "?" + new URLSearchParams({...scope, evidence_context:"true"}), {cache:"no-store"});
      const data = await response.json();
      if (token !== generation || !panel.open) return;
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Context unavailable.");
      render(data);
    } catch (error) {
      if (token === generation && panel.open) status.textContent = error.message + " Reopen Session context to refresh.";
    }
  }
  panel?.addEventListener("toggle", () => {
    if (panel.open) load();
    else { ++generation; list.replaceChildren(); }
  });
  return {sync(current) {
    const changed = current?.scope !== destination?.scope || current?.messageTotal !== destination?.messageTotal;
    destination = current;
    if (changed && panel?.open) load();
  }};
})();
