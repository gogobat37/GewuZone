// GewuWeb ES Module: ux-shell.js (eager · zero-build native ESM)
export function mount(ctx) {
  const { $, state } = ctx;
  const apiGet = (...a) => ctx.apiGet(...a);
  const apiPost = (...a) => ctx.apiPost(...a);
  const buildImportDomainForm = (...a) => ctx.buildImportDomainForm(...a);
  const domainIcon = (...a) => ctx.domainIcon(...a);
  const escapeHtml = (...a) => ctx.escapeHtml(...a);
  const fmtGateCode = (...a) => ctx.fmtGateCode(...a);
  const fmtGateFull = (...a) => ctx.fmtGateFull(...a);
  const goDomainsHome = (...a) => ctx.goDomainsHome(...a);
  const loadDomainsOverview = (...a) => ctx.loadDomainsOverview(...a);
  const openDeleteTaskModal = (...a) => ctx.openDeleteTaskModal(...a);
  const openDeliverableView = (...a) => ctx.openDeliverableView(...a);
  const openDomainDetail = (...a) => ctx.openDomainDetail(...a);
  const openFullCanvasCreateDomain = (...a) => ctx.openFullCanvasCreateDomain(...a);
  const openSettingsModal = (...a) => ctx.openSettingsModal(...a);
  const openTaskSideQuest = (...a) => ctx.openTaskSideQuest(...a);
  const quickStartZeroFrictionTask = (...a) => ctx.quickStartZeroFrictionTask(...a);
  const renderDomainRingHtml = (...a) => ctx.renderDomainRingHtml(...a);
  const renderDomainsSpace = (...a) => ctx.renderDomainsSpace(...a);
  const showToast = (...a) => ctx.showToast(...a);
  const switchNav = (...a) => ctx.switchNav(...a);

// ================= Pending Signoffs Modal (🔔 待我拍板) =================

function openPendingModal() {
  $("modal-pending").classList.remove("hidden");
  loadPending();
}

async function loadPending() {
  const d = await apiGet("/api/pending");
  state.pendingData = d || {};
  const tks = d.pending_tickets || [];
  const gts = d.pending_gates || [];
  const qs = d.pending_questions || [];
  const total = tks.length + gts.length + qs.length;

  const badge = $("badge-pending-total");
  if (badge) {
    badge.textContent = String(total);
    badge.classList.toggle("hidden", total === 0);
  }

  const tkBox = $("pending-tickets-box");
  const gtBox = $("pending-gates-box");
  const qBox = $("pending-questions-box");
  if (!tkBox || !gtBox || !qBox) return;
  tkBox.innerHTML = ""; gtBox.innerHTML = ""; qBox.innerHTML = "";

  if (!gts.length) gtBox.innerHTML = "<div class='card-meta'>暂无待人工盖章门禁</div>";
  gts.forEach((g) => {
    const c = document.createElement("div"); c.className = "card";
    c.innerHTML = `<div class="card-title"><span>${escapeHtml(g.domain)} · ${escapeHtml(g.gate)}</span><span class="badge badge-sealed">待盖章</span></div><div class="card-meta">任务=${escapeHtml(g.scope)}</div>`;
    const grp = document.createElement("div"); grp.className = "btn-group";
    const b1 = document.createElement("button"); b1.className = "btn btn-sm btn-primary"; b1.textContent = "✍️ 盖章放行";
    b1.onclick = async () => {
      b1.disabled = true;
      try {
        const r = await apiPost("/api/signoff-gate", { domain: g.cli_alias || g.alias || g.domain, scope: g.scope, gate: g.gate, expected_sha: g.pack_digest, ...(g.package ? { package: g.package } : {}) });
        showToast(r.ok ? `已盖章放行 ${g.domain} ${g.gate}` : (r.message || "签批失败"));
        await loadPending();
        await loadDomainsOverview(state.selectedDomainId);
      } finally {
        if (b1.isConnected) b1.disabled = false;
      }
    };
    const b2 = document.createElement("button"); b2.className = "btn btn-sm"; b2.textContent = "进入任务 →";
    b2.onclick = () => { $("modal-pending").classList.add("hidden"); openTaskSideQuest(g.domain, g.scope, g.scope); };
    grp.append(b1, b2); c.appendChild(grp); gtBox.appendChild(c);
  });

  if (!tks.length) tkBox.innerHTML = "<div class='card-meta'>暂无待前置审阅工单</div>";
  tks.forEach((t) => {
    const c = document.createElement("div"); c.className = "card";
    c.innerHTML = `<div class="card-title"><span>${escapeHtml(t.id)} · ${escapeHtml(t.title || "")}</span><span class="badge">${escapeHtml(t.object_type || "ticket")}</span></div><div class="card-meta">scope=${escapeHtml(t.scope)}</div>`;
    const grp = document.createElement("div"); grp.className = "btn-group";
    const b1 = document.createElement("button"); b1.className = "btn btn-sm btn-primary"; b1.textContent = "批准前置审阅";
    b1.onclick = async () => {
      b1.disabled = true;
      const r = await apiPost("/api/approve-ticket", { scope: t.scope, id: t.id, expected_sha: t.expected_sha || t.approval_sha256 || t.body_sha256, decision: "approved" });
      showToast(r.ok ? `已批准 ${t.id}` : (r.message || "审批失败"));
      loadPending();
    };
    const b2 = document.createElement("button"); b2.className = "btn btn-sm btn-danger"; b2.textContent = "驳回";
    b2.onclick = async () => {
      b2.disabled = true;
      const r = await apiPost("/api/approve-ticket", { scope: t.scope, id: t.id, expected_sha: t.expected_sha || t.approval_sha256 || t.body_sha256, decision: "rejected" });
      showToast(r.ok ? `已驳回 ${t.id}` : (r.message || "操作失败"));
      loadPending();
    };
    grp.append(b1, b2); c.appendChild(grp); tkBox.appendChild(c);
  });

  if (!qs.length) qBox.innerHTML = "<div class='card-meta'>暂无待裁决必清疑问或试运行卡</div>";
  qs.forEach((q) => {
    const c = document.createElement("div"); c.className = "card";
    const domAlias = q.cli_alias || q.alias || q.domain || "research";
    const expSha = q.expected_sha || q.approval_sha256 || q.body_sha256 || "";
    c.innerHTML = `<div class="card-title"><span>${escapeHtml(q.id)} · ${escapeHtml(q.title || "")}</span><span class="badge badge-sealed">${q.status === "provisional" ? "试运行卡" : "必清疑问"}</span></div>`;
    if (q.status === "provisional") {
      const bg = document.createElement("div"); bg.className = "btn-group";
      const ba = document.createElement("button"); ba.className = "btn btn-sm btn-primary"; ba.textContent = "确认采纳";
      ba.onclick = async () => {
        ba.disabled = true;
        try {
          const r = await apiPost("/api/transition-card", { domain: domAlias, scope: q.scope || "", id: q.id, expected_sha: expSha, target_status: "confirmed" });
          showToast(r.ok ? `已采纳 ${q.id}` : (r.message || r.error_code));
          await loadPending();
        } finally { if (ba.isConnected) ba.disabled = false; }
      };
      const br = document.createElement("button"); br.className = "btn btn-sm btn-danger"; br.textContent = "退回修订";
      br.onclick = async () => {
        br.disabled = true;
        try {
          const r = await apiPost("/api/transition-card", { domain: domAlias, scope: q.scope || "", id: q.id, expected_sha: expSha, target_status: "revising" });
          showToast(r.ok ? `已退回 ${q.id}` : (r.message || r.error_code));
          await loadPending();
        } finally { if (br.isConnected) br.disabled = false; }
      };
      bg.append(ba, br); c.appendChild(bg);
    }
    const qList = Array.isArray(q.questions) ? q.questions : (Array.isArray(q.open_questions) ? q.open_questions : []);
    qList.forEach((qItem, idx) => {
      const qText = typeof qItem === "string" ? qItem : (qItem.question || qItem.text || JSON.stringify(qItem));
      const ql = document.createElement("div"); ql.className = "card-meta"; ql.style.color = "var(--warn-text)";
      ql.textContent = `Q${idx + 1}: ${qText}`;
      c.appendChild(ql);
      const row = document.createElement("div"); row.className = "q-row";
      const inp = document.createElement("input"); inp.type = "text"; inp.placeholder = "输入你的裁决意见…";
      const btn = document.createElement("button"); btn.className = "btn btn-sm btn-primary"; btn.textContent = "提交裁决";
      btn.onclick = async () => {
        const ans = inp.value.trim();
        if (!ans) return;
        btn.disabled = true;
        try {
          const r = await apiPost("/api/resolve-question", { domain: domAlias, scope: q.scope || "", id: q.id, expected_sha: expSha, question_index: idx, answer: ans });
          showToast(r.ok ? `已回写裁决至 ${q.id}` : (r.message || r.error_code));
          await loadPending();
        } finally { if (btn.isConnected) btn.disabled = false; }
      };
      row.append(inp, btn); c.appendChild(row);
    });
    qBox.appendChild(c);
  });
}

// ================= Stitch Bespoke Custom Select (Zero Native OS Select Arrows!) =================

const _STITCH_CHEVRON_SVG = `<svg viewBox="0 0 24 24" width="100%" height="100%" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>`;
let _openSelectMenu = null;
let _openSelectBtn = null;

function closeStitchSelectMenu() {
  if (_openSelectMenu) {
    _openSelectMenu.remove();
    _openSelectMenu = null;
  }
  if (_openSelectBtn) {
    _openSelectBtn.classList.remove("open");
    _openSelectBtn.setAttribute("aria-expanded", "false");
    _openSelectBtn = null;
  }
}

function syncStitchSelect(sel) {
  const btn = sel && sel._stitchBtn;
  if (!btn) return;
  const lbl = btn.querySelector(".stitch-select-lbl");
  const opt = sel.options[sel.selectedIndex] || sel.options[0];
  const txt = opt ? opt.textContent : "";
  if (lbl) lbl.textContent = txt || "请选择";
  btn.title = sel.title ? `${sel.title}${txt ? `：${txt}` : ""}` : txt;
  btn.disabled = !!sel.disabled;
}

function openStitchSelectMenu(sel, btn) {
  if (_openSelectBtn === btn) {
    closeStitchSelectMenu();
    return;
  }
  closeStitchSelectMenu();
  if (sel.disabled || !sel.options.length) return;

  const menu = document.createElement("div");
  menu.className = "stitch-select-menu";
  menu.setAttribute("role", "listbox");

  Array.from(sel.options).forEach((opt, idx) => {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "stitch-select-opt" + (idx === sel.selectedIndex ? " selected" : "");
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", idx === sel.selectedIndex ? "true" : "false");
    item.innerHTML = `<span class="stitch-select-opt-txt">${escapeHtml(opt.textContent || "")}</span>${idx === sel.selectedIndex ? `<span class="stitch-select-opt-chk">✓</span>` : ""}`;
    item.onclick = (ev) => {
      ev.stopPropagation();
      const changed = sel.selectedIndex !== idx;
      sel.selectedIndex = idx;
      syncStitchSelect(sel);
      closeStitchSelectMenu();
      if (changed) sel.dispatchEvent(new Event("change", { bubbles: true }));
    };
    menu.appendChild(item);
  });

  document.body.appendChild(menu);
  btn.classList.add("open");
  btn.setAttribute("aria-expanded", "true");
  _openSelectMenu = menu;
  _openSelectBtn = btn;

  const rect = btn.getBoundingClientRect();
  const mRect = menu.getBoundingClientRect();
  const minW = Math.max(rect.width, 176);
  menu.style.minWidth = `${Math.round(minW)}px`;
  const finalW = Math.max(minW, mRect.width);
  const left = Math.max(10, Math.min(rect.left, window.innerWidth - finalW - 10));
  const spaceBelow = window.innerHeight - rect.bottom - 12;
  const spaceAbove = rect.top - 12;
  const openUp = spaceBelow < Math.min(240, mRect.height + 8) && spaceAbove > spaceBelow;
  menu.style.left = `${Math.round(left)}px`;
  if (openUp) {
    menu.style.bottom = `${Math.round(window.innerHeight - rect.top + 6)}px`;
    menu.style.maxHeight = `${Math.max(140, Math.min(290, spaceAbove - 8))}px`;
  } else {
    menu.style.top = `${Math.round(rect.bottom + 6)}px`;
    menu.style.maxHeight = `${Math.max(140, Math.min(290, spaceBelow - 8))}px`;
  }
}

function enhanceStitchSelect(sel) {
  if (!sel || sel.tagName !== "SELECT" || sel._stitchEnhanced || !sel.parentNode) return;
  sel._stitchEnhanced = true;

  const wrap = document.createElement("span");
  wrap.className = "stitch-select-wrap";
  if (sel.classList.contains("ghost-select")) wrap.classList.add("is-ghost");
  else if (sel.classList.contains("pill-select")) wrap.classList.add("is-pill");
  if (sel.style.flex) wrap.style.flex = sel.style.flex;
  if (sel.style.minWidth) wrap.style.minWidth = sel.style.minWidth;
  if (sel.style.maxWidth) wrap.style.maxWidth = sel.style.maxWidth;
  if (sel.style.width) wrap.style.width = sel.style.width;

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "stitch-select-btn";
  btn.setAttribute("aria-haspopup", "listbox");
  btn.setAttribute("aria-expanded", "false");
  btn.innerHTML = `<span class="stitch-select-lbl"></span><span class="stitch-select-chev" aria-hidden="true">${_STITCH_CHEVRON_SVG}</span>`;
  btn.onclick = (ev) => {
    ev.stopPropagation();
    openStitchSelectMenu(sel, btn);
  };

  sel.parentNode.insertBefore(wrap, sel);
  wrap.appendChild(sel);
  wrap.appendChild(btn);
  sel.classList.add("stitch-native-hidden");
  sel._stitchBtn = btn;

  // Intercept programmatic `sel.value = ...` & `sel.selectedIndex = ...` so trigger label stays 100% in sync!
  const proto = HTMLSelectElement.prototype;
  const valDesc = Object.getOwnPropertyDescriptor(proto, "value");
  if (valDesc && valDesc.get && valDesc.set) {
    Object.defineProperty(sel, "value", {
      configurable: true,
      get() { return valDesc.get.call(this); },
      set(v) { valDesc.set.call(this, v); syncStitchSelect(this); },
    });
  }
  const idxDesc = Object.getOwnPropertyDescriptor(proto, "selectedIndex");
  if (idxDesc && idxDesc.get && idxDesc.set) {
    Object.defineProperty(sel, "selectedIndex", {
      configurable: true,
      get() { return idxDesc.get.call(this); },
      set(v) { idxDesc.set.call(this, v); syncStitchSelect(this); },
    });
  }

  sel.addEventListener("change", () => syncStitchSelect(sel));
  const optObs = new MutationObserver(() => syncStitchSelect(sel));
  optObs.observe(sel, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["disabled", "selected", "label"] });
  sel._stitchObs = optObs;
  syncStitchSelect(sel);
}

function initStitchSelectEnhancer() {
  document.querySelectorAll("select").forEach((s) => enhanceStitchSelect(s));
  const pendingAdd = new Set();
  const pendingRem = new Set();
  let rafId = 0;
  const flushSelectObs = () => {
    rafId = 0;
    pendingAdd.forEach((n) => {
      if (!n.isConnected) return;
      if (n.tagName === "SELECT") enhanceStitchSelect(n);
      else if (n.getElementsByTagName) {
        const list = n.getElementsByTagName("select");
        for (let i = 0; i < list.length; i++) enhanceStitchSelect(list[i]);
      }
    });
    pendingAdd.clear();
    pendingRem.forEach((n) => {
      if (n.isConnected) return; // moved, not detached
      if (n.tagName === "SELECT" && n._stitchObs) { n._stitchObs.disconnect(); n._stitchObs = null; }
      else if (n.getElementsByTagName) {
        const list = n.getElementsByTagName("select");
        for (let i = 0; i < list.length; i++) {
          const s = list[i];
          if (!s.isConnected && s._stitchObs) { s._stitchObs.disconnect(); s._stitchObs = null; }
        }
      }
    });
    pendingRem.clear();
    if (_openSelectMenu && _openSelectBtn && !_openSelectBtn.isConnected) {
      closeStitchSelectMenu();
    }
  };
  const domObs = new MutationObserver((muts) => {
    let dirty = false;
    for (let i = 0; i < muts.length; i++) {
      const m = muts[i];
      if (m.target && m.target.nodeType === 1 && m.target.closest("#chat-stream, .md-reader, #jrn-paper-scroll")) continue;
      for (let j = 0; j < m.addedNodes.length; j++) {
        const n = m.addedNodes[j];
        if (n.nodeType !== 1) continue;
        if (n.tagName === "SELECT" || n.childElementCount > 0) {
          pendingAdd.add(n);
          dirty = true;
        }
      }
      for (let j = 0; j < m.removedNodes.length; j++) {
        const n = m.removedNodes[j];
        if (n.nodeType !== 1) continue;
        if (n.tagName === "SELECT" || n.childElementCount > 0) {
          pendingRem.add(n);
          dirty = true;
        }
      }
    }
    if (dirty && !rafId) rafId = requestAnimationFrame(flushSelectObs);
  });
  domObs.observe(document.body, { childList: true, subtree: true });

  document.addEventListener("click", (e) => {
    if (_openSelectMenu && !e.target.closest(".stitch-select-menu") && !e.target.closest(".stitch-select-btn")) {
      closeStitchSelectMenu();
    }
  });
  window.addEventListener("resize", closeStitchSelectMenu);
  document.addEventListener("scroll", (e) => {
    // Only close if the scrolling container actually contains the open select trigger (do NOT close when #chat-stream scrolls during streaming!)
    if (_openSelectMenu && e.target !== _openSelectMenu && _openSelectBtn && e.target && typeof e.target.contains === "function" && e.target.contains(_openSelectBtn)) {
      closeStitchSelectMenu();
    }
  }, true);
}

// ================= Stitch UX Enhancements: Theme, Resizer, Recent Popover, Command Palette (⌘K), Auto-Grow =================

function applyTheme(theme) {
  const isDark = theme === "dark";
  document.documentElement.classList.toggle("dark", isDark);
  try { localStorage.setItem("gewu:theme", isDark ? "dark" : "light"); } catch (_) {}
  const btn = $("btn-theme-toggle");
  if (btn) {
    btn.textContent = isDark ? "☀️" : "🌙";
    btn.title = isDark ? "切换为浅色主题（日间默认）" : "切换为深色主题";
  }
  if (state.activeNav === "domains" && ["detail", "task", "create_draft"].includes(state.domSubView)) {
    renderDomainsSpace();
  }
}

function toggleTheme() {
  applyTheme(document.documentElement.classList.contains("dark") ? "light" : "dark");
}

function closeRecentPopover() {
  $("recent-popover")?.classList.add("hidden");
}

function toggleRecentPopover() {
  const pop = $("recent-popover");
  if (!pop) return;
  pop.classList.toggle("hidden");
}

function autoGrowChatInput() {
  const inp = $("chat-input");
  if (!inp) return;
  inp.style.height = "auto";
  const next = Math.max(46, Math.min(180, inp.scrollHeight));
  inp.style.height = `${next}px`;
}

function initPaneResizer() {
  const handle = $("pane-resizer");
  const root = document.documentElement;
  if (!handle) return;
  const clampWidth = (w) => {
    const maxW = Math.min(680, Math.max(320, Math.round(window.innerWidth - 460)));
    return Math.max(320, Math.min(maxW, w));
  };
  try {
    const saved = Number(localStorage.getItem("gewu:copilot-width"));
    if (Number.isFinite(saved) && saved >= 320 && saved <= 680) {
      root.style.setProperty("--copilot-width", `${clampWidth(saved)}px`);
    }
  } catch (_) {}

  window.addEventListener("resize", () => {
    const curW = parseInt(getComputedStyle(root).getPropertyValue("--copilot-width"), 10);
    if (Number.isFinite(curW)) {
      const next = clampWidth(curW);
      if (next !== curW) root.style.setProperty("--copilot-width", `${next}px`);
    }
  });

  handle.addEventListener("dblclick", () => {
    root.style.setProperty("--copilot-width", "380px");
    try { localStorage.removeItem("gewu:copilot-width"); } catch (_) {}
    showToast("已恢复默认副驾宽度", 1500);
  });

  handle.addEventListener("pointerdown", (ev) => {
    if (ev.button !== 0) return;
    ev.preventDefault();
    try { handle.setPointerCapture(ev.pointerId); } catch (_) {}
    handle.classList.add("dragging");
    document.body.classList.add("col-resizing");
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";

    const onMove = (me) => {
      const w = Math.round(window.innerWidth - me.clientX - 20);
      root.style.setProperty("--copilot-width", `${clampWidth(w)}px`);
    };
    const onUp = (ue) => {
      try { handle.releasePointerCapture(ue.pointerId); } catch (_) {}
      handle.classList.remove("dragging");
      document.body.classList.remove("col-resizing");
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
      const curW = parseInt(getComputedStyle(root).getPropertyValue("--copilot-width"), 10);
      if (Number.isFinite(curW)) {
        try { localStorage.setItem("gewu:copilot-width", String(curW)); } catch (_) {}
      }
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
  });
}

function bindTreeResizer(handle, containerEl, { cssVar, storageKey, defaultWidth = 300, minWidth = 180, maxWidth = 640, minRightWidth = 260, label = "文件树" } = {}) {
  if (!handle || !containerEl || !cssVar) return;
  const root = document.documentElement;
  const clampWidth = (w) => {
    const rect = containerEl.getBoundingClientRect();
    const availMax = rect.width > 0 ? Math.max(minWidth, Math.round(rect.width - minRightWidth)) : maxWidth;
    const hi = Math.min(maxWidth, availMax);
    return Math.max(minWidth, Math.min(hi, Math.round(w)));
  };
  try {
    const saved = Number(localStorage.getItem(storageKey));
    if (Number.isFinite(saved) && saved >= minWidth && saved <= maxWidth) {
      root.style.setProperty(cssVar, `${clampWidth(saved)}px`);
    }
  } catch (_) {}

  handle.addEventListener("dblclick", () => {
    root.style.setProperty(cssVar, `${defaultWidth}px`);
    try { localStorage.removeItem(storageKey); } catch (_) {}
    showToast(`已恢复默认${label}宽度`, 1500);
  });

  handle.addEventListener("pointerdown", (ev) => {
    if (ev.button !== 0) return;
    ev.preventDefault();
    try { handle.setPointerCapture(ev.pointerId); } catch (_) {}
    handle.classList.add("dragging");
    document.body.classList.add("col-resizing");
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";

    const onMove = (me) => {
      const rect = containerEl.getBoundingClientRect();
      if (rect.width <= 0) return;
      const w = me.clientX - rect.left;
      root.style.setProperty(cssVar, `${clampWidth(w)}px`);
    };
    const onUp = (ue) => {
      try { handle.releasePointerCapture(ue.pointerId); } catch (_) {}
      handle.classList.remove("dragging");
      document.body.classList.remove("col-resizing");
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
      const curW = parseInt(getComputedStyle(root).getPropertyValue(cssVar), 10);
      if (Number.isFinite(curW)) {
        try { localStorage.setItem(storageKey, String(curW)); } catch (_) {}
      }
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
  });
}

function initVolTreeResizer() {
  const handle = $("vol-tree-resizer");
  const layout = handle?.closest(".vol-browser-layout");
  if (!handle || !layout) return;
  bindTreeResizer(handle, layout, {
    cssVar: "--vol-tree-width",
    storageKey: "gewu:vol-tree-width",
    defaultWidth: 300,
    minWidth: 180,
    maxWidth: 640,
    label: "文件树",
  });
}

let _cmdPaletteItems = [];
let _cmdPaletteIdx = 0;

function closeCmdPalette() {
  $("modal-cmd-palette")?.classList.add("hidden");
}

function openCmdPalette() {
  closeRecentPopover();
  const modal = $("modal-cmd-palette");
  const inp = $("cmd-palette-input");
  if (!modal || !inp) return;
  modal.classList.remove("hidden");
  inp.value = "";
  _cmdPaletteIdx = 0;
  renderCmdPalette("");
  setTimeout(() => inp.focus(), 10);
}

function renderCmdPalette(query = "") {
  const listEl = $("cmd-palette-list");
  if (!listEl) return;
  const q = String(query || "").trim().toLowerCase();
  const groups = [];

  const isDark = document.documentElement.classList.contains("dark");
  const actions = [
    { ico: "✨", title: "新建舱", sub: "工作舱 · 全画布草稿", run: () => openFullCanvasCreateDomain() },
    { ico: isDark ? "☀️" : "🌙", title: isDark ? "切换为浅色主题" : "切换为深色主题", sub: "外观", run: () => toggleTheme() },
    { ico: "🔔", title: "打开待我拍板中心", sub: "审批与裁决", run: () => openPendingModal() },
    { ico: "⚙️", title: "打开设置与引擎", sub: "⌘,", run: () => openSettingsModal() },
    { ico: "⌘", title: "切换本地终端", sub: "Ctrl+`", run: () => $("terminal-drawer")?.classList.toggle("hidden") },
    { ico: ctx.viIconHtml ? ctx.viIconHtml("mono", 16) : "🏛️", title: "前往工作舱总览", sub: "WorkPods · 页面", run: () => goDomainsHome() },
    { ico: "⚡", title: "前往实时任务中心", sub: "页面", run: () => switchNav("tasks") },
    { ico: "▤", title: "前往交付物（浏览数据卷）", sub: "页面", run: () => switchNav("deliverables") },
    { ico: ctx.viIconHtml ? ctx.viIconHtml("chronicle", 16) : "📓", title: "前往工作日志（随手记录与主题文档）", sub: "页面", run: () => switchNav("journal") },
    { ico: "🌐", title: "前往协同广场", sub: "页面", run: () => switchNav("peer") },
  ].filter((x) => !q || x.title.toLowerCase().includes(q) || x.sub.toLowerCase().includes(q));
  if (actions.length) groups.push({ label: "快捷操作与页面", items: actions });

  const domItems = (state.domOverview || [])
    .filter((d) => !q || (d.title || "").toLowerCase().includes(q) || (d.domain_id || "").toLowerCase().includes(q) || (d.story_summary || "").toLowerCase().includes(q))
    .slice(0, 8)
    .map((d) => ({
      ico: ctx.domainIconHtml ? ctx.domainIconHtml(d, 16) : domainIcon(d),
      title: d.title || d.domain_id,
      sub: `${d.gate_count} 关 · ${(d.tasks_preview || []).length} 任务`,
      run: () => openDomainDetail(d.domain_id),
    }));
  if (domItems.length) groups.push({ label: "工作舱 · WorkPods", items: domItems });

  const taskItems = (state.recentTasks || [])
    .filter((t) => !q || (t.title || "").toLowerCase().includes(q) || (t.scope || "").toLowerCase().includes(q) || (t.domain || "").toLowerCase().includes(q))
    .slice(0, 8)
    .map((t) => ({
      ico: "📋",
      title: t.title || t.scope,
      sub: `${t.domain} · ${t.deliverables_count || 0} 交付物`,
      run: () => openTaskSideQuest(t.domain, t.scope, t.title || t.scope, { topic: t.topic || "" }),
    }));
  if (taskItems.length) groups.push({ label: "最近任务", items: taskItems });

  const delivItems = (state.recentDeliverables || [])
    .filter((f) => !q || (f.display_name || "").toLowerCase().includes(q) || (f.task_title || "").toLowerCase().includes(q) || (f.rel_path || "").toLowerCase().includes(q))
    .slice(0, 8)
    .map((f) => ({
      ico: f.bucket === "deliverables" ? "📦" : "📄",
      title: f.display_name,
      sub: f.task_title || f.domain,
      run: () => openDeliverableView(f.domain, f.scope, f.task_title || f.scope, f.rel_path, { topic: f.topic || "" }),
    }));
  if (delivItems.length) groups.push({ label: "最新交付物", items: delivItems });

  listEl.innerHTML = "";
  _cmdPaletteItems = [];
  if (!groups.length) {
    listEl.innerHTML = `<div class="muted-sm" style="padding:20px;text-align:center">未找到匹配项</div>`;
    return;
  }
  groups.forEach((grp) => {
    const lbl = document.createElement("div");
    lbl.className = "cmd-group-lbl";
    lbl.textContent = grp.label;
    listEl.appendChild(lbl);
    grp.items.forEach((it) => {
      const idx = _cmdPaletteItems.length;
      _cmdPaletteItems.push(it);
      const b = document.createElement("button");
      b.type = "button";
      b.className = "cmd-item" + (idx === _cmdPaletteIdx ? " active" : "");
      b.dataset.cmdIdx = String(idx);
      b.innerHTML = `<span class="cmd-item-left"><span>${it.ico}</span><span class="cmd-item-title">${escapeHtml(it.title)}</span></span><span class="cmd-item-sub">${escapeHtml(it.sub)}</span>`;
      b.onmouseenter = () => {
        _cmdPaletteIdx = idx;
        listEl.querySelectorAll(".cmd-item").forEach((el) => el.classList.toggle("active", Number(el.dataset.cmdIdx) === _cmdPaletteIdx));
      };
      b.onclick = () => {
        closeCmdPalette();
        it.run();
      };
      listEl.appendChild(b);
    });
  });
}


function handleCmdPaletteInput(val) {
  _cmdPaletteIdx = 0;
  renderCmdPalette(val);
}

function handleCmdPaletteKeydown(e) {
  if (!_cmdPaletteItems.length) return;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    _cmdPaletteIdx = e.key === "ArrowDown"
      ? (_cmdPaletteIdx + 1) % _cmdPaletteItems.length
      : (_cmdPaletteIdx - 1 + _cmdPaletteItems.length) % _cmdPaletteItems.length;
    const listEl = $("cmd-palette-list");
    let act = null;
    listEl?.querySelectorAll(".cmd-item").forEach((el) => {
      const isA = Number(el.dataset.cmdIdx) === _cmdPaletteIdx;
      el.classList.toggle("active", isA);
      if (isA) act = el;
    });
    if (act) act.scrollIntoView({ block: "nearest" });
  } else if (e.key === "Enter" && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    const hit = _cmdPaletteItems[_cmdPaletteIdx];
    if (hit) { closeCmdPalette(); hit.run(); }
  }
}

// ================= WorkPods Overview (Expanded/Compact/Grid/All + Pin + Visibility) =================

const _WP_PIN_KEY = "gewu:workpods:pinned";
const _WP_HIDE_KEY = "gewu:workpods:hidden";
const _WP_VM_KEY = "gewu:workpods:view-mode";

function _saveWorkPodPinned() {
  try { localStorage.setItem(_WP_PIN_KEY, JSON.stringify(state.domPinnedIds || [])); } catch (_) {}
}

function _saveWorkPodHidden() {
  try { localStorage.setItem(_WP_HIDE_KEY, JSON.stringify([...(state.domHiddenIds || [])])); } catch (_) {}
}

function _saveWorkPodViewMode(vm) {
  try { localStorage.setItem(_WP_VM_KEY, vm); } catch (_) {}
}

function isWorkPodPinned(domainId) {
  return (state.domPinnedIds || []).includes(domainId);
}

function isWorkPodVisibleInPrimary(domainId) {
  return !(state.domHiddenIds && state.domHiddenIds.has(domainId));
}

function toggleWorkPodPin(domainId, label = "") {
  if (!domainId) return;
  const list = Array.isArray(state.domPinnedIds) ? [...state.domPinnedIds] : [];
  const idx = list.indexOf(domainId);
  const nowPinned = idx === -1;
  if (nowPinned) list.unshift(domainId);
  else list.splice(idx, 1);
  state.domPinnedIds = list;
  _saveWorkPodPinned();
  showToast(nowPinned ? `已置顶工作舱「${label || domainId}」` : `已取消置顶「${label || domainId}」`, 1800);
  renderDomainsSpace();
}

function setWorkPodVisible(domainId, visible) {
  if (!domainId) return;
  if (!(state.domHiddenIds instanceof Set)) state.domHiddenIds = new Set();
  if (visible) state.domHiddenIds.delete(domainId);
  else state.domHiddenIds.add(domainId);
  _saveWorkPodHidden();
  renderDomainsSpace();
}

function setAllWorkPodsVisible(visible) {
  if (!(state.domHiddenIds instanceof Set)) state.domHiddenIds = new Set();
  if (visible) {
    state.domHiddenIds.clear();
  } else {
    state.domHiddenIds = new Set((state.domOverview || []).map((d) => d.domain_id).filter(Boolean));
  }
  _saveWorkPodHidden();
  showToast(visible ? "已勾选全部工作舱在前三视图展示" : "已取消全部勾选（可在「全部」随时恢复）", 2000);
  renderDomainsSpace();
}

function sortWorkPodsByPin(list) {
  const pinned = state.domPinnedIds || [];
  if (!pinned.length) return [...list];
  const rank = new Map(pinned.map((id, i) => [id, i]));
  return [...list].sort((a, b) => {
    const ra = rank.has(a.domain_id) ? rank.get(a.domain_id) : Number.MAX_SAFE_INTEGER;
    const rb = rank.has(b.domain_id) ? rank.get(b.domain_id) : Number.MAX_SAFE_INTEGER;
    return ra !== rb ? ra - rb : 0;
  });
}

function _buildWorkPodPinBtnHtml(domainId, compact = false) {
  const pinned = isWorkPodPinned(domainId);
  const title = pinned ? "取消置顶" : "置顶此工作舱";
  const label = compact ? (pinned ? "📌 已置顶" : "📌") : (pinned ? "取消置顶" : "📌 置顶");
  return `<button type="button" class="dom-pin-btn${pinned ? " active" : ""}${compact && !pinned ? " is-icon" : ""}" data-pin-dom="${escapeHtml(domainId)}" title="${title}" aria-pressed="${pinned ? "true" : "false"}">${label}</button>`;
}

function renderDomainsOverview(container) {
  container.innerHTML = "";
  const inner = document.createElement("div");
  inner.className = "stage-inner";

  const vm = ["grid", "compact", "expanded", "all"].includes(state.domViewMode) ? state.domViewMode : "expanded";
  const isAllView = vm === "all";
  const allDoms = state.domOverview || [];
  const visibleDoms = allDoms.filter((d) => isWorkPodVisibleInPrimary(d.domain_id));
  const poolForCounts = isAllView ? allDoms : visibleDoms;
  const pendingTotal = poolForCounts.reduce((acc, d) => acc + (d.pending_signoff_count || 0), 0);

  const hdr = document.createElement("div");
  hdr.className = "overview-hero-row";
  hdr.innerHTML = `
    <h1 class="hero-h1">工作舱<span class="hero-en-sub">WorkPods</span></h1>
    <div class="overview-hero-actions">
      <div class="search-pill-wrap">
        <span class="search-pill-ico" aria-hidden="true">⌕</span>
        <input id="ov-search" class="search-pill-input" type="text" placeholder="搜索工作舱、任务或标签…" value="${escapeHtml(state.domSearch)}" />
      </div>
      <button id="ov-btn-import" class="btn btn-sm">⬆️ 导入</button>
      <button id="ov-btn-create" class="btn btn-primary">＋ 新建舱</button>
    </div>
  `;
  inner.appendChild(hdr);

  const subbar = document.createElement("div");
  subbar.className = "overview-subbar";
  subbar.innerHTML = `
    <div class="segmented">
      <button class="seg-btn ${state.domFilter === "all" ? "active" : ""}" data-flt="all">${isAllView ? "全部" : "已展示"} (${poolForCounts.length})</button>
      <button class="seg-btn ${state.domFilter === "pending" ? "active" : ""}" data-flt="pending">🔔 待拍板 (${pendingTotal})</button>
    </div>
    <div class="segmented" title="切换工作舱视图">
      <button class="seg-btn ${vm === "grid" ? "active" : ""}" data-vm="grid">网格</button>
      <button class="seg-btn ${vm === "compact" ? "active" : ""}" data-vm="compact">紧凑</button>
      <button class="seg-btn ${vm === "expanded" ? "active" : ""}" data-vm="expanded">展开</button>
      <button class="seg-btn ${vm === "all" ? "active" : ""}" data-vm="all">全部 (${allDoms.length})</button>
    </div>
  `;
  inner.appendChild(subbar);

  hdr.querySelector("#ov-btn-create").onclick = () => openFullCanvasCreateDomain();
  hdr.querySelector("#ov-btn-import").onclick = () => {
    state.domDrawerMode = (state.domDrawerMode === "import" ? "" : "import");
    renderDomainsOverview(container);
  };
  const listHost = document.createElement("div");
  const isGridLayout = vm === "grid" || isAllView;
  const renderFilteredCards = () => {
    const q = state.domSearch.trim().toLowerCase();
    const basePool = isAllView ? allDoms : visibleDoms;
    const filtered = sortWorkPodsByPin(basePool.filter((d) => {
      const mTxt = !q
        || (d.title || "").toLowerCase().includes(q)
        || (d.domain_id || "").toLowerCase().includes(q)
        || (d.story_summary || "").toLowerCase().includes(q)
        || (d.gates_summary || []).some((g) => (g.name || "").toLowerCase().includes(q) || fmtGateCode(g.id).toLowerCase().includes(q))
        || (d.tasks_preview || []).some((t) =>
          (t.title || t.scope || "").toLowerCase().includes(q)
          || (t.summary || "").toLowerCase().includes(q)
          || (t.tags || []).some((tg) => String(tg).toLowerCase().includes(q))
        );
      if (!mTxt) return false;
      if (state.domFilter === "pending") return (d.pending_signoff_count || 0) > 0;
      return true;
    }));
    const listWrap = document.createElement("div");
    listWrap.className = isGridLayout ? "dom-cards-grid" : "dom-cards-stack";
    _fillOverviewCardsList(listWrap, filtered, { isGridLayout, isAllView, allDoms, visibleDoms, vm, q, container });
    listHost.replaceChildren(listWrap);
  };
  const ovSearchEl = hdr.querySelector("#ov-search");
  ovSearchEl.oninput = (e) => {
    if (e.isComposing) return;
    state.domSearch = e.target.value;
    renderFilteredCards();
  };
  ovSearchEl.addEventListener("compositionend", (e) => {
    state.domSearch = e.target.value;
    renderFilteredCards();
  });
  subbar.querySelectorAll("[data-flt]").forEach((b) => { b.onclick = () => { state.domFilter = b.dataset.flt; renderDomainsOverview(container); }; });
  subbar.querySelectorAll("[data-vm]").forEach((b) => {
    b.onclick = () => {
      state.domViewMode = b.dataset.vm;
      _saveWorkPodViewMode(state.domViewMode);
      renderDomainsOverview(container);
    };
  });

  if (state.domDrawerMode === "import") {
    const dr = document.createElement("div");
    dr.className = "card";
    dr.style.borderColor = "var(--accent)";
    buildImportDomainForm(dr, () => { state.domDrawerMode = ""; renderDomainsOverview(container); });
    inner.appendChild(dr);
  }

  if (isAllView && allDoms.length > 0) {
    const allBar = document.createElement("div");
    allBar.className = "dom-all-toolbar";
    allBar.innerHTML = `
      <span class="muted-sm">勾选的工作舱将在「网格 / 紧凑 / 展开」视图中展示，未勾选仅在「全部」展示（已勾选 <strong>${visibleDoms.length}</strong> / ${allDoms.length}）</span>
      <div class="btn-group" style="gap:6px;flex-shrink:0">
        <button type="button" class="btn btn-xs" id="btn-wp-vis-all"${visibleDoms.length === allDoms.length ? " disabled" : ""}>全选展示</button>
        <button type="button" class="btn btn-xs" id="btn-wp-vis-none"${visibleDoms.length === 0 ? " disabled" : ""}>全部取消</button>
      </div>
    `;
    allBar.querySelector("#btn-wp-vis-all").onclick = () => setAllWorkPodsVisible(true);
    allBar.querySelector("#btn-wp-vis-none").onclick = () => setAllWorkPodsVisible(false);
    inner.appendChild(allBar);
  }

  renderFilteredCards();
  inner.appendChild(listHost);
  container.appendChild(inner);
}

function _fillOverviewCardsList(listWrap, filtered, { isGridLayout, isAllView, allDoms, visibleDoms, vm, q, container }) {

  if (!filtered.length) {
    if (!isAllView && allDoms.length > 0 && visibleDoms.length === 0 && !q && state.domFilter === "all") {
      listWrap.className = "dom-cards-stack";
      listWrap.innerHTML = `<div class="card" style="text-align:center;padding:36px 24px;display:flex;flex-direction:column;align-items:center;gap:12px">
        <div class="card-meta" style="margin:0">当前未勾选要在前三视图展示的工作舱（共 ${allDoms.length} 个工作舱在「全部」中）。</div>
        <button type="button" class="btn btn-sm btn-primary" id="btn-go-all-wp">前往「全部」勾选工作舱 →</button>
      </div>`;
      listWrap.querySelector("#btn-go-all-wp").onclick = () => {
        state.domViewMode = "all";
        _saveWorkPodViewMode("all");
        renderDomainsOverview(container);
      };
    } else {
      listWrap.className = "dom-cards-stack";
      listWrap.innerHTML = `<div class="card" style="text-align:center;padding:36px 24px"><div class="card-meta" style="margin:0">没有匹配的工作舱。点击右上角「＋ 新建舱」即可用大白话创建专属工作舱。</div></div>`;
    }
  } else {
    filtered.forEach((d) => {
      const pinned = isWorkPodPinned(d.domain_id);
      const visInMain = isWorkPodVisibleInPrimary(d.domain_id);
      const card = document.createElement("div");
      card.className = "dom-ov-card"
        + (isGridLayout ? " is-grid" : "")
        + (isAllView ? " is-all-mode" : "")
        + (pinned ? " is-pinned" : "")
        + (isAllView && !visInMain ? " is-hidden-in-main" : "");
      const pCnt = d.pending_signoff_count || 0;
      const tasks = d.tasks_preview || [];
      const doneCnt = tasks.filter((t) => !!t.all_gates_passed).length;
      const inProgCnt = Math.max(0, tasks.length - doneCnt - pCnt);
      const metaBadges = `${d.gate_count} 关${d.branch_count > 0 ? ` · ${d.branch_count} 支线` : ""}${d.loopback_count > 0 ? ` · ${d.loopback_count} 回跳` : ""}`;

      if (isGridLayout) {
        card.style.cursor = "pointer";
        const visChkHtml = isAllView
          ? `<label class="dom-vis-check${visInMain ? " checked" : ""}" title="${visInMain ? "已勾选：在网格/紧凑/展开中展示（点击取消）" : "未勾选：仅在全部视图展示（点击勾选）"}"><input type="checkbox" data-vis-chk="1" ${visInMain ? "checked" : ""} /><span>${visInMain ? "前三展示" : "仅全部"}</span></label>`
          : "";
        card.innerHTML = `
          ${isAllView ? `<div class="dom-all-card-top">${visChkHtml}${_buildWorkPodPinBtnHtml(d.domain_id, false)}</div>` : ""}
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px">
            ${renderDomainRingHtml(d)}
            <div class="row-gap" style="gap:6px;flex-shrink:0">
              ${!isAllView ? _buildWorkPodPinBtnHtml(d.domain_id, true) : ""}
              ${pCnt > 0 ? `<span class="badge badge-sealed">🔔 ${pCnt} 待拍板</span>` : `<span class="badge">${d.is_overlay ? "自定义" : "标准域"}</span>`}
            </div>
          </div>
          <div>
            <div class="dom-ov-title">${pinned && isAllView ? `<span class="dom-pin-mark" title="已置顶">📌</span>` : ""}${escapeHtml(d.title || d.domain_id)}</div>
            <div class="dom-ov-story">${escapeHtml(d.story_summary || metaBadges)}</div>
          </div>
          <div style="margin-top:auto;padding-top:12px;border-top:1px solid var(--border);display:flex;align-items:center;justify-content:space-between;gap:8px">
            <span class="muted-sm">${d.gate_count} 关 · ${tasks.length} 任务</span>
            <span class="dom-ov-cta">进入 →</span>
          </div>
        `;
        const pinBtn = card.querySelector("[data-pin-dom]");
        if (pinBtn) pinBtn.onclick = (ev) => { ev.stopPropagation(); toggleWorkPodPin(d.domain_id, d.title || d.domain_id); };
        const visLbl = card.querySelector(".dom-vis-check");
        if (visLbl) visLbl.onclick = (ev) => ev.stopPropagation();
        const visChk = card.querySelector("[data-vis-chk]");
        if (visChk) visChk.onchange = (ev) => { ev.stopPropagation(); setWorkPodVisible(d.domain_id, !!visChk.checked); };
        card.onclick = () => openDomainDetail(d.domain_id);
        listWrap.appendChild(card);
        return;
      }

      if (vm === "compact") {
        card.style.padding = "16px 20px";
        const row = document.createElement("div");
        row.className = "dom-ov-head";
        row.innerHTML = `
          <div style="display:flex;align-items:center;gap:14px;min-width:0;flex:1">
            ${renderDomainRingHtml(d)}
            <div style="min-width:0;flex:1">
              <div class="dom-ov-title-row">
                <span class="dom-ov-title">${pinned ? `<span class="dom-pin-mark" title="已置顶">📌</span>` : ""}${escapeHtml(d.title || d.domain_id)}</span>
                <span class="badge ${d.is_overlay ? "badge-write" : ""}">${d.is_overlay ? "自定义" : "标准域"}</span>
                <span class="muted-sm">${metaBadges}</span>
              </div>
              <div class="muted-sm" style="margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(d.story_summary || "")}</div>
            </div>
          </div>
          <div class="row-gap" style="flex-shrink:0">
            ${_buildWorkPodPinBtnHtml(d.domain_id, false)}
            ${pCnt > 0 ? `<span class="badge badge-sealed">🔔 ${pCnt} 待拍板</span>` : ""}
            <span class="badge">${tasks.length} 任务</span>
            <span class="dom-ov-cta">进入域 →</span>
          </div>
        `;
        const pinBtn = row.querySelector("[data-pin-dom]");
        if (pinBtn) pinBtn.onclick = (ev) => { ev.stopPropagation(); toggleWorkPodPin(d.domain_id, d.title || d.domain_id); };
        row.onclick = () => openDomainDetail(d.domain_id);
        card.appendChild(row);
        listWrap.appendChild(card);
        return;
      }

      const head = document.createElement("div");
      head.className = "dom-ov-head";
      const gList = d.gates_summary || [];
      const gChips = gList.slice(0, 4).map((g) => {
        const code = fmtGateCode(g.display_code || g.id);
        const hasT = tasks.some((t) => t.current_gate === g.id && !t.all_gates_passed);
        return `<span class="mini-gate-chip ${hasT ? "has-task" : ""}" title="${escapeHtml(fmtGateFull(g.id, g.name))}">${escapeHtml(code)}</span>`;
      }).join(`<span class="muted-sm">›</span>`);

      head.innerHTML = `
        <div style="display:flex;align-items:center;gap:14px;flex:1;min-width:260px">
          ${renderDomainRingHtml(d)}
          <div style="min-width:0;flex:1">
            <div class="dom-ov-title-row">
              <span class="dom-ov-title">${pinned ? `<span class="dom-pin-mark" title="已置顶">📌</span>` : ""}${escapeHtml(d.title || d.domain_id)}</span>
              ${d.is_overlay ? `<span class="badge badge-write">自定义</span>` : ""}
              <span class="muted-sm">${metaBadges}</span>
            </div>
            ${d.story_summary ? `<div class="muted-sm" style="margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(d.story_summary)}</div>` : ""}
          </div>
        </div>
        <div class="row-gap" style="flex-shrink:0">
          ${_buildWorkPodPinBtnHtml(d.domain_id, false)}
          <div class="mini-gates-row">${gChips}${gList.length > 4 ? `<span class="muted-sm">+${gList.length - 4}</span>` : ""}</div>
          <span class="dom-ov-cta">进入 →</span>
        </div>
      `;
      const pinBtn = head.querySelector("[data-pin-dom]");
      if (pinBtn) pinBtn.onclick = (ev) => { ev.stopPropagation(); toggleWorkPodPin(d.domain_id, d.title || d.domain_id); };
      head.onclick = () => openDomainDetail(d.domain_id);
      card.appendChild(head);

      const strip = document.createElement("div");
      strip.className = "dom-status-strip";
      strip.innerHTML = `
        <span class="dom-status-stat"><span class="task-dot warn"></span><strong>${pCnt}</strong> 待拍板</span>
        <span class="dom-status-stat"><span class="task-dot"></span><strong>${inProgCnt}</strong> 进行中</span>
        <span class="dom-status-stat"><span class="task-dot done"></span><strong>${doneCnt}</strong> 已通关</span>
      `;
      card.appendChild(strip);

      const tBox = document.createElement("div");
      tBox.className = "embedded-tasks-box";
      if (!tasks.length) {
        tBox.innerHTML = `<div style="padding:13px 16px;display:flex;align-items:center;justify-content:space-between;gap:12px;font-size:14px;color:var(--muted)">
          <span>暂无进行中任务</span>
          <button class="btn btn-sm btn-soft-accent" data-quick-start="${escapeHtml(d.domain_id)}">▶ 开始新任务</button>
        </div>`;
        tBox.querySelector("[data-quick-start]").onclick = (ev) => { ev.stopPropagation(); quickStartZeroFrictionTask(d.domain_id); };
      } else {
        tasks.forEach((t) => {
          const isWait = (t.awaiting_signoff || []).length > 0;
          const isDone = !!t.all_gates_passed;
          const stCode = isDone ? "已通关" : (isWait ? `${fmtGateCode(t.current_gate)} 待拍板` : fmtGateCode(t.current_gate || "G01"));
          const dTot = Number(t.deliverable_total ?? t.total_active_cards ?? 0);
          const dPass = Number(t.deliverable_passed ?? 0);
          const maxP = Number(t.max_gate_passes ?? 0);
          const iterBadge = maxP >= 2 ? `<span class="badge badge-info" title="有门禁已完成 ${maxP} 次过关迭代">↻ ×${maxP}</span>` : "";
          const row = document.createElement("div");
          row.className = "embedded-task-row";
          const tagHtml = (t.tags || []).slice(0, 2).map((tg) => `<span class="task-tag-chip">#${escapeHtml(tg)}</span>`).join("");
          row.innerHTML = `
            <div class="row-gap" style="min-width:0;flex:1">
              <span class="task-dot ${isWait ? "warn" : (isDone ? "done" : "")}"></span>
              <span class="task-row-title">${escapeHtml(t.title || t.short_title || t.scope)}</span>
              <span class="badge ${isWait ? "badge-sealed" : (isDone ? "badge-write" : "mono")}">${escapeHtml(stCode)}</span>
              ${iterBadge}
              <span class="metric-chip">交付 <strong>${dTot}</strong></span>
              <span class="metric-chip ok">过关 <strong>${dPass}</strong></span>
              ${tagHtml}
            </div>
            <div class="task-row-actions">
              <button class="btn btn-xs ${isWait ? "btn-primary" : "btn-soft-accent"}" data-open="1">${isWait ? "✍️ 拍板" : "▶ 打开"}</button>
              <button class="btn btn-xs btn-ghost-danger btn-del-subtle" data-del="1" title="删除任务">🗑</button>
            </div>
          `;
          row.querySelector("[data-del]").onclick = (ev) => { ev.stopPropagation(); openDeleteTaskModal({ domainId: d.domain_id, scope: t.scope, title: t.title || t.short_title || t.scope }); };
          row.onclick = (ev) => { ev.stopPropagation(); openTaskSideQuest(d.domain_id, t.scope, t.title || t.scope, { topic: t.scope }); };
          tBox.appendChild(row);
        });
      }
      card.appendChild(tBox);
      listWrap.appendChild(card);
    });
  }
}

  const _api = { applyTheme, autoGrowChatInput, bindTreeResizer, closeCmdPalette, closeRecentPopover, closeStitchSelectMenu, enhanceStitchSelect, handleCmdPaletteInput, handleCmdPaletteKeydown, initPaneResizer, initStitchSelectEnhancer, initVolTreeResizer, loadPending, openCmdPalette, openPendingModal, openStitchSelectMenu, renderCmdPalette, renderDomainsOverview, syncStitchSelect, toggleRecentPopover, toggleTheme };
  Object.assign(ctx, _api);
  ctx["_ready_ux_shell"] = true;
  return _api;
}
