/**
 * Safe XSS-Sanitized Markdown Docs Viewer for TensorLang Web IDE.
 *
 * Renders headings, GFM tables, fenced code blocks, lists, blockquotes, and
 * GitHub-style alerts (`[!NOTE]`, `[!TIP]`, `[!IMPORTANT]`, `[!WARNING]`, `[!CAUTION]`)
 * when opening `.md` files (such as `docs/osdev_guide/*.md`), with a clean toggle
 * between `Preview` and `Source` modes.
 */
(function () {
  'use strict';

  const ALLOWED_TAGS = new Set([
    'H1', 'H2', 'H3', 'H4', 'H5', 'H6',
    'P', 'BR', 'HR',
    'STRONG', 'B', 'EM', 'I', 'CODE', 'PRE', 'DEL',
    'UL', 'OL', 'LI',
    'TABLE', 'THEAD', 'TBODY', 'TR', 'TH', 'TD',
    'BLOCKQUOTE', 'DIV', 'SPAN', 'A',
  ]);

  const ALERT_STYLES = {
    NOTE: { border: '#2f81f7', bg: 'rgba(47,129,247,0.10)', title: 'Note', color: '#58a6ff' },
    TIP: { border: '#3fb950', bg: 'rgba(63,185,80,0.10)', title: 'Tip', color: '#56d364' },
    IMPORTANT: { border: '#a371f7', bg: 'rgba(163,113,247,0.10)', title: 'Important', color: '#bc8cff' },
    WARNING: { border: '#d29922', bg: 'rgba(210,153,34,0.10)', title: 'Warning', color: '#e3b341' },
    CAUTION: { border: '#f85149', bg: 'rgba(248,81,73,0.10)', title: 'Caution', color: '#ff7b72' },
  };

  let viewMode = 'preview'; // 'preview' | 'source'
  let activeMdPath = null;
  let activeMdContent = '';

  function escapeHtmlEntities(raw) {
    return String(raw)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function isSafeHref(rawUrl) {
    const trimmed = String(rawUrl || '').trim();
    if (!trimmed) return false;
    // Decode control characters and check dangerous schemes
    const compact = trimmed.replace(/[\u0000-\u0020]+/g, '').toLowerCase();
    if (
      compact.startsWith('javascript:') ||
      compact.startsWith('vbscript:') ||
      compact.startsWith('data:') ||
      compact.startsWith('file://')
    ) {
      return false;
    }
    return true;
  }

  function renderInlineMarkdown(rawLine) {
    const codeSpans = [];
    const withPlaceholders = String(rawLine).replace(/`([^`]+)`/g, (_, codeBody) => {
      const idx = codeSpans.length;
      codeSpans.push(
        `<code style="background:#2d2d30;color:#ce9178;padding:1px 5px;border-radius:3px;font-family:var(--font-mono);font-size:0.92em;">${escapeHtmlEntities(codeBody)}</code>`
      );
      return `\x00MDCODE${idx}\x00`;
    });

    let safe = escapeHtmlEntities(withPlaceholders);

    // Links: [label](url)
    safe = safe.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_, label, rawHref) => {
      const unescapedHref = rawHref
        .replace(/&amp;/g, '&')
        .replace(/&quot;/g, '"')
        .replace(/&#39;/g, "'");
      if (!isSafeHref(unescapedHref)) {
        return label;
      }
      const safeHref = escapeHtmlEntities(unescapedHref);
      const isExternal = /^https?:\/\//i.test(unescapedHref);
      if (isExternal) {
        return `<a href="${safeHref}" target="_blank" rel="noopener noreferrer" style="color:#4fc1ff;">${label}</a>`;
      }
      return `<a href="${safeHref}" data-md-rel-link="${safeHref}" style="color:#4fc1ff;">${label}</a>`;
    });

    // Bold, Italic, Strikethrough
    safe = safe.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    safe = safe.replace(/~~([^~]+)~~/g, '<del>$1</del>');
    safe = safe.replace(/(^|[^*])\*([^*]+)\*(?!\*)/g, '$1<em>$2</em>');

    // Restore inline code spans
    safe = safe.replace(/\x00MDCODE(\d+)\x00/g, (_, idxStr) => codeSpans[Number(idxStr)] || '');
    return safe;
  }

  function parsePipeRow(line) {
    let trimmed = line.trim();
    if (trimmed.startsWith('|')) trimmed = trimmed.slice(1);
    if (trimmed.endsWith('|')) trimmed = trimmed.slice(0, -1);
    return trimmed.split('|').map((c) => c.trim());
  }

  function isTableDividerLine(line) {
    const trimmed = line.trim();
    if (!trimmed.includes('|') && !trimmed.includes('-')) return false;
    const cells = parsePipeRow(trimmed);
    return cells.length > 0 && cells.every((c) => /^:?-{3,}:?$/.test(c));
  }

  function sanitizeRenderedDom(htmlString) {
    if (typeof DOMParser === 'undefined') {
      return htmlString;
    }
    const doc = new DOMParser().parseFromString(`<div>${htmlString}</div>`, 'text/html');
    const root = doc.body.firstElementChild;
    if (!root) return '';

    function cleanNode(node) {
      const children = Array.from(node.childNodes);
      for (const child of children) {
        if (child.nodeType === 1) {
          if (!ALLOWED_TAGS.has(child.tagName.toUpperCase())) {
            const txt = doc.createTextNode(child.textContent || '');
            node.replaceChild(txt, child);
            continue;
          }
          for (const attr of Array.from(child.attributes)) {
            const name = attr.name.toLowerCase();
            if (name.startsWith('on') || name === 'srcdoc' || name === 'formaction') {
              child.removeAttribute(attr.name);
            } else if (name === 'href') {
              if (!isSafeHref(attr.value)) {
                child.removeAttribute('href');
              }
            } else if (!['style', 'class', 'target', 'rel', 'data-md-rel-link', 'title'].includes(name)) {
              child.removeAttribute(attr.name);
            }
          }
          cleanNode(child);
        } else if (child.nodeType === 8) {
          node.removeChild(child);
        }
      }
    }

    cleanNode(root);
    return root.innerHTML;
  }

  function renderMarkdownToSafeHtml(markdownText) {
    const lines = String(markdownText || '').replace(/\r\n/g, '\n').split('\n');
    const blocks = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        i++;
        continue;
      }

      // 1. Fenced code block ```lang ... ```
      const fenceMatch = trimmed.match(/^(`{3,}|~{3,})\s*([\w.+-]*)/);
      if (fenceMatch) {
        const fenceChars = fenceMatch[1];
        const lang = fenceMatch[2] || '';
        const codeLines = [];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith(fenceChars)) {
          codeLines.push(lines[i]);
          i++;
        }
        if (i < lines.length) i++;
        const langBadge = lang
          ? `<div style="font-size:10.5px;color:#8b949e;padding:4px 10px;border-bottom:1px solid #2b2b2b;background:#18181a;">${escapeHtmlEntities(lang)}</div>`
          : '';
        blocks.push(
          `<div style="margin:10px 0;border:1px solid #2e2e32;border-radius:5px;overflow:hidden;background:#141416;">` +
          langBadge +
          `<pre style="margin:0;padding:10px 12px;overflow-x:auto;font-family:var(--font-mono);font-size:12.5px;line-height:1.5;color:#d4d4d4;"><code>${escapeHtmlEntities(codeLines.join('\n'))}</code></pre>` +
          `</div>`
        );
        continue;
      }

      // 2. Horizontal rule
      if (/^(?:-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
        blocks.push('<hr style="border:none;border-top:1px solid #30363d;margin:16px 0;" />');
        i++;
        continue;
      }

      // 3. ATX Heading # .. ######
      const hMatch = line.match(/^\s*(#{1,6})\s+(.+?)\s*$/);
      if (hMatch) {
        const level = hMatch[1].length;
        const sizes = { 1: '1.65em', 2: '1.35em', 3: '1.15em', 4: '1.03em', 5: '0.95em', 6: '0.9em' };
        const borderBottom = level <= 2 ? 'border-bottom:1px solid #2b2b2b;padding-bottom:5px;' : '';
        blocks.push(
          `<h${level} style="margin:16px 0 8px 0;font-size:${sizes[level]};color:#ffffff;font-weight:600;${borderBottom}">${renderInlineMarkdown(hMatch[2])}</h${level}>`
        );
        i++;
        continue;
      }

      // 4. GFM Table
      if (line.includes('|') && i + 1 < lines.length && isTableDividerLine(lines[i + 1])) {
        const headers = parsePipeRow(line);
        const aligns = parsePipeRow(lines[i + 1]).map((cell) => {
          if (cell.startsWith(':') && cell.endsWith(':')) return 'center';
          if (cell.endsWith(':')) return 'right';
          return 'left';
        });
        i += 2;
        const bodyRows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
          bodyRows.push(parsePipeRow(lines[i]));
          i++;
        }
        const thHtml = headers.map((h, idx) =>
          `<th style="text-align:${aligns[idx] || 'left'};padding:6px 10px;border:1px solid #333;background:#252526;color:#fff;">${renderInlineMarkdown(h)}</th>`
        ).join('');
        const trsHtml = bodyRows.map((row) =>
          `<tr>${headers.map((_, idx) =>
            `<td style="text-align:${aligns[idx] || 'left'};padding:6px 10px;border:1px solid #2d2d30;">${renderInlineMarkdown(row[idx] || '')}</td>`
          ).join('')}</tr>`
        ).join('');
        blocks.push(
          `<div style="overflow-x:auto;margin:10px 0;"><table style="border-collapse:collapse;width:100%;font-size:12.5px;"><thead><tr>${thHtml}</tr></thead><tbody>${trsHtml}</tbody></table></div>`
        );
        continue;
      }

      // 5. Blockquote / GitHub Alert (> [!NOTE], > [!WARNING], etc.)
      if (trimmed.startsWith('>')) {
        const quoteLines = [];
        while (i < lines.length && lines[i].trim().startsWith('>')) {
          quoteLines.push(lines[i].replace(/^\s*>\s?/, ''));
          i++;
        }
        const firstLine = (quoteLines[0] || '').trim();
        const alertMatch = firstLine.match(/^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(.*)$/i);
        if (alertMatch) {
          const kind = alertMatch[1].toUpperCase();
          const st = ALERT_STYLES[kind] || ALERT_STYLES.NOTE;
          const restFirst = alertMatch[2] ? [alertMatch[2]] : [];
          const bodyText = restFirst.concat(quoteLines.slice(1)).join(' ');
          blocks.push(
            `<div style="margin:10px 0;padding:10px 12px;border-left:4px solid ${st.border};background:${st.bg};border-radius:4px;">` +
            `<div style="font-weight:700;color:${st.color};margin-bottom:4px;">${st.title}</div>` +
            `<div>${renderInlineMarkdown(bodyText)}</div>` +
            `</div>`
          );
        } else {
          blocks.push(
            `<blockquote style="margin:10px 0;padding:6px 12px;border-left:3px solid #4d4d4d;color:#9da5b4;background:rgba(255,255,255,0.02);">${quoteLines.map(renderInlineMarkdown).join('<br/>')}</blockquote>`
          );
        }
        continue;
      }

      // 6. Unordered or Ordered List
      const ulMatch = line.match(/^\s*[-*+]\s+(.+)$/);
      const olMatch = line.match(/^\s*\d+\.\s+(.+)$/);
      if (ulMatch || olMatch) {
        const isOrdered = Boolean(olMatch);
        const tag = isOrdered ? 'ol' : 'ul';
        const items = [];
        const itemRegex = isOrdered ? /^\s*\d+\.\s+(.+)$/ : /^\s*[-*+]\s+(.+)$/;
        while (i < lines.length) {
          const m = lines[i].match(itemRegex);
          if (!m) break;
          items.push(`<li style="margin:3px 0;">${renderInlineMarkdown(m[1])}</li>`);
          i++;
        }
        blocks.push(`<${tag} style="margin:8px 0 8px 22px;">${items.join('')}</${tag}>`);
        continue;
      }

      // 7. Paragraph
      const paraLines = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !lines[i].trim().startsWith('#') &&
        !lines[i].trim().startsWith('```') &&
        !lines[i].trim().startsWith('>') &&
        !/^\s*[-*+]\s+/.test(lines[i]) &&
        !/^\s*\d+\.\s+/.test(lines[i])
      ) {
        paraLines.push(renderInlineMarkdown(lines[i].trim()));
        i++;
      }
      blocks.push(`<p style="margin:8px 0;line-height:1.6;">${paraLines.join(' ')}</p>`);
    }

    return sanitizeRenderedDom(blocks.join('\n'));
  }

  function resolveRelativeWorkspacePath(baseMdPath, relHref) {
    const cleanHref = relHref.split('#')[0].split('?')[0].trim();
    if (!cleanHref) return null;
    if (cleanHref.startsWith('/')) {
      return cleanHref.replace(/^\/+/, '');
    }
    const baseParts = (baseMdPath || '').split('/');
    baseParts.pop();
    for (const seg of cleanHref.split('/')) {
      if (!seg || seg === '.') continue;
      if (seg === '..') {
        baseParts.pop();
      } else {
        baseParts.push(seg);
      }
    }
    return baseParts.join('/');
  }

  function ensureMarkdownOverlayDom() {
    const monacoHost = document.getElementById('monaco-container');
    if (!monacoHost) return null;

    let toolbar = document.getElementById('md-viewer-toolbar');
    let previewPane = document.getElementById('md-viewer-preview');

    if (!toolbar) {
      toolbar = document.createElement('div');
      toolbar.id = 'md-viewer-toolbar';
      toolbar.style.cssText = 'display:none;align-items:center;justify-content:space-between;padding:4px 12px;background:#202022;border-bottom:1px solid #2b2b2b;font-size:12px;flex-shrink:0;';
      toolbar.innerHTML = `
        <span id="md-viewer-doc-label" style="color:#9da5b4;font-family:var(--font-mono);font-size:11.5px;">Markdown Documentation</span>
        <div style="display:flex;align-items:center;gap:5px;">
          <button type="button" class="quick-btn" id="md-btn-mode-preview">📖 Preview</button>
          <button type="button" class="quick-btn" id="md-btn-mode-source">📝 Source</button>
        </div>
      `;
      monacoHost.parentNode.insertBefore(toolbar, monacoHost);

      document.getElementById('md-btn-mode-preview').addEventListener('click', () => {
        setMarkdownMode('preview');
      });
      document.getElementById('md-btn-mode-source').addEventListener('click', () => {
        setMarkdownMode('source');
      });
    }

    if (!previewPane) {
      previewPane = document.createElement('div');
      previewPane.id = 'md-viewer-preview';
      previewPane.style.cssText = 'display:none;position:absolute;inset:0;z-index:15;overflow-y:auto;padding:18px 26px 32px 26px;background:#1f1f1f;color:#d4d4d4;font-family:var(--font-sans);font-size:13.5px;user-select:text;';
      monacoHost.appendChild(previewPane);

      previewPane.addEventListener('click', async (ev) => {
        const link = ev.target && ev.target.closest ? ev.target.closest('[data-md-rel-link]') : null;
        if (!link) return;
        const relHref = link.getAttribute('data-md-rel-link') || '';
        if (relHref.startsWith('#')) return;
        ev.preventDefault();
        const wsPath = resolveRelativeWorkspacePath(activeMdPath, relHref);
        if (wsPath && typeof window.openFileInTab === 'function') {
          await window.openFileInTab(wsPath, true);
        }
      });
    }

    return { toolbar, previewPane };
  }

  function updateToolbarButtons() {
    const btnPrev = document.getElementById('md-btn-mode-preview');
    const btnSrc = document.getElementById('md-btn-mode-source');
    if (btnPrev) {
      btnPrev.style.background = viewMode === 'preview' ? '#04395e' : '#252526';
      btnPrev.style.borderColor = viewMode === 'preview' ? '#007fd4' : '#3c3c3c';
      btnPrev.style.color = '#ffffff';
    }
    if (btnSrc) {
      btnSrc.style.background = viewMode === 'source' ? '#04395e' : '#252526';
      btnSrc.style.borderColor = viewMode === 'source' ? '#007fd4' : '#3c3c3c';
      btnSrc.style.color = '#ffffff';
    }
  }

  function setMarkdownMode(mode) {
    viewMode = mode === 'source' ? 'source' : 'preview';
    const dom = ensureMarkdownOverlayDom();
    if (!dom || !activeMdPath) return;
    updateToolbarButtons();
    if (viewMode === 'preview') {
      dom.previewPane.innerHTML = renderMarkdownToSafeHtml(activeMdContent);
      dom.previewPane.style.display = 'block';
    } else {
      dom.previewPane.style.display = 'none';
      if (window.monacoEditor && typeof window.monacoEditor.layout === 'function') {
        window.monacoEditor.layout();
      }
    }
  }

  function onTabActivated(tab) {
    const dom = ensureMarkdownOverlayDom();
    if (!dom) return;

    const isMd = Boolean(tab && tab.path && /\.md$/i.test(tab.path));
    if (!isMd) {
      activeMdPath = null;
      dom.toolbar.style.display = 'none';
      dom.previewPane.style.display = 'none';
      return;
    }

    activeMdPath = tab.path;
    activeMdContent = tab.content || '';
    const lbl = document.getElementById('md-viewer-doc-label');
    if (lbl) lbl.textContent = `📖 ${tab.path}`;
    dom.toolbar.style.display = 'flex';
    updateToolbarButtons();

    if (viewMode === 'preview') {
      dom.previewPane.innerHTML = renderMarkdownToSafeHtml(activeMdContent);
      dom.previewPane.style.display = 'block';
    } else {
      dom.previewPane.style.display = 'none';
    }
  }

  function onContentChanged(path, newContent) {
    if (path && path === activeMdPath) {
      activeMdContent = newContent || '';
      if (viewMode === 'preview') {
        const previewPane = document.getElementById('md-viewer-preview');
        if (previewPane && previewPane.style.display !== 'none') {
          previewPane.innerHTML = renderMarkdownToSafeHtml(activeMdContent);
        }
      }
    }
  }

  window.MarkdownDocsViewer = {
    renderMarkdownToSafeHtml,
    onTabActivated,
    onContentChanged,
    setMode: setMarkdownMode,
    getMode: function () { return viewMode; },
  };
})();
