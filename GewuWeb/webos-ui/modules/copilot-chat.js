// GewuWeb ES Module: copilot-chat.js (eager · zero-build native ESM)
export function mount(ctx) {
  const { $, CSRF, ENGINE_SHORT_NAMES, copyTextSafe, state } = ctx;
  const apiGet = (...a) => ctx.apiGet(...a);
  const apiPost = (...a) => ctx.apiPost(...a);
  const applyStudioView = (...a) => ctx.applyStudioView(...a);
  const applyTaskRenameFromResp = (...a) => ctx.applyTaskRenameFromResp(...a);
  const autoGrowChatInput = (...a) => ctx.autoGrowChatInput(...a);
  const closeCompactActionMenu = (...a) => ctx.closeCompactActionMenu(...a);
  const domainIcon = (...a) => ctx.domainIcon(...a);
  const escapeHtml = (...a) => ctx.escapeHtml(...a);
  const getActiveDocEl = (...a) => ctx.getActiveDocEl(...a);
  const hydrateMarkdownEl = (...a) => ctx.hydrateMarkdownEl(...a);
  const isLiveHarnessEngine = (...a) => ctx.isLiveHarnessEngine(...a);
  const isStreamNearBottom = (...a) => ctx.isStreamNearBottom(...a);
  const jumpToCopilotTurn = (...a) => ctx.jumpToCopilotTurn(...a);
  const loadDesktopState = (...a) => ctx.loadDesktopState(...a);
  const loadDomainDetail = (...a) => ctx.loadDomainDetail(...a);
  const loadDomainsOverview = (...a) => ctx.loadDomainsOverview(...a);
  const loadTasksCenter = (...a) => ctx.loadTasksCenter(...a);
  const loadVaultTree = (...a) => ctx.loadVaultTree(...a);
  const openDeliverableView = (...a) => ctx.openDeliverableView(...a);
  const openDomainDetail = (...a) => ctx.openDomainDetail(...a);
  const openPendingModal = (...a) => ctx.openPendingModal(...a);
  const renderChrome = (...a) => ctx.renderChrome(...a);
  const renderCopilotContext = (...a) => ctx.renderCopilotContext(...a);
  const renderDomainsSpace = (...a) => ctx.renderDomainsSpace(...a);
  const renderMarkdownSafe = (...a) => ctx.renderMarkdownSafe(...a);
  const restoreChatDraft = (...a) => ctx.restoreChatDraft(...a);
  const saveChatDraft = (...a) => ctx.saveChatDraft(...a);
  const showGitSnapshotsInChat = (...a) => ctx.showGitSnapshotsInChat(...a);
  const showToast = (...a) => ctx.showToast(...a);
  const translateQuestionPolicy = (...a) => ctx.translateQuestionPolicy(...a);
  const translateSignoff = (...a) => ctx.translateSignoff(...a);
  const uiConfirm = (...a) => ctx.uiConfirm(...a);

// ================= Agent Streaming Chat + Plain-Language Patch Cards =================

function buildActiveDomainContext() {
  if (!state.linkDomainContext) return null;
  if (state.domSubView === "create_draft" && state.createDraftPreview?.domain) {
    const pr = state.createDraftPreview;
    return {
      is_draft: true,
      domain_id: pr.domain.domain_id,
      cli_alias: pr.domain.cli_alias,
      title: pr.domain.title,
      editable: true,
      selected_gate: state.createDraftSelectedGateId || "",
      objects: pr.objects || {},
      gates: pr.gates || [],
      rubrics: pr.rubrics || {},
    };
  }
  if (state.domSubView === "detail" && state.domDetail?.domain) {
    const d = state.domDetail.domain;
    return {
      is_draft: false,
      domain_id: d.domain_id,
      cli_alias: d.cli_alias,
      title: d.title,
      editable: !!d.editable,
      selected_gate: state.selectedGateId || "",
      objects: state.domDetail.objects || {},
      gates: state.domDetail.gates || [],
      rubrics: state.domDetail.rubrics || {},
    };
  }
  return null;
}

function clearEmptyChatHint() {
  const emp = $("chat-stream")?.querySelector(".copilot-empty");
  if (emp) emp.remove();
}

function renderEmptyChatHint() {
  const stream = $("chat-stream");
  if (!stream || stream.children.length > 0) return;
  const markHtml = ctx.viIconHtml ? ctx.viIconHtml("mark", 44, "copilot-vi-emblem") : "";
  stream.innerHTML = `
    <div class="copilot-empty">
      <div class="copilot-emblem-vi" aria-hidden="true">${markHtml}</div>
      <div class="copilot-empty-title">随时开口，围绕当前视角协同推进</div>
      <div class="muted-sm">输入 <code>/</code> 调出技能与指令，输入 <code>@</code> 引用任务文件</div>
    </div>
  `;
}

function extractDomainPatches(mdText) {
  const patches = [];
  const re = /```gewu-domain-patch\s*\n([\s\S]*?)```/gi;
  let m;
  while ((m = re.exec(String(mdText || ""))) !== null) {
    try {
      const obj = JSON.parse(m[1].trim());
      if (obj && typeof obj === "object" && obj.action) patches.push(obj);
    } catch (_) {}
  }
  return patches;
}

function buildHumanDiffRows(patch) {
  const act = String(patch.action || "").toLowerCase();
  const rows = [];
  const srcDetail = (state.domSubView === "create_draft" ? state.createDraftPreview : state.domDetail);
  const oldGates = srcDetail?.gates || [];
  const oldById = Object.fromEntries(oldGates.map((g) => [g.id, g]));
  const objsMap = { ...(srcDetail?.objects || {}), ...(patch.objects || {}) };
  const oldOrder = oldGates.map((g) => g.id);

  if (act === "create_domain") {
    rows.push({ kind: "add", text: `🟢 工作舱方案「${patch.title || patch.domain_id}」（${patch.domain_id || "Draft"}）` });
    (patch.gates || []).forEach((g, idx) => {
      const sg = translateSignoff(g).short;
      const lbs = (g.loopbacks || []).length ? ` · ↩ 含回跳环` : "";
      rows.push({ kind: "add", text: `🟢 第 ${idx + 1} 关「${g.name || g.id}」· ${sg}${lbs}` });
    });
    return { title: state.domSubView === "create_draft" ? "新建舱草稿门禁方案预览" : "新建工作舱提案", rows };
  }
  if (act === "clone_and_update") {
    rows.push({ kind: "info", text: `🧬 保持原版「${patch.source_domain}」不动，派生专属副本「${patch.title || patch.new_domain_id}」：` });
  }
  const incoming = Array.isArray(patch.gates) ? patch.gates : (patch.gate ? [patch.gate] : []);
  incoming.forEach((ng, idx) => {
    const og = oldById[ng.id];
    const lbl = `第 ${(oldOrder.indexOf(ng.id) >= 0 ? oldOrder.indexOf(ng.id) : idx) + 1} 关「${ng.name || og?.name || ng.id}」`;
    if (!og) {
      rows.push({ kind: "add", text: `🟢 新增 ${lbl} · ${translateSignoff(ng).short}` });
      return;
    }
    let gateChanged = false;
    if (ng.question_policy !== undefined && String(ng.question_policy) !== String(og.question_policy || "H")) {
      rows.push({ kind: "mod", text: `🟡 ${lbl}疑问规则：由「${translateQuestionPolicy(og.question_policy, oldOrder).short}」改为「${translateQuestionPolicy(ng.question_policy, oldOrder).short}」` });
      gateChanged = true;
    }
    if (ng.human_signoff_required !== undefined && !!ng.human_signoff_required !== !!og.human_signoff_required) {
      rows.push({ kind: "mod", text: `🟡 ${lbl}拍板方式：改为「${translateSignoff({ ...og, ...ng }).short}」` });
      gateChanged = true;
    }
    if (ng.freeze_on_signoff !== undefined && !!ng.freeze_on_signoff !== !!og.freeze_on_signoff) {
      rows.push({ kind: "mod", text: `🟡 ${lbl}签批冻结：${ng.freeze_on_signoff ? "开启冻结" : "取消冻结"}` });
      gateChanged = true;
    }
    if (ng.loopbacks !== undefined || ng.required_objects !== undefined || ng.rubric !== undefined) {
      rows.push({ kind: "mod", text: `🟡 ${lbl}更新了回跳/交付物/评审细则配置` });
      gateChanged = true;
    }
    if (!gateChanged) {
      rows.push({ kind: "mod", text: `🟡 更新 ${lbl} 规则配置` });
    }
  });
  if (!rows.length) rows.push({ kind: "info", text: `更新工作舱「${patch.domain_id || patch.new_domain_id || ""}」流程规则` });
  return { title: "流程改动白话确认", rows };
}

function attachDomainPatchCards(containerEl, mdText) {
  const patches = extractDomainPatches(mdText);
  if (!patches.length) return;
  containerEl.querySelectorAll(".obs-code-block").forEach((blk) => {
    const langEl = blk.querySelector(".obs-code-lang");
    if (langEl && /gewu-domain-patch/i.test(langEl.textContent || "")) {
      const det = document.createElement("details");
      det.className = "think-box";
      const sm = document.createElement("summary");
      sm.className = "think-sum";
      sm.textContent = "查看底层结构化提案 JSON（可选）";
      blk.replaceWith(det);
      det.append(sm, blk);
    }
  });

  patches.forEach((patch) => {
    const diff = buildHumanDiffRows(patch);
    const card = document.createElement("div");
    card.className = "patch-card";
    const rowsHtml = diff.rows.map((r) => `<div class="patch-diff-row ${r.kind}">${escapeHtml(r.text)}</div>`).join("");
    card.innerHTML = `<div class="patch-card-title"><span>✨ ${escapeHtml(diff.title)}</span><span class="badge badge-info">白话对照</span></div><div class="patch-diff-list">${rowsHtml}</div>`;
    const btnRow = document.createElement("div");
    btnRow.className = "btn-group";

    // Two-stage Draft Preview button when creating a domain!
    if (state.domSubView === "create_draft" || String(patch.action || "").toLowerCase() === "create_domain") {
      const bPrev = document.createElement("button");
      bPrev.className = "btn btn-sm btn-primary";
      bPrev.textContent = "✨ 更新到全画布草稿预览";
      bPrev.onclick = async () => {
        const base = state.createDraftPreview || {};
        const merged = {
          domain_id: patch.domain_id || base.domain?.domain_id || state.createDraftSpec.domain_id || "GewuCustomFlow",
          cli_alias: patch.cli_alias || base.domain?.cli_alias || state.createDraftSpec.cli_alias || "customflow",
          title: patch.title || base.domain?.title || state.createDraftSpec.title || "新建工作舱",
          story_summary: patch.story_summary || base.domain?.story_summary || "",
          template: patch.template || base.domain?.template || state.createDraftSpec.template || "parallel_branches",
          objects: patch.objects || base.objects,
          gates: patch.gates || base.gates,
          rubrics: { ...(base.rubrics || {}), ...(patch.rubrics || {}) },
        };
        const r = await apiPost("/api/domains/draft-preview", merged);
        if (r.ok) {
          state.activeNav = "domains";
          state.domSubView = "create_draft";
          state.createDraftStage = 2;
          state.createDraftPreview = r;
          renderChrome();
          renderDomainsSpace();
          renderCopilotContext();
          showToast("已刷新全画布门禁示意草稿（仍未写盘），确认满意再点上方落盘按钮！", 3600);
        } else {
          showToast(r.message || r.error_code, 4500);
        }
      };
      btnRow.appendChild(bPrev);
    }

    const bApply = document.createElement("button");
    const origApplyLabel = state.domSubView === "create_draft" ? "✅ 直接确认落盘建舱" : "✅ 确认应用";
    bApply.className = state.domSubView === "create_draft" ? "btn btn-sm" : "btn btn-sm btn-primary";
    bApply.textContent = origApplyLabel;
    bApply.onclick = async () => {
      bApply.disabled = true;
      bApply.textContent = "应用中…";
      const r = await apiPost("/api/domains/apply-patch", { patch });
      if (r.ok) {
        showToast(`已生效：「${r.title || r.domain_id}」已同步刷新！`, 3500);
        bApply.textContent = "✓ 已生效";
        await loadDesktopState();
        await loadDomainsOverview(r.domain_id);
        await openDomainDetail(r.domain_id);
      } else {
        bApply.disabled = false;
        bApply.textContent = origApplyLabel;
        showToast(`应用失败：${r.message || r.error_code}`, 5000);
      }
    };
    btnRow.appendChild(bApply);
    card.appendChild(btnRow);
    containerEl.appendChild(card);
  });
}

async function ensureChatSession({ forceNew = false } = {}) {
  const dom = state.sessionDomain || state.activeTaskDomain || state.selectedDomainId || "GewuResearch";
  const sc = state.sessionScope || state.activeTaskScope || "default";
  if (!forceNew && state.sessionId && state.sessionDomain === dom && state.sessionScope === sc) {
    return state.sessionId;
  }
  const r = await apiPost("/api/harness/sessions", {
    engine: state.engine,
    domain: dom,
    scope: sc,
    project: state.activeTaskTopic || (sc !== "default" ? sc : ""),
    force_new: !!forceNew,
  });
  if (r.ok && r.session) {
    state.sessionId = r.session.session_id;
    state.sessionDomain = r.session.domain || dom;
    state.sessionScope = r.session.scope || r.effective_scope || sc;
  }
  await refreshSessionListBar(state.sessionDomain || dom, state.sessionScope || sc);
  return state.sessionId;
}

function updateLiveConnectionPill() {
  const pill = $("chat-live-pill");
  if (!pill) return;
  const subCnt = (state.runningSubagents || []).filter((s) => s.status === "running").length;
  const engName = ENGINE_SHORT_NAMES[state.engine] || state.engine || "在线";
  const engInfo = (state.enginesList || []).find((e) => e.id === state.engine);
  pill.classList.remove("online", "reconnecting", "subagent-active");
  if (!state.sseConnected) {
    pill.classList.add("reconnecting");
    pill.textContent = "🔄 重连中…";
    pill.title = "事件流自动重连中（点击立即同步最新消息）";
  } else if (subCnt > 0) {
    pill.classList.add("subagent-active");
    pill.textContent = `🤖 ${subCnt} 子代理运行中`;
    pill.title = `后台有 ${subCnt} 个子代理正在并行工作（点击查看/同步最新回调）`;
  } else if (state.engine === "opencode" && !state.opencodeOnline) {
    pill.classList.add("reconnecting");
    pill.textContent = "● 待连 OpenCode";
    pill.title = "OpenCode 引擎暂未就绪，点击刷新状态";
  } else if (isLiveHarnessEngine(state.engine) && engInfo && !engInfo.online) {
    pill.classList.add("reconnecting");
    pill.textContent = `● ${engName} 待配`;
    pill.title = `${engName} 尚未就绪（${engInfo.status}），请在设置中检查`;
  } else {
    pill.classList.add("online");
    pill.textContent = `● ${engName}`;
    pill.title = `当前引擎：${engName}（点击同步最新会话状态）`;
  }
}

function syncCopilotTaskChip() {
  const chip = $("copilot-task-chip");
  const archBtn = $("btn-archive-current-task");
  if (!chip) return;
  const dom = state.sessionDomain || state.activeTaskDomain || state.selectedDomainId || "GewuResearch";
  const sc = state.sessionScope || state.activeTaskScope || "default";
  if (!sc || sc === "default" || sc === "0000-default") {
    const curConv = (state.allConversations || []).find((x) => x.session_id === state.sessionId)
      || (state.taskSessions || []).find((x) => x.session_id === state.sessionId);
    const rawT = String(curConv?.title || "").replace(/^Gewu WebOS\s*·\s*[A-Za-z0-9_-]+\//, "").trim();
    const customName = (rawT && rawT !== "default" && rawT !== "0000-default") ? rawT : "";
    chip.textContent = `${curConv?.pinned ? "📌 " : "💬 "}${customName || "随手对话"}`;
    chip.title = customName
      ? `当前对话：${customName}（未绑定业务任务；点击可按需新建正式任务）`
      : "当前为自由交互对话（不会自动创建任务）；点击可按需新建并绑定正式任务";
    archBtn?.classList.add("hidden");
    return;
  }
  const hitCenter = (state.tasksCenterItems || []).find((x) => x.domain === dom && x.scope === sc);
  const hitTree = (state.tasksTree || []).find((x) => x.domain === dom && x.scope === sc);
  const ttl = (state.activeTaskDomain === dom && state.activeTaskScope === sc && state.activeTaskTitle && state.activeTaskTitle !== sc)
    ? state.activeTaskTitle
    : (hitCenter?.title || hitTree?.title || sc);
  const isArchived = hitCenter?.lifecycle === "archived";
  const icoHtml = ctx.domainIconHtml ? ctx.domainIconHtml(dom, 15) : escapeHtml(domainIcon(dom));
  chip.innerHTML = `${icoHtml}<span>${escapeHtml(ttl)}</span>`;
  chip.title = `当前绑定任务：${dom} / ${sc}${isArchived ? "（已归档）" : ""} · 点击打开任务工作台`;
  if (archBtn) {
    archBtn.classList.toggle("hidden", isArchived);
  }
}

async function refreshSessionListBar(domainId, scopeId) {
  const dom = domainId || state.sessionDomain || state.activeTaskDomain || state.selectedDomainId || "GewuResearch";
  const sc = scopeId || state.sessionScope || state.activeTaskScope || "default";
  syncCopilotTaskChip();
  const d = await apiGet(`/api/harness/sessions?domain=${encodeURIComponent(dom)}&scope=${encodeURIComponent(sc)}`);
  if (!d || !d.ok) return;
  state.taskSessions = d.sessions || [];
  if (typeof d.opencode_online === "boolean") state.opencodeOnline = d.opencode_online;
  if (!state.sessionId && d.active_session_id) {
    state.sessionId = d.active_session_id;
  }
  const sel = $("session-select");
  if (sel) {
    sel.innerHTML = "";
    const isLegacyMulti = state.taskSessions.length > 1;
    if (!state.taskSessions.length) {
      sel.add(new Option("当前对话", state.sessionId || ""));
      sel.disabled = true;
    } else {
      state.taskSessions.forEach((s, idx) => {
        const hasOc = s.opencode_session_id ? "● " : "";
        const rawT = String(s.title || "").replace(/^Gewu WebOS\s*·\s*[A-Za-z0-9_-]+\//, "");
        const lbl = rawT && rawT !== s.scope ? rawT : `历史会话 #${state.taskSessions.length - idx}`;
        sel.add(new Option(`${hasOc}${lbl.slice(0, 22)}`, s.session_id));
      });
      if (state.sessionId && state.taskSessions.some((s) => s.session_id === state.sessionId)) {
        sel.value = state.sessionId;
      } else if (d.active_session_id) {
        state.sessionId = d.active_session_id;
        sel.value = d.active_session_id;
      }
      sel.disabled = !isLegacyMulti;
    }
    const wrap = (sel.parentElement && sel.parentElement.classList.contains("stitch-select-wrap")) ? sel.parentElement : sel;
    wrap.classList.toggle("hidden", !isLegacyMulti);
    const delBtn = $("btn-delete-chat");
    if (delBtn) {
      delBtn.classList.toggle("hidden", !isLegacyMulti);
      delBtn.disabled = !isLegacyMulti || !state.sessionId;
    }
  }
  syncCopilotTaskChip();
  updateLiveConnectionPill();
}

async function deleteCurrentCopilotSession() {
  const sid = state.sessionId || $("session-select")?.value || "";
  if (!sid || !state.taskSessions.some((s) => s.session_id === sid)) {
    showToast("当前没有可删除的历史对话");
    return;
  }
  const sel = $("session-select");
  const curOpt = sel ? Array.from(sel.options).find((o) => o.value === sid) : null;
  const label = (curOpt?.textContent || "当前对话").replace(/^●\s*/, "").trim();
  const confirmed = await uiConfirm({
    title: "删除对话",
    description: `确定删除「${label}」？删除后该对话的历史记录将被清除且不可恢复。`,
    confirmText: "删除对话",
    danger: true,
  });
  if (!confirmed) return;
  if (sid && state.activeRunsBySid.has(sid)) {
    const runInfo = state.activeRunsBySid.get(sid);
    if (runInfo) {
      runInfo.stoppedByUser = true;
      try { runInfo.ctrl.abort(); } catch (_) {}
    }
    state.activeRunsBySid.delete(sid);
    syncChatBusyForCurrentSession();
  }
  const dom = state.sessionDomain || state.activeTaskDomain || state.selectedDomainId || "GewuResearch";
  const sc = state.sessionScope || state.activeTaskScope || "default";
  const r = await apiPost("/api/harness/sessions", { delete_session_id: sid });
  if (!r || !r.ok) {
    showToast(r?.message || r?.error_code || "删除对话失败");
    return;
  }
  state.bgStreamBubble = null;
  if (sid && state.queuesBySid.has(sid)) {
    state.queuesBySid.delete(sid);
    renderQueueBar();
  }
  if (r.next_session && r.next_session.session_id) {
    state.sessionId = r.next_session.session_id;
    state.sessionDomain = r.next_session.domain || dom;
    state.sessionScope = r.next_session.scope || sc;
    await refreshSessionListBar(state.sessionDomain, state.sessionScope);
    await loadAndRenderSessionHistory(state.sessionId);
  } else {
    state.sessionId = "";
    state.runningSubagents = [];
    updateUsageBadge(null);
    const streamEl = $("chat-stream");
    if (streamEl) streamEl.innerHTML = "";
    await refreshSessionListBar(dom, sc);
    renderEmptyChatHint();
  }
  showToast(`已删除「${label}」`);
}

let _syncCopilotSeq = 0;

async function syncCopilotSessionForTask(domainId, scopeId, { forceNew = false, selectSid = "", forceReloadHistory = false } = {}) {
  const dom = domainId || state.activeTaskDomain || state.sessionDomain || state.selectedDomainId || "GewuResearch";
  const sc = scopeId || state.activeTaskScope || "default";
  if (selectSid) {
    const seq = ++_syncCopilotSeq;
    state.bgStreamBubble = null;
    state.pinnedMentions = [];
    renderCopilotContext();
    const sr = await apiPost("/api/harness/sessions", { select_session_id: selectSid });
    if (seq !== _syncCopilotSeq) return;
    if (sr.ok && sr.session) {
      state.sessionId = sr.session.session_id;
      state.sessionDomain = sr.session.domain || dom;
      state.sessionScope = sr.session.scope || sc;
      await refreshSessionListBar(state.sessionDomain, state.sessionScope);
      if (seq !== _syncCopilotSeq) return;
      await loadAndRenderSessionHistory(state.sessionId);
      if (seq !== _syncCopilotSeq) return;
      syncChatBusyForCurrentSession();
      renderQueueBar();
      restoreChatDraft();
    }
    return;
  }
  const sameTaskAlreadyLoaded = !forceNew && !forceReloadHistory && state.sessionId && state.sessionDomain === dom && state.sessionScope === sc;
  if (sameTaskAlreadyLoaded) {
    return;
  }
  const seq = ++_syncCopilotSeq;
  const r = await apiPost("/api/harness/sessions", {
    engine: state.engine,
    domain: dom,
    scope: sc,
    project: (sc !== "default" && sc !== "0000-default") ? sc : "",
    force_new: !!forceNew,
  });
  if (seq !== _syncCopilotSeq) return;
  if (r.ok && r.session) {
    const nextSid = r.session.session_id;
    const effSc = r.session.scope || r.effective_scope || sc;
    const sidChanged = nextSid !== state.sessionId;
    state.sessionId = nextSid;
    state.sessionDomain = r.session.domain || dom;
    state.sessionScope = effSc;
    state.bgStreamBubble = null;
    await refreshSessionListBar(state.sessionDomain, state.sessionScope);
    if (seq !== _syncCopilotSeq) return;
    if (forceNew) {
      $("chat-stream").innerHTML = "";
      state.runningSubagents = [];
      updateUsageBadge(null);
      updateLiveConnectionPill();
      renderEmptyChatHint();
    } else if (sidChanged || forceReloadHistory || !$("chat-stream")?.children.length || $("chat-stream")?.querySelector(".copilot-empty")) {
      await loadAndRenderSessionHistory(state.sessionId);
      if (seq !== _syncCopilotSeq) return;
    }
    syncChatBusyForCurrentSession();
    renderQueueBar();
  }
}

function updateUsageBadge(usage) {
  const pill = $("chat-usage-pill");
  if (!pill) return;
  pill.classList.remove("usage-warn", "usage-danger");
  if (!usage || !usage.used_tokens) { pill.classList.add("hidden"); return; }
  pill.classList.remove("hidden");
  const k = usage.used_tokens >= 1000 ? `${(usage.used_tokens / 1000).toFixed(1)}k` : String(usage.used_tokens);
  const pct = Number(usage.percent || 0);
  if (usage.limit_tokens && pct >= 90) pill.classList.add("usage-danger");
  else if (usage.limit_tokens && pct >= 75) pill.classList.add("usage-warn");
  pill.textContent = usage.limit_tokens ? `${pct}%` : k;
  const limK = usage.limit_tokens ? `${(usage.limit_tokens / 1000).toFixed(0)}k` : "";
  pill.title = usage.limit_tokens
    ? `上下文占用：${pct}%（${k} / ${limK} tokens，累计压缩 ${usage.compaction_count || 0} 次；点击压缩上下文）`
    : `已用上下文：${k} tokens（点击压缩上下文）`;
}

function formatDurationMs(ms) {
  const n = Number(ms || 0);
  if (!n || n < 100) return "";
  return `${(n / 1000).toFixed(1)}s`;
}

function createThinkDetails(initialText = "", live = false, durationMs = 0) {
  const det = document.createElement("details");
  det.className = "think-box";
  if (live) det.open = true;
  const sum = document.createElement("summary");
  sum.className = "think-sum";
  const body = document.createElement("pre");
  body.className = "think-body";
  body.textContent = initialText;
  const updateSum = (txt, isLive, durMs = durationMs) => {
    const n = String(txt || "").trim().length;
    const dStr = formatDurationMs(durMs);
    const metaParts = [dStr, `${n} 字`].filter(Boolean).join(" · ");
    sum.textContent = isLive ? `💭 思考中…（${metaParts}）` : `💭 思考过程（${metaParts} · 点击展开）`;
  };
  updateSum(initialText, live, durationMs);
  det.append(sum, body);
  return { det, sum, body, updateSum };
}

async function openToolFilePathInReader(rawPath) {
  const p = String(rawPath || "").trim();
  if (!p) return;
  const effVol = String(state.workspaceInfo?.effective_volumes_path || "").replace(/\/+$/, "");
  let rel = p;
  if (effVol && rel.startsWith(effVol + "/")) {
    rel = rel.slice(effVol.length + 1);
  } else {
    const mVol = rel.match(/([A-Za-z][A-Za-z0-9_-]*-data\/.+)$/);
    if (mVol) {
      rel = mVol[1];
    } else if (!rel.startsWith("/") && state.sessionDomain && state.sessionScope && state.sessionScope !== "default") {
      rel = `${state.sessionDomain}-data/${state.sessionScope}/${rel.replace(/^\.\//, "")}`;
    }
  }
  rel = rel.replace(/^\/+/, "");
  const probe = await apiGet(`/api/cards/read?path=${encodeURIComponent(rel)}`);
  if (probe && probe.ok) {
    const segs = rel.split("/");
    const dom = segs[0]?.endsWith("-data") ? segs[0].slice(0, -5) : (state.activeTaskDomain || state.sessionDomain || "GewuResearch");
    const sc = segs.length >= 3 ? segs[1] : (state.activeTaskScope || state.sessionScope || "default");
    await openDeliverableView(dom, sc, state.activeTaskTitle || sc, rel, { topic: sc, skipDiscard: true });
  } else {
    showToast(`该路径位于工作区程序或临时目录：${p.split("/").slice(-2).join("/")}`, 2800);
  }
}

function renderToolCardElement(tool) {
  const kind = String(tool?.kind || "other");
  const tid = String(tool?.id || "");
  const st = String(tool?.status || "completed").toLowerCase();

  if (kind === "shell") {
    const det = document.createElement("details");
    det.className = "cl-shell-card";
    if (tid) det.dataset.toolId = tid;
    const sum = document.createElement("summary");
    sum.className = "cl-shell-sum";
    const cmdTxt = String(tool.command || tool.description || "shell").trim();
    const isRun = st === "running" || st === "pending" || st === "started";
    const exitCode = (typeof tool.exit_code === "number") ? tool.exit_code : null;
    const isErr = st === "error" || (exitCode !== null && exitCode !== 0);
    const pillCls = isRun ? "run" : (isErr ? "err" : "ok");
    const pillTxt = isRun ? "运行中…" : (exitCode !== null ? `exit ${exitCode}` : (isErr ? "ERR" : "exit 0"));
    sum.innerHTML = `<span class="cl-shell-cmd" title="${escapeHtml(cmdTxt)}"><span class="cl-shell-pfx">&gt;_</span>${escapeHtml(cmdTxt)}</span><span class="cl-exit-pill ${pillCls}">${escapeHtml(pillTxt)}</span>`;
    det.appendChild(sum);
    const outStr = String(tool.output || "").trim();
    if (outStr || isErr) {
      const pre = document.createElement("pre");
      pre.className = "cl-shell-out";
      pre.textContent = outStr || "（无标准输出）";
      if (isErr) det.open = true;
      det.appendChild(pre);
    }
    return det;
  }

  if (kind === "subagent") {
    const wrap = document.createElement("div");
    wrap.className = "cl-subagent-card";
    if (tid) wrap.dataset.toolId = tid;
    const childOc = String(tool.child_session_id || "").trim();
    if (childOc) wrap.dataset.childOc = childOc;
    const isRun = st === "running" || st === "pending" || st === "started";
    const isErr = st === "error" || st === "failed";
    const pillCls = isRun ? "run" : (isErr ? "err" : "ok");
    const pillTxt = isRun ? "⏳ 运行中…" : (isErr ? "✕ 失败" : "✓ 已完成");
    const head = document.createElement("div");
    head.className = "cl-subagent-head";
    head.innerHTML = `
      <div class="cl-subagent-title">
        <span>🤖</span>
        <span class="cl-subagent-role">${escapeHtml(tool.agent || "subagent")}</span>
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(tool.description || "子代理任务")}</span>
      </div>
      <div class="row-gap" style="gap:5px">
        <span class="cl-exit-pill ${pillCls}" data-subagent-badge="1">${escapeHtml(pillTxt)}</span>
      </div>
    `;
    if (childOc) {
      const traceBtn = document.createElement("button");
      traceBtn.type = "button";
      traceBtn.className = "cl-trace-btn";
      traceBtn.textContent = "🔍 查看轨迹";
      traceBtn.onclick = (e) => {
        e.stopPropagation();
        openSubagentTraceModal(childOc, `${tool.agent || "subagent"} · ${tool.description || "子代理轨迹"}`);
      };
      head.querySelector(".row-gap").appendChild(traceBtn);
    }
    wrap.appendChild(head);
    const detailTxt = String(tool.output || tool.prompt || "").trim();
    if (detailTxt) {
      const det = document.createElement("details");
      det.className = "think-box";
      det.style.marginBottom = "0";
      const sm = document.createElement("summary");
      sm.className = "think-sum";
      sm.textContent = tool.output ? "展开子代理返回结果摘要" : "展开派发给子代理的任务指令";
      const pre = document.createElement("pre");
      pre.className = "think-body";
      pre.textContent = detailTxt;
      det.append(sm, pre);
      wrap.appendChild(det);
    }
    return wrap;
  }

  if (kind === "skill") {
    const row = document.createElement("div");
    row.className = "cl-tool-pill skill-pill";
    if (tid) row.dataset.toolId = tid;
    const stMk = st === "running" ? "⏳" : (st === "error" ? "ERR" : "✓");
    row.innerHTML = `<span class="cl-tool-main">🧩 加载技能 · <strong class="mono">${escapeHtml(tool.skill_id || "skill")}</strong></span><span class="muted-sm">${stMk}</span>`;
    return row;
  }

  if (kind === "read" || kind === "write" || kind === "edit") {
    const row = document.createElement("div");
    const rawP = String(tool.path || "").trim();
    const shortName = rawP.split("/").slice(-2).join("/") || rawP || tool.tool_name;
    const ico = kind === "read" ? "📖 读取" : (kind === "write" ? "✏️ 写入" : "🔧 编辑");
    row.className = "cl-tool-pill" + (rawP ? " clickable" : "");
    if (tid) row.dataset.toolId = tid;
    row.title = rawP ? `点击在阅读器打开：${rawP}` : "";
    const stMk = st === "running" ? "⏳" : (st === "error" ? "ERR" : "✓");
    row.innerHTML = `<span class="cl-tool-main">${ico} · <span class="mono">${escapeHtml(shortName)}</span></span><span class="muted-sm">${stMk}</span>`;
    if (rawP) row.onclick = () => openToolFilePathInReader(rawP);
    return row;
  }

  if (kind === "todo" && Array.isArray(tool.todos) && tool.todos.length) {
    const box = document.createElement("div");
    box.className = "cl-tool-pill";
    box.style.flexDirection = "column";
    box.style.alignItems = "stretch";
    if (tid) box.dataset.toolId = tid;
    const itemsHtml = tool.todos.slice(0, 12).map((td) => {
      const done = td?.status === "completed" || td?.status === "done";
      const ip = td?.status === "in_progress";
      const mk = done ? "☑" : (ip ? "▶" : "☐");
      return `<li>${mk} ${escapeHtml(td?.content || td?.title || "")}</li>`;
    }).join("");
    const extraHtml = tool.todos.length > 12 ? `<li class="muted-sm">… 其余 ${tool.todos.length - 12} 项</li>` : "";
    box.innerHTML = `<div><strong>☑️ 任务步骤清单 (${tool.todos.length})</strong></div><ul class="cl-todo-list">${itemsHtml}${extraHtml}</ul>`;
    return box;
  }

  const row = document.createElement("div");
  row.className = "cl-tool-pill";
  if (tid) row.dataset.toolId = tid;
  let label = `⚡ ${tool.tool_name || "tool"}`;
  if (kind === "search") label = `🔍 ${tool.tool_name} · ${tool.pattern || tool.path || ""}`;
  else if (kind === "web") label = `🌐 ${tool.tool_name} · ${tool.target || ""}`;
  else if (tool.summary) label = `⚡ ${tool.tool_name} · ${tool.summary}`;
  row.innerHTML = `<span class="cl-tool-main" title="${escapeHtml(label)}">${escapeHtml(label)}</span><span class="muted-sm">${st === "running" ? "…" : (st === "error" ? "ERR" : "✓")}</span>`;
  return row;
}

function upsertToolCard(toolsBox, tool) {
  if (!toolsBox || !tool) return;
  const tid = String(tool.id || "").trim();
  const nextEl = renderToolCardElement(tool);
  if (tid) {
    const existing = Array.from(toolsBox.children).find((el) => el.dataset && el.dataset.toolId === tid);
    if (existing) {
      if (existing.tagName === "DETAILS" && existing.open && nextEl.tagName === "DETAILS") {
        nextEl.open = true;
      }
      const oldDets = existing.querySelectorAll ? Array.from(existing.querySelectorAll("details")) : [];
      const newDets = nextEl.querySelectorAll ? Array.from(nextEl.querySelectorAll("details")) : [];
      oldDets.forEach((od, i) => { if (od.open && newDets[i]) newDets[i].open = true; });
      existing.replaceWith(nextEl);
      return;
    }
  }
  toolsBox.appendChild(nextEl);
}

function renderSubagentWakeupElement(msg) {
  const card = document.createElement("div");
  card.className = "cl-wakeup-card";
  const childOc = String(msg.child_session_id || "").trim();
  if (childOc) card.dataset.childOc = childOc;
  const st = String(msg.state || "completed").toLowerCase();
  const head = document.createElement("div");
  head.className = "cl-subagent-head";
  head.innerHTML = `
    <div class="cl-subagent-title" style="color:var(--ok-text)">
      <span>📬 子代理回调</span>
      <span class="cl-subagent-role">${escapeHtml(msg.agent || "Subagent")}</span>
      <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(msg.description || "")}</span>
    </div>
    <div class="row-gap" style="gap:5px">
      <span class="cl-exit-pill ${st === "completed" ? "ok" : "err"}">${st === "completed" ? "✓ 已回传" : escapeHtml(st)}</span>
    </div>
  `;
  if (childOc) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "cl-trace-btn";
    btn.textContent = "🔍 查看轨迹";
    btn.onclick = () => openSubagentTraceModal(childOc, `${msg.agent || "Subagent"} · ${msg.description || "子代理轨迹"}`);
    head.querySelector(".row-gap").appendChild(btn);
  }
  card.appendChild(head);
  if (msg.output) {
    const det = document.createElement("details");
    det.className = "think-box";
    det.style.marginBottom = "0";
    const sm = document.createElement("summary");
    sm.className = "think-sum";
    sm.textContent = `查看回调正文（${String(msg.output).length} 字）`;
    const pre = document.createElement("pre");
    pre.className = "think-body";
    pre.textContent = msg.output;
    det.append(sm, pre);
    card.appendChild(det);
  }
  return card;
}

function formatAssistantFooterHtml(model, tokens, permMode, { canRetry = false } = {}) {
  const parts = [];
  if (model) {
    const shortM = String(model).split("/").pop() || model;
    parts.push(escapeHtml(shortM));
  }
  if (tokens && (tokens.input || tokens.output)) {
    const fmtK = (v) => (v >= 1000 ? `${(v / 1000).toFixed(1)}k` : String(v));
    let tStr = `in ${fmtK(tokens.input || 0)} · out ${fmtK(tokens.output || 0)}`;
    if (tokens.cache_read) tStr += ` · cache ${fmtK(tokens.cache_read)}`;
    parts.push(escapeHtml(tStr));
  } else if (permMode) {
    parts.push(escapeHtml(permMode));
  }
  const retryBtn = canRetry ? `<button type="button" class="msg-copy-btn" data-retry-msg="1" title="重新发送上一条指令">↻ 重试</button>` : "";
  return `<span>${parts.join(" · ")}</span><span class="msg-foot-actions">${retryBtn}<button type="button" class="msg-copy-btn" data-copy-msg="1">📋 复制</button></span>`;
}

function renderHistoryItemsIntoContainer(container, messages, { attachPatches = true } = {}) {
  container.innerHTML = "";
  (messages || []).forEach((m) => {
    if (!m || !m.role) return;
    if (m.role === "user") {
      const div = document.createElement("div");
      div.className = "msg msg-user";
      if (m.turn_id) div.dataset.turnId = m.turn_id;
      if (Array.isArray(m.linked_files) && m.linked_files.length) {
        const fc = document.createElement("div");
        fc.className = "user-file-chips";
        m.linked_files.forEach((fp) => {
          const sp = document.createElement("span");
          sp.className = "user-file-chip";
          sp.textContent = `📄 ${String(fp).split("/").pop() || fp}`;
          fc.appendChild(sp);
        });
        div.appendChild(fc);
      }
      const txtEl = document.createElement("div");
      txtEl.textContent = m.text || "";
      div.appendChild(txtEl);
      container.appendChild(div);
      return;
    }
    if (m.role === "subagent_wakeup") {
      container.appendChild(renderSubagentWakeupElement(m));
      return;
    }
    if (m.role === "assistant") {
      const div = document.createElement("div");
      div.className = "msg msg-bot";
      if (m.turn_id) div.dataset.turnId = m.turn_id;
      if (m.watchdog && (m.watchdog.triggered || m.watchdog.action === "kill")) {
        const wdEl = document.createElement("div");
        wdEl.className = "esc-card";
        wdEl.style.borderColor = "#dc2626";
        wdEl.innerHTML = `<div><strong>🛑 Watchdog 熔断 [${escapeHtml(m.watchdog.code || "WD")}]</strong></div><div class="muted-sm">${escapeHtml(m.watchdog.detail || "")}</div>`;
        div.appendChild(wdEl);
      }
      if (m.reasoning) {
        const th = createThinkDetails(m.reasoning, false, m.reasoning_ms || 0);
        div.appendChild(th.det);
      }
      const toolsBox = document.createElement("div");
      toolsBox.className = "cl-tools-stack";
      (m.tools || []).forEach((tc) => upsertToolCard(toolsBox, tc));
      div.appendChild(toolsBox);
      if (m.text) {
        const body = document.createElement("div");
        body.className = "msg-md";
        body.innerHTML = renderMarkdownSafe(m.text);
        if (attachPatches) attachDomainPatchCards(body, m.text);
        hydrateMarkdownEl(body, { allowDataviewJs: false });
        div.appendChild(body);
      }
      const foot = document.createElement("div");
      foot.className = "msg-foot";
      foot.innerHTML = formatAssistantFooterHtml(m.model, m.tokens, "");
      const copyBtn = foot.querySelector("[data-copy-msg]");
      if (copyBtn) {
        copyBtn.onclick = async () => {
          const ok = await copyTextSafe(m.text || m.reasoning || "");
          showToast(ok ? "已复制回复内容" : "复制失败，请手动选中复制", 1600);
        };
      }
      div.appendChild(foot);
      container.appendChild(div);
    }
  });
}

let _historyReqSeq = 0;

async function loadAndRenderSessionHistory(sid) {
  const stream = $("chat-stream");
  if (!stream || !sid) return;
  const reqSeq = ++_historyReqSeq;
  const h = await apiGet(`/api/harness/history?session_id=${encodeURIComponent(sid)}`);
  if (reqSeq !== _historyReqSeq || sid !== state.sessionId) return;
  if (!h || !h.ok) return;
  state.bgStreamBubble = null;
  state.runningSubagents = h.running_subagents || [];
  updateUsageBadge(h.usage || null);
  updateLiveConnectionPill();
  const msgs = h.messages || [];
  if (!msgs.length) {
    stream.innerHTML = "";
    renderEmptyChatHint();
    return;
  }
  renderHistoryItemsIntoContainer(stream, msgs, { attachPatches: true });
  const liveRun = state.activeRunsBySid.get(sid);
  if (liveRun) {
    clearEmptyChatHint();
    if (liveRun.userEl) stream.appendChild(liveRun.userEl);
    if (liveRun.bubble?.el) stream.appendChild(liveRun.bubble.el);
  }
  if (state.settings.auto_scroll !== false) stream.scrollTop = stream.scrollHeight;
}

let _traceReqSeq = 0;

async function openSubagentTraceModal(ocSessionId, title = "", { silent = false } = {}) {
  if (!ocSessionId) return;
  state.activeSubagentOcId = ocSessionId;
  state.activeSubagentTitle = title || "子代理执行轨迹";
  const modal = $("modal-subagent-trace");
  const ttlEl = $("subagent-trace-title");
  const bdgEl = $("subagent-trace-badge");
  const bodyEl = $("subagent-trace-body");
  if (!modal || !bodyEl) return;
  if (ttlEl) ttlEl.textContent = `🤖 ${state.activeSubagentTitle}`;
  if (bdgEl) bdgEl.textContent = ocSessionId;
  const prevScroll = bodyEl.scrollTop;
  const wasNearBottom = isStreamNearBottom(bodyEl, 80);
  if (!silent) bodyEl.innerHTML = `<div class="muted-sm">正在加载子代理实时轨迹…</div>`;
  modal.classList.remove("hidden");
  const reqSeq = ++_traceReqSeq;
  const h = await apiGet(`/api/harness/history?oc_session_id=${encodeURIComponent(ocSessionId)}`);
  if (reqSeq !== _traceReqSeq || ocSessionId !== state.activeSubagentOcId) return;
  if (!h || !h.ok) {
    bodyEl.innerHTML = `<div class="muted-sm">暂无法读取该子代理轨迹（${escapeHtml(h?.error_code || "offline")}）。</div>`;
    return;
  }
  if (bdgEl) bdgEl.textContent = `${ocSessionId} · ${h.session_busy ? "⏳ 运行中" : "✓ 已完成"}`;
  if (!(h.messages || []).length) {
    bodyEl.innerHTML = `<div class="muted-sm">子代理刚刚启动，尚无输出步骤，可点击右上角「↻ 刷新轨迹」。</div>`;
    return;
  }
  renderHistoryItemsIntoContainer(bodyEl, h.messages, { attachPatches: false });
  bodyEl.scrollTop = wasNearBottom ? bodyEl.scrollHeight : prevScroll;
}

function appendChatBubble(role, text, linkedFiles = []) {
  clearEmptyChatHint();
  const stream = $("chat-stream");
  const div = document.createElement("div");
  div.className = "msg " + (role === "user" ? "msg-user" : "msg-bot");
  if (role === "user" && Array.isArray(linkedFiles) && linkedFiles.length) {
    const fc = document.createElement("div");
    fc.className = "user-file-chips";
    linkedFiles.forEach((fp) => {
      const sp = document.createElement("span");
      sp.className = "user-file-chip";
      sp.textContent = `📄 ${String(fp).split("/").pop() || fp}`;
      fc.appendChild(sp);
    });
    div.appendChild(fc);
  }
  const body = document.createElement("div");
  if (role === "user") body.textContent = text;
  else { body.className = "msg-md"; body.innerHTML = renderMarkdownSafe(text); attachDomainPatchCards(body, text); hydrateMarkdownEl(body, { allowDataviewJs: false }); }
  div.appendChild(body);
  stream.appendChild(div);
  if (state.settings.auto_scroll !== false) stream.scrollTop = stream.scrollHeight;
  return div;
}

function ensureChatJumpButton() {
  const copilot = $("right-copilot");
  const stream = $("chat-stream");
  if (!copilot || !stream) return null;
  let btn = copilot.querySelector("#btn-chat-jump-bottom");
  if (!btn) {
    btn = document.createElement("button");
    btn.id = "btn-chat-jump-bottom";
    btn.type = "button";
    btn.className = "chat-jump-bottom hidden";
    btn.textContent = "↓ 回到最新";
    btn.onclick = () => {
      state.chatPinnedToBottom = true;
      stream.scrollTop = stream.scrollHeight;
      btn.classList.add("hidden");
    };
    copilot.appendChild(btn);
  }
  return btn;
}

function maybeScrollChatToBottom(stream) {
  if (!stream || state.settings.auto_scroll === false) return;
  const jumpBtn = ensureChatJumpButton();
  if (state.chatPinnedToBottom !== false) {
    stream.scrollTop = stream.scrollHeight;
    if (jumpBtn) jumpBtn.classList.add("hidden");
  } else if (jumpBtn) {
    jumpBtn.classList.remove("hidden");
  }
}

function createStreamingAssistantBubble({ bannerLabel = "", userPromptForRetry = "", attachToDom = true } = {}) {
  if (attachToDom) clearEmptyChatHint();
  const stream = $("chat-stream");
  if (attachToDom && stream) state.chatPinnedToBottom = isStreamNearBottom(stream, 80);
  const div = document.createElement("div");
  div.className = "msg msg-bot";
  if (bannerLabel) {
    const bn = document.createElement("div");
    bn.className = "muted-sm";
    bn.style.cssText = "margin-bottom:6px;color:var(--ok-text);font-weight:650";
    bn.textContent = bannerLabel;
    div.appendChild(bn);
  }
  const toolsBox = document.createElement("div");
  toolsBox.className = "cl-tools-stack";
  const body = document.createElement("div");
  body.className = "msg-md";
  body.innerHTML = '<span class="stream-cursor">正在连接引擎…</span>';
  const changedBox = document.createElement("div");
  changedBox.className = "cl-changed-bar hidden";
  const foot = document.createElement("div");
  foot.className = "msg-foot hidden";
  div.append(toolsBox, body, changedBox, foot);
  if (attachToDom && stream) {
    stream.appendChild(div);
    maybeScrollChatToBottom(stream);
  }

  let thinkCtrl = null, thinkBuf = "", textBuf = "", renderTimer = null, thinkStartedMs = 0, autoCollapsedThink = false, finalized = false;
  let frozenLen = 0, frozenWrap = null, tailWrap = null;
  // Find safe split offset at a top-level paragraph boundary (outside fenced code/math/tables)
  const findSafeFreezeSplit = (src, fromIdx) => {
    const norm = src.replace(/\r\n/g, "\n");
    if (norm.length - fromIdx < 320) return fromIdx;
    let inFence = false;
    let fenceChar = "";
    let fenceLen = 0;
    let inMath = false;
    let lastSafe = fromIdx;
    let pos = 0;
    const lines = norm.split("\n");
    for (let i = 0; i < lines.length; i++) {
      const ln = lines[i];
      const nextPos = pos + ln.length + 1;
      const fm = ln.match(/^([`~]{3,})/);
      if (fm) {
        if (!inFence) { inFence = true; fenceChar = fm[1][0]; fenceLen = fm[1].length; }
        else if (fm[1][0] === fenceChar && fm[1].length >= fenceLen && ln.trim() === fm[1]) { inFence = false; }
      } else if (!inFence && ln.trim() === "$$") {
        inMath = !inMath;
      }
      if (!inFence && !inMath && ln === "" && pos > fromIdx) {
        // Avoid splitting right before a table row or list continuation
        const nxt = lines[i + 1] || "";
        if (!/^\s*(?:\||[-*+]\s|\d+\.\s|>|\[\^)/.test(nxt)) {
          lastSafe = nextPos;
        }
      }
      pos = nextPos;
    }
    return lastSafe;
  };
  const flushRender = () => {
    renderTimer = null;
    if (finalized || !div.isConnected) return;
    const elapsed = thinkStartedMs ? (Date.now() - thinkStartedMs) : 0;
    if (thinkCtrl) {
      thinkCtrl.body.textContent = thinkBuf;
      thinkCtrl.updateSum(thinkBuf, !textBuf, elapsed);
      if (textBuf && !autoCollapsedThink) {
        autoCollapsedThink = true;
        thinkCtrl.det.open = false;
      }
    }
    if (textBuf) {
      const normText = textBuf.replace(/\r\n/g, "\n");
      if (!frozenWrap) {
        body.innerHTML = "";
        frozenWrap = document.createElement("div");
        frozenWrap.className = "stream-frozen";
        tailWrap = document.createElement("div");
        tailWrap.className = "stream-tail";
        body.append(frozenWrap, tailWrap);
      }
      const nextSplit = findSafeFreezeSplit(normText, frozenLen);
      if (nextSplit > frozenLen) {
        const stableSlice = normText.slice(frozenLen, nextSplit).trim();
        if (stableSlice) {
          const seg = document.createElement("div");
          seg.className = "stream-seg";
          seg.innerHTML = renderMarkdownSafe(stableSlice, { streaming: false });
          frozenWrap.appendChild(seg);
        }
        frozenLen = nextSplit;
      }
      const tailSlice = normText.slice(frozenLen);
      tailWrap.innerHTML = (tailSlice.trim() ? renderMarkdownSafe(tailSlice, { streaming: true }) : "") + '<span class="stream-caret">▍</span>';
    } else if (thinkBuf) {
      body.innerHTML = '<span class="stream-cursor">思考规划中…</span>';
    }
    maybeScrollChatToBottom(stream);
  };
  const scheduleRender = () => {
    if (finalized || renderTimer !== null) return;
    renderTimer = setTimeout(flushRender, 90);
  };
  return {
    el: div,
    getText() { return textBuf; },
    flushNow() { flushRender(); },
    appendReasoning(delta) {
      if (!delta) return;
      if (!thinkStartedMs) thinkStartedMs = Date.now();
      if (!thinkCtrl) { thinkCtrl = createThinkDetails("", true); div.insertBefore(thinkCtrl.det, toolsBox); }
      thinkBuf += delta; scheduleRender();
    },
    appendText(delta) { if (!delta) return; textBuf += delta; scheduleRender(); },
    upsertTool(toolObj) {
      if (!toolObj) return;
      upsertToolCard(toolsBox, toolObj);
      if (toolObj.kind === "subagent" && toolObj.child_session_id && toolObj.status === "running") {
        const cid = toolObj.child_session_id;
        if (!state.runningSubagents.some((x) => x.child_session_id === cid)) {
          state.runningSubagents.push({ child_session_id: cid, description: toolObj.description || "", status: "running" });
          updateLiveConnectionPill();
        }
      }
      maybeScrollChatToBottom(stream);
    },
    addTool(toolName, status, ok) {
      if (!div.isConnected) return;
      if (String(toolName || "").startsWith("热同步编辑区")) {
        upsertToolCard(toolsBox, { id: `sync-${toolName}`, kind: "other", tool_name: toolName, status: ok ? "completed" : "error" });
      } else if (!toolsBox.children.length) {
        upsertToolCard(toolsBox, { id: `legacy-${toolName}`, kind: "other", tool_name: toolName, status: ok ? (status || "completed") : "error" });
      }
    },
    addEscalation(data) {
      if (!div.isConnected) return;
      const ec = document.createElement("div"); ec.className = "esc-card";
      if (data?.type === "watchdog_halt") {
        ec.style.borderColor = "#dc2626";
        ec.innerHTML = `<div><strong>🛑 ${escapeHtml(data?.title || "Watchdog 实时熔断")}</strong></div><div class="muted-sm">${escapeHtml(data?.detail || data?.code || "")}</div>`;
        const btn = document.createElement("button"); btn.className = "btn btn-sm";
        btn.textContent = "查看本轮账本溯源";
        btn.onclick = () => jumpToCopilotTurn(data?.turn_id || "", data?.session_id || "");
        ec.appendChild(btn); div.insertBefore(ec, changedBox);
        return;
      }
      ec.innerHTML = `<div><strong>🔔 ${escapeHtml(data?.title || "待人工拍板")}</strong></div><div class="muted-sm">${escapeHtml(data?.action || "")}</div>`;
      const btn = document.createElement("button"); btn.className = "btn btn-sm btn-primary";
      btn.textContent = data?.button_label || "打开待我拍板中心";
      btn.onclick = () => openPendingModal();
      ec.appendChild(btn); div.insertBefore(ec, changedBox);
    },
    setMeta(meta) {
      if (!meta || !div.isConnected) return;
      const mStr = meta.model || meta.engine || "";
      const canRetry = Boolean(userPromptForRetry);
      if (mStr || meta.tokens || canRetry) {
        foot.classList.remove("hidden");
        foot.innerHTML = formatAssistantFooterHtml(mStr, meta.tokens, meta.permission_mode, { canRetry });
        const copyBtn = foot.querySelector("[data-copy-msg]");
        if (copyBtn) {
          copyBtn.onclick = async () => {
            const ok = await copyTextSafe(meta.reply || textBuf || thinkBuf || "");
            showToast(ok ? "已复制回复内容" : "复制失败，请手动选中复制", 1600);
          };
        }
        const retryBtn = foot.querySelector("[data-retry-msg]");
        if (retryBtn && userPromptForRetry) {
          retryBtn.onclick = () => sendChatTurn(userPromptForRetry);
        }
      }
    },
    finalize(donePayload) {
      finalized = true;
      if (renderTimer !== null) { clearTimeout(renderTimer); renderTimer = null; }
      if (!div.isConnected) return;
      if (Array.isArray(donePayload?.tools)) {
        donePayload.tools.forEach((tc) => this.upsertTool(tc));
      }
      const finalTxt = (donePayload && donePayload.reply) ? donePayload.reply : (textBuf || "（无正文输出）");
      const durMs = donePayload?.reasoning_ms || (thinkStartedMs ? (Date.now() - thinkStartedMs) : 0);
      if (donePayload && donePayload.reasoning && !thinkCtrl) {
        thinkCtrl = createThinkDetails(donePayload.reasoning, false, durMs);
        div.insertBefore(thinkCtrl.det, toolsBox);
      } else if (thinkCtrl) {
        thinkCtrl.body.textContent = (donePayload && donePayload.reasoning) || thinkBuf;
        thinkCtrl.updateSum(thinkCtrl.body.textContent, false, durMs);
        thinkCtrl.det.open = false;
      }
      body.innerHTML = renderMarkdownSafe(finalTxt);
      attachDomainPatchCards(body, finalTxt);
      hydrateMarkdownEl(body, { allowDataviewJs: false });

      const changed = Array.isArray(donePayload?.changed_files) ? donePayload.changed_files : [];
      if (changed.length) {
        changedBox.classList.remove("hidden");
        changedBox.innerHTML = `<span>📝 本轮更新 ${changed.length} 个文件：</span>`;
        changed.slice(0, 8).forEach((rp) => {
          const chip = document.createElement("button");
          chip.type = "button";
          chip.className = "cl-changed-chip";
          chip.title = rp;
          chip.textContent = rp.split("/").pop() || rp;
          chip.onclick = () => openToolFilePathInReader(rp);
          changedBox.appendChild(chip);
        });
      }
      this.setMeta({ ...(donePayload || {}), reply: finalTxt });
      maybeScrollChatToBottom(stream);
    },
  };
}

function getSessionQueue(sid = state.sessionId) {
  const key = sid || "__default__";
  if (!state.queuesBySid.has(key)) {
    state.queuesBySid.set(key, { items: [], paused: false });
    if (state.queuesBySid.size > 40) {
      for (const [k, q] of state.queuesBySid.entries()) {
        if (state.queuesBySid.size <= 40) break;
        if (k === key || k === state.sessionId || state.activeRunsBySid.has(k)) continue;
        if (!q || !q.items || q.items.length === 0) {
          state.queuesBySid.delete(k);
        }
      }
    }
  }
  return state.queuesBySid.get(key);
}

function isSessionBusy(sid = state.sessionId) {
  return Boolean(sid && state.activeRunsBySid.has(sid));
}

function syncChatBusyForCurrentSession() {
  const busy = isSessionBusy(state.sessionId);
  state.chatBusy = busy;
  const sendBtn = $("btn-send-chat");
  if (sendBtn) {
    sendBtn.textContent = busy ? "排队" : "↑";
    sendBtn.classList.toggle("busy", !!busy);
    sendBtn.title = busy ? "当前会话正在生成，点击将加入本会话发送队列（切换其他任务可并行执行）" : "发送消息";
  }
  $("btn-stop-chat")?.classList.toggle("hidden", !busy);
}

function renderQueueBar() {
  const bar = $("chat-queue-bar");
  if (!bar) return;
  const q = getSessionQueue(state.sessionId);
  if (!q.items.length) {
    q.paused = false;
    bar.classList.add("hidden");
    bar.innerHTML = "";
    return;
  }
  bar.classList.remove("hidden");
  const headMsg = q.items[0];
  const pfx = q.paused ? "⏸ 队列已暂停" : "⏳ 排队待发";
  const resumeHtml = q.paused ? `<button id="btn-resume-queue" type="button" class="msg-copy-btn">▶ 继续发送</button>` : "";
  bar.innerHTML = `<span class="cl-queue-txt">${pfx} (${q.items.length})：${escapeHtml(headMsg)}</span><span class="msg-foot-actions">${resumeHtml}<button id="btn-cancel-queue" type="button" class="msg-copy-btn">取消</button></span>`;
  const resumeBtn = bar.querySelector("#btn-resume-queue");
  if (resumeBtn) {
    resumeBtn.onclick = () => {
      q.paused = false;
      if (!isSessionBusy(state.sessionId) && q.items.length > 0) {
        const nextMsg = q.items.shift();
        renderQueueBar();
        sendChatTurn(nextMsg);
      } else {
        renderQueueBar();
      }
    };
  }
  bar.querySelector("#btn-cancel-queue").onclick = () => {
    q.items = [];
    q.paused = false;
    renderQueueBar();
  };
}

function setChatBusy(_busy) {
  syncChatBusyForCurrentSession();
}

// ================= Slash (/) & File (@) Autocomplete =================

let _mentionFetchSeq = 0;
let _mentionDebounceTimer = null;

function closeComposerPopup() {
  _mentionFetchSeq += 1;
  if (_mentionDebounceTimer) { clearTimeout(_mentionDebounceTimer); _mentionDebounceTimer = null; }
  state.popupOpen = false;
  state.popupItems = [];
  $("composer-popup")?.classList.add("hidden");
}

function renderComposerPopup() {
  const pop = $("composer-popup");
  if (!pop || !state.popupOpen || !state.popupItems.length) {
    closeComposerPopup();
    return;
  }
  pop.classList.remove("hidden");
  pop.innerHTML = "";
  state.popupItems.forEach((it, idx) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "cl-popup-item" + (idx === state.popupIndex ? " active" : "");
    b.dataset.popIdx = String(idx);
    b.innerHTML = `<span class="cl-popup-key">${escapeHtml(it.label)}</span><span class="cl-popup-desc">${escapeHtml(it.desc || "")}</span>`;
    b.onmousedown = (e) => {
      e.preventDefault();
      applyComposerPopupItem(it);
    };
    pop.appendChild(b);
  });
}

function updateComposerPopupActive() {
  const pop = $("composer-popup");
  if (!pop) return;
  let activeEl = null;
  pop.querySelectorAll(".cl-popup-item").forEach((el) => {
    const isAct = Number(el.dataset.popIdx) === state.popupIndex;
    el.classList.toggle("active", isAct);
    if (isAct) activeEl = el;
  });
  if (activeEl) activeEl.scrollIntoView({ block: "nearest" });
}

function applyComposerPopupItem(item) {
  const inp = $("chat-input");
  if (!inp || !item) return;
  const val = inp.value;
  const curPos = inp.selectionStart ?? val.length;
  const before = val.slice(0, state.popupReplaceStart);
  const after = val.slice(curPos);
  let inserted = "";
  if (item.kind === "command") {
    inserted = `/${item.name}${item.trailingSpace ? " " : ""}`;
  } else if (item.kind === "skill") {
    inserted = `请按技能 ${item.name} 执行：`;
  } else if (item.kind === "file") {
    inserted = `@${item.short_path} `;
    if (!state.pinnedMentions.some((x) => x.rel_path === item.rel_path)) {
      state.pinnedMentions.push({ rel_path: item.rel_path, short_path: item.short_path, name: item.name });
      renderCopilotContext();
    }
  }
  inp.value = `${before}${inserted}${after}`;
  const nextPos = before.length + inserted.length;
  closeComposerPopup();
  autoGrowChatInput();
  inp.focus();
  try { inp.setSelectionRange(nextPos, nextPos); } catch (_) {}
  saveChatDraft();
}

async function handleComposerInputAutocomplete() {
  if (state.isImeComposing) return;
  const inp = $("chat-input");
  if (!inp) return;
  const val = inp.value;
  const pos = inp.selectionStart ?? val.length;
  const head = val.slice(0, pos);

  // 1. Slash trigger at start of line: `/xxx`
  const mSlash = head.match(/(?:^|\n)(\/[A-Za-z0-9_-]*)$/);
  if (mSlash) {
    const q = mSlash[1].slice(1).toLowerCase();
    state.popupReplaceStart = pos - mSlash[1].length;
    const cmds = [
      ...(state.catalog.commands || []).map((c) => ({
        kind: "command",
        name: c.name,
        label: `/${c.name}`,
        desc: c.description || "",
        trailingSpace: !["compact", "clear", "plan"].includes(c.name),
      })),
      { kind: "command", name: "restore-pod", label: "/restore-pod", desc: "从 GewuSpace 预置包恢复工作舱（如 /restore-pod GewuResearch 或 all）", trailingSpace: true },
    ];
    const sks = (state.catalog.skills || []).map((s) => ({
      kind: "skill",
      name: s.id || s.name,
      label: `🧩 ${s.id || s.name}`,
      desc: s.description || "领域技能",
    }));
    const items = [...cmds, ...sks].filter((x) => !q || x.name.toLowerCase().includes(q) || x.desc.toLowerCase().includes(q)).slice(0, 12);
    if (items.length) {
      state.popupMode = "slash";
      state.popupItems = items;
      state.popupIndex = 0;
      state.popupOpen = true;
      renderComposerPopup();
      return;
    }
  }

  // 2. File `@` mention trigger (supports both whitespace and CJK punctuation/chars before `@`)
  const mAt = head.match(/(?:^|[\s\u4e00-\u9fa5，。！？、；：（）()【】])(@[^\s@]*)$/);
  if (mAt) {
    const q = mAt[1].slice(1);
    const repStart = pos - mAt[1].length;
    const dom = state.activeTaskDomain || state.sessionDomain || state.selectedDomainId || "GewuResearch";
    const sc = state.activeTaskScope || state.sessionScope || "default";
    const seq = ++_mentionFetchSeq;
    if (_mentionDebounceTimer) clearTimeout(_mentionDebounceTimer);
    _mentionDebounceTimer = setTimeout(async () => {
      _mentionDebounceTimer = null;
      if (seq !== _mentionFetchSeq) return;
      const res = await apiGet(`/api/harness/files?domain=${encodeURIComponent(dom)}&scope=${encodeURIComponent(sc)}&q=${encodeURIComponent(q)}`);
      if (seq !== _mentionFetchSeq) return;
      const files = (res?.files || []).map((f) => ({
        kind: "file",
        rel_path: f.rel_path,
        short_path: f.short_path,
        name: f.name,
        label: `@${f.short_path}`,
        desc: f.card_id || "任务文件",
      }));
      if (files.length) {
        state.popupMode = "file";
        state.popupReplaceStart = repStart;
        state.popupItems = files.slice(0, 12);
        state.popupIndex = 0;
        state.popupOpen = true;
        renderComposerPopup();
      } else {
        closeComposerPopup();
      }
    }, 120);
    return;
  }

  closeComposerPopup();
}

async function sendChatTurn(queuedPrompt = "") {
  const inp = $("chat-input");
  const rawTxt = queuedPrompt || inp.value.trim();
  if (!rawTxt) return;
  if (!queuedPrompt) {
    inp.value = "";
    autoGrowChatInput();
    saveChatDraft();
  }
  closeComposerPopup();
  closeCompactActionMenu();

  // Free interactive chat stays unbound (`scope = "default"`): do NOT implicitly create a task on every message!
  // Only conversations inside an explicitly opened/created task are bound to a task scope & Task Center.
  let sid = await ensureChatSession();
  if (isSessionBusy(sid)) {
    const q = getSessionQueue(sid);
    q.items.push(rawTxt);
    q.paused = false;
    renderQueueBar();
    showToast("当前会话正在运行，已加入本会话队列（切换其他任务可并行执行）", 2200);
    return;
  }

  // Acquire per-session busy lock immediately BEFORE any async pre-flight awaits (allows true multi-task concurrency!)
  const ctrl = new AbortController();
  const runInfo = { ctrl, bubble: null, userEl: null, stoppedByUser: false, prompt: rawTxt, startedAt: Date.now() };
  state.activeRunsBySid.set(sid, runInfo);
  state.lastSentPrompt = rawTxt;
  syncChatBusyForCurrentSession();

  let bubble = null;
  let donePayload = null;
  try {
    // Sending a chat turn inside an explicitly bound task auto-enriches MANIFEST-*.md & promotes ephemeral task!
    if (state.ephemeralTask || (state.sessionScope && state.sessionScope !== "default" && state.sessionScope !== "0000-default")) {
      const tDom = state.ephemeralTask?.domainId || state.sessionDomain || state.activeTaskDomain || state.selectedDomainId;
      const tSc = state.ephemeralTask?.scope || state.sessionScope || state.activeTaskScope;
      if (tDom && tSc && tSc !== "default" && tSc !== "0000-default") {
        const mRes = await apiPost("/api/tasks/manifest", { domain_id: tDom, scope: tSc, auto_from_text: rawTxt });
        state.ephemeralTask = null;
        if (mRes?.ok) {
          applyTaskRenameFromResp(mRes);
          syncCopilotTaskChip();
          await Promise.allSettled([loadVaultTree(), ...(state.selectedDomainId === tDom ? [loadDomainDetail(tDom)] : [])]);
          renderChrome();
        }
      }
    }

    // Natural-language & slash command intercept for restoring preset WorkPods from GewuSpace/packages/presets
    const mRestoreCmd = rawTxt.match(/^\/restore-pod(?:\s+(.*))?$/i);
    const mRestoreNl = !mRestoreCmd && rawTxt.match(/^(?:恢复|还原|重装|找回)(?:全部|所有)?(?:预置)?(?:工作舱|业务域)(?:\s*[：: ]?\s*(.+))?$/i);
    const mListPresets = /^(?:查看|列出)(?:预置)?(?:工作舱|业务域)(?:包|列表)?$/i.test(rawTxt);
    if (mRestoreCmd || mRestoreNl || mListPresets) {
      appendChatBubble("user", rawTxt);
      if (mListPresets) {
        const pr = await apiGet("/api/domains/presets");
        const list = (pr.presets || []).map((p) => `- **${p.title}** (\`${p.domain_id}\` / \`${p.cli_alias}\`) · ${p.installed ? "✅ 已安装" : "⬜ 未安装（可恢复）"}`).join("\n");
        appendChatBubble("bot", `### 📦 GewuSpace 预置工作舱清单\n\n${list || "暂无预置包"}\n\n输入 \`/restore-pod <名称>\` 或 \`/restore-pod all\` 即可一键恢复。`);
        return;
      }
      const argRaw = String((mRestoreCmd ? mRestoreCmd[1] : (mRestoreNl ? mRestoreNl[1] : "")) || "").trim();
      const force = /--force|-f|强制|重置/i.test(argRaw) || /^\/restore-pod\s+\S+/i.test(rawTxt);
      const cleanTarget = argRaw.replace(/--force|-f|强制|重置/gi, "").trim() || "all";
      const rr = await apiPost("/api/domains/restore-preset", { domain_id: cleanTarget, force });
      if (rr.ok) {
        await loadDesktopState();
        await loadDomainsOverview();
        appendChatBubble("bot", `✅ **工作舱恢复完成**\n\n${rr.message || "已从 GewuSpace 预置包恢复完成。"}\n\n工作舱列表已自动刷新。`);
        showToast(rr.message || "已恢复预置工作舱", 3600);
      } else {
        appendChatBubble("bot", `⚠️ 恢复预置工作舱失败：${rr.message || rr.error_code || "未知错误"}`);
      }
      return;
    }

    // Natural-language Git snapshot/rollback intercept when user asks Agent directly!
    if (/^(?:查看|列出|回退|回滚).*(?:git|快照|之前.*版本|历史版本)/i.test(rawTxt)) {
      const dm = state.domDetail?.domain || state.domOverview.find((d) => d.domain_id === state.selectedDomainId) || state.domOverview[0];
      await showGitSnapshotsInChat(dm?.cli_alias || "research", dm?.title || dm?.domain_id || "当前域");
      return;
    }

    const mentions = [...(state.pinnedMentions || [])];
    state.pinnedMentions = [];
    renderCopilotContext();
    const linkedDisplay = [];
    if (state.linkActiveFile && (state.domSubView === "task" || state.domSubView === "deliverable" || state.activeNav === "deliverables" || state.activeNav === "journal") && state.activeFile) {
      linkedDisplay.push(state.activeFile);
    }
    mentions.forEach((m) => { if (!linkedDisplay.includes(m.rel_path)) linkedDisplay.push(m.rel_path); });

    let effPrompt = rawTxt;
    if (mentions.length) {
      const mNote = mentions.map((m) => `- @${m.short_path} (数据卷相对路径: \`${m.rel_path}\`)`).join("\n");
      effPrompt = `${rawTxt}\n\n[用户显式 @引用文件]\n${mNote}`;
    }

    const isViewingSid = (!state.sessionId || sid === state.sessionId);
    if (isViewingSid) {
      runInfo.userEl = appendChatBubble("user", rawTxt, linkedDisplay);
    } else {
      const detachedUser = document.createElement("div");
      detachedUser.className = "msg msg-user";
      const ub = document.createElement("div");
      ub.textContent = rawTxt;
      detachedUser.appendChild(ub);
      runInfo.userEl = detachedUser;
    }
    bubble = createStreamingAssistantBubble({ userPromptForRetry: rawTxt, attachToDom: isViewingSid });
    runInfo.bubble = bubble;

    const hdrs = { "Content-Type": "application/json", "X-Gewu-CSRF": CSRF };
    const adm = ($("admin-token")?.value || "").trim();
    if (adm) hdrs["X-Gewu-Admin-Token"] = adm;
    const resp = await fetch("/api/harness/turn-stream", {
      method: "POST",
      credentials: "same-origin",
      signal: ctrl.signal,
      headers: hdrs,
      body: JSON.stringify({
        session_id: sid,
        engine: state.engine,
        prompt: effPrompt,
        active_file: (state.domSubView === "task" || state.domSubView === "deliverable" || state.activeNav === "deliverables" || state.activeNav === "journal") ? state.activeFile : "",
        model: state.selectedModel,
        thinking: state.selectedThinking,
        permission_mode: state.permissionMode,
        link_active_file: state.linkActiveFile,
        selection_text: state.selectionText,
        domain_context: buildActiveDomainContext(),
      }),
    });
    if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);
    const reader = resp.body.getReader();
    const dec = new TextDecoder("utf-8");
    let buf = "";
    const handleChunk = (ev) => {
      if (!ev || !ev.type) return;
      if (ev.type === "meta") {
        bubble.setMeta(ev);
        if (sid === state.sessionId && ev.scope && ev.scope !== state.sessionScope) {
          state.sessionScope = ev.scope;
        }
      }
      else if (ev.type === "reasoning_delta") bubble.appendReasoning(ev.delta || "");
      else if (ev.type === "text_delta") bubble.appendText(ev.delta || "");
      else if (ev.type === "tool_call") bubble.upsertTool(ev.tool);
      else if (ev.type === "subagent_status" && sid === state.sessionId) {
        updateSubagentStatusInDom(ev.child_session_id, ev.status, ev.title);
      }
      else if (ev.type === "tool_activity") bubble.addTool(ev.tool || "tool", ev.status || "", ev.ok !== false);
      else if (ev.type === "escalation_card") bubble.addEscalation(ev.data || {});
      else if (ev.type === "error") donePayload = { ok: false, reply: `错误：${ev.message || ev.error_code}` };
      else if (ev.type === "done") donePayload = ev;
    };
    const parseSseFrame = (frame) => {
      frame.split("\n").forEach((ln) => {
        if (ln.startsWith("data:")) {
          try { handleChunk(JSON.parse(ln.slice(5).trim())); } catch (_) {}
        }
      });
    };
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true }).replace(/\r\n/g, "\n");
      const parts = buf.split("\n\n");
      buf = parts.pop() || "";
      parts.forEach(parseSseFrame);
    }
    buf += dec.decode().replace(/\r\n/g, "\n");
    if (buf.trim()) parseSseFrame(buf);

    if (sid === state.sessionId || bubble?.el?.isConnected) {
      if (donePayload && donePayload.cleared) {
        $("chat-stream").innerHTML = "";
        updateUsageBadge(null);
        renderEmptyChatHint();
      } else {
        bubble.finalize(donePayload || {});
      }
      if (!state.sessionId && sid) state.sessionId = sid;
      if (donePayload?.usage) updateUsageBadge(donePayload.usage);
      await refreshSessionListBar(state.sessionDomain, state.sessionScope);
    } else {
      bubble.finalize(donePayload || {});
    }
    const changed = Array.isArray(donePayload?.changed_files) ? donePayload.changed_files : [];
    if (changed.length) {
      if ((state.domSubView === "deliverable" || state.domSubView === "task" || state.activeNav === "deliverables" || state.activeNav === "journal") && state.activeFile && changed.includes(state.activeFile)) {
        await syncActiveFileFromDisk(state.activeFile);
      }
      await loadVaultTree();
      if ((state.domSubView === "task" || state.domSubView === "detail") && state.selectedDomainId) {
        await loadDomainDetail(state.selectedDomainId);
      }
    }
  } catch (err) {
    if (bubble) {
      const isAbort = err && err.name === "AbortError";
      const partial = (typeof bubble.getText === "function" ? bubble.getText() : "") || "";
      const abortReply = partial ? `${partial}\n\n*(已由用户停止当前生成)*` : "（已由用户停止当前生成）";
      bubble.finalize({ reply: isAbort ? abortReply : (partial ? `${partial}\n\n*(流式请求异常：${err?.message || err})*` : `流式请求异常：${err?.message || err}`) });
    }
  } finally {
    if (state.activeRunsBySid.get(sid) === runInfo) {
      state.activeRunsBySid.delete(sid);
    }
    syncChatBusyForCurrentSession();
    const q = getSessionQueue(sid);
    if (runInfo.stoppedByUser) {
      if (q.items.length > 0) {
        q.paused = true;
        if (sid === state.sessionId) renderQueueBar();
      }
    } else if (q.items.length > 0 && sid === state.sessionId && !q.paused) {
      const nextMsg = q.items.shift();
      renderQueueBar();
      setTimeout(() => { if (state.sessionId === sid) sendChatTurn(nextMsg); }, 80);
    }
    loadTasksCenter({ silent: true });
  }
}

function updateSubagentStatusInDom(childOcId, status, title = "") {
  if (!childOcId) return;
  const st = String(status || "running").toLowerCase();
  if (st === "running") {
    const hit = state.runningSubagents.find((x) => x.child_session_id === childOcId);
    if (!hit) state.runningSubagents.push({ child_session_id: childOcId, description: title || "", status: "running" });
    else hit.status = "running";
  } else {
    state.runningSubagents = state.runningSubagents.filter((x) => x.child_session_id !== childOcId);
  }
  updateLiveConnectionPill();
  document.querySelectorAll(`[data-child-oc="${CSS.escape(childOcId)}"] [data-subagent-badge]`).forEach((bdg) => {
    bdg.classList.remove("run", "ok", "err");
    if (st === "running") { bdg.classList.add("run"); bdg.textContent = "⏳ 运行中…"; }
    else if (st === "completed") { bdg.classList.add("ok"); bdg.textContent = "✓ 已完成"; }
    else { bdg.classList.add("err"); bdg.textContent = `✕ ${st}`; }
  });
}

async function syncActiveFileFromDisk(relPath) {
  if (!relPath || relPath !== state.activeFile) return;
  if (relPath.startsWith("工作日志/") && typeof ctx.handleJournalExternalChange === "function") {
    await ctx.handleJournalExternalChange({ rel_path: relPath, force_notify: true });
    return;
  }
  const ed = getActiveDocEl("studio-editor");
  if (!ed) return;
  const fresh = await apiGet(`/api/cards/read?path=${encodeURIComponent(relPath)}`);
  if (!fresh.ok) return;
  if (fresh.content === ed.value && fresh.sha16 === state.activeFileSha16) return;
  if (ed.value === state.lastSavedText) {
    ed.value = fresh.content;
    state.lastSavedText = fresh.content;
    state.activeFileSha16 = fresh.sha16 || state.activeFileSha16;
    applyStudioView();
    showToast("当前文档已实时热同步最新版本", 2200);
  } else {
    state.pendingRemoteText = fresh.content;
    getActiveDocEl("diff-merge-bar")?.classList.remove("hidden");
  }
}


  const _api = { appendChatBubble, applyComposerPopupItem, attachDomainPatchCards, buildActiveDomainContext, buildHumanDiffRows, clearEmptyChatHint, closeComposerPopup, createStreamingAssistantBubble, createThinkDetails, deleteCurrentCopilotSession, ensureChatJumpButton, ensureChatSession, extractDomainPatches, formatAssistantFooterHtml, formatDurationMs, getSessionQueue, handleComposerInputAutocomplete, isSessionBusy, loadAndRenderSessionHistory, maybeScrollChatToBottom, openSubagentTraceModal, openToolFilePathInReader, refreshSessionListBar, renderComposerPopup, renderEmptyChatHint, renderHistoryItemsIntoContainer, renderQueueBar, renderSubagentWakeupElement, renderToolCardElement, sendChatTurn, setChatBusy, syncActiveFileFromDisk, syncChatBusyForCurrentSession, syncCopilotSessionForTask, syncCopilotTaskChip, updateComposerPopupActive, updateLiveConnectionPill, updateSubagentStatusInDom, updateUsageBadge, upsertToolCard };
  Object.assign(ctx, _api);
  ctx["_ready_copilot_chat"] = true;
  return _api;
}
