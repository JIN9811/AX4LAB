// Live output only. The transcript, clipboard and editable fields keep their source.
(() => {
  'use strict';
  const possible = text => /\$|\\[(\[]/.test(text);
  const endings = {'$':'$', '$$':'$$', '\\(':'\\)', '\\[':'\\]'};

  function render(element) {
    if (!window.katex || element.childElementCount) return;
    const text = element.textContent;
    if (!possible(text)) return;
    const parts = document.createDocumentFragment();
    const tokens = /`+|~{3,}|\\[\\$(\[]|\$\$?/g;
    let start = 0, token, budget = 64;
    while ((token = tokens.exec(text))) {
      const open = token[0], close = endings[open];
      if (!close) {
        // Leave inline code, fenced samples and escaped delimiters alone.
        if (open[0] === '\\') continue;
        const end = text.indexOf(open, tokens.lastIndex);
        if (end < 0) break;
        tokens.lastIndex = end + open.length;
        continue;
      }
      const from = tokens.lastIndex;
      if (open === '$' && /\s/.test(text[from])) continue;
      let end = text.indexOf(close, from);
      while (end >= 0 && text[end-1] === '\\' && text[end-2] !== '\\')
        end = text.indexOf(close, end + close.length);
      if (end < 0) continue;
      // A price must not eat the opening delimiter in "$10/month ($x$)".
      const raw = text.slice(from,end);
      if (/`|~{3,}/.test(raw)) continue;
      if (open === '$' && (/[\s([{]/.test(text[end-1]) || /[\d$]/.test(text[end+1])
          || raw.includes('\n') || /^\d[\d,.]*(?:\/[a-z]+)?\s+[a-z]{2,}/i.test(raw))) continue;
      tokens.lastIndex = end + close.length;
      if (!budget--) break;
      const source = raw.trim();
      if (!source || source.length > 4096) continue;
      const displayMode = open === '$$' || open === '\\[';
      const span = document.createElement('span');
      span.className = displayMode ? 'live-equation block' : 'live-equation';
      span.dir = 'ltr';
      let denied = false;
      try {
        window.katex.render(source, span, {
          output:'mathml', displayMode, throwOnError:true, strict:'error',
          maxExpand:250, maxSize:10, trust:() => { denied = true; return false; },
        });
      } catch {
        continue; // Keep the complete original expression, not a partial parse.
      }
      if (denied) continue;
      parts.append(text.slice(start,token.index),span);
      start = tokens.lastIndex;
    }
    if (start) {
      parts.append(text.slice(start));
      element.replaceChildren(parts);
    }
  }
  window.LiveMath = {possible, render};
})();
