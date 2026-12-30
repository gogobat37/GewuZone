// GewuWeb ES Module: ux-shell.js (eager · zero-build native ESM)
export function mount(ctx) {
  const { $, state } = ctx;
  const apiGet = (...a) => ctx.apiGet(...a);
  const apiPost = (...a) => ctx.apiPost(...a);
  const domainIcon = (...a) => ctx.domainIcon(...a);
  const escapeHtml = (...a) => ctx.escapeHtml(...a);
  const goDomainsHome = (...a) => ctx.goDomainsHome(...a);
  const loadDomainsOverview = (...a) => ctx.loadDomainsOverview(...a);
  const openDeliverableView = (...a) => ctx.openDeliverableView(...a);
  const openDomainDetail = (...a) => ctx.openDomainDetail(...a);
  const openFullCanvasCreateDomain = (...a) => ctx.openFullCanvasCreateDomain(...a);
  const openSettingsModal = (...a) => ctx.openSettingsModal(...a);
  const openTaskSideQuest = (...a) => ctx.openTaskSideQuest(...a);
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
      const r = await apiPost("/api/signoff-gate", { domain: g.cli_alias || g.alias || g.domain, scope: g.scope, gate: g.gate, expected_sha: g.pack_digest });
      showToast(r.ok ? `已盖章放行 ${g.domain} ${g.gate}` : (r.message || "签批失败"));
      await loadPending();
      await loadDomainsOverview(state.selectedDomainId);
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
        const r = await apiPost("/api/transition-card", { domain: domAlias, scope: q.scope || "", id: q.id, expected_sha: expSha, target_status: "confirmed" });
        showToast(r.ok ? `已采纳 ${q.id}` : (r.message || r.error_code));
        loadPending();
      };
      const br = document.createElement("button"); br.className = "btn btn-sm btn-danger"; br.textContent = "退回修订";
      br.onclick = async () => {
        const r = await apiPost("/api/transition-card", { domain: domAlias, scope: q.scope || "", id: q.id, expected_sha: expSha, target_status: "revising" });
        showToast(r.ok ? `已退回 ${q.id}` : (r.message || r.error_code));
        loadPending();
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
        const r = await apiPost("/api/resolve-question", { domain: domAlias, scope: q.scope || "", id: q.id, expected_sha: expSha, question_index: idx, answer: ans });
        showToast(r.ok ? `已回写裁决至 ${q.id}` : (r.message || r.error_code));
        loadPending();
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
  const domObs = new MutationObserver((muts) => {
    muts.forEach((m) => {
      if (m.target && m.target.nodeType === 1 && m.target.closest("#chat-stream, .md-reader")) return;
      m.addedNodes.forEach((n) => {
        if (n.nodeType !== 1) return;
        if (n.closest && n.closest("#chat-stream, .md-reader")) return;
        if (n.tagName === "SELECT") enhanceStitchSelect(n);
        else if (n.querySelectorAll) n.querySelectorAll("select").forEach((s) => enhanceStitchSelect(s));
      });
      m.removedNodes.forEach((n) => {
        if (n.nodeType !== 1) return;
        if (n.tagName === "SELECT" && n._stitchObs) { n._stitchObs.disconnect(); n._stitchObs = null; }
        else if (n.querySelectorAll) {
          n.querySelectorAll("select").forEach((s) => { if (s._stitchObs) { s._stitchObs.disconnect(); s._stitchObs = null; } });
        }
      });
    });
    if (_openSelectMenu && _openSelectBtn && !_openSelectBtn.isConnected) {
      closeStitchSelectMenu();
    }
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
    { ico: "✨", title: "新建业务域", sub: "全画布草稿", run: () => openFullCanvasCreateDomain() },
    { ico: isDark ? "☀️" : "🌙", title: isDark ? "切换为浅色主题" : "切换为深色主题", sub: "外观", run: () => toggleTheme() },
    { ico: "🔔", title: "打开待我拍板中心", sub: "审批与裁决", run: () => openPendingModal() },
    { ico: "⚙️", title: "打开设置与引擎", sub: "⌘,", run: () => openSettingsModal() },
    { ico: "⌘", title: "切换本地终端", sub: "Ctrl+`", run: () => $("terminal-drawer")?.classList.toggle("hidden") },
    { ico: "🏛️", title: "前往工作舱总览", sub: "WorkPods · 页面", run: () => goDomainsHome() },
    { ico: "📋", title: "前往实时任务中心", sub: "页面", run: () => switchNav("tasks") },
    { ico: "▤", title: "前往交付物（浏览数据卷）", sub: "页面", run: () => switchNav("deliverables") },
    { ico: "🌐", title: "前往协同广场", sub: "页面", run: () => switchNav("peer") },
  ].filter((x) => !q || x.title.toLowerCase().includes(q) || x.sub.toLowerCase().includes(q));
  if (actions.length) groups.push({ label: "快捷操作与页面", items: actions });

  const domItems = (state.domOverview || [])
    .filter((d) => !q || (d.title || "").toLowerCase().includes(q) || (d.domain_id || "").toLowerCase().includes(q) || (d.story_summary || "").toLowerCase().includes(q))
    .slice(0, 8)
    .map((d) => ({
      ico: domainIcon(d),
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

  const _api = { applyTheme, autoGrowChatInput, bindTreeResizer, closeCmdPalette, closeRecentPopover, closeStitchSelectMenu, enhanceStitchSelect, handleCmdPaletteInput, handleCmdPaletteKeydown, initPaneResizer, initStitchSelectEnhancer, initVolTreeResizer, loadPending, openCmdPalette, openPendingModal, openStitchSelectMenu, renderCmdPalette, syncStitchSelect, toggleRecentPopover, toggleTheme };
  Object.assign(ctx, _api);
  ctx["_ready_ux_shell"] = true;
  return _api;
}
