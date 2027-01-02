// GewuWeb ES Module: domain-views.js (lazy · zero-build native ESM)
export function mount(ctx) {
  const { $, copyTextSafe, scrollToMarkdownHeading, state } = ctx;
  const apiGet = (...a) => ctx.apiGet(...a);
  const apiPost = (...a) => ctx.apiPost(...a);
  const applyTaskRenameFromResp = (...a) => ctx.applyTaskRenameFromResp(...a);
  const autoGrowChatInput = (...a) => ctx.autoGrowChatInput(...a);
  const bindTreeResizer = (...a) => ctx.bindTreeResizer(...a);
  const domainIcon = (...a) => ctx.domainIcon(...a);
  const escapeHtml = (...a) => ctx.escapeHtml(...a);
  const findVolumeNode = (...a) => ctx.findVolumeNode(...a);
  const fmtGateCode = (...a) => ctx.fmtGateCode(...a);
  const fmtGateFull = (...a) => ctx.fmtGateFull(...a);
  const fmtGateShortName = (...a) => ctx.fmtGateShortName(...a);
  const getActiveDocEl = (...a) => ctx.getActiveDocEl(...a);
  const goDomainsHome = (...a) => ctx.goDomainsHome(...a);
  const hydrateMarkdownEl = (...a) => ctx.hydrateMarkdownEl(...a);
  const isGatePassedStatus = (...a) => ctx.isGatePassedStatus(...a);
  const isPreviewableImageExt = (...a) => ctx.isPreviewableImageExt(...a);
  const isPreviewableOfficeExt = (...a) => ctx.isPreviewableOfficeExt(...a);
  const isPreviewablePdfExt = (...a) => ctx.isPreviewablePdfExt(...a);
  const loadDesktopState = (...a) => ctx.loadDesktopState(...a);
  const loadDomainsOverview = (...a) => ctx.loadDomainsOverview(...a);
  const loadPending = (...a) => ctx.loadPending(...a);
  const loadVaultTree = (...a) => ctx.loadVaultTree(...a);
  const loadVolumeBrowser = (...a) => ctx.loadVolumeBrowser(...a);
  const markActiveTaskTouched = (...a) => ctx.markActiveTaskTouched(...a);
  const objPlainInfo = (...a) => ctx.objPlainInfo(...a);
  const openDeleteTaskModal = (...a) => ctx.openDeleteTaskModal(...a);
  const openDeliverableView = (...a) => ctx.openDeliverableView(...a);
  const openDomainDetail = (...a) => ctx.openDomainDetail(...a);
  const openNewTaskModal = (...a) => ctx.openNewTaskModal(...a);
  const openTaskSideQuest = (...a) => ctx.openTaskSideQuest(...a);
  const openVolumeBrowserFile = (...a) => ctx.openVolumeBrowserFile(...a);
  const parseDomainScopeFromRelPath = (...a) => ctx.parseDomainScopeFromRelPath(...a);
  const quickStartZeroFrictionTask = (...a) => ctx.quickStartZeroFrictionTask(...a);
  const renderChrome = (...a) => ctx.renderChrome(...a);
  const renderCopilotContext = (...a) => ctx.renderCopilotContext(...a);
  const renderDomainsSpace = (...a) => ctx.renderDomainsSpace(...a);
  const renderLeftRailFileTree = (...a) => ctx.renderLeftRailFileTree(...a);
  const renderMarkdownSafe = (...a) => ctx.renderMarkdownSafe(...a);
  const renderVolumeBrowserMain = (...a) => ctx.renderVolumeBrowserMain(...a);
  const sendChatTurn = (...a) => ctx.sendChatTurn(...a);
  const showToast = (...a) => ctx.showToast(...a);
  const splitFrontmatter = (...a) => ctx.splitFrontmatter(...a);
  const switchNav = (...a) => ctx.switchNav(...a);
  const toggleCopilot = (...a) => ctx.toggleCopilot(...a);
  const translateGateToPlain = (...a) => ctx.translateGateToPlain(...a);
  const uiConfirm = (...a) => ctx.uiConfirm(...a);
  const uiPrompt = (...a) => ctx.uiPrompt(...a);

// ================= Panoramic Gate-Loop Canvas (Draggable Manual Layout + Live Task States!) =================

function getDagLayoutStorageKey(detail, isDraft = false) {
  const did = detail?.domain?.domain_id || "default";
  return `gewu:dag-layout:${isDraft ? "draft:" : ""}${did}`;
}

function loadDagCustomLayout(storageKey) {
  try {
    const raw = localStorage.getItem(storageKey);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return (parsed && typeof parsed === "object") ? parsed : {};
  } catch (_) {
    return {};
  }
}

function saveDagCustomLayout(storageKey, mapObj) {
  try {
    localStorage.setItem(storageKey, JSON.stringify(mapObj || {}));
  } catch (_) {}
}

function clearDagCustomLayout(storageKey) {
  try {
    localStorage.removeItem(storageKey);
  } catch (_) {}
}

function renderPanoramicGateCanvas(wrapEl, detail, { isDraft = false, liveTask = null, selectedGateId = "", onSelectGate, onChatGate, onClickTask } = {}) {
  const scrollKey = `${isDraft ? "draft" : (detail?.domain?.domain_id || "dom")}:${liveTask?.scope || "overview"}`;
  if (!state.dagScrollByKey) state.dagScrollByKey = {};
  if (wrapEl.scrollLeft > 0 || wrapEl.scrollTop > 0) {
    state.dagScrollByKey[scrollKey] = { left: wrapEl.scrollLeft, top: wrapEl.scrollTop };
  }
  wrapEl.innerHTML = "";
  const gates = detail.gates || [];
  const dag = detail.dag || { layers: [], edges: [], node_roles: {}, loopbacks: [] };
  const tasksByGate = detail.tasks_by_gate || {};
  const byId = Object.fromEntries(gates.map((g) => [g.id, g]));
  const stepNumById = Object.fromEntries(gates.map((g, i) => [g.id, i + 1]));
  const gStates = liveTask ? Object.fromEntries(((liveTask.gate_states) || []).map((gs) => [gs.id, gs])) : {};

  const getTaskGateState = (gid, stepNum) => {
    if (!liveTask) return null;
    const gs = gStates[gid] || {};
    const st = String(gs.status || "").toUpperCase();
    if (gs.vacuous_bypass) return "pending";
    if (gs.rolling_queue && gs.queue_pill_state) return String(gs.queue_pill_state);
    if (isGatePassedStatus(st) || liveTask.all_gates_passed) return "passed";
    if (st === "AWAITING_HUMAN_SIGNOFF" || st === "PENDING_SIGNOFF" || st === "READY_FOR_SIGNOFF") return "signoff";
    if (liveTask.current_gate === gid && !liveTask.all_gates_passed) return "current";
    if (gs.needs_recheck || gs.ever_passed || Number(gs.pass_count || 0) >= 1) return "recheck";
    if (!liveTask.current_gate && stepNum === 1) return "current";
    return "pending";
  };

  if (!gates.length) {
    wrapEl.innerHTML = "<div class='card-meta'>当前工作流暂无关卡节点。</div>";
    return;
  }

  const NODE_W = 196;
  const COL_GAP = 54;
  const ROW_GAP = 22;
  const TOP_PAD = (dag.loopbacks || []).length ? 52 : 20;
  const PAD_X = 16;
  const pos = {};
  const layoutKey = getDagLayoutStorageKey(detail, isDraft);
  const customCoords = loadDagCustomLayout(layoutKey);

  const estHeight = (gid) => {
    const g = byId[gid] || {};
    const ccLen = (g.conditional_checks || []).length;
    const tkLen = liveTask ? 1 : (tasksByGate[gid] || []).length;
    return 78 + (ccLen > 0 ? 26 : 0) + (tkLen > 0 ? 30 : 0);
  };

  (dag.layers || []).forEach((colIds, cIdx) => {
    const x = PAD_X + cIdx * (NODE_W + COL_GAP);
    let y = TOP_PAD;
    colIds.forEach((gid) => {
      const h = estHeight(gid);
      const saved = customCoords[gid];
      const fx = (saved && Number.isFinite(Number(saved.x))) ? Math.max(10, Number(saved.x)) : x;
      const fy = (saved && Number.isFinite(Number(saved.y))) ? Math.max(12, Number(saved.y)) : y;
      pos[gid] = { x: fx, y: fy, w: NODE_W, h };
      y += h + ROW_GAP;
    });
  });

  const loopbacks = dag.loopbacks || [];
  const extraBottom = loopbacks.length ? 48 : 18;

  // Floating Reset Layout button (visible whenever user has manually dragged any node!)
  const resetBtn = document.createElement("button");
  resetBtn.className = "dag-reset-btn" + (Object.keys(customCoords).length ? "" : " hidden");
  resetBtn.textContent = "↺ 重置布局";
  resetBtn.title = "清除手动拖拽位置，恢复自动流式排版";
  resetBtn.onclick = (ev) => {
    ev.stopPropagation();
    clearDagCustomLayout(layoutKey);
    renderPanoramicGateCanvas(wrapEl, detail, { isDraft, liveTask, selectedGateId, onSelectGate, onChatGate, onClickTask });
    showToast("已恢复默认流程图布局");
  };
  wrapEl.appendChild(resetBtn);

  const canvas = document.createElement("div");
  canvas.className = "dag-canvas";

  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("class", "dag-svg");
  canvas.appendChild(svg);
  const mkPfx = `dagm-${(++renderPanoramicGateCanvas._uid || (renderPanoramicGateCanvas._uid = 1))}-`;

  const redrawSvgAndBounds = () => {
    const isDark = document.documentElement.classList.contains("dark");
    const cMain = isDark ? "#7468ff" : "#6256f9";
    const cPassed = isDark ? "#22c55e" : "#16a34a";
    const cBranch = isDark ? "#a78bfa" : "#8b5cf6";
    const cJoin = isDark ? "#38bdf8" : "#0284c7";
    const cLoop = isDark ? "#f59e0b" : "#d97706";
    const cPillBg = isDark ? "#1c1c21" : "#fffbeb";
    const cPillTxt = isDark ? "#fde68a" : "#b45309";

    let maxR = 620;
    let maxB = 190;
    Object.values(pos).forEach((p) => {
      if (p.x + p.w + 32 > maxR) maxR = p.x + p.w + 32;
      if (p.y + p.h + extraBottom > maxB) maxB = p.y + p.h + extraBottom;
    });
    canvas.style.width = `${maxR}px`;
    canvas.style.height = `${maxB}px`;
    svg.setAttribute("width", String(maxR));
    svg.setAttribute("height", String(maxB));
    svg.innerHTML = `
      <defs>
        <marker id="${mkPfx}main" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="${cMain}"/></marker>
        <marker id="${mkPfx}passed" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="${cPassed}"/></marker>
        <marker id="${mkPfx}branch" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="${cBranch}"/></marker>
        <marker id="${mkPfx}join" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="${cJoin}"/></marker>
        <marker id="${mkPfx}loop" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="${cLoop}"/></marker>
      </defs>
    `;

    // Forward edges (smart bezier anchors that look great even after freehand manual dragging!)
    (dag.edges || []).forEach((e) => {
      const p1 = pos[e.from];
      const p2 = pos[e.to];
      if (!p1 || !p2) return;
      let dPath = "";
      if (p2.x >= p1.x + p1.w - 12) {
        const x1 = p1.x + p1.w;
        const y1 = p1.y + Math.min(38, p1.h / 2);
        const x2 = p2.x - 3;
        const y2 = p2.y + Math.min(38, p2.h / 2);
        const mx = (x1 + x2) / 2;
        dPath = `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`;
      } else {
        const goDown = p2.y >= p1.y;
        const x1 = p1.x + p1.w / 2;
        const y1 = goDown ? (p1.y + p1.h) : p1.y;
        const x2 = p2.x + p2.w / 2;
        const y2 = goDown ? (p2.y - 3) : (p2.y + p2.h + 3);
        const my = (y1 + y2) / 2;
        dPath = `M ${x1} ${y1} C ${x1} ${my}, ${x2} ${my}, ${x2} ${y2}`;
      }
      const path = document.createElementNS(svgNS, "path");
      path.setAttribute("d", dPath);
      path.setAttribute("fill", "none");
      const fromPassed = liveTask && getTaskGateState(e.from, stepNumById[e.from] || 1) === "passed" && !(gStates[e.to] && gStates[e.to].vacuous_bypass);
      const stroke = fromPassed ? cPassed : (e.kind === "branch" ? cBranch : (e.kind === "join" ? cJoin : cMain));
      const marker = fromPassed ? `url(#${mkPfx}passed)` : (e.kind === "branch" ? `url(#${mkPfx}branch)` : (e.kind === "join" ? `url(#${mkPfx}join)` : `url(#${mkPfx}main)`));
      path.setAttribute("stroke", stroke);
      path.setAttribute("stroke-width", (e.kind === "mainline" || fromPassed) ? "2.3" : "1.8");
      if (e.kind === "branch" && !fromPassed) path.setAttribute("stroke-dasharray", "5,4");
      path.setAttribute("marker-end", marker);
      svg.appendChild(path);
    });

    // Loopback / Return Arcs
    loopbacks.forEach((lp, idx) => {
      const pFrom = pos[lp.from];
      const pTo = pos[lp.to];
      if (!pFrom || !pTo) return;
      const goBottom = (idx % 2 === 0);
      const sx = pFrom.x + pFrom.w / 2;
      const ex = pTo.x + pTo.w / 2;
      const sy = goBottom ? (pFrom.y + pFrom.h) : pFrom.y;
      const ey = goBottom ? (pTo.y + pTo.h) : pTo.y;
      const arcY = goBottom
        ? Math.max(sy, ey) + 28 + Math.floor(idx / 2) * 26
        : Math.max(18, Math.min(sy, ey) - 30 - Math.floor(idx / 2) * 24);
      const midX = (sx + ex) / 2;

      const path = document.createElementNS(svgNS, "path");
      path.setAttribute("d", `M ${sx} ${sy} Q ${sx} ${arcY}, ${midX} ${arcY} T ${ex} ${ey}`);
      path.setAttribute("fill", "none");
      path.setAttribute("stroke", cLoop);
      path.setAttribute("stroke-width", "1.9");
      path.setAttribute("stroke-dasharray", "5,4");
      path.setAttribute("marker-end", `url(#${mkPfx}loop)`);
      svg.appendChild(path);

      const lblTxt = `↩ ${lp.label || `${fmtGateCode(lp.from)}→${fmtGateCode(lp.to)}`}`;
      const pillW = Math.min(200, Math.max(108, lblTxt.length * 10 + 20));
      const pillY = goBottom ? arcY - 11 : arcY - 11;

      const rect = document.createElementNS(svgNS, "rect");
      rect.setAttribute("x", String(midX - pillW / 2));
      rect.setAttribute("y", String(pillY));
      rect.setAttribute("width", String(pillW));
      rect.setAttribute("height", "24");
      rect.setAttribute("rx", "12");
      rect.setAttribute("fill", cPillBg);
      rect.setAttribute("stroke", cLoop);
      rect.setAttribute("stroke-width", "1");
      svg.appendChild(rect);

      const text = document.createElementNS(svgNS, "text");
      text.setAttribute("x", String(midX));
      text.setAttribute("y", String(pillY + 16));
      text.setAttribute("text-anchor", "middle");
      text.setAttribute("font-size", "12.5");
      text.setAttribute("font-weight", "600");
      text.setAttribute("fill", cPillTxt);
      text.textContent = lblTxt;
      svg.appendChild(text);
    });
  };

  redrawSvgAndBounds();

  // Draggable Ultra-Clean Gate Nodes
  gates.forEach((g) => {
    const p = pos[g.id];
    if (!p) return;
    const stepNum = stepNumById[g.id] || 1;
    const plain = translateGateToPlain(g, detail, stepNum);
    const role = dag.node_roles?.[g.id] || "mainline";
    const parked = tasksByGate[g.id] || [];
    const liveSt = getTaskGateState(g.id, stepNum);
    const hasSignoff = liveTask ? (liveSt === "signoff") : parked.some((t) => t.awaiting_signoff);
    const isStart = stepNum === 1;

    const node = document.createElement("div");
    let cls = "dag-node";
    if (g.id === selectedGateId) cls += " selected";
    if (liveSt === "passed") cls += " st-passed";
    else if (liveSt === "current") cls += " st-current";
    else if (liveSt === "recheck") cls += " st-recheck";
    else if (liveSt === "signoff") cls += " st-signoff";
    else if (liveSt === "pending") cls += " st-pending";
    else {
      if (isStart) cls += " st-start";
      if (role === "branch") cls += " role-branch";
      if (role === "join") cls += " role-join";
      if (hasSignoff) cls += " st-signoff";
    }
    node.className = cls;
    node.style.left = `${p.x}px`;
    node.style.top = `${p.y}px`;
    const code = fmtGateCode(g.id);
    const shortName = fmtGateShortName(g.name);
    const gsInfo = gStates[g.id] || {};
    const passCount = Number(gsInfo.pass_count || (liveSt === "passed" ? 1 : 0));
    const lastPassFmt = gsInfo.last_passed_at ? (ctx.fmtBeijingTime ? ctx.fmtBeijingTime(gsInfo.last_passed_at) : gsInfo.last_passed_at.slice(0, 16).replace("T", " ")) : "";
    const lastPassTip = lastPassFmt ? ` · 最近通过 ${lastPassFmt}` : "";
    node.title = `${fmtGateFull(g.id, g.name)} · ${plain.signoffRule.short}${passCount >= 1 ? ` · 累计过关 ×${passCount}${lastPassTip}` : ""}（可拖拽手动布局）`;

    const headRow = document.createElement("div");
    headRow.className = "dag-node-head";
    const gidSpan = document.createElement("span");
    gidSpan.className = "dag-gid";
    const mark = liveSt === "passed" ? " ✓" : (liveSt === "signoff" ? " 🔔" : (liveSt === "recheck" ? " ↻" : (liveSt === "current" ? " ●" : (plain.signoffRule.isHuman ? " ✍️" : (isStart ? " 🚀" : "")))));
    gidSpan.textContent = `${code}${mark}`;
    if (liveTask && passCount >= 1) {
      const cntBadge = document.createElement("span");
      cntBadge.className = "dag-pass-cnt" + (passCount >= 2 ? " multi" : "");
      cntBadge.textContent = `×${passCount}`;
      cntBadge.title = `本关累计通过 ${passCount} 次${lastPassTip}`;
      gidSpan.appendChild(cntBadge);
    }
    headRow.appendChild(gidSpan);
    if (onChatGate) {
      const chatBtn = document.createElement("button");
      chatBtn.className = "dag-chat-btn";
      chatBtn.textContent = liveTask ? "⚡ 推进" : "💬 改";
      chatBtn.title = liveTask ? `让副驾推进 ${code}` : `让副驾修改 ${code}`;
      chatBtn.onclick = (ev) => {
        ev.stopPropagation();
        onChatGate(g, stepNum);
      };
      headRow.appendChild(chatBtn);
    }
    node.appendChild(headRow);

    const nmDiv = document.createElement("div");
    nmDiv.className = "dag-name";
    nmDiv.textContent = fmtGateFull(g.id, shortName);
    node.appendChild(nmDiv);

    if (liveTask) {
      const stLabels = { passed: "✓ 已通关", current: "● 进行中", recheck: "↻ 待复核", signoff: "🔔 待拍板", pending: "○ 待开始" };
      const revMode = String(gsInfo.review_mode || "").toLowerCase();
      const lp = document.createElement("div");
      lp.className = `dag-live-pill ${liveSt || "pending"}`;
      if (gsInfo.rolling_queue && gsInfo.queue_pill_label) {
        lp.textContent = gsInfo.queue_pill_label;
        lp.title = gsInfo.queue_pill_hint || gsInfo.queue_pill_label;
      } else if (liveSt === "passed" && revMode === "self_checklist") {
        lp.textContent = "✓ 自检通过";
        lp.title = "通过降级清单自检（self_checklist），尚未经独立盲审";
      } else if (liveSt === "current" && passCount >= 1) {
        lp.textContent = "● 返修中";
        lp.title = `本关曾通过 ${passCount} 次，最新一轮正在重新推进`;
      } else if (liveSt === "recheck") {
        lp.textContent = "↻ 待复核";
        lp.title = `本关曾通过 ${passCount} 次，上游变更或补料后需重新核验`;
      } else {
        lp.textContent = stLabels[liveSt] || "○ 待开始";
      }
      node.appendChild(lp);
    } else if (isStart) {
      const eDiv = document.createElement("div");
      eDiv.className = "dag-cond-list";
      const entList = Array.isArray(detail.entries) ? detail.entries : [];
      const entTxt = entList.length
        ? entList.map((en) => `${en.label || en.id}`).slice(0, 3).join(" · ")
        : "G01a文件 · b交互 · c网页";
      eDiv.innerHTML = `<span class="dag-cond-chip" style="border-style:solid" title="${escapeHtml(entTxt)}">${escapeHtml(entTxt)}</span>`;
      node.appendChild(eDiv);
    } else if (plain.routes.length) {
      const cDiv = document.createElement("div");
      cDiv.className = "dag-cond-list";
      cDiv.innerHTML = `<span class="dag-cond-chip">🔀 ${plain.routes.length} 条分支</span>`;
      node.appendChild(cDiv);
    }

    if (!isDraft && !liveTask && parked.length) {
      const tDiv = document.createElement("div");
      tDiv.className = "dag-task-chips";
      parked.slice(0, 2).forEach((tk) => {
        const ch = document.createElement("button");
        ch.className = "dag-task-chip" + (tk.all_gates_passed ? " done" : (tk.awaiting_signoff ? " signoff" : ""));
        ch.textContent = `${tk.awaiting_signoff ? "🔔" : "●"} ${tk.title || tk.scope}`;
        ch.onclick = (ev) => {
          ev.stopPropagation();
          if (onClickTask) onClickTask(tk);
        };
        tDiv.appendChild(ch);
      });
      node.appendChild(tDiv);
    }

    // Smooth Pointer Drag for Manual Gate Layout (click < 5px still selects gate!)
    let suppressClick = false;
    node.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 0 || ev.target.closest("button")) return;
      const startX = ev.clientX;
      const startY = ev.clientY;
      const origX = p.x;
      const origY = p.y;
      let moved = false;
      let dragRaf = 0;

      const onMove = (me) => {
        const dx = me.clientX - startX;
        const dy = me.clientY - startY;
        if (!moved && Math.hypot(dx, dy) < 5) return;
        if (!moved) {
          moved = true;
          node.classList.add("dragging");
        }
        p.x = Math.max(10, Math.round(origX + dx));
        p.y = Math.max(12, Math.round(origY + dy));
        node.style.left = `${p.x}px`;
        node.style.top = `${p.y}px`;
        if (!dragRaf) {
          dragRaf = requestAnimationFrame(() => {
            dragRaf = 0;
            redrawSvgAndBounds();
          });
        }
      };
      const onUp = () => {
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        window.removeEventListener("pointercancel", onUp);
        if (dragRaf) {
          cancelAnimationFrame(dragRaf);
          dragRaf = 0;
          redrawSvgAndBounds();
        }
        if (moved) {
          node.classList.remove("dragging");
          suppressClick = true;
          setTimeout(() => { suppressClick = false; }, 60);
          customCoords[g.id] = { x: p.x, y: p.y };
          saveDagCustomLayout(layoutKey, customCoords);
          resetBtn.classList.remove("hidden");
        }
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
      window.addEventListener("pointercancel", onUp);
    });

    node.onclick = () => {
      if (suppressClick) return;
      state.dagScrollByKey[scrollKey] = { left: wrapEl.scrollLeft, top: wrapEl.scrollTop };
      if (onSelectGate) onSelectGate(g);
    };
    canvas.appendChild(node);
  });

  wrapEl.appendChild(canvas);

  // Preserve & restore horizontal/vertical flowchart scroll position across gate clicks and refreshes
  let restoringScroll = false;
  const savedScroll = state.dagScrollByKey[scrollKey];
  if (savedScroll && (savedScroll.left > 0 || savedScroll.top > 0)) {
    restoringScroll = true;
    const applySaved = () => {
      wrapEl.scrollLeft = savedScroll.left || 0;
      wrapEl.scrollTop = savedScroll.top || 0;
    };
    requestAnimationFrame(() => {
      applySaved();
      requestAnimationFrame(() => {
        applySaved();
        restoringScroll = false;
      });
    });
  }
  wrapEl.onscroll = () => {
    if (restoringScroll) return;
    state.dagScrollByKey[scrollKey] = { left: wrapEl.scrollLeft, top: wrapEl.scrollTop };
  };
}

// ================= Strict 1:1 One-Gate-Per-Card Playbook (Zero Manual Forms!) =================

function renderOneToOnePlaybook(container, detail, { selectedGateId = "", onSelectGate, onChatGate } = {}) {
  const gates = detail.gates || [];
  const dm = detail.domain || {};
  const list = document.createElement("div");
  list.style.cssText = "display:flex;flex-direction:column;gap:10px";

  const hint = document.createElement("div");
  hint.className = "muted-sm";
  hint.textContent = `严格 1 关 1 卡（共 ${gates.length} 个独立门禁，轻量自动关收拢为一行，点击任意关卡可展开详情并自动钉选至右侧副驾）：`;
  list.appendChild(hint);

  gates.forEach((g, idx) => {
    const stepNum = idx + 1;
    const plain = translateGateToPlain(g, detail, stepNum);
    const isSel = g.id === selectedGateId;
    const expanded = isSel || !plain.isLight || state.expandedLightGates.has(`${dm.domain_id}:${g.id}`);

    const gCode = fmtGateCode(g.id);
    const gFull = fmtGateFull(g.id, g.name);
    if (!expanded) {
      const row = document.createElement("div");
      row.className = "pb-compact-row";
      row.innerHTML = `
        <div class="row-gap" style="min-width:0;flex:1">
          <span class="badge mono" style="font-weight:650">${escapeHtml(gCode)}</span>
          <strong style="color:var(--text)">${escapeHtml(gFull)}</strong>
          <span class="muted-sm" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">📦 ${escapeHtml(plain.homework.short)}</span>
        </div>
        <div class="row-gap" style="flex-shrink:0">
          <span class="badge">${plain.signoffRule.icon} ${escapeHtml(plain.signoffRule.short)}</span>
          <span class="dom-ov-cta">展开 ▾</span>
        </div>
      `;
      row.onclick = () => {
        state.expandedLightGates.add(`${dm.domain_id}:${g.id}`);
        if (onSelectGate) onSelectGate(g);
      };
      list.appendChild(row);
      return;
    }

    const card = document.createElement("div");
    card.className = "pb-card" + (isSel ? " selected" : "");
    const head = document.createElement("div");
    head.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap";
    head.innerHTML = `
      <div class="row-gap">
        <span class="badge mono" style="background:var(--accent);color:#ffffff;border-color:var(--accent);font-weight:700">${escapeHtml(gCode)}</span>
        <strong style="font-size:16px;color:var(--text)">${escapeHtml(gFull)}</strong>
        ${plain.isPackageScope ? `<span class="badge badge-info">📦 整包</span>` : ""}
      </div>
      <div class="row-gap">
        <span class="badge ${plain.signoffRule.isHuman ? "badge-sealed" : "badge-write"}">${plain.signoffRule.icon} ${escapeHtml(plain.signoffRule.short)}</span>
        <button class="btn btn-sm btn-primary" data-chat-gate="1">💬 改这关</button>
      </div>
    `;
    head.querySelector("[data-chat-gate]").onclick = (ev) => {
      ev.stopPropagation();
      if (onChatGate) onChatGate(g, stepNum);
    };
    card.appendChild(head);

    const grid = document.createElement("div");
    grid.className = "playbook-grid";
    grid.innerHTML = `
      <div class="pb-item">
        <div class="pb-item-lbl">📦 本步需交作业</div>
        <div class="pb-item-val">${escapeHtml(plain.homework.text)}</div>
      </div>
      <div class="pb-item ${plain.signoffRule.isHuman ? "accent-warn" : "accent-ok"}">
        <div class="pb-item-lbl">${plain.signoffRule.icon} 谁来拍板放行</div>
        <div class="pb-item-val">${escapeHtml(plain.signoffRule.text)}</div>
      </div>
      <div class="pb-item ${plain.questionRule.level === "hard" ? "accent-hard" : ""}">
        <div class="pb-item-lbl">${plain.questionRule.icon} 疑问怎么处理</div>
        <div class="pb-item-val">${escapeHtml(plain.questionRule.text)}</div>
      </div>
      <div class="pb-item">
        <div class="pb-item-lbl">🔄 前后衔接与防过期</div>
        <div class="pb-item-val">${escapeHtml(plain.depText)}；${escapeHtml(plain.freshnessText)}。</div>
      </div>
    `;
    card.appendChild(grid);

    if (plain.hasRubric) {
      const rBox = document.createElement("div");
      rBox.className = "pb-rubric-box";
      rBox.innerHTML = plain.rubricBullets.length
        ? `<div class="pb-item-lbl">⚖️ AI 独立盲审标准</div><ul class="pb-rubric-ul">${plain.rubricBullets.map((b) => `<li>${escapeHtml(b)}</li>`).join("")}</ul>`
        : `<div class="pb-item-lbl">⚖️ AI 独立盲审标准</div><div class="pb-item-val">已开启独立盲审（可直接让右侧副驾补充具体核查要点）。</div>`;
      card.appendChild(rBox);
    }

    if (plain.loopbacks.length) {
      const lbRow = document.createElement("div");
      lbRow.className = "row-gap";
      lbRow.innerHTML = plain.loopbacks.map((lb) => `<span class="badge badge-sealed">↩ 允许回跳：${escapeHtml(lb.label)}（退回 ${escapeHtml(lb.to)}）</span>`).join("");
      card.appendChild(lbRow);
    }

    if (plain.routes.length) {
      const cWrap = document.createElement("div");
      cWrap.innerHTML = `<div class="pb-item-lbl">🔀 不同情况自动分流路线</div>`;
      const rGrid = document.createElement("div");
      rGrid.className = "pb-routes-wrap";
      plain.routes.forEach((rt) => {
        const rc = document.createElement("div");
        rc.className = "pb-route-card";
        rc.innerHTML = `<div class="pb-route-title">${escapeHtml(rt.title)}</div><div class="pb-route-body">${escapeHtml(rt.homework)}</div>`;
        rGrid.appendChild(rc);
      });
      cWrap.appendChild(rGrid);
      card.appendChild(cWrap);
    }

    card.onclick = () => { if (onSelectGate) onSelectGate(g); };
    list.appendChild(card);
  });

  container.appendChild(list);
}

// ================= View 2: Domain Panoramic Detail =================

let _domainDetailSeq = 0;

async function loadDomainDetail(domainId) {
  const seq = ++_domainDetailSeq;
  const d = await apiGet(`/api/domains/detail?domain=${encodeURIComponent(domainId)}`);
  if (seq !== _domainDetailSeq || (state.selectedDomainId && d?.domain?.domain_id && d.domain.domain_id !== state.selectedDomainId)) {
    return;
  }
  if (!d.ok) { showToast(d.message || "加载域详情失败"); return; }
  state.domDetail = d;
  if (state.selectedGateId && !(d.gates || []).some((g) => g.id === state.selectedGateId)) {
    state.selectedGateId = "";
  }
  renderChrome();
  renderDomainsSpace();
  renderCopilotContext();
}

function buildStartHeroCard(dm, liveTasks, gates, _container) {
  const pendingTask = liveTasks.find((t) => (t.awaiting_signoff || []).length > 0);
  const hero = document.createElement("div");
  hero.className = "start-hero" + (pendingTask ? " warn" : "");

  // Zero-friction start: click once -> creates <Domain>/2612-8hex/G01a-dropzone immediately, auto-deletes if untouched!
  const topRow = document.createElement("div");
  topRow.className = "start-hero-row";
  if (pendingTask) {
    topRow.innerHTML = `
      <div class="row-gap" style="min-width:0;flex:1">
        <span class="badge badge-sealed">🔔 待拍板</span>
        <strong class="start-hero-title">${escapeHtml(pendingTask.title || pendingTask.scope)}</strong>
        <span class="badge mono">${escapeHtml(fmtGateCode(pendingTask.current_gate || "G01"))}</span>
      </div>
      <div class="btn-group">
        <button id="hero-btn-sign" class="btn btn-primary">✍️ 去拍板 →</button>
        <button id="hero-btn-start" class="btn">▶ 快速开始</button>
        <button id="hero-btn-cfg-new" class="btn">⚙ 配置新建</button>
      </div>
    `;
    topRow.querySelector("#hero-btn-sign").onclick = () => openTaskSideQuest(dm.domain_id, pendingTask.scope, pendingTask.title || pendingTask.scope);
    topRow.querySelector("#hero-btn-start").onclick = () => quickStartZeroFrictionTask(dm.domain_id);
    topRow.querySelector("#hero-btn-cfg-new").onclick = () => openNewTaskModal(dm.domain_id);
  } else {
    topRow.innerHTML = `
      <div class="row-gap">
        <strong class="start-hero-title">🚀 零摩擦开始</strong>
        <span class="muted-sm">默认一次性 · 前台执行（1 任务 ↔ 1 专属对话）</span>
      </div>
      <div class="btn-group">
        <button id="hero-btn-cfg-new" class="btn">⚙ 配置常驻/后台</button>
        <button id="hero-btn-start" class="btn btn-primary">▶ 开始新任务</button>
      </div>
    `;
    topRow.querySelector("#hero-btn-cfg-new").onclick = () => openNewTaskModal(dm.domain_id);
    topRow.querySelector("#hero-btn-start").onclick = () => quickStartZeroFrictionTask(dm.domain_id);
  }
  hero.appendChild(topRow);
  return hero;
}

function renderDomainPanoramicDetail(container) {
  const prevKey = container.dataset.renderKey || "";
  const nextKey = `dom:${state.selectedDomainId}:${state.domTab}`;
  const prevScrollTop = prevKey === nextKey ? container.scrollTop : 0;
  container.dataset.renderKey = nextKey;
  container.innerHTML = "";
  if (!state.domDetail || !state.domDetail.domain) {
    container.innerHTML = `<div class="stage-inner"><div class="card"><div class="card-meta">加载中…</div></div></div>`;
    return;
  }

  const dm = state.domDetail.domain;
  const editable = !!dm.editable;
  const liveTasks = state.domDetail.live_tasks || [];
  const gates = state.domDetail.gates || [];
  const inner = document.createElement("div");
  inner.className = "stage-inner";
  inner.style.gap = "14px";

  // 1. Slim 1-Row Domain Header (zero noisy subtitle!)
  const head = document.createElement("div");
  head.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap";
  head.innerHTML = `
    <div class="row-gap">
      <span class="dom-detail-ico">${ctx.domainIconHtml ? ctx.domainIconHtml(dm, 26) : domainIcon(dm)}</span>
      <h1 class="stage-h1">${escapeHtml(dm.title || dm.domain_id)}</h1>
      <span class="badge ${dm.is_core ? "badge-info" : "badge-write"}">${dm.is_core ? "预置舱（可删改）" : "自定义"}</span>
    </div>
  `;
  const actions = document.createElement("div");
  actions.className = "btn-group";
  const bClone = document.createElement("button");
  bClone.className = "btn btn-sm";
  bClone.textContent = "🧬 派生副本";
  bClone.onclick = () => { state.domDrawerMode = (state.domDrawerMode === "clone" ? "" : "clone"); renderDomainPanoramicDetail(container); };
  const bExp = document.createElement("button");
  bExp.className = "btn btn-sm";
  bExp.textContent = "📤 导出 .zip";
  bExp.onclick = () => { window.location.href = `/api/domains/export?domain=${encodeURIComponent(dm.domain_id)}`; };
  const bShare = document.createElement("button");
  bShare.className = "btn btn-sm";
  bShare.textContent = "🤝 分享/管理";
  bShare.onclick = () => { state.domTab = "share"; renderDomainPanoramicDetail(container); };
  actions.append(bClone, bExp, bShare);
  head.appendChild(actions);
  inner.appendChild(head);

  if (state.domDrawerMode === "clone") {
    const dr = document.createElement("div");
    dr.className = "card";
    dr.style.borderColor = "var(--accent)";
    dr.innerHTML = `<div class="card-title"><span>🧬 复制「${escapeHtml(dm.title)}」为可改副本</span></div>
      <div class="form-grid">
        <label class="form-field">中文名<input id="cln-title" type="text" value="${escapeHtml(dm.title)}（定制版）" /></label>
        <label class="form-field">英文标识<input id="cln-id" type="text" value="${escapeHtml(dm.domain_id)}Custom" /></label>
        <label class="form-field">命令名<input id="cln-alias" type="text" value="${escapeHtml((dm.cli_alias + "x").slice(0, 18))}" /></label>
      </div>
      <div class="btn-group" style="margin-top:10px">
        <button id="btn-do-clone" class="btn btn-sm btn-primary">复制并打开</button>
        <button id="btn-cancel-clone" class="btn btn-sm">取消</button>
      </div>`;
    dr.querySelector("#btn-cancel-clone").onclick = () => { state.domDrawerMode = ""; renderDomainPanoramicDetail(container); };
    dr.querySelector("#btn-do-clone").onclick = async () => {
      const r = await apiPost("/api/domains/clone", {
        source_domain: dm.domain_id,
        new_domain_id: dr.querySelector("#cln-id").value.trim(),
        new_alias: dr.querySelector("#cln-alias").value.trim().toLowerCase(),
        new_title: dr.querySelector("#cln-title").value.trim(),
      });
      if (r.ok) {
        showToast(`已复制为「${r.title || r.domain_id}」`);
        state.domDrawerMode = "";
        await loadDesktopState();
        await loadDomainsOverview(r.domain_id);
        await openDomainDetail(r.domain_id);
      } else {
        showToast(r.message || r.error_code, 4500);
      }
    };
    inner.appendChild(dr);
  }

  // 2. PRIMARY ACTION HERO: "🚀 从这里开始 / ⚡ 下一步" (Unmissable First-Screen Entry!)
  inner.appendChild(buildStartHeroCard(dm, liveTasks, gates, container));

  // 3. Clean Compact Panoramic Gate-Loop Canvas
  const dagSec = document.createElement("section");
  dagSec.className = "dag-section";
  dagSec.innerHTML = `
    <div class="dag-section-head">
      <strong class="dag-section-title">流程闭环</strong>
      <div class="row-gap muted-sm">
        <span>🚀 起点</span>
        <span>✍️ 需盖章</span>
        <span style="color:var(--warn-text)">↩ 回跳环</span>
      </div>
    </div>
  `;
  const dagWrap = document.createElement("div");
  dagWrap.className = "dag-wrap";
  renderPanoramicGateCanvas(dagWrap, state.domDetail, {
    isDraft: false,
    selectedGateId: state.selectedGateId,
    onSelectGate: (g) => {
      state.selectedGateId = (state.selectedGateId === g.id ? "" : g.id);
      renderDomainPanoramicDetail(container);
      renderCopilotContext();
    },
    onChatGate: (g, stepNum) => {
      state.selectedGateId = g.id;
      state.linkDomainContext = true;
      toggleCopilot(true);
      renderDomainPanoramicDetail(container);
      renderCopilotContext();
      const inp = $("chat-input");
      inp.value = editable
        ? `帮我调整第 ${stepNum} 关「${g.name}」（${g.id}）：`
        : `请基于系统流程「${dm.title}」派生一份我的专属副本（clone_and_update），并把第 ${stepNum} 关「${g.name}」（${g.id}）改成：`;
      inp.focus();
    },
    onClickTask: (tk) => openTaskSideQuest(dm.domain_id, tk.scope, tk.title || tk.scope),
  });
  dagSec.appendChild(dagWrap);
  inner.appendChild(dagSec);

  // 4. Three Clean Underline Tabs
  const tabsBar = document.createElement("div");
  tabsBar.className = "underline-tabs";
  const tabDefs = [
    { id: "tasks", label: `任务 (${liveTasks.length})` },
    { id: "playbook", label: `说明书 (${gates.length})` },
    { id: "share", label: `分享` },
  ];
  tabDefs.forEach((td) => {
    const b = document.createElement("button");
    b.className = "u-tab-btn" + (state.domTab === td.id ? " active" : "");
    b.textContent = td.label;
    b.onclick = () => { state.domTab = td.id; renderDomainPanoramicDetail(container); };
    tabsBar.appendChild(b);
  });
  inner.appendChild(tabsBar);

  // Tab Body
  const tabBody = document.createElement("div");
  if (state.domTab === "tasks") {
    if (!liveTasks.length) {
      tabBody.innerHTML = `<div class="muted-sm" style="padding:8px 2px">暂无进行中任务，点击上方「▶ 开始新任务」立即启动。</div>`;
    } else {
      const sBar = document.createElement("div");
      sBar.style.cssText = "margin-bottom:12px;display:flex;align-items:center;gap:10px";
      sBar.innerHTML = `<div class="search-pill-wrap" style="width:320px"><span class="search-pill-ico" aria-hidden="true">⌕</span><input id="dom-task-search" class="search-pill-input" type="text" placeholder="按任务名称、介绍、标签或门禁筛选…" value="${escapeHtml(state.domTaskSearch)}" /></div>`;
      const taskListWrap = document.createElement("div");
      const renderFilteredTaskRows = () => {
        const tq = state.domTaskSearch.trim().toLowerCase();
        const shownTasks = liveTasks.filter((tk) => {
          if (!tq) return true;
          return (tk.title || "").toLowerCase().includes(tq)
            || (tk.scope || "").toLowerCase().includes(tq)
            || (tk.summary || "").toLowerCase().includes(tq)
            || fmtGateCode(tk.current_gate || "").toLowerCase().includes(tq)
            || (tk.tags || []).some((tg) => String(tg).toLowerCase().includes(tq));
        });
        const frag = document.createDocumentFragment();
        if (!shownTasks.length) {
          const emp = document.createElement("div");
          emp.className = "muted-sm";
          emp.style.padding = "12px 4px";
          emp.textContent = "未找到匹配的任务";
          frag.appendChild(emp);
        } else {
          shownTasks.forEach((tk) => {
            const isWait = (tk.awaiting_signoff || []).length > 0;
            const isDone = !!tk.all_gates_passed;
            const stLabel = isDone ? "已通关" : (isWait ? `${fmtGateCode(tk.current_gate)} 待拍板` : fmtGateCode(tk.current_gate || "G01"));
            const dTot = Number(tk.deliverable_total ?? tk.total_active_cards ?? 0);
            const dPass = Number(tk.deliverable_passed ?? 0);
            const tagsHtml = (tk.tags || []).slice(0, 4).map((tg) => `<span class="task-tag-chip">#${escapeHtml(tg)}</span>`).join("");
            const row = document.createElement("div");
            row.className = "card";
            row.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;cursor:pointer;padding:15px 18px";
            row.innerHTML = `
              <div style="flex:1;min-width:220px;display:flex;flex-direction:column;gap:5px">
                <div class="row-gap">
                  <span class="task-dot ${isWait ? "warn" : (isDone ? "done" : "")}"></span>
                  <strong class="task-row-title">${escapeHtml(tk.title || tk.scope)}</strong>
                  <span class="badge ${isWait ? "badge-sealed" : (isDone ? "badge-write" : "mono")}">${escapeHtml(stLabel)}</span>
                  <span class="metric-chip">生成交付 <strong>${dTot}</strong></span>
                  <span class="metric-chip ok">过关交付 <strong>${dPass}</strong></span>
                  ${tagsHtml}
                </div>
                ${tk.summary ? `<div class="muted-sm" style="padding-left:18px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(tk.summary)}</div>` : ""}
              </div>
              <div class="btn-group">
                <button class="btn btn-sm ${isWait ? "btn-primary" : "btn-soft-accent"}" data-open="1">${isWait ? "✍️ 拍板 →" : "进入任务 →"}</button>
                <button class="btn btn-sm btn-ghost-danger" data-del="1" title="删除任务">🗑</button>
              </div>
            `;
            row.querySelector("[data-open]").onclick = (ev) => { ev.stopPropagation(); openTaskSideQuest(dm.domain_id, tk.scope, tk.title || tk.scope, { topic: tk.scope }); };
            row.querySelector("[data-del]").onclick = (ev) => { ev.stopPropagation(); openDeleteTaskModal({ domainId: dm.domain_id, scope: tk.scope, title: tk.title || tk.short_title || tk.scope }); };
            row.onclick = () => openTaskSideQuest(dm.domain_id, tk.scope, tk.title || tk.scope, { topic: tk.scope });
            frag.appendChild(row);
          });
        }
        taskListWrap.replaceChildren(frag);
      };
      const taskSearchEl = sBar.querySelector("#dom-task-search");
      const onTaskSearch = (e) => {
        if (e.isComposing) return;
        state.domTaskSearch = e.target.value;
        renderFilteredTaskRows();
      };
      taskSearchEl.oninput = onTaskSearch;
      taskSearchEl.addEventListener("compositionend", onTaskSearch);
      tabBody.appendChild(sBar);
      renderFilteredTaskRows();
      tabBody.appendChild(taskListWrap);
    }
  } else if (state.domTab === "playbook") {
    // Place Story Summary + Object Relay cleanly inside Playbook tab where users read rules!
    const relayStages = state.domDetail.object_relay || [];
    const objsMap = state.domDetail.objects || {};
    if (dm.story_summary || relayStages.length) {
      const sCard = document.createElement("div");
      sCard.className = "dom-story-card";
      sCard.style.marginBottom = "12px";
      if (dm.story_summary) sCard.innerHTML = `<div class="dom-story-text">${escapeHtml(dm.story_summary)}</div>`;
      if (relayStages.length) {
        const rBar = document.createElement("div");
        rBar.className = "dom-relay-bar";
        rBar.innerHTML = `<span class="relay-lbl">产出接力：</span>`;
        relayStages.forEach((group, idx) => {
          if (idx > 0) { const arr = document.createElement("span"); arr.className = "relay-arr"; arr.textContent = "→"; rBar.appendChild(arr); }
          group.forEach((ok, gi) => {
            if (gi > 0) { const sl = document.createElement("span"); sl.className = "muted-sm"; sl.textContent = "∥"; rBar.appendChild(sl); }
            const info = objPlainInfo(ok, objsMap);
            const ch = document.createElement("span");
            ch.className = "relay-chip" + (info.isPkg ? " pkg" : "");
            ch.textContent = `${info.icon} ${info.name}`;
            rBar.appendChild(ch);
          });
        });
        sCard.appendChild(rBar);
      }
      tabBody.appendChild(sCard);
    }
    renderOneToOnePlaybook(tabBody, state.domDetail, {
      selectedGateId: state.selectedGateId,
      onSelectGate: (g) => {
        state.selectedGateId = g.id;
        renderDomainPanoramicDetail(container);
        renderCopilotContext();
      },
      onChatGate: (g, stepNum) => {
        state.selectedGateId = g.id;
        state.linkDomainContext = true;
        toggleCopilot(true);
        renderDomainPanoramicDetail(container);
        renderCopilotContext();
        const inp = $("chat-input");
        inp.value = editable
          ? `帮我调整第 ${stepNum} 关「${g.name}」（${g.id}）：`
          : `请基于系统流程「${dm.title}」派生一份我的专属副本（clone_and_update），并把第 ${stepNum} 关「${g.name}」（${g.id}）改成：`;
        inp.focus();
      },
    });
  } else {
    renderDomainShareTab(tabBody, dm);
  }

  inner.appendChild(tabBody);
  container.appendChild(inner);
  if (prevScrollTop > 0) {
    container.scrollTop = prevScrollTop;
    requestAnimationFrame(() => { container.scrollTop = prevScrollTop; });
  }
}

async function renderDomainShareTab(box, dm) {
  if (!dm.editable) {
    box.innerHTML = `<div class="card">
      <div class="card-title"><span>🏛️ 系统内置标准域</span><span class="badge badge-sealed">只读保护</span></div>
      <div class="card-meta">系统内置域不可直接卸载或覆盖；你可以点击上方「🧬 派生为我的可改副本」，派生后即可自由对话修改、导出 .zip 或推送给同事。</div>
    </div>`;
    return;
  }
  const roster = await apiGet("/api/peer/roster?probe=0");
  const peers = roster.peers || [];
  const card = document.createElement("div");
  card.className = "card";
  card.innerHTML = `<div class="card-title"><span>🤝 导出与团队分享「${escapeHtml(dm.title)}」</span><span class="badge badge-write">纯声明式包 · 零内核脚本</span></div>
    <div class="card-meta">将本域的门禁主干/支干/回跳环、对象契约与盲审标准打成离线包，安全分享给同事或放进 NAS 共享库。</div>`;
  const row = document.createElement("div");
  row.className = "row-gap";
  row.style.marginTop = "10px";
  const pSel = document.createElement("select");
  if (peers.length) peers.forEach((p) => pSel.add(new Option(`${p.online ? "🟢" : "🔵"} ${p.alias}`, p.node_id)));
  else pSel.add(new Option("（暂无已配对同事，可去协同广场配对）", ""));

  const bPeer = document.createElement("button"); bPeer.className = "btn btn-sm btn-primary"; bPeer.textContent = "🚀 推给在线同事";
  bPeer.onclick = async () => {
    if (!pSel.value) { showToast("请先在协同广场配对同事，或使用导出 .zip"); return; }
    const r = await apiPost("/api/domains/share", { domain_id: dm.domain_id, title: dm.title, mode: "peer", target: pSel.value });
    showToast(r.ok ? `已通过 ${r.transport || "协同网络"} 推送给同事！` : (r.message || r.error_code), 4500);
  };
  const bNas = document.createElement("button"); bNas.className = "btn btn-sm"; bNas.textContent = "🗄️ 发布到 NAS 共享库";
  bNas.onclick = async () => {
    const r = await apiPost("/api/domains/share", { domain_id: dm.domain_id, title: dm.title, mode: "nas" });
    showToast(r.ok ? `已放进共享目录：${r.rel_path}` : (r.message || r.error_code), 4500);
  };
  const bZip = document.createElement("button"); bZip.className = "btn btn-sm"; bZip.textContent = "📤 下载 .zip 离线包";
  bZip.onclick = () => { window.location.href = `/api/domains/export?domain=${encodeURIComponent(dm.domain_id)}`; };
  const bDel = document.createElement("button"); bDel.className = "btn btn-sm btn-danger";
  bDel.textContent = dm.is_core ? "🗑 删除此预置工作舱" : "🗑 卸载此自定义工作舱";
  bDel.onclick = async () => {
    const extraHint = dm.is_core
      ? `\n\n数据卷 ${dm.domain_id}-data 会完整保留；随时可在右侧副驾输入 /restore-pod ${dm.domain_id} 从 GewuSpace 预置包一键恢复。`
      : "（已经产生的任务文档与数据卷将安全保留）";
    const ok = await uiConfirm({
      title: dm.is_core ? "删除预置工作舱" : "卸载自定义工作舱",
      description: `确定删除工作舱「${dm.title}」？${extraHint}`,
      confirmText: dm.is_core ? "确认删除" : "确认卸载",
      danger: true,
    });
    if (!ok) return;
    const r = await apiPost("/api/domains/delete", { domain_id: dm.domain_id });
    if (r.ok) {
      showToast(r.note || `已删除 ${dm.title}`, 4500);
      await loadDesktopState();
      await loadDomainsOverview();
      goDomainsHome();
    } else {
      showToast(r.message || r.error_code);
    }
  };
  row.append(pSel, bPeer, bNas, bZip, bDel);
  card.appendChild(row);
  if (dm.is_core) {
    const tip = document.createElement("div");
    tip.className = "muted-sm";
    tip.style.marginTop = "10px";
    tip.innerHTML = `💡 预置包已归档至 <code>GewuSpace/packages/presets/${escapeHtml(dm.domain_id)}.zip</code>；如需重置或删除后恢复，在右侧副驾发送 <code>/restore-pod ${escapeHtml(dm.domain_id)}</code> 或说「恢复预置工作舱」。`;
    card.appendChild(tip);
  }
  box.appendChild(card);
}

// ================= Full-Canvas Two-Stage Create Domain (Fix #3: Zero Cramped Modal!) =================

function renderFullCanvasCreateDomain(container) {
  container.innerHTML = "";
  const inner = document.createElement("div");
  inner.className = "stage-inner";

  if (state.createDraftStage === 1) {
    const sp = state.createDraftSpec;
    const tpls = state.domTemplates || [];

    const head = document.createElement("div");
    head.innerHTML = `
      <h1 class="stage-h1">✨ 新建舱 · 第 1 步：口述流程与起步骨架</h1>
      <div class="stage-sub">先在宽敞的主画布中生成「门禁主干 / 分叉 / 回跳示意草图」，配合右侧副驾自由对话微调；你确认满意后，再真正落盘生成工作舱 <code>DOMAIN.md</code> 与 <code>schema/*.yaml</code>。</div>
    `;
    inner.appendChild(head);

    const card = document.createElement("div");
    card.className = "card";
    card.style.padding = "22px";
    card.innerHTML = `
      <div class="form-field" style="margin-bottom:16px">
        <span style="font-weight:650;color:var(--text)">1. 用几句话描述你的工作流（可选，也可以直接挑一个起步骨架再和右侧副驾聊着改）</span>
        <textarea id="draft-prompt" rows="3" placeholder="例如：我想建一个合同法务审查舱：先把合同原文归档 → 并行做技术风控和商务合规两路评估 → 汇总生成意见书由我亲手盖章，汇总存疑允许退回两路重审。">${escapeHtml(sp.prompt)}</textarea>
      </div>
      <div style="font-weight:650;color:var(--text);font-size:14px;margin-bottom:10px">2. 选择起步门禁骨架（生成预览后可随时让右侧副驾任意加减门禁、分叉与回跳环）</div>
      <div id="draft-tpl-grid" class="tpl-card-grid"></div>
      <div class="form-grid" style="margin-top:16px">
        <label class="form-field">中文名称<input id="draft-title" type="text" placeholder="例如：合同法务审查" value="${escapeHtml(sp.title)}" /></label>
        <label class="form-field">英文标识（如 GewuLegal）<input id="draft-id" type="text" placeholder="GewuLegal" value="${escapeHtml(sp.domain_id)}" /></label>
        <label class="form-field">简短命令名（如 legal）<input id="draft-alias" type="text" placeholder="legal" value="${escapeHtml(sp.cli_alias)}" /></label>
      </div>
      <div class="btn-group" style="margin-top:18px;justify-content:flex-end">
        <button id="btn-draft-chat" class="btn">💬 发给右侧副驾帮我构思门禁</button>
        <button id="btn-draft-preview" class="btn btn-primary">✨ 生成门禁示意预览（尚未落盘）→</button>
      </div>
    `;

    const tGrid = card.querySelector("#draft-tpl-grid");
    tpls.forEach((t) => {
      const tc = document.createElement("div");
      tc.className = "tpl-card" + (sp.template === t.id ? " selected" : "");
      tc.innerHTML = `<div class="tpl-card-title">${escapeHtml(t.label)}</div><div class="tpl-card-desc">${escapeHtml(t.summary)}</div>`;
      tc.onclick = () => {
        sp.template = t.id;
        renderFullCanvasCreateDomain(container);
      };
      tGrid.appendChild(tc);
    });

    const syncFields = () => {
      sp.prompt = card.querySelector("#draft-prompt").value.trim();
      sp.title = card.querySelector("#draft-title").value.trim() || "我的新工作舱";
      sp.domain_id = card.querySelector("#draft-id").value.trim() || "GewuCustomFlow";
      sp.cli_alias = card.querySelector("#draft-alias").value.trim().toLowerCase() || "customflow";
      sp.story_summary = sp.prompt;
    };

    card.querySelector("#btn-draft-preview").onclick = async () => {
      syncFields();
      const r = await apiPost("/api/domains/draft-preview", {
        domain_id: sp.domain_id,
        cli_alias: sp.cli_alias,
        title: sp.title,
        template: sp.template,
        story_summary: sp.story_summary,
      });
      if (!r.ok) { showToast(r.message || r.error_code, 4500); return; }
      state.createDraftPreview = r;
      state.createDraftStage = 2;
      state.createDraftSelectedGateId = "";
      renderChrome();
      renderFullCanvasCreateDomain(container);
      renderCopilotContext();
      showToast("已生成全画布门禁示意草稿（尚未写盘），可点选任意门禁在右侧副驾微调！", 3600);
    };

    card.querySelector("#btn-draft-chat").onclick = async () => {
      syncFields();
      const r = await apiPost("/api/domains/draft-preview", {
        domain_id: sp.domain_id,
        cli_alias: sp.cli_alias,
        title: sp.title,
        template: sp.template,
        story_summary: sp.story_summary,
      });
      if (r.ok) {
        state.createDraftPreview = r;
        state.createDraftStage = 2;
        renderChrome();
        renderFullCanvasCreateDomain(container);
        renderCopilotContext();
      }
      toggleCopilot(true);
      $("chat-input").value = sp.prompt
        ? `请根据我的想法帮我设计这个新工作舱「${sp.title}」（${sp.domain_id} / ${sp.cli_alias}）的完整门禁主干、并行或条件支干以及回跳环（loopbacks），输出 gewu-domain-patch 供我在全画布预览：\n${sp.prompt}`
        : `我想新建一个工作舱「${sp.title}」，请帮我设计清晰的门禁主干、分叉和回跳闭环，输出 gewu-domain-patch 供我在全画布预览。`;
      sendChatTurn();
    };

    inner.appendChild(card);
    container.appendChild(inner);
    return;
  }

  // Stage 2: Full-Canvas Interactive Draft Preview (NOT a cramped modal!)
  const pr = state.createDraftPreview;
  if (!pr || !pr.domain) { state.createDraftStage = 1; renderFullCanvasCreateDomain(container); return; }
  const dm = pr.domain;

  // Top Amber Draft Confirmation Banner
  const banner = document.createElement("div");
  banner.className = "draft-banner";
  banner.innerHTML = `
    <div>
      <div class="draft-banner-title">📝 新建舱草稿预览 · 尚未写入 DOMAIN.md 与 schema/*.yaml</div>
      <div class="draft-banner-sub">点击下方任意门禁节点即可在右侧副驾对话微调主干、支干、回跳环或盲审标准；满意后点右侧按钮正式建舱。</div>
    </div>
    <div class="btn-group">
      <button id="btn-draft-back" class="btn btn-sm">← 修改名称与骨架</button>
      <button id="btn-draft-materialize" class="btn btn-primary">✅ 确认建舱，生成 DOMAIN.md 与 schema</button>
    </div>
  `;
  banner.querySelector("#btn-draft-back").onclick = () => {
    state.createDraftStage = 1;
    renderChrome();
    renderFullCanvasCreateDomain(container);
    renderCopilotContext();
  };
  banner.querySelector("#btn-draft-materialize").onclick = async () => {
    const b = banner.querySelector("#btn-draft-materialize");
    b.disabled = true;
    b.textContent = "正在生成 DOMAIN.md 与 schema…";
    const r = await apiPost("/api/domains/create", {
      domain_id: dm.domain_id,
      cli_alias: dm.cli_alias,
      title: dm.title,
      story_summary: dm.story_summary,
      template: dm.template || state.createDraftSpec.template,
      scope_mode: dm.scope_mode || "scoped_instance",
      objects: pr.objects,
      gates: pr.gates,
      rubrics: pr.rubrics,
    });
    if (r.ok) {
      showToast(`已正式落盘生成「${r.title || r.domain_id}」（DOMAIN.md + schema/*.yaml）！`, 4000);
      await loadDesktopState();
      await loadDomainsOverview(r.domain_id);
      await openDomainDetail(r.domain_id);
    } else {
      b.disabled = false;
      b.textContent = "✅ 确认建舱，生成 DOMAIN.md 与 schema";
      showToast(`落盘失败：${r.message || r.error_code}`, 5000);
    }
  };
  inner.appendChild(banner);

  // Draft Identity + Story + Relay
  const storyCard = document.createElement("div");
  storyCard.className = "dom-story-card";
  storyCard.innerHTML = `
    <div class="row-gap">
      <strong style="font-size:17px;color:var(--text)">✨ ${escapeHtml(dm.title)}</strong>
      <span class="badge mono">${escapeHtml(dm.domain_id)} · /${escapeHtml(dm.cli_alias)}</span>
      <span class="badge badge-sealed">草稿态</span>
    </div>
    <div class="dom-story-text">${escapeHtml(dm.story_summary || "")}</div>
  `;
  inner.appendChild(storyCard);

  // Full-Width Panoramic Gate-Loop Draft Canvas
  const dagSec = document.createElement("section");
  dagSec.className = "dag-section";
  dagSec.innerHTML = `
    <div class="dag-section-head">
      <strong class="dag-section-title">门禁示意全景预览（全画布）</strong>
      <span class="muted-sm">点选任意关卡自动钉选至右侧副驾进行口语修改</span>
    </div>
  `;
  const dagWrap = document.createElement("div");
  dagWrap.className = "dag-wrap";
  renderPanoramicGateCanvas(dagWrap, pr, {
    isDraft: true,
    selectedGateId: state.createDraftSelectedGateId,
    onSelectGate: (g) => {
      state.createDraftSelectedGateId = (state.createDraftSelectedGateId === g.id ? "" : g.id);
      renderFullCanvasCreateDomain(container);
      renderCopilotContext();
    },
    onChatGate: (g, stepNum) => {
      state.createDraftSelectedGateId = g.id;
      toggleCopilot(true);
      renderFullCanvasCreateDomain(container);
      renderCopilotContext();
      const inp = $("chat-input");
      inp.value = `请帮我修改草稿里第 ${stepNum} 关「${g.name}」（${g.id}）：`;
      inp.focus();
    },
  });
  dagSec.appendChild(dagWrap);
  inner.appendChild(dagSec);

  // Full 1:1 Plain-Language Playbook for Draft Gates
  const pbSec = document.createElement("div");
  renderOneToOnePlaybook(pbSec, pr, {
    selectedGateId: state.createDraftSelectedGateId,
    onSelectGate: (g) => {
      state.createDraftSelectedGateId = g.id;
      renderFullCanvasCreateDomain(container);
      renderCopilotContext();
    },
    onChatGate: (g, stepNum) => {
      state.createDraftSelectedGateId = g.id;
      toggleCopilot(true);
      renderFullCanvasCreateDomain(container);
      renderCopilotContext();
      const inp = $("chat-input");
      inp.value = `请帮我修改草稿里第 ${stepNum} 关「${g.name}」（${g.id}）：`;
      inp.focus();
    },
  });
  inner.appendChild(pbSec);
  container.appendChild(inner);
}

// ================= View 3: Task Cockpit (G01 Entry -> Live Flow Loop -> Gate-Linked Deliverables Preview) =================

function collectFilesForActiveTask() {
  const dom = state.activeTaskDomain || state.selectedDomainId;
  const sc = state.activeTaskScope || "default";
  const topic = state.activeTaskTopic || "";
  const matched = state.tasksTree.filter((t) => {
    if (t.domain !== dom) return false;
    if (topic) return t.topic === topic || t.title === topic || t.scope === topic;
    if (sc === "default") return true;
    return t.scope === sc || t.topic === sc || (t.title && t.title === state.activeTaskTitle);
  });
  const srcList = matched.length ? matched : state.tasksTree.filter((t) => t.domain === dom);
  const seen = new Set();
  const drafts = [];
  const deliverables = [];
  const references = [];
  const pushUnique = (arr, f, bucket) => {
    if (!f || !f.rel_path || seen.has(f.rel_path)) return;
    seen.add(f.rel_path);
    arr.push({ ...f, _bucket: bucket });
  };
  srcList.forEach((t) => {
    (t.groups?.drafts || []).forEach((f) => pushUnique(drafts, f, "drafts"));
    (t.groups?.deliverables || []).forEach((f) => pushUnique(deliverables, f, "deliverables"));
    (t.groups?.references || []).forEach((f) => pushUnique(references, f, "references"));
  });
  const all = [...deliverables, ...drafts, ...references];
  return {
    drafts, deliverables, references, all,
    baseDraftDir: srcList[0]?.draft_dir || `${dom}-data/60-workbench`,
    manifestRel: srcList[0]?.manifest_rel || "",
    manifestSummary: srcList[0]?.summary || "",
    manifestTags: srcList[0]?.tags || [],
    manifestTitle: srcList[0]?.title || "",
  };
}

function filterFilesForGate(filesObj, gate, detail, stepNum) {
  const all = filesObj.all || [];
  if (!gate) return all;
  const objsMap = detail?.objects || {};
  const gates = detail?.gates || [];
  const gCode = fmtGateCode(gate.id).toLowerCase();
  const objKeys = new Set([
    ...(Array.isArray(gate.required_objects) ? gate.required_objects : []),
    ...(Array.isArray(gate.target_types) ? gate.target_types : []),
    ...(gate.status_in && typeof gate.status_in === "object" ? Object.keys(gate.status_in) : []),
  ]);
  const dirs = [];
  const prefixes = [];
  objKeys.forEach((k) => {
    const sp = objsMap[k] || {};
    if (sp.dir) dirs.push(String(sp.dir).replace(/^\/+|\/+$/g, "").toLowerCase());
    if (sp.prefix) prefixes.push(`${String(sp.prefix).toUpperCase()}-`);
  });
  const isFirst = stepNum === 1;
  const isFinal = stepNum === gates.length || gate.gate_scope === "package";

  return all.filter((f) => {
    if (f.gate_id && (f.gate_id === gate.id || fmtGateCode(f.gate_id).toLowerCase() === gCode)) return true;
    const sp = String(f.short_path || "").toLowerCase();
    const firstSeg = sp.split("/")[0] || "";
    const mDir = firstSeg.match(/^(g\d+[a-z]?)(?:[-_]|$)/i);
    if (mDir) {
      return fmtGateCode(mDir[1]).toLowerCase() === gCode;
    }
    const cid = String(f.card_id || "").toUpperCase();
    const dn = String(f.display_name || "").toUpperCase();
    if (isFirst && (sp.includes("g01a-dropzone") || sp.includes("00-dropzone") || sp.includes("dropzone"))) {
      return true;
    }
    if (f.object_type && objKeys.has(f.object_type)) return true;
    if (dirs.some((d) => d && (sp.startsWith(d + "/") || sp.includes("/" + d + "/") || sp === d))) return true;
    if (prefixes.some((px) => cid.startsWith(px) || dn.startsWith(px))) return true;
    if (isFinal && f._bucket === "deliverables" && !f.gate_id) return true;
    return false;
  });
}

async function promptCreateTaskDraft(baseDraftDir, { openInDeliverable = false } = {}) {
  const name = await uiPrompt({
    title: "✏️ 新建草稿文档",
    description: "文件将创建在当前任务的工作台草稿目录，可随时编辑与保存。",
    defaultValue: "notes.md",
    placeholder: "例如：notes.md 或 调研纪要.md",
    confirmText: "创建草稿",
  });
  if (!name || !name.trim()) return;
  const clean = name.trim().replace(/^\/+/, "");
  const rel = `${baseDraftDir}/${clean.endsWith(".md") ? clean : clean + ".md"}`;
  const r = await apiPost("/api/workbench/save", { path: rel, content: `# ${clean.replace(/\.md$/, "")}\n\n` });
  if (r.ok) {
    await markActiveTaskTouched(clean.replace(/\.md$/, ""));
    await loadVaultTree();
    if (openInDeliverable) {
      await openDeliverableView(state.activeTaskDomain, state.activeTaskScope, state.activeTaskTitle, rel, { skipDiscard: true });
    } else {
      showToast(`已创建草稿：${clean}`);
      renderDomainsSpace();
      renderChrome();
    }
  } else {
    showToast(r.message || "创建失败");
  }
}

function renderTaskSideQuest(container) {
  const prevKey = container.dataset.renderKey || "";
  const nextKey = `task:${state.activeTaskDomain || state.selectedDomainId}:${state.activeTaskScope}`;
  const prevScrollTop = prevKey === nextKey ? container.scrollTop : 0;
  const prevDelivListScroll = prevKey === nextKey ? (container.querySelector(".task-deliv-list")?.scrollTop || 0) : 0;
  container.dataset.renderKey = nextKey;
  container.innerHTML = "";
  const inner = document.createElement("div");
  inner.className = "stage-inner";
  inner.style.gap = "14px";
  const targetDomId = state.activeTaskDomain || state.selectedDomainId;
  if (!state.domDetail || (targetDomId && state.domDetail?.domain?.domain_id !== targetDomId)) {
    inner.innerHTML = `<div class="card" style="padding:28px 20px;text-align:center"><div class="muted-sm">⏳ 正在加载业务域与任务门禁状态…</div></div>`;
    container.appendChild(inner);
    return;
  }
  const dm = state.domDetail?.domain || { domain_id: state.selectedDomainId, cli_alias: "research", title: state.selectedDomainId };
  const liveTask = (state.domDetail?.live_tasks || []).find((t) => t.scope === state.activeTaskScope) || {
    scope: state.activeTaskScope,
    title: state.activeTaskTitle,
    current_gate: (state.domDetail?.gates || [])[0]?.id || "G1",
    all_gates_passed: false,
    awaiting_signoff: [],
    gate_states: [],
  };
  const gates = state.domDetail?.gates || [];
  const gStates = Object.fromEntries(((liveTask.gate_states) || []).map((gs) => [gs.id, gs]));
  const isEphemeral = !!(state.ephemeralTask && state.ephemeralTask.scope === state.activeTaskScope);
  const files = collectFilesForActiveTask();

  if (!state.taskSelectedGateId || !gates.some((g) => g.id === state.taskSelectedGateId)) {
    state.taskSelectedGateId = liveTask.current_gate || gates[0]?.id || "";
  }
  const selGateIdx = Math.max(0, gates.findIndex((g) => g.id === state.taskSelectedGateId));
  const selGate = gates[selGateIdx] || null;

  // 1. Slim Task Header + Manifest Summary/Tags + Signoff / Enter Deliverable CTA
  const mfTitle = liveTask.title || files.manifestTitle || state.activeTaskTitle || state.activeTaskScope;
  const mfSummary = liveTask.summary || files.manifestSummary || "";
  const mfTags = (liveTask.tags && liveTask.tags.length) ? liveTask.tags : (files.manifestTags || []);
  state.activeTaskTitle = mfTitle;

  const hdr = document.createElement("div");
  hdr.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap";
  const isWaitSign = (liveTask.awaiting_signoff || []).length > 0;
  const stBadgeTxt = liveTask.all_gates_passed ? "已通关" : (isWaitSign ? `${fmtGateCode(liveTask.current_gate)} 待拍板` : `${fmtGateCode(liveTask.current_gate || "G01")} 进行中`);
  const maxPasses = Number(liveTask.max_gate_passes || 0);
  const totalPasses = Number(liveTask.total_gate_passes || 0);
  const recheckCnt = (liveTask.recheck_gates || []).length;
  hdr.innerHTML = `
    <div class="row-gap" style="min-width:0">
      <h1 class="stage-h1">${escapeHtml(mfTitle)}</h1>
      <span class="badge ${isWaitSign ? "badge-sealed" : (liveTask.all_gates_passed ? "badge-write" : "badge-info")}">${escapeHtml(stBadgeTxt)}</span>
      ${maxPasses >= 2 ? `<span class="badge badge-info" title="各门禁累计过关 ${totalPasses} 次，最高单关 ${maxPasses} 次">↻ 最高 ×${maxPasses}</span>` : ""}
      ${recheckCnt > 0 ? `<span class="badge badge-sealed" title="有 ${recheckCnt} 个曾通过的门禁等待本轮复核">↻ ${recheckCnt} 关待复核</span>` : ""}
      ${isEphemeral ? `<span class="badge badge-sealed">空任务（未改离开自动删）</span>` : ""}
    </div>
  `;
  const actGrp = document.createElement("div");
  actGrp.className = "btn-group";
  const bMeta = document.createElement("button");
  bMeta.className = "btn btn-sm";
  bMeta.textContent = "✎ 元信息";
  bMeta.title = "编辑 MANIFEST 任务名称、短标题、摘要与标签";
  bMeta.onclick = () => { state.taskMetaEditOpen = !state.taskMetaEditOpen; renderTaskSideQuest(container); };
  actGrp.appendChild(bMeta);
  const bDelTask = document.createElement("button");
  bDelTask.className = "btn btn-sm btn-ghost-danger";
  bDelTask.textContent = "🗑 删除";
  bDelTask.title = "删除当前任务（可选择是否同时删除数据卷内容）";
  bDelTask.onclick = () => openDeleteTaskModal({ domainId: dm.domain_id, scope: state.activeTaskScope, title: mfTitle });
  actGrp.appendChild(bDelTask);
  if (isWaitSign) {
    const signGate = liveTask.awaiting_signoff[0];
    const gs = gStates[signGate] || {};
    const bSign = document.createElement("button");
    bSign.className = "btn btn-sm btn-primary";
    bSign.textContent = `✍️ 盖章 ${fmtGateCode(signGate)}`;
    bSign.onclick = async () => {
      const r = await apiPost("/api/signoff-gate", {
        domain: dm.cli_alias,
        scope: state.activeTaskScope,
        gate: signGate,
        expected_sha: gs.pack_digest || "",
        ...(gs.package ? { package: gs.package } : {}),
      });
      showToast(r.ok ? `已盖章放行 ${fmtGateCode(signGate)}` : (r.message || "签批失败"), 3500);
      await loadDomainsOverview(dm.domain_id);
      await loadDomainDetail(dm.domain_id);
      await loadPending();
      renderTaskSideQuest(container);
    };
    actGrp.appendChild(bSign);
  }
  if (files.all.length) {
    const bDoc = document.createElement("button");
    bDoc.className = "btn btn-sm";
    bDoc.textContent = `📂 查看交付物 (${files.all.length}) →`;
    bDoc.onclick = () => openDeliverableView(dm.domain_id, state.activeTaskScope, mfTitle, (files.deliverables[0] || files.all[0]).rel_path, { topic: state.activeTaskTopic, skipDiscard: true });
    actGrp.appendChild(bDoc);
  }
  hdr.appendChild(actGrp);
  inner.appendChild(hdr);

  if (mfSummary || mfTags.length || state.taskMetaEditOpen) {
    const mBar = document.createElement("div");
    mBar.className = "task-meta-bar";
    if (state.taskMetaEditOpen) {
      mBar.innerHTML = `
        <div class="form-grid" style="margin-top:0">
          <label class="form-field">任务标题<input id="mf-in-title" type="text" value="${escapeHtml(mfTitle)}" /></label>
          <label class="form-field">短标题（写入 MANIFEST）<input id="mf-in-short-title" type="text" value="${escapeHtml(liveTask.short_title || "")}" placeholder="2-12字简短标识" /></label>
        </div>
        <div class="form-grid" style="margin-top:6px">
          <label class="form-field">标签（逗号分隔）<input id="mf-in-tags" type="text" value="${escapeHtml(mfTags.join(", "))}" placeholder="例如：数据编织, 元数据" /></label>
          <label class="form-field">任务简介<input id="mf-in-summary" type="text" value="${escapeHtml(mfSummary)}" placeholder="一句话介绍本任务目标（可自动从文档或交互生成）" /></label>
        </div>
        <div class="btn-group" style="margin-top:6px">
          <button id="mf-btn-save" class="btn btn-sm btn-primary">保存到 MANIFEST</button>
          <button id="mf-btn-cancel" class="btn btn-sm">收起</button>
        </div>
      `;
      mBar.querySelector("#mf-btn-cancel").onclick = () => { state.taskMetaEditOpen = false; renderTaskSideQuest(container); };
      mBar.querySelector("#mf-btn-save").onclick = async () => {
        const nt = mBar.querySelector("#mf-in-title").value.trim();
        const nst = mBar.querySelector("#mf-in-short-title").value.trim();
        const ns = mBar.querySelector("#mf-in-summary").value.trim();
        const ntags = mBar.querySelector("#mf-in-tags").value.split(/[,，\s]+/).map((x) => x.trim().replace(/^#/, "")).filter(Boolean);
        const r = await apiPost("/api/tasks/manifest", {
          domain_id: dm.domain_id, scope: state.activeTaskScope,
          title: nt, short_title: nst, summary: ns, tags: ntags, overwrite: true,
        });
        if (r.ok) {
          state.taskMetaEditOpen = false;
          state.ephemeralTask = null;
          applyTaskRenameFromResp(r);
          showToast(r.renamed_from ? `已更新 MANIFEST 并重命名目录为 ${r.scope}` : "已更新 MANIFEST 任务元信息");
          await Promise.all([loadVaultTree(), loadDomainsOverview(dm.domain_id), loadDomainDetail(dm.domain_id)]);
          renderTaskSideQuest(container);
          renderChrome();
        } else {
          showToast(r.message || "保存失败");
        }
      };
    } else {
      mBar.innerHTML = `
        ${mfSummary ? `<div style="font-size:12.5px;color:var(--text-soft);line-height:1.5">${escapeHtml(mfSummary)}</div>` : ""}
        ${mfTags.length ? `<div class="row-gap">${mfTags.map((tg) => `<span class="task-tag-chip">#${escapeHtml(tg)}</span>`).join("")}</div>` : ""}
      `;
    }
    inner.appendChild(mBar);
  }

  // 2. Schema-Driven Dynamic Domain Entry Bar (open_dir / chat / web_fetch composed per domain layout.yaml)
  const rawEntries = Array.isArray(state.domDetail?.entries) && state.domDetail.entries.length
    ? state.domDetail.entries
    : [
        { id: "G01a", kind: "upload", label: "打开投递目录", icon: "📂", subdir: "", hint: `在访达 / 文件资源管理器中打开 ${state.activeTaskDisplayDir || "G01-dropzone"}` },
        { id: "G01b", kind: "chat", label: "交互立项", icon: "💬", prompt: "我想做：", hint: "带着任务上下文连到右侧副驾" },
        { id: "G01c", kind: "web_fetch", label: "Web 下载", icon: "🌐", subdir: "", hint: "粘贴网页链接，安全下载正文到任务目录" },
      ];
  const g01Box = document.createElement("div");
  g01Box.style.cssText = "display:flex;flex-direction:column;gap:8px";
  const g01Grid = document.createElement("div");
  const colCls = rawEntries.length === 1 ? "cols-1" : (rawEntries.length === 2 ? "cols-2" : (rawEntries.length >= 4 ? "cols-4" : ""));
  g01Grid.className = "g01-grid" + (colCls ? ` ${colCls}` : "");

  let activeWebEntry = null;
  const openDropzoneDir = async (subdir = "", entLabel = "投递目录") => {
    const r = await apiPost("/api/tasks/open-dropzone", {
      domain_id: dm.domain_id,
      scope: state.activeTaskScope,
      subdir: subdir || "",
    });
    if (!r.ok) {
      if (r.error_code === "E_NOT_FOUND") {
        showToast("当前 Web 服务还是旧版本进程，请在终端 Ctrl+C 后重启 ./gewu.command web --desktop 再试", 5000);
      } else {
        showToast(r.message || r.error_code || "打开目录失败", 4000);
      }
      return;
    }
    if (r.container_mode) {
      showToast(r.message || `请在宿主机打开：${r.rel_path}`, 4500);
      return;
    }
    const shortDst = subdir ? `G01-dropzone/${subdir}` : "G01-dropzone";
    showToast(`📂 已在系统文件管理器中打开「${entLabel}」（${shortDst}），拖入文件后切回即可自动同步`, 4000);
    // Auto-refresh task files when user switches back from Finder / Explorer
    const onReturnFocus = async () => {
      window.removeEventListener("focus", onReturnFocus);
      if (state.activeNav === "domains" && state.domSubView === "task" && state.activeTaskDomain === dm.domain_id) {
        await Promise.all([loadVaultTree(), loadDomainDetail(dm.domain_id), loadDomainsOverview(dm.domain_id)]);
      }
    };
    if (window._gewuDropzoneFocusHandler) {
      window.removeEventListener("focus", window._gewuDropzoneFocusHandler);
    }
    window._gewuDropzoneFocusHandler = onReturnFocus;
    window.addEventListener("focus", onReturnFocus, { once: true });
  };

  const fillCopilotPrompt = (text, toastMsg = "") => {
    toggleCopilot(true);
    const inp = $("chat-input");
    if (!inp) return;
    inp.value = text;
    autoGrowChatInput();
    inp.focus();
    inp.setSelectionRange(inp.value.length, inp.value.length);
    if (toastMsg) showToast(toastMsg, 2200);
  };

  rawEntries.forEach((ent) => {
    const kind = String(ent.kind || "chat").toLowerCase();
    const codeTxt = ent.id || "G01";
    const lblTxt = ent.label || (kind === "upload" ? "打开投递目录" : (kind === "web_fetch" ? "Web 下载" : "交互立项"));
    const icoTxt = ent.icon || (kind === "upload" ? "📂" : (kind === "web_fetch" ? "🌐" : "💬"));

    if (kind === "upload" || kind === "open_dir") {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "g01-card";
      btn.title = ent.hint || (ent.subdir ? `在访达 / 文件资源管理器中打开 G01-dropzone/${ent.subdir}` : `在访达 / 文件资源管理器中打开 ${state.activeTaskDisplayDir || "G01-dropzone"}`);
      const subHtml = ent.subdir
        ? `<div class="g01-card-sub">📂 打开 ${escapeHtml(ent.subdir)}/</div>`
        : `<div class="g01-card-sub">📂 打开本地目录</div>`;
      btn.innerHTML = `
        <div class="g01-card-ico">${escapeHtml(icoTxt)}</div>
        <div style="min-width:0">
          <div class="g01-card-code">${escapeHtml(codeTxt)}</div>
          <div class="g01-card-title">${escapeHtml(lblTxt)}</div>
          ${subHtml}
        </div>
      `;
      btn.onclick = () => openDropzoneDir(ent.subdir || "", lblTxt);
      g01Grid.appendChild(btn);
      return;
    }

    if (kind === "web_fetch") {
      activeWebEntry = ent;
      const btn = document.createElement("button");
      btn.className = "g01-card";
      btn.type = "button";
      btn.title = ent.hint || "粘贴网页链接，安全下载正文到任务目录";
      btn.innerHTML = `
        <div class="g01-card-ico">${escapeHtml(icoTxt)}</div>
        <div style="min-width:0">
          <div class="g01-card-code">${escapeHtml(codeTxt)}</div>
          <div class="g01-card-title">${escapeHtml(lblTxt)}</div>
        </div>
      `;
      btn.onclick = () => {
        state.g01cWebOpen = !state.g01cWebOpen;
        renderTaskSideQuest(container);
        if (state.g01cWebOpen) $("g01c-url-input")?.focus();
      };
      g01Grid.appendChild(btn);
      return;
    }

    // kind === "chat" (either compact interactive card or wide command-launcher card when `commands` present!)
    const cmds = Array.isArray(ent.commands) ? ent.commands : [];
    const basePrompt = `【${codeTxt} ${lblTxt} · ${dm.title} / ${state.activeTaskScope}】${ent.prompt || "我想做："}`;
    if (cmds.length) {
      const card = document.createElement("div");
      card.className = "g01-card g01-cmd-card";
      card.innerHTML = `
        <div class="g01-cmd-head">
          <div class="g01-cmd-head-main">
            <div class="g01-card-ico">${escapeHtml(icoTxt)}</div>
            <div style="min-width:0">
              <div class="g01-card-code">${escapeHtml(codeTxt)}</div>
              <div class="g01-card-title">${escapeHtml(lblTxt)}</div>
              ${ent.hint ? `<div class="muted-sm" style="margin-top:2px">${escapeHtml(ent.hint)}</div>` : ""}
            </div>
          </div>
          <button type="button" class="btn btn-sm btn-soft-accent" data-free-chat="1">💬 自由对话</button>
        </div>
        <div class="g01-cmd-list"></div>
      `;
      card.querySelector("[data-free-chat]").onclick = () => fillCopilotPrompt(basePrompt);
      const listEl = card.querySelector(".g01-cmd-list");
      cmds.forEach((c) => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "g01-cmd-chip";
        chip.title = c.desc ? `${c.desc}：${c.cmd}` : c.cmd;
        chip.innerHTML = `<span>⚡</span><span>${escapeHtml(c.label)}</span>`;
        chip.onclick = () => fillCopilotPrompt(c.cmd, `已填入指令「${c.label}」，在右侧副驾按发送即可执行`);
        listEl.appendChild(chip);
      });
      g01Grid.appendChild(card);
    } else {
      const btn = document.createElement("button");
      btn.className = "g01-card";
      btn.type = "button";
      btn.title = ent.hint || "带着任务上下文连到右侧副驾，先极速对齐方向";
      btn.innerHTML = `
        <div class="g01-card-ico">${escapeHtml(icoTxt)}</div>
        <div style="min-width:0">
          <div class="g01-card-code">${escapeHtml(codeTxt)}</div>
          <div class="g01-card-title">${escapeHtml(lblTxt)}</div>
        </div>
      `;
      btn.onclick = () => fillCopilotPrompt(basePrompt);
      g01Grid.appendChild(btn);
    }
  });
  g01Box.appendChild(g01Grid);

  if (state.g01cWebOpen && activeWebEntry) {
    const webSubdir = activeWebEntry.subdir || "";
    const wBar = document.createElement("div");
    wBar.className = "start-hero-form";
    wBar.innerHTML = `
      <input id="g01c-url-input" class="start-hero-input" type="text" placeholder="粘贴 https:// 网页链接，下载正文到 G01-dropzone${webSubdir ? `/${escapeHtml(webSubdir)}` : ""}…" />
      <button id="g01c-go-btn" class="btn btn-primary btn-sm">下载入库</button>
    `;
    const doFetch = async () => {
      const url = wBar.querySelector("#g01c-url-input").value.trim();
      if (!url) return;
      const b = wBar.querySelector("#g01c-go-btn");
      b.disabled = true; b.textContent = "下载中…";
      const r = await apiPost("/api/tasks/fetch-url", { domain_id: dm.domain_id, scope: state.activeTaskScope, url, subdir: webSubdir });
      b.disabled = false; b.textContent = "下载入库";
      if (r.ok) {
        state.ephemeralTask = null;
        state.g01cWebOpen = false;
        applyTaskRenameFromResp(r);
        if (gates[0]) state.taskSelectedGateId = gates[0].id;
        state.taskDelivFilter = "gate";
        showToast(`已下载：${r.title || r.filename}`);
        await Promise.all([loadVaultTree(), loadDomainsOverview(dm.domain_id), loadDomainDetail(dm.domain_id)]);
        if (r.rel_path) {
          await openFileInTaskSideQuest(r.rel_path, { silent: true });
        } else {
          renderTaskSideQuest(container);
        }
        renderChrome();
      } else {
        showToast(r.message || r.error_code || "下载失败", 4500);
      }
    };
    wBar.querySelector("#g01c-go-btn").onclick = doFetch;
    wBar.querySelector("#g01c-url-input").addEventListener("keydown", (e) => { if (e.key === "Enter") doFetch(); });
    g01Box.appendChild(wBar);
  }
  inner.appendChild(g01Box);

  // 3. Real-Time "流程闭环" (Draggable Panoramic Gate-Loop Canvas with Live Task Status)
  const dagSec = document.createElement("section");
  dagSec.className = "dag-section";
  dagSec.innerHTML = `
    <div class="dag-section-head">
      <div class="row-gap">
        <strong class="dag-section-title">流程闭环 · 实时状态</strong>
        <span class="muted-sm">点击节点联动下方内容，拖拽节点可手动布局</span>
      </div>
      <div class="row-gap muted-sm">
        <span style="color:var(--ok-text)">✓ 已过</span>
        <span style="color:var(--accent-bright)">● 进行中</span>
        <span style="color:var(--warn-text)">↻ 待复核</span>
        <span style="color:var(--warn-text)">🔔 待签</span>
        <span style="color:var(--warn-text)">↩ 回跳环</span>
      </div>
    </div>
  `;
  const dagWrap = document.createElement("div");
  dagWrap.className = "dag-wrap";
  if (state.domDetail) {
    renderPanoramicGateCanvas(dagWrap, state.domDetail, {
      isDraft: false,
      liveTask,
      selectedGateId: state.taskSelectedGateId,
      onSelectGate: async (g) => {
        state.taskSelectedGateId = g.id;
        state.taskDelivFilter = "gate";
        const gIdx = Math.max(0, gates.findIndex((x) => x.id === g.id));
        const gFiles = filterFilesForGate(files, g, state.domDetail, gIdx + 1);
        if (gFiles.length && !gFiles.some((f) => f.rel_path === state.activeFile)) {
          await openFileInTaskSideQuest(gFiles[0].rel_path, { silent: true });
        } else {
          renderTaskSideQuest(container);
        }
        renderCopilotContext();
      },
      onChatGate: (g) => {
        state.taskSelectedGateId = g.id;
        toggleCopilot(true);
        renderCopilotContext();
        const inp = $("chat-input");
        inp.value = `请帮我推进任务「${state.activeTaskTitle || state.activeTaskScope}」的 ${fmtGateFull(g.id, g.name)}：`;
        inp.focus();
      },
    });
  }
  dagSec.appendChild(dagWrap);
  inner.appendChild(dagSec);

  // 4. Gate-Linked Inline Deliverable Viewer (Left File List + Right Document Reader right inside Task View!)
  const linkedFiles = selGate ? filterFilesForGate(files, selGate, state.domDetail, selGateIdx + 1) : files.all;
  const shownFiles = state.taskDelivFilter === "all" ? files.all : linkedFiles;
  const selGateTitle = selGate ? fmtGateFull(selGate.id, selGate.name) : "全部门禁";
  const plainSel = selGate ? translateGateToPlain(selGate, state.domDetail, selGateIdx + 1) : null;

  const delivPanel = document.createElement("section");
  delivPanel.className = "deliv-preview-panel";

  const pHead = document.createElement("div");
  pHead.className = "deliv-preview-head";
  pHead.innerHTML = `
    <div class="row-gap">
      <strong style="font-size:16px;color:var(--text)">📦 ${escapeHtml(selGateTitle)} · 交付物</strong>
      <div class="segmented">
        <button class="seg-btn ${state.taskDelivFilter === "gate" ? "active" : ""}" data-df="gate">本节点 (${linkedFiles.length})</button>
        <button class="seg-btn ${state.taskDelivFilter === "all" ? "active" : ""}" data-df="all">全部 (${files.all.length})</button>
      </div>
    </div>
    <div class="btn-group">
      <button id="btn-task-new-draft" class="btn btn-sm">＋ 新建草稿</button>
      <button id="btn-enter-deliv-mode" class="btn btn-sm btn-primary" title="进入交付物全屏阅读模式">↗ 全屏阅读</button>
    </div>
  `;
  pHead.querySelectorAll("[data-df]").forEach((b) => {
    b.onclick = async () => {
      state.taskDelivFilter = b.dataset.df;
      const nextList = state.taskDelivFilter === "all" ? files.all : linkedFiles;
      if (nextList.length && !nextList.some((f) => f.rel_path === state.activeFile)) {
        await openFileInTaskSideQuest(nextList[0].rel_path, { silent: true });
      } else {
        renderTaskSideQuest(container);
      }
    };
  });
  pHead.querySelector("#btn-task-new-draft").onclick = () => promptCreateTaskDraft(files.baseDraftDir, { openInDeliverable: false });
  pHead.querySelector("#btn-enter-deliv-mode").onclick = () => {
    const targetRel = state.activeFile || (shownFiles[0] || files.all[0])?.rel_path || "";
    openDeliverableView(dm.domain_id, state.activeTaskScope, mfTitle, targetRel, { topic: state.activeTaskTopic, skipDiscard: true });
  };
  delivPanel.appendChild(pHead);

  if (!shownFiles.length) {
    const emptyBox = document.createElement("div");
    emptyBox.className = "card";
    emptyBox.style.cssText = "margin:0;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding:14px 16px";
    const hwHint = plainSel ? plainSel.homework.text : "当前节点暂无产出文件";
    emptyBox.innerHTML = `
      <div>
        <div style="font-weight:600;color:var(--text);font-size:15px">${state.taskDelivFilter === "gate" ? `「${escapeHtml(selGateTitle)}」暂未生成关联交付物` : "当前任务目录为空"}</div>
        <div class="muted-sm" style="margin-top:4px">📦 ${escapeHtml(hwHint)}</div>
      </div>
      <div class="btn-group">
        ${state.taskDelivFilter === "gate" && files.all.length ? `<button id="btn-show-all-delivs" class="btn btn-sm">查看全部文件 (${files.all.length})</button>` : ""}
        <button id="btn-ask-gate-agent" class="btn btn-sm btn-primary">💬 让副驾推进此关</button>
      </div>
    `;
    const bAll = emptyBox.querySelector("#btn-show-all-delivs");
    if (bAll) {
      bAll.onclick = async () => {
        state.taskDelivFilter = "all";
        if (files.all.length) await openFileInTaskSideQuest(files.all[0].rel_path, { silent: true });
        else renderTaskSideQuest(container);
      };
    }
    emptyBox.querySelector("#btn-ask-gate-agent").onclick = () => {
      toggleCopilot(true);
      const inp = $("chat-input");
      inp.value = `请帮我推进当前任务「${state.activeTaskTitle || state.activeTaskScope}」的 ${selGateTitle}，产出对应交付物：`;
      inp.focus();
    };
    delivPanel.appendChild(emptyBox);
  } else {
    const split = document.createElement("div");
    split.className = "task-deliv-split";

    // Left: Gate-linked clickable file list (inline preview without leaving Task View!)
    const listPane = document.createElement("div");
    listPane.className = "task-deliv-list";
    shownFiles.forEach((f) => {
      const b = document.createElement("button");
      b.className = "tree-file-btn" + (f.rel_path === state.activeFile ? " active" : "");
      b.title = f.rel_path;
      const ico = f.writable ? "✏️" : (f.unlocked ? "🔓" : "📄");
      const signMark = f.signed ? `<span class="tree-signed-dot" title="已签批">✓</span>` : "";
      b.innerHTML = `<span class="tree-file-name">${ico} ${escapeHtml(f.card_title || f.display_name)}</span>${signMark}`;
      b.onclick = () => openFileInTaskSideQuest(f.rel_path);
      listPane.appendChild(b);
    });
    split.appendChild(listPane);

    const taskResizer = document.createElement("div");
    taskResizer.className = "tree-resizer soft";
    taskResizer.setAttribute("role", "separator");
    taskResizer.setAttribute("aria-orientation", "vertical");
    taskResizer.title = "左右拖拽调整文件列表宽度（双击恢复默认）";
    split.appendChild(taskResizer);
    bindTreeResizer(taskResizer, split, {
      cssVar: "--task-tree-width",
      storageKey: "gewu:task-tree-width",
      defaultWidth: 264,
      minWidth: 180,
      maxWidth: 520,
      label: "文件列表",
    });

    // Right: Inline Document Viewer/Editor (same rich reader + unlock + signoff + jump button!)
    mountDocShell(split, {
      files,
      fullHeight: false,
      gateHint: selGate?.id || "",
      onEnterDeliverable: () => {
        const targetRel = state.activeFile || shownFiles[0]?.rel_path || "";
        openDeliverableView(dm.domain_id, state.activeTaskScope, mfTitle, targetRel, { topic: state.activeTaskTopic, skipDiscard: true });
      },
    });
    delivPanel.appendChild(split);
  }
  inner.appendChild(delivPanel);
  container.appendChild(inner);
  if (prevScrollTop > 0) {
    container.scrollTop = prevScrollTop;
    requestAnimationFrame(() => { container.scrollTop = prevScrollTop; });
  }
  if (prevDelivListScroll > 0) {
    const newListPane = container.querySelector(".task-deliv-list");
    if (newListPane) {
      newListPane.scrollTop = prevDelivListScroll;
      requestAnimationFrame(() => { newListPane.scrollTop = prevDelivListScroll; });
    }
  }
}

// ================= Shared Document Viewer / Editor Shell (Used Inline in Task View & Full-Width in Deliverable View!) =================

const DOC_SCROLL_STORAGE_KEY = "gewu:doc-scroll-pos:v1";
const DOC_SCROLL_MAX_ENTRIES = 300;
let _docScrollCache = null;
let _docScrollPersistTimer = 0;

function _loadDocScrollCache() {
  if (_docScrollCache !== null) return _docScrollCache;
  try {
    const raw = localStorage.getItem(DOC_SCROLL_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : {};
    _docScrollCache = (parsed && typeof parsed === "object" && !Array.isArray(parsed)) ? parsed : {};
  } catch (_) {
    _docScrollCache = {};
  }
  return _docScrollCache;
}

function _flushDocScrollCache() {
  clearTimeout(_docScrollPersistTimer);
  _docScrollPersistTimer = 0;
  if (!_docScrollCache) return;
  try {
    const entries = Object.entries(_docScrollCache);
    if (entries.length > DOC_SCROLL_MAX_ENTRIES) {
      entries.sort((a, b) => Number(b[1]?.ts || 0) - Number(a[1]?.ts || 0));
      _docScrollCache = Object.fromEntries(entries.slice(0, DOC_SCROLL_MAX_ENTRIES));
    }
    localStorage.setItem(DOC_SCROLL_STORAGE_KEY, JSON.stringify(_docScrollCache));
  } catch (_) {
    // Ignore storage quota / private mode errors
  }
}

function _scheduleDocScrollFlush() {
  if (_docScrollPersistTimer) return;
  _docScrollPersistTimer = setTimeout(_flushDocScrollCache, 250);
}

function saveDocScrollPos(relPath, el, slot = "read", { immediate = false } = {}) {
  const p = String(relPath || "").trim();
  if (!p || !el || !el.isConnected) return;
  const top = Math.max(0, Math.round(el.scrollTop || 0));
  const maxScroll = Math.max(0, (el.scrollHeight || 0) - (el.clientHeight || 0));
  const ratio = maxScroll > 0 ? Number((top / maxScroll).toFixed(4)) : 0;
  const cache = _loadDocScrollCache();
  const prev = (cache[p] && typeof cache[p] === "object") ? cache[p] : {};
  const next = { ...prev, ts: Date.now() };
  if (slot === "edit") {
    next.editTop = top;
    next.editRatio = ratio;
  } else {
    next.readTop = top;
    next.readRatio = ratio;
  }
  cache[p] = next;
  if (immediate) _flushDocScrollCache();
  else _scheduleDocScrollFlush();
}

function saveActiveDocScrollPos(rootEl = document) {
  const p = String(state.activeFile || "").trim();
  if (!p) return;
  const rd = getActiveDocEl("studio-reader", rootEl);
  if (rd && rd.isConnected && !rd.classList.contains("hidden")) {
    saveDocScrollPos(p, rd, "read", { immediate: false });
  }
  const ed = getActiveDocEl("studio-editor", rootEl);
  if (ed && ed.isConnected && !ed.classList.contains("hidden")) {
    saveDocScrollPos(p, ed, "edit", { immediate: false });
  }
  const pv = document.querySelector("#vol-main-pane .vol-preview-doc, #vol-main-pane .vol-preview-stage");
  if (pv && pv.isConnected && pv.scrollHeight > pv.clientHeight) {
    saveDocScrollPos(p, pv, "read", { immediate: false });
  }
  _flushDocScrollCache();
}

function bindDocScrollMemory(el, relPath, slot = "read") {
  const p = String(relPath || "").trim();
  if (!el || !p) return;
  el.dataset.scrollMemPath = p;
  el.dataset.scrollMemSlot = slot;
  if (el._docScrollMemBound) return;
  el._docScrollMemBound = true;
  let throttleTimer = 0;
  el.addEventListener("scroll", () => {
    if (el._docScrollRestoring) return;
    const curPath = el.dataset.scrollMemPath || "";
    const curSlot = el.dataset.scrollMemSlot || "read";
    if (!curPath) return;
    clearTimeout(throttleTimer);
    throttleTimer = setTimeout(() => {
      if (el.isConnected && !el._docScrollRestoring && el.dataset.scrollMemPath === curPath) {
        saveDocScrollPos(curPath, el, curSlot, { immediate: false });
      }
    }, 100);
  }, { passive: true });
}

function restoreDocScrollPos(el, relPath, slot = "read") {
  const p = String(relPath || "").trim();
  if (!el || !p) return;
  if (typeof el._docScrollRestoreCleanup === "function") {
    el._docScrollRestoreCleanup();
    el._docScrollRestoreCleanup = null;
  }
  if (state._skipNextScrollRestorePath && state._skipNextScrollRestorePath === p) {
    state._skipNextScrollRestorePath = "";
    return;
  }
  const rec = _loadDocScrollCache()[p];
  if (!rec || typeof rec !== "object") return;
  const savedTop = Number(slot === "edit" ? rec.editTop : rec.readTop);
  const savedRatio = Number(slot === "edit" ? rec.editRatio : rec.readRatio);
  if (!(savedTop > 0 || savedRatio > 0)) return;

  let cancelled = false;
  let ro = null;
  let stopTimer = 0;
  let raf1 = 0;
  let raf2 = 0;

  const computeTarget = () => {
    const maxScroll = Math.max(0, (el.scrollHeight || 0) - (el.clientHeight || 0));
    if (savedTop > 0 && savedTop <= maxScroll) return savedTop;
    if (savedTop > 0 && maxScroll > 0) {
      return savedRatio > 0 ? Math.min(maxScroll, Math.round(savedRatio * maxScroll)) : maxScroll;
    }
    if (savedRatio > 0 && maxScroll > 0) return Math.round(savedRatio * maxScroll);
    return 0;
  };

  const applyOnce = () => {
    if (cancelled || !el.isConnected || el.dataset.scrollMemPath !== p) return;
    const target = computeTarget();
    if (target <= 0) return;
    el._docScrollRestoring = true;
    el.scrollTop = target;
    requestAnimationFrame(() => { el._docScrollRestoring = false; });
  };

  const cancelOnUserInteract = () => {
    cancelled = true;
    cleanup();
  };

  const cleanup = () => {
    if (raf1) cancelAnimationFrame(raf1);
    if (raf2) cancelAnimationFrame(raf2);
    if (stopTimer) clearTimeout(stopTimer);
    if (ro) { try { ro.disconnect(); } catch (_) {} ro = null; }
    el.removeEventListener("wheel", cancelOnUserInteract);
    el.removeEventListener("pointerdown", cancelOnUserInteract);
    el.removeEventListener("touchstart", cancelOnUserInteract);
    el.removeEventListener("keydown", cancelOnUserInteract);
    if (el._docScrollRestoreCleanup === cleanup) el._docScrollRestoreCleanup = null;
  };

  el._docScrollRestoreCleanup = cleanup;
  el.addEventListener("wheel", cancelOnUserInteract, { passive: true });
  el.addEventListener("pointerdown", cancelOnUserInteract, { passive: true });
  el.addEventListener("touchstart", cancelOnUserInteract, { passive: true });
  el.addEventListener("keydown", cancelOnUserInteract, { passive: true });

  applyOnce();
  raf1 = requestAnimationFrame(() => {
    applyOnce();
    raf2 = requestAnimationFrame(applyOnce);
  });

  if (typeof ResizeObserver === "function") {
    ro = new ResizeObserver(() => { applyOnce(); });
    ro.observe(el);
    if (el.firstElementChild) ro.observe(el.firstElementChild);
  }
  stopTimer = setTimeout(cleanup, 750);
}

if (!window._gewuDocScrollUnloadBound) {
  window._gewuDocScrollUnloadBound = true;
  window.addEventListener("beforeunload", () => {
    try { saveActiveDocScrollPos(); } catch (_) {}
  });
}

function recordDocNavHistory(relPath) {
  const p = String(relPath || "").trim();
  if (!p) return;
  if (state.docNavIndex >= 0 && state.docNavHistory[state.docNavIndex] === p) return;
  const next = state.docNavHistory.slice(0, state.docNavIndex + 1);
  next.push(p);
  if (next.length > 50) next.shift();
  state.docNavHistory = next;
  state.docNavIndex = next.length - 1;
}

async function navigateDocHistory(delta) {
  const targetIdx = state.docNavIndex + delta;
  if (targetIdx < 0 || targetIdx >= state.docNavHistory.length) return;
  const targetPath = state.docNavHistory[targetIdx];
  if (!targetPath) return;
  saveActiveDocScrollPos();
  state.docNavIndex = targetIdx;
  if (state.activeNav === "deliverables") {
    await openVolumeBrowserFile(
      { rel_path: targetPath, name: targetPath.split("/").pop(), ext: "." + (targetPath.split(".").pop() || "") },
      { fromHistory: true },
    );
  } else {
    await openFileInTaskSideQuest(targetPath, { silent: false, fromHistory: true });
  }
}

function mountDocShell(parentEl, { files, fullHeight = false, gateHint = "", onEnterDeliverable = null, onDeleteFile = null } = {}) {
  const activeFileRec = (files?.all || []).find((f) => f.rel_path === state.activeFile) || null;
  const reviewBy = state.activeFileReviewBy || activeFileRec?.review_by || "";
  const isSigned = !!(reviewBy || (activeFileRec && activeFileRec.signed));
  const isManifestFile = /MAI?NIFEST-.*\.md$/i.test((state.activeFile || "").split("/").pop() || "");
  const canEdit = !!(state.activeFileWritable || state.activeFileUnlocked);
  const canBack = state.docNavIndex > 0;
  const canFwd = state.docNavIndex >= 0 && state.docNavIndex < state.docNavHistory.length - 1;
  const prevName = canBack ? (state.docNavHistory[state.docNavIndex - 1].split("/").pop() || "") : "";
  const nextName = canFwd ? (state.docNavHistory[state.docNavIndex + 1].split("/").pop() || "") : "";

  const showInlinePath = !state.activeFile || state.activeNav !== "deliverables";
  const docShell = document.createElement("div");
  docShell.className = "doc-shell" + (fullHeight ? " doc-shell-full" : "");
  docShell.innerHTML = `
    <div class="doc-toolbar" title="${escapeHtml(state.activeFile || "")}">
      <div class="doc-toolbar-actions btn-group">
        <div class="doc-nav-btns" role="group" aria-label="文档历史导航">
          <button data-doc-role="btn-doc-back" type="button" class="icon-btn-circle sm" title="${canBack ? `返回上一页：${escapeHtml(prevName)}` : "暂无上一页"}" ${canBack ? "" : "disabled"}>←</button>
          <button data-doc-role="btn-doc-forward" type="button" class="icon-btn-circle sm" title="${canFwd ? `前进：${escapeHtml(nextName)}` : "暂无下一页"}" ${canFwd ? "" : "disabled"}>→</button>
        </div>
        <div data-doc-role="studio-view-seg" class="segmented ${state.activeFile ? "" : "hidden"}">
          <button type="button" class="seg-btn ${state.studioViewMode === "read" ? "active" : ""}" data-svm="read">阅读</button>
          <button type="button" class="seg-btn ${state.studioViewMode === "edit" ? "active" : ""}" data-svm="edit">${canEdit ? "源码/编辑" : "源码"}</button>
          ${canEdit ? `<button type="button" class="seg-btn ${state.studioViewMode === "split" ? "active" : ""}" data-svm="split">分屏</button>` : ""}
        </div>
        <button data-doc-role="btn-unlock-card" class="btn btn-sm ${(state.activeFile && !state.activeFileWritable && !state.activeFileUnlocked && !state.activeFile.startsWith("_peer-mounts/")) ? "" : "hidden"}">🔓 解锁</button>
        <button data-doc-role="btn-signoff-deliv" class="btn btn-sm btn-signoff ${isSigned ? "signed" : ""} ${(state.activeFile && !isManifestFile && !state.activeFile.startsWith("_peer-mounts/")) ? "" : "hidden"}" title="${isSigned ? `已审批通过（review_by: ${escapeHtml(reviewBy || "User")}），点击可撤销` : "签批审阅本交付物并写入 review_by（已读/审批标记）；门禁下全部交付物签批即自动过关"}">${isSigned ? "✓ 审批通过" : "✍️ 签批审阅"}</button>
        <button data-doc-role="btn-seal-card" class="btn btn-sm btn-primary ${state.activeFileUnlocked ? "" : "hidden"}">🔒 保存并重锁</button>
        <button data-doc-role="btn-save-draft" class="btn btn-sm ${(state.activeFileWritable || state.activeFileUnlocked) ? (state.activeFileUnlocked ? "" : "btn-primary") : "hidden"}">保存</button>
        ${state.activeFile ? `<a class="btn btn-sm" style="text-decoration:none" href="/api/volumes/raw?path=${encodeURIComponent(state.activeFile)}&download=1" download title="下载到本地">⬇️ 下载</a>` : ""}
        ${(state.activeFile && onDeleteFile) ? `<button data-doc-role="btn-delete-file" type="button" class="btn btn-sm btn-danger" title="永久删除当前文件">${ctx.viIconHtml ? ctx.viIconHtml("trash", 14) : "🗑️"}<span>删除</span></button>` : ""}
        ${onEnterDeliverable ? `<button data-doc-role="btn-doc-enter-deliv" class="btn btn-sm" title="切换到交付物全屏模式">↗ 全屏</button>` : ""}
        ${isSigned ? `<span class="badge badge-write" title="已读与审批标记（已写入文档 review_by）">👁 ${escapeHtml(reviewBy || "已读/已审")}</span>` : ""}
      </div>
      ${showInlinePath ? `<div class="doc-toolbar-meta row-gap" style="min-width:0"><span data-doc-role="studio-file-path" class="mono muted-sm" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(state.activeFile || "点击左侧文件查看或编辑")}</span></div>` : ""}
    </div>
    <details data-doc-role="studio-yaml-bar" class="yaml-bar hidden"></details>
    <div data-doc-role="diff-merge-bar" class="merge-banner ${state.pendingRemoteText !== null ? "" : "hidden"}">
      <span>副驾已更新此文档：</span>
      <button data-doc-role="btn-merge-accept" class="btn btn-sm btn-primary">采用新版</button>
      <button data-doc-role="btn-merge-keep" class="btn btn-sm">保留我的</button>
    </div>
    <div class="studio-body">
      <div data-doc-role="studio-reader" class="md-reader ${state.activeFile && state.studioViewMode !== "edit" ? "" : "hidden"}"></div>
      <textarea data-doc-role="studio-editor" class="studio-editor ${state.activeFile && state.studioViewMode === "read" ? "hidden" : ""}" placeholder="点击左侧文件即可在此阅读或编辑…"></textarea>
    </div>
  `;
  parentEl.appendChild(docShell);

  const ed = docShell.querySelector('[data-doc-role="studio-editor"]');
  const rd = docShell.querySelector('[data-doc-role="studio-reader"]');
  const restored = (state.dirtyEditorPath && state.dirtyEditorPath === state.activeFile && state.dirtyEditorText !== null)
    ? state.dirtyEditorText
    : (state.lastSavedText || "");
  ed.value = restored;
  ed.readOnly = !canEdit;
  if (state.activeFile) {
    bindDocScrollMemory(rd, state.activeFile, "read");
    bindDocScrollMemory(ed, state.activeFile, "edit");
  }
  applyStudioView(docShell);

  docShell.querySelectorAll("[data-svm]").forEach((b) => {
    b.onclick = () => {
      saveActiveDocScrollPos(docShell);
      state.studioViewMode = b.dataset.svm;
      docShell.querySelectorAll("[data-svm]").forEach((x) => x.classList.toggle("active", x.dataset.svm === state.studioViewMode));
      applyStudioView(docShell);
    };
  });
  const bBack = docShell.querySelector('[data-doc-role="btn-doc-back"]');
  if (bBack) bBack.onclick = () => navigateDocHistory(-1);
  const bFwd = docShell.querySelector('[data-doc-role="btn-doc-forward"]');
  if (bFwd) bFwd.onclick = () => navigateDocHistory(1);
  docShell.querySelector('[data-doc-role="btn-save-draft"]').onclick = saveWorkbenchDraft;
  docShell.querySelector('[data-doc-role="btn-unlock-card"]').onclick = unlockActiveCard;
  docShell.querySelector('[data-doc-role="btn-signoff-deliv"]').onclick = () => signoffActiveDeliverable(isSigned, activeFileRec?.gate_id || gateHint || "");
  docShell.querySelector('[data-doc-role="btn-seal-card"]').onclick = sealActiveCard;
  const bDelFile = docShell.querySelector('[data-doc-role="btn-delete-file"]');
  if (bDelFile && onDeleteFile) bDelFile.onclick = () => onDeleteFile(state.activeFile);
  const bJump = docShell.querySelector('[data-doc-role="btn-doc-enter-deliv"]');
  if (bJump && onEnterDeliverable) bJump.onclick = () => {
    saveActiveDocScrollPos(docShell);
    onEnterDeliverable();
  };
  docShell.querySelector('[data-doc-role="btn-merge-accept"]').onclick = () => {
    if (state.pendingRemoteText !== null) {
      saveActiveDocScrollPos(docShell);
      ed.value = state.pendingRemoteText;
      state.lastSavedText = state.pendingRemoteText;
      state.dirtyEditorPath = "";
      state.dirtyEditorText = null;
      state.pendingRemoteText = null;
      applyStudioView(docShell);
    }
    docShell.querySelector('[data-doc-role="diff-merge-bar"]').classList.add("hidden");
  };
  docShell.querySelector('[data-doc-role="btn-merge-keep"]').onclick = () => {
    state.pendingRemoteText = null;
    docShell.querySelector('[data-doc-role="diff-merge-bar"]').classList.add("hidden");
  };
  let splitPreviewTimer = 0;
  ed.addEventListener("input", () => {
    if (state.activeFile && ed.value !== state.lastSavedText) {
      state.dirtyEditorPath = state.activeFile;
      state.dirtyEditorText = ed.value;
    } else {
      state.dirtyEditorPath = "";
      state.dirtyEditorText = null;
    }
    if (state.studioViewMode === "split") {
      clearTimeout(splitPreviewTimer);
      splitPreviewTimer = setTimeout(() => {
        if (docShell.isConnected && state.studioViewMode === "split") {
          const prevRdTop = rd.scrollTop;
          applyStudioView(docShell, { skipScrollRestore: true });
          rd.scrollTop = prevRdTop;
        }
      }, 200);
    }
  });
  ed.addEventListener("mouseup", captureStudioSelection);
  ed.addEventListener("keyup", captureStudioSelection);
  rd.addEventListener("mouseup", captureStudioSelection);
  rd.addEventListener("click", (e) => {
    const a = e.target.closest("a.wikilink");
    if (a && !a.dataset.dvPath) handleWikilinkClick(a.dataset.card || "", a.dataset.heading || "", rd);
  });
}

// ================= View 4: Deliverable Mode (Stitch Skills Master-Detail: Left File Tree + Right Full Reader) =================

function renderDeliverableDocStage(container) {
  const prevKey = container.dataset.renderKey || "";
  const nextKey = `deliv:${state.activeTaskDomain || state.selectedDomainId}:${state.activeTaskScope}`;
  const prevSidebarScroll = prevKey === nextKey ? (container.querySelector(".deliv-sidebar")?.scrollTop || 0) : 0;
  container.dataset.renderKey = nextKey;
  container.innerHTML = "";
  const split = document.createElement("div");
  split.className = "deliv-master-detail";

  const sidebar = document.createElement("aside");
  sidebar.className = "deliv-sidebar";
  renderLeftRailFileTree(sidebar);
  split.appendChild(sidebar);

  const delivResizer = document.createElement("div");
  delivResizer.className = "tree-resizer";
  delivResizer.setAttribute("role", "separator");
  delivResizer.setAttribute("aria-orientation", "vertical");
  delivResizer.title = "左右拖拽调整文件树宽度（双击恢复默认）";
  split.appendChild(delivResizer);
  bindTreeResizer(delivResizer, split, {
    cssVar: "--deliv-tree-width",
    storageKey: "gewu:deliv-tree-width",
    defaultWidth: 280,
    minWidth: 180,
    maxWidth: 600,
    label: "文件树",
  });

  const mainPane = document.createElement("div");
  mainPane.className = "deliv-main-pane";
  const files = collectFilesForActiveTask();
  const canDelActive = Boolean(
    state.activeFile
    && !state.activeFile.startsWith("_peer-mounts/")
    && !state.activeFile.startsWith("_nas-shared/")
    && !state.activeFile.startsWith("分享给我/")
    && !state.activeFile.toLowerCase().startsWith("gewuticket-data/")
  );
  mountDocShell(mainPane, {
    files,
    fullHeight: true,
    gateHint: state.delivGateFilter || "",
    onDeleteFile: canDelActive ? async (relPath) => {
      const nm = String(relPath || "").split("/").pop() || relPath;
      const ok = await uiConfirm({
        title: `删除文件「${nm}」？`,
        description: `将永久删除文件「${relPath}」。此操作不可撤销。`,
        confirmText: "确认删除",
        danger: true,
      });
      if (!ok) return;
      const r = await apiPost("/api/volumes/delete-entry", { path: relPath, kind: "file" });
      if (!r || !r.ok) {
        showToast(r?.message || r?.error_code || "删除失败", 4200);
        return;
      }
      if (state.dirtyEditorPath === relPath) {
        state.dirtyEditorPath = "";
        state.dirtyEditorText = null;
      }
      state.activeFile = "";
      state.lastSavedText = "";
      state.pendingRemoteText = null;
      await loadVaultTree();
      renderDeliverableDocStage();
      showToast(`已删除文件：${r.name || nm}`, 2600);
    } : null,
  });
  split.appendChild(mainPane);

  container.appendChild(split);
  if (prevSidebarScroll > 0) {
    sidebar.scrollTop = prevSidebarScroll;
    requestAnimationFrame(() => { sidebar.scrollTop = prevSidebarScroll; });
  }
}

function renderYamlBar(meta, sha16, rootEl = document) {
  const bar = getActiveDocEl("studio-yaml-bar", rootEl);
  if (!bar) return;
  const preferred = ["id", "title", "object_type", "status", "gate", "scope", "short_title", "aliases", "tags", "review_by", "reviewed_at", "created_at", "updated_at"];
  const allKeys = [...preferred, ...Object.keys(meta || {}).filter((k) => !preferred.includes(k))];
  const chips = [];
  const timeKeys = new Set(["created_at", "updated_at", "reviewed_at", "signed_at", "frozen_at", "fetched_at", "last_activity_at", "unlocked_at", "archived_at"]);
  allKeys.forEach((k) => {
    const val = meta ? meta[k] : undefined;
    if (val === undefined || val === null || val === "" || (Array.isArray(val) && !val.length)) return;
    if (k === "tags" && Array.isArray(val)) {
      const tHtml = val.slice(0, 8).map((tg) => `<span class="obs-tag">#${escapeHtml(String(tg).replace(/^#/, ""))}</span>`).join("");
      chips.push(`<span class="yaml-chip"><span class="yaml-chip-k">tags</span>${tHtml}</span>`);
      return;
    }
    const rawDisp = Array.isArray(val) ? val.join(", ") : String(val);
    let disp = rawDisp;
    let tipAttr = "";
    if (timeKeys.has(k) && !Array.isArray(val) && typeof ctx.fmtBeijingTime === "function") {
      const bj = ctx.fmtBeijingTime(rawDisp, { withSeconds: true });
      if (bj) {
        disp = bj;
        if (bj !== rawDisp) tipAttr = ` title="北京时间 (UTC+8) · 原值：${escapeHtml(rawDisp)}"`;
      }
    }
    const cls = k === "review_by" ? "yaml-chip review-ok" : "yaml-chip";
    const lbl = k === "review_by" ? "👁 review_by" : k;
    chips.push(`<span class="${cls}"${tipAttr}><span class="yaml-chip-k">${escapeHtml(lbl)}</span><span class="yaml-chip-v">${escapeHtml(disp.slice(0, 80))}</span></span>`);
  });
  if (sha16) chips.push(`<span class="yaml-chip"><span class="yaml-chip-k">sha16</span><span class="yaml-chip-v">${escapeHtml(sha16)}</span></span>`);
  if (!chips.length) {
    bar.innerHTML = "";
    bar.classList.add("hidden");
    return;
  }
  const summaryMeta = [];
  if (meta?.status) summaryMeta.push(String(meta.status));
  if (meta?.review_by) summaryMeta.push(`👁 ${meta.review_by}`);
  bar.innerHTML = `
    <summary class="yaml-summary">
      <span class="yaml-summary-left"><span class="yaml-summary-chev">▸</span><span>属性（${chips.length} 项）</span></span>
      ${summaryMeta.length ? `<span class="muted-sm mono">${escapeHtml(summaryMeta.join(" · "))}</span>` : ""}
    </summary>
    <div class="yaml-chips-body">${chips.join("")}</div>
  `;
  bar.classList.remove("hidden");
}

function parseDelimitedRows(rawText, delim = ",", maxRows = 500, maxCols = 50) {
  const txt = String(rawText || "").replace(/^\uFEFF/, "");
  const rows = [];
  let row = [];
  let cell = "";
  let inQ = false;
  let totalRows = 0;
  let truncated = false;
  for (let i = 0; i < txt.length; i++) {
    const ch = txt[i];
    if (inQ) {
      if (ch === '"') {
        if (txt[i + 1] === '"') { cell += '"'; i++; }
        else inQ = false;
      } else {
        cell += ch;
      }
    } else if (ch === '"') {
      inQ = true;
    } else if (ch === delim) {
      if (row.length < maxCols) row.push(cell);
      else truncated = true;
      cell = "";
    } else if (ch === "\r" || ch === "\n") {
      if (ch === "\r" && txt[i + 1] === "\n") i++;
      if (row.length < maxCols) row.push(cell);
      totalRows += 1;
      if (rows.length < maxRows) rows.push(row);
      else truncated = true;
      row = [];
      cell = "";
    } else {
      cell += ch;
    }
  }
  if (cell.length > 0 || row.length > 0) {
    if (row.length < maxCols) row.push(cell);
    totalRows += 1;
    if (rows.length < maxRows) rows.push(row);
    else truncated = true;
  }
  return { rows, totalRows, truncated };
}

function renderSpreadsheetTable(rows, { showRowNum = true } = {}) {
  const wrap = document.createElement("div");
  wrap.className = "md-table-wrap office-table-wrap";
  if (!rows || !rows.length) {
    wrap.innerHTML = `<div class="muted-sm" style="padding:14px">（当前工作表为空）</div>`;
    return wrap;
  }
  const maxC = Math.max(...rows.map((r) => (Array.isArray(r) ? r.length : 0)), 1);
  const tbl = document.createElement("table");
  tbl.className = "office-sheet-table";
  const thead = document.createElement("thead");
  const hdrTr = document.createElement("tr");
  if (showRowNum) {
    const th0 = document.createElement("th");
    th0.className = "sheet-row-num";
    th0.textContent = "#";
    hdrTr.appendChild(th0);
  }
  const headRow = rows[0] || [];
  for (let c = 0; c < maxC; c++) {
    const th = document.createElement("th");
    th.textContent = headRow[c] !== undefined && headRow[c] !== "" ? String(headRow[c]) : `Col ${c + 1}`;
    hdrTr.appendChild(th);
  }
  thead.appendChild(hdrTr);
  tbl.appendChild(thead);

  const tbody = document.createElement("tbody");
  for (let r = 1; r < rows.length; r++) {
    const tr = document.createElement("tr");
    if (showRowNum) {
      const td0 = document.createElement("td");
      td0.className = "sheet-row-num";
      td0.textContent = String(r);
      tr.appendChild(td0);
    }
    const rArr = rows[r] || [];
    for (let c = 0; c < maxC; c++) {
      const td = document.createElement("td");
      td.textContent = rArr[c] !== undefined ? String(rArr[c]) : "";
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
  tbl.appendChild(tbody);
  wrap.appendChild(tbl);
  return wrap;
}

function renderJsonViewerInto(container, rawText, isJsonl = false) {
  container.innerHTML = "";
  let parsed = null;
  let parseErr = "";
  let rootSummary = "";
  let formattedForCopy = rawText;

  try {
    if (isJsonl) {
      const lines = String(rawText || "").split(/\r?\n/).filter((l) => l.trim());
      const items = [];
      let badLines = 0;
      for (const ln of lines.slice(0, 300)) {
        try { items.push(JSON.parse(ln)); }
        catch (_) { badLines++; items.push({ _raw_line: ln }); }
      }
      parsed = items;
      rootSummary = `JSONL · ${lines.length} 行${lines.length > 300 ? "（展示前 300 行）" : ""}${badLines ? ` · ${badLines} 行非 JSON` : ""}`;
      formattedForCopy = JSON.stringify(parsed, null, 2);
    } else {
      parsed = JSON.parse(rawText);
      if (Array.isArray(parsed)) rootSummary = `Array · ${parsed.length} 项`;
      else if (parsed && typeof parsed === "object") rootSummary = `Object · ${Object.keys(parsed).length} 键`;
      else rootSummary = `${typeof parsed}`;
      formattedForCopy = JSON.stringify(parsed, null, 2);
    }
  } catch (err) {
    parseErr = err?.message || String(err);
  }

  if (parseErr) {
    container.innerHTML = `<div class="json-err-banner">⚠️ JSON 解析失败：${escapeHtml(parseErr)}（以下展示原始文本）</div><pre><code>${escapeHtml(rawText)}</code></pre>`;
    return;
  }

  const bar = document.createElement("div");
  bar.className = "preview-subbar";
  bar.innerHTML = `
    <span class="badge badge-info mono">${escapeHtml(rootSummary)}</span>
    <div class="btn-group" style="gap:6px">
      <button type="button" class="btn btn-xs" data-json-act="expand">⊞ 全部展开</button>
      <button type="button" class="btn btn-xs" data-json-act="collapse">⊟ 全部折叠</button>
      <button type="button" class="btn btn-xs" data-json-act="copy">📋 复制格式化 JSON</button>
    </div>
  `;
  const treeHost = document.createElement("div");
  treeHost.className = "json-tree-root mono";

  let nodeBudget = 4000;
  const buildNode = (val, keyName, depth) => {
    nodeBudget -= 1;
    if (nodeBudget <= 0) {
      const lim = document.createElement("div");
      lim.className = "json-leaf muted-sm";
      lim.textContent = "…（节点数量过多已折叠，请切换「源码」查看完整内容）";
      return lim;
    }
    const keyHtml = keyName !== null ? `<span class="json-k">${escapeHtml(JSON.stringify(String(keyName)))}</span><span class="json-punc">: </span>` : "";

    if (val === null) {
      const d = document.createElement("div"); d.className = "json-leaf";
      d.innerHTML = `${keyHtml}<span class="json-null">null</span>`;
      return d;
    }
    if (typeof val === "boolean") {
      const d = document.createElement("div"); d.className = "json-leaf";
      d.innerHTML = `${keyHtml}<span class="json-bool">${val ? "true" : "false"}</span>`;
      return d;
    }
    if (typeof val === "number") {
      const d = document.createElement("div"); d.className = "json-leaf";
      d.innerHTML = `${keyHtml}<span class="json-num">${escapeHtml(String(val))}</span>`;
      return d;
    }
    if (typeof val === "string") {
      const d = document.createElement("div"); d.className = "json-leaf";
      const disp = val.length > 600 ? `${val.slice(0, 600)}… (${val.length} 字)` : val;
      d.innerHTML = `${keyHtml}<span class="json-str">${escapeHtml(JSON.stringify(disp))}</span>`;
      return d;
    }

    const isArr = Array.isArray(val);
    const entries = isArr ? val.map((v, i) => [i, v]) : Object.entries(val);
    if (!entries.length) {
      const d = document.createElement("div"); d.className = "json-leaf";
      d.innerHTML = `${keyHtml}<span class="json-punc">${isArr ? "[]" : "{}"}</span>`;
      return d;
    }

    const det = document.createElement("details");
    det.className = "json-branch";
    const autoOpen = depth < 2;
    if (autoOpen) det.open = true;
    const sum = document.createElement("summary");
    sum.className = "json-sum";
    const metaLbl = isArr ? `[${entries.length}]` : `{${entries.length}}`;
    sum.innerHTML = `${keyHtml}<span class="json-brace">${isArr ? "[" : "{"}</span><span class="json-meta">${metaLbl}</span><span class="json-brace">${isArr ? "]" : "}"}</span>`;
    det.appendChild(sum);

    const childrenBox = document.createElement("div");
    childrenBox.className = "json-children";
    let populated = false;
    const populateChildren = () => {
      if (populated) return;
      populated = true;
      entries.forEach(([k, v]) => {
        if (nodeBudget > 0) childrenBox.appendChild(buildNode(v, isArr ? `[${k}]` : k, depth + 1));
      });
    };
    if (autoOpen) {
      populateChildren();
    } else {
      det.addEventListener("toggle", () => {
        if (det.open) populateChildren();
      });
    }
    det.appendChild(childrenBox);
    return det;
  };

  treeHost.appendChild(buildNode(parsed, null, 0));

  bar.querySelector('[data-json-act="expand"]').onclick = () => {
    treeHost.querySelectorAll("details.json-branch").forEach((d) => { d.open = true; });
  };
  bar.querySelector('[data-json-act="collapse"]').onclick = () => {
    treeHost.querySelectorAll("details.json-branch").forEach((d, i) => { d.open = i === 0; });
  };
  bar.querySelector('[data-json-act="copy"]').onclick = async () => {
    const ok = await copyTextSafe(formattedForCopy);
    showToast(ok ? "已复制格式化 JSON" : "复制失败", 1600);
  };

  container.append(bar, treeHost);
}

function renderHtmlSandboxInto(container, relPath) {
  container.innerHTML = "";
  const previewUrl = `/api/volumes/preview-html?path=${encodeURIComponent(relPath)}`;
  const bar = document.createElement("div");
  bar.className = "preview-subbar";
  bar.innerHTML = `
    <span class="badge badge-write">🛡️ 沙箱交互预览（离线隔离 · 禁访主站凭据）</span>
    <div class="btn-group" style="gap:6px">
      <button type="button" class="btn btn-xs" data-html-act="reload">↻ 刷新预览</button>
      <a class="btn btn-xs" style="text-decoration:none" href="${previewUrl}" target="_blank" rel="noopener noreferrer">↗ 独立标签打开</a>
    </div>
  `;
  const frame = document.createElement("iframe");
  frame.className = "doc-html-frame";
  frame.setAttribute("sandbox", "allow-scripts allow-forms allow-modals");
  frame.setAttribute("referrerpolicy", "no-referrer");
  frame.title = relPath;
  frame.src = previewUrl;
  bar.querySelector('[data-html-act="reload"]').onclick = () => {
    frame.src = `${previewUrl}&_t=${Date.now()}`;
  };
  container.append(bar, frame);
}

function renderOfficePreviewInto(hostEl, data) {
  hostEl.innerHTML = "";
  if (!data || !data.ok) {
    hostEl.innerHTML = `<div class="card"><div class="card-meta" style="color:var(--danger-text);margin:0">预览解析失败：${escapeHtml(data?.message || data?.error_code || "未知错误")}</div></div>`;
    return;
  }

  if (data.kind === "docx") {
    const docCard = document.createElement("div");
    docCard.className = "office-doc-paper";
    const stats = data.stats || {};
    const statBar = document.createElement("div");
    statBar.className = "preview-subbar";
    statBar.innerHTML = `
      <span class="badge badge-info">📘 DOCX 离线结构化预览 · ${stats.paragraphs || 0} 段 · ${stats.tables || 0} 表 · ${stats.images || 0} 图</span>
      ${data.truncated ? `<span class="badge badge-sealed">内容较长，已截断展示前 800 块</span>` : ""}
    `;
    docCard.appendChild(statBar);
    const body = document.createElement("div");
    body.className = "office-doc-body";
    let ul = null;
    const flushUl = () => { if (ul) { body.appendChild(ul); ul = null; } };
    (data.blocks || []).forEach((blk) => {
      if (blk.type === "list_item") {
        if (!ul) ul = document.createElement("ul");
        const li = document.createElement("li");
        li.textContent = blk.text || "";
        ul.appendChild(li);
        return;
      }
      flushUl();
      if (blk.type === "heading") {
        const lvl = Math.min(6, Math.max(1, Number(blk.level) || 2));
        const h = document.createElement(`h${lvl}`);
        h.textContent = blk.text || "";
        body.appendChild(h);
      } else if (blk.type === "paragraph") {
        const p = document.createElement("p");
        p.textContent = blk.text || "";
        body.appendChild(p);
      } else if (blk.type === "table") {
        body.appendChild(renderSpreadsheetTable(blk.rows || [], { showRowNum: false }));
      } else if (blk.type === "image" && blk.src) {
        const fig = document.createElement("figure");
        fig.className = "obs-img-embed";
        const img = document.createElement("img");
        img.src = blk.src;
        img.alt = blk.alt || "embedded image";
        fig.appendChild(img);
        body.appendChild(fig);
      }
    });
    flushUl();
    if (!body.childNodes.length) {
      body.innerHTML = `<div class="muted-sm">（未提取到可显示的文档正文内容）</div>`;
    }
    docCard.appendChild(body);
    hostEl.appendChild(docCard);
    return;
  }

  if (data.kind === "pptx") {
    const deck = document.createElement("div");
    deck.className = "ppt-deck-wrap";
    const bar = document.createElement("div");
    bar.className = "preview-subbar";
    bar.innerHTML = `
      <span class="badge badge-info">📽️ PPTX 离线幻灯片预览 · 共 ${data.total_slides || (data.slides || []).length} 页</span>
      ${data.truncated ? `<span class="badge badge-sealed">已展示前 100 页</span>` : ""}
    `;
    deck.appendChild(bar);
    (data.slides || []).forEach((sl) => {
      const card = document.createElement("article");
      card.className = "ppt-slide-card";
      const hd = document.createElement("div");
      hd.className = "ppt-slide-head";
      hd.innerHTML = `<span class="badge badge-info mono">#${Number(sl.index || 0)}</span><h3 class="ppt-slide-title">${escapeHtml(sl.title || `第 ${Number(sl.index || 0)} 页`)}</h3>`;
      card.appendChild(hd);
      if (Array.isArray(sl.lines) && sl.lines.length) {
        const ul = document.createElement("ul");
        ul.className = "ppt-slide-list";
        sl.lines.forEach((ln) => {
          const li = document.createElement("li");
          li.textContent = ln;
          ul.appendChild(li);
        });
        card.appendChild(ul);
      }
      if (Array.isArray(sl.tables) && sl.tables.length) {
        sl.tables.forEach((tRows) => card.appendChild(renderSpreadsheetTable(tRows, { showRowNum: false })));
      }
      if (Array.isArray(sl.images) && sl.images.length) {
        const ig = document.createElement("div");
        ig.className = "ppt-slide-imgs";
        sl.images.forEach((im) => {
          const img = document.createElement("img");
          img.src = im.src;
          img.alt = im.alt || "";
          ig.appendChild(img);
        });
        card.appendChild(ig);
      }
      if (sl.notes) {
        const det = document.createElement("details");
        det.className = "think-box";
        det.style.marginTop = "10px";
        det.innerHTML = `<summary class="think-sum">📝 演讲者备注</summary><pre class="think-body">${escapeHtml(sl.notes)}</pre>`;
        card.appendChild(det);
      }
      deck.appendChild(card);
    });
    hostEl.appendChild(deck);
    return;
  }

  if (data.kind === "xlsx" || data.kind === "csv") {
    const sheets = data.sheets || [];
    const wrap = document.createElement("div");
    wrap.className = "xlsx-preview-wrap";
    let activeIdx = 0;

    const tabsBar = document.createElement("div");
    tabsBar.className = "preview-subbar xlsx-sheet-tabs";
    const tableHost = document.createElement("div");
    tableHost.className = "xlsx-table-host";

    const renderSheet = (idx) => {
      activeIdx = idx;
      tabsBar.querySelectorAll("[data-sheet-idx]").forEach((b) => b.classList.toggle("active", Number(b.dataset.sheetIdx) === idx));
      tableHost.innerHTML = "";
      const sh = sheets[idx];
      if (!sh) return;
      const meta = document.createElement("div");
      meta.className = "muted-sm";
      meta.style.marginBottom = "8px";
      meta.textContent = `工作表「${sh.name}」 · 共 ${sh.total_rows || (sh.rows || []).length} 行${sh.truncated ? "（已截断展示前 300 行 / 40 列）" : ""}`;
      tableHost.append(meta, renderSpreadsheetTable(sh.rows || [], { showRowNum: true }));
    };

    sheets.forEach((sh, i) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "seg-btn" + (i === 0 ? " active" : "");
      btn.dataset.sheetIdx = String(i);
      btn.textContent = sh.name || `Sheet${i + 1}`;
      btn.onclick = () => renderSheet(i);
      tabsBar.appendChild(btn);
    });
    wrap.append(tabsBar, tableHost);
    hostEl.appendChild(wrap);
    if (sheets.length) renderSheet(0);
  }
}

function applyStudioView(rootEl = document, { skipScrollRestore = false } = {}) {
  const editor = getActiveDocEl("studio-editor", rootEl);
  const reader = getActiveDocEl("studio-reader", rootEl);
  const seg = getActiveDocEl("studio-view-seg", rootEl);
  if (!editor || !reader) return;
  const bodyWrap = editor.parentElement;
  const raw = editor.value || state.lastSavedText || "";
  const { meta, body } = splitFrontmatter(raw);
  renderYamlBar(meta, state.activeFileSha16, rootEl);

  if (!state.activeFile) {
    reader.classList.add("hidden");
    editor.classList.remove("hidden");
    if (seg) seg.classList.add("hidden");
    return;
  }
  const canEdit = !!(state.activeFileWritable || state.activeFileUnlocked);
  if (state.studioViewMode === "split" && !canEdit) {
    state.studioViewMode = "read";
  }
  const fpLower = String(state.activeFile || "").toLowerCase();
  const isMdFile = fpLower.endsWith(".md");
  const isHtmlFile = fpLower.endsWith(".html") || fpLower.endsWith(".htm");
  const isJsonFile = fpLower.endsWith(".json");
  const isJsonlFile = fpLower.endsWith(".jsonl");
  const isCsvFile = fpLower.endsWith(".csv") || fpLower.endsWith(".tsv");

  const renderReaderContent = () => {
    reader.classList.toggle("doc-reader-fullframe", isHtmlFile);
    if (isMdFile) {
      reader.innerHTML = renderMarkdownSafe(body);
      hydrateMarkdownEl(reader);
    } else if (isHtmlFile) {
      renderHtmlSandboxInto(reader, state.activeFile);
    } else if (isJsonFile || isJsonlFile) {
      renderJsonViewerInto(reader, raw, isJsonlFile);
    } else if (isCsvFile) {
      reader.innerHTML = "";
      const delim = fpLower.endsWith(".tsv") ? "\t" : ",";
      const { rows, totalRows, truncated } = parseDelimitedRows(raw, delim);
      const bar = document.createElement("div");
      bar.className = "preview-subbar";
      bar.innerHTML = `<span class="badge badge-info">📊 ${fpLower.endsWith(".tsv") ? "TSV" : "CSV"} 表格预览 · 共 ${totalRows} 行${truncated ? "（展示前 500 行 / 50 列）" : ""}</span>`;
      reader.append(bar, renderSpreadsheetTable(rows, { showRowNum: true }));
    } else {
      reader.innerHTML = `<pre><code>${escapeHtml(raw)}</code></pre>`;
    }
  };

  if (state.studioViewMode === "read") {
    bodyWrap.classList.remove("split-preview");
    editor.classList.add("hidden");
    reader.classList.remove("hidden");
    renderReaderContent();
    if (!skipScrollRestore) restoreDocScrollPos(reader, state.activeFile, "read");
  } else if (state.studioViewMode === "split") {
    bodyWrap.classList.add("split-preview");
    editor.classList.remove("hidden");
    reader.classList.remove("hidden");
    renderReaderContent();
    if (!skipScrollRestore) {
      restoreDocScrollPos(reader, state.activeFile, "read");
      restoreDocScrollPos(editor, state.activeFile, "edit");
    }
  } else {
    bodyWrap.classList.remove("split-preview");
    reader.classList.remove("doc-reader-fullframe");
    reader.classList.add("hidden");
    editor.classList.remove("hidden");
    if (!skipScrollRestore) restoreDocScrollPos(editor, state.activeFile, "edit");
  }
  if (seg) {
    seg.classList.remove("hidden");
    seg.querySelectorAll("[data-svm]").forEach((x) => x.classList.toggle("active", x.dataset.svm === state.studioViewMode));
  }
}

let _sideQuestFileReqSeq = 0;

async function openFileInTaskSideQuest(relPath, { silent = false, preserveViewMode = false, fromHistory = false } = {}) {
  saveActiveDocScrollPos();
  const extLow = "." + (String(relPath || "").split(".").pop() || "").toLowerCase();
  if (isPreviewableImageExt(extLow) || isPreviewablePdfExt(extLow) || isPreviewableOfficeExt(extLow)) {
    switchNav("deliverables");
    const knownNode = findVolumeNode(state.volRoots, relPath);
    await openVolumeBrowserFile(knownNode || { rel_path: relPath, name: relPath.split("/").pop(), ext: extLow }, { fromHistory });
    return;
  }
  if (state.dirtyEditorPath && state.dirtyEditorPath === state.activeFile && state.activeFile !== relPath && state.dirtyEditorText !== null && state.dirtyEditorText !== state.lastSavedText) {
    const discard = await uiConfirm({
      title: "存在未保存的文档修改",
      description: `当前文档「${state.activeFile.split("/").pop()}」有未保存的编辑内容，切换文件将丢弃这些改动，是否继续？`,
      confirmText: "放弃修改并切换",
      danger: true,
    });
    if (!discard) return;
  }
  const reqSeq = ++_sideQuestFileReqSeq;
  const d = await apiGet(`/api/cards/read?path=${encodeURIComponent(relPath)}`);
  if (reqSeq !== _sideQuestFileReqSeq) return;
  if (!d.ok) { if (!silent) showToast(d.message || "无法读取文件"); return; }
  if (!fromHistory) recordDocNavHistory(d.rel_path);
  state.activeFile = d.rel_path;
  state.activeFileWritable = !!d.writable;
  state.activeFileSealed = !!d.sealed;
  state.activeFileUnlocked = !!d.unlocked;
  state.activeFileCardId = d.card_id || "";
  state.activeFileSha16 = d.sha16 || "";
  state.activeFileReviewBy = d.review_by || "";
  state.lastSavedText = d.content || "";
  state.dirtyEditorPath = "";
  state.dirtyEditorText = null;
  state.pendingRemoteText = null;
  if (!preserveViewMode) {
    state.studioViewMode = "read";
  }
  state.linkActiveFile = state.settings.auto_link_active_file !== false;
  state.selectionText = "";
  if (state.activeNav === "deliverables") {
    renderVolumeBrowserMain();
    renderChrome();
  } else if (state.activeNav === "domains" && state.domSubView === "deliverable") {
    renderDeliverableDocStage($("domains-stage-scroll"));
    renderChrome();
  } else if (state.activeNav === "domains" && state.domSubView === "task") {
    renderTaskSideQuest($("domains-stage-scroll"));
  }
  renderCopilotContext();
}

async function handleWikilinkClick(cardId, heading = "", readerEl = null) {
  const cid = String(cardId || "").trim();
  const hd = String(heading || "").trim();
  if (!cid && hd) {
    const scrolled = scrollToMarkdownHeading(readerEl || getActiveDocEl("studio-reader"), hd);
    if (!scrolled) showToast(`未在当前文档找到锚点：${hd}`);
    return;
  }
  if (/^\d{4}-\d{2}-\d{2}$/.test(cid) && typeof ctx.openJournalTarget === "function") {
    showToast(`打开工作日志：${cid}`);
    await ctx.openJournalTarget(cid, { kind: "journal" });
    return;
  }
  const parsed = state.activeFile ? parseDomainScopeFromRelPath(state.activeFile) : { domId: "" };
  const dom = parsed.domId || state.activeTaskDomain || state.selectedDomainId || "GewuResearch";
  const r = await apiGet(`/api/cards/resolve?id=${encodeURIComponent(cid)}&domain=${encodeURIComponent(dom)}&from=${encodeURIComponent(state.activeFile || "")}`);
  if (r.ok && r.rel_path) {
    saveActiveDocScrollPos();
    showToast(`双链跳转：${cid}${hd ? ` › ${hd}` : ""}`);
    if ((r.rel_path.startsWith("工作日志/journals/") || r.rel_path.startsWith("工作日志/pages/")) && typeof ctx.openJournalTarget === "function") {
      await ctx.openJournalTarget(r.rel_path);
      return;
    }
    if (hd) state._skipNextScrollRestorePath = r.rel_path;
    if (state.activeNav === "deliverables") {
      await openVolumeBrowserFile({ rel_path: r.rel_path, name: r.rel_path.split("/").pop(), ext: "." + (r.rel_path.split(".").pop() || "") });
    } else {
      await openDeliverableView(dom, state.activeTaskScope || "default", state.activeTaskTitle || cid, r.rel_path, { skipDiscard: true });
    }
    if (hd) setTimeout(() => {
      const targetRd = getActiveDocEl("studio-reader");
      scrollToMarkdownHeading(targetRd, hd);
      if (targetRd) saveDocScrollPos(r.rel_path, targetRd, "read", { immediate: true });
    }, 90);
  } else if (state.activeNav === "journal" && typeof ctx.openJournalTarget === "function") {
    await ctx.openJournalTarget(cid);
  } else {
    showToast(r.message || `未找到双链卡片 ${cid}`);
  }
}

async function saveWorkbenchDraft() {
  const ed = getActiveDocEl("studio-editor");
  const targetPath = state.activeFile;
  if (!targetPath || !ed) return;
  const btn = getActiveDocEl("btn-save-draft");
  if (btn && btn.disabled) return;
  if (btn) { btn.disabled = true; btn.textContent = "保存中…"; }
  const content = ed.value;
  const d = await apiPost("/api/workbench/save", { path: targetPath, content });
  if (btn) { btn.disabled = false; btn.textContent = "保存"; }
  if (d.ok) {
    if (state.activeFile === targetPath) {
      state.lastSavedText = content;
      state.dirtyEditorPath = "";
      state.dirtyEditorText = null;
    }
    markActiveTaskTouched();
    showToast(`已保存草稿：${targetPath.split("/").pop()}`);
  } else {
    showToast(`保存失败：${d.message || d.error_code}`);
  }
}

async function unlockActiveCard() {
  const targetPath = state.activeFile;
  if (!targetPath) return;
  const btn = getActiveDocEl("btn-unlock-card");
  if (btn) { btn.disabled = true; btn.textContent = "解锁中…"; }
  const { domId } = parseDomainScopeFromRelPath(targetPath);
  const dom = domId || targetPath.split("/")[0].replace(/-data$/, "");
  const d = await apiPost("/api/volumes/unlock-card", {
    domain: dom,
    path: targetPath,
    card_id: state.activeFileCardId || "",
  });
  if (d.ok) {
    if (state.activeFile !== targetPath) return;
    state.studioViewMode = /\.md$/i.test(targetPath) ? "split" : "edit";
    showToast(`🔓 已解锁 ${d.card_id || targetPath.split("/").pop()}（已切换至可编辑视图，改完点「保存并重锁」）`, 3600);
    await openFileInTaskSideQuest(targetPath, { silent: true, preserveViewMode: true });
    loadVaultTree();
  } else {
    if (btn) { btn.disabled = false; btn.textContent = "🔓 解锁"; }
    showToast(d.message || d.error_code || "解锁失败", 4000);
  }
}

async function signoffActiveDeliverable(isAlreadySigned = false, gateHint = "") {
  const targetPath = state.activeFile;
  if (!targetPath) return;
  const btn = getActiveDocEl("btn-signoff-deliv");
  if (btn) {
    btn.disabled = true;
    btn.textContent = isAlreadySigned ? "撤销中…" : "签批中…";
  }
  const parsed = parseDomainScopeFromRelPath(targetPath);
  const domId = parsed.domId || state.activeTaskDomain || state.selectedDomainId || targetPath.split("/")[0].replace(/-data$/, "");
  const sc = parsed.scope || state.activeTaskScope || "default";
  const r = await apiPost("/api/deliverables/signoff", {
    domain_id: domId,
    scope: sc,
    rel_path: targetPath,
    gate_id: gateHint || "",
    reviewer: state.settings.user_codename || "",
    revoke: !!isAlreadySigned,
  });
  if (!r.ok) {
    if (btn) {
      btn.disabled = false;
      btn.textContent = isAlreadySigned ? "✓ 审批通过" : "✍️ 签批审阅";
    }
    showToast(r.message || r.error_code || "签批审阅失败", 4000);
    return;
  }
  state.ephemeralTask = null;
  if (state.activeFile === targetPath) state.activeFileReviewBy = r.review_by || "";
  if (r.signed) {
    if (r.gate_passed) {
      showToast(`✓ 审批通过（review_by: ${r.review_by}）；门禁 ${r.gate_code} 下全部交付物（${r.gate_signed_count}/${r.gate_total_count}）均已通过！`, 5000);
    } else {
      showToast(`✓ 审批通过（review_by: ${r.review_by} · ${r.gate_code} 进度 ${r.gate_signed_count}/${r.gate_total_count}）`, 3800);
    }
  } else {
    showToast(`已撤销审阅标记（${r.gate_code}）`, 3000);
  }
  if (state.activeFile === targetPath) {
    await openFileInTaskSideQuest(targetPath, { silent: true, preserveViewMode: true });
  }
  Promise.allSettled([
    loadVaultTree(),
    loadVolumeBrowser({ silent: true }),
    loadDomainsOverview(domId),
    domId ? loadDomainDetail(domId) : Promise.resolve(),
    loadPending(),
  ]);
}

async function sealActiveCard() {
  const ed = getActiveDocEl("studio-editor");
  const targetPath = state.activeFile;
  if (!targetPath || !ed) return;
  const btn = getActiveDocEl("btn-seal-card");
  if (btn) { btn.disabled = true; btn.textContent = "重锁中…"; }
  const { domId } = parseDomainScopeFromRelPath(targetPath);
  const dom = domId || targetPath.split("/")[0].replace(/-data$/, "");
  const content = ed.value;
  const d = await apiPost("/api/volumes/seal-card", { domain: dom, path: targetPath, content, note: "WebOS human edit" });
  if (d.ok) {
    if (state.activeFile === targetPath) {
      state.lastSavedText = content;
      state.dirtyEditorPath = "";
      state.dirtyEditorText = null;
      state.studioViewMode = "read";
      await openFileInTaskSideQuest(targetPath, { silent: true });
    }
    showToast("🔒 已保存修订并重新封存 0444", 3200);
    loadVolumeBrowser({ silent: true });
    loadVaultTree();
  } else {
    if (btn) { btn.disabled = false; btn.textContent = "🔒 保存并重锁"; }
    showToast(d.message || d.error_code || "重锁失败", 4000);
  }
}

function captureStudioSelection() {
  const ed = getActiveDocEl("studio-editor");
  if (ed && document.activeElement === ed) {
    const s = ed.value.slice(ed.selectionStart || 0, ed.selectionEnd || 0).trim();
    if (s.length >= 2) { state.selectionText = s.slice(0, 2500); renderCopilotContext(); return; }
  }
  const sel = window.getSelection ? String(window.getSelection() || "").trim() : "";
  if (sel.length >= 2) {
    const anchor = window.getSelection()?.anchorNode;
    const reader = getActiveDocEl("studio-reader");
    if (reader && anchor && reader.contains(anchor)) {
      state.selectionText = sel.slice(0, 2500);
      renderCopilotContext();
    }
  }
}

// ================= Import Domain Form Helper =================

function buildImportDomainForm(box, onClose) {
  box.innerHTML = `<div class="card-title"><span>📥 导入别人分享的工作舱 (.zip)</span><span class="badge badge-sealed">自动零内核安检</span></div>
    <div class="form-grid">
      <label class="form-field">选择 .zip 工作舱包<input id="imp-dom-file" type="file" accept=".zip" /></label>
      <label class="form-field">可选：改新中文名<input id="imp-dom-title" type="text" placeholder="留空沿用原名" /></label>
      <label class="form-field">可选：改新英文标识<input id="imp-dom-id" type="text" placeholder="重名时填写" /></label>
      <label class="form-field">可选：改新命令名<input id="imp-dom-alias" type="text" placeholder="重名时填写" /></label>
    </div>
    <div class="btn-group" style="margin-top:10px">
      <button id="btn-do-imp" class="btn btn-sm btn-primary">安全体检并导入</button>
      <button id="btn-close-imp" class="btn btn-sm">取消</button>
    </div>`;
  box.querySelector("#btn-close-imp").onclick = onClose;
  box.querySelector("#btn-do-imp").onclick = async () => {
    const f = box.querySelector("#imp-dom-file").files[0];
    if (!f) { showToast("请先选择导出的 .zip 文件"); return; }
    const buf = await f.arrayBuffer();
    const bytes = new Uint8Array(buf);
    const chunks = [];
    for (let i = 0; i < bytes.length; i += 0x8000) {
      chunks.push(String.fromCharCode(...bytes.subarray(i, i + 0x8000)));
    }
    const r = await apiPost("/api/domains/import", {
      zip_base64: btoa(chunks.join("")),
      override_domain_id: box.querySelector("#imp-dom-id").value.trim(),
      override_alias: box.querySelector("#imp-dom-alias").value.trim().toLowerCase(),
      override_title: box.querySelector("#imp-dom-title").value.trim(),
    });
    if (r.ok) {
      showToast(`已安全导入工作舱「${r.title || r.domain_id}」！`, 4000);
      onClose();
      await loadDesktopState();
      await loadDomainsOverview(r.domain_id);
      await openDomainDetail(r.domain_id);
    } else {
      showToast(`导入拦截：${r.message || r.error_code}`, 5000);
    }
  };
}


  const _api = { applyStudioView, bindDocScrollMemory, buildImportDomainForm, buildStartHeroCard, captureStudioSelection, clearDagCustomLayout, collectFilesForActiveTask, filterFilesForGate, getDagLayoutStorageKey, handleWikilinkClick, loadDagCustomLayout, loadDomainDetail, mountDocShell, navigateDocHistory, openFileInTaskSideQuest, parseDelimitedRows, promptCreateTaskDraft, recordDocNavHistory, renderDeliverableDocStage, renderDomainPanoramicDetail, renderDomainShareTab, renderFullCanvasCreateDomain, renderHtmlSandboxInto, renderJsonViewerInto, renderOfficePreviewInto, renderOneToOnePlaybook, renderPanoramicGateCanvas, renderSpreadsheetTable, renderTaskSideQuest, renderYamlBar, restoreDocScrollPos, saveActiveDocScrollPos, saveDagCustomLayout, saveDocScrollPos, saveWorkbenchDraft, sealActiveCard, signoffActiveDeliverable, unlockActiveCard };
  Object.assign(ctx, _api);
  ctx["_ready_domain_views"] = true;
  return _api;
}
