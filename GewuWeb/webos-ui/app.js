// Gewu WebOS v4 — Domain-First Loop Architecture (Stitch-Inspired Calm Shell + Full Offline Rich Markdown Renderer)
import {
  parseMarkdownFrontmatter,
  renderRichMarkdown,
  hydrateMarkdownView,
  scrollToMarkdownHeading,
  copyTextSafe,
} from "/webos/rich-md.js";
import { mount as mountUxShell } from "/webos/modules/ux-shell.js";
import { mount as mountCopilotChat } from "/webos/modules/copilot-chat.js";
import { domainIconHtml, domainIconText, viIconHtml } from "/webos/modules/vi-icons.js";

const CSRF = document.body.dataset.csrf || "";

const _WP_PIN_KEY = "gewu:workpods:pinned";
const _WP_HIDE_KEY = "gewu:workpods:hidden";
const _WP_VM_KEY = "gewu:workpods:view-mode";
const _DEFAULT_PINNED_WORKPODS = ["GewuProduct", "GewuResearch"];
const _DEFAULT_HIDDEN_WORKPODS = ["GewuForge", "GewuTicket", "GewuAudit", "GewuCompile", "GewuEval"];

function _loadWorkPodPrefs() {
  let pinned = [..._DEFAULT_PINNED_WORKPODS];
  let hidden = [..._DEFAULT_HIDDEN_WORKPODS];
  let vm = "grid";
  try {
    const rawStrP = localStorage.getItem(_WP_PIN_KEY);
    if (rawStrP !== null) {
      const rawP = JSON.parse(rawStrP);
      if (Array.isArray(rawP)) pinned = rawP.map((x) => String(x || "").trim()).filter(Boolean);
    }
  } catch (_) {}
  try {
    const rawStrH = localStorage.getItem(_WP_HIDE_KEY);
    if (rawStrH !== null) {
      const rawH = JSON.parse(rawStrH);
      if (Array.isArray(rawH)) hidden = rawH.map((x) => String(x || "").trim()).filter(Boolean);
    }
  } catch (_) {}
  try {
    const rawV = String(localStorage.getItem(_WP_VM_KEY) || "").trim();
    if (["grid", "compact", "expanded", "all"].includes(rawV)) vm = rawV;
  } catch (_) {}
  return { pinned, hidden: new Set(hidden), vm };
}

const _initWpPrefs = _loadWorkPodPrefs();

const state = {
  // Primary Navigation ('domains' | 'tasks' | 'deliverables' | 'journal' | 'peer' | 'skills')
  activeNav: "domains",
  journal: null,
  // Inside 'domains': 'overview' | 'detail' | 'task' | 'deliverable' | 'create_draft'
  domSubView: "overview",
  domViewMode: _initWpPrefs.vm, // 'expanded' | 'compact' | 'grid' | 'all'
  domPinnedIds: _initWpPrefs.pinned,
  domHiddenIds: _initWpPrefs.hidden,
  domFilter: "all",        // 'all' | 'pending'
  domSearch: "",
  domTab: "tasks",         // 'tasks' | 'playbook' | 'share'
  domDrawerMode: "",       // '' | 'import' | 'clone' | 'share' | 'new-task'
  tasksSelectedKeys: new Set(),

  // Live Domain & Task Data
  domains: [],
  domOverview: [],
  domTemplates: [],
  selectedDomainId: "",
  domDetail: null,
  selectedGateId: "",
  taskSelectedGateId: "",
  taskDelivFilter: "gate", // 'gate' | 'all'
  delivGateFilter: "",     // '' = all, or raw gate ID ('G1'/'G01', 'G2'/'G02', ...) in Deliverable Left Rail
  domTaskSearch: "",
  taskMetaEditOpen: false,
  expandedLightGates: new Set(),
  dagScrollByKey: {},

  // Two-Stage Full-Canvas Create Domain Draft (zero disk writes until confirmed!)
  createDraftStage: 1, // 1 = describe/pick starter, 2 = full-canvas preview & chat refine
  createDraftSpec: {
    title: "",
    domain_id: "",
    cli_alias: "",
    template: "parallel_branches",
    story_summary: "",
    prompt: "",
  },
  createDraftPreview: null,
  createDraftSelectedGateId: "",

  // Task Side-Quest & Deliverable Viewer/Editor
  tasksTree: [],
  recentTasks: [],
  recentDeliverables: [],
  ephemeralTask: null, // { domainId, scope } — auto-discarded if user leaves untouched!
  g01cWebOpen: false,
  activeTaskScope: "",
  activeTaskTitle: "",
  activeTaskDomain: "GewuResearch",
  activeTaskTopic: "",
  activeTaskDisplayDir: "",
  activeFile: "",
  activeFileWritable: false,
  activeFileSealed: false,
  activeFileUnlocked: false,
  activeFileCardId: "",
  activeFileSha16: "",
  activeFileReviewBy: "",
  docNavHistory: [],
  docNavIndex: -1,
  studioViewMode: "read", // 'read' | 'edit' | 'split'
  lastSavedText: "",
  dirtyEditorPath: "",
  dirtyEditorText: null,
  pendingRemoteText: null,
  showTaskRefs: false,

  // Top-Level Deliverables Volume Browser
  volRoots: [],
  volTotalFiles: 0,
  volTotalDirs: 0,
  volTruncated: false,
  volShowSystem: false,
  volSearch: "",
  volExpandedDirs: new Set(),
  volSelectedPath: "",
  volSelectedType: "",
  volSelectedFileMeta: null,
  volAllExpanded: false,
  volBootExpanded: false,
  volReadingMode: "normal", // 'normal' | 'compact' | 'immersive'
  volTreeHidden: false,

  // Pending Governance & Peer (LAN Plaza 2.0)
  pendingData: { pending_tickets: [], pending_gates: [], pending_questions: [] },
  peerTab: "inbox",
  peerRoster: null,
  selectedPeerId: "",
  peerConv: null,
  peerActionMode: "", // '' | 'ticket' | 'deliverable' | 'domain'
  peerOpenReplyTicketId: "",
  hubImportOpen: false,

  // Right Contextual Agent Copilot & Claudian Settings
  copilotOpen: true,
  centerCollapsed: false,
  workspaceInfo: { space_name: "", space_id: "", effective_volumes_path: "volumes", runtime_mode: "host", default_volumes_path: "volumes" },
  sessionId: "",
  sessionDomain: "",
  sessionScope: "",
  taskSessions: [],
  runningSubagents: [],
  sseConnected: false,
  opencodeOnline: true,
  lastEventSeq: -1,
  chatQueue: [],
  queuesBySid: new Map(),
  activeRunsBySid: new Map(),
  tasksCenterItems: [],
  tasksCenterCounts: {},
  tasksCenterFilter: "active",
  selectedTaskCenterKey: "",
  selectedCenterKind: "task",
  allConversations: [],
  selectedConversationId: "",
  runningSessionsCount: 0,
  newTaskMode: "oneshot",
  pinnedMentions: [],
  popupOpen: false,
  popupMode: "",
  popupItems: [],
  popupIndex: 0,
  popupReplaceStart: 0,
  activeSubagentOcId: "",
  activeSubagentTitle: "",
  bgStreamBubble: null,
  engine: "local-gateway",
  enginesList: [],
  catalog: {
    models: [],
    models_by_engine: {},
    default_model_by_engine: {},
    capabilities_by_engine: {},
    agents: [],
    mcps: [],
    skills: [],
    commands: [],
    default_model: "",
    opencode_online: false,
  },
  settings: {
    user_codename: "",
    volumes_path: "volumes",
    selected_engine: "",
    visible_models: [],
    visible_models_by_engine: {},
    selected_model: "",
    selected_model_by_engine: {},
    thinking_by_model: {},
    permission_mode: "normal",
    system_prompt: "",
    auto_link_active_file: true,
    chat_font_scale: 100,
    send_on_ctrl_enter: false,
    auto_scroll: true,
  },
  selectedModel: "",
  selectedThinking: "default",
  permissionMode: "normal",
  linkActiveFile: true,
  linkDomainContext: true,
  selectionText: "",
  chatBusy: false,
  activeTurnController: null,
  activeTurnSessionId: "",
  stoppedByUser: false,
  queuePaused: false,
  lastSentPrompt: "",
  isImeComposing: false,
  modelFilter: "",
};

const $ = (id) => document.getElementById(id);

function getActiveDocShell() {
  return document.querySelector(".stage-view.active .doc-shell") || document.querySelector(".doc-shell");
}

function getActiveDocEl(role, rootEl = null) {
  const host = (rootEl && rootEl !== document && rootEl.querySelector) ? rootEl : getActiveDocShell();
  return host ? host.querySelector(`[data-doc-role="${role}"]`) : null;
}

function isStreamNearBottom(el, threshold = 72) {
  if (!el) return true;
  return (el.scrollHeight - el.scrollTop - el.clientHeight) <= threshold;
}

function getChatDraftStorageKey() {
  const dom = state.activeTaskDomain || state.sessionDomain || state.selectedDomainId || "default";
  const sc = state.activeTaskScope || state.sessionScope || "default";
  return `gewu:chat-draft:${dom}:${sc}`;
}

function saveChatDraft() {
  const inp = $("chat-input");
  if (!inp) return;
  try {
    const v = inp.value || "";
    if (v.trim()) localStorage.setItem(getChatDraftStorageKey(), v);
    else localStorage.removeItem(getChatDraftStorageKey());
  } catch (_) {}
}

function restoreChatDraft() {
  const inp = $("chat-input");
  if (!inp || inp.value.trim()) return;
  try {
    const saved = localStorage.getItem(getChatDraftStorageKey()) || "";
    if (saved) {
      inp.value = saved;
      autoGrowChatInput();
    }
  } catch (_) {}
}

// ================= Unified Stitch Input & Confirm Dialogs (Zero Native prompt/confirm!) =================

let _uiDialogResolver = null;

function closeUiDialog(value = null) {
  const modal = $("modal-ui-dialog");
  if (modal) modal.classList.add("hidden");
  if (_uiDialogResolver) {
    const fn = _uiDialogResolver;
    _uiDialogResolver = null;
    fn(value);
  }
}

function uiPrompt({ title = "请输入", description = "", defaultValue = "", placeholder = "", confirmText = "确定" } = {}) {
  return new Promise((resolve) => {
    const modal = $("modal-ui-dialog");
    const ttl = $("ui-dialog-title");
    const desc = $("ui-dialog-desc");
    const inp = $("ui-dialog-input");
    const okBtn = $("btn-ui-dialog-ok");
    const cancelBtn = $("btn-ui-dialog-cancel");
    const closeBtn = $("btn-close-ui-dialog");
    if (!modal || !inp || !okBtn) {
      resolve(window.prompt(title, defaultValue));
      return;
    }
    if (_uiDialogResolver) closeUiDialog(null);
    _uiDialogResolver = resolve;

    ttl.textContent = title;
    if (description) {
      desc.textContent = description;
      desc.classList.remove("hidden");
    } else {
      desc.classList.add("hidden");
    }
    inp.classList.remove("hidden");
    inp.value = defaultValue || "";
    inp.placeholder = placeholder || "";
    okBtn.textContent = confirmText;
    okBtn.className = "btn btn-sm btn-primary";

    const submit = () => closeUiDialog(inp.value);
    const cancel = () => closeUiDialog(null);
    okBtn.onclick = submit;
    cancelBtn.onclick = cancel;
    closeBtn.onclick = cancel;
    modal.onclick = (e) => { if (e.target === modal) cancel(); };
    inp.onkeydown = (e) => {
      if (e.key === "Enter" && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); submit(); }
      else if (e.key === "Escape") { e.preventDefault(); cancel(); }
    };

    modal.classList.remove("hidden");
    setTimeout(() => {
      inp.focus();
      const dotIdx = inp.value.lastIndexOf(".");
      if (dotIdx > 0) inp.setSelectionRange(0, dotIdx);
      else inp.select();
    }, 15);
  });
}

function uiConfirm({ title = "确认操作", description = "", confirmText = "确认", danger = false } = {}) {
  return new Promise((resolve) => {
    const modal = $("modal-ui-dialog");
    const ttl = $("ui-dialog-title");
    const desc = $("ui-dialog-desc");
    const inp = $("ui-dialog-input");
    const okBtn = $("btn-ui-dialog-ok");
    const cancelBtn = $("btn-ui-dialog-cancel");
    const closeBtn = $("btn-close-ui-dialog");
    if (!modal || !okBtn) {
      resolve(window.confirm(description || title));
      return;
    }
    if (_uiDialogResolver) closeUiDialog(false);
    _uiDialogResolver = resolve;

    ttl.textContent = title;
    desc.textContent = description || "";
    desc.classList.toggle("hidden", !description);
    inp.classList.add("hidden");
    okBtn.textContent = confirmText;
    okBtn.className = danger ? "btn btn-sm btn-danger" : "btn btn-sm btn-primary";

    const submit = () => closeUiDialog(true);
    const cancel = () => closeUiDialog(false);
    okBtn.onclick = submit;
    cancelBtn.onclick = cancel;
    closeBtn.onclick = cancel;
    modal.onclick = (e) => { if (e.target === modal) cancel(); };

    modal.classList.remove("hidden");
    setTimeout(() => okBtn.focus(), 15);
  });
}

function showToast(msg, ms = 3000) {
  const el = $("toast-bar");
  if (!el) return;
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), ms);
}

async function apiGet(url, opts = {}) {
  try {
    const fetchOpts = { credentials: "same-origin" };
    if (opts && opts.signal) fetchOpts.signal = opts.signal;
    const r = await fetch(url, fetchOpts);
    const txt = await r.text();
    try {
      return JSON.parse(txt);
    } catch (_) {
      return { ok: false, error_code: `E_HTTP_${r.status}`, message: txt.slice(0, 200) || `服务返回非 JSON（HTTP ${r.status}）` };
    }
  } catch (err) {
    if (err && err.name === "AbortError") return { ok: false, aborted: true, error_code: "E_ABORTED" };
    return { ok: false, error_code: "E_NETWORK", message: `请求失败：${err?.message || err}` };
  }
}

async function apiPost(url, payload) {
  const hdrs = { "Content-Type": "application/json", "X-Gewu-CSRF": CSRF };
  const adm = ($("admin-token")?.value || "").trim();
  if (adm) hdrs["X-Gewu-Admin-Token"] = adm;
  try {
    const r = await fetch(url, { method: "POST", credentials: "same-origin", headers: hdrs, body: JSON.stringify(payload || {}) });
    const txt = await r.text();
    try {
      return JSON.parse(txt);
    } catch (_) {
      return { ok: false, error_code: `E_HTTP_${r.status}`, message: txt.slice(0, 200) || `服务返回非 JSON（HTTP ${r.status}）` };
    }
  } catch (err) {
    return { ok: false, error_code: "E_NETWORK", message: `请求失败：${err?.message || err}` };
  }
}

function escapeHtml(s) {
  return String(s || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function domainIcon(dom) {
  return domainIconText(dom);
}

// Unified Gate Naming: G01-名称 (short: G01; branch: G02a / G02b)
function fmtGateCode(rawId) {
  const s = String(rawId || "").trim();
  const m = s.match(/^([A-Za-z])(\d)(?!\d)([a-zA-Z_-]*)$/);
  if (m) return `${m[1].toUpperCase()}0${m[2]}${m[3]}`;
  return s;
}

function fmtGateShortName(name) {
  return String(name || "").replace(/^(?:主干起点|支干\s*[A-Z0-9]*|主干汇合终门)[：:]\s*/, "").trim();
}

function fmtGateFull(rawId, name) {
  const code = fmtGateCode(rawId);
  const short = fmtGateShortName(name);
  if (!short || short === code || short === rawId) return code;
  return `${code}-${short}`;
}

// Zero-Friction Ephemeral Task Cleanup: if user opened a task and changed/added NOTHING, delete on leave!
async function discardEphemeralIfUntouched({ keepalive = false } = {}) {
  const eph = state.ephemeralTask;
  if (!eph || !eph.domainId || !eph.scope) return;
  state.ephemeralTask = null;
  const payload = JSON.stringify({ domain_id: eph.domainId, scope: eph.scope });
  try {
    await fetch("/api/tasks/discard-empty", {
      method: "POST",
      credentials: "same-origin",
      keepalive: !!keepalive,
      headers: { "Content-Type": "application/json", "X-Gewu-CSRF": CSRF },
      body: payload,
    });
  } catch (_) {}
}

function applyTaskRenameFromResp(resp) {
  if (!resp || !resp.ok) return;
  const newSc = resp.scope || resp.manifest?.scope || "";
  const oldSc = resp.renamed_from || resp.manifest?.renamed_from || "";
  if (resp.manifest?.title) {
    state.activeTaskTitle = resp.manifest.title;
  }
  if (newSc && newSc !== state.activeTaskScope) {
    const prevSc = oldSc || state.activeTaskScope;
    state.activeTaskScope = newSc;
    state.activeTaskTopic = (newSc !== "default" && newSc !== "0000-default") ? newSc : "";
    if (state.sessionScope && prevSc && state.sessionScope === prevSc) {
      state.sessionScope = newSc;
    }
    if (state.activeTaskDisplayDir && prevSc) {
      state.activeTaskDisplayDir = state.activeTaskDisplayDir.replace(`/${prevSc}/`, `/${newSc}/`);
    }
    if (state.activeFile && prevSc) {
      state.activeFile = state.activeFile.replace(`/${prevSc}/`, `/${newSc}/`);
    }
    // Only reset sessionId when a real directory rename occurred AND no active stream owns the current session
    if (oldSc && oldSc !== newSc && (!state.sessionId || !state.activeRunsBySid.has(state.sessionId))) {
      state.sessionId = "";
    }
  }
}

async function markActiveTaskTouched(title = "") {
  const eph = state.ephemeralTask;
  if (!eph) return;
  state.ephemeralTask = null;
  await apiPost("/api/tasks/touch", { domain_id: eph.domainId, scope: eph.scope, title });
}

async function quickStartZeroFrictionTask(domainId, opts = {}) {
  await discardEphemeralIfUntouched();
  const r = await apiPost("/api/tasks/quick-start", {
    domain_id: domainId,
    task_mode: opts.taskMode || "oneshot",
    allow_background: Boolean(opts.allowBackground ?? false),
    title: opts.title || "",
    engine: state.engine,
    bind_session: true,
  });
  if (!r.ok) {
    showToast(r.message || r.error_code || "启动任务失败", 4000);
    return null;
  }
  state.ephemeralTask = r.ephemeral ? { domainId: r.domain_id, scope: r.scope } : null;
  state.activeTaskDisplayDir = r.display_dir || `${r.domain_id}/${r.scope}/G01-dropzone`;
  state.g01cWebOpen = false;
  if (r.session_id) {
    state.sessionId = r.session_id;
    state.sessionDomain = r.domain_id;
    state.sessionScope = r.scope;
  }
  if (!opts.stayInCurrentView) {
    await openTaskSideQuest(r.domain_id, r.scope, r.title || r.scope, { topic: r.scope, skipDiscard: true });
  } else {
    state.activeTaskDomain = r.domain_id;
    state.activeTaskScope = r.scope;
    state.activeTaskTitle = r.title || r.scope;
    if ($("chat-stream")) {
      $("chat-stream").innerHTML = "";
      renderEmptyChatHint();
    }
    updateUsageBadge(null);
    await refreshSessionListBar(r.domain_id, r.scope);
    loadTasksCenter({ silent: true });
  }
  return r;
}

// ================= Zero-CDN Frontmatter & Full Rich Markdown Renderer =================

function splitFrontmatter(raw) {
  return parseMarkdownFrontmatter(raw);
}

function renderMarkdownSafe(bodyText, opts = {}) {
  return renderRichMarkdown(bodyText, opts);
}

function hydrateMarkdownEl(el, { allowDataviewJs = true } = {}) {
  if (!el) return;
  const parsed = state.activeFile ? parseDomainScopeFromRelPath(state.activeFile) : { domId: "" };
  const dom = parsed.domId || state.activeTaskDomain || state.selectedDomainId || "GewuResearch";
  hydrateMarkdownView(el, {
    activeFile: state.activeFile || "",
    domain: dom,
    apiGet,
    allowDataviewJs,
    onOpenFile: async (relPath, heading) => {
      if (state.activeNav === "deliverables") {
        await openVolumeBrowserFile({ rel_path: relPath, name: relPath.split("/").pop(), ext: "." + (relPath.split(".").pop() || "") });
      } else {
        await openFileInTaskSideQuest(relPath);
      }
      if (heading) setTimeout(() => scrollToMarkdownHeading(getActiveDocEl("studio-reader"), heading), 80);
    },
    onOpenCard: (cid, heading) => handleWikilinkClick(cid, heading),
  });
  attachCopilotTurnLinks(el);
}

function attachCopilotTurnLinks(root) {
  if (!root || typeof root.querySelectorAll !== "function") return;
  const turnRe = /\b(trn-[0-9a-f]{6,24})\b/;
  root.querySelectorAll("code").forEach((codeEl) => {
    if (codeEl.dataset.turnLinked) return;
    const raw = (codeEl.textContent || "").trim();
    const m = raw.match(turnRe);
    if (!m) return;
    codeEl.dataset.turnLinked = "1";
    codeEl.style.cursor = "pointer";
    codeEl.style.textDecoration = "underline dotted";
    codeEl.title = `点击定位副驾对话轮次 ${m[1]}`;
    codeEl.addEventListener("click", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      jumpToCopilotTurn(m[1]);
    });
  });
}

async function jumpToCopilotTurn(turnId, sessionId = "") {
  const tid = String(turnId || "").trim();
  if (!tid) return;
  try {
    const res = await apiGet(`/api/harness/ledger?turn_id=${encodeURIComponent(tid)}&limit=1`);
    const entry = (res && res.ok && Array.isArray(res.entries) && res.entries[0]) ? res.entries[0] : null;
    const targetSid = String(sessionId || entry?.session_id || "").trim();
    if (!state.copilotOpen && typeof toggleCopilot === "function") toggleCopilot(true);
    if (targetSid && targetSid === state.sessionId) {
      const hit = $("chat-stream")?.querySelector(`[data-turn-id="${CSS.escape(tid)}"]`);
      if (hit) {
        hit.scrollIntoView({ behavior: "smooth", block: "center" });
        const origBg = hit.style.outline;
        hit.style.outline = "2px solid var(--accent, #2563eb)";
        setTimeout(() => { hit.style.outline = origBg; }, 2200);
        return;
      }
    }
    if (!entry) {
      showToast(`未在副驾账本中找到轮次 ${tid}`, 2400);
      return;
    }
    const modal = $("modal-subagent-trace");
    const ttlEl = $("subagent-trace-title");
    const bdgEl = $("subagent-trace-badge");
    const bodyEl = $("subagent-trace-body");
    if (!modal || !bodyEl) return;
    if (ttlEl) ttlEl.textContent = `🔎 副驾账本溯源 · ${entry.domain || ""}/${entry.scope || ""}`;
    if (bdgEl) bdgEl.textContent = `${tid} · ${entry.gewu_actor || entry.engine || "copilot"} · ${entry.ts || ""}`;
    const msgs = [];
    if (entry.user_prompt) {
      msgs.push({ role: "user", turn_id: tid, text: entry.user_prompt, linked_files: entry.linked_files || [], ts: entry.ts_start || entry.ts || "" });
    }
    msgs.push({
      role: "assistant",
      turn_id: tid,
      reasoning: entry.reasoning_summary || "",
      reasoning_ms: entry.reasoning_ms || 0,
      tools: entry.tools || [],
      text: entry.assistant_reply || entry.error || (entry.interrupted ? "（已由用户中断）" : ""),
      model: entry.model || entry.engine || "",
      tokens: entry.tokens || {},
      escalation: entry.escalation || null,
      watchdog: entry.watchdog || null,
    });
    renderHistoryItemsIntoContainer(bodyEl, msgs, { attachPatches: false });
    modal.classList.remove("hidden");
  } catch (_err) {
    showToast(`溯源轮次 ${tid} 失败`, 2200);
  }
}

// ================= Plain-Language Deterministic Translator =================

const OBJ_PLAIN_DICT = {
  source: { icon: "📚", label: "来源文献" },
  atomic: { icon: "⚛️", label: "原子命题" },
  moc: { icon: "🗺️", label: "概念地图" },
  artifact: { icon: "📦", label: "研究交付包" },
  inquiry: { icon: "🔎", label: "研究问询" },
  project: { icon: "📁", label: "课题清单" },
  figure: { icon: "🖼️", label: "图解卡片" },
  slip: { icon: "🔖", label: "书签笔记" },
  prd: { icon: "📄", label: "原始需求文档" },
  strategy: { icon: "🧭", label: "设计策略" },
  scenario: { icon: "🎬", label: "业务场景" },
  requirement: { icon: "📋", label: "需求规格" },
  spec: { icon: "📦", label: "交付规格包" },
  group: { icon: "🗂️", label: "业务模块" },
  page: { icon: "🖥️", label: "页面主规格" },
  data_rule: { icon: "📐", label: "数据契约" },
  prototype: { icon: "🎨", label: "交互原型" },
  theme: { icon: "🎭", label: "视觉主题" },
  component: { icon: "🧩", label: "公共组件" },
  intake: { icon: "📥", label: "原始立项资料" },
  tech_review: { icon: "🛠️", label: "技术风险评估" },
  biz_review: { icon: "⚖️", label: "商务合规评估" },
  release: { icon: "📦", label: "最终发布包" },
  analysis: { icon: "📊", label: "分析报告" },
  deliverable: { icon: "📦", label: "最终交付物" },
  brief: { icon: "📝", label: "需求简报" },
  work: { icon: "🛠️", label: "主体执行产出" },
  package: { icon: "📦", label: "综合交付包" },
  report: { icon: "📑", label: "审计报告" },
  finding: { icon: "⚠️", label: "问题发现" },
  sys_ticket: { icon: "🛠️", label: "系统变更单" },
  proc_ticket: { icon: "⚙️", label: "协同执行单" },
  dlv_ticket: { icon: "📦", label: "交付签收包" },
  dec_ticket: { icon: "⚖️", label: "裁决记录" },
  msg_ticket: { icon: "💬", label: "沟通留言" },
  item: { icon: "📄", label: "输入事项" },
  output: { icon: "📦", label: "最终成果包" },
};

const STATUS_PLAIN_DICT = {
  draft: "草稿", pending: "待处理", open: "已开启", active: "已生效",
  framing: "构思中", drafting: "起草中", in_progress: "执行中", in_review: "评审中",
  revising: "修订中", returned: "已退回", remediating: "整改中", confirmed: "已确认",
  approved: "已批准", verified: "已复核", frozen: "已冻结", published: "已发布",
  done: "已完工", closed: "已结项", archived: "已归档", fixed: "已修复",
  waived: "已豁免", completed: "已完成", paused: "已暂停", provisional: "试运行",
};

const COND_VALUE_PLAIN = {
  prototype: "带交互原型交付", direct: "纯规则直出（免画原型）",
  interactive_focus: "互动快速聚焦研报", autonomous_deliberation: "自主深度论证研报",
  general_research: "通用深研报告", adopted_note: "收编归档笔记",
  standard: "标准全量通道", expedited: "加急快速通道", fast: "快速通道",
};

const COND_FIELD_PLAIN = {
  delivery_mode: "交付方式", report_framework: "研究模式",
  track: "办理通道", mode: "执行模式", risk_level: "风险等级",
};

function objPlainInfo(objKey, objsMap) {
  const k = String(objKey || "").trim();
  const sp = (objsMap && objsMap[k]) || {};
  const dict = OBJ_PLAIN_DICT[k];
  const pfx = sp.prefix ? `（${sp.prefix}）` : "";
  if (dict) return { icon: dict.icon, name: dict.label, full: `${dict.label}${pfx}`, isPkg: sp.role === "package" };
  return { icon: sp.role === "package" ? "📦" : "📄", name: k, full: `${k}${pfx}`, isPkg: sp.role === "package" };
}

function statusPlainList(arr) {
  if (!Array.isArray(arr) || !arr.length) return "";
  const activeOnly = arr.filter((s) => !["offline", "retired", "cancelled", "superseded"].includes(s));
  const list = (activeOnly.length ? activeOnly : arr).map((s) => STATUS_PLAIN_DICT[s] || s);
  return list.slice(0, 3).join(" / ") + (list.length > 3 ? " 等" : "");
}

function translateConditionWhen(expr, idx = 0) {
  const raw = String(expr || "").trim();
  const letter = String.fromCharCode(65 + (idx % 26));
  const m = raw.match(/(?:pkg|card)\.([a-zA-Z0-9_]+)\s*==\s*["']([^"']+)["']/);
  if (m) {
    const fld = COND_FIELD_PLAIN[m[1]] || m[1];
    const val = COND_VALUE_PLAIN[m[2]] || m[2];
    return { short: `选「${val}」`, title: `情况 ${letter}：当${fld}选「${val}」时` };
  }
  return { short: raw.slice(0, 20), title: `情况 ${letter}：满足「${raw}」时` };
}

function extractRubricBullets(mdText, maxItems = 4) {
  const raw = String(mdText || "").replace(/\r\n/g, "\n").trim();
  if (!raw) return [];
  const bullets = [];
  raw.split("\n").forEach((ln) => {
    const s = ln.trim();
    if (!s || s.startsWith("#") || s.startsWith("---")) return;
    const cleaned = s.replace(/^[-*•]\s+/, "").replace(/^\d+\.\s+/, "").replace(/[`*]/g, "").trim();
    if (cleaned.length >= 4) bullets.push(cleaned);
  });
  return bullets.slice(0, maxItems);
}

function translateQuestionPolicy(qpol, gatesOrder = []) {
  const qp = String(qpol || "").trim().toUpperCase();
  if (!qp || qp === "H") {
    return { level: "hard", icon: "🛑", short: "必清疑问", text: "本关必须清零所有疑问，否则不准过关" };
  }
  const m = qp.match(/^D->(.+)$/);
  if (m) {
    const tgt = m[1].trim();
    const tIdx = gatesOrder.findIndex((id) => id.toUpperCase() === tgt);
    const lbl = tIdx >= 0 ? `第 ${tIdx + 1} 关（${gatesOrder[tIdx]}）` : `「${tgt}」`;
    return { level: "defer", icon: "💬", short: `疑问延至 ${tgt}`, text: `允许带疑问先往下走（到 ${lbl} 终审前清零即可）` };
  }
  return { level: "defer", icon: "💬", short: "按策略消疑", text: `疑问按规则「${qpol}」跟进处理` };
}

function translateSignoff(gate) {
  if (gate.human_signoff_required && gate.freeze_on_signoff) {
    return { isHuman: true, icon: "✍️", short: "需你盖章锁定", text: "需你亲手盖章放行（盖章后整包自动锁定防篡改）" };
  }
  if (gate.human_signoff_required) {
    return { isHuman: true, icon: "✍️", short: "需你亲手拍板", text: "需你亲手确认盖章后才允许进入下一步" };
  }
  return { isHuman: false, icon: "🤖", short: "AI 自动放行", text: "检查全部达标后由 AI 自动放行，无需手动干预" };
}

function translateHomework(gate, objsMap) {
  const reqs = Array.isArray(gate.required_objects) ? gate.required_objects : [];
  const tgts = Array.isArray(gate.target_types) ? gate.target_types : [];
  const stIn = gate.status_in && typeof gate.status_in === "object" ? gate.status_in : {};
  const list = reqs.length ? reqs : tgts;
  if (!list.length) return { short: "核查本阶段产出", text: "按本关规则核查当前阶段所有已提交内容" };
  const parts = list.map((k) => {
    const info = objPlainInfo(k, objsMap);
    const stTxt = statusPlainList(stIn[k]);
    return stTxt ? `「${info.full}」（推进到“${stTxt}”状态）` : `「${info.full}」`;
  });
  const shortNames = list.slice(0, 2).map((k) => objPlainInfo(k, objsMap).name).join(" + ") + (list.length > 2 ? " 等" : "");
  return { short: `交：${shortNames}`, text: `需产出并提交 ${parts.join("、")}` };
}

function translateGateToPlain(gate, detail, stepNum) {
  const objsMap = detail?.objects || {};
  const rubrics = detail?.rubrics || {};
  const gates = detail?.gates || [];
  const gatesOrder = gates.map((g) => g.id);
  const byId = Object.fromEntries(gates.map((g) => [g.id, g]));
  const dagLoopbacks = ((detail?.dag?.loopbacks) || []).filter((lb) => lb.from === gate.id);

  const hw = translateHomework(gate, objsMap);
  const qRule = translateQuestionPolicy(gate.question_policy, gatesOrder);
  const signRule = translateSignoff(gate);
  const rubBullets = gate.rubric ? extractRubricBullets(rubrics[gate.rubric], 5) : [];
  const deps = Array.isArray(gate.depends_on) ? gate.depends_on : [];
  const depText = deps.length
    ? `须先通过 ${deps.map((d) => {
        const di = gatesOrder.indexOf(d);
        const dn = byId[d]?.name || d;
        return di >= 0 ? `第 ${di + 1} 关「${dn.slice(0, 14)}」` : `「${d}」`;
      }).join(" 与 ")}`
    : "流程起点，可直接开始";

  const freshnessText = gate.enforce_upstream_freshness
    ? "若上游资料后来改过，本关结论自动标黄须同步复核"
    : "不强制上游改动联动重审";

  const routes = (gate.conditional_checks || []).map((cc, idx) => {
    const ct = translateConditionWhen(cc.when, idx);
    const cReqs = Array.isArray(cc.required_objects) && cc.required_objects.length
      ? "需提交：" + cc.required_objects.map((k) => `「${objPlainInfo(k, objsMap).full}」`).join("、")
      : "沿用本关默认产出物要求";
    const cRub = cc.rubric ? extractRubricBullets(rubrics[cc.rubric], 3) : [];
    return { short: ct.short, title: ct.title, homework: cReqs, rubricBullets: cRub };
  });

  const isLight = !gate.human_signoff_required && !gate.rubric && !routes.length && !dagLoopbacks.length && deps.length <= 1;

  return {
    stepNum, isLight, homework: hw, questionRule: qRule, signoffRule: signRule,
    depText, freshnessText, hasFreshness: !!gate.enforce_upstream_freshness,
    isPackageScope: gate.gate_scope === "package", rubricBullets: rubBullets,
    hasRubric: !!gate.rubric, routes, loopbacks: dagLoopbacks,
  };
}

// ================= Top Chrome, Rail & Breadcrumb =================

const _URL_PARAMS = new URLSearchParams(window.location.search);
const _RAW_URL_PATH = (_URL_PARAMS.get("path") || "").replace(/^\/+/, "");
const _IS_BROWSER_JOURNAL = _URL_PARAMS.get("mode") === "journal" || _RAW_URL_PATH.startsWith("__journal__/");
const _IS_BROWSER_READER = !_IS_BROWSER_JOURNAL && _URL_PARAMS.get("mode") === "reader";
const _IS_BROWSER_STANDALONE = _IS_BROWSER_READER || _IS_BROWSER_JOURNAL;
const _INITIAL_READER_PATH = _IS_BROWSER_JOURNAL ? "" : _RAW_URL_PATH;

function applyVolReadingMode() {
  const shell = $("webos-shell");
  if (!shell) return;
  if (_IS_BROWSER_STANDALONE) {
    shell.classList.add("browser-reader-mode");
    state.copilotOpen = false;
  }
  const inDeliv = state.activeNav === "deliverables";
  const inDocSub = state.activeNav === "domains" && state.domSubView === "deliverable";
  const mode = inDeliv ? (state.volReadingMode || "normal") : "normal";

  shell.classList.toggle("reading-compact", !_IS_BROWSER_STANDALONE && mode === "compact");
  shell.classList.toggle("reading-immersive", !_IS_BROWSER_STANDALONE && mode === "immersive");
  shell.classList.toggle("vol-tree-hidden", inDeliv && !!state.volTreeHidden);

  const openBrBtn = $("btn-vol-open-browser");
  if (openBrBtn) {
    openBrBtn.classList.toggle("hidden", _IS_BROWSER_STANDALONE || !(inDeliv || inDocSub));
  }

  const cycleBtn = $("btn-vol-reading-cycle");
  if (cycleBtn) {
    cycleBtn.classList.toggle("hidden", _IS_BROWSER_STANDALONE || !inDeliv);
    cycleBtn.textContent = mode === "normal" ? "⤢ 收起顶栏" : (mode === "compact" ? "⛶ 沉浸三栏" : "✕ 退出沉浸");
    cycleBtn.classList.toggle("active", mode !== "normal");
  }

  const fab = $("vol-immerse-fab");
  if (fab) {
    fab.classList.toggle("hidden", !inDeliv || mode === "normal");
  }
  const nextBtn = $("btn-fab-next-mode");
  if (nextBtn) {
    if (mode === "compact") {
      nextBtn.textContent = "⛶ 沉浸三栏";
      nextBtn.title = "再点一下进入全屏三栏沉浸阅读（树 · 文档 · 副驾）";
      nextBtn.classList.add("primary");
    } else {
      nextBtn.textContent = "↙ 退出沉浸";
      nextBtn.title = "退出三栏沉浸阅读 (Esc)";
      nextBtn.classList.remove("primary");
    }
  }
  const osFsBtn = $("btn-fab-os-fs");
  if (osFsBtn) {
    osFsBtn.classList.toggle("hidden", mode !== "immersive");
    const isFs = !!document.fullscreenElement;
    osFsBtn.textContent = isFs ? "↙ 退出整屏" : "⤢ 整屏";
    osFsBtn.classList.toggle("active", isFs);
  }
  const restoreBtn = $("btn-fab-restore");
  if (restoreBtn) {
    restoreBtn.classList.toggle("hidden", mode === "immersive");
  }
  const treeBtn = $("btn-fab-toggle-tree");
  if (treeBtn) {
    treeBtn.textContent = state.volTreeHidden ? "◨ 显示树" : "◧ 藏树";
    treeBtn.classList.toggle("active", !!state.volTreeHidden);
  }
}

function setVolReadingMode(nextMode) {
  const target = ["normal", "compact", "immersive"].includes(nextMode) ? nextMode : "normal";
  state.volReadingMode = target;
  if (target === "immersive") {
    // Ensure 3-column immersive mode shows Tree + Doc + Copilot
    state.volTreeHidden = false;
    state.centerCollapsed = false;
    state.copilotOpen = true;
    renderChrome();
  } else if (target === "normal") {
    state.volTreeHidden = false;
    if (document.fullscreenElement && document.exitFullscreen) {
      document.exitFullscreen().catch(() => {});
    }
  }
  applyVolReadingMode();
}

function cycleVolReadingMode() {
  if (state.volReadingMode === "normal") setVolReadingMode("compact");
  else if (state.volReadingMode === "compact") setVolReadingMode("immersive");
  else setVolReadingMode("normal");
}

function switchNav(nav) {
  if (typeof ctx.saveActiveDocScrollPos === "function") ctx.saveActiveDocScrollPos();
  if (nav !== "domains") discardEphemeralIfUntouched();
  if (nav !== "deliverables" && state.volReadingMode !== "normal") {
    setVolReadingMode("normal");
  }
  state.activeNav = nav;
  if (state.centerCollapsed) state.centerCollapsed = false;
  if (nav === "domains" && state.domSubView !== "overview" && !state.selectedDomainId && state.domSubView !== "create_draft") {
    state.domSubView = "overview";
  }
  document.querySelectorAll(".stage-view").forEach((el) => el.classList.remove("active"));
  const vw = $(`view-${nav}`);
  if (vw) vw.classList.add("active");
  document.querySelectorAll(".rail-nav-btn").forEach((b) => b.classList.toggle("active", b.dataset.nav === nav));

  if (nav === "domains") renderDomainsSpace();
  if (nav === "tasks") loadTasksCenter();
  if (nav === "deliverables") loadVolumeBrowser();
  if (nav === "journal") loadWorkJournal();
  if (nav === "peer") loadPeerStage();
  if (nav === "skills") loadPacks();
  renderChrome();
  renderCopilotContext();
}

async function confirmDiscardDirtyDoc(targetPath = "") {
  if (!state.dirtyEditorPath) return true;
  if (targetPath && state.dirtyEditorPath === targetPath) return true;
  const ok = await uiConfirm({
    title: "放弃未保存修改？",
    description: `当前文档「${state.dirtyEditorPath.split("/").pop() || state.dirtyEditorPath}」有尚未保存的修改，离开后将丢失这些改动。`,
    confirmText: "放弃并离开",
    cancelText: "继续编辑",
    danger: true,
  });
  if (!ok) return false;
  state.dirtyEditorPath = "";
  state.dirtyEditorText = null;
  return true;
}

async function goDomainsHome() {
  if (!(await confirmDiscardDirtyDoc())) return;
  discardEphemeralIfUntouched();
  state.activeNav = "domains";
  state.domSubView = "overview";
  state.domDrawerMode = "";
  switchNav("domains");
}

async function openDomainDetail(domainId, { tab = "tasks" } = {}) {
  if (!(await confirmDiscardDirtyDoc())) return;
  await discardEphemeralIfUntouched();
  state.activeNav = "domains";
  state.selectedDomainId = domainId;
  state.domSubView = "detail";
  state.domTab = tab;
  state.domDrawerMode = "";
  state.selectedGateId = "";
  switchNav("domains");
  await loadDomainDetail(domainId);
}

async function openTaskSideQuest(domainId, scopeId, title = "", { file = "", topic = "", skipDiscard = false } = {}) {
  if (file) {
    await openDeliverableView(domainId, scopeId, title, file, { topic, skipDiscard });
    return;
  }
  if (!skipDiscard && (!state.ephemeralTask || state.ephemeralTask.scope !== scopeId)) {
    await discardEphemeralIfUntouched();
  }
  const cleanTopic = (v) => (v && v !== "default" && v !== "0000-default") ? v : "";
  if (state.domDetail?.domain?.domain_id !== domainId) {
    state.domDetail = null;
  }
  state.activeNav = "domains";
  state.selectedDomainId = domainId;
  state.activeTaskDomain = domainId;
  state.activeTaskScope = scopeId || "default";
  state.activeTaskTopic = cleanTopic(topic) || cleanTopic(scopeId);
  state.activeTaskTitle = title || cleanTopic(topic) || cleanTopic(scopeId) || "知识主仓";
  state.activeTaskDisplayDir = `${domainId}/${scopeId || "default"}/G01-dropzone`;
  state.domSubView = "task";
  state.studioViewMode = "read";
  state.taskDelivFilter = "gate";
  state.showTaskRefs = false;
  switchNav("domains");
  await ensureLazyModule("domain-views");
  await Promise.all([
    loadDomainDetail(domainId),
    loadVaultTree(),
    syncCopilotSessionForTask(domainId, state.activeTaskScope),
  ]);
  const liveTask = (state.domDetail?.live_tasks || []).find((t) => t.scope === state.activeTaskScope) || null;
  const gates = state.domDetail?.gates || [];
  state.taskSelectedGateId = liveTask?.current_gate || gates[0]?.id || "";
  const files = collectFilesForActiveTask();
  const selIdx = Math.max(0, gates.findIndex((g) => g.id === state.taskSelectedGateId));
  const linked = gates[selIdx] ? filterFilesForGate(files, gates[selIdx], state.domDetail, selIdx + 1) : files.all;
  const firstInline = linked[0] || files.deliverables[0] || files.all[0];
  if (firstInline) {
    await openFileInTaskSideQuest(firstInline.rel_path, { silent: true });
  } else {
    state.activeFile = "";
    renderDomainsSpace();
  }
  renderChrome();
  renderCopilotContext();
}

async function openDeliverableView(domainId, scopeId, title = "", relPath = "", { topic = "", skipDiscard = false } = {}) {
  if (!skipDiscard && (!state.ephemeralTask || state.ephemeralTask.scope !== scopeId)) {
    await discardEphemeralIfUntouched();
  }
  const cleanTopic = (v) => (v && v !== "default" && v !== "0000-default") ? v : "";
  const prevDom = state.activeTaskDomain;
  const prevSc = state.activeTaskScope;
  state.activeNav = "domains";
  state.selectedDomainId = domainId;
  state.activeTaskDomain = domainId;
  state.activeTaskScope = scopeId || "default";
  state.activeTaskTopic = cleanTopic(topic) || cleanTopic(scopeId);
  state.activeTaskTitle = title || cleanTopic(topic) || cleanTopic(scopeId) || "当前任务";
  state.activeTaskDisplayDir = `${domainId}/${scopeId || "default"}/G01-dropzone`;
  state.domSubView = "deliverable";
  state.studioViewMode = "read";
  state.delivGateFilter = "";
  switchNav("domains");
  await ensureLazyModule("domain-views");
  const jobs = [loadVaultTree(), syncCopilotSessionForTask(domainId, state.activeTaskScope)];
  if (!state.domDetail || state.domDetail.domain?.domain_id !== domainId) {
    jobs.push(loadDomainDetail(domainId));
  }
  await Promise.all(jobs);
  let targetFile = relPath;
  if (!targetFile) {
    const taskFiles = collectFilesForActiveTask();
    const firstFile = taskFiles.deliverables[0] || taskFiles.drafts[0] || taskFiles.references[0];
    if (firstFile) targetFile = firstFile.rel_path;
  }
  if (targetFile) {
    await openFileInTaskSideQuest(targetFile, { silent: true });
  } else {
    state.activeFile = "";
    renderDomainsSpace();
  }
  renderChrome();
  renderCopilotContext();
}

async function returnToTaskFromDeliverable() {
  if (typeof ctx.saveActiveDocScrollPos === "function") ctx.saveActiveDocScrollPos();
  if (!(await confirmDiscardDirtyDoc())) return;
  state.activeNav = "domains";
  state.domSubView = "task";
  if (!state.taskSelectedGateId) {
    const liveTask = (state.domDetail?.live_tasks || []).find((t) => t.scope === state.activeTaskScope) || null;
    const gates = state.domDetail?.gates || [];
    state.taskSelectedGateId = liveTask?.current_gate || gates[0]?.id || "";
  }
  renderChrome();
  renderDomainsSpace();
  renderCopilotContext();
}

function isGatePassedStatus(st) {
  const s = String(st || "").trim().toUpperCase();
  return s === "PASS" || s === "PASSED" || s === "WARN_PASS";
}

function renderLeftRailFileTree(box) {
  if (!box) return;
  const prevScrollTop = box.scrollTop;
  const frag = document.createDocumentFragment();

  const backBtn = document.createElement("button");
  backBtn.className = "rail-back-btn";
  backBtn.textContent = "← 返回任务";
  backBtn.onclick = () => returnToTaskFromDeliverable();
  frag.appendChild(backBtn);

  const files = collectFilesForActiveTask();
  const gates = state.domDetail?.gates || [];
  const liveTask = (state.domDetail?.live_tasks || []).find((t) => t.scope === state.activeTaskScope) || null;
  const gStates = Object.fromEntries(((liveTask?.gate_states) || []).map((gs) => [gs.id, gs]));

  const head = document.createElement("div");
  head.className = "rail-tree-head";
  head.innerHTML = `
    <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${escapeHtml(state.activeTaskTitle || state.activeTaskScope)}">📂 ${escapeHtml(state.activeTaskScope || state.activeTaskTitle)}</span>
    <button id="rail-tree-new-draft" class="rail-plus-btn" title="新建草稿">＋</button>
  `;
  head.querySelector("#rail-tree-new-draft").onclick = () => promptCreateTaskDraft(files.baseDraftDir, { openInDeliverable: true });
  frag.appendChild(head);

  // Gate Filter Pills right under task header (全部 | G01 | G02 | G03 ...)
  if (gates.length) {
    const fRow = document.createElement("div");
    fRow.className = "rail-gate-filters";
    const mkPill = (label, gid, isPassed = false, titleTxt = "") => {
      const b = document.createElement("button");
      b.className = "rail-gate-pill" + (state.delivGateFilter === gid ? " active" : "") + (isPassed ? " passed" : "");
      b.textContent = isPassed ? `${label}✓` : label;
      if (titleTxt) b.title = titleTxt;
      b.onclick = () => {
        state.delivGateFilter = gid;
        renderLeftRailFileTree(box);
      };
      return b;
    };
    fRow.appendChild(mkPill("全部", "", false, "显示本任务全部交付物"));
    gates.forEach((g) => {
      const gs = gStates[g.id];
      const passed = !gs?.vacuous_bypass && (isGatePassedStatus(gs?.status) || !!liveTask?.all_gates_passed);
      fRow.appendChild(mkPill(fmtGateCode(g.id), g.id, passed, fmtGateFull(g.id, g.name)));
    });
    frag.appendChild(fRow);
  }

  let visibleAll = files.all;
  if (state.delivGateFilter) {
    const gIdx = gates.findIndex((g) => g.id === state.delivGateFilter);
    const selG = gIdx >= 0 ? gates[gIdx] : null;
    if (selG) {
      visibleAll = filterFilesForGate(files, selG, state.domDetail, gIdx + 1);
    }
  }
  const visSet = new Set(visibleAll.map((f) => f.rel_path));

  const gWrap = document.createElement("div");
  gWrap.className = "rail-tree-groups";
  const g01aFiles = files.drafts.filter((f) => visSet.has(f.rel_path) && f.short_path.toLowerCase().includes("dropzone"));
  const otherDrafts = files.drafts.filter((f) => visSet.has(f.rel_path) && !f.short_path.toLowerCase().includes("dropzone"));
  const delivItems = files.deliverables.filter((f) => visSet.has(f.rel_path));
  const refItems = files.references.filter((f) => visSet.has(f.rel_path));
  const sections = [
    { label: "📥 G01-dropzone", items: g01aFiles },
    { label: "📦 交付物", items: delivItems },
    { label: "✏️ 工作台草稿", items: otherDrafts },
    { label: "🗂️ 参考", items: refItems },
  ];
  let anyFile = false;
  sections.forEach((sec) => {
    if (!sec.items.length) return;
    anyFile = true;
    const grp = document.createElement("div");
    grp.innerHTML = `<div class="tree-folder-lbl"><span>${sec.label}</span><span>${sec.items.length}</span></div>`;
    sec.items.forEach((f) => {
      const b = document.createElement("button");
      b.className = "tree-file-btn" + (f.rel_path === state.activeFile ? " active" : "");
      b.title = f.rel_path;
      const ico = f.writable ? "✏️" : (f.unlocked ? "🔓" : "📄");
      const signMark = f.signed ? `<span class="tree-signed-dot" title="已签批">✓</span>` : "";
      b.innerHTML = `<span class="tree-file-name">${ico} ${escapeHtml(f.card_title || f.display_name)}</span>${signMark}`;
      b.onclick = () => openFileInTaskSideQuest(f.rel_path);
      grp.appendChild(b);
    });
    gWrap.appendChild(grp);
  });
  if (files.manifestRel && !state.delivGateFilter) {
    const mfGrp = document.createElement("div");
    mfGrp.innerHTML = `<div class="tree-folder-lbl"><span>📋 任务清单</span></div>`;
    const mb = document.createElement("button");
    mb.className = "tree-file-btn" + (files.manifestRel === state.activeFile ? " active" : "");
    mb.innerHTML = `<span class="tree-file-name">📋 MANIFEST</span>`;
    mb.title = files.manifestRel;
    mb.onclick = () => openFileInTaskSideQuest(files.manifestRel);
    mfGrp.appendChild(mb);
    gWrap.appendChild(mfGrp);
    anyFile = true;
  }
  if (!anyFile) {
    gWrap.innerHTML = `<div class="muted-sm" style="padding:10px 6px">${state.delivGateFilter ? `当前门禁 ${fmtGateCode(state.delivGateFilter)} 暂无文件。` : "目录为空。"}</div>`;
  }
  frag.appendChild(gWrap);
  box.replaceChildren(frag);
  if (prevScrollTop > 0) {
    box.scrollTop = prevScrollTop;
    requestAnimationFrame(() => { box.scrollTop = prevScrollTop; });
  }
}

function openFullCanvasCreateDomain(prefillPrompt = "") {
  state.activeNav = "domains";
  state.domSubView = "create_draft";
  state.createDraftStage = 1;
  state.createDraftPreview = null;
  state.createDraftSelectedGateId = "";
  state.createDraftSpec = {
    title: "",
    domain_id: "",
    cli_alias: "",
    template: "parallel_branches",
    story_summary: "",
    prompt: prefillPrompt || "",
  };
  switchNav("domains");
  if (!state.copilotOpen) toggleCopilot(true);
}

function renderChrome() {
  // Recent Tasks & Deliverables inside Header Quick-Jump Popover
  const rtBox = $("rail-recent-tasks");
  if (rtBox) {
    rtBox.innerHTML = "";
    const recTasks = state.recentTasks || [];
    if (!recTasks.length) {
      rtBox.innerHTML = `<div class="muted-sm" style="padding:6px 10px">暂无最近任务</div>`;
    } else {
      recTasks.slice(0, 7).forEach((t) => {
        const btn = document.createElement("button");
        const isAct = state.activeNav === "domains" && (state.domSubView === "task" || state.domSubView === "deliverable") && state.activeTaskDomain === t.domain && state.activeTaskScope === t.scope;
        btn.className = "rail-dom-btn" + (isAct ? " active" : "");
        btn.title = `${t.domain} / ${t.scope}`;
        btn.innerHTML = `<span class="rail-dom-name">${domainIconHtml(t.domain, 15)} ${escapeHtml(t.title || t.scope)}</span><span class="muted-sm mono">${Number(t.deliverables_count || 0)}</span>`;
        btn.onclick = () => {
          closeRecentPopover();
          openTaskSideQuest(t.domain, t.scope, t.title || t.scope, { topic: t.topic || "" });
        };
        rtBox.appendChild(btn);
      });
    }
  }

  const rdBox = $("rail-recent-deliverables");
  if (rdBox) {
    rdBox.innerHTML = "";
    const recDelivs = state.recentDeliverables || [];
    if (!recDelivs.length) {
      rdBox.innerHTML = `<div class="muted-sm" style="padding:6px 10px">暂无交付物</div>`;
    } else {
      recDelivs.slice(0, 7).forEach((f) => {
        const btn = document.createElement("button");
        const isAct = state.activeNav === "domains" && state.domSubView === "deliverable" && state.activeFile === f.rel_path;
        btn.className = "rail-dom-btn" + (isAct ? " active" : "");
        btn.title = `${f.task_title} · ${f.rel_path}`;
        btn.innerHTML = `<span class="rail-dom-name">${f.bucket === "deliverables" ? "📦" : "📄"} ${escapeHtml(f.display_name)}</span>`;
        btn.onclick = () => {
          closeRecentPopover();
          openDeliverableView(f.domain, f.scope, f.task_title || f.scope, f.rel_path, { topic: f.topic || "" });
        };
        rdBox.appendChild(btn);
      });
    }
  }

  // Exit sub-view button
  const exitBtn = $("btn-exit-subview");
  if (exitBtn) {
    if (state.activeNav === "domains" && state.domSubView === "deliverable") {
      exitBtn.textContent = "← 返回任务";
      exitBtn.classList.remove("hidden");
      exitBtn.onclick = () => returnToTaskFromDeliverable();
    } else if (state.activeNav === "domains" && state.domSubView === "task") {
      exitBtn.textContent = "← 返回舱全景";
      exitBtn.classList.remove("hidden");
      exitBtn.onclick = () => openDomainDetail(state.selectedDomainId);
    } else if (state.activeNav === "domains" && state.domSubView === "create_draft") {
      exitBtn.textContent = "✕ 取消建舱";
      exitBtn.classList.remove("hidden");
      exitBtn.onclick = () => goDomainsHome();
    } else if (state.activeNav === "journal" && state.journal?.mode === "page") {
      exitBtn.textContent = "← 返回日志流";
      exitBtn.classList.remove("hidden");
      exitBtn.onclick = () => { state.journal.mode = "stream"; state.journal.activePageName = ""; loadWorkJournal(); };
    } else {
      exitBtn.classList.add("hidden");
    }
  }

  // Copilot & Center Stage Collapse visibility
  $("right-copilot")?.classList.toggle("hidden", !state.copilotOpen);
  $("btn-toggle-copilot")?.classList.toggle("active", state.copilotOpen);
  $("workspace-grid")?.classList.toggle("copilot-closed", !state.copilotOpen);
  $("workspace-grid")?.classList.toggle("center-collapsed", !!state.centerCollapsed);
  const cBtn = $("btn-toggle-center");
  if (cBtn) {
    cBtn.textContent = state.centerCollapsed ? "◨" : "◧";
    cBtn.title = state.centerCollapsed ? "展开主区域 (⌘\\)" : "专注副驾模式 (⌘\\)";
    cBtn.classList.toggle("active", !!state.centerCollapsed);
  }
  const ceBtn = $("btn-copilot-expand");
  if (ceBtn) {
    ceBtn.textContent = state.centerCollapsed ? "◨" : "◧";
    ceBtn.title = state.centerCollapsed ? "展开主区域 (⌘\\)" : "专注副驾模式 (⌘\\)";
  }
  applyVolReadingMode();

  // Hierarchical Breadcrumb
  const bc = $("breadcrumb-bar");
  if (!bc) return;
  bc.innerHTML = "";
  const addCrumb = (label, onClick, iconHtml = "") => {
    if (bc.children.length > 0) {
      const sep = document.createElement("span");
      sep.className = "crumb-sep";
      sep.textContent = "›";
      bc.appendChild(sep);
    }
    const el = document.createElement(onClick ? "button" : "span");
    el.className = onClick ? "crumb-link" : "crumb-current";
    if (iconHtml) {
      el.innerHTML = `${iconHtml}<span>${escapeHtml(label)}</span>`;
    } else {
      el.textContent = label;
    }
    if (onClick) el.onclick = onClick;
    bc.appendChild(el);
  };

  const workpodsIco = viIconHtml("mono", 14);
  const chronicleIco = viIconHtml("chronicle", 15);
  if (state.activeNav === "domains") {
    if (state.domSubView === "overview") {
      addCrumb("工作舱", null, workpodsIco);
    } else if (state.domSubView === "create_draft") {
      addCrumb("工作舱", () => goDomainsHome(), workpodsIco);
      addCrumb(state.createDraftStage === 2 ? "📝 新建舱 · 门禁示意草稿" : "✨ 新建舱", null);
    } else if (state.domSubView === "detail") {
      const dm = state.domDetail?.domain || state.domOverview.find((x) => x.domain_id === state.selectedDomainId);
      addCrumb("工作舱", () => goDomainsHome(), workpodsIco);
      addCrumb(dm?.title || state.selectedDomainId, null, domainIconHtml(dm, 15));
    } else if (state.domSubView === "task") {
      const dm = state.domDetail?.domain || state.domOverview.find((x) => x.domain_id === state.selectedDomainId);
      addCrumb("工作舱", () => goDomainsHome(), workpodsIco);
      addCrumb(dm?.title || state.selectedDomainId, () => openDomainDetail(state.selectedDomainId), domainIconHtml(dm, 15));
      addCrumb(`📋 ${state.activeTaskTitle || state.activeTaskScope}`, null);
    } else if (state.domSubView === "deliverable") {
      const dm = state.domDetail?.domain || state.domOverview.find((x) => x.domain_id === state.selectedDomainId);
      const fname = (state.activeFile || "").split("/").pop() || "交付物";
      addCrumb("工作舱", () => goDomainsHome(), workpodsIco);
      addCrumb(dm?.title || state.selectedDomainId, () => openDomainDetail(state.selectedDomainId), domainIconHtml(dm, 15));
      addCrumb(`📋 ${state.activeTaskTitle || state.activeTaskScope}`, () => returnToTaskFromDeliverable());
      addCrumb(`📄 ${fname}`, null);
    }
  } else if (state.activeNav === "tasks") {
    addCrumb("⚡ 实时任务", null);
  } else if (state.activeNav === "deliverables") {
    if (!state.volSelectedPath) {
      addCrumb("▤ 交付物", null);
    } else {
      addCrumb("▤ 交付物", () => {
        state.volSelectedPath = "";
        state.volSelectedType = "";
        state.volSelectedFileMeta = null;
        renderVolumeBrowser();
        renderChrome();
        renderCopilotContext();
      });
      const segs = state.volSelectedPath.split("/").filter(Boolean);
      segs.forEach((seg, idx) => {
        const prefix = segs.slice(0, idx + 1).join("/");
        const isLast = idx === segs.length - 1;
        if (isLast) {
          addCrumb(seg, null);
        } else {
          addCrumb(seg, () => selectVolumeDir(prefix));
        }
      });
    }
  } else if (state.activeNav === "journal") {
    const jst = state.journal;
    if (jst?.mode === "page" && jst.activePageName) {
      addCrumb("工作日志", () => { jst.mode = "stream"; jst.activePageName = ""; loadWorkJournal(); }, chronicleIco);
      addCrumb(`📄 ${jst.activePageName}`, null);
    } else {
      addCrumb("工作日志", null, chronicleIco);
    }
  } else if (state.activeNav === "peer") {
    addCrumb("🌐 协同广场", null);
  } else if (state.activeNav === "skills") {
    addCrumb("🧩 技能与规范", null);
  }
}

function toggleCopilot(force) {
  state.copilotOpen = (typeof force === "boolean") ? force : !state.copilotOpen;
  if (!state.copilotOpen && state.centerCollapsed) {
    state.centerCollapsed = false;
  }
  renderChrome();
}

function toggleCenterCollapse(force) {
  state.centerCollapsed = (typeof force === "boolean") ? force : !state.centerCollapsed;
  if (state.centerCollapsed) {
    if (state.volReadingMode && state.volReadingMode !== "normal") {
      setVolReadingMode("normal");
    }
    if (!state.copilotOpen) {
      state.copilotOpen = true;
    }
  }
  renderChrome();
}

// ================= Auto Context Pinning & Invisible Git in Right Copilot =================

function getAutoContextDescriptor() {
  if (state.activeNav === "deliverables") {
    if (state.volSelectedType === "file" && state.activeFile) {
      const fname = state.activeFile.split("/").pop() || state.activeFile;
      return {
        pin: "▤ 交付物",
        isDom: false,
        chips: [
          { label: "📝 总结此文件", action: "chat", prompt: `请阅读当前打开的文件（${state.activeFile}），帮我提炼核心要点。` },
          { label: "✍️ 润色建议", action: "prefill", prompt: `请结合当前文件（${fname}），帮我：` },
        ],
      };
    }
    return {
      pin: state.volSelectedPath ? `▤ ${state.volSelectedPath}` : "▤ 交付物数据卷",
      isDom: false,
      chips: [
        { label: "🏛️ 回工作舱", action: "prefill", prompt: "请帮我检查当前数据卷中有哪些待整理或待审批的交付物。" },
      ],
    };
  }
  if (state.activeNav === "journal") {
    const jName = state.journal?.mode === "page" ? state.journal?.activePageName : (state.journal?.activeDocKey || "").replace(/^journal:/, "");
    return {
      pin: jName ? `📓 ${jName}` : "📓 工作日志",
      isDom: false,
      chips: [
        { label: "📝 整理记录", action: "chat", prompt: `请阅读当前文档（${state.activeFile || jName || "工作日志"}），帮我整理成清晰的要点。` },
      ],
    };
  }
  if (state.activeNav === "peer") {
    return {
      pin: "🌐 协同广场",
      isDom: false,
      chips: [
        { label: "📥 查收件箱", action: "chat", prompt: "帮我检查当前协同收件箱里有哪些同事分享过来的域或交付包。" },
        { label: "✨ 新建舱", action: "create_domain" },
      ],
    };
  }
  if (state.activeNav === "skills") {
    return {
      pin: "🧩 技能与规范",
      isDom: false,
      chips: [
        { label: "🔍 查可用技能", action: "chat", prompt: "/gewu pack catalog" },
      ],
    };
  }
  if (state.domSubView === "create_draft") {
    const pr = state.createDraftPreview;
    const g = pr && state.createDraftSelectedGateId ? (pr.gates || []).find((x) => x.id === state.createDraftSelectedGateId) : null;
    if (pr && g) {
      return {
        pin: `📝 草稿 · ${g.id}`,
        isDom: true,
        chips: [
          { label: `🛑 必清疑问`, action: "chat", prompt: `请把草稿里的 ${g.id}（${g.name}）改成必须清零所有疑问（question_policy: "H"），返回完整 gewu-domain-patch 更新草稿预览。` },
          { label: `✍️ 改人签`, action: "chat", prompt: `请把草稿里的 ${g.id}（${g.name}）改成需人类亲手盖章放行并冻结，返回完整 gewu-domain-patch 更新草稿预览。` },
          { label: `↩ 加回跳环`, action: "chat", prompt: `请给草稿里的 ${g.id}（${g.name}）增加一条允许退回上一关返修的 loopback 回跳规则，返回完整 gewu-domain-patch 更新草稿预览。` },
        ],
      };
    }
    return {
      pin: pr ? `📝 ${pr.domain.title}` : "✨ 新建舱",
      isDom: true,
      chips: [
        { label: "🔀 加并行支干", action: "chat", prompt: "请在当前新建舱草稿中增加一条并行支干并汇合到终审门禁，返回 gewu-domain-patch 供我在全画布预览。" },
        { label: "↩ 加回跳环", action: "chat", prompt: "请给当前新建舱草稿的终审关卡增加一条不通过时退回前一步返修的 loopback 规则，返回 gewu-domain-patch。" },
      ],
    };
  }
  if (state.domSubView === "task") {
    const dm = state.domDetail?.domain;
    const domAlias = dm?.cli_alias || "research";
    const selG = (state.domDetail?.gates || []).find((g) => g.id === state.taskSelectedGateId);
    const gSuffix = selG ? ` · ${fmtGateCode(selG.id)}` : "";
    return {
      pin: `📋 ${state.activeTaskTitle || state.activeTaskScope}${gSuffix}`,
      isDom: false,
      chips: [
        ...(selG ? [{ label: `⚡ 推进 ${fmtGateCode(selG.id)}`, action: "prefill", prompt: `请推进当前任务「${state.activeTaskTitle || state.activeTaskScope}」的 ${fmtGateFull(selG.id, selG.name)}：` }] : []),
        { label: "🔍 查过关", action: "chat", prompt: `/gewu ${domAlias} status --scope ${state.activeTaskScope || "default"}` },
        { label: "⏪ Git 回滚", action: "git_history", alias: domAlias, domainTitle: dm?.title || state.activeTaskDomain },
      ],
    };
  }
  if (state.domSubView === "deliverable") {
    const dm = state.domDetail?.domain;
    const domAlias = dm?.cli_alias || "research";
    const fname = (state.activeFile || "").split("/").pop() || state.activeTaskTitle || state.activeTaskScope;
    return {
      pin: `📄 ${fname}`,
      isDom: false,
      chips: [
        { label: "✍️ 润色文档", action: "prefill", prompt: "请结合当前打开的文档，帮我：" },
        { label: "🔍 查过关", action: "chat", prompt: `/gewu ${domAlias} status --scope ${state.activeTaskScope || "default"}` },
        { label: "⏪ Git 回滚", action: "git_history", alias: domAlias, domainTitle: dm?.title || state.activeTaskDomain },
      ],
    };
  }
  if (state.domSubView === "detail" && state.domDetail?.domain) {
    const dm = state.domDetail.domain;
    const g = (state.domDetail.gates || []).find((x) => x.id === state.selectedGateId);
    if (g) {
      const idx = (state.domDetail.gates || []).indexOf(g) + 1;
      const prefix = dm.editable
        ? `帮我调整「${dm.title}」第 ${idx} 关（${g.id} ${g.name}）：`
        : `请基于系统流程「${dm.title}」派生一份我的专属副本（clone_and_update），并把第 ${idx} 关（${g.id} ${g.name}）改为：`;
      return {
        pin: `🚧 ${dm.title} · ${g.id}`,
        isDom: true,
        chips: [
          { label: `🛑 必清疑问`, action: "chat", prompt: `${prefix}本关必须清零所有疑问（question_policy: "H"），生成白话变更卡供我确认。` },
          { label: `✍️ 改人签`, action: "chat", prompt: `${prefix}开启人类亲手盖章放行并冻结，生成白话变更卡供我确认。` },
          { label: `⏪ Git 快照`, action: "git_history", alias: dm.cli_alias, domainTitle: dm.title },
        ],
      };
    }
    return {
      pin: `${domainIcon(dm)} ${dm.title}`,
      isDom: true,
      chips: [
        { label: "💬 改流程", action: "prefill", prompt: `我想调整「${dm.title}」的门禁流程：` },
        { label: "⏪ Git 快照", action: "git_history", alias: dm.cli_alias, domainTitle: dm.title },
      ],
    };
  }
  return {
    pin: "🏛️ 工作舱",
    isDom: false,
    chips: [
      { label: "✨ 新建舱", action: "create_domain" },
      { label: "🔔 待拍板", action: "open_pending" },
      { label: "⏪ Git 快照", action: "git_history", alias: state.domOverview[0]?.cli_alias || "research", domainTitle: state.domOverview[0]?.title || "默认域" },
    ],
  };
}

function renderCopilotContext() {
  const bar = $("linked-context-bar");
  const pinRow = $("composer-pin-row");
  if (bar) {
    bar.innerHTML = "";
    const hasFileView = state.activeFile && (state.domSubView === "task" || state.domSubView === "deliverable" || state.activeNav === "deliverables" || state.activeNav === "journal");
    if (hasFileView && state.linkActiveFile) {
      const fChip = document.createElement("span");
      fChip.className = "link-chip";
      fChip.title = `当前自动关联文档：${state.activeFile}（点击取消本轮关联）`;
      fChip.innerHTML = `<span>📄 ${escapeHtml(state.activeFile.split("/").pop() || state.activeFile)}</span><span>✕</span>`;
      fChip.onclick = () => { state.linkActiveFile = false; renderCopilotContext(); };
      bar.appendChild(fChip);
    }
    if (state.selectionText && state.selectionText.trim()) {
      const sChip = document.createElement("span");
      sChip.className = "link-chip";
      sChip.innerHTML = `<span>✂️ 选区 ${state.selectionText.trim().length} 字</span><span>✕</span>`;
      sChip.onclick = () => { state.selectionText = ""; renderCopilotContext(); };
      bar.appendChild(sChip);
    }
    (state.pinnedMentions || []).forEach((mf) => {
      const mChip = document.createElement("span");
      mChip.className = "link-chip";
      mChip.title = mf.rel_path;
      mChip.innerHTML = `<span>📎 @${escapeHtml(mf.name || mf.short_path)}</span><span>✕</span>`;
      mChip.onclick = () => {
        state.pinnedMentions = state.pinnedMentions.filter((x) => x.rel_path !== mf.rel_path);
        renderCopilotContext();
      };
      bar.appendChild(mChip);
    });
    if (pinRow) pinRow.classList.toggle("hidden", bar.children.length === 0);
  }
}

// Invisible Git Time-Machine surfaced purely inside Copilot Chat!
async function showGitSnapshotsInChat(alias, domainTitle) {
  if (!state.copilotOpen) toggleCopilot(true);
  appendChatBubble("user", `查看「${domainTitle || alias}」的本地 Git 快照，必要时我可以回退到历史版本`);
  const d = await apiGet(`/api/git/history?domain=${encodeURIComponent(alias || "research")}&limit=8`);
  const snaps = d.snapshots || [];
  const stream = $("chat-stream");
  clearEmptyChatHint();
  const div = document.createElement("div");
  div.className = "msg msg-bot";
  if (!snaps.length) {
    div.innerHTML = `<div class="msg-md"><p>「${escapeHtml(domainTitle || alias)}」数据卷目前还没有本地 Git 快照（每次过门禁或重锁正式卡时会自动生成）。</p></div>`;
    stream.appendChild(div);
    stream.scrollTop = stream.scrollHeight;
    return;
  }
  const card = document.createElement("div");
  card.className = "patch-card";
  card.innerHTML = `<div class="patch-card-title"><span>⏪ 「${escapeHtml(domainTitle || alias)}」本地 Git 快照轴（最近 ${snaps.length} 次）</span><span class="badge badge-info">草稿零损耗</span></div>`;
  snaps.slice(0, 6).forEach((s) => {
    const row = document.createElement("div");
    row.className = "patch-diff-row info";
    row.style.cssText = "display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:5px";
    row.innerHTML = `<div><strong class="mono">${escapeHtml(s.short)}</strong> · ${escapeHtml(s.subject)}<div class="muted-sm">${escapeHtml(s.date)}</div></div>`;
    const btn = document.createElement("button");
    btn.className = "btn btn-sm btn-primary";
    btn.textContent = "⏪ 3 秒无损回滚";
    btn.onclick = async () => {
      const ok = await uiConfirm({
        title: "⏪ 确认回滚本地 Git 快照",
        description: `确定将「${domainTitle || alias}」正式账本回滚至快照 ${s.short}？（草稿区 60-workbench 零损耗，且会保留当前备份）`,
        confirmText: "确认回滚",
      });
      if (!ok) return;
      btn.disabled = true;
      btn.textContent = "回滚中…";
      const r = await apiPost("/api/git/rollback", { domain: alias, ref: s.commit });
      if (r.ok) {
        btn.textContent = "✓ 已回滚";
        showToast(`已无损回滚至 ${s.short}（还原 ${r.restored_files} 个正式文件，草稿零损耗）`, 4000);
        await loadDomainsOverview(state.selectedDomainId);
        await loadVaultTree();
        if ((state.domSubView === "task" || state.domSubView === "deliverable") && state.activeFile) {
          await openFileInTaskSideQuest(state.activeFile, { silent: true });
        }
      } else {
        btn.disabled = false;
        btn.textContent = "⏪ 3 秒无损回滚";
        showToast(r.message || "回滚失败", 4500);
      }
    };
    row.appendChild(btn);
    card.appendChild(row);
  });
  div.appendChild(card);
  stream.appendChild(div);
  stream.scrollTop = stream.scrollHeight;
}

// ================= Domains Master Renderer =================

function renderDomainsSpace() {
  const box = $("domains-stage-scroll");
  if (!box) return;
  box.classList.toggle("no-pad", state.domSubView === "deliverable");
  if (state.domSubView === "overview") {
    renderDomainsOverview(box);
    return;
  }
  if (!ctx._ready_domain_views) {
    ensureLazyModule("domain-views").then(() => renderDomainsSpace());
    return;
  }
  if (state.domSubView === "create_draft") {
    renderFullCanvasCreateDomain(box);
  } else if (state.domSubView === "task") {
    renderTaskSideQuest(box);
  } else if (state.domSubView === "deliverable") {
    renderDeliverableDocStage(box);
  } else {
    renderDomainPanoramicDetail(box);
  }
}

// Stitch Loop Circular Progress / Health Ring Helper
function renderDomainRingHtml(d) {
  const tasks = d.tasks_preview || [];
  const pCnt = d.pending_signoff_count || 0;
  const doneCnt = tasks.filter((t) => !!t.all_gates_passed).length;
  const ratio = tasks.length ? Math.max(0.22, doneCnt / tasks.length) : 0.85;
  const r = 17;
  const circ = 2 * Math.PI * r;
  const dash = (circ * ratio).toFixed(1);
  const color = pCnt > 0 ? "var(--warn)" : (doneCnt > 0 && doneCnt === tasks.length ? "var(--ok-ring)" : "var(--accent)");
  return `
    <span class="dom-ring-wrap" aria-hidden="true">
      <svg class="dom-ring-svg" viewBox="0 0 40 40">
        <circle cx="20" cy="20" r="${r}" fill="none" stroke="var(--border-default)" stroke-width="2.6" />
        <circle cx="20" cy="20" r="${r}" fill="none" stroke="${color}" stroke-width="2.8" stroke-linecap="round" stroke-dasharray="${dash} ${circ.toFixed(1)}" />
      </svg>
      <span class="dom-ring-ico">${domainIconHtml(d, 22)}</span>
    </span>
  `;
}

// ================= View 1: WorkPods Overview (delegated to eager ux-shell.js module) =================

function renderDomainsOverview(container) {
  return ctx.renderDomainsOverview(container);
}


function parseDomainScopeFromRelPath(relPath) {
  const segs = String(relPath || "").trim().replace(/^\/+/, "").split("/").filter(Boolean);
  let domId = "";
  let scope = "";
  if (segs.length >= 1 && segs[0].endsWith("-data")) {
    domId = segs[0].slice(0, -5);
  }
  if (segs.length >= 3 && domId && !segs[1].startsWith(".") && !segs[1].startsWith("_") && !["90-system", "S10-system", "00-dropzone", "60-workbench", "M02-workbench"].includes(segs[1])) {
    scope = segs[1];
  }
  return { domId, scope };
}


function isPreviewableImageExt(ext) {
  return [".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"].includes(String(ext || "").toLowerCase());
}

function isPreviewablePdfExt(ext) {
  return String(ext || "").toLowerCase() === ".pdf";
}

function isPreviewableOfficeExt(ext) {
  return [".docx", ".pptx", ".xlsx"].includes(String(ext || "").toLowerCase());
}

function isReadableTextExt(ext) {
  const e = String(ext || "").toLowerCase();
  return !e || [".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".tsv", ".html", ".htm", ".xml", ".svg", ".css", ".js", ".ts", ".py", ".sh", ".star", ".ini", ".log", ".jsonl", ".base"].includes(e);
}


// ================= Settings Modal & Engine Center (Claudian-Style) =================

function openSettingsModal() {
  const modal = $("modal-settings");
  modal.classList.remove("hidden");
  const bodyEl = modal.querySelector(".modal-body");
  if (bodyEl) bodyEl.scrollTop = 0;
  loadEnginesStage();
}

function applySpaceNameBadge() {
  const sn = String(state.workspaceInfo?.space_name || "").trim();
  const el = $("brand-space-name");
  if (el) {
    if (sn) {
      el.textContent = sn;
      el.classList.remove("hidden");
      el.title = `当前空间：${sn}${state.workspaceInfo?.space_id ? ` (${state.workspaceInfo.space_id})` : ""}（点击修改空间名称）`;
    } else {
      el.classList.add("hidden");
    }
  }
  document.title = sn ? `格物域·${sn}` : "格物域";
}

function applyVisualSettings() {
  const scale = Number(state.settings.chat_font_scale || 100) / 100;
  document.documentElement.style.setProperty("--chat-scale", String(scale));
  const hint = state.settings.send_on_ctrl_enter ? "Ctrl/Cmd+Enter 发送 · Enter 换行" : "Enter 发送 · Shift+Enter 换行";
  const inp = $("chat-input");
  if (inp) inp.placeholder = `输入 / 调出技能与命令，输入 @ 引用任务文件… (${hint})`;
}

const LIVE_HARNESS_ENGINES = new Set(["opencode", "antigravity", "codex", "deepseek", "openclaw"]);
const ENGINE_SHORT_NAMES = {
  opencode: "OpenCode",
  antigravity: "Antigravity",
  codex: "Codex",
  deepseek: "DeepSeek",
  openclaw: "OpenClaw",
  "local-gateway": "本地网关",
  external: "External",
};

function isLiveHarnessEngine(eng = state.engine) {
  return LIVE_HARNESS_ENGINES.has(String(eng || "").toLowerCase());
}

function getEngineModels(eng = state.engine) {
  const e = String(eng || "").toLowerCase();
  const byEng = state.catalog?.models_by_engine;
  if (byEng && Array.isArray(byEng[e])) return byEng[e];
  if (e === "opencode") return state.catalog?.models || [];
  return [];
}

function getEngineWhitelist(eng = state.engine) {
  const e = String(eng || "").toLowerCase();
  const byEng = state.settings?.visible_models_by_engine;
  if (byEng && Array.isArray(byEng[e]) && byEng[e].length) {
    return byEng[e].map((x) => String(x || "").trim()).filter(Boolean);
  }
  if (e === "opencode") {
    return (state.settings?.visible_models || []).map((x) => String(x || "").trim()).filter(Boolean);
  }
  return [];
}

function getEngineSavedModel(eng = state.engine) {
  const e = String(eng || "").toLowerCase();
  const byEng = state.settings?.selected_model_by_engine;
  if (byEng && byEng[e]) return String(byEng[e]).trim();
  if (e === "opencode") return String(state.settings?.selected_model || "").trim();
  return "";
}

function getEngineDefaultModel(eng = state.engine) {
  const e = String(eng || "").toLowerCase();
  const byEng = state.catalog?.default_model_by_engine;
  if (byEng && byEng[e]) return String(byEng[e]).trim();
  if (e === "opencode") return String(state.catalog?.default_model || "").trim();
  return "";
}

function getCuratedModels(eng = state.engine) {
  const all = getEngineModels(eng);
  const vis = getEngineWhitelist(eng);
  if (vis.length) {
    const byId = new Map(all.map((m) => [m.raw_id, m]));
    return vis.map((id) => {
      if (byId.has(id)) return byId.get(id);
      const parts = id.split("/");
      const pid = parts.length > 1 ? parts[0] : "";
      const mid = parts.length > 1 ? parts.slice(1).join("/") : id;
      return { raw_id: id, provider_id: pid, model_id: mid, name: mid, variants: [] };
    });
  }
  return all;
}

function setSelectVisible(sel, visible) {
  if (!sel) return;
  const host = sel.closest(".stitch-select-wrap") || sel;
  host.classList.toggle("hidden", !visible);
}

function populateThinkingPicker(rawModelId) {
  const sel = $("thinking-select");
  if (!sel) return;
  sel.innerHTML = "";
  const eng = state.engine;
  const models = getEngineModels(eng);
  const m = models.find((x) => x.raw_id === rawModelId);
  const caps = (state.catalog?.capabilities_by_engine || {})[eng] || {};
  const variants = (m && Array.isArray(m.variants) && m.variants.length)
    ? m.variants
    : (Array.isArray(caps.thinking_levels) ? caps.thinking_levels : []);
  sel.add(new Option("思考: 默认", "default"));
  const labels = {
    off: "思考: 关",
    none: "思考: 关",
    minimal: "思考: 极低",
    low: "思考: 低",
    medium: "思考: 中",
    high: "思考: 高",
    xhigh: "思考: 极高",
    max: "思考: 最大",
    ultra: "思考: 极致",
  };
  variants.forEach((v) => sel.add(new Option(labels[String(v).toLowerCase()] || `思考: ${v}`, v)));
  const tmap = state.settings.thinking_by_model || {};
  const saved = tmap[`${eng}:${rawModelId}`] || (eng === "opencode" ? tmap[rawModelId] : "") || "default";
  state.selectedThinking = (saved === "default" || variants.includes(saved)) ? saved : "default";
  sel.value = state.selectedThinking;
  const canThink = (isLiveHarnessEngine(eng) && variants.length > 0);
  sel.disabled = !canThink;
  setSelectVisible(sel, canThink);
}

function populateComposerPickers() {
  const msel = $("model-select");
  const psel = $("perm-mode-select");
  if (!msel || !psel) return;
  const eng = state.engine;
  msel.innerHTML = "";
  const curated = getCuratedModels(eng);
  const hasWhitelist = getEngineWhitelist(eng).length > 0;
  const canPickModel = (isLiveHarnessEngine(eng) && curated.length > 0);
  if (!curated.length) {
    msel.add(new Option(isLiveHarnessEngine(eng) ? "默认模型" : "内置通道", ""));
    state.selectedModel = "";
    msel.disabled = true;
  } else {
    curated.forEach((m) => {
      const shortProv = (m.provider_id || "")
        .replace(/-plan.*$/, "")
        .replace(/-token.*$/, "")
        .replace(/^openai-codex$/, "")
        .replace(/^antigravity$/, "");
      msel.add(new Option(shortProv ? `${m.name} (${shortProv})` : m.name, m.raw_id));
    });
    const savedM = getEngineSavedModel(eng);
    const defM = getEngineDefaultModel(eng);
    const wanted = hasWhitelist
      ? (curated.some((x) => x.raw_id === state.selectedModel) ? state.selectedModel : (curated.some((x) => x.raw_id === savedM) ? savedM : curated[0].raw_id))
      : (curated.some((x) => x.raw_id === state.selectedModel) ? state.selectedModel : (savedM || defM || curated[0].raw_id));
    state.selectedModel = curated.some((x) => x.raw_id === wanted) ? wanted : curated[0].raw_id;
    msel.value = state.selectedModel;
    msel.disabled = !canPickModel;
  }
  setSelectVisible(msel, canPickModel);
  populateThinkingPicker(state.selectedModel);
  state.permissionMode = state.settings.permission_mode || "normal";
  psel.value = state.permissionMode;
  $("btn-compact-chat")?.classList.toggle("hidden", !isLiveHarnessEngine(eng));
  updateLiveConnectionPill();
  applyVisualSettings();
}

let _pendingDeleteTask = null;

function _resetDeleteTaskModalChrome() {
  const ttl = $("del-task-modal-title");
  if (ttl) ttl.textContent = "归档或删除任务";
  const bHide = $("btn-del-task-hide");
  if (bHide) {
    bHide.classList.remove("hidden");
    bHide.textContent = "📦 归档（保留数据卷）";
  }
  const bPurge = $("btn-del-task-purge");
  if (bPurge) bPurge.textContent = "🗑 彻底删除（含数据卷）";
}

function openDeleteTaskModal({ domainId, scope, title }) {
  const modal = $("modal-delete-task");
  if (!modal || !domainId || !scope) return;
  _resetDeleteTaskModalChrome();
  _pendingDeleteTask = { kind: "single", domainId, scope, title: title || scope };
  const desc = $("del-task-desc");
  if (desc) {
    desc.innerHTML = `确认删除任务 <strong>${escapeHtml(title || scope)}</strong>？<div class="muted-sm mono" style="margin-top:4px">${escapeHtml(domainId)} / ${escapeHtml(scope)}</div>`;
  }
  modal.classList.remove("hidden");
}

function openBatchDeleteChoiceModal({ title = "批量归档或删除", descHtml = "", showArchive = true, archiveLabel = "📦 归档所选任务（保留数据卷）", purgeLabel = "🗑 彻底删除（含数据卷）", onChoose }) {
  const modal = $("modal-delete-task");
  if (!modal || typeof onChoose !== "function") return;
  _resetDeleteTaskModalChrome();
  const ttl = $("del-task-modal-title");
  if (ttl) ttl.textContent = title;
  const desc = $("del-task-desc");
  if (desc) desc.innerHTML = descHtml;
  const bHide = $("btn-del-task-hide");
  if (bHide) {
    bHide.classList.toggle("hidden", !showArchive);
    bHide.textContent = archiveLabel;
  }
  const bPurge = $("btn-del-task-purge");
  if (bPurge) bPurge.textContent = purgeLabel;
  _pendingDeleteTask = { kind: "batch", onChoose };
  modal.classList.remove("hidden");
}

function closeDeleteTaskModal() {
  _pendingDeleteTask = null;
  $("modal-delete-task")?.classList.add("hidden");
}

async function confirmDeleteTask(deleteVolumeData) {
  if (!_pendingDeleteTask) return;
  const pending = _pendingDeleteTask;
  closeDeleteTaskModal();
  if (pending.kind === "batch" && typeof pending.onChoose === "function") {
    await pending.onChoose(!!deleteVolumeData);
    return;
  }
  const { domainId, scope, title } = pending;
  const r = await apiPost("/api/tasks/delete", { domain_id: domainId, scope, delete_volume_data: !!deleteVolumeData });
  if (!r.ok) {
    showToast(r.message || r.error_code || "删除任务失败", 4500);
    return;
  }
  if (state.ephemeralTask && state.ephemeralTask.domainId === domainId && state.ephemeralTask.scope === scope) {
    state.ephemeralTask = null;
  }
  showToast(deleteVolumeData ? `已彻底删除任务「${title}」及数据卷目录` : `已归档任务「${title}」（可在实时任务「已归档」随时恢复）`, 3600);
  const wasActive = (state.activeTaskDomain === domainId && state.activeTaskScope === scope) || (state.sessionDomain === domainId && state.sessionScope === scope);
  if (wasActive && deleteVolumeData) {
    state.sessionId = "";
    state.sessionScope = "default";
    state.activeTaskScope = "";
    state.activeTaskTitle = "";
    if ($("chat-stream")) {
      $("chat-stream").innerHTML = "";
      renderEmptyChatHint();
    }
    syncCopilotTaskChip();
  }
  await Promise.allSettled([loadVaultTree(), loadDomainsOverview(domainId), loadTasksCenter({ silent: true })]);
  if (wasActive && (state.domSubView === "task" || state.domSubView === "deliverable")) {
    state.activeTaskScope = "";
    state.activeFile = "";
    await openDomainDetail(domainId);
  } else if (state.domSubView === "detail" && state.selectedDomainId === domainId) {
    await loadDomainDetail(domainId);
  } else {
    renderDomainsSpace();
    renderChrome();
  }
}

let _engineSwitchSeq = 0;

async function switchActiveEngine(nextEngine, { silentToast = false } = {}) {
  const nextEng = String(nextEngine || "").trim().toLowerCase();
  if (!nextEng) return false;
  const seq = ++_engineSwitchSeq;
  if (state._catalogRetryTimer) {
    clearTimeout(state._catalogRetryTimer);
    state._catalogRetryTimer = null;
  }

  state.engine = nextEng;
  state.selectedModel = "";
  const sel = $("engine-select");
  if (sel && [...sel.options].some((o) => o.value === nextEng)) {
    sel.value = nextEng;
    syncStitchSelect(sel);
  }
  populateComposerPickers();
  if ($("model-select")) syncStitchSelect($("model-select"));
  if ($("thinking-select")) syncStitchSelect($("thinking-select"));

  if (!silentToast) {
    showToast(`已切换副驾引擎为：${ENGINE_SHORT_NAMES[nextEng] || nextEng}`);
  }

  await saveWebosSettings({ selected_engine: nextEng }, true);
  if (seq !== _engineSwitchSeq) return false;

  // Ensure catalog models for the newly selected engine are loaded
  if (isLiveHarnessEngine(nextEng) && !getEngineModels(nextEng).length) {
    const cat = await apiGet("/api/harness/catalog");
    if (seq !== _engineSwitchSeq) return false;
    if (cat && cat.ok) {
      state.catalog = cat;
      populateComposerPickers();
      if ($("model-select")) syncStitchSelect($("model-select"));
      if ($("thinking-select")) syncStitchSelect($("thinking-select"));
    }
  }

  const curSid = state.sessionId;
  if (curSid) {
    if (isSessionBusy(curSid)) {
      showToast(`默认引擎已改为 ${ENGINE_SHORT_NAMES[nextEng] || nextEng}；当前对话生成中，待本轮结束后生效`, 3000);
    } else {
      const ur = await apiPost("/api/harness/sessions", { update_session_id: curSid, engine: nextEng });
      if (seq !== _engineSwitchSeq) return false;
      if (ur && ur.ok && ur.session) {
        state.sessionId = ur.session.session_id || curSid;
        state.sessionDomain = ur.session.domain || state.sessionDomain;
        state.sessionScope = ur.session.scope || state.sessionScope;
        (state.allConversations || []).forEach((s) => {
          if (s && s.session_id === state.sessionId) {
            s.engine = nextEng;
            s.model = "";
          }
        });
        (state.taskSessions || []).forEach((s) => {
          if (s && s.session_id === state.sessionId) {
            s.engine = nextEng;
            s.model = "";
          }
        });
        await refreshSessionListBar(state.sessionDomain, state.sessionScope);
      } else if (ur && ur.error_code === "E_SESSION_NOT_FOUND") {
        state.sessionId = "";
        await syncCopilotSessionForTask(
          state.sessionDomain || state.selectedDomainId || "GewuResearch",
          state.sessionScope || "default",
          { forceReloadHistory: true }
        );
      } else if (ur && ur.error_code === "E_SESSION_BUSY") {
        showToast(`默认引擎已改为 ${ENGINE_SHORT_NAMES[nextEng] || nextEng}；当前对话生成中，待本轮结束后生效`, 3000);
      }
    }
  }

  updateLiveConnectionPill();
  if (state.activeNav === "tasks" || (state.allConversations && state.allConversations.length)) {
    loadTasksCenter({ silent: true });
  }
  if (!$("modal-settings")?.classList.contains("hidden")) {
    await loadEnginesStage();
  }
  return true;
}

async function saveWebosSettings(patch, silent = false) {
  const r = await apiPost("/api/harness/settings", patch);
  if (r.ok && r.settings) {
    state.settings = r.settings;
    const savedForEng = getEngineSavedModel(state.engine);
    if (savedForEng) state.selectedModel = savedForEng;
    populateComposerPickers();
    if (!silent) showToast("已保存设置并立即生效");
  } else if (!silent) {
    showToast(r.message || "保存设置失败");
  }
  return r;
}


// ================= Data Loading, SSE & Terminal =================

async function loadDesktopState() {
  const d = await apiGet("/api/desktop/state");
  if (!d.ok) return;
  if (d.space_name || d.space_id) {
    state.workspaceInfo = { ...state.workspaceInfo, space_name: d.space_name || state.workspaceInfo.space_name, space_id: d.space_id || state.workspaceInfo.space_id };
    applySpaceNameBadge();
  }
  const np = $("node-pill");
  if (np) { np.textContent = "●"; np.title = `节点 ${d.node_alias} 在线`; np.classList.add("pill-ok"); }
  state.domains = d.domains || [];
}

async function loadDomainsOverview(preferId = "") {
  const d = await apiGet("/api/domains/overview");
  if (!d.ok) return;
  state.domOverview = d.domains || [];
  state.domTemplates = d.templates || [];
  if ($("badge-domains")) $("badge-domains").textContent = String(state.domOverview.length);
  if (preferId && state.domOverview.some((x) => x.domain_id === preferId)) {
    state.selectedDomainId = preferId;
  }
  renderChrome();
  if (state.activeNav === "domains" && state.domSubView === "overview") {
    renderDomainsSpace();
  }
}

async function loadVaultTree() {
  const d = await apiGet("/api/tasks/tree");
  if (d.ok) {
    state.tasksTree = d.tasks || [];
    state.recentTasks = d.recent_tasks || [];
    state.recentDeliverables = d.recent_deliverables || [];
    renderChrome();
  }
}

let _sseInstance = null;
let _sseReconnectTimer = null;
let _sseBackoffMs = 900;

const _coalescedRefreshTimers = new Map();
const _hiddenDirtyFlags = new Set();

function scheduleCoalescedRefresh(key, fn, delayMs = 180) {
  if (typeof document !== "undefined" && document.visibilityState === "hidden") {
    _hiddenDirtyFlags.add(key);
    return;
  }
  const prev = _coalescedRefreshTimers.get(key);
  if (prev) clearTimeout(prev);
  _coalescedRefreshTimers.set(key, setTimeout(() => {
    _coalescedRefreshTimers.delete(key);
    Promise.resolve().then(fn).catch(() => {});
  }, delayMs));
}

function flushHiddenDirtyFlags() {
  if (!_hiddenDirtyFlags.size) return;
  const flags = Array.from(_hiddenDirtyFlags);
  _hiddenDirtyFlags.clear();
  if (flags.includes("domains")) {
    loadDesktopState();
    loadDomainsOverview(state.selectedDomainId);
  }
  if (flags.includes("vault_and_domain")) {
    loadVaultTree();
    if (!state.dirtyEditorPath) {
      if (state.activeNav === "deliverables") loadVolumeBrowser({ silent: true });
      if ((state.domSubView === "task" || state.domSubView === "detail") && state.selectedDomainId) {
        loadDomainDetail(state.selectedDomainId);
      }
    }
  }
  if (flags.includes("tasks_center")) {
    if (state.activeNav === "tasks") loadTasksCenter({ silent: true });
    else hydrateTaskBadgesSilent();
  }
  if (flags.includes("work_journal") && state.activeNav === "journal") {
    loadWorkJournal({ silent: true });
  }
  if (flags.includes("peer") && state.activeNav === "peer") {
    loadPeerStage({ probe: false, preserveInput: true });
  }
  if (flags.includes("packs") && state.activeNav === "skills") {
    loadPacks();
  }
  if (flags.includes("engines_stage") && !$("modal-settings")?.classList.contains("hidden")) {
    loadEnginesStage({ isRetry: true });
  }
}

function connectSSE() {
  if (_sseReconnectTimer) {
    clearTimeout(_sseReconnectTimer);
    _sseReconnectTimer = null;
  }
  if (_sseInstance) {
    try { _sseInstance.close(); } catch (_) {}
    _sseInstance = null;
  }
  const sinceQ = state.lastEventSeq >= 0 ? `?since=${state.lastEventSeq}` : "";
  const es = new EventSource(`/api/events${sinceQ}`);
  _sseInstance = es;

  es.onopen = () => {
    _sseBackoffMs = 900;
    const wasDown = !state.sseConnected;
    state.sseConnected = true;
    $("node-pill")?.classList.add("pill-ok");
    updateLiveConnectionPill();
    if (wasDown && state.sessionId && !state.chatBusy && !state.bgStreamBubble) {
      loadAndRenderSessionHistory(state.sessionId);
    }
  };

  es.onerror = () => {
    state.sseConnected = false;
    state.bgStreamBubble = null;
    $("node-pill")?.classList.remove("pill-ok");
    updateLiveConnectionPill();
    try { es.close(); } catch (_) {}
    if (_sseInstance === es) _sseInstance = null;
    if (_sseReconnectTimer) {
      clearTimeout(_sseReconnectTimer);
      _sseReconnectTimer = null;
    }
    if (typeof document !== "undefined" && document.visibilityState === "hidden") {
      return;
    }
    const wait = _sseBackoffMs;
    _sseBackoffMs = Math.min(_sseBackoffMs * 1.6, 8000);
    _sseReconnectTimer = setTimeout(() => connectSSE(), wait);
  };

  es.onmessage = async (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (typeof msg.seq === "number" && msg.seq > state.lastEventSeq) {
        state.lastEventSeq = msg.seq;
      }
      if (msg.type === "harness.connection") {
        state.opencodeOnline = !!msg.data?.opencode_online;
        updateLiveConnectionPill();
        return;
      }
      if (msg.type === "harness.bg_event") {
        const d = msg.data || {};
        if (d.kind === "subagent_status") {
          if (!d.session_id || d.session_id === state.sessionId) {
            updateSubagentStatusInDom(d.child_session_id, d.status, d.title);
          }
          if (state.activeSubagentOcId && state.activeSubagentOcId === d.child_session_id && !$("modal-subagent-trace")?.classList.contains("hidden")) {
            openSubagentTraceModal(state.activeSubagentOcId, state.activeSubagentTitle, { silent: true });
          }
          return;
        }
        if (d.session_id && d.session_id === state.sessionId && !state.chatBusy) {
          if (d.kind === "bg_turn_started") {
            if (!state.bgStreamBubble) {
              state.bgStreamBubble = createStreamingAssistantBubble({ bannerLabel: "📬 子代理后台回调汇总中…" });
            }
          } else if (d.kind === "bg_reasoning_delta") {
            if (!state.bgStreamBubble) state.bgStreamBubble = createStreamingAssistantBubble({ bannerLabel: "📬 子代理后台回调汇总中…" });
            state.bgStreamBubble.appendReasoning(d.delta || "");
          } else if (d.kind === "bg_text_delta") {
            if (!state.bgStreamBubble) state.bgStreamBubble = createStreamingAssistantBubble({ bannerLabel: "📬 子代理后台回调汇总中…" });
            state.bgStreamBubble.appendText(d.delta || "");
          } else if (d.kind === "bg_tool_call") {
            if (!state.bgStreamBubble) state.bgStreamBubble = createStreamingAssistantBubble({ bannerLabel: "📬 子代理后台回调汇总中…" });
            state.bgStreamBubble.upsertTool(d.tool);
          } else if (d.kind === "bg_turn_done") {
            state.bgStreamBubble = null;
            await loadAndRenderSessionHistory(state.sessionId);
            await loadVaultTree();
            if ((state.domSubView === "task" || state.domSubView === "detail") && state.selectedDomainId) {
              await loadDomainDetail(state.selectedDomainId);
            }
          }
        }
        return;
      }
      if (msg.type === "workbench.file_changed" && msg.data?.rel_path === state.activeFile) {
        await syncActiveFileFromDisk(state.activeFile);
      }
      if (msg.type === "journal.changed" || (msg.type === "workbench.file_changed" && String(msg.data?.rel_path || "").startsWith("工作日志/"))) {
        scheduleCoalescedRefresh("work_journal", () => handleJournalExternalChange(msg.data || {}), 240);
      }
      if (msg.type === "workbench.file_changed" || msg.type === "volume.sealed" || msg.type === "git.rollback") {
        scheduleCoalescedRefresh("vault_and_domain", async () => {
          await loadVaultTree();
          if (!state.dirtyEditorPath) {
            if (state.activeNav === "deliverables") loadVolumeBrowser({ silent: true });
            if (state.domSubView === "task" && state.selectedDomainId) {
              await loadDomainDetail(state.selectedDomainId);
            }
          }
        });
      }
      if (msg.type === "harness.catalog_updated") {
        if (!$("modal-settings")?.classList.contains("hidden")) {
          scheduleCoalescedRefresh("engines_stage", () => loadEnginesStage({ isRetry: true }), 220);
        }
      }
      if (msg.type === "session.cleared" && msg.data?.session_id && msg.data.session_id === state.sessionId) {
        if ($("chat-stream")) {
          $("chat-stream").innerHTML = "";
          renderEmptyChatHint();
        }
        updateUsageBadge(null);
      }
      if (msg.type === "session.created" || msg.type === "session.deleted" || msg.type === "session.cleared" || msg.type === "session.updated" || msg.type === "harness.bg_turn_done") {
        scheduleCoalescedRefresh("tasks_center", () => (state.activeNav === "tasks" ? loadTasksCenter({ silent: true }) : hydrateTaskBadgesSilent()));
        if (msg.type === "harness.bg_turn_done" && msg.data?.session_id && msg.data.session_id === state.sessionId && !isSessionBusy(state.sessionId)) {
          loadAndRenderSessionHistory(state.sessionId);
        }
      }
      if (msg.type === "task.run_state" || msg.type === "task.config_updated" || msg.type === "task.lifecycle_updated") {
        scheduleCoalescedRefresh("tasks_center", () => (state.activeNav === "tasks" ? loadTasksCenter({ silent: true }) : hydrateTaskBadgesSilent()));
        if (msg.type === "task.run_state" && msg.data?.session_id && msg.data.session_id === state.sessionId && msg.data.status !== "running" && !isSessionBusy(state.sessionId)) {
          loadAndRenderSessionHistory(state.sessionId);
        }
      }
      if (msg.type === "pack.updated") {
        if (state.activeNav === "skills") scheduleCoalescedRefresh("packs", () => loadPacks());
      }
      if (msg.type === "domains.updated") {
        scheduleCoalescedRefresh("domains", async () => {
          await loadDesktopState();
          await loadDomainsOverview(msg.data?.domain_id || state.selectedDomainId);
          if (state.activeNav === "deliverables") loadVolumeBrowser({ silent: true });
          if ((state.domSubView === "detail" || state.domSubView === "task") && state.selectedDomainId) await loadDomainDetail(state.selectedDomainId);
        }, 160);
      }
      if (msg.type && msg.type.startsWith("update.")) {
        if (msg.type === "update.available") {
          const cnt = Number(msg.data?.updates_available || 0);
          if (cnt > 0) showToast(`🔄 监测到 ${cnt} 个模块有新版本，可前往「⚙ 设置与引擎」查看并决定是否升级`, 6500);
        } else if (msg.type === "update.applied" || msg.type === "update.rolled_back") {
          showToast(msg.data?.message || "模块版本已更新", 5000);
          await Promise.allSettled([loadDesktopState(), loadDomainsOverview()]);
        } else if (msg.type === "update.failed") {
          showToast(msg.data?.rolled_back ? `⚠️ 模块升级失败并已自动回滚：${msg.data?.error || ""}` : `⚠️ 模块升级失败：${msg.data?.error || ""}`, 6500);
        }
      }
      if (msg.type && msg.type.startsWith("peer.")) {
        if (msg.type === "peer.friend_request") {
          showToast(`收到来自 ${msg.data?.alias || msg.data?.node_id || "局域网节点"} 的好友申请`, 5000);
        } else if (msg.type === "peer.ticket_received") {
          showToast(`收到好友 ${msg.data?.ticket?.peer_alias || ""} 派发的新工单：${msg.data?.ticket?.title || ""}`, 5000);
        } else if (msg.type === "peer.ticket_agent_done") {
          showToast(`副驾已完成协同工单并自动回传给好友`, 4500);
          if (msg.data?.session_id && msg.data.session_id === state.sessionId) {
            await loadAndRenderSessionHistory(state.sessionId);
          }
        }
        if (state.activeNav === "peer") {
          scheduleCoalescedRefresh("peer", () => loadPeerStage({ probe: false, preserveInput: true }), 180);
        } else if (ctx._ready_peer_plaza && typeof ctx.updatePeerDockBadge === "function") {
          scheduleCoalescedRefresh("peer_badge", () => loadPeerStage({ probe: false, preserveInput: true }), 500);
        }
        if (msg.type === "peer.accepted") { loadVaultTree(); loadDomainsOverview(); }
      }
    } catch (_) {}
  };
}

async function runTermCmd() {
  const inp = $("term-input");
  const line = inp.value.trim();
  if (!line) return;
  const out = $("term-output");
  const _MAX_TERM_CHARS = 65536;
  const appendTerm = (chunk) => {
    const next = (out.textContent || "") + chunk;
    out.textContent = next.length > _MAX_TERM_CHARS ? ("…(早期输出已截断)\n" + next.slice(-_MAX_TERM_CHARS)) : next;
  };
  appendTerm(`\n$ ./gewu ${line}\n`);
  inp.value = "";
  const r = await apiPost("/api/harness/exec", { command: line });
  appendTerm((r.stdout || "") + (r.stderr || "") + (r.ok === false && !r.stdout ? JSON.stringify(r, null, 2) + "\n" : ""));
  out.scrollTop = out.scrollHeight;
}


// ================= Event Binding & Boot =================

function bindEvents() {
  $("btn-brand-home").onclick = () => goDomainsHome();
  const bSpace = $("brand-space-name");
  if (bSpace) bSpace.onclick = () => openSettingsModal();
  document.querySelectorAll(".rail-nav-btn").forEach((b) => {
    b.onclick = () => {
      if (b.dataset.nav === "domains") goDomainsHome();
      else switchNav(b.dataset.nav);
    };
  });
  if ($("btn-rail-new-domain")) $("btn-rail-new-domain").onclick = () => openFullCanvasCreateDomain();
  if ($("btn-recent-new-domain")) $("btn-recent-new-domain").onclick = () => { closeRecentPopover(); openFullCanvasCreateDomain(); };
  if ($("btn-recent-menu")) {
    $("btn-recent-menu").onclick = (e) => { e.stopPropagation(); toggleRecentPopover(); };
  }
  document.addEventListener("click", (e) => {
    const pop = $("recent-popover");
    if (pop && !pop.classList.contains("hidden") && !e.target.closest(".popover-anchor")) {
      closeRecentPopover();
    }
  });

  if ($("btn-theme-toggle")) $("btn-theme-toggle").onclick = () => toggleTheme();
  if ($("btn-cmd-palette")) $("btn-cmd-palette").onclick = () => openCmdPalette();
  if ($("btn-close-cmd-palette")) $("btn-close-cmd-palette").onclick = () => closeCmdPalette();
  if ($("modal-cmd-palette")) {
    $("modal-cmd-palette").onclick = (e) => { if (e.target === $("modal-cmd-palette")) closeCmdPalette(); };
  }
  if ($("cmd-palette-input")) {
    $("cmd-palette-input").addEventListener("input", (e) => {
      if (typeof ctx.handleCmdPaletteInput === "function") ctx.handleCmdPaletteInput(e.target.value);
    });
    $("cmd-palette-input").addEventListener("keydown", (e) => {
      if (typeof ctx.handleCmdPaletteKeydown === "function") ctx.handleCmdPaletteKeydown(e);
    });
  }

  $("btn-open-pending").onclick = () => openPendingModal();
  $("btn-close-pending").onclick = () => $("modal-pending").classList.add("hidden");
  $("modal-pending").onclick = (e) => { if (e.target === $("modal-pending")) $("modal-pending").classList.add("hidden"); };
  $("btn-reload-gates").onclick = () => loadPending();

  $("btn-open-settings").onclick = () => openSettingsModal();
  $("btn-close-settings").onclick = () => $("modal-settings").classList.add("hidden");
  $("modal-settings").onclick = (e) => { if (e.target === $("modal-settings")) $("modal-settings").classList.add("hidden"); };
  $("btn-reload-engines").onclick = () => loadEnginesStage();

  $("btn-close-del-task").onclick = () => closeDeleteTaskModal();
  $("btn-del-task-cancel").onclick = () => closeDeleteTaskModal();
  $("btn-del-task-hide").onclick = () => confirmDeleteTask(false);
  $("btn-del-task-purge").onclick = () => confirmDeleteTask(true);
  $("modal-delete-task").onclick = (e) => { if (e.target === $("modal-delete-task")) closeDeleteTaskModal(); };

  $("btn-close-subagent-trace").onclick = () => $("modal-subagent-trace").classList.add("hidden");
  $("modal-subagent-trace").onclick = (e) => { if (e.target === $("modal-subagent-trace")) $("modal-subagent-trace").classList.add("hidden"); };
  $("btn-refresh-subagent-trace").onclick = () => {
    if (state.activeSubagentOcId) openSubagentTraceModal(state.activeSubagentOcId, state.activeSubagentTitle);
  };
  $("chat-live-pill").onclick = async () => {
    if (!state.sseConnected) connectSSE();
    if (state.sessionId && !state.chatBusy) {
      await loadAndRenderSessionHistory(state.sessionId);
      showToast("已同步最新后台会话与子代理状态", 1800);
    }
  };

  $("btn-toggle-center").onclick = () => toggleCenterCollapse();
  $("btn-copilot-expand").onclick = () => toggleCenterCollapse();
  $("btn-toggle-copilot").onclick = () => toggleCopilot();
  $("btn-close-copilot").onclick = () => toggleCopilot(false);
  $("btn-refresh-all").onclick = async () => {
    const jobs = [loadDesktopState(), loadDomainsOverview(state.selectedDomainId), loadVaultTree(), loadPending()];
    if (state.activeNav === "deliverables") jobs.push(loadVolumeBrowser({ silent: true }));
    else if (state.activeNav === "tasks") jobs.push(loadTasksCenter({ silent: true }));
    else if (state.activeNav === "journal") jobs.push(loadWorkJournal({ silent: true }));
    else if (state.activeNav === "peer") jobs.push(loadPeerStage({ preserveInput: true }));
    else if (state.activeNav === "skills") jobs.push(loadPacks());
    await Promise.allSettled(jobs);
    if ((state.domSubView === "detail" || state.domSubView === "task") && state.selectedDomainId) await loadDomainDetail(state.selectedDomainId);
    showToast("已刷新当前工作区状态");
  };

  // Deliverables Volume Browser controls & 2-Stage Compact / 3-Column Immersive Reading
  if ($("btn-vol-open-browser")) {
    $("btn-vol-open-browser").onclick = async () => {
      const targetPath = state.activeFile || state.volSelectedPath || "";
      const r = await apiPost("/api/volumes/open-in-browser", { path: targetPath });
      if (r && r.ok) {
        showToast(r.opened ? "已在系统浏览器打开独立两栏阅读器" : (r.message || "已生成阅读器地址"), 2600);
      } else {
        showToast(r?.message || "浏览器打开失败", 3500);
      }
    };
  }
  if ($("btn-vol-reading-cycle")) {
    $("btn-vol-reading-cycle").onclick = () => cycleVolReadingMode();
  }
  if ($("btn-fab-next-mode")) {
    $("btn-fab-next-mode").onclick = () => cycleVolReadingMode();
  }
  if ($("btn-fab-restore")) {
    $("btn-fab-restore").onclick = () => setVolReadingMode("normal");
  }
  if ($("btn-fab-toggle-tree")) {
    $("btn-fab-toggle-tree").onclick = () => {
      state.volTreeHidden = !state.volTreeHidden;
      applyVolReadingMode();
    };
  }
  if ($("btn-fab-os-fs")) {
    $("btn-fab-os-fs").onclick = () => {
      if (document.fullscreenElement) {
        document.exitFullscreen?.().catch(() => {});
      } else {
        document.documentElement.requestFullscreen?.().catch(() => {});
      }
    };
  }
  document.addEventListener("fullscreenchange", () => applyVolReadingMode());

  if ($("vol-search-input")) {
    let _volSearchTimer = null;
    $("vol-search-input").addEventListener("input", (e) => {
      state.volSearch = e.target.value;
      renderVolumeTree();
      if (state.volLazyMode && state.volSearch.trim()) {
        if (_volSearchTimer) clearTimeout(_volSearchTimer);
        _volSearchTimer = setTimeout(() => { loadVolumeBrowser({ full: true, silent: true }); }, 220);
      }
    });
  }
  if ($("vol-show-system")) {
    $("vol-show-system").addEventListener("change", (e) => {
      state.volShowSystem = !!e.target.checked;
      loadVolumeBrowser();
    });
  }
  if ($("btn-vol-new-dir")) {
    $("btn-vol-new-dir").onclick = () => ensureLazyModule("volume-browser").then((m) => m.promptCreateVolumeEntry("dir"));
  }
  if ($("btn-vol-new-md")) {
    $("btn-vol-new-md").onclick = () => ensureLazyModule("volume-browser").then((m) => m.promptCreateVolumeEntry("md"));
  }
  if ($("btn-vol-reload")) {
    $("btn-vol-reload").onclick = () => loadVolumeBrowser();
  }
  if ($("btn-vol-expand-all")) {
    $("btn-vol-expand-all").onclick = () => {
      state.volAllExpanded = !state.volAllExpanded;
      if (state.volAllExpanded) {
        collectAllDirPaths(state.volRoots).forEach((p) => state.volExpandedDirs.add(p));
      } else {
        state.volExpandedDirs.clear();
      }
      renderVolumeTree();
    };
  }

  // Hub controls (LAN Plaza 2.0)
  $("btn-reload-peer").onclick = () => loadPeerStage({ probe: true });
  if ($("btn-peer-self-addr")) {
    $("btn-peer-self-addr").onclick = async () => {
      const val = $("btn-peer-self-addr").dataset.copyVal || "";
      if (!val) return;
      const ok = await copyTextSafe(val);
      showToast(ok ? `已复制本机局域网地址：${val}` : `本机局域网地址：${val}`, ok ? 3000 : 4500);
    };
  }
  if ($("btn-peer-self-alias")) {
    $("btn-peer-self-alias").onclick = async () => {
      const cur = state.peerRoster?.self?.alias || "";
      const next = await uiPrompt({
        title: "修改本机展示昵称（同步至设置用户代号）",
        description: "该昵称将与「设置 → 用户代号」保持完全一致，并展示在局域网协同广场中。",
        defaultValue: cur,
        placeholder: "请输入展示昵称…",
        confirmText: "保存",
      });
      if (next === null || !next.trim() || next.trim() === cur) return;
      const r = await apiPost("/api/peer/profile", { alias: next.trim() });
      showToast(r.ok ? `本机昵称已同步更新为 ${r.self?.alias}` : (r.message || r.error_code));
      if (r.ok) {
        if (r.self?.alias) state.settings.user_codename = r.self.alias;
        await loadPeerStage({ probe: false, preserveInput: true });
      }
    };
  }
  $("btn-hub-import-dom").onclick = () => {
    const dr = $("hub-import-drawer");
    state.hubImportOpen = !state.hubImportOpen;
    dr.classList.toggle("hidden", !state.hubImportOpen);
    if (state.hubImportOpen) {
      buildImportDomainForm(dr, () => { state.hubImportOpen = false; dr.classList.add("hidden"); });
    }
  };

  // Skills dropzone
  $("btn-reload-packs").onclick = () => loadPacks();
  const dz = $("pack-dropzone");
  const fi = $("pack-file-input");
  dz.ondragover = (e) => { e.preventDefault(); dz.classList.add("dragover"); };
  dz.ondragleave = () => dz.classList.remove("dragover");
  dz.ondrop = (e) => { e.preventDefault(); dz.classList.remove("dragover"); uploadPackZip(e.dataTransfer.files[0]); };
  fi.onchange = (e) => uploadPackZip(e.target.files[0]);

  // Copilot Composer & 1:1 Task Controls
  $("btn-send-chat").onclick = () => sendChatTurn();
  $("btn-clear-chat").onclick = async () => {
    await discardEphemeralIfUntouched();
    const dom = state.selectedDomainId || state.activeTaskDomain || state.sessionDomain || "GewuResearch";
    state.sessionDomain = dom;
    state.sessionScope = "default";
    await syncCopilotSessionForTask(dom, "default", { forceNew: true });
    syncCopilotTaskChip();
    $("chat-input")?.focus();
    showToast("已开启新随手对话（不会自动创建任务；点击上方「💬 随手对话」可按需新建任务）", 2400);
  };
  if ($("copilot-task-chip")) {
    $("copilot-task-chip").onclick = async () => {
      const dom = state.sessionDomain || state.activeTaskDomain || state.selectedDomainId || "GewuResearch";
      const sc = state.sessionScope || state.activeTaskScope || "";
      if (!sc || sc === "default" || sc === "0000-default") {
        openNewTaskModal(dom);
        return;
      }
      const hit = (state.tasksCenterItems || []).find((x) => x.domain === dom && x.scope === sc);
      if (state.activeNav !== "domains") switchNav("domains");
      await openTaskSideQuest(dom, sc, hit?.title || state.activeTaskTitle || sc);
    };
  }
  if ($("btn-open-live-sessions")) {
    $("btn-open-live-sessions").onclick = () => {
      if (typeof openLiveSessionsView === "function") openLiveSessionsView();
      else switchNav("tasks");
    };
  }
  if ($("btn-archive-current-task")) {
    $("btn-archive-current-task").onclick = async () => {
      const dom = state.sessionDomain || state.activeTaskDomain;
      const sc = state.sessionScope || state.activeTaskScope;
      if (!dom || !sc || sc === "default") return;
      await runTaskLifecycleAction(dom, sc, "archive");
    };
  }
  if ($("btn-delete-chat")) {
    $("btn-delete-chat").onclick = () => deleteCurrentCopilotSession();
  }
  if ($("session-select")) {
    $("session-select").onchange = async (e) => {
      const sid = e.target.value;
      if (sid && sid !== state.sessionId) {
        await syncCopilotSessionForTask(state.sessionDomain, state.sessionScope, { selectSid: sid });
      }
    };
  }
  const toggleCompactMenu = (ev) => {
    ev?.stopPropagation();
    const menu = $("compact-action-menu");
    if (!menu) return;
    menu.classList.toggle("hidden");
  };
  $("btn-compact-chat").onclick = toggleCompactMenu;
  if ($("chat-usage-pill")) $("chat-usage-pill").onclick = toggleCompactMenu;
  if ($("btn-menu-do-compact")) {
    $("btn-menu-do-compact").onclick = async (ev) => {
      ev.stopPropagation();
      closeCompactActionMenu();
      const sid = await ensureChatSession();
      const r = await apiPost("/api/harness/compact", { session_id: sid });
      if (r.ok && r.compacted) {
        updateUsageBadge(r.usage);
        showToast(`上下文已压缩（占用 ${r.usage?.percent || 0}%）`, 2200);
      } else {
        showToast(r.message || "当前对话尚短，无需压缩", 2200);
      }
    };
  }
  if ($("btn-menu-do-clear")) {
    $("btn-menu-do-clear").onclick = async (ev) => {
      ev.stopPropagation();
      closeCompactActionMenu();
      if (!state.sessionId) {
        if ($("chat-stream")) { $("chat-stream").innerHTML = ""; renderEmptyChatHint(); }
        showToast("当前对话已为空");
        return;
      }
      if (isSessionBusy(state.sessionId)) {
        showToast("当前对话正在生成中，请先停止后再清空", 2400);
        return;
      }
      const r = await apiPost("/api/harness/clear", { session_id: state.sessionId });
      if (r && r.ok) {
        state.runningSubagents = [];
        state.bgStreamBubble = null;
        const q = getSessionQueue(state.sessionId);
        q.items = [];
        q.paused = false;
        renderQueueBar();
        updateUsageBadge(null);
        if ($("chat-stream")) {
          $("chat-stream").innerHTML = "";
          renderEmptyChatHint();
        }
        showToast("已清空当前任务对话上下文（任务文件已保留）", 2300);
      } else {
        showToast(r?.message || "清空对话失败", 2600);
      }
    };
  }
  document.addEventListener("click", (ev) => {
    if (!ev.target.closest(".compact-menu-anchor") && !ev.target.closest("#chat-usage-pill")) {
      closeCompactActionMenu();
    }
  });
  $("btn-stop-chat").onclick = async () => {
    const sid = state.sessionId;
    const runInfo = sid ? state.activeRunsBySid.get(sid) : null;
    if (runInfo) {
      runInfo.stoppedByUser = true;
      try { runInfo.ctrl.abort(); } catch (_) {}
    }
    if (!sid) return;
    const r = await apiPost("/api/harness/interrupt", { session_id: sid });
    showToast(r.interrupted ? "已停止当前会话生成" : "已发送停止信号");
  };
  document.querySelectorAll(".tasks-filter-btn").forEach((btn) => {
    btn.onclick = () => {
      state.tasksCenterFilter = btn.dataset.tasksFilter || "active";
      if (state.tasksSelectedKeys instanceof Set) state.tasksSelectedKeys.clear();
      document.querySelectorAll(".tasks-filter-btn").forEach((b) => b.classList.toggle("active", b === btn));
      renderTasksCenter();
    };
  });
  if ($("btn-tasks-reload")) $("btn-tasks-reload").onclick = () => loadTasksCenter();
  if ($("btn-tasks-new")) $("btn-tasks-new").onclick = () => openNewTaskModal();
  if ($("btn-tasks-new-chat")) {
    $("btn-tasks-new-chat").onclick = async () => {
      await discardEphemeralIfUntouched();
      const dom = state.selectedDomainId || state.activeTaskDomain || state.sessionDomain || "GewuResearch";
      state.sessionDomain = dom;
      state.sessionScope = "default";
      if (!state.copilotOpen && typeof toggleCopilot === "function") toggleCopilot(true);
      await syncCopilotSessionForTask(dom, "default", { forceNew: true });
      state.selectedCenterKind = "session";
      state.selectedConversationId = state.sessionId || "";
      if (state.tasksCenterFilter !== "active" && state.tasksCenterFilter !== "sessions") {
        state.tasksCenterFilter = "active";
        document.querySelectorAll(".tasks-filter-btn").forEach((b) => b.classList.toggle("active", b.dataset.tasksFilter === "active"));
      }
      await loadTasksCenter({ silent: true });
      $("chat-input")?.focus();
      showToast("已开启新随手对话", 2000);
    };
  }
  if ($("btn-tasks-batch-archive")) {
    $("btn-tasks-batch-archive").onclick = async () => {
      const r = await apiPost("/api/tasks/lifecycle", { action: "batch_archive_completed" });
      if (r && r.ok) {
        showToast(r.archived_count > 0 ? `已一键归档 ${r.archived_count} 个已完成任务` : "暂无待归档的已完成任务", 2400);
        await Promise.allSettled([loadTasksCenter({ silent: true }), loadVaultTree(), loadDomainsOverview()]);
      }
    };
  }
  $("chat-stream")?.addEventListener("scroll", () => {
    const st = $("chat-stream");
    state.chatPinnedToBottom = isStreamNearBottom(st, 72);
    const jumpBtn = $("btn-chat-jump-bottom");
    if (jumpBtn && state.chatPinnedToBottom) jumpBtn.classList.add("hidden");
  });
  $("composer-popup")?.addEventListener("mousedown", (e) => {
    // Keep textarea focus while interacting with popup scrollbar
    e.preventDefault();
  });
  let _lastImeEndTs = 0;
  $("chat-input").addEventListener("compositionstart", () => { state.isImeComposing = true; });
  $("chat-input").addEventListener("compositionend", () => {
    state.isImeComposing = false;
    _lastImeEndTs = Date.now();
    handleComposerInputAutocomplete();
  });
  $("chat-input").addEventListener("input", () => {
    autoGrowChatInput();
    saveChatDraft();
    handleComposerInputAutocomplete();
  });
  $("chat-input").addEventListener("blur", () => { setTimeout(() => closeComposerPopup(), 160); });
  $("chat-input").addEventListener("keydown", (e) => {
    const imeJustEnded = (Date.now() - _lastImeEndTs) < 40;
    const inIme = Boolean(e.isComposing || state.isImeComposing || e.keyCode === 229 || imeJustEnded);
    if (state.popupOpen && state.popupItems.length) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        state.popupIndex = (state.popupIndex + 1) % state.popupItems.length;
        updateComposerPopupActive();
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        state.popupIndex = (state.popupIndex - 1 + state.popupItems.length) % state.popupItems.length;
        updateComposerPopupActive();
        return;
      }
      if ((e.key === "Tab" || (e.key === "Enter" && !e.ctrlKey && !e.metaKey && !e.shiftKey)) && !inIme) {
        e.preventDefault();
        applyComposerPopupItem(state.popupItems[state.popupIndex]);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        closeComposerPopup();
        return;
      }
    }
    if (e.key === "ArrowUp" && !$("chat-input").value && state.lastSentPrompt && !inIme) {
      e.preventDefault();
      const inp = $("chat-input");
      inp.value = state.lastSentPrompt;
      autoGrowChatInput();
      try { inp.setSelectionRange(inp.value.length, inp.value.length); } catch (_) {}
      return;
    }
    const needMod = Boolean(state.settings.send_on_ctrl_enter);
    if (e.key === "Enter" && !inIme) {
      if (needMod) {
        if (e.ctrlKey || e.metaKey) { e.preventDefault(); sendChatTurn(); }
      } else {
        if (!e.shiftKey) { e.preventDefault(); sendChatTurn(); }
      }
    }
  });
  $("chat-stream").addEventListener("click", (e) => {
    const a = e.target.closest("a.wikilink");
    if (a && a.dataset.card) handleWikilinkClick(a.dataset.card, a.dataset.heading || "");
  });
  $("subagent-trace-body")?.addEventListener("click", (e) => {
    const a = e.target.closest("a.wikilink");
    if (a && a.dataset.card) {
      $("modal-subagent-trace")?.classList.add("hidden");
      handleWikilinkClick(a.dataset.card, a.dataset.heading || "");
    }
  });
  $("engine-select").onchange = async (e) => {
    await switchActiveEngine(e.target.value);
  };
  $("model-select").onchange = async (e) => {
    state.selectedModel = e.target.value;
    populateThinkingPicker(state.selectedModel);
    const patch = {
      selected_model_by_engine: { ...(state.settings.selected_model_by_engine || {}), [state.engine]: state.selectedModel },
    };
    if (state.engine === "opencode") patch.selected_model = state.selectedModel;
    await saveWebosSettings(patch, true);
  };
  $("thinking-select").onchange = async (e) => {
    state.selectedThinking = e.target.value;
    const nextTmap = { ...(state.settings.thinking_by_model || {}), [`${state.engine}:${state.selectedModel}`]: state.selectedThinking };
    if (state.engine === "opencode") nextTmap[state.selectedModel] = state.selectedThinking;
    await saveWebosSettings({ thinking_by_model: nextTmap }, true);
  };
  $("perm-mode-select").onchange = async (e) => {
    state.permissionMode = e.target.value;
    await saveWebosSettings({ permission_mode: state.permissionMode }, true);
  };

  // Terminal Drawer & Shortcuts
  const toggleDrawer = () => $("terminal-drawer").classList.toggle("hidden");
  $("btn-toggle-drawer").onclick = toggleDrawer;
  $("btn-close-drawer").onclick = toggleDrawer;
  $("btn-run-term").onclick = runTermCmd;
  $("term-input").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing && e.keyCode !== 229) runTermCmd(); });

  window.addEventListener("pagehide", () => { discardEphemeralIfUntouched({ keepalive: true }); });
  window.addEventListener("beforeunload", (e) => {
    discardEphemeralIfUntouched({ keepalive: true });
    const hasDirtyJournal = state.journal?.docs instanceof Map && Array.from(state.journal.docs.values()).some((d) => d && d.dirty);
    if (state.dirtyEditorPath || hasDirtyJournal) {
      e.preventDefault();
      e.returnValue = "";
    }
  });

  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      const modal = $("modal-cmd-palette");
      if (modal && !modal.classList.contains("hidden")) closeCmdPalette();
      else openCmdPalette();
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "j") { e.preventDefault(); toggleCopilot(); }
    if ((e.metaKey || e.ctrlKey) && e.key === "\\") { e.preventDefault(); toggleCenterCollapse(); }
    if ((e.metaKey || e.ctrlKey) && e.key === ",") { e.preventDefault(); openSettingsModal(); }
    if (e.ctrlKey && e.key === "`") { e.preventDefault(); toggleDrawer(); }
    if (e.key === "Escape") {
      // Dismiss only the topmost open layer (preserves underlying modals & reading state)
      if ($("modal-ui-dialog") && !$("modal-ui-dialog").classList.contains("hidden")) {
        closeUiDialog(null); return;
      }
      const jrnLb = $("jrn-asset-lightbox");
      if (jrnLb && !jrnLb.classList.contains("hidden")) {
        jrnLb.remove(); return;
      }
      const hadPopup =
        ($("composer-popup") && !$("composer-popup").classList.contains("hidden"))
        || ($("compact-action-menu") && !$("compact-action-menu").classList.contains("hidden"))
        || ($("recent-popover") && !$("recent-popover").classList.contains("hidden"))
        || !!document.querySelector(".stitch-select-menu");
      if (hadPopup) {
        closeComposerPopup();
        closeCompactActionMenu();
        closeRecentPopover();
        closeStitchSelectMenu();
        return;
      }
      if ($("modal-cmd-palette") && !$("modal-cmd-palette").classList.contains("hidden")) {
        closeCmdPalette(); return;
      }
      if ($("modal-delete-task") && !$("modal-delete-task").classList.contains("hidden")) {
        closeDeleteTaskModal(); return;
      }
      if ($("modal-new-task") && !$("modal-new-task").classList.contains("hidden")) {
        $("modal-new-task").classList.add("hidden"); return;
      }
      if ($("modal-subagent-trace") && !$("modal-subagent-trace").classList.contains("hidden")) {
        $("modal-subagent-trace").classList.add("hidden"); return;
      }
      if ($("modal-settings") && !$("modal-settings").classList.contains("hidden")) {
        if (state._catalogRetryTimer) { clearTimeout(state._catalogRetryTimer); state._catalogRetryTimer = null; }
        $("modal-settings").classList.add("hidden"); return;
      }
      if ($("modal-pending") && !$("modal-pending").classList.contains("hidden")) {
        $("modal-pending").classList.add("hidden"); return;
      }
      if ($("terminal-drawer") && !$("terminal-drawer").classList.contains("hidden")) {
        $("terminal-drawer").classList.add("hidden"); return;
      }
      if (state.activeNav === "deliverables" && state.volReadingMode !== "normal") {
        setVolReadingMode("normal");
      }
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      const wasDisconnected = !state.sseConnected;
      if (wasDisconnected) {
        _sseBackoffMs = 900;
        connectSSE();
      }
      if (wasDisconnected && state.sessionId && !state.chatBusy && !state.bgStreamBubble) {
        loadAndRenderSessionHistory(state.sessionId);
      }
      flushHiddenDirtyFlags();
    }
  });
}

function renderDomainsLoadingSkeleton() {
  const box = $("domains-stage-scroll");
  if (!box || box.childElementCount > 0) return;
  box.innerHTML = `
    <div class="stage-inner">
      <div class="overview-hero-row">
        <h1 class="hero-h1">工作舱<span class="hero-en-sub">WorkPods</span></h1>
        <div class="muted-sm">正在加载工作区工作舱与任务状态…</div>
      </div>
      <div class="dom-cards-stack">
        <div class="dom-ov-card dom-skeleton-card"><div class="dom-skel-bar w-40"></div><div class="dom-skel-bar w-75"></div><div class="dom-skel-bar w-55"></div></div>
        <div class="dom-ov-card dom-skeleton-card"><div class="dom-skel-bar w-35"></div><div class="dom-skel-bar w-70"></div><div class="dom-skel-bar w-50"></div></div>
        <div class="dom-ov-card dom-skeleton-card"><div class="dom-skel-bar w-45"></div><div class="dom-skel-bar w-65"></div><div class="dom-skel-bar w-50"></div></div>
      </div>
    </div>
  `;
}

async function boot() {
  applyTheme(document.documentElement.classList.contains("dark") ? "dark" : "light");
  initStitchSelectEnhancer();
  initPaneResizer();
  initVolTreeResizer();
  bindEvents();
  renderEmptyChatHint();
  if (_IS_BROWSER_JOURNAL) {
    state.copilotOpen = false;
    state.activeNav = "journal";
    document.title = "格物 · 工作日志";
    document.querySelectorAll(".stage-view").forEach((el) => el.classList.remove("active"));
    $("view-journal")?.classList.add("active");
    applyVolReadingMode();
    renderChrome();
    connectSSE();
    let jKind = (_URL_PARAMS.get("kind") || "").trim();
    let jName = (_URL_PARAMS.get("name") || "").trim();
    if (!jName && _RAW_URL_PATH.startsWith("__journal__/")) {
      const segs = _RAW_URL_PATH.split("/");
      jKind = segs[1] || "journal";
      jName = segs.slice(2).join("/");
    }
    const wj = await ensureLazyModule("work-journal");
    if (jKind === "page" && jName) {
      await wj.loadWorkJournal({ silent: true });
      await wj.openJournalPage(jName, { skipNav: true });
    } else {
      await wj.loadWorkJournal({ focusDate: jName });
    }
    return;
  }
  if (_IS_BROWSER_READER) {
    state.copilotOpen = false;
    state.activeNav = "deliverables";
    document.title = "格物 · 文档阅读器";
    document.querySelectorAll(".stage-view").forEach((el) => el.classList.remove("active"));
    $("view-deliverables")?.classList.add("active");
    applyVolReadingMode();
    renderChrome();
    await loadVolumeBrowser({ full: !!_INITIAL_READER_PATH });
    if (_INITIAL_READER_PATH) {
      const vb = await ensureLazyModule("volume-browser");
      const hit = vb.findVolumeNode(state.volRoots, _INITIAL_READER_PATH);
      if (hit && hit.type === "dir") {
        await vb.selectVolumeDir(hit.rel_path);
      } else {
        const nm = _INITIAL_READER_PATH.split("/").pop() || _INITIAL_READER_PATH;
        const ext = nm.includes(".") ? "." + nm.split(".").pop().toLowerCase() : "";
        await vb.openVolumeBrowserFile(hit || { rel_path: _INITIAL_READER_PATH, name: nm, ext });
      }
    }
    return;
  }
  renderDomainsLoadingSkeleton();
  // Critical first-paint path only: render main workspace immediately (< 150ms), never block on pending/catalog/volumes!
  await Promise.allSettled([loadDesktopState(), loadDomainsOverview()]);
  renderChrome();
  renderDomainsSpace();
  renderCopilotContext();
  connectSSE();
  const initDom = state.selectedDomainId || state.recentTasks[0]?.domain || "GewuResearch";
  const initSc = "default";
  state.sessionDomain = initDom;
  state.sessionScope = "default";
  syncCopilotTaskChip();
  restoreChatDraft();
  // Non-blocking background hydration (volume browser loads lazily when user opens Deliverables tab)
  Promise.allSettled([
    hydrateTaskBadgesSilent(),
    loadPending(),
    hydrateCatalogSilent(),
    loadVaultTree(),
  ]);
}

function closeCompactActionMenu() {
  $("compact-action-menu")?.classList.add("hidden");
}


// ================= Native ES Module Context Bus & On-Demand Lazy Loader =================
const _lazyPromises = new Map();
const ctx = {};
Object.assign(ctx, { $, COND_FIELD_PLAIN, COND_VALUE_PLAIN, CSRF, ENGINE_SHORT_NAMES, LIVE_HARNESS_ENGINES, OBJ_PLAIN_DICT, STATUS_PLAIN_DICT, apiGet, apiPost, applySpaceNameBadge, applyTaskRenameFromResp, applyVisualSettings, applyVolReadingMode, attachCopilotTurnLinks, bindEvents, boot, closeCompactActionMenu, closeDeleteTaskModal, closeUiDialog, confirmDeleteTask, confirmDiscardDirtyDoc, connectSSE, copyTextSafe, cycleVolReadingMode, discardEphemeralIfUntouched, domainIcon, domainIconHtml, domainIconText, escapeHtml, extractRubricBullets, fmtGateCode, fmtGateFull, fmtGateShortName, getActiveDocEl, getActiveDocShell, getAutoContextDescriptor, getChatDraftStorageKey, getCuratedModels, getEngineDefaultModel, getEngineModels, getEngineSavedModel, getEngineWhitelist, goDomainsHome, hydrateMarkdownEl, hydrateMarkdownView, isGatePassedStatus, isLiveHarnessEngine, isPreviewableImageExt, isPreviewableOfficeExt, isPreviewablePdfExt, isReadableTextExt, isStreamNearBottom, jumpToCopilotTurn, loadDesktopState, loadDomainsOverview, loadVaultTree, markActiveTaskTouched, objPlainInfo, openBatchDeleteChoiceModal, openDeleteTaskModal, openDeliverableView, openDomainDetail, openFullCanvasCreateDomain, openSettingsModal, openTaskSideQuest, parseDomainScopeFromRelPath, parseMarkdownFrontmatter, populateComposerPickers, populateThinkingPicker, quickStartZeroFrictionTask, renderChrome, renderCopilotContext, renderDomainRingHtml, renderDomainsSpace, renderLeftRailFileTree, renderMarkdownSafe, renderRichMarkdown, restoreChatDraft, returnToTaskFromDeliverable, runTermCmd, saveChatDraft, saveWebosSettings, scrollToMarkdownHeading, setSelectVisible, setVolReadingMode, showGitSnapshotsInChat, showToast, splitFrontmatter, state, statusPlainList, switchActiveEngine, switchNav, toggleCenterCollapse, toggleCopilot, translateConditionWhen, translateGateToPlain, translateHomework, translateQuestionPolicy, translateSignoff, uiConfirm, uiPrompt, viIconHtml });

async function ensureLazyModule(modId) {
  if (!_lazyPromises.has(modId)) {
    const p = import(`/webos/modules/${modId}.js`)
      .then((m) => m.mount(ctx))
      .catch((err) => {
        _lazyPromises.delete(modId);
        throw err;
      });
    _lazyPromises.set(modId, p);
  }
  return _lazyPromises.get(modId);
}

async function hydrateTaskBadgesSilent() {
  const d = await apiGet("/api/tasks/runs?include_archived=1");
  if (!d || !d.ok) return;
  state.tasksCenterItems = d.tasks || [];
  state.tasksCenterCounts = d.counts || {};
  const runCnt = Number(d.counts?.running || 0);
  const bdg = $("badge-tasks-running");
  if (bdg) { bdg.textContent = String(runCnt); bdg.classList.toggle("hidden", runCnt === 0); }
  const archBdg = $("badge-tasks-archived");
  if (archBdg) archBdg.textContent = Number(d.counts?.archived || 0) > 0 ? `(${d.counts.archived})` : "";
  if (typeof ctx.syncCopilotTaskChip === "function") ctx.syncCopilotTaskChip();
}

async function hydrateCatalogSilent() {
  const [engRes, catRes] = await Promise.all([apiGet("/api/harness/engines"), apiGet("/api/harness/catalog")]);
  if (engRes?.ok) state.enginesList = engRes.engines || [];
  if (catRes?.ok) {
    state.catalog = catRes;
    state.opencodeOnline = !!catRes.opencode_online;
    if (catRes.settings) state.settings = { ...state.settings, ...catRes.settings };
  }
  const savedEng = String(state.settings.selected_engine || "").trim().toLowerCase();
  const availIds = new Set((state.enginesList || []).map((e) => e.id));
  if (savedEng && (!availIds.size || availIds.has(savedEng))) {
    state.engine = savedEng;
  } else if (state.engine === "local-gateway" && engRes?.default_engine && engRes.default_engine !== "local-gateway") {
    state.engine = engRes.default_engine;
  }
  if ($("engine-select") && state.engine) $("engine-select").value = state.engine;
  populateComposerPickers();
}

function appendChatBubble(...a) { return ctx.appendChatBubble(...a); }
function applyComposerPopupItem(...a) { return ctx.applyComposerPopupItem(...a); }
ctx.applyStudioView = async (...a) => (await ensureLazyModule("domain-views")).applyStudioView(...a); function applyStudioView(...a) { return ctx.applyStudioView(...a); }
function applyTheme(...a) { return ctx.applyTheme(...a); }
function attachDomainPatchCards(...a) { return ctx.attachDomainPatchCards(...a); }
function autoGrowChatInput(...a) { return ctx.autoGrowChatInput(...a); }
ctx.bindNewTaskModalEvents = async (...a) => (await ensureLazyModule("tasks-center")).bindNewTaskModalEvents(...a); function bindNewTaskModalEvents(...a) { return ctx.bindNewTaskModalEvents(...a); }
function bindTreeResizer(...a) { return ctx.bindTreeResizer(...a); }
function buildActiveDomainContext(...a) { return ctx.buildActiveDomainContext(...a); }
function buildHumanDiffRows(...a) { return ctx.buildHumanDiffRows(...a); }
ctx.buildImportDomainForm = async (...a) => (await ensureLazyModule("domain-views")).buildImportDomainForm(...a); function buildImportDomainForm(...a) { return ctx.buildImportDomainForm(...a); }
ctx.buildStartHeroCard = async (...a) => (await ensureLazyModule("domain-views")).buildStartHeroCard(...a); function buildStartHeroCard(...a) { return ctx.buildStartHeroCard(...a); }
ctx.captureStudioSelection = async (...a) => (await ensureLazyModule("domain-views")).captureStudioSelection(...a); function captureStudioSelection(...a) { return ctx.captureStudioSelection(...a); }
ctx.clearDagCustomLayout = async (...a) => (await ensureLazyModule("domain-views")).clearDagCustomLayout(...a); function clearDagCustomLayout(...a) { return ctx.clearDagCustomLayout(...a); }
function clearEmptyChatHint(...a) { return ctx.clearEmptyChatHint(...a); }
function closeCmdPalette(...a) { return ctx.closeCmdPalette(...a); }
function closeComposerPopup(...a) { return ctx.closeComposerPopup(...a); }
ctx.closeNewTaskModal = async (...a) => (await ensureLazyModule("tasks-center")).closeNewTaskModal(...a); function closeNewTaskModal(...a) { return ctx.closeNewTaskModal(...a); }
function closeRecentPopover(...a) { return ctx.closeRecentPopover(...a); }
function closeStitchSelectMenu(...a) { return ctx.closeStitchSelectMenu(...a); }
function collectAllDirPaths(nodes, acc = []) {
  (nodes || []).forEach((n) => {
    if (n && n.type === "dir") {
      acc.push(n.rel_path);
      collectAllDirPaths(n.children || [], acc);
    }
  });
  return acc;
}
ctx.collectAllDirPaths = collectAllDirPaths;
ctx.collectFilesForActiveTask = async (...a) => (await ensureLazyModule("domain-views")).collectFilesForActiveTask(...a); function collectFilesForActiveTask(...a) { return ctx.collectFilesForActiveTask(...a); }
function createStreamingAssistantBubble(...a) { return ctx.createStreamingAssistantBubble(...a); }
function createThinkDetails(...a) { return ctx.createThinkDetails(...a); }
function deleteCurrentCopilotSession(...a) { return ctx.deleteCurrentCopilotSession(...a); }
function enhanceStitchSelect(...a) { return ctx.enhanceStitchSelect(...a); }
function ensureChatJumpButton(...a) { return ctx.ensureChatJumpButton(...a); }
function ensureChatSession(...a) { return ctx.ensureChatSession(...a); }
ctx.expandAncestorsForPath = async (...a) => (await ensureLazyModule("volume-browser")).expandAncestorsForPath(...a); function expandAncestorsForPath(...a) { return ctx.expandAncestorsForPath(...a); }
ctx.expandLazyVolumeDir = async (...a) => (await ensureLazyModule("volume-browser")).expandLazyVolumeDir(...a); function expandLazyVolumeDir(...a) { return ctx.expandLazyVolumeDir(...a); }
function extractDomainPatches(...a) { return ctx.extractDomainPatches(...a); }
ctx.filterFilesForGate = async (...a) => (await ensureLazyModule("domain-views")).filterFilesForGate(...a); function filterFilesForGate(...a) { return ctx.filterFilesForGate(...a); }
ctx.filterVolumeNodes = async (...a) => (await ensureLazyModule("volume-browser")).filterVolumeNodes(...a); function filterVolumeNodes(...a) { return ctx.filterVolumeNodes(...a); }
function findVolumeNode(nodes, relPath) {
  for (const n of (nodes || [])) {
    if (n.rel_path === relPath) return n;
    if (n.type === "dir" && n.children && n.children.length) {
      const hit = findVolumeNode(n.children, relPath);
      if (hit) return hit;
    }
  }
  return null;
}
ctx.findVolumeNode = findVolumeNode;
function fmtBytes(n) {
  const v = Number(n || 0);
  if (v < 1024) return `${v} B`;
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`;
  return `${(v / (1024 * 1024)).toFixed(1)} MB`;
}
ctx.fmtBytes = fmtBytes;
const _BEIJING_OFFSET_MS = 8 * 3600 * 1000;
function _parseToEpochMs(val) {
  if (val === undefined || val === null || val === "") return NaN;
  if (val instanceof Date) return val.getTime();
  if (typeof val === "number" && Number.isFinite(val)) {
    if (val <= 0) return NaN;
    return val < 1e12 ? val * 1000 : val;
  }
  const s = String(val).trim();
  if (!s) return NaN;
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return Date.parse(`${s}T00:00:00+08:00`);
  if (/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?$/.test(s)) {
    return Date.parse(`${s.replace(" ", "T")}+08:00`);
  }
  return Date.parse(s);
}
function fmtBeijingTime(val, opts = {}) {
  if (val === undefined || val === null || val === "") return "";
  const rawStr = typeof val === "string" ? val.trim() : "";
  if (rawStr && /^\d{4}-\d{2}-\d{2}$/.test(rawStr) && !opts.forceTime) return rawStr;
  const ms = _parseToEpochMs(val);
  if (!Number.isFinite(ms)) return rawStr || "";
  const d = new Date(ms + _BEIJING_OFFSET_MS);
  const pad = (x) => String(x).padStart(2, "0");
  const Y = d.getUTCFullYear();
  const M = pad(d.getUTCMonth() + 1);
  const D = pad(d.getUTCDate());
  const h = pad(d.getUTCHours());
  const m = pad(d.getUTCMinutes());
  const s = pad(d.getUTCSeconds());
  if (opts.dateOnly) return `${Y}-${M}-${D}`;
  if (opts.short) return `${M}-${D} ${h}:${m}`;
  if (opts.withSeconds) return `${Y}-${M}-${D} ${h}:${m}:${s}`;
  return `${Y}-${M}-${D} ${h}:${m}`;
}
ctx.fmtBeijingTime = fmtBeijingTime;
function fmtMtime(sec) {
  return fmtBeijingTime(sec);
}
ctx.fmtMtime = fmtMtime;
function formatAssistantFooterHtml(...a) { return ctx.formatAssistantFooterHtml(...a); }
function formatDurationMs(...a) { return ctx.formatDurationMs(...a); }
ctx.getDagLayoutStorageKey = async (...a) => (await ensureLazyModule("domain-views")).getDagLayoutStorageKey(...a); function getDagLayoutStorageKey(...a) { return ctx.getDagLayoutStorageKey(...a); }
function getSessionQueue(...a) { return ctx.getSessionQueue(...a); }
function handleComposerInputAutocomplete(...a) { return ctx.handleComposerInputAutocomplete(...a); }
ctx.handleWikilinkClick = async (...a) => (await ensureLazyModule("domain-views")).handleWikilinkClick(...a); function handleWikilinkClick(...a) { return ctx.handleWikilinkClick(...a); }
function initPaneResizer(...a) { return ctx.initPaneResizer(...a); }
function initStitchSelectEnhancer(...a) { return ctx.initStitchSelectEnhancer(...a); }
function initVolTreeResizer(...a) { return ctx.initVolTreeResizer(...a); }
function isSessionBusy(...a) { return ctx.isSessionBusy(...a); }
function loadAndRenderSessionHistory(...a) { return ctx.loadAndRenderSessionHistory(...a); }
ctx.loadDagCustomLayout = async (...a) => (await ensureLazyModule("domain-views")).loadDagCustomLayout(...a); function loadDagCustomLayout(...a) { return ctx.loadDagCustomLayout(...a); }
ctx.loadDomainDetail = async (...a) => (await ensureLazyModule("domain-views")).loadDomainDetail(...a); function loadDomainDetail(...a) { return ctx.loadDomainDetail(...a); }
ctx.loadEnginesStage = async (...a) => (await ensureLazyModule("settings-engines")).loadEnginesStage(...a); function loadEnginesStage(...a) { return ctx.loadEnginesStage(...a); }
ctx.loadPacks = async (...a) => (await ensureLazyModule("peer-plaza")).loadPacks(...a); function loadPacks(...a) { return ctx.loadPacks(...a); }
ctx.loadPeerStage = async (...a) => (await ensureLazyModule("peer-plaza")).loadPeerStage(...a); function loadPeerStage(...a) { return ctx.loadPeerStage(...a); }
function loadPending(...a) { return ctx.loadPending(...a); }
ctx.loadTasksCenter = async (...a) => (await ensureLazyModule("tasks-center")).loadTasksCenter(...a); function loadTasksCenter(...a) { return ctx.loadTasksCenter(...a); }
ctx.loadVolumeBrowser = async (...a) => (await ensureLazyModule("volume-browser")).loadVolumeBrowser(...a); function loadVolumeBrowser(...a) { return ctx.loadVolumeBrowser(...a); }
ctx.loadWorkJournal = async (...a) => (await ensureLazyModule("work-journal")).loadWorkJournal(...a); function loadWorkJournal(...a) { return ctx.loadWorkJournal(...a); }
ctx.openJournalTarget = async (...a) => (await ensureLazyModule("work-journal")).openJournalTarget(...a);
ctx.hydrateJournalBadgeSilent = async (...a) => (await ensureLazyModule("work-journal")).hydrateJournalBadgeSilent(...a); function hydrateJournalBadgeSilent(...a) { return ctx.hydrateJournalBadgeSilent(...a); }
ctx.handleJournalExternalChange = async (...a) => (await ensureLazyModule("work-journal")).handleJournalExternalChange(...a); function handleJournalExternalChange(...a) { return ctx.handleJournalExternalChange(...a); }
function maybeScrollChatToBottom(...a) { return ctx.maybeScrollChatToBottom(...a); }
ctx.mountDocShell = async (...a) => (await ensureLazyModule("domain-views")).mountDocShell(...a); function mountDocShell(...a) { return ctx.mountDocShell(...a); }
ctx.navigateDocHistory = async (...a) => (await ensureLazyModule("domain-views")).navigateDocHistory(...a); function navigateDocHistory(...a) { return ctx.navigateDocHistory(...a); }
function openCmdPalette(...a) { return ctx.openCmdPalette(...a); }
ctx.openFileInTaskSideQuest = async (...a) => (await ensureLazyModule("domain-views")).openFileInTaskSideQuest(...a); function openFileInTaskSideQuest(...a) { return ctx.openFileInTaskSideQuest(...a); }
ctx.openLiveSessionsView = async (...a) => (await ensureLazyModule("tasks-center")).openLiveSessionsView(...a); function openLiveSessionsView(...a) { return ctx.openLiveSessionsView(...a); }
ctx.openNewTaskModal = async (...a) => (await ensureLazyModule("tasks-center")).openNewTaskModal(...a); function openNewTaskModal(...a) { return ctx.openNewTaskModal(...a); }
function openPendingModal(...a) { return ctx.openPendingModal(...a); }
function openStitchSelectMenu(...a) { return ctx.openStitchSelectMenu(...a); }
function openSubagentTraceModal(...a) { return ctx.openSubagentTraceModal(...a); }
ctx.openTicketCopilotSession = async (...a) => (await ensureLazyModule("peer-plaza")).openTicketCopilotSession(...a); function openTicketCopilotSession(...a) { return ctx.openTicketCopilotSession(...a); }
function openToolFilePathInReader(...a) { return ctx.openToolFilePathInReader(...a); }
ctx.openVolumeBrowserFile = async (...a) => (await ensureLazyModule("volume-browser")).openVolumeBrowserFile(...a); function openVolumeBrowserFile(...a) { return ctx.openVolumeBrowserFile(...a); }
ctx.parseDelimitedRows = async (...a) => (await ensureLazyModule("domain-views")).parseDelimitedRows(...a); function parseDelimitedRows(...a) { return ctx.parseDelimitedRows(...a); }
ctx.promptCreateTaskDraft = async (...a) => (await ensureLazyModule("domain-views")).promptCreateTaskDraft(...a); function promptCreateTaskDraft(...a) { return ctx.promptCreateTaskDraft(...a); }
ctx.recordDocNavHistory = async (...a) => (await ensureLazyModule("domain-views")).recordDocNavHistory(...a); function recordDocNavHistory(...a) { return ctx.recordDocNavHistory(...a); }
function refreshSessionListBar(...a) { return ctx.refreshSessionListBar(...a); }
function renderCmdPalette(...a) { return ctx.renderCmdPalette(...a); }
function renderComposerPopup(...a) { return ctx.renderComposerPopup(...a); }
ctx.renderDeliverableDocStage = async (...a) => (await ensureLazyModule("domain-views")).renderDeliverableDocStage(...a); function renderDeliverableDocStage(...a) { return ctx.renderDeliverableDocStage(...a); }
ctx.renderDomainPanoramicDetail = async (...a) => (await ensureLazyModule("domain-views")).renderDomainPanoramicDetail(...a); function renderDomainPanoramicDetail(...a) { return ctx.renderDomainPanoramicDetail(...a); }
ctx.renderDomainShareTab = async (...a) => (await ensureLazyModule("domain-views")).renderDomainShareTab(...a); function renderDomainShareTab(...a) { return ctx.renderDomainShareTab(...a); }
function renderEmptyChatHint(...a) { return ctx.renderEmptyChatHint(...a); }
ctx.renderFullCanvasCreateDomain = async (...a) => (await ensureLazyModule("domain-views")).renderFullCanvasCreateDomain(...a); function renderFullCanvasCreateDomain(...a) { return ctx.renderFullCanvasCreateDomain(...a); }
function renderHistoryItemsIntoContainer(...a) { return ctx.renderHistoryItemsIntoContainer(...a); }
ctx.renderHtmlSandboxInto = async (...a) => (await ensureLazyModule("domain-views")).renderHtmlSandboxInto(...a); function renderHtmlSandboxInto(...a) { return ctx.renderHtmlSandboxInto(...a); }
ctx.renderJsonViewerInto = async (...a) => (await ensureLazyModule("domain-views")).renderJsonViewerInto(...a); function renderJsonViewerInto(...a) { return ctx.renderJsonViewerInto(...a); }
ctx.renderOfficePreviewInto = async (...a) => (await ensureLazyModule("domain-views")).renderOfficePreviewInto(...a); function renderOfficePreviewInto(...a) { return ctx.renderOfficePreviewInto(...a); }
ctx.renderOneToOnePlaybook = async (...a) => (await ensureLazyModule("domain-views")).renderOneToOnePlaybook(...a); function renderOneToOnePlaybook(...a) { return ctx.renderOneToOnePlaybook(...a); }
ctx.renderPanoramicGateCanvas = async (...a) => (await ensureLazyModule("domain-views")).renderPanoramicGateCanvas(...a); function renderPanoramicGateCanvas(...a) { return ctx.renderPanoramicGateCanvas(...a); }
ctx.renderPeerChatPaneInto = async (...a) => (await ensureLazyModule("peer-plaza")).renderPeerChatPaneInto(...a); function renderPeerChatPaneInto(...a) { return ctx.renderPeerChatPaneInto(...a); }
ctx.renderPeerSelfChips = async (...a) => (await ensureLazyModule("peer-plaza")).renderPeerSelfChips(...a); function renderPeerSelfChips(...a) { return ctx.renderPeerSelfChips(...a); }
ctx.renderPeerWorkspace = async (...a) => (await ensureLazyModule("peer-plaza")).renderPeerWorkspace(...a); function renderPeerWorkspace(...a) { return ctx.renderPeerWorkspace(...a); }
function renderQueueBar(...a) { return ctx.renderQueueBar(...a); }
ctx.renderSpreadsheetTable = async (...a) => (await ensureLazyModule("domain-views")).renderSpreadsheetTable(...a); function renderSpreadsheetTable(...a) { return ctx.renderSpreadsheetTable(...a); }
function renderSubagentWakeupElement(...a) { return ctx.renderSubagentWakeupElement(...a); }
ctx.renderTaskSettingsPanel = async (...a) => (await ensureLazyModule("tasks-center")).renderTaskSettingsPanel(...a); function renderTaskSettingsPanel(...a) { return ctx.renderTaskSettingsPanel(...a); }
ctx.renderTaskSideQuest = async (...a) => (await ensureLazyModule("domain-views")).renderTaskSideQuest(...a); function renderTaskSideQuest(...a) { return ctx.renderTaskSideQuest(...a); }
ctx.renderTasksCenter = async (...a) => (await ensureLazyModule("tasks-center")).renderTasksCenter(...a); function renderTasksCenter(...a) { return ctx.renderTasksCenter(...a); }
function renderToolCardElement(...a) { return ctx.renderToolCardElement(...a); }
ctx.renderVolumeBrowser = async (...a) => (await ensureLazyModule("volume-browser")).renderVolumeBrowser(...a); function renderVolumeBrowser(...a) { return ctx.renderVolumeBrowser(...a); }
ctx.renderVolumeBrowserMain = async (...a) => (await ensureLazyModule("volume-browser")).renderVolumeBrowserMain(...a); function renderVolumeBrowserMain(...a) { return ctx.renderVolumeBrowserMain(...a); }
ctx.renderVolumeTree = async (...a) => (await ensureLazyModule("volume-browser")).renderVolumeTree(...a); function renderVolumeTree(...a) { return ctx.renderVolumeTree(...a); }
ctx.renderYamlBar = async (...a) => (await ensureLazyModule("domain-views")).renderYamlBar(...a); function renderYamlBar(...a) { return ctx.renderYamlBar(...a); }
ctx.runTaskLifecycleAction = async (...a) => (await ensureLazyModule("tasks-center")).runTaskLifecycleAction(...a); function runTaskLifecycleAction(...a) { return ctx.runTaskLifecycleAction(...a); }
ctx.saveDagCustomLayout = async (...a) => (await ensureLazyModule("domain-views")).saveDagCustomLayout(...a); function saveDagCustomLayout(...a) { return ctx.saveDagCustomLayout(...a); }
ctx.saveWorkbenchDraft = async (...a) => (await ensureLazyModule("domain-views")).saveWorkbenchDraft(...a); function saveWorkbenchDraft(...a) { return ctx.saveWorkbenchDraft(...a); }
ctx.sealActiveCard = async (...a) => (await ensureLazyModule("domain-views")).sealActiveCard(...a); function sealActiveCard(...a) { return ctx.sealActiveCard(...a); }
ctx.selectPeerFriend = async (...a) => (await ensureLazyModule("peer-plaza")).selectPeerFriend(...a); function selectPeerFriend(...a) { return ctx.selectPeerFriend(...a); }
ctx.selectVolumeDir = async (...a) => (await ensureLazyModule("volume-browser")).selectVolumeDir(...a); function selectVolumeDir(...a) { return ctx.selectVolumeDir(...a); }
function sendChatTurn(...a) { return ctx.sendChatTurn(...a); }
function setChatBusy(...a) { return ctx.setChatBusy(...a); }
ctx.setNewTaskModalMode = async (...a) => (await ensureLazyModule("tasks-center")).setNewTaskModalMode(...a); function setNewTaskModalMode(...a) { return ctx.setNewTaskModalMode(...a); }
ctx.signoffActiveDeliverable = async (...a) => (await ensureLazyModule("domain-views")).signoffActiveDeliverable(...a); function signoffActiveDeliverable(...a) { return ctx.signoffActiveDeliverable(...a); }
function syncActiveFileFromDisk(...a) { return ctx.syncActiveFileFromDisk(...a); }
function syncChatBusyForCurrentSession(...a) { return ctx.syncChatBusyForCurrentSession(...a); }
function syncCopilotSessionForTask(...a) { return ctx.syncCopilotSessionForTask(...a); }
function syncCopilotTaskChip(...a) { return ctx.syncCopilotTaskChip(...a); }
function syncStitchSelect(...a) { return ctx.syncStitchSelect(...a); }
function toggleRecentPopover(...a) { return ctx.toggleRecentPopover(...a); }
function toggleTheme(...a) { return ctx.toggleTheme(...a); }
ctx.unlockActiveCard = async (...a) => (await ensureLazyModule("domain-views")).unlockActiveCard(...a); function unlockActiveCard(...a) { return ctx.unlockActiveCard(...a); }
function updateComposerPopupActive(...a) { return ctx.updateComposerPopupActive(...a); }
function updateLiveConnectionPill(...a) { return ctx.updateLiveConnectionPill(...a); }
ctx.updatePeerDockBadge = async (...a) => (await ensureLazyModule("peer-plaza")).updatePeerDockBadge(...a); function updatePeerDockBadge(...a) { return ctx.updatePeerDockBadge(...a); }
function updateSubagentStatusInDom(...a) { return ctx.updateSubagentStatusInDom(...a); }
function updateUsageBadge(...a) { return ctx.updateUsageBadge(...a); }
ctx.uploadPackZip = async (...a) => (await ensureLazyModule("peer-plaza")).uploadPackZip(...a); function uploadPackZip(...a) { return ctx.uploadPackZip(...a); }
function upsertToolCard(...a) { return ctx.upsertToolCard(...a); }
ctx.volumeFileIcon = async (...a) => (await ensureLazyModule("volume-browser")).volumeFileIcon(...a); function volumeFileIcon(...a) { return ctx.volumeFileIcon(...a); }
mountUxShell(ctx);
mountCopilotChat(ctx);
boot();
