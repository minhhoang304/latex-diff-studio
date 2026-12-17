(() => {
  const state = {
    mode: 'rendered',       // 'raw' | 'rendered'
    layout: 'sbs',          // 'sbs' | 'unified'
    lastResponse: null,
    examples: [],
    capabilities: null,
    activeHunkIdx: -1,
    hunkNodes: [],
    lastPdfBase64: null,
    lastDiffTex: '',
    debounceTimer: null,
    inputsCollapsed: false,
    definedMacros: new Map(), // macroName -> full declaration string
  };

  const els = {
    leftInput: document.getElementById('left-input'),
    rightInput: document.getElementById('right-input'),
    leftFile: document.getElementById('left-file'),
    rightFile: document.getElementById('right-file'),
    leftFilename: document.getElementById('left-filename'),
    rightFilename: document.getElementById('right-filename'),
    leftMeta: document.getElementById('left-meta'),
    rightMeta: document.getElementById('right-meta'),
    extraMacros: document.getElementById('extra-macros'),
    detectedMacrosCount: document.getElementById('detected-macros-count'),
    macrosDrawer: document.getElementById('macros-drawer'),
    macrosToggleBtn: document.getElementById('macros-toggle-btn'),
    editorsGrid: document.getElementById('editors-grid'),
    collapseInputsBtn: document.getElementById('collapse-inputs-btn'),
    exampleSelect: document.getElementById('example-select'),
    swapBtn: document.getElementById('swap-btn'),
    clearBtn: document.getElementById('clear-btn'),
    compareBtn: document.getElementById('compare-btn'),
    autoCompare: document.getElementById('auto-compare'),
    modeRaw: document.getElementById('mode-raw'),
    modeRendered: document.getElementById('mode-rendered'),
    layoutSbs: document.getElementById('layout-sbs'),
    layoutUnified: document.getElementById('layout-unified'),
    optIgnoreWs: document.getElementById('opt-ignore-ws'),
    optIgnoreComments: document.getElementById('opt-ignore-comments'),
    optIgnoreFmt: document.getElementById('opt-ignore-fmt'),
    optShowMathSrc: document.getElementById('opt-show-math-src'),
    mathStripToggleWrap: document.getElementById('math-strip-toggle-wrap'),
    statAdded: document.getElementById('stat-added'),
    statDeleted: document.getElementById('stat-deleted'),
    statExtra: document.getElementById('stat-extra'),
    statHunks: document.getElementById('stat-hunks'),
    prevHunkBtn: document.getElementById('prev-hunk-btn'),
    nextHunkBtn: document.getElementById('next-hunk-btn'),
    hunkIndicator: document.getElementById('hunk-indicator'),
    diffOutput: document.getElementById('diff-output'),
    macroLoader: document.getElementById('mathjax-macro-loader'),
    mathjaxBadge: document.getElementById('mathjax-badge'),
    texBadge: document.getElementById('tex-badge'),
    themeToggle: document.getElementById('theme-toggle'),
    quitServerBtn: document.getElementById('quit-server-btn'),
    compilePdfBtn: document.getElementById('compile-pdf-btn'),
    downloadTexBtn: document.getElementById('download-tex-btn'),
    exportHtmlBtn: document.getElementById('export-html-btn'),
    printBtn: document.getElementById('print-btn'),
    pdfModal: document.getElementById('pdf-modal'),
    pdfModalBody: document.getElementById('pdf-modal-body'),
    closeModalBtn: document.getElementById('close-modal-btn'),
    modalDownloadTex: document.getElementById('modal-download-tex'),
    modalDownloadPdf: document.getElementById('modal-download-pdf'),
    modalPrintFallback: document.getElementById('modal-print-fallback'),
  };

  function updateMathJaxBadge() {
    if (window.__mathjaxReady) {
      els.mathjaxBadge.textContent = 'MathJax: Ready';
      els.mathjaxBadge.className = 'status-pill ok';
    } else if (window.__mathjaxError) {
      els.mathjaxBadge.textContent = 'MathJax: Offline';
      els.mathjaxBadge.className = 'status-pill warn';
    }
  }

  document.addEventListener('mathjax-ready', () => {
    updateMathJaxBadge();
    if (state.mode === 'rendered' && state.lastResponse) {
      renderCurrentView();
    }
  });
  document.addEventListener('mathjax-error', updateMathJaxBadge);
  updateMathJaxBadge();

  function updateEditorMeta() {
    const formatMeta = (text) => {
      const lines = text ? text.split(/\r?\n/).length : 0;
      const words = text.trim() ? text.trim().split(/\s+/).length : 0;
      return `${lines} lines · ${words} words`;
    };
    els.leftMeta.textContent = formatMeta(els.leftInput.value);
    els.rightMeta.textContent = formatMeta(els.rightInput.value);
  }

  async function fetchCapabilities() {
    try {
      const res = await fetch('/api/capabilities');
      const data = await res.json();
      state.capabilities = data;
      if (data.pdf_compile_ready) {
        const label = data.has_latexdiff
          ? `Local TeX: latexdiff + ${data.preferred_compiler}`
          : `Local TeX: ${data.preferred_compiler}`;
        els.texBadge.textContent = label;
        els.texBadge.className = 'status-pill ok';
      } else {
        els.texBadge.textContent = 'Local TeX: Not installed (Browser preview active)';
        els.texBadge.className = 'status-pill warn';
      }
    } catch {
      els.texBadge.textContent = 'Server offline';
      els.texBadge.className = 'status-pill warn';
    }
  }

  async function fetchExamples() {
    try {
      const res = await fetch('/api/examples');
      const data = await res.json();
      state.examples = data.examples || [];
      state.examples.forEach((ex) => {
        const opt = document.createElement('option');
        opt.value = ex.id;
        opt.textContent = ex.title;
        els.exampleSelect.appendChild(opt);
      });
      if (state.examples.length > 0 && !els.leftInput.value && !els.rightInput.value) {
        loadExample(state.examples[0].id);
        els.exampleSelect.value = state.examples[0].id;
      }
    } catch {
      // Ignore if examples cannot be fetched
    }
  }

  function loadExample(id) {
    const found = state.examples.find((e) => e.id === id);
    if (!found) return;
    els.leftInput.value = found.left;
    els.rightInput.value = found.right;
    els.leftFilename.classList.add('hidden');
    els.rightFilename.classList.add('hidden');
    updateEditorMeta();
    runCompare();
  }

  function getOptions() {
    return {
      ignore_whitespace: els.optIgnoreWs.checked,
      ignore_comments: els.optIgnoreComments.checked,
      ignore_formatting: els.optIgnoreFmt.checked,
    };
  }

  async function runCompare() {
    const left = els.leftInput.value;
    const right = els.rightInput.value;
    if (!left.trim() && !right.trim()) {
      state.lastResponse = null;
      els.diffOutput.innerHTML =
        '<div class="empty-state">Paste two LaTeX passages above or select an example to compare Raw and Rendered outputs.</div>';
      updateStats(0, 0, '0 math edits', 0);
      refreshHunks();
      return;
    }

    try {
      const res = await fetch('/api/diff', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          left,
          right,
          extra_macros: els.extraMacros.value,
          options: getOptions(),
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.lastResponse = data;
      state.lastDiffTex = data.fallback_diff_tex || '';

      const extracted = (data.rendered && data.rendered.extracted_macros) || '';
      const macroLines = extracted ? extracted.split('\n').filter(Boolean).length : 0;
      els.detectedMacrosCount.textContent = macroLines
        ? `${macroLines} macro(s) auto-detected from input`
        : 'No preamble macros detected';

      renderCurrentView();
    } catch (err) {
      els.diffOutput.innerHTML = `<div class="empty-state">Comparison failed: ${escapeHtml(String(err))}</div>`;
    }
  }

  function scheduleCompare() {
    updateEditorMeta();
    if (!els.autoCompare.checked) return;
    clearTimeout(state.debounceTimer);
    state.debounceTimer = setTimeout(runCompare, 280);
  }

  function updateStats(added, deleted, extraText, hunks) {
    els.statAdded.textContent = `+${added} added`;
    els.statDeleted.textContent = `-${deleted} deleted`;
    els.statExtra.textContent = extraText;
    els.statHunks.textContent = `${hunks} change${hunks === 1 ? '' : 's'}`;
  }

  function renderCurrentView() {
    if (!state.lastResponse) return;

    els.mathStripToggleWrap.classList.toggle('hidden', state.mode !== 'rendered');
    els.diffOutput.classList.toggle('hide-math-source', !els.optShowMathSrc.checked);

    if (state.mode === 'raw') {
      const raw = state.lastResponse.raw;
      updateStats(
        raw.stats.added_tokens,
        raw.stats.deleted_tokens,
        `${raw.stats.changed_lines} lines modified`,
        raw.stats.hunk_count
      );
      if (state.layout === 'sbs') {
        renderRawSideBySide(raw.side_by_side);
      } else {
        els.diffOutput.innerHTML = `<pre class="raw-unified">${raw.unified_html}</pre>`;
      }
      refreshHunks();
    } else {
      const rend = state.lastResponse.rendered;
      updateStats(
        rend.stats.added_words,
        rend.stats.deleted_words,
        `${rend.stats.math_changes} math edit${rend.stats.math_changes === 1 ? '' : 's'}`,
        rend.stats.hunk_count
      );
      if (state.layout === 'sbs') {
        renderRenderedSideBySide(rend.side_by_side);
      } else {
        els.diffOutput.innerHTML = `<div class="rendered-unified">${rend.unified_html}</div>`;
      }
      refreshHunks();
      typesetRenderedMath(rend.extracted_macros || '');
    }
  }

  function renderRawSideBySide(rows) {
    let leftRows = '';
    let rightRows = '';
    rows.forEach((r) => {
      const hunkAttr = r.hunk_id ? ` data-hunk="${r.hunk_id}"` : '';
      const hunkCls = r.hunk_id ? ' diff-hunk' : '';
      let lCls = '';
      let rCls = '';
      if (r.type === 'delete') {
        lCls = 'row-del' + hunkCls;
        rCls = 'row-empty';
      } else if (r.type === 'insert') {
        lCls = 'row-empty';
        rCls = 'row-ins' + hunkCls;
      } else if (r.type === 'replace') {
        lCls = 'row-replace-left' + hunkCls;
        rCls = 'row-replace-right';
      }
      leftRows += `<div class="raw-line ${lCls}"${lCls.includes('diff-hunk') ? hunkAttr : ''}>
        <span class="line-num">${r.left_num ?? ''}</span>
        <span class="line-code">${r.left_html || '&nbsp;'}</span>
      </div>`;
      rightRows += `<div class="raw-line ${rCls}"${rCls.includes('diff-hunk') ? hunkAttr : ''}>
        <span class="line-num">${r.right_num ?? ''}</span>
        <span class="line-code">${r.right_html || '&nbsp;'}</span>
      </div>`;
    });

    els.diffOutput.innerHTML = `
      <div class="raw-sbs-wrap">
        <div id="raw-pane-left" class="raw-sbs-pane">
          <div class="raw-sbs-header">Version A (Original Raw LaTeX)</div>
          ${leftRows}
        </div>
        <div id="raw-pane-right" class="raw-sbs-pane">
          <div class="raw-sbs-header">Version B (Revised Raw LaTeX)</div>
          ${rightRows}
        </div>
      </div>`;

    bindScrollSync(
      document.getElementById('raw-pane-left'),
      document.getElementById('raw-pane-right')
    );
  }

  function renderRenderedSideBySide(blocks) {
    let html = `
      <div class="rendered-sbs-grid">
        <div class="rendered-sbs-colheaders">
          <div>Version A (Original Rendered)</div>
          <div>Version B (Revised Rendered)</div>
        </div>`;
    blocks.forEach((b) => {
      const lEmpty = !b.left_html ? ' cell-bg-empty' : '';
      const rEmpty = !b.right_html ? ' cell-bg-empty' : '';
      html += `
        <div class="rendered-sbs-row">
          <div class="rendered-sbs-cell${lEmpty}">${b.left_html || ''}</div>
          <div class="rendered-sbs-cell${rEmpty}">${b.right_html || ''}</div>
        </div>`;
    });
    html += '</div>';
    els.diffOutput.innerHTML = html;
  }

  function bindScrollSync(paneA, paneB) {
    if (!paneA || !paneB) return;
    let locking = false;
    const sync = (src, dst) => {
      if (locking) return;
      locking = true;
      dst.scrollTop = src.scrollTop;
      dst.scrollLeft = src.scrollLeft;
      requestAnimationFrame(() => { locking = false; });
    };
    paneA.addEventListener('scroll', () => sync(paneA, paneB));
    paneB.addEventListener('scroll', () => sync(paneB, paneA));
  }

  function prepareMacroBatch(rawMacros) {
    const lines = rawMacros
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
    const toInject = [];
    for (const line of lines) {
      const m = line.match(
        /^\\(?:(?:re|provide)?newcommand|DeclareMathOperator)\*?\s*\{?(\\[A-Za-z@]+)\}?/
      );
      if (!m) {
        toInject.push(line);
        continue;
      }
      const name = m[1];
      const prev = state.definedMacros.get(name);
      if (prev === line) {
        continue;
      }
      let safeLine = line;
      if (prev && /^\\newcommand/.test(line)) {
        safeLine = line.replace(/^\\newcommand/, '\\renewcommand');
      }
      state.definedMacros.set(name, line);
      toInject.push(safeLine);
    }
    return toInject.join('\n');
  }

  async function typesetRenderedMath(extractedMacros) {
    if (!window.MathJax || !window.MathJax.typesetPromise) return;
    try {
      const custom = [extractedMacros, els.extraMacros.value]
        .filter((s) => s && s.trim())
        .join('\n');
      const batch = custom ? prepareMacroBatch(custom) : '';
      if (batch) {
        els.macroLoader.textContent = `\\(${batch}\\)`;
        await window.MathJax.typesetPromise([els.macroLoader]);
      }
      await window.MathJax.typesetPromise([els.diffOutput]);
    } catch (err) {
      console.warn('MathJax typeset warning:', err);
    }
  }

  // Hunk navigation
  function refreshHunks() {
    const seen = new Set();
    const nodes = [];
    els.diffOutput.querySelectorAll('[data-hunk]').forEach((el) => {
      const id = el.getAttribute('data-hunk');
      if (id && !seen.has(id)) {
        seen.add(id);
        nodes.push(el);
      }
    });
    state.hunkNodes = nodes;
    state.activeHunkIdx = -1;
    els.hunkIndicator.textContent = nodes.length ? `0 / ${nodes.length}` : '0 / 0';
  }

  function jumpHunk(delta) {
    if (!state.hunkNodes.length) return;
    state.hunkNodes.forEach((n) => n.classList.remove('hunk-active'));
    if (state.activeHunkIdx === -1) {
      state.activeHunkIdx = delta > 0 ? 0 : state.hunkNodes.length - 1;
    } else {
      state.activeHunkIdx =
        (state.activeHunkIdx + delta + state.hunkNodes.length) % state.hunkNodes.length;
    }
    const target = state.hunkNodes[state.activeHunkIdx];
    target.classList.add('hunk-active');
    target.scrollIntoView({ behavior: 'smooth', block: 'center' });
    els.hunkIndicator.textContent = `${state.activeHunkIdx + 1} / ${state.hunkNodes.length}`;
  }

  // File loading & drag-drop
  function readFileInto(file, side) {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const text = String(reader.result || '');
      if (side === 'left') {
        els.leftInput.value = text;
        els.leftFilename.textContent = file.name;
        els.leftFilename.classList.remove('hidden');
      } else {
        els.rightInput.value = text;
        els.rightFilename.textContent = file.name;
        els.rightFilename.classList.remove('hidden');
      }
      updateEditorMeta();
      runCompare();
    };
    reader.readAsText(file);
  }

  document.querySelectorAll('[data-dropzone]').forEach((zone) => {
    const side = zone.getAttribute('data-dropzone');
    zone.addEventListener('dragover', (e) => {
      e.preventDefault();
      zone.classList.add('drag-over');
    });
    zone.addEventListener('dragleave', () => zone.classList.remove('drag-over'));
    zone.addEventListener('drop', (e) => {
      e.preventDefault();
      zone.classList.remove('drag-over');
      const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (file) readFileInto(file, side);
    });
  });

  els.leftFile.addEventListener('change', (e) => readFileInto(e.target.files[0], 'left'));
  els.rightFile.addEventListener('change', (e) => readFileInto(e.target.files[0], 'right'));

  // Exports
  function triggerDownload(filename, content, mime) {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function triggerBase64PdfDownload(filename, b64) {
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    triggerDownload(filename, bytes, 'application/pdf');
  }

  async function exportStandaloneHtml() {
    if (!state.lastResponse) return;
    let cssText = '';
    try {
      cssText = await (await fetch('/static/styles.css')).text();
    } catch {
      cssText = '';
    }
    const modeLabel = state.mode === 'raw' ? 'Raw LaTeX Diff' : 'Rendered LaTeX Diff';
    const extracted = (state.lastResponse.rendered && state.lastResponse.rendered.extracted_macros) || '';
    const macroDiv = [extracted, els.extraMacros.value].filter((s) => s && s.trim()).join('\n');
    const hiddenMacros = macroDiv ? `<div style="display:none">\\(${escapeHtml(macroDiv)}\\)</div>` : '';
    const docHtml = `<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
<meta charset="UTF-8" />
<title>LaTeX CompaReTool Export — ${modeLabel}</title>
<style>${cssText}
body { background: #fff; padding: 20px; }
.raw-sbs-wrap, .raw-unified { max-height: none; overflow: visible; }
</style>
<script>
window.MathJax = {
  tex: { inlineMath: [['\\\\(', '\\\\)']], displayMath: [['\\\\[', '\\\\]']], packages: {'[+]': ['ams','color','boldsymbol','newcommand']} }
};
</script>
<script async src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-chtml.js"></script>
</head>
<body>
<h2 style="font-family:sans-serif;margin-top:0;">LaTeX Comparison Report (${modeLabel})</h2>
${hiddenMacros}
<div class="card">${els.diffOutput.innerHTML}</div>
</body>
</html>`;
    triggerDownload(`latex_diff_${state.mode}.html`, docHtml, 'text/html;charset=utf-8');
  }

  async function runCompilePdf() {
    els.pdfModal.classList.remove('hidden');
    els.modalDownloadPdf.classList.add('hidden');
    els.modalPrintFallback.classList.add('hidden');
    els.pdfModalBody.innerHTML = '<p>Running local LaTeX diff compilation…</p>';

    try {
      const res = await fetch('/api/compile-pdf', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          left: els.leftInput.value,
          right: els.rightInput.value,
          extra_macros: els.extraMacros.value,
          options: getOptions(),
        }),
      });
      const data = await res.json();
      state.lastDiffTex = data.diff_tex || state.lastDiffTex;
      state.lastPdfBase64 = data.pdf_base64 || null;

      if (data.success && data.pdf_base64) {
        els.modalDownloadPdf.classList.remove('hidden');
        els.pdfModalBody.innerHTML = `
          <p class="muted" style="margin-top:0;">Compiled successfully with <strong>${escapeHtml(data.engine_used || 'pdflatex')}</strong>.</p>
          <iframe class="pdf-frame" src="data:application/pdf;base64,${data.pdf_base64}"></iframe>
          <details style="margin-top:10px;"><summary>Compiler Log</summary><pre class="log-pre">${escapeHtml(data.log || '')}</pre></details>`;
      } else {
        els.modalPrintFallback.classList.remove('hidden');
        const installNote = !state.capabilities || !state.capabilities.pdf_compile_ready
          ? `<div class="latex-callout" style="margin:12px 0;">
              <div class="latex-callout-title">Optional: Enable Local latexdiff PDF on macOS</div>
              <p style="margin:4px 0;">Install BasicTeX via Homebrew, then restart the server:</p>
              <pre class="log-pre" style="margin:6px 0;">brew install --cask basictex
eval "$(/usr/libexec/path_helper)"
sudo tlmgr update --self && sudo tlmgr install latexdiff ulem xcolor</pre>
            </div>`
          : '';
        const logBlock = data.log
          ? `<details open style="margin-top:10px;"><summary>Compiler Log</summary><pre class="log-pre">${escapeHtml(data.log)}</pre></details>`
          : '';
        els.pdfModalBody.innerHTML = `
          <p style="margin-top:0;color:var(--del-text);font-weight:600;">${escapeHtml(data.error || 'Compilation failed.')}</p>
          <p>You can still download a compilable <code>diff.tex</code> right now, or use <strong>Browser Print / Save PDF</strong> to save the rendered MathJax view immediately.</p>
          ${installNote}${logBlock}`;
      }
    } catch (err) {
      els.pdfModalBody.innerHTML = `<p style="color:var(--del-text);">Request failed: ${escapeHtml(String(err))}</p>`;
    }
  }

  function escapeHtml(s) {
    return s
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;');
  }

  // Event bindings
  els.leftInput.addEventListener('input', scheduleCompare);
  els.rightInput.addEventListener('input', scheduleCompare);
  els.extraMacros.addEventListener('input', scheduleCompare);

  els.compareBtn.addEventListener('click', runCompare);
  els.exampleSelect.addEventListener('change', (e) => {
    if (e.target.value) loadExample(e.target.value);
  });

  els.swapBtn.addEventListener('click', () => {
    const tmp = els.leftInput.value;
    els.leftInput.value = els.rightInput.value;
    els.rightInput.value = tmp;
    updateEditorMeta();
    runCompare();
  });

  els.clearBtn.addEventListener('click', () => {
    els.leftInput.value = '';
    els.rightInput.value = '';
    els.leftFilename.classList.add('hidden');
    els.rightFilename.classList.add('hidden');
    els.exampleSelect.value = '';
    updateEditorMeta();
    runCompare();
  });

  els.macrosToggleBtn.addEventListener('click', () => {
    els.macrosDrawer.classList.toggle('hidden');
  });

  els.collapseInputsBtn.addEventListener('click', () => {
    state.inputsCollapsed = !state.inputsCollapsed;
    els.editorsGrid.classList.toggle('hidden', state.inputsCollapsed);
    els.macrosDrawer.classList.add('hidden');
    els.collapseInputsBtn.textContent = state.inputsCollapsed ? 'Expand Editors' : 'Collapse Editors';
  });

  [els.modeRaw, els.modeRendered].forEach((btn) => {
    btn.addEventListener('click', () => {
      state.mode = btn.dataset.mode;
      els.modeRaw.classList.toggle('active', state.mode === 'raw');
      els.modeRendered.classList.toggle('active', state.mode === 'rendered');
      renderCurrentView();
    });
  });

  [els.layoutSbs, els.layoutUnified].forEach((btn) => {
    btn.addEventListener('click', () => {
      state.layout = btn.dataset.layout;
      els.layoutSbs.classList.toggle('active', state.layout === 'sbs');
      els.layoutUnified.classList.toggle('active', state.layout === 'unified');
      renderCurrentView();
    });
  });

  [els.optIgnoreWs, els.optIgnoreComments, els.optIgnoreFmt].forEach((cb) => {
    cb.addEventListener('change', runCompare);
  });

  els.optShowMathSrc.addEventListener('change', () => {
    els.diffOutput.classList.toggle('hide-math-source', !els.optShowMathSrc.checked);
  });

  els.prevHunkBtn.addEventListener('click', () => jumpHunk(-1));
  els.nextHunkBtn.addEventListener('click', () => jumpHunk(1));

  els.compilePdfBtn.addEventListener('click', runCompilePdf);
  els.downloadTexBtn.addEventListener('click', () => {
    if (state.lastDiffTex) {
      triggerDownload('diff.tex', state.lastDiffTex, 'application/x-tex;charset=utf-8');
    }
  });
  els.exportHtmlBtn.addEventListener('click', exportStandaloneHtml);
  els.printBtn.addEventListener('click', () => window.print());

  els.closeModalBtn.addEventListener('click', () => els.pdfModal.classList.add('hidden'));
  els.pdfModal.addEventListener('click', (e) => {
    if (e.target === els.pdfModal) els.pdfModal.classList.add('hidden');
  });
  els.modalDownloadTex.addEventListener('click', () => {
    if (state.lastDiffTex) {
      triggerDownload('diff.tex', state.lastDiffTex, 'application/x-tex;charset=utf-8');
    }
  });
  els.modalDownloadPdf.addEventListener('click', () => {
    if (state.lastPdfBase64) {
      triggerBase64PdfDownload('diff.pdf', state.lastPdfBase64);
    }
  });
  els.modalPrintFallback.addEventListener('click', () => {
    els.pdfModal.classList.add('hidden');
    window.print();
  });

  els.themeToggle.addEventListener('click', () => {
    const htmlEl = document.documentElement;
    const isDark = htmlEl.getAttribute('data-theme') === 'dark';
    htmlEl.setAttribute('data-theme', isDark ? 'light' : 'dark');
    els.themeToggle.textContent = isDark ? 'Dark Mode' : 'Light Mode';
  });

  function isTextEditable(el) {
    if (!el) return false;
    if (el.isContentEditable) return true;
    const tag = el.tagName;
    if (tag === 'TEXTAREA' || tag === 'SELECT') return true;
    if (tag === 'INPUT') {
      const nonText = new Set([
        'checkbox', 'radio', 'button', 'submit', 'reset', 'file', 'range', 'color',
      ]);
      return !nonText.has((el.type || 'text').toLowerCase());
    }
    return false;
  }

  // Clicking outside editable text areas blurs any focused editor so Left/Right navigation works immediately
  document.addEventListener('mousedown', (e) => {
    if (isTextEditable(document.activeElement) && !isTextEditable(e.target)) {
      document.activeElement.blur();
    }
  });

  document.addEventListener('keydown', (e) => {
    const modalOpen = !els.pdfModal.classList.contains('hidden');
    if (e.key === 'Escape') {
      if (modalOpen) {
        els.pdfModal.classList.add('hidden');
      } else if (isTextEditable(document.activeElement)) {
        document.activeElement.blur();
      }
      return;
    }

    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      e.preventDefault();
      runCompare();
      return;
    }

    if (modalOpen) return;

    if (e.altKey && e.key === 'ArrowDown') {
      e.preventDefault();
      jumpHunk(1);
      return;
    }
    if (e.altKey && e.key === 'ArrowUp') {
      e.preventDefault();
      jumpHunk(-1);
      return;
    }

    if (!e.metaKey && !e.ctrlKey && !e.altKey && !e.shiftKey && !isTextEditable(document.activeElement)) {
      if (e.key === 'ArrowLeft') {
        e.preventDefault();
        jumpHunk(-1);
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        jumpHunk(1);
      }
    }
  });

  // Tab lifecycle (refresh-safe auto-shutdown when last tab closes) & Quit Server
  const tabId = (window.crypto && crypto.randomUUID)
    ? crypto.randomUUID()
    : `tab_${Date.now()}_${Math.random().toString(36).slice(2)}`;
  let tabClosedSent = false;
  let serverStopped = false;

  function registerTab() {
    if (serverStopped) return;
    tabClosedSent = false;
    fetch('/api/tab-open', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tab_id: tabId }),
    }).catch(() => {});
  }

  function notifyTabClose() {
    if (tabClosedSent || serverStopped) return;
    tabClosedSent = true;
    const payload = JSON.stringify({ tab_id: tabId });
    if (navigator.sendBeacon) {
      const blob = new Blob([payload], { type: 'application/json' });
      navigator.sendBeacon('/api/tab-close', blob);
    } else {
      fetch('/api/tab-close', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: payload,
        keepalive: true,
      }).catch(() => {});
    }
  }

  window.addEventListener('pagehide', notifyTabClose);
  window.addEventListener('pageshow', (e) => {
    if (e.persisted) registerTab();
  });

  if (els.quitServerBtn) {
    els.quitServerBtn.addEventListener('click', async () => {
      if (serverStopped) return;
      serverStopped = true;
      els.quitServerBtn.disabled = true;
      els.quitServerBtn.textContent = 'Stopping…';
      try {
        await fetch('/api/shutdown', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ tab_id: tabId }),
        });
      } catch {
        // Server may close the connection right as it shuts down
      }
      els.texBadge.textContent = 'Server Stopped';
      els.texBadge.className = 'status-pill warn';
      els.quitServerBtn.textContent = 'Stopped';
      els.diffOutput.innerHTML = `
        <div class="server-stopped-banner">
          <h3>LaTeX CompaReTool server has stopped</h3>
          <p>You can safely close this browser tab now, or relaunch <strong>LaTeXCompare.app</strong> anytime.</p>
        </div>`;
      setTimeout(() => { window.close(); }, 300);
    });
  }

  function bindEditorHeightSync(taA, taB) {
    if (!taA || !taB || typeof ResizeObserver === 'undefined') return;
    let activeResizer = null;
    let syncing = false;

    taA.addEventListener('pointerdown', () => { activeResizer = taA; });
    taB.addEventListener('pointerdown', () => { activeResizer = taB; });
    const clearActive = () => {
      requestAnimationFrame(() => { activeResizer = null; });
    };
    window.addEventListener('pointerup', clearActive);
    window.addEventListener('pointercancel', clearActive);

    const syncFrom = (src, dst) => {
      if (syncing) return;
      const h = src.offsetHeight;
      if (!h) return;
      if (Math.abs(dst.offsetHeight - h) >= 1) {
        syncing = true;
        dst.style.height = `${h}px`;
        requestAnimationFrame(() => { syncing = false; });
      }
    };

    const ro = new ResizeObserver((entries) => {
      if (activeResizer) {
        const other = activeResizer === taA ? taB : taA;
        syncFrom(activeResizer, other);
        return;
      }
      for (const entry of entries) {
        if (entry.target === taA && taA.style.height) {
          syncFrom(taA, taB);
        } else if (entry.target === taB && taB.style.height) {
          syncFrom(taB, taA);
        }
      }
    });
    ro.observe(taA);
    ro.observe(taB);
  }

  bindEditorHeightSync(els.leftInput, els.rightInput);

  registerTab();
  fetchCapabilities();
  fetchExamples();
  updateEditorMeta();
})();
