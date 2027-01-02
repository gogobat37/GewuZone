// GewuWeb ES Module: settings-engines.js (lazy · zero-build native ESM)
export function mount(ctx) {
  const { $, ENGINE_SHORT_NAMES, state } = ctx;
  const apiGet = (...a) => ctx.apiGet(...a);
  const apiPost = (...a) => ctx.apiPost(...a);
  const applySpaceNameBadge = (...a) => ctx.applySpaceNameBadge(...a);
  const applyVisualSettings = (...a) => ctx.applyVisualSettings(...a);
  const escapeHtml = (...a) => ctx.escapeHtml(...a);
  const getEngineModels = (...a) => ctx.getEngineModels(...a);
  const getEngineWhitelist = (...a) => ctx.getEngineWhitelist(...a);
  const isLiveHarnessEngine = (...a) => ctx.isLiveHarnessEngine(...a);
  const loadDesktopState = (...a) => ctx.loadDesktopState(...a);
  const loadDomainsOverview = (...a) => ctx.loadDomainsOverview(...a);
  const loadPeerStage = (...a) => ctx.loadPeerStage(...a);
  const loadVaultTree = (...a) => ctx.loadVaultTree(...a);
  const loadVolumeBrowser = (...a) => ctx.loadVolumeBrowser(...a);
  const populateComposerPickers = (...a) => ctx.populateComposerPickers(...a);
  const renderPeerSelfChips = (...a) => ctx.renderPeerSelfChips(...a);
  const saveWebosSettings = (...a) => ctx.saveWebosSettings(...a);
  const showToast = (...a) => ctx.showToast(...a);
  const switchActiveEngine = (...a) => ctx.switchActiveEngine(...a);
  const syncCopilotSessionForTask = (...a) => ctx.syncCopilotSessionForTask(...a);

let _enginesStageSeq = 0;

async function loadEnginesStage({ isRetry = false } = {}) {
  const modalEl = $("modal-settings");
  if (isRetry && (!modalEl || modalEl.classList.contains("hidden"))) return;
  const activeBefore = document.activeElement;
  if (isRetry && activeBefore && activeBefore.closest?.("#modal-settings") && /^(INPUT|TEXTAREA|SELECT)$/.test(activeBefore.tagName)) return;
  const seq = ++_enginesStageSeq;
  const [d, cat, stRes, peerRes, updRes] = await Promise.all([
    apiGet("/api/harness/engines"),
    apiGet("/api/harness/catalog"),
    apiGet("/api/harness/settings"),
    apiGet("/api/peer/roster?probe=0"),
    apiGet("/api/update/status").catch(() => null),
  ]);
  if (seq !== _enginesStageSeq) return;
  if (peerRes && peerRes.ok) {
    state.peerRoster = peerRes;
    renderPeerSelfChips(peerRes.self || null);
  }
  if (cat && cat.ok) {
    state.catalog = cat;
    if (cat.settings) state.settings = { ...state.settings, ...cat.settings };
  }
  if (stRes && stRes.ok) {
    if (stRes.settings) state.settings = { ...state.settings, ...stRes.settings };
    if (stRes.workspace_info) state.workspaceInfo = stRes.workspace_info;
    applySpaceNameBadge();
    applyVisualSettings();
  }
  if (!isRetry && state.engine === "opencode" && (!cat?.opencode_online || !(cat?.models || []).length)) {
    if (state._catalogRetryTimer) clearTimeout(state._catalogRetryTimer);
    state._catalogRetryTimer = setTimeout(() => {
      state._catalogRetryTimer = null;
      const mEl = $("modal-settings");
      if (!mEl || mEl.classList.contains("hidden")) return;
      const activeEl = document.activeElement;
      if (activeEl && activeEl.closest?.("#modal-settings")) return;
      loadEnginesStage({ isRetry: true });
    }, 1800);
  }
  const activeNow = document.activeElement;
  if (isRetry && activeNow && activeNow.closest?.("#modal-settings") && /^(INPUT|TEXTAREA|SELECT)$/.test(activeNow.tagName)) return;
  const box = $("engines-stage-box");
  const wsSlot = $("workspace-settings-slot");
  const sel = $("engine-select");
  if (sel) sel.innerHTML = "";
  if (box) box.innerHTML = "";
  if (wsSlot) wsSlot.innerHTML = "";

  // Workspace Root (read-only), Data Volumes Directory (hot-switchable + native folder picker), Space Name & User Codename
  const wsHost = wsSlot || box;
  if (wsHost) {
    const wsCard = document.createElement("div");
    wsCard.className = "card";
    wsCard.style.borderColor = "rgba(79, 140, 255, 0.5)";
    const curSpaceName = state.workspaceInfo?.space_name || "";
    const curSpaceId = state.workspaceInfo?.space_id || "";
    const curWsRoot = state.workspaceInfo?.workspace_root || "";
    const curCode = state.settings.user_codename || "Atlas-0000";
    const curVol = state.settings.volumes_path || "volumes";
    const effVol = state.workspaceInfo?.effective_volumes_path || curVol;
    const isContainer = state.workspaceInfo?.runtime_mode === "container";
    wsCard.innerHTML = `
      <div class="card-title"><span>🗂️ 工作空间目录、数据卷与空间标识</span><span class="badge badge-info">${escapeHtml(curSpaceId || "SPACE.md")}</span></div>
      <div class="form-grid" style="margin-top:8px">
        <label class="form-field" style="grid-column:1/-1">当前工作空间根目录（程序与域目录，由启动目录决定，只读）
          <div class="row-gap">
            <input id="pref-ws-root" type="text" class="mono" value="${escapeHtml(curWsRoot || "(当前运行工作区)")}" readonly style="flex:1;opacity:0.86" />
            <button id="btn-open-ws-root" type="button" class="btn btn-sm" title="在访达 / 文件资源管理器中打开当前工作空间根目录">📂 打开目录</button>
          </div>
        </label>
        <label class="form-field" style="grid-column:1/-1">业务数据卷目录（存放各域 &lt;Domain&gt;-data，默认 volumes，支持热切换）
          <div class="row-gap">
            <input id="pref-volumes-path" type="text" class="mono" value="${escapeHtml(curVol)}" placeholder="volumes 或任意外部目录绝对路径" style="flex:1" />
            ${isContainer ? "" : `<button id="btn-pick-volumes-dir" type="button" class="btn btn-sm" title="弹出系统文件夹选择器选择目录">📁 选择文件夹…</button>`}
            <button id="btn-open-volumes-dir" type="button" class="btn btn-sm" title="在访达 / 文件资源管理器中打开当前生效的数据卷目录">📂 打开</button>
            <button id="btn-reset-volumes-dir" type="button" class="btn btn-sm" title="重置为默认空间下 volumes 目录">↺ 默认</button>
          </div>
        </label>
        <label class="form-field">空间名称（写入 GewuSpace/SPACE.md，显示于顶部栏）
          <input id="pref-space-name" type="text" value="${escapeHtml(curSpaceName)}" placeholder="如：产品设计空间 / ws-01" />
        </label>
        <label class="form-field">用户代号（默认 常用代号-4hex，用于审批与已读标记）
          <div class="row-gap">
            <input id="pref-codename" type="text" value="${escapeHtml(curCode)}" style="flex:1" />
            <button id="btn-rand-codename" type="button" class="btn btn-sm" title="生成新的 常用代号-4hex">🎲 随机</button>
          </div>
        </label>
      </div>
      <div class="muted-sm" style="margin-top:6px">当前生效数据卷：<span class="mono">${escapeHtml(effVol)}</span></div>
      <div class="btn-group" style="margin-top:9px">
        <button id="btn-save-ws-prefs" class="btn btn-sm btn-primary">保存空间与数据卷设置</button>
      </div>
    `;
    const pool = ["Atlas", "Orion", "Nova", "Vega", "Lyra", "Cyrus", "Kestrel", "Mira", "Solis", "Helios", "Sora", "Taro"];
    wsCard.querySelector("#btn-rand-codename").onclick = () => {
      const p = pool[Math.floor(Math.random() * pool.length)];
      const hex = Math.floor(Math.random() * 0x10000).toString(16).padStart(4, "0");
      wsCard.querySelector("#pref-codename").value = `${p}-${hex}`;
    };
    wsCard.querySelector("#btn-open-ws-root").onclick = async () => {
      const r = await apiPost("/api/volumes/open-location", { target: "workspace", path: "" });
      showToast(r.ok && r.opened ? "已在系统文件管理器中打开当前工作空间根目录" : (r.message || "打开工作空间目录失败"), 3200);
    };
    wsCard.querySelector("#btn-open-volumes-dir").onclick = async () => {
      const r = await apiPost("/api/volumes/open-location", { target: "volumes", path: "" });
      showToast(r.ok && r.opened ? "已在系统文件管理器中打开当前生效的数据卷目录" : (r.message || "打开数据卷目录失败"), 3200);
    };
    wsCard.querySelector("#btn-reset-volumes-dir").onclick = () => {
      wsCard.querySelector("#pref-volumes-path").value = "volumes";
      showToast("已填入默认路径 volumes，点击「保存空间与数据卷设置」立即生效", 3200);
    };
    const pickBtn = wsCard.querySelector("#btn-pick-volumes-dir");
    if (pickBtn) {
      pickBtn.onclick = async () => {
        const origTxt = pickBtn.textContent;
        pickBtn.disabled = true;
        pickBtn.textContent = "等待选择…";
        try {
          const curIn = wsCard.querySelector("#pref-volumes-path").value.trim();
          const r = await apiPost("/api/workspace/pick-directory", { initial_path: curIn || effVol });
          if (r && r.ok && r.path) {
            wsCard.querySelector("#pref-volumes-path").value = r.path;
            showToast(`已选中目录：${r.path}（点击「保存空间与数据卷设置」立即生效）`, 4200);
          } else if (r && !r.cancelled && r.message) {
            showToast(r.message, 4000);
          }
        } finally {
          pickBtn.disabled = false;
          pickBtn.textContent = origTxt;
        }
      };
    }
    wsCard.querySelector("#btn-save-ws-prefs").onclick = async () => {
      const sn = wsCard.querySelector("#pref-space-name").value.trim();
      const cn = wsCard.querySelector("#pref-codename").value.trim();
      const vp = wsCard.querySelector("#pref-volumes-path").value.trim() || "volumes";
      const payload = { user_codename: cn, volumes_path: vp };
      if (sn) payload.space_name = sn;
      const r = await apiPost("/api/workspace/preferences", payload);
      if (r.ok) {
        if (r.settings) state.settings = { ...state.settings, ...r.settings };
        if (r.workspace_info) state.workspaceInfo = { ...state.workspaceInfo, ...r.workspace_info };
        applySpaceNameBadge();
        const notes = [r.space_note, r.volume_note].filter(Boolean).join(" · ");
        showToast(notes ? `已保存（${notes}）` : `已保存空间与用户设置（代号：${state.settings.user_codename}）`, 4000);
        await loadEnginesStage();
        await Promise.allSettled([loadDesktopState(), loadDomainsOverview(), loadVaultTree(), loadVolumeBrowser({ silent: true })]);
      } else {
        showToast(r.message || "保存工作区设置失败", 4000);
      }
    };
    wsHost.appendChild(wsCard);
  }
  if (box) {

    // LAN Peer Plaza Listener Port & Node Alias Settings
    const pSelf = peerRes?.self || null;
    if (pSelf) {
      const peerCard = document.createElement("div");
      peerCard.className = "card";
      const lanIp = pSelf.lan_ip || "127.0.0.1";
      const curPort = Number(pSelf.port || pSelf.configured_port || 18766);
      const curAlias = pSelf.alias || "";
      peerCard.innerHTML = `
        <div class="card-title">
          <span>🌐 局域网协同广场监听</span>
          <span class="badge ${pSelf.listening ? "badge-write" : "badge-sealed"} mono">${pSelf.listening ? `● ${escapeHtml(lanIp)}:${curPort}` : "○ 未监听"}</span>
        </div>
        <div class="form-grid" style="margin-top:8px">
          <label class="form-field">监听端口（1024–65535，修改后立即热切换）
            <input id="pref-peer-port" type="number" min="1024" max="65535" step="1" value="${curPort}" class="mono" />
          </label>
          <label class="form-field">局域网展示昵称
            <input id="pref-peer-alias" type="text" value="${escapeHtml(curAlias)}" placeholder="如：老王-Mac" />
          </label>
        </div>
        <div class="muted-sm" style="margin-top:6px">局域网好友连接地址：<span class="mono">${escapeHtml(lanIp)}:${curPort}</span>${pSelf.listen_error ? ` · <span style="color:var(--danger-text)">${escapeHtml(pSelf.listen_error)}</span>` : ""}</div>
        <div class="btn-group" style="margin-top:9px">
          <button id="btn-save-peer-prefs" type="button" class="btn btn-sm btn-primary">保存并应用监听端口</button>
        </div>
      `;
      peerCard.querySelector("#btn-save-peer-prefs").onclick = async () => {
        const portVal = Number(peerCard.querySelector("#pref-peer-port").value.trim());
        const aliasVal = peerCard.querySelector("#pref-peer-alias").value.trim();
        if (!Number.isInteger(portVal) || portVal < 1024 || portVal > 65535) {
          showToast("监听端口须为 1024–65535 之间的整数", 4000);
          return;
        }
        const payload = { listen_port: portVal };
        if (aliasVal) payload.alias = aliasVal;
        const r = await apiPost("/api/peer/profile", payload);
        if (r.ok) {
          showToast(`协同监听已生效：${r.self?.lan_ip || lanIp}:${r.self?.port || portVal}`, 4000);
          await loadEnginesStage();
          if (state.activeNav === "peer") loadPeerStage({ probe: false, preserveInput: true });
        } else {
          showToast(r.message || r.error_code || "切换监听端口失败", 4500);
        }
      };
      box.appendChild(peerCard);
    }
  }

  state.enginesList = d?.engines || [];
  const savedPreferredEng = String(state.settings.selected_engine || "").trim().toLowerCase();
  const availableIds = new Set(state.enginesList.map((e) => e.id));
  if (!state.engine || !availableIds.has(state.engine)) {
    state.engine = (savedPreferredEng && availableIds.has(savedPreferredEng)) ? savedPreferredEng : (d.default_engine || "local-gateway");
  } else if (state.engine === "local-gateway" && savedPreferredEng && availableIds.has(savedPreferredEng)) {
    state.engine = savedPreferredEng;
  } else if (state.engine === "local-gateway" && !savedPreferredEng && d.default_engine && d.default_engine !== "local-gateway") {
    state.engine = d.default_engine;
  }

  const statusPlain = {
    online: "在线",
    ready: "就绪",
    auth_required: "需认证",
    installed_idle: "已装待连",
    host_bridge_standby: "待连桥接",
    not_installed: "未安装",
  };
  const engLabels = (e) => {
    const st = statusPlain[e.status] || e.status;
    if (e.id === "local-gateway") return "本地网关（无外部模型时指令直通）";
    if (e.id === "external") return "External（宿主机外部 CLI 模式）";
    if (e.id === "opencode") return `OpenCode（${st}）`;
    if (e.id === "antigravity") return `Antigravity / agy（${st}）`;
    if (e.id === "codex") return `Codex CLI（${st}）`;
    if (e.id === "deepseek") return `DeepSeek Harness / dsh（${st}）`;
    if (e.id === "openclaw") return `OpenClaw（${st}）`;
    return `${e.id}（${st}）`;
  };

  (d.engines || []).forEach((e) => {
    if (sel) sel.add(new Option(engLabels(e), e.id));
    if (!box) return;
    const isCurrent = state.engine === e.id;
    const eModels = getEngineModels(e.id);
    const c = document.createElement("div");
    c.className = "card";
    if (isCurrent) c.style.borderColor = "var(--accent)";

    const stTxt = statusPlain[e.status] || e.status;
    let metaParts = [];
    if (e.id === "opencode") {
      metaParts.push(`端点=${e.host || "127.0.0.1"}:${e.port}`);
      const authDesc = e.bridge_mode === "opencode_service"
        ? "自动发现(service.json)"
        : (e.password_configured ? "已配置(0600)" : "未设置");
      metaParts.push(`口令=${authDesc}`);
    } else if (e.cli_display_path) {
      metaParts.push(`CLI=${e.cli_display_path}`);
    } else if (e.host && e.port) {
      metaParts.push(`端点=${e.host}:${e.port}`);
    }
    if (e.effective_route) metaParts.push(`通道=${e.effective_route}`);
    if (e.ws_agent_id) metaParts.push(`工作区代理=${e.ws_agent_id}`);
    if (eModels.length) metaParts.push(`${eModels.length} 个模型`);

    const headRow = document.createElement("div");
    headRow.className = "card-title";
    headRow.innerHTML = `<span>${escapeHtml(e.label)}</span><div class="row-gap" style="gap:6px"><span class="badge ${e.online ? "badge-write" : "badge-sealed"}">${escapeHtml(stTxt)}</span></div>`;
    const useBtn = document.createElement("button");
    useBtn.type = "button";
    useBtn.className = isCurrent ? "btn btn-sm btn-primary" : "btn btn-sm";
    useBtn.textContent = isCurrent ? "✓ 当前使用" : "设为当前引擎";
    useBtn.disabled = isCurrent || (!e.online && e.id !== "local-gateway" && e.id !== "external");
    useBtn.onclick = async () => {
      await switchActiveEngine(e.id);
    };
    headRow.querySelector(".row-gap").appendChild(useBtn);
    c.appendChild(headRow);

    const metaDiv = document.createElement("div");
    metaDiv.className = "card-meta mono";
    metaDiv.textContent = metaParts.join(" · ");
    c.appendChild(metaDiv);

    if (e.id === "opencode") {
      const form = document.createElement("div"); form.className = "row-gap"; form.style.marginTop = "6px";
      const defaultBridgeHost = (state.workspaceInfo && state.workspaceInfo.runtime_mode === "container") ? "host.docker.internal" : "127.0.0.1";
      const hIn = document.createElement("input"); hIn.type = "text"; hIn.value = e.host || defaultBridgeHost;
      const pIn = document.createElement("input"); pIn.type = "text"; pIn.value = String(e.port || 18771); pIn.style.width = "76px";
      const pwIn = document.createElement("input"); pwIn.type = "password"; pwIn.placeholder = "OPENCODE_SERVER_PASSWORD（留空保留现值）"; pwIn.style.flex = "1";
      const bSave = document.createElement("button"); bSave.className = "btn btn-sm btn-primary"; bSave.textContent = (e.status === "installed_idle" ? "启动并连通测试" : "保存并连通测试");
      bSave.onclick = async () => {
        bSave.disabled = true;
        try {
          const r = await apiPost("/api/harness/configure-bridge", { engine: "opencode", host: hIn.value.trim(), port: Number(pIn.value) || 18771, password: pwIn.value });
          if (r.ok && r.reachable && r.auth_ok) {
            const okMsg = r.managed_started
              ? `OpenCode 本地服务已自动启动并连通（${r.host}:${r.port}）！`
              : (r.bridge_mode === "opencode_service" ? `已自动连通本机 OpenCode 后台服务（${r.host}:${r.port}）！` : "OpenCode 连通成功！");
            showToast(okMsg, 4500);
          } else if (r.ok && r.reachable && !r.auth_ok) {
            showToast("OpenCode 端口已通但口令认证失败，请填入正确的 OPENCODE_SERVER_PASSWORD", 5000);
          } else {
            showToast(r.message || "连通失败，请核对口令与桥接", 4500);
          }
          await loadEnginesStage();
        } finally {
          bSave.disabled = false;
        }
      };
      form.append(hIn, pIn, pwIn, bSave);
      c.appendChild(form);
    } else if (["antigravity", "codex", "deepseek", "openclaw"].includes(e.id)) {
      const form = document.createElement("div"); form.className = "row-gap"; form.style.marginTop = "6px";
      const pathIn = document.createElement("input");
      pathIn.type = "text";
      pathIn.value = e.custom_cli_path || "";
      pathIn.placeholder = `可选：自定义 ${e.id} CLI 路径（留空自动探测）`;
      pathIn.style.flex = "1";
      form.appendChild(pathIn);

      let routeSel = null;
      if (e.id === "deepseek") {
        routeSel = document.createElement("select");
        routeSel.className = "pill-select";
        routeSel.title = "DeepSeek Harness Provider 通道";
        const routeLabels = {
          "auto": "自动通道 (跟随 DSH 配置)",
          "deepseek-account": "DeepSeek 账号",
          "deepseek-official": "DeepSeek API Key",
          "qwen-token-plan-individual-cn": "Qwen Token Plan (中国内地·个人)",
          "qwen-token-plan-cn": "Qwen Token Plan (中国内地·团队)",
          "qwen-token-plan-individual": "Qwen Token Plan (国际·个人)",
          "qwen-token-plan": "Qwen Token Plan (国际·团队)",
        };
        const routeList = Array.isArray(e.available_routes) && e.available_routes.length
          ? e.available_routes
          : ["auto", "deepseek-account", "deepseek-official"];
        const seenRoutes = new Set();
        routeList.forEach((rid) => {
          const r = String(rid || "").trim();
          if (!r || seenRoutes.has(r)) return;
          seenRoutes.add(r);
          routeSel.add(new Option(routeLabels[r] || `Provider: ${r}`, r));
        });
        const curRoute = String(e.route || "auto").trim();
        if (curRoute && !seenRoutes.has(curRoute)) {
          routeSel.add(new Option(routeLabels[curRoute] || `Provider: ${curRoute}`, curRoute));
        }
        routeSel.value = curRoute || "auto";
        form.appendChild(routeSel);
      }

      const bTest = document.createElement("button");
      bTest.type = "button";
      bTest.className = "btn btn-sm";
      bTest.textContent = "保存并检测";
      bTest.onclick = async () => {
        const payload = { engine: e.id, cli_path: pathIn.value.trim() };
        if (routeSel) payload.route = routeSel.value;
        const r = await apiPost("/api/harness/configure-bridge", payload);
        showToast(r.ok && r.reachable ? `${ENGINE_SHORT_NAMES[e.id]} 就绪（已发现 ${r.models_count || 0} 个模型）` : (r.message || `未检测到 ${e.id} CLI`), 4000);
        loadEnginesStage();
      };
      form.appendChild(bTest);
      c.appendChild(form);
    }
    box.appendChild(c);
  });

  if (sel) {
    sel.value = state.engine;
  }
  populateComposerPickers();
  if (!box) return;

  // Model Whitelist (scoped to active engine!)
  const curEng = state.engine;
  const allModels = getEngineModels(curEng);
  if (isLiveHarnessEngine(curEng)) {
    const visSet = new Set(getEngineWhitelist(curEng));
    const mCard = document.createElement("div"); mCard.className = "card";
    mCard.innerHTML = `<div class="card-title"><span>${escapeHtml(ENGINE_SHORT_NAMES[curEng] || curEng)} 常用模型白名单（共 ${allModels.length} 个模型）</span><span class="badge badge-info">${visSet.size ? `已选 ${visSet.size} 个` : "显示全部"}</span></div>`;
    const mCtrl = document.createElement("div"); mCtrl.className = "row-gap";
    const mSearch = document.createElement("input"); mSearch.type = "text"; mSearch.placeholder = "筛选模型名…"; mSearch.value = state.modelFilter || ""; mSearch.style.flex = "1";
    const bSaveModels = document.createElement("button"); bSaveModels.className = "btn btn-sm btn-primary"; bSaveModels.textContent = "保存模型池";
    mCtrl.append(mSearch, bSaveModels);
    mCard.appendChild(mCtrl);
    const grid = document.createElement("div"); grid.className = "settings-grid";
    const renderGrid = () => {
      grid.innerHTML = "";
      const q = (mSearch.value || "").trim().toLowerCase();
      allModels.filter((m) => !q || m.raw_id.toLowerCase().includes(q) || m.name.toLowerCase().includes(q)).forEach((m) => {
        const lb = document.createElement("label"); lb.className = "model-opt";
        const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = visSet.has(m.raw_id);
        cb.onchange = () => { if (cb.checked) visSet.add(m.raw_id); else visSet.delete(m.raw_id); };
        const info = document.createElement("div");
        info.innerHTML = `<div><strong>${escapeHtml(m.name)}</strong></div><div class="muted-sm">${escapeHtml(m.raw_id)}</div>`;
        lb.append(cb, info); grid.appendChild(lb);
      });
    };
    mSearch.oninput = () => { state.modelFilter = mSearch.value; renderGrid(); };
    bSaveModels.onclick = async () => {
      const arr = Array.from(visSet);
      const patch = {
        visible_models_by_engine: { ...(state.settings.visible_models_by_engine || {}), [curEng]: arr },
      };
      if (curEng === "opencode") patch.visible_models = arr;
      await saveWebosSettings(patch);
      loadEnginesStage();
    };
    renderGrid(); mCard.appendChild(grid); box.appendChild(mCard);
  }

  // Preferences
  const pCard = document.createElement("div"); pCard.className = "card";
  const curS = state.settings;
  pCard.innerHTML = `<div class="card-title"><span>对话与阅读偏好</span><span class="badge badge-write">0600 持久化</span></div>
    <div class="pref-row"><span>打开文档时自动挂入当前页上下文</span><input id="pref-autolink" type="checkbox" /></div>
    <div class="pref-row"><span>改为 Ctrl/Cmd + Enter 发送（默认 Enter 发送、Shift+Enter 换行）</span><input id="pref-ctrlenter" type="checkbox" /></div>
    <div class="pref-row"><span>对话流字号：<strong id="pref-scale-val">${curS.chat_font_scale || 100}%</strong></span><input id="pref-scale" type="range" min="80" max="130" step="5" value="${curS.chat_font_scale || 100}" /></div>
    <textarea id="pref-sysprompt" class="sys-prompt-box" rows="2" placeholder="可选：全局系统提示词…"></textarea>
    <div style="margin-top:8px"><button id="btn-save-pref" class="btn btn-sm btn-primary">保存交互偏好</button></div>`;
  pCard.querySelector("#pref-autolink").checked = curS.auto_link_active_file !== false;
  pCard.querySelector("#pref-ctrlenter").checked = Boolean(curS.send_on_ctrl_enter);
  pCard.querySelector("#pref-sysprompt").value = curS.system_prompt || "";
  pCard.querySelector("#pref-scale").oninput = (ev) => { pCard.querySelector("#pref-scale-val").textContent = `${ev.target.value}%`; };
  pCard.querySelector("#btn-save-pref").onclick = () => saveWebosSettings({
    auto_link_active_file: pCard.querySelector("#pref-autolink").checked,
    send_on_ctrl_enter: pCard.querySelector("#pref-ctrlenter").checked,
    chat_font_scale: Number(pCard.querySelector("#pref-scale").value) || 100,
    system_prompt: pCard.querySelector("#pref-sysprompt").value,
  });
  box.appendChild(pCard);

  // Modular Update Service Card (GitHub/Git server URL, scheduled/manual check, ask/auto upgrade, rollback & manual downgrade)
  if (updRes && updRes.ok) {
    const uCfg = updRes.config || {};
    const uSt = updRes.state || {};
    const uMods = Array.isArray(uSt.modules) ? uSt.modules : [];
    const uBkps = Array.isArray(updRes.backups) ? updRes.backups.filter((b) => b.available) : [];
    const uRevs = Array.isArray(uSt.revisions) ? uSt.revisions : [];
    const updCnt = Number(uSt.updates_available || 0);
    const updCard = document.createElement("div");
    updCard.className = "card";
    updCard.style.borderColor = updCnt > 0 ? "rgba(245, 158, 11, 0.65)" : "rgba(79, 140, 255, 0.35)";

    const modRowsHtml = uMods.map((m) => {
      const badgeCls = m.has_update ? "badge-warn" : (m.status === "up_to_date" ? "badge-write" : "badge-info");
      const statusTxt = m.status === "update_available" ? "有新版本"
        : (m.status === "new_module" ? "可新增"
        : (m.status === "content_changed" ? "有更新"
        : (m.status === "up_to_date" ? "已是最新"
        : (m.status === "local_newer" ? "本地较新" : "待检测"))));
      const remVer = m.remote_version ? `${escapeHtml(m.remote_version)} <span class="muted-sm mono">(${escapeHtml((m.remote_sha16 || "").slice(0, 7))})</span>` : `<span class="muted-sm">未检测</span>`;
      const locVer = m.local_version ? `${escapeHtml(m.local_version)} <span class="muted-sm mono">(${escapeHtml((m.local_sha16 || "").slice(0, 7))})</span>` : `<span class="muted-sm">未安装</span>`;
      return `
        <div class="pref-row" style="gap:8px;align-items:center;flex-wrap:wrap;padding:6px 0;border-bottom:1px solid var(--border)">
          <div style="flex:1.4;min-width:150px">
            <strong>${escapeHtml(m.module_id)}</strong>
            <div class="muted-sm">${escapeHtml(m.title || "")}${m.is_core ? " · 核心控制面" : ""}</div>
          </div>
          <div style="flex:1;min-width:120px" class="muted-sm">本地：${locVer}</div>
          <div style="flex:1;min-width:120px" class="muted-sm">远端：${remVer}</div>
          <span class="badge ${badgeCls}">${statusTxt}</span>
          <div class="row-gap" style="gap:4px">
            ${m.has_update ? `<button type="button" class="btn btn-sm btn-primary btn-upd-one" data-mod="${escapeHtml(m.module_id)}">⬆️ 升级</button>` : ""}
            <button type="button" class="btn btn-sm btn-down-one" data-mod="${escapeHtml(m.module_id)}" title="选择远端历史提交或标签进行手工降级">⬇️ 降级</button>
          </div>
        </div>`;
    }).join("");

    const bkpRowsHtml = uBkps.slice(0, 8).map((b) => {
      const mNames = (b.modules || []).map((x) => (typeof x === "string" ? x : x.module_id)).filter(Boolean).join(", ");
      return `
        <div class="pref-row" style="gap:8px;align-items:center;padding:5px 0;border-bottom:1px solid var(--border)">
          <div style="flex:1">
            <span class="mono" style="font-size:12px">${escapeHtml(b.backup_id)}</span>
            <span class="muted-sm"> · ${escapeHtml(b.ts || "")} · ${escapeHtml(b.action || "")} [${escapeHtml(mNames || "多模块")}]</span>
          </div>
          <button type="button" class="btn btn-sm btn-rb-one" data-bkp="${escapeHtml(b.backup_id)}">⏪ 回滚到此版本</button>
        </div>`;
    }).join("");

    updCard.innerHTML = `
      <div class="card-title">
        <span>🔄 模块版本与升级服务</span>
        <span class="badge ${updCnt > 0 ? "badge-warn" : "badge-info"}">${updCnt > 0 ? `发现 ${updCnt} 个可更新模块` : (uSt.last_checked_at ? `已同步 ${escapeHtml(uSt.remote_commit_short || "")}` : "未检测")}</span>
      </div>
      <div class="form-grid" style="margin-top:8px">
        <label class="form-field" style="grid-column:1/-1">升级服务器 URL（Git 仓库地址）
          <input id="upd-repo-url" type="text" class="mono" value="${escapeHtml(uCfg.repo_url || "https://github.com/gogobat37/GewuZone")}" placeholder="https://github.com/gogobat37/GewuZone" />
        </label>
        <label class="form-field">跟踪分支
          <input id="upd-branch" type="text" class="mono" value="${escapeHtml(uCfg.branch || "main")}" placeholder="main" />
        </label>
        <label class="form-field">版本检测方式
          <select id="upd-check-mode">
            <option value="manual" ${uCfg.check_mode !== "scheduled" ? "selected" : ""}>手工检测</option>
            <option value="scheduled" ${uCfg.check_mode === "scheduled" ? "selected" : ""}>定时监测</option>
          </select>
        </label>
        <label class="form-field">定时监测周期（分钟，5–10080）
          <input id="upd-interval" type="number" min="5" max="10080" step="5" value="${Number(uCfg.interval_minutes || 360)}" class="mono" />
        </label>
        <label class="form-field">发现新版本策略
          <select id="upd-apply-mode">
            <option value="ask" ${uCfg.apply_mode !== "auto" ? "selected" : ""}>由用户决定是否升级（推荐）</option>
            <option value="auto" ${uCfg.apply_mode === "auto" ? "selected" : ""}>自动升级（升级失败自动回滚）</option>
          </select>
        </label>
      </div>
      <div class="pref-row" style="margin-top:6px">
        <span>自动升级模式允许同步更新核心控制面（GewuSpace）</span>
        <input id="upd-auto-core" type="checkbox" ${uCfg.auto_include_core ? "checked" : ""} />
      </div>
      <div class="muted-sm" style="margin-top:4px">
        上次检测：${escapeHtml(uSt.last_checked_at || "尚未检测")}${uSt.remote_commit_subject ? ` · 远端最新：${escapeHtml(uSt.remote_commit_short || "")} ${escapeHtml(uSt.remote_commit_subject)}` : ""}${uSt.last_error ? ` · <span style="color:var(--danger,#ef4444)">${escapeHtml(uSt.last_error)}</span>` : ""}
      </div>
      <div class="btn-group" style="margin-top:9px;flex-wrap:wrap">
        <button id="btn-upd-save" type="button" class="btn btn-sm btn-primary">保存升级配置</button>
        <button id="btn-upd-check" type="button" class="btn btn-sm">🔍 立即检测新版</button>
        <button id="btn-upd-all" type="button" class="btn btn-sm" ${updCnt > 0 ? "" : "disabled"}>⬆️ 升级全部可更新模块 (${updCnt})</button>
      </div>
      <div id="upd-downgrade-panel" style="display:none;margin-top:10px;padding:10px;border:1px dashed var(--border);border-radius:8px">
        <div class="row-gap" style="justify-content:space-between;margin-bottom:6px">
          <strong id="upd-down-title">⬇️ 手工降级模块</strong>
          <button id="btn-down-cancel" type="button" class="btn btn-sm">取消</button>
        </div>
        <div class="row-gap">
          <select id="upd-down-ref" class="mono" style="flex:1"></select>
          <button id="btn-down-confirm" type="button" class="btn btn-sm btn-primary">确认降级到此版本</button>
        </div>
      </div>
      <div style="margin-top:10px">
        <div class="muted-sm" style="margin-bottom:4px"><strong>各模块版本状态（共 ${uMods.length} 项，升级失败自动回滚）</strong></div>
        <div>${modRowsHtml || `<div class="muted-sm">暂无模块记录</div>`}</div>
      </div>
      ${bkpRowsHtml ? `
      <details style="margin-top:10px">
        <summary class="muted-sm" style="cursor:pointer"><strong>⏪ 本地备份快照与一键回滚（${uBkps.length} 个可用快照）</strong></summary>
        <div style="margin-top:6px">${bkpRowsHtml}</div>
      </details>` : ""}
    `;

    updCard.querySelector("#btn-upd-save").onclick = async () => {
      const payload = {
        repo_url: updCard.querySelector("#upd-repo-url").value.trim(),
        branch: updCard.querySelector("#upd-branch").value.trim() || "main",
        check_mode: updCard.querySelector("#upd-check-mode").value,
        interval_minutes: Number(updCard.querySelector("#upd-interval").value) || 360,
        apply_mode: updCard.querySelector("#upd-apply-mode").value,
        auto_include_core: updCard.querySelector("#upd-auto-core").checked,
      };
      const r = await apiPost("/api/update/config", payload);
      if (r && r.ok) {
        showToast(`已保存升级服务配置（${payload.check_mode === "scheduled" ? `每 ${payload.interval_minutes} 分钟定时监测` : "手工检测"} · ${payload.apply_mode === "auto" ? "自动升级" : "用户确认升级"}）`, 4200);
        await loadEnginesStage();
      } else {
        showToast(r?.message || "保存升级配置失败", 4500);
      }
    };

    updCard.querySelector("#btn-upd-check").onclick = async () => {
      const btn = updCard.querySelector("#btn-upd-check");
      btn.disabled = true;
      btn.textContent = "检测中…";
      try {
        const r = await apiPost("/api/update/check", { allow_auto_apply: false });
        if (r && r.ok) {
          const cnt = Number(r.updates_available || 0);
          showToast(cnt > 0 ? `检测到 ${cnt} 个模块有新版本，请查看清单并选择升级` : "所有模块均已是最新版本", 4200);
          await loadEnginesStage();
        } else {
          showToast(r?.message || "检测更新失败", 5000);
        }
      } finally {
        btn.disabled = false;
        btn.textContent = "🔍 立即检测新版";
      }
    };

    const btnAll = updCard.querySelector("#btn-upd-all");
    if (btnAll) {
      btnAll.onclick = async () => {
        btnAll.disabled = true;
        btnAll.textContent = "升级中…";
        try {
          const r = await apiPost("/api/update/apply", { modules: "all" });
          showToast(r?.message || (r?.ok ? "全部模块升级完成" : "升级失败"), 5500);
          await loadEnginesStage();
          if (r?.ok) {
              await Promise.allSettled([loadDesktopState(), loadDomainsOverview()]);
              if (r.needs_restart) setTimeout(() => window.location.reload(), 1200);
            }
        } finally {
          btnAll.disabled = false;
        }
      };
    }

    updCard.querySelectorAll(".btn-upd-one").forEach((b) => {
      b.onclick = async () => {
        const mid = b.getAttribute("data-mod");
        b.disabled = true;
        b.textContent = "升级中…";
        try {
          const r = await apiPost("/api/update/apply", { modules: [mid] });
          showToast(r?.message || (r?.ok ? `${mid} 升级完成` : `${mid} 升级失败`), 5000);
          await loadEnginesStage();
          if (r?.ok) {
              await Promise.allSettled([loadDesktopState(), loadDomainsOverview()]);
              if (r.needs_restart) setTimeout(() => window.location.reload(), 1200);
            }
        } finally {
          b.disabled = false;
        }
      };
    });

    const downPanel = updCard.querySelector("#upd-downgrade-panel");
    const downSel = updCard.querySelector("#upd-down-ref");
    const downTitle = updCard.querySelector("#upd-down-title");
    let activeDownMod = "";
    updCard.querySelector("#btn-down-cancel").onclick = () => {
      downPanel.style.display = "none";
      activeDownMod = "";
    };
    updCard.querySelectorAll(".btn-down-one").forEach((b) => {
      b.onclick = async () => {
        activeDownMod = b.getAttribute("data-mod") || "";
        downTitle.textContent = `⬇️ 手工降级模块：${activeDownMod}`;
        downSel.innerHTML = `<option value="">加载远端历史提交中…</option>`;
        downPanel.style.display = "block";
        const revRes = await apiGet(`/api/update/revisions?module=${encodeURIComponent(activeDownMod)}&limit=20`);
        const list = (revRes && revRes.ok && Array.isArray(revRes.revisions) && revRes.revisions.length) ? revRes.revisions : uRevs;
        if (!list.length) {
          downSel.innerHTML = `<option value="">暂无可用历史版本（请先点击「立即检测新版」）</option>`;
        } else {
          downSel.innerHTML = list.map((rv) => `<option value="${escapeHtml(rv.commit)}">${escapeHtml(rv.short)} · ${escapeHtml((rv.date || "").slice(0, 10))}${rv.refs ? ` [${escapeHtml(rv.refs)}]` : ""} · ${escapeHtml((rv.subject || "").slice(0, 48))}</option>`).join("");
        }
      };
    });
    updCard.querySelector("#btn-down-confirm").onclick = async () => {
      const ref = downSel.value;
      if (!activeDownMod || !ref) {
        showToast("请先选择目标历史版本", 3000);
        return;
      }
      const btn = updCard.querySelector("#btn-down-confirm");
      btn.disabled = true;
      btn.textContent = "降级中…";
      try {
        const r = await apiPost("/api/update/downgrade", { modules: [activeDownMod], ref });
        showToast(r?.message || (r?.ok ? `${activeDownMod} 已降级` : "降级失败"), 5500);
        downPanel.style.display = "none";
        await loadEnginesStage();
        if (r?.ok) {
              await Promise.allSettled([loadDesktopState(), loadDomainsOverview()]);
              if (r.needs_restart) setTimeout(() => window.location.reload(), 1200);
            }
      } finally {
        btn.disabled = false;
        btn.textContent = "确认降级到此版本";
      }
    };

    updCard.querySelectorAll(".btn-rb-one").forEach((b) => {
      b.onclick = async () => {
        const bid = b.getAttribute("data-bkp");
        b.disabled = true;
        b.textContent = "回滚中…";
        try {
          const r = await apiPost("/api/update/rollback", { backup_id: bid });
          showToast(r?.message || (r?.ok ? `已回滚至 ${bid}` : "回滚失败"), 5500);
          await loadEnginesStage();
          if (r?.ok) {
              await Promise.allSettled([loadDesktopState(), loadDomainsOverview()]);
              if (r.needs_restart) setTimeout(() => window.location.reload(), 1200);
            }
        } finally {
          b.disabled = false;
        }
      };
    });

    box.appendChild(updCard);
  }
}


  const _api = { loadEnginesStage };
  Object.assign(ctx, _api);
  ctx["_ready_settings_engines"] = true;
  return _api;
}
