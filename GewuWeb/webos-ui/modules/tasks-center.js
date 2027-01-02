// GewuWeb ES Module: tasks-center.js (lazy · zero-build native ESM)
export function mount(ctx) {
  const { $, ENGINE_SHORT_NAMES, state } = ctx;
  const apiGet = (...a) => ctx.apiGet(...a);
  const apiPost = (...a) => ctx.apiPost(...a);
  const discardEphemeralIfUntouched = (...a) => ctx.discardEphemeralIfUntouched(...a);
  const domainIcon = (...a) => ctx.domainIcon(...a);
  const escapeHtml = (...a) => ctx.escapeHtml(...a);
  const getSessionQueue = (...a) => ctx.getSessionQueue(...a);
  const loadDomainDetail = (...a) => ctx.loadDomainDetail(...a);
  const loadDomainsOverview = (...a) => ctx.loadDomainsOverview(...a);
  const loadVaultTree = (...a) => ctx.loadVaultTree(...a);
  const openBatchDeleteChoiceModal = (...a) => ctx.openBatchDeleteChoiceModal(...a);
  const openDeleteTaskModal = (...a) => ctx.openDeleteTaskModal(...a);
  const openTaskSideQuest = (...a) => ctx.openTaskSideQuest(...a);
  const refreshSessionListBar = (...a) => ctx.refreshSessionListBar(...a);
  const renderEmptyChatHint = (...a) => ctx.renderEmptyChatHint(...a);
  const renderQueueBar = (...a) => ctx.renderQueueBar(...a);
  const sendChatTurn = (...a) => ctx.sendChatTurn(...a);
  const showToast = (...a) => ctx.showToast(...a);
  const switchNav = (...a) => ctx.switchNav(...a);
  const syncChatBusyForCurrentSession = (...a) => ctx.syncChatBusyForCurrentSession(...a);
  const syncCopilotSessionForTask = (...a) => ctx.syncCopilotSessionForTask(...a);
  const syncCopilotTaskChip = (...a) => ctx.syncCopilotTaskChip(...a);
  const toggleCopilot = (...a) => ctx.toggleCopilot(...a);
  const uiConfirm = (...a) => ctx.uiConfirm(...a);
  const updateUsageBadge = (...a) => ctx.updateUsageBadge(...a);

// ================= New Task Dual-Mode Modal (1 Task <-> 1 Session) =================

function setNewTaskModalMode(mode) {
  const m = mode === "standing" ? "standing" : "oneshot";
  state.newTaskMode = m;
  $("nt-mode-oneshot")?.classList.toggle("active", m === "oneshot");
  $("nt-mode-standing")?.classList.toggle("active", m === "standing");
  $("nt-oneshot-opts")?.classList.toggle("hidden", m !== "oneshot");
  $("nt-standing-opts")?.classList.toggle("hidden", m !== "standing");
}

let _ntModalBound = false;
function openNewTaskModal(preferDomainId = "") {
  if (!_ntModalBound) { _ntModalBound = true; bindNewTaskModalEvents(); }
  const modal = $("modal-new-task");
  if (!modal) return;
  const domSel = $("nt-domain");
  if (domSel) {
    const doms = (state.domOverview && state.domOverview.length)
      ? state.domOverview
      : (state.domains && state.domains.length ? state.domains : [{ domain_id: "GewuResearch", title: "格物深研知识工程" }]);
    domSel.innerHTML = "";
    doms.forEach((d) => {
      const did = d.domain_id || d.id;
      if (!did) return;
      domSel.add(new Option(`${d.title || did} (${did})`, did));
    });
    const defDom = preferDomainId || state.activeTaskDomain || state.selectedDomainId || doms[0]?.domain_id || "GewuResearch";
    if ([...domSel.options].some((o) => o.value === defDom)) domSel.value = defDom;
  }
  if ($("nt-title")) $("nt-title").value = "";
  if ($("nt-first-prompt")) $("nt-first-prompt").value = "";
  if ($("nt-allow-bg")) $("nt-allow-bg").checked = false;
  if ($("nt-sched-enabled")) $("nt-sched-enabled").checked = true;
  if ($("nt-tk-enabled")) $("nt-tk-enabled").checked = false;
  setNewTaskModalMode("oneshot");
  modal.classList.remove("hidden");
  setTimeout(() => $("nt-title")?.focus(), 40);
}

function closeNewTaskModal() {
  $("modal-new-task")?.classList.add("hidden");
}

function bindNewTaskModalEvents() {
  const modal = $("modal-new-task");
  if (!modal) return;
  $("btn-close-new-task").onclick = closeNewTaskModal;
  $("btn-nt-cancel").onclick = closeNewTaskModal;
  modal.onclick = (e) => { if (e.target === modal) closeNewTaskModal(); };
  $("nt-mode-oneshot").onclick = () => setNewTaskModalMode("oneshot");
  $("nt-mode-standing").onclick = () => setNewTaskModalMode("standing");
  const schedModeSel = $("nt-sched-mode");
  if (schedModeSel) {
    schedModeSel.onchange = () => {
      const isCron = schedModeSel.value === "cron";
      $("nt-sched-iv-wrap")?.classList.toggle("hidden", isCron);
      $("nt-sched-cron-wrap")?.classList.toggle("hidden", !isCron);
    };
  }
  $("btn-nt-submit").onclick = async () => {
    const domId = $("nt-domain")?.value || "GewuResearch";
    const title = ($("nt-title")?.value || "").trim();
    const firstPrompt = ($("nt-first-prompt")?.value || "").trim();
    const isStanding = state.newTaskMode === "standing";
    const payload = {
      domain_id: domId,
      title,
      task_mode: isStanding ? "standing" : "oneshot",
      allow_background: isStanding ? true : Boolean($("nt-allow-bg")?.checked),
      commit_immediately: true,
      engine: state.engine,
      bind_session: true,
    };
    if (isStanding) {
      payload.schedule = {
        enabled: Boolean($("nt-sched-enabled")?.checked),
        mode: $("nt-sched-mode")?.value || "interval",
        interval_min: Number($("nt-sched-interval")?.value || 60),
        cron_expr: ($("nt-sched-cron")?.value || "0 9 * * *").trim(),
        prompt: firstPrompt,
      };
      const allSrcDoms = (state.domOverview || []).map((d) => d.domain_id).filter((id) => id && id !== domId);
      payload.ticket_trigger = {
        enabled: Boolean($("nt-tk-enabled")?.checked),
        allowed_types: ["PROC", "DLV", "MSG"],
        source_mode: $("nt-tk-srcmode")?.value || "human_only",
        allowed_source_domains: $("nt-tk-srcmode")?.value === "allow_domains" ? allSrcDoms : [],
        action_mode: $("nt-tk-actmode")?.value || "reply",
        max_hops: 1,
      };
    }
    const btn = $("btn-nt-submit");
    btn.disabled = true;
    await discardEphemeralIfUntouched();
    const r = await apiPost("/api/tasks/create", payload);
    btn.disabled = false;
    if (!r || !r.ok) {
      showToast(r?.message || r?.error_code || "新建任务失败", 3500);
      return;
    }
    closeNewTaskModal();
    state.ephemeralTask = null;
    state.activeTaskDomain = r.domain_id;
    state.activeTaskScope = r.scope;
    state.activeTaskTitle = r.title || r.scope;
    state.selectedTaskCenterKey = `${r.domain_id}:${r.scope}`;
    if (r.session_id) {
      state.sessionId = r.session_id;
      state.sessionDomain = r.domain_id;
      state.sessionScope = r.scope;
    }
    if ($("chat-stream")) {
      $("chat-stream").innerHTML = "";
      renderEmptyChatHint();
    }
    updateUsageBadge(null);
    if (!state.copilotOpen && typeof toggleCopilot === "function") toggleCopilot(true);
    await Promise.allSettled([
      refreshSessionListBar(r.domain_id, r.scope),
      loadTasksCenter({ silent: true }),
      loadVaultTree(),
      loadDomainsOverview(r.domain_id),
    ]);
    if (state.activeNav === "domains") {
      await openTaskSideQuest(r.domain_id, r.scope, r.title || r.scope, { topic: r.scope, skipDiscard: true });
    }
    showToast(`已创建${isStanding ? "常驻" : "一次性"}任务「${r.title || r.scope}」`, 2400);
    if (firstPrompt && !isStanding) {
      sendChatTurn(firstPrompt);
    } else if (firstPrompt && isStanding && !payload.schedule?.enabled) {
      sendChatTurn(firstPrompt);
    } else {
      $("chat-input")?.focus();
    }
  };
}

// ================= Task Center (Primary Nav: Tasks · Dual-Layer State Machine) =================

const _TASK_STATUS_META = {
  running_fg: { label: "前台运行中", cls: "st-running_fg", pulse: true },
  running_bg: { label: "后台运行中", cls: "st-running_bg", pulse: true },
  running: { label: "运行中", cls: "st-running", pulse: true },
  scheduled: { label: "定时值守", cls: "st-scheduled", pulse: false },
  listening: { label: "工单监听", cls: "st-listening", pulse: false },
  completed: { label: "✓ 已完成", cls: "st-completed", pulse: false },
  paused: { label: "⏸ 已暂停", cls: "st-paused", pulse: false },
  archived: { label: "📦 已归档", cls: "st-archived", pulse: false },
  error: { label: "异常待介入", cls: "st-error", pulse: false },
  watchdog_halted: { label: "Watchdog熔断", cls: "st-watchdog_halted", pulse: false },
  idle: { label: "空闲", cls: "st-idle", pulse: false },
};

async function runTaskLifecycleAction(domain, scope, action, { title = "" } = {}) {
  const r = await apiPost("/api/tasks/lifecycle", { domain, scope, action, title });
  if (!r || !r.ok) {
    showToast(r?.message || r?.error_code || "更新任务状态失败", 3200);
    return false;
  }
  const labels = {
    archive: "已归档任务（已关闭后台自动化，保留文件与对话）",
    restore: "已恢复任务至进行中列表",
    complete: "已标记任务为完成（可一键归档）",
    pause: "已暂停常驻任务自动触发",
    resume: "已恢复常驻任务值守",
  };
  showToast(labels[action] || "任务状态已更新", 2300);
  syncCopilotTaskChip();
  await Promise.allSettled([
    loadTasksCenter({ silent: true }),
    loadVaultTree(),
    loadDomainsOverview(domain),
    ...(state.domSubView === "detail" && state.selectedDomainId === domain ? [loadDomainDetail(domain)] : []),
  ]);
  return true;
}

let _tasksCenterReqSeq = 0;

async function loadTasksCenter({ silent = false } = {}) {
  const seq = ++_tasksCenterReqSeq;
  try {
    const [d, sRes] = await Promise.all([
      apiGet("/api/tasks/runs?include_archived=1"),
      apiGet("/api/harness/sessions?all=1"),
    ]);
    if (seq !== _tasksCenterReqSeq) return;
    if (!d || !d.ok) {
      if (!silent) showToast(d?.message || "加载实时任务失败");
      return;
    }
    state.tasksCenterItems = d.tasks || [];
    state.tasksCenterCounts = d.counts || {};
    if (sRes && sRes.ok) {
      state.allConversations = sRes.sessions || [];
      state.runningSessionsCount = Number(sRes.running_sessions_count || 0);
    }
    const runTaskItems = (state.tasksCenterItems || []).filter((t) => Boolean(t.is_running || t.status === "running"));
    const runningTaskSids = new Set(runTaskItems.map((t) => t.session_id).filter(Boolean));
    const extraRunConvs = (state.allConversations || []).filter(
      (s) => Boolean(s.is_busy || state.activeRunsBySid.has(s.session_id)) && !runningTaskSids.has(s.session_id)
    ).length;
    const liveBadgeCnt = runTaskItems.length + extraRunConvs;
    const archCnt = Number(d.counts?.archived || 0);
    const compCnt = Number(d.counts?.completed || 0);
    const sessTotal = (state.allConversations || []).length;
    const bdg = $("badge-tasks-running");
    if (bdg) {
      bdg.textContent = String(liveBadgeCnt);
      bdg.classList.toggle("hidden", liveBadgeCnt === 0);
    }
    const archBdg = $("badge-tasks-archived");
    if (archBdg) archBdg.textContent = archCnt > 0 ? `(${archCnt})` : "";
    const sessBdg = $("badge-tasks-sessions");
    if (sessBdg) sessBdg.textContent = sessTotal > 0 ? `(${sessTotal})` : "";
    const batchBtn = $("btn-tasks-batch-archive");
    if (batchBtn) batchBtn.classList.toggle("hidden", compCnt === 0 || state.tasksCenterFilter === "sessions");
    syncCopilotTaskChip();
    if (state.activeNav === "tasks") {
      renderTasksCenter();
    }
  } catch (_err) {
    if (!silent) showToast("加载实时任务失败");
  }
}

function openLiveSessionsView() {
  state.tasksCenterFilter = "sessions";
  if (state.tasksSelectedKeys instanceof Set) state.tasksSelectedKeys.clear();
  document.querySelectorAll(".tasks-filter-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tasksFilter === "sessions");
  });
  switchNav("tasks");
}

// ================= Batch Selection, Select-All, Batch Delete & Clear =================

let _lastCheckedIdx = -1;
let _batchBusy = false;

function _ensureSelectedSet() {
  if (!(state.tasksSelectedKeys instanceof Set)) state.tasksSelectedKeys = new Set();
  return state.tasksSelectedKeys;
}

function _entryBatchKey(kind, item) {
  return kind === "session" ? `session:${item.session_id}` : `task:${item.task_key || `${item.domain}:${item.scope}`}`;
}

function _pruneSelectedKeys(visibleKeys) {
  const sel = _ensureSelectedSet();
  const valid = new Set(visibleKeys);
  for (const k of [...sel]) {
    if (!valid.has(k)) sel.delete(k);
  }
  return sel;
}

function _toggleEntrySelection(visibleEntries, idx, checked, shiftKey = false) {
  const sel = _ensureSelectedSet();
  const ent = visibleEntries[idx];
  if (!ent) return;
  if (shiftKey && _lastCheckedIdx >= 0 && _lastCheckedIdx < visibleEntries.length) {
    const lo = Math.min(_lastCheckedIdx, idx);
    const hi = Math.max(_lastCheckedIdx, idx);
    for (let i = lo; i <= hi; i += 1) {
      const k = _entryBatchKey(visibleEntries[i].kind, visibleEntries[i].item);
      if (checked) sel.add(k);
      else sel.delete(k);
    }
  } else {
    const k = _entryBatchKey(ent.kind, ent.item);
    if (checked) sel.add(k);
    else sel.delete(k);
  }
  _lastCheckedIdx = idx;
  if (state.tasksCenterFilter === "sessions") renderConversationsCenter();
  else renderTasksCenter();
}

async function _abortSessionIfRunning(sid) {
  if (!sid) return;
  if (state.activeRunsBySid.has(sid)) {
    const runInfo = state.activeRunsBySid.get(sid);
    if (runInfo) {
      runInfo.stoppedByUser = true;
      try { runInfo.ctrl.abort(); } catch (_) {}
    }
    state.activeRunsBySid.delete(sid);
    syncChatBusyForCurrentSession();
  }
}

async function _batchClearEntries(entries) {
  if (_batchBusy || !entries.length) return;
  const targets = [];
  const seenSid = new Set();
  entries.forEach((ent) => {
    const sid = ent.kind === "session" ? ent.item.session_id : ent.item.session_id;
    if (sid && !seenSid.has(sid)) {
      seenSid.add(sid);
      targets.push({ sid, isBusy: Boolean(ent.item.is_busy || ent.item.is_running || state.activeRunsBySid.has(sid)) });
    }
  });
  if (!targets.length) {
    showToast("所选项目中暂无可清空的对话上下文", 2200);
    return;
  }
  const confirmed = await uiConfirm({
    title: "批量清空对话上下文",
    description: `确定清空所选 ${targets.length} 个对话的聊天记录？清空后将重置上下文（保留对话项与任务文件）。`,
    confirmText: `清空 (${targets.length})`,
    danger: true,
  });
  if (!confirmed) return;

  _batchBusy = true;
  let okCnt = 0;
  let failCnt = 0;
  try {
    for (const t of targets) {
      if (t.isBusy) {
        await _abortSessionIfRunning(t.sid);
        await apiPost("/api/harness/interrupt", { session_id: t.sid }).catch(() => {});
      }
      const r = await apiPost("/api/harness/clear", { session_id: t.sid });
      if (r && r.ok) {
        okCnt += 1;
        if (state.queuesBySid.has(t.sid)) {
          state.queuesBySid.delete(t.sid);
          renderQueueBar();
        }
        if (state.sessionId === t.sid) {
          if ($("chat-stream")) {
            $("chat-stream").innerHTML = "";
            renderEmptyChatHint();
          }
          updateUsageBadge(null);
        }
      } else {
        failCnt += 1;
      }
    }
  } finally {
    _batchBusy = false;
  }
  _ensureSelectedSet().clear();
  _lastCheckedIdx = -1;
  showToast(failCnt > 0 ? `已清空 ${okCnt} 个对话上下文，${failCnt} 个失败` : `已清空 ${okCnt} 个对话上下文`, 2600);
  await loadTasksCenter({ silent: true });
}

async function _executeBatchDelete(entries, { deleteVolumeData = false } = {}) {
  if (_batchBusy || !entries.length) return;
  _batchBusy = true;
  let okTasks = 0;
  let okConvs = 0;
  let failCnt = 0;
  let firstErr = "";
  let clearedCurrentChat = false;
  try {
    for (const ent of entries) {
      if (ent.kind === "session") {
        const s = ent.item;
        const sid = s.session_id;
        if (!sid) continue;
        if (s.is_busy || state.activeRunsBySid.has(sid)) {
          await _abortSessionIfRunning(sid);
          await apiPost("/api/harness/interrupt", { session_id: sid }).catch(() => {});
        }
        const r = await apiPost("/api/harness/sessions", { delete_session_id: sid });
        if (r && r.ok) {
          okConvs += 1;
          if (state.queuesBySid.has(sid)) {
            state.queuesBySid.delete(sid);
            renderQueueBar();
          }
          if (state.sessionId === sid) {
            state.sessionId = "";
            clearedCurrentChat = true;
          }
          if (state.selectedConversationId === sid) state.selectedConversationId = "";
        } else {
          failCnt += 1;
          if (!firstErr) firstErr = r?.message || r?.error_code || "删除对话失败";
        }
      } else {
        const t = ent.item;
        if (!t.domain || !t.scope) continue;
        if (t.is_running) {
          await apiPost("/api/tasks/stop", { domain: t.domain, scope: t.scope, session_id: t.session_id || "" }).catch(() => {});
        }
        const r = await apiPost("/api/tasks/delete", {
          domain_id: t.domain,
          scope: t.scope,
          delete_volume_data: !!deleteVolumeData,
        });
        if (r && r.ok) {
          okTasks += 1;
          if (state.ephemeralTask && state.ephemeralTask.domainId === t.domain && state.ephemeralTask.scope === t.scope) {
            state.ephemeralTask = null;
          }
          const wasActive = (state.activeTaskDomain === t.domain && state.activeTaskScope === t.scope)
            || (state.sessionDomain === t.domain && state.sessionScope === t.scope);
          if (wasActive && deleteVolumeData) {
            state.sessionId = "";
            state.sessionScope = "default";
            state.activeTaskScope = "";
            state.activeTaskTitle = "";
            clearedCurrentChat = true;
          }
          if (state.selectedTaskCenterKey === t.task_key) state.selectedTaskCenterKey = "";
        } else {
          failCnt += 1;
          if (!firstErr) firstErr = r?.message || r?.error_code || "删除任务失败";
        }
      }
    }
  } finally {
    _batchBusy = false;
  }

  if (clearedCurrentChat) {
    if ($("chat-stream")) {
      $("chat-stream").innerHTML = "";
      renderEmptyChatHint();
    }
    updateUsageBadge(null);
    syncCopilotTaskChip();
  }
  _ensureSelectedSet().clear();
  _lastCheckedIdx = -1;

  const parts = [];
  if (okTasks > 0) parts.push(`${deleteVolumeData ? "彻底删除" : "归档"} ${okTasks} 个任务`);
  if (okConvs > 0) parts.push(`删除 ${okConvs} 个对话`);
  if (failCnt > 0) parts.push(`${failCnt} 项跳过/失败${firstErr ? `（${firstErr}）` : ""}`);
  showToast(parts.length ? `批量完成：${parts.join("，")}` : "未执行任何删除", failCnt > 0 ? 4200 : 2600);

  await Promise.allSettled([
    loadTasksCenter({ silent: true }),
    loadVaultTree(),
    loadDomainsOverview(),
  ]);
}

async function _promptBatchDelete(entries, { isClearAll = false, isArchivedTab = false, isSessionsTab = false } = {}) {
  if (!entries.length) return;
  const taskItems = entries.filter((e) => e.kind === "task");
  const convItems = entries.filter((e) => e.kind === "session");

  if (!taskItems.length) {
    const busyCnt = convItems.filter((e) => Boolean(e.item.is_busy || state.activeRunsBySid.has(e.item.session_id))).length;
    const confirmed = await uiConfirm({
      title: isClearAll ? "清空全部对话" : "批量删除对话",
      description: `确定删除${isClearAll ? "全部" : "所选"} ${convItems.length} 个对话${busyCnt > 0 ? `（含 ${busyCnt} 个正在生成中，将先停止）` : ""}？删除后对话历史不可恢复（已落盘的任务交付物不受影响）。`,
      confirmText: isClearAll ? `清空全部 (${convItems.length})` : `删除 (${convItems.length})`,
      danger: true,
    });
    if (!confirmed) return;
    await _executeBatchDelete(convItems, { deleteVolumeData: false });
    return;
  }

  const runningCnt = taskItems.filter((e) => Boolean(e.item.is_running)).length
    + convItems.filter((e) => Boolean(e.item.is_busy || state.activeRunsBySid.has(e.item.session_id))).length;
  const scopeLabel = isClearAll ? "当前列表全部" : "所选";
  const countDesc = [
    taskItems.length ? `<strong>${taskItems.length}</strong> 个任务` : "",
    convItems.length ? `<strong>${convItems.length}</strong> 个对话` : "",
  ].filter(Boolean).join(" 与 ");

  openBatchDeleteChoiceModal({
    title: isClearAll ? (isArchivedTab ? "清空已归档任务" : "清空当前列表") : "批量归档或删除",
    descHtml: `即将处理${scopeLabel} ${countDesc}${runningCnt > 0 ? `（含 ${runningCnt} 项运行中，将先自动停止）` : ""}。${isArchivedTab ? "<div class='muted-sm' style='margin-top:4px'>这些任务已在「已归档」中，确认后将物理删除其数据卷目录与会话（受保护的系统工单作用域会自动跳过）。</div>" : ""}`,
    showArchive: !isArchivedTab,
    archiveLabel: convItems.length
      ? `📦 归档任务(${taskItems.length})并删对话(${convItems.length})`
      : `📦 批量归档 (${taskItems.length})`,
    purgeLabel: `🗑 彻底删除 (${entries.length}，含数据卷)`,
    onChoose: async (deleteVolumeData) => {
      await _executeBatchDelete(entries, { deleteVolumeData });
    },
  });
}

function renderTasksBatchBar(visibleEntries, { isSessionsTab = false, isArchivedTab = false } = {}) {
  const bar = $("tasks-batch-bar");
  if (!bar) return;
  if (!visibleEntries.length) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    _ensureSelectedSet().clear();
    return;
  }
  const visibleKeys = visibleEntries.map((e) => _entryBatchKey(e.kind, e.item));
  const sel = _pruneSelectedKeys(visibleKeys);
  const total = visibleEntries.length;
  const selectedEntries = visibleEntries.filter((e) => sel.has(_entryBatchKey(e.kind, e.item)));
  const selCnt = selectedEntries.length;
  const allSelected = selCnt > 0 && selCnt === total;
  const partialSelected = selCnt > 0 && selCnt < total;
  const clearableSelCnt = selectedEntries.filter((e) => Boolean(e.item?.session_id)).length;

  bar.classList.remove("hidden");
  bar.innerHTML = `
    <div class="tasks-batch-left">
      <label class="tasks-select-all-lbl">
        <input id="chk-tasks-select-all" type="checkbox" ${allSelected ? "checked" : ""} />
        <span>全选</span>
      </label>
      <span class="muted-sm">已选 <strong>${selCnt}</strong> / ${total}</span>
      ${selCnt > 0 ? `<button id="btn-batch-unselect" type="button" class="btn btn-xs">取消选择</button>` : ""}
    </div>
    <div class="btn-group tasks-batch-right" style="gap:6px;flex-wrap:wrap">
      ${isSessionsTab ? `
        <button id="btn-batch-clear-sel" type="button" class="btn btn-xs"${clearableSelCnt === 0 ? " disabled" : ""} title="清空所选对话的聊天记录（保留对话项）">🧹 批量清空${clearableSelCnt > 0 ? ` (${clearableSelCnt})` : ""}</button>
        <button id="btn-batch-del-sel" type="button" class="btn btn-xs btn-danger"${selCnt === 0 ? " disabled" : ""} title="删除所选对话">🗑 批量删除${selCnt > 0 ? ` (${selCnt})` : ""}</button>
        <button id="btn-batch-wipe-all" type="button" class="btn btn-xs btn-ghost-danger" title="删除当前全部 ${total} 个对话">💥 清空全部</button>
      ` : `
        ${clearableSelCnt > 0 ? `<button id="btn-batch-clear-sel" type="button" class="btn btn-xs" title="清空所选项目的对话上下文（保留任务文件）">🧹 清空对话 (${clearableSelCnt})</button>` : ""}
        <button id="btn-batch-del-sel" type="button" class="btn btn-xs btn-danger"${selCnt === 0 ? " disabled" : ""} title="批量归档或删除所选项目">🗑 批量删除${selCnt > 0 ? ` (${selCnt})` : ""}</button>
        <button id="btn-batch-wipe-all" type="button" class="btn btn-xs btn-ghost-danger" title="清空当前列表中全部 ${total} 项">${isArchivedTab ? "💥 清空已归档" : "💥 一键清空"}</button>
      `}
    </div>
  `;

  const chkAll = bar.querySelector("#chk-tasks-select-all");
  if (chkAll) {
    chkAll.indeterminate = partialSelected;
    chkAll.onchange = () => {
      if (chkAll.checked) visibleKeys.forEach((k) => sel.add(k));
      else sel.clear();
      _lastCheckedIdx = -1;
      if (isSessionsTab) renderConversationsCenter();
      else renderTasksCenter();
    };
  }
  const btnUnsel = bar.querySelector("#btn-batch-unselect");
  if (btnUnsel) {
    btnUnsel.onclick = () => {
      sel.clear();
      _lastCheckedIdx = -1;
      if (isSessionsTab) renderConversationsCenter();
      else renderTasksCenter();
    };
  }
  const btnClr = bar.querySelector("#btn-batch-clear-sel");
  if (btnClr) btnClr.onclick = () => _batchClearEntries(selectedEntries);
  const btnDel = bar.querySelector("#btn-batch-del-sel");
  if (btnDel) btnDel.onclick = () => _promptBatchDelete(selectedEntries, { isClearAll: false, isArchivedTab, isSessionsTab });
  const btnWipe = bar.querySelector("#btn-batch-wipe-all");
  if (btnWipe) btnWipe.onclick = () => _promptBatchDelete(visibleEntries, { isClearAll: true, isArchivedTab, isSessionsTab });
}

function _formatConvTitle(s) {
  const rawT = String(s.title || "").replace(/^Gewu WebOS\s*·\s*[A-Za-z0-9_-]+\//, "").trim();
  const isFree = !s.scope || s.scope === "default" || s.scope === "0000-default";
  if (rawT && rawT !== s.scope && rawT !== "default") return rawT;
  if (s.last_prompt) return s.last_prompt.slice(0, 32);
  return isFree ? "随手对话" : s.scope;
}

async function _deleteConversationFromCenter(s) {
  const sid = s.session_id;
  if (!sid) return;
  const label = _formatConvTitle(s);
  const confirmed = await uiConfirm({
    title: "删除对话",
    description: `确定删除对话「${label}」？删除后该对话历史将被清除（已落盘的任务交付物不受影响）。`,
    confirmText: "删除对话",
    danger: true,
  });
  if (!confirmed) return;
  if (state.activeRunsBySid.has(sid)) {
    const runInfo = state.activeRunsBySid.get(sid);
    if (runInfo) {
      runInfo.stoppedByUser = true;
      try { runInfo.ctrl.abort(); } catch (_) {}
    }
    state.activeRunsBySid.delete(sid);
    syncChatBusyForCurrentSession();
  }
  const r = await apiPost("/api/harness/sessions", { delete_session_id: sid });
  if (!r || !r.ok) {
    showToast(r?.message || "删除对话失败", 3000);
    return;
  }
  if (state.queuesBySid.has(sid)) {
    state.queuesBySid.delete(sid);
    renderQueueBar();
  }
  if (state.sessionId === sid) {
    state.sessionId = "";
    if ($("chat-stream")) {
      $("chat-stream").innerHTML = "";
      renderEmptyChatHint();
    }
    updateUsageBadge(null);
  }
  if (state.selectedConversationId === sid) state.selectedConversationId = "";
  showToast(`已删除对话「${label}」`, 2000);
  await loadTasksCenter({ silent: true });
}

async function _clearConversationFromCenter(s) {
  const sid = s.session_id;
  if (!sid) return;
  const r = await apiPost("/api/harness/clear", { session_id: sid });
  if (!r || !r.ok) {
    showToast(r?.message || "清空对话失败", 2600);
    return;
  }
  if (state.sessionId === sid) {
    if ($("chat-stream")) {
      $("chat-stream").innerHTML = "";
      renderEmptyChatHint();
    }
    updateUsageBadge(null);
  }
  showToast("已清空该对话上下文", 2000);
  await loadTasksCenter({ silent: true });
}

async function _updateConversationMeta(s, patch, toastMsg = "") {
  const sid = s?.session_id;
  if (!sid) return false;
  const r = await apiPost("/api/harness/sessions", { update_session_id: sid, ...patch });
  if (!r || !r.ok) {
    showToast(r?.message || "更新对话属性失败", 2800);
    return false;
  }
  if (toastMsg) showToast(toastMsg, 1800);
  await loadTasksCenter({ silent: true });
  syncCopilotTaskChip();
  return true;
}

async function _openConversationInCopilot(s) {
  if (!s || !s.session_id) return;
  const isFree = !s.scope || s.scope === "default" || s.scope === "0000-default";
  state.selectedCenterKind = "session";
  state.selectedConversationId = s.session_id;
  state.sessionDomain = s.domain || "GewuResearch";
  state.sessionScope = s.scope || "default";
  if (!isFree) {
    state.activeTaskDomain = s.domain;
    state.activeTaskScope = s.scope;
  }
  const sEng = String(s.engine || "").trim().toLowerCase();
  const hasPreferredEngine = Boolean(String(state.settings?.selected_engine || "").trim());
  const sEngOnline = (state.enginesList || []).some((e) => e && e.id === sEng && e.online);
  if (sEng && (!state.engine || (state.engine === "local-gateway" && !hasPreferredEngine && sEngOnline))) {
    state.engine = sEng;
    if ($("engine-select")) $("engine-select").value = sEng;
  }
  if (s.model && sEng === state.engine) {
    state.selectedModel = String(s.model).trim();
  } else {
    state.selectedModel = "";
  }
  if (typeof ctx.populateComposerPickers === "function") ctx.populateComposerPickers();
  if (typeof ctx.syncStitchSelect === "function") {
    if ($("model-select")) ctx.syncStitchSelect($("model-select"));
    if ($("thinking-select")) ctx.syncStitchSelect($("thinking-select"));
  }
  if (!state.copilotOpen && typeof toggleCopilot === "function") toggleCopilot(true);
  await syncCopilotSessionForTask(s.domain || "GewuResearch", s.scope || "default", { selectSid: s.session_id, forceReloadHistory: true });
  renderTasksCenter();
}

function _buildConversationCard(s, { selected = false, checked = false, onToggleCheck = null, onSelect = null } = {}) {
  const isBusy = Boolean(s.is_busy || state.activeRunsBySid.has(s.session_id));
  const isPinned = Boolean(s.pinned);
  const isCurrent = state.sessionId === s.session_id;
  const isFree = !s.scope || s.scope === "default" || s.scope === "0000-default";
  const isSubagent = Boolean(s.spawn_source || s.parent_session_id);
  const engLabel = ENGINE_SHORT_NAMES?.[s.engine] || s.engine || "local";
  const title = _formatConvTitle(s);
  const card = document.createElement("div");
  card.className = "task-run-card" + (selected ? " active" : "") + (checked ? " is-checked" : "");

  const tags = [];
  if (isPinned) tags.push(`<span class="task-cap-chip" style="color:var(--accent);font-weight:600">📌 已置顶</span>`);
  tags.push(`<span class="task-cap-chip">${isSubagent ? `🤖 子代理${s.spawn_source ? ` · ${escapeHtml(s.spawn_source)}` : ""}` : "💬 对话"}</span>`);
  tags.push(`<span class="task-cap-chip">⚡ ${escapeHtml(engLabel)}</span>`);
  if (s.model) tags.push(`<span class="task-cap-chip mono">${escapeHtml(String(s.model).split("/").pop())}</span>`);
  if (!isFree) tags.push(`<span class="task-cap-chip">${escapeHtml(s.domain)} / ${escapeHtml(s.scope)}</span>`);
  tags.push(`<span class="task-cap-chip">${Number(s.turn_count || 0)} 轮</span>`);
  if (isCurrent) tags.push(`<span class="task-cap-chip" style="color:var(--accent);font-weight:600">当前副驾</span>`);

  const fmtTs = (v) => (v && typeof ctx.fmtBeijingTime === "function" ? ctx.fmtBeijingTime(v) : String(v || ""));
  const preview = s.last_prompt
    ? `问：${s.last_prompt}${s.last_reply_preview ? `  →  ${s.last_reply_preview}` : ""}`
    : (s.updated_at ? `最近活跃：${fmtTs(s.updated_at)}` : "空会话，点击立即开始对话");

  const pinBtn = `<button type="button" class="btn btn-xs" data-conv-pin="1" title="${isPinned ? "取消置顶" : "置顶该对话"}">${isPinned ? "取消置顶" : "📌 置顶"}</button>`;
  const renameBtn = `<button type="button" class="btn btn-xs" data-conv-rename="1" title="重命名对话">✏️ 改名</button>`;
  const actBtns = isBusy
    ? `${pinBtn}<button type="button" class="btn btn-xs" data-conv-stop="1">■ 停止</button>`
    : `${pinBtn}${renameBtn}<button type="button" class="btn btn-xs" data-conv-clear="1" title="清空上下文">🧹 清空</button><button type="button" class="btn btn-xs" data-conv-del="1" title="删除该对话">🗑 删除</button>`;

  card.innerHTML = `
    <div class="task-run-head">
      <div class="task-run-title">
        <label class="task-card-check" title="勾选此对话（支持 Shift 连选）"><input type="checkbox" class="task-card-chk" data-batch-chk="1" ${checked ? "checked" : ""} /></label>
        <span>${isPinned ? "📌" : (isSubagent ? "🤖" : (isFree ? "💬" : (ctx.domainIconHtml ? ctx.domainIconHtml(s.domain, 16) : domainIcon(s.domain))))}</span>
        <span class="task-run-title-txt">${escapeHtml(title)}</span>
      </div>
      <div class="btn-group" style="gap:5px;flex-shrink:0;flex-wrap:wrap">
        <span class="task-status-pill ${isBusy ? "st-running" : "st-idle"}">${isBusy ? '<span class="task-pulse-dot"></span>生成中' : "空闲"}</span>
        ${actBtns}
      </div>
    </div>
    <div class="task-run-tags">${tags.join("")}</div>
    <div class="muted-sm" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(preview)}</div>
  `;

  const chkLbl = card.querySelector(".task-card-check");
  if (chkLbl) chkLbl.onclick = (ev) => ev.stopPropagation();
  const chkEl = card.querySelector("[data-batch-chk]");
  if (chkEl && typeof onToggleCheck === "function") {
    chkEl.onclick = (ev) => {
      ev.stopPropagation();
      onToggleCheck(!!chkEl.checked, !!ev.shiftKey);
    };
  }

  card.onclick = async (ev) => {
    if (ev.target.closest("button") || ev.target.closest(".task-card-check")) return;
    if (typeof onSelect === "function") onSelect(s);
    await _openConversationInCopilot(s);
  };

  const bindBtn = (sel, fn) => {
    const b = card.querySelector(sel);
    if (b) b.onclick = async (ev) => { ev.stopPropagation(); await fn(); };
  };
  bindBtn("[data-conv-pin]", () => _updateConversationMeta(s, { pinned: !isPinned }, !isPinned ? "已置顶该对话" : "已取消置顶"));
  bindBtn("[data-conv-rename]", () => {
    state.selectedCenterKind = "session";
    state.selectedConversationId = s.session_id;
    if (typeof onSelect === "function") onSelect(s);
    else renderConversationDetailPanel(s);
    setTimeout(() => {
      const inp = $("ccfg-title-input");
      if (inp) { inp.focus(); inp.select(); }
    }, 30);
  });
  bindBtn("[data-conv-stop]", async () => {
    const r = await apiPost("/api/harness/interrupt", { session_id: s.session_id });
    showToast(r?.interrupted ? "已停止该对话生成" : "已发送停止信号", 2200);
    loadTasksCenter({ silent: true });
  });
  bindBtn("[data-conv-clear]", () => _clearConversationFromCenter(s));
  bindBtn("[data-conv-del]", () => _deleteConversationFromCenter(s));
  return card;
}

function renderConversationsCenter() {
  const listEl = $("tasks-center-list");
  const sumEl = $("tasks-center-summary");
  const batchBtn = $("btn-tasks-batch-archive");
  if (batchBtn) batchBtn.classList.add("hidden");
  if (!listEl) return;
  const all = state.allConversations || [];
  const busyCnt = all.filter((s) => Boolean(s.is_busy || state.activeRunsBySid.has(s.session_id))).length;
  const subCnt = all.filter((s) => Boolean(s.spawn_source || s.parent_session_id)).length;
  if (sumEl) {
    sumEl.textContent = `全部对话 ${all.length}（生成中 ${busyCnt} · 托管子代理 ${subCnt}）· 点击卡片在右侧副驾实时查看与接管`;
  }
  if (!all.length) {
    renderTasksBatchBar([], { isSessionsTab: true });
    listEl.innerHTML = `<div class="muted-sm" style="padding:32px 16px;text-align:center">暂无活跃或历史对话，点击上方「＋ 新建对话」或直接在右侧副驾发消息即可开始。</div>`;
    renderConversationDetailPanel(null);
    return;
  }
  const convEntries = all.map((s) => ({ kind: "session", item: s }));
  renderTasksBatchBar(convEntries, { isSessionsTab: true });
  const selSet = _ensureSelectedSet();

  if (!state.selectedConversationId || !all.some((x) => x.session_id === state.selectedConversationId)) {
    state.selectedConversationId = (state.sessionId && all.some((x) => x.session_id === state.sessionId))
      ? state.sessionId
      : all[0].session_id;
  }
  state.selectedCenterKind = "session";

  listEl.innerHTML = "";
  convEntries.forEach((ent, idx) => {
    const s = ent.item;
    listEl.appendChild(_buildConversationCard(s, {
      selected: state.selectedConversationId === s.session_id,
      checked: selSet.has(_entryBatchKey("session", s)),
      onToggleCheck: (chk, shift) => _toggleEntrySelection(convEntries, idx, chk, shift),
      onSelect: () => renderConversationsCenter(),
    }));
  });

  const selObj = all.find((x) => x.session_id === state.selectedConversationId) || all[0];
  renderConversationDetailPanel(selObj);
}

function renderConversationDetailPanel(s) {
  const panel = $("tasks-settings-panel");
  if (!panel) return;
  if (!s) {
    panel.innerHTML = `<div class="muted-sm" style="padding:20px 14px">在左侧选择一个对话，查看引擎/模型/父子代理谱系，并可直接切换接管、压缩、清空或删除。</div>`;
    return;
  }
  const isBusy = Boolean(s.is_busy || state.activeRunsBySid.has(s.session_id));
  const isPinned = Boolean(s.pinned);
  const isFree = !s.scope || s.scope === "default" || s.scope === "0000-default";
  const engLabel = ENGINE_SHORT_NAMES?.[s.engine] || s.engine || "local-gateway";
  const title = _formatConvTitle(s);

  panel.innerHTML = `
    <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:8px">
      <div style="min-width:0">
        <div style="font-weight:700;font-size:14px;display:flex;align-items:center;gap:6px">${isPinned ? "📌" : ""}${isFree ? "💬" : (ctx.domainIconHtml ? ctx.domainIconHtml(s.domain, 17) : domainIcon(s.domain))}<span>${escapeHtml(title)}</span></div>
        <div class="muted-sm mono" style="margin-top:2px">${escapeHtml(s.session_id)}</div>
      </div>
      <span class="task-status-pill ${isBusy ? "st-running" : "st-idle"}">${isBusy ? '<span class="task-pulse-dot"></span>生成中' : "空闲"}</span>
    </div>

    <div class="btn-group" style="flex-wrap:wrap;gap:6px">
      <button id="btn-ccfg-open-chat" type="button" class="btn btn-xs btn-primary">✨ 在副驾打开</button>
      <button id="btn-ccfg-pin" type="button" class="btn btn-xs">${isPinned ? "📌 取消置顶" : "📌 置顶"}</button>
      ${!isFree ? `<button id="btn-ccfg-open-task" type="button" class="btn btn-xs">进入任务工作台 →</button>` : ""}
      ${isBusy ? `<button id="btn-ccfg-stop" type="button" class="btn btn-xs">■ 停止</button>` : ""}
      <button id="btn-ccfg-compact" type="button" class="btn btn-xs">🗜️ 压缩</button>
      <button id="btn-ccfg-clear" type="button" class="btn btn-xs">🧹 清空</button>
      <button id="btn-ccfg-del" type="button" class="btn btn-xs">🗑 删除</button>
    </div>

    <div class="task-cfg-section">
      <div class="task-cfg-field">
        <span>对话名称（回车保存）</span>
        <div class="row-gap" style="gap:6px">
          <input id="ccfg-title-input" type="text" value="${escapeHtml(title)}" maxlength="80" placeholder="输入对话标题…" style="flex:1" />
          <button id="btn-ccfg-save-title" type="button" class="btn btn-xs btn-primary">改名</button>
        </div>
      </div>
      <div class="task-cfg-field"><span>执行引擎</span><div class="mono" style="font-size:12px">${escapeHtml(engLabel)} (${escapeHtml(s.engine || "")})</div></div>
      <div class="task-cfg-field"><span>生效模型</span><div class="mono" style="font-size:12px">${escapeHtml(s.model || "默认模型")}</div></div>
      <div class="task-cfg-field"><span>绑定归属</span><div class="mono" style="font-size:12px">${isFree ? "随手对话（未绑定业务任务）" : `${escapeHtml(s.domain)} / ${escapeHtml(s.scope)}`}</div></div>
      <div class="task-cfg-field"><span>对话轮次 / 最近活跃</span><div class="mono" style="font-size:12px">${Number(s.turn_count || 0)} 轮 · ${escapeHtml((typeof ctx.fmtBeijingTime === "function" ? ctx.fmtBeijingTime(s.updated_at || s.created_at || "", { withSeconds: true }) : (s.updated_at || s.created_at || "")))}</div></div>
      ${s.spawn_source || s.parent_session_id ? `
        <div class="task-cfg-field">
          <span>子代理谱系</span>
          <div class="mono" style="font-size:12px">来源=${escapeHtml(s.spawn_source || "subagent")} · 深度=${Number(s.copilot_depth || 0)}${s.parent_session_id ? ` · 父会话=${escapeHtml(s.parent_session_id)}` : ""}</div>
        </div>
      ` : ""}
      ${s.gewu_actor ? `<div class="task-cfg-field"><span>执勤身份</span><div class="mono" style="font-size:12px">${escapeHtml(s.gewu_actor)}</div></div>` : ""}
    </div>

    ${s.last_prompt || s.last_reply_preview ? `
      <div class="task-cfg-section">
        <div class="task-cfg-title"><span>最近一轮摘要</span></div>
        ${s.last_prompt ? `<div class="muted-sm" style="margin-bottom:6px"><strong>问：</strong>${escapeHtml(s.last_prompt)}</div>` : ""}
        ${s.last_reply_preview ? `<div class="muted-sm"><strong>答：</strong>${escapeHtml(s.last_reply_preview)}</div>` : ""}
      </div>
    ` : ""}
  `;

  $("btn-ccfg-open-chat").onclick = async () => {
    await _openConversationInCopilot(s);
  };
  $("btn-ccfg-pin").onclick = () => _updateConversationMeta(s, { pinned: !isPinned }, !isPinned ? "已置顶该对话" : "已取消置顶");
  const saveTitleAction = async () => {
    const nextT = ($("ccfg-title-input")?.value || "").trim();
    if (!nextT) {
      showToast("对话名称不能为空", 2000);
      return;
    }
    await _updateConversationMeta(s, { title: nextT }, `已改名为「${nextT}」`);
  };
  $("btn-ccfg-save-title").onclick = saveTitleAction;
  $("ccfg-title-input").onkeydown = (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      saveTitleAction();
    }
  };
  if ($("btn-ccfg-open-task")) {
    $("btn-ccfg-open-task").onclick = async () => {
      switchNav("domains");
      await openTaskSideQuest(s.domain, s.scope, title);
    };
  }
  if ($("btn-ccfg-stop")) {
    $("btn-ccfg-stop").onclick = async () => {
      const r = await apiPost("/api/harness/interrupt", { session_id: s.session_id });
      showToast(r?.interrupted ? "已停止生成" : "已发送停止信号", 2000);
      loadTasksCenter({ silent: true });
    };
  }
  $("btn-ccfg-compact").onclick = async () => {
    const r = await apiPost("/api/harness/compact", { session_id: s.session_id });
    showToast(r?.compacted ? `上下文已压缩（占用 ${r.usage?.percent || 0}%）` : (r?.message || "无需压缩"), 2200);
    loadTasksCenter({ silent: true });
  };
  $("btn-ccfg-clear").onclick = () => _clearConversationFromCenter(s);
  $("btn-ccfg-del").onclick = () => _deleteConversationFromCenter(s);
}

function _buildTaskCard(t, { selected = false, checked = false, onToggleCheck = null } = {}) {
  const dispKey = t.is_running ? (t.run_state || "running") : t.status;
  const stInfo = _TASK_STATUS_META[dispKey] || _TASK_STATUS_META[t.status] || _TASK_STATUS_META.idle;
  const cfg = t.config || {};
  const sch = cfg.schedule || {};
  const tt = cfg.ticket_trigger || {};
  const isArch = t.lifecycle === "archived";
  const isStanding = t.task_mode === "standing";
  const card = document.createElement("div");
  card.className = "task-run-card" + (selected ? " active" : "") + (checked ? " is-checked" : "");
  const activeRun = t.active_run || null;
  const lastRun = t.last_run || null;

  const tags = [];
  tags.push(`<span class="task-cap-chip">${isStanding ? "🔁 常驻任务" : "📋 任务"}</span>`);
  tags.push(`<span class="task-cap-chip">${escapeHtml(t.domain)} / ${escapeHtml(t.scope)}</span>`);
  if (!isStanding) {
    tags.push(`<span class="task-cap-chip">${cfg.allow_background ? "🌙 后台" : "⚡ 前台"}</span>`);
  }
  if (sch.enabled && !isArch) tags.push(`<span class="task-cap-chip">⏱ ${sch.mode === "cron" ? escapeHtml(sch.cron_expr) : `每 ${Number(sch.interval_min || 0)} 分钟`}</span>`);
  if (tt.enabled && !isArch) tags.push(`<span class="task-cap-chip">🎫 工单(${escapeHtml((tt.allowed_types || []).join("/"))} · ${tt.source_mode === "allow_domains" ? "允许跨域" : "仅人类"})</span>`);
  if (!isStanding && !isArch && Number(cfg.idle_archive_days ?? 7) > 0) {
    tags.push(`<span class="task-cap-chip">闲置 ${Number(cfg.idle_archive_days ?? 7)} 天自动归档</span>`);
  }
  if (isArch && cfg.archived_reason) {
    const rsnLbl = String(cfg.archived_reason).startsWith("idle_") ? "闲置超期自动归档" : "手动归档";
    tags.push(`<span class="task-cap-chip">${rsnLbl}</span>`);
  }

  const fmtRunTs = (v) => (v && typeof ctx.fmtBeijingTime === "function" ? ctx.fmtBeijingTime(v) : String(v || ""));
  const subNote = activeRun
    ? `正在执行（${activeRun.execution_mode === "background" ? "后台" : "前台"} · 来源：${activeRun.trigger_source || "manual"}）：${activeRun.prompt_preview || "执行中…"}`
    : (lastRun
      ? `上次轮次：${lastRun.status} · ${fmtRunTs(lastRun.finished_at)} ${lastRun.error ? `· ${lastRun.error}` : ""}`
      : (sch.enabled && sch.next_run_at && !isArch ? `下次定时触发：${fmtRunTs(sch.next_run_at)}` : "点击切换右侧副驾专属对话流"));

  let actBtns = "";
  if (t.is_running) {
    actBtns = `<button type="button" class="btn btn-xs" data-act-stop="1">■ 停止</button>`;
  } else if (isArch) {
    actBtns = `
      <button type="button" class="btn btn-xs" data-act-restore="1">↺ 恢复在办</button>
      <button type="button" class="btn btn-xs" data-act-del="1">🗑 删除</button>
    `;
  } else if (isStanding) {
    actBtns = `
      ${t.lifecycle === "paused"
        ? `<button type="button" class="btn btn-xs" data-act-resume="1">▶ 恢复值守</button>`
        : `<button type="button" class="btn btn-xs" data-act-run="1">▶ 立即巡检</button><button type="button" class="btn btn-xs" data-act-pause="1">⏸ 暂停</button>`}
      <button type="button" class="btn btn-xs" data-act-archive="1" title="归档并关闭自动触发">📦 归档</button>
    `;
  } else {
    actBtns = `
      ${t.lifecycle !== "completed" ? `<button type="button" class="btn btn-xs" data-act-complete="1" title="标记为已完成">✓ 完成</button>` : ""}
      <button type="button" class="btn btn-xs" data-act-archive="1" title="移入已归档（保留文件与对话）">📦 归档</button>
      <button type="button" class="btn btn-xs" data-act-del="1" title="归档或彻底删除">🗑</button>
    `;
  }

  card.innerHTML = `
    <div class="task-run-head">
      <div class="task-run-title">
        <label class="task-card-check" title="勾选此任务（支持 Shift 连选）"><input type="checkbox" class="task-card-chk" data-batch-chk="1" ${checked ? "checked" : ""} /></label>
        <span>${ctx.domainIconHtml ? ctx.domainIconHtml(t.domain, 16) : domainIcon(t.domain)}</span>
        <span class="task-run-title-txt">${escapeHtml(t.title || t.scope)}</span>
      </div>
      <div class="btn-group" style="gap:5px;flex-shrink:0;flex-wrap:wrap">
        <span class="task-status-pill ${stInfo.cls}">${stInfo.pulse ? '<span class="task-pulse-dot"></span>' : ""}${stInfo.label}</span>
        ${actBtns}
      </div>
    </div>
    <div class="task-run-tags">${tags.join("")}</div>
    <div class="muted-sm" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(subNote)}</div>
  `;
  const chkLbl = card.querySelector(".task-card-check");
  if (chkLbl) chkLbl.onclick = (ev) => ev.stopPropagation();
  const chkEl = card.querySelector("[data-batch-chk]");
  if (chkEl && typeof onToggleCheck === "function") {
    chkEl.onclick = (ev) => {
      ev.stopPropagation();
      onToggleCheck(!!chkEl.checked, !!ev.shiftKey);
    };
  }
  card.onclick = async (ev) => {
    if (ev.target.closest("button") || ev.target.closest(".task-card-check")) return;
    state.selectedCenterKind = "task";
    state.selectedTaskCenterKey = t.task_key;
    state.activeTaskDomain = t.domain;
    state.activeTaskScope = t.scope;
    state.activeTaskTitle = t.title || t.scope;
    renderTasksCenter();
    if (!state.copilotOpen && typeof toggleCopilot === "function") toggleCopilot(true);
    await syncCopilotSessionForTask(t.domain, t.scope, { selectSid: t.session_id || "" });
  };
  const bindAct = (sel, fn) => {
    const b = card.querySelector(sel);
    if (b) b.onclick = async (ev) => { ev.stopPropagation(); await fn(); };
  };
  bindAct("[data-act-stop]", async () => {
    const r = await apiPost("/api/tasks/stop", { domain: t.domain, scope: t.scope, session_id: t.session_id || "" });
    showToast(r.ok ? `已停止任务 ${t.title || t.scope}` : (r.message || "停止失败"));
    loadTasksCenter({ silent: true });
  });
  bindAct("[data-act-run]", async () => {
    const r = await apiPost("/api/tasks/trigger", { domain: t.domain, scope: t.scope });
    showToast(r.ok ? `已触发任务 ${t.title || t.scope}` : (r.message || "触发失败"));
    loadTasksCenter({ silent: true });
    if (r.ok && r.session_id) {
      state.selectedCenterKind = "task";
      state.selectedTaskCenterKey = t.task_key;
      await syncCopilotSessionForTask(t.domain, t.scope, { selectSid: r.session_id });
    }
  });
  bindAct("[data-act-complete]", () => runTaskLifecycleAction(t.domain, t.scope, "complete", { title: t.title }));
  bindAct("[data-act-archive]", () => runTaskLifecycleAction(t.domain, t.scope, "archive", { title: t.title }));
  bindAct("[data-act-restore]", () => runTaskLifecycleAction(t.domain, t.scope, "restore", { title: t.title }));
  bindAct("[data-act-pause]", () => runTaskLifecycleAction(t.domain, t.scope, "pause", { title: t.title }));
  bindAct("[data-act-resume]", () => runTaskLifecycleAction(t.domain, t.scope, "resume", { title: t.title }));
  bindAct("[data-act-del]", () => openDeleteTaskModal({ domainId: t.domain, scope: t.scope, title: t.title || t.scope }));
  return card;
}

function renderTasksCenter() {
  const flt = state.tasksCenterFilter || "active";
  if (flt === "sessions") {
    renderConversationsCenter();
    return;
  }
  const listEl = $("tasks-center-list");
  const sumEl = $("tasks-center-summary");
  if (!listEl) return;
  const allTasks = state.tasksCenterItems || [];
  const allConvs = state.allConversations || [];
  const shownTasks = allTasks.filter((t) => {
    const isArch = t.lifecycle === "archived";
    if (flt === "archived") return isArch;
    if (isArch) return false;
    if (flt === "running") return Boolean(t.is_running || t.status === "running");
    if (flt === "standing") return t.task_mode === "standing";
    if (flt === "completed") return t.lifecycle === "completed";
    return true;
  });

  // Option A: Mixed live stream for "active" (进行中) and "running" (运行中)
  const shownTaskSids = new Set(shownTasks.map((t) => t.session_id).filter(Boolean));
  const shownTaskKeys = new Set(shownTasks.map((t) => t.task_key).filter(Boolean));
  let shownConvs = [];
  if (flt === "running") {
    shownConvs = allConvs.filter((s) => {
      const isBusy = Boolean(s.is_busy || state.activeRunsBySid.has(s.session_id));
      return isBusy && !shownTaskSids.has(s.session_id);
    });
  } else if (flt === "active") {
    shownConvs = allConvs.filter((s) => {
      if (shownTaskSids.has(s.session_id)) return false;
      const isFree = !s.scope || s.scope === "default" || s.scope === "0000-default";
      const isSub = Boolean(s.spawn_source || s.parent_session_id);
      const isBusy = Boolean(s.is_busy || state.activeRunsBySid.has(s.session_id));
      const isPinned = Boolean(s.pinned);
      const isCur = state.sessionId === s.session_id;
      if (!isFree && !isSub && !isBusy && !isPinned && shownTaskKeys.has(`${s.domain}:${s.scope}`)) return false;
      return isPinned || isBusy || isCur || isSub || (isFree && Number(s.turn_count || 0) > 0);
    }).slice(0, 20);
  }

  // Merge & sort: running items first -> pinned second -> latest updated_at
  const entries = [
    ...shownTasks.map((t) => ({
      kind: "task",
      item: t,
      busy: Boolean(t.is_running || t.status === "running"),
      pinned: false,
      pinnedAt: "",
      ts: String(t.active_run?.started_at || t.last_run?.finished_at || t.updated_at || ""),
    })),
    ...shownConvs.map((s) => ({
      kind: "session",
      item: s,
      busy: Boolean(s.is_busy || state.activeRunsBySid.has(s.session_id)),
      pinned: Boolean(s.pinned),
      pinnedAt: String(s.pinned_at || ""),
      ts: String(s.updated_at || s.created_at || ""),
    })),
  ];
  entries.sort((a, b) => (Number(b.busy) - Number(a.busy)) || (Number(b.pinned) - Number(a.pinned)) || b.pinnedAt.localeCompare(a.pinnedAt) || b.ts.localeCompare(a.ts));

  const c = state.tasksCenterCounts || {};
  if (sumEl) {
    if (flt === "active" || flt === "running") {
      const liveRunning = entries.filter((e) => e.busy).length;
      sumEl.textContent = `${flt === "running" ? "运行中" : "进行中"}：📋 任务 ${shownTasks.length} · 💬 对话/子代理 ${shownConvs.length}（实时生成中 ${liveRunning}）· 历史归档 ${c.archived || 0}`;
    } else {
      sumEl.textContent = `在办任务 ${c.total || 0}（运行中 ${c.running || 0} · 常驻值守 ${c.standing || 0} · 待归档 ${c.completed || 0}）· 已归档 ${c.archived || 0}`;
    }
  }

  if (!entries.length) {
    renderTasksBatchBar([], { isSessionsTab: false, isArchivedTab: flt === "archived" });
    const emptyMsg = flt === "archived"
      ? "暂无已归档任务（已完成或闲置满 7 天的一次性任务会收纳于此，保留文件并可随时恢复）"
      : (flt === "running"
        ? "当前暂无运行中的任务或生成中的对话/子代理。"
        : "当前暂无进行中的任务或活跃对话，点击右上角「＋ 新建对话」或「＋ 新建任务」即可开始。");
    listEl.innerHTML = `<div class="muted-sm" style="padding:32px 16px;text-align:center">${escapeHtml(emptyMsg)}</div>`;
    renderTaskSettingsPanel();
    return;
  }

  renderTasksBatchBar(entries, { isSessionsTab: false, isArchivedTab: flt === "archived" });
  const selSet = _ensureSelectedSet();

  // Ensure a valid selection exists across the mixed stream
  const hasSelTask = state.selectedCenterKind !== "session" && shownTasks.some((x) => x.task_key === state.selectedTaskCenterKey);
  const hasSelConv = state.selectedCenterKind === "session" && shownConvs.some((x) => x.session_id === state.selectedConversationId);
  if (!hasSelTask && !hasSelConv) {
    if (entries[0].kind === "task") {
      state.selectedCenterKind = "task";
      state.selectedTaskCenterKey = entries[0].item.task_key;
    } else {
      state.selectedCenterKind = "session";
      state.selectedConversationId = entries[0].item.session_id;
    }
  }

  listEl.innerHTML = "";
  entries.forEach((ent, idx) => {
    const isChk = selSet.has(_entryBatchKey(ent.kind, ent.item));
    if (ent.kind === "task") {
      listEl.appendChild(_buildTaskCard(ent.item, {
        selected: state.selectedCenterKind !== "session" && state.selectedTaskCenterKey === ent.item.task_key,
        checked: isChk,
        onToggleCheck: (chk, shift) => _toggleEntrySelection(entries, idx, chk, shift),
      }));
    } else {
      listEl.appendChild(_buildConversationCard(ent.item, {
        selected: state.selectedCenterKind === "session" && state.selectedConversationId === ent.item.session_id,
        checked: isChk,
        onToggleCheck: (chk, shift) => _toggleEntrySelection(entries, idx, chk, shift),
        onSelect: () => renderTasksCenter(),
      }));
    }
  });

  const panelEl = $("tasks-settings-panel");
  const focusInSettings = !!(panelEl && document.activeElement && panelEl.contains(document.activeElement) && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName));
  if (!focusInSettings) {
    if (state.selectedCenterKind === "session") {
      const selConv = shownConvs.find((x) => x.session_id === state.selectedConversationId) || shownConvs[0] || null;
      renderConversationDetailPanel(selConv);
    } else {
      renderTaskSettingsPanel();
    }
  }
}

function renderTaskSettingsPanel() {
  const panel = $("tasks-settings-panel");
  if (!panel) return;
  const item = (state.tasksCenterItems || []).find((x) => x.task_key === state.selectedTaskCenterKey);
  if (!item) {
    panel.innerHTML = `<div class="muted-sm" style="padding:20px 14px">在左侧选择一个任务，配置运行模式、闲置归档、周期定时或跨域工单自动触发。</div>`;
    return;
  }
  const cfg = item.config || {};
  const sch = cfg.schedule || {};
  const tt = cfg.ticket_trigger || {};
  const isArch = item.lifecycle === "archived";
  const isStanding = item.task_mode === "standing";
  const allDomIds = (state.domOverview || []).map((d) => d.domain_id).filter((id) => id && id !== item.domain);
  const availSrcDoms = allDomIds.length ? allDomIds : ["GewuResearch", "GewuProduct", "GewuCompile", "GewuAudit", "GewuForge", "GewuTicket"].filter((id) => id !== item.domain);
  const selTypes = new Set(tt.allowed_types || ["PROC", "DLV", "MSG"]);
  const selSrcs = new Set(tt.allowed_source_domains || []);

  panel.innerHTML = `
    <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:8px">
      <div style="min-width:0">
        <div style="font-weight:700;font-size:14px;display:flex;align-items:center;gap:6px">${ctx.domainIconHtml ? ctx.domainIconHtml(item.domain, 17) : domainIcon(item.domain)}<span>${escapeHtml(item.title || item.scope)}</span></div>
        <div class="muted-sm mono" style="margin-top:2px">${escapeHtml(item.domain)} / ${escapeHtml(item.scope)}</div>
      </div>
      <button id="btn-tcfg-open-ws" type="button" class="btn btn-xs">进入工作台 →</button>
    </div>

    <div class="btn-group" style="flex-wrap:wrap;gap:6px">
      ${isArch
        ? `<button id="btn-tcfg-restore" type="button" class="btn btn-xs btn-primary">↺ 恢复至在办</button>`
        : `${item.lifecycle !== "completed" && !isStanding ? `<button id="btn-tcfg-complete" type="button" class="btn btn-xs">✓ 标记完成</button>` : ""}
           <button id="btn-tcfg-archive" type="button" class="btn btn-xs">📦 归档</button>`}
      <button id="btn-tcfg-delete" type="button" class="btn btn-xs">🗑 删除…</button>
    </div>

    <div class="task-cfg-section">
      <div class="task-cfg-field">
        <span>任务形态</span>
        <select id="tcfg-task-mode" ${isArch ? "disabled" : ""}>
          <option value="oneshot" ${!isStanding ? "selected" : ""}>⚡ 一次性任务（默认前台，支持闲置自动归档）</option>
          <option value="standing" ${isStanding ? "selected" : ""}>🔁 常驻任务（后台值守 · 定时 / 工单触发）</option>
        </select>
      </div>
      <div class="task-cfg-title" style="margin-top:4px">
        <span>🌙 允许后台运行</span>
        <input id="tcfg-allow-bg" type="checkbox" ${cfg.allow_background ? "checked" : ""} ${isArch ? "disabled" : ""} />
      </div>
      <div class="task-cfg-field">
        <span>闲置自动冷归档天数（仅一次性任务，0 为关闭）</span>
        <input id="tcfg-idle-days" type="number" min="0" max="365" value="${Number(cfg.idle_archive_days ?? 7)}" ${isArch ? "disabled" : ""} />
      </div>
    </div>

    <div class="task-cfg-section">
      <div class="task-cfg-title">
        <span>⏱ 周期定时执行</span>
        <input id="tcfg-sched-enabled" type="checkbox" ${sch.enabled ? "checked" : ""} ${isArch ? "disabled" : ""} />
      </div>
      <div class="task-cfg-field">
        <span>触发方式</span>
        <select id="tcfg-sched-mode" ${isArch ? "disabled" : ""}>
          <option value="interval" ${sch.mode !== "cron" ? "selected" : ""}>按固定间隔（分钟）</option>
          <option value="cron" ${sch.mode === "cron" ? "selected" : ""}>5 段 Cron 表达式</option>
        </select>
      </div>
      <div class="task-cfg-field">
        <span>间隔分钟（5..10080）</span>
        <input id="tcfg-sched-interval" type="number" min="5" max="10080" value="${Number(sch.interval_min || 60)}" ${isArch ? "disabled" : ""} />
      </div>
      <div class="task-cfg-field">
        <span>Cron 表达式（分 时 日 月 周）</span>
        <input id="tcfg-sched-cron" type="text" value="${escapeHtml(sch.cron_expr || "0 9 * * *")}" placeholder="0 9 * * *" ${isArch ? "disabled" : ""} />
      </div>
      <div class="task-cfg-field">
        <span>定时执行指令</span>
        <textarea id="tcfg-sched-prompt" rows="2" placeholder="留空则默认巡检本任务待办并汇报" ${isArch ? "disabled" : ""}>${escapeHtml(sch.prompt || "")}</textarea>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
        <div class="task-cfg-field">
          <span>每日上限</span>
          <input id="tcfg-sched-maxday" type="number" min="1" max="96" value="${Number(sch.max_runs_per_day || 12)}" ${isArch ? "disabled" : ""} />
        </div>
        <div class="task-cfg-field">
          <span>连败熔断次数</span>
          <input id="tcfg-sched-failpause" type="number" min="1" max="10" value="${Number(sch.auto_pause_failures || 3)}" ${isArch ? "disabled" : ""} />
        </div>
      </div>
      ${sch.next_run_at && !isArch ? `<div class="muted-sm mono">下次预计：${escapeHtml(sch.next_run_at)}</div>` : ""}
      ${sch.last_error ? `<div class="muted-sm" style="color:var(--danger-text)">${escapeHtml(sch.last_error)}</div>` : ""}
    </div>

    <div class="task-cfg-section">
      <div class="task-cfg-title">
        <span>🎫 自动接收工单触发（跨域接力）</span>
        <input id="tcfg-tk-enabled" type="checkbox" ${tt.enabled ? "checked" : ""} ${isArch ? "disabled" : ""} />
      </div>
      <div class="task-cfg-field">
        <span>允许票种（SYS 永不自动放行）</span>
        <div class="task-cfg-checks">
          ${["PROC", "DLV", "MSG"].map((tp) => `<label><input type="checkbox" class="tcfg-tk-type" value="${tp}" ${selTypes.has(tp) ? "checked" : ""} ${isArch ? "disabled" : ""} /> ${tp}</label>`).join("")}
        </div>
      </div>
      <div class="task-cfg-field">
        <span>触发来源白名单</span>
        <select id="tcfg-tk-srcmode" ${isArch ? "disabled" : ""}>
          <option value="human_only" ${tt.source_mode !== "allow_domains" ? "selected" : ""}>仅人类发起/批准的工单（最严）</option>
          <option value="allow_domains" ${tt.source_mode === "allow_domains" ? "selected" : ""}>人类 + 勾选的上游域跨域接力</option>
        </select>
      </div>
      <div class="task-cfg-field">
        <span>允许的上游域（跨域接力时生效）</span>
        <div class="task-cfg-checks">
          ${availSrcDoms.map((did) => `<label><input type="checkbox" class="tcfg-tk-srcdom" value="${escapeHtml(did)}" ${selSrcs.has(did) ? "checked" : ""} ${isArch ? "disabled" : ""} /> ${escapeHtml(did)}</label>`).join("")}
        </div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
        <div class="task-cfg-field">
          <span>触发执行模式</span>
          <select id="tcfg-tk-actmode" ${isArch ? "disabled" : ""}>
            <option value="reply" ${tt.action_mode !== "work" ? "selected" : ""}>reply（仅研判回复）</option>
            <option value="work" ${tt.action_mode === "work" ? "selected" : ""}>work（接单执行 · in_progress 绑定）</option>
          </select>
        </div>
        <div class="task-cfg-field">
          <span>最大接力跳数</span>
          <select id="tcfg-tk-maxhops" ${isArch ? "disabled" : ""}>
            <option value="1" ${Number(tt.max_hops || 1) === 1 ? "selected" : ""}>1 跳（推荐）</option>
            <option value="2" ${Number(tt.max_hops || 1) === 2 ? "selected" : ""}>2 跳</option>
          </select>
        </div>
      </div>
      <div class="task-cfg-field">
        <span>触发对话隔离策略</span>
        <select id="tcfg-tk-sessmode" ${isArch ? "disabled" : ""}>
          <option value="fresh_per_ticket" ${tt.session_mode === "fresh_per_ticket" ? "selected" : ""}>🆕 每张工单新开独立对话（推荐 · DLV 跨舱交接）</option>
          <option value="reuse" ${tt.session_mode !== "fresh_per_ticket" ? "selected" : ""}>🔁 复用当前任务主对话</option>
        </select>
      </div>
      <div class="muted-sm" style="line-height:1.45">交接契约：接手自动置 <code>in_progress</code> 并锚定下游会话（绝不接手即关单），推进完成后回填验收回执或异常 <code>returned</code> 退回。</div>
      ${tt.last_ticket_id ? `<div class="muted-sm mono">最近触发：${escapeHtml(tt.last_ticket_id)} · ${escapeHtml(tt.last_triggered_at || "")}</div>` : ""}
      ${(() => {
        const ahEntries = Object.values(tt.active_handoffs || {}).slice(-5).reverse();
        if (!ahEntries.length) return "";
        return `<div style="display:flex;flex-direction:column;gap:4px;margin-top:4px">${ahEntries.map((h) => `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;padding:5px 7px;border:1px solid var(--border);border-radius:7px;font-size:11.5px;background:var(--panel-2)">
            <span class="mono" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${escapeHtml(h.title || h.ticket_id)}">🎫 ${escapeHtml(h.ticket_id)} · ${escapeHtml(h.status || "in_progress")}</span>
            ${h.session_id ? `<button type="button" class="btn btn-xs" data-open-handoff-sid="${escapeHtml(h.session_id)}">查看对话</button>` : ""}
          </div>`).join("")}</div>`;
      })()}
    </div>

    ${!isArch ? `<div class="btn-group" style="justify-content:flex-end">
      <button id="btn-save-task-cfg" type="button" class="btn btn-sm btn-primary">💾 保存任务设置</button>
    </div>` : `<div class="muted-sm">该任务已归档，所有后台自动化已断电关闭；点击上方「↺ 恢复至在办」可重新编辑启用。</div>`}
  `;

  $("btn-tcfg-open-ws").onclick = async () => {
    switchNav("domains");
    await openTaskSideQuest(item.domain, item.scope, item.title || item.scope);
  };
  if ($("btn-tcfg-archive")) $("btn-tcfg-archive").onclick = () => runTaskLifecycleAction(item.domain, item.scope, "archive", { title: item.title });
  if ($("btn-tcfg-restore")) $("btn-tcfg-restore").onclick = () => runTaskLifecycleAction(item.domain, item.scope, "restore", { title: item.title });
  if ($("btn-tcfg-complete")) $("btn-tcfg-complete").onclick = () => runTaskLifecycleAction(item.domain, item.scope, "complete", { title: item.title });
  $("btn-tcfg-delete").onclick = () => openDeleteTaskModal({ domainId: item.domain, scope: item.scope, title: item.title || item.scope });

  const modeSel = $("tcfg-task-mode");
  if (modeSel) {
    modeSel.onchange = () => {
      if (modeSel.value === "standing" && $("tcfg-allow-bg")) {
        $("tcfg-allow-bg").checked = true;
      }
    };
  }

  panel.querySelectorAll("[data-open-handoff-sid]").forEach((btn) => {
    btn.onclick = async () => {
      const sid = btn.dataset.openHandoffSid || "";
      if (!sid) return;
      if (!state.copilotOpen && typeof toggleCopilot === "function") toggleCopilot(true);
      await syncCopilotSessionForTask(item.domain, item.scope, { selectSid: sid, forceReloadHistory: true });
      showToast("已切至该跨舱交接独立对话", 2000);
    };
  });

  const saveBtn = $("btn-save-task-cfg");
  if (saveBtn) {
    saveBtn.onclick = async () => {
      const allowedTypes = [...panel.querySelectorAll(".tcfg-tk-type:checked")].map((el) => el.value);
      const allowedSrcs = [...panel.querySelectorAll(".tcfg-tk-srcdom:checked")].map((el) => el.value);
      const payload = {
        domain: item.domain,
        scope: item.scope,
        task_mode: $("tcfg-task-mode")?.value || "oneshot",
        allow_background: Boolean($("tcfg-allow-bg")?.checked),
        idle_archive_days: Number($("tcfg-idle-days")?.value ?? 7),
        schedule: {
          enabled: Boolean($("tcfg-sched-enabled")?.checked),
          mode: $("tcfg-sched-mode")?.value || "interval",
          interval_min: Number($("tcfg-sched-interval")?.value || 60),
          cron_expr: ($("tcfg-sched-cron")?.value || "0 9 * * *").trim(),
          prompt: ($("tcfg-sched-prompt")?.value || "").trim(),
          max_runs_per_day: Number($("tcfg-sched-maxday")?.value || 12),
          auto_pause_failures: Number($("tcfg-sched-failpause")?.value || 3),
        },
        ticket_trigger: {
          enabled: Boolean($("tcfg-tk-enabled")?.checked),
          allowed_types: allowedTypes.length ? allowedTypes : ["PROC", "DLV", "MSG"],
          source_mode: $("tcfg-tk-srcmode")?.value || "human_only",
          allowed_source_domains: allowedSrcs,
          action_mode: $("tcfg-tk-actmode")?.value || "reply",
          session_mode: $("tcfg-tk-sessmode")?.value || "reuse",
          max_hops: Number($("tcfg-tk-maxhops")?.value || 1),
        },
      };
      const r = await apiPost("/api/tasks/automation", payload);
      if (r && r.ok) {
        showToast("已保存任务设置", 1800);
        await loadTasksCenter({ silent: true });
      } else {
        showToast(r?.message || "保存任务设置失败", 2400);
      }
    };
  }
}


  const _api = { bindNewTaskModalEvents, closeNewTaskModal, loadTasksCenter, openLiveSessionsView, openNewTaskModal, renderConversationDetailPanel, renderConversationsCenter, renderTaskSettingsPanel, renderTasksCenter, runTaskLifecycleAction, setNewTaskModalMode };
  Object.assign(ctx, _api);
  ctx["_ready_tasks_center"] = true;
  return _api;
}
