/* Display-only shared shell. HTML arguments below come from installed renderers, never profiles. */
(function install(root) {
  "use strict";
  const escape = value => String(value ?? "").replace(/[&<>"']/g,
    c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

  function arrange(list, rows, identify = card => card.id) {
    const order = new Map(rows.map((row, index) => [row.id, index]));
    const peers = list.filter(item => order.has(identify(item)));
    peers.sort((a, b) => order.get(identify(a)) - order.get(identify(b)));
    let index = 0;
    return list.map(item => order.has(identify(item)) ? peers[index++] : item);
  }

  function applyPage(container, rows) {
    if (!rows?.length) return;
    const hidden = new Set(rows.filter(row => row.hidden).map(row => row.id));
    const groups = new Set(Array.from(container.querySelectorAll("[data-canvas-id]"), el => el.parentElement));
    const id = node => node.dataset?.canvasId;
    for (const parent of groups) {
      // This is the detached render tree, not the mounted graph/video elements.
      const sorted = arrange(Array.from(parent.childNodes), rows, id);
      parent.replaceChildren(...sorted.filter(item => !hidden.has(id(item))));
    }
  }

  function shell({id, title, span, density, body, attributes = "", className = "",
                  headingHtml, eyebrowHtml = "", metaHtml = "", actionHtml = ""}) {
    const width = Number.isInteger(span) && span > 0 && span <= 12 ? span : 4;
    const identity = id ? ` data-canvas-id="${escape(id)}" style="--canvas-width:${width};--canvas-narrow:${width <= 6 ? 3 : 6}"` : "";
    const compact = density === "compact" ? " density-compact" : "";
    return `<section class="ar-report-card live-report-section ar-span-${width}${compact} ${className}"${identity} ${attributes}>
      <div class="ar-report-card-head">
        <div>${eyebrowHtml}<h4>${headingHtml ?? escape(title)}</h4>${metaHtml}</div>
        ${actionHtml}
      </div>
      <div class="ar-report-card-body">${body}</div>
    </section>`;
  }

  const api = Object.freeze({arrange, applyPage, shell, escape});
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.AX4LABLiveCards = api;
})(globalThis);
