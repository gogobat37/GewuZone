// GewuWeb ES Module: peer-plaza.js (lazy · zero-build native ESM)
export function mount(ctx) {
  const { $, state } = ctx;
  const apiGet = (...a) => ctx.apiGet(...a);
  const apiPost = (...a) => ctx.apiPost(...a);
  const escapeHtml = (...a) => ctx.escapeHtml(...a);
  const fmtBytes = (...a) => ctx.fmtBytes(...a);
  const loadDomainsOverview = (...a) => ctx.loadDomainsOverview(...a);
  const loadVaultTree = (...a) => ctx.loadVaultTree(...a);
  const renderChrome = (...a) => ctx.renderChrome(...a);
  const renderCopilotContext = (...a) => ctx.renderCopilotContext(...a);
  const showToast = (...a) => ctx.showToast(...a);
  const switchNav = (...a) => ctx.switchNav(...a);
  const syncCopilotSessionForTask = (...a) => ctx.syncCopilotSessionForTask(...a);
  const toggleCopilot = (...a) => ctx.toggleCopilot(...a);
  const uiConfirm = (...a) => ctx.uiConfirm(...a);

function _flattenVolumeFiles(nodes, acc = []) {
  for (const n of (nodes || [])) {
    if (n.type === "file") {
      acc.push(n);
    } else if (n.type === "dir" && n.children && n.children.length) {
      _flattenVolumeFiles(n.children, acc);
    }
  }
  return acc;
}

function handoffBundleToCopilot(inboxRel, bundleKind, title) {
  if (!inboxRel) return;
  const nm = inboxRel.split("/").pop() || inboxRel;
  if (!Array.isArray(state.pinnedMentions)) state.pinnedMentions = [];
  if (!state.pinnedMentions.some((x) => x.rel_path === inboxRel)) {
    state.pinnedMentions.push({ rel_path: inboxRel, short_path: inboxRel, name: nm });
  }
  renderCopilotContext();
  toggleCopilot(true);
  const kindTxt = bundleKind === "workpod" ? "工作舱压缩包" : (bundleKind === "volume" ? "数据卷压缩包" : "文件压缩包");
  const inp = $("chat-input");
  if (inp) {
    inp.value = `收到好友发来的${kindTxt}「${title || nm}」（已只读保存在 @${inboxRel} ），请先查看压缩包内有哪些内容，再询问我如何处理（解包、归档或分析）：`;
    inp.focus();
  }
  showToast(`已将 ${nm} 交给右侧副驾`, 2400);
}

// ================= LAN Collaborative Plaza 2.0 =================

function updatePeerDockBadge(d) {
  const cnt = Number(d?.pending_total ?? ((d?.friend_requests || []).length + (d?.inbox || []).length));
  const dk = $("badge-peer-dock");
  if (dk) {
    dk.textContent = String(cnt);
    dk.classList.toggle("hidden", cnt === 0);
  }
}

function renderPeerSelfChips(selfInfo) {
  const addrBtn = $("btn-peer-self-addr");
  const aliasBtn = $("btn-peer-self-alias");
  if (!selfInfo) {
    addrBtn?.classList.add("hidden");
    aliasBtn?.classList.add("hidden");
    return;
  }
  const lanAddr = `${selfInfo.lan_ip || "127.0.0.1"}:${selfInfo.port || 18766}`;
  if (addrBtn) {
    addrBtn.classList.remove("hidden");
    addrBtn.classList.toggle("badge-write", !!selfInfo.listening);
    addrBtn.classList.toggle("badge-sealed", !selfInfo.listening);
    addrBtn.textContent = `${selfInfo.listening ? "● 局域网" : "○ 未监听"} ${lanAddr}`;
    addrBtn.dataset.copyVal = lanAddr;
  }
  if (aliasBtn) {
    aliasBtn.classList.remove("hidden");
    aliasBtn.textContent = `👤 ${selfInfo.alias || selfInfo.node_id}`;
  }
}

async function openTicketCopilotSession(sessionId) {
  if (!sessionId) return;
  if (!state.copilotOpen) {
    state.copilotOpen = true;
    renderChrome();
  }
  await syncCopilotSessionForTask("GewuTicket", "WS-0001", { selectSid: sessionId, forceReloadHistory: true });
  showToast("已在右侧副驾切换到该工单执行会话");
}

let _peerStageSeq = 0;

async function loadPeerStage({ probe = true, preserveInput = false } = {}) {
  const seq = ++_peerStageSeq;
  const d = await apiGet(`/api/peer/roster?probe=${probe ? "1" : "0"}`);
  if (seq !== _peerStageSeq) return;
  state.peerRoster = d;
  updatePeerDockBadge(d);
  renderPeerSelfChips(d?.self || null);

  const peers = d?.peers || [];
  if (state.selectedPeerId && !peers.some((p) => p.node_id === state.selectedPeerId)) {
    state.selectedPeerId = "";
    state.peerConv = null;
  }
  if (!state.selectedPeerId && peers.length > 0) {
    state.selectedPeerId = peers[0].node_id;
  }
  if (state.selectedPeerId) {
    const selPid = state.selectedPeerId;
    const conv = await apiGet(`/api/peer/conversation?peer=${encodeURIComponent(selPid)}`);
    if (seq !== _peerStageSeq || state.selectedPeerId !== selPid) return;
    state.peerConv = conv?.ok ? conv : null;
  } else {
    state.peerConv = null;
  }

  if (state.activeNav === "peer") {
    renderPeerWorkspace({ preserveInput });
  }
}

async function selectPeerFriend(nodeId) {
  const seq = ++_peerStageSeq;
  state.selectedPeerId = nodeId;
  state.peerActionMode = "";
  state.peerOpenReplyTicketId = "";
  const conv = await apiGet(`/api/peer/conversation?peer=${encodeURIComponent(nodeId)}`);
  if (seq !== _peerStageSeq || state.selectedPeerId !== nodeId) return;
  state.peerConv = conv?.ok ? conv : null;
  renderPeerWorkspace();
}

function renderPeerWorkspace({ preserveInput = false } = {}) {
  const box = $("peer-stage-box");
  if (!box) return;
  const draftChat = preserveInput ? ($("peer-chat-input")?.value || "") : "";
  const d = state.peerRoster;
  box.innerHTML = "";

  if (!d || !d.self) {
    box.innerHTML = `<div class="stage-scroll"><div class="stage-inner"><div class="card">
      <div class="card-title"><span>🌐 局域网协同广场</span><span class="badge">${escapeHtml(d?.status || "standby")}</span></div>
      <div class="card-meta">${escapeHtml(d?.message || "正在初始化局域网协同服务…")}</div>
    </div></div></div>`;
    return;
  }

  const layout = document.createElement("div");
  layout.className = "peer-workspace-layout";

  // ===== Left Sidebar: IP Add Friend + Friend Requests + Friend List =====
  const side = document.createElement("aside");
  side.className = "peer-sidebar";

  const addBox = document.createElement("div");
  addBox.className = "peer-add-box";
  addBox.innerHTML = `<div class="peer-sec-lbl"><span>用局域网 IP 加好友</span></div>`;
  const addRow = document.createElement("div");
  addRow.className = "peer-add-row";
  const ipIn = document.createElement("input");
  ipIn.type = "text";
  ipIn.placeholder = "如 192.168.1.25";
  ipIn.autocomplete = "off";
  const bAdd = document.createElement("button");
  bAdd.type = "button";
  bAdd.className = "btn btn-sm btn-primary";
  bAdd.textContent = "申请";
  const doAddFriend = async () => {
    const raw = ipIn.value.trim();
    if (!raw) { showToast("请输入对方局域网 IP 地址"); return; }
    bAdd.disabled = true;
    const r = await apiPost("/api/peer/friend-request", { endpoint: raw });
    bAdd.disabled = false;
    if (r.ok) {
      ipIn.value = "";
      if (r.status === "paired") {
        showToast(`已与 ${r.peer?.alias || raw} 成为好友！`);
        state.selectedPeerId = r.peer?.node_id || state.selectedPeerId;
      } else {
        showToast(`好友申请已发往 ${r.target_alias || raw}，等待对方同意`);
      }
      await loadPeerStage({ probe: false });
    } else {
      showToast(r.message || r.error_code || "连接失败", 4500);
    }
  };
  bAdd.onclick = doAddFriend;
  ipIn.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); doAddFriend(); } };
  addRow.append(ipIn, bAdd);
  addBox.appendChild(addRow);
  side.appendChild(addBox);

  // Incoming Friend Requests
  const reqs = d.friend_requests || [];
  if (reqs.length) {
    const rLbl = document.createElement("div");
    rLbl.className = "peer-sec-lbl";
    rLbl.innerHTML = `<span>好友申请</span><span class="count-pill-sm">${reqs.length}</span>`;
    side.appendChild(rLbl);
    reqs.forEach((rq) => {
      const rc = document.createElement("div");
      rc.className = "peer-req-card";
      rc.innerHTML = `
        <div class="peer-req-title">🙋 ${escapeHtml(rq.alias || rq.node_id)}</div>
        <div class="peer-req-sub">${escapeHtml(String(rq.endpoint || "").replace(/^https?:\/\//, ""))}</div>
        ${rq.greeting ? `<div class="muted-sm">${escapeHtml(rq.greeting)}</div>` : ""}
      `;
      const g = document.createElement("div");
      g.className = "btn-group";
      const ba = document.createElement("button");
      ba.className = "btn btn-xs btn-primary";
      ba.textContent = "同意";
      ba.onclick = async () => {
        ba.disabled = true; br.disabled = true;
        try {
          const res = await apiPost("/api/peer/friend-respond", { node_id: rq.node_id, action: "accept" });
          showToast(res.ok ? `已添加好友 ${rq.alias || rq.node_id}` : (res.message || res.error_code));
          if (res.ok) state.selectedPeerId = rq.node_id;
          await loadPeerStage({ probe: true });
        } finally { if (ba.isConnected) ba.disabled = false; if (br.isConnected) br.disabled = false; }
      };
      const br = document.createElement("button");
      br.className = "btn btn-xs";
      br.textContent = "拒绝";
      br.onclick = async () => {
        ba.disabled = true; br.disabled = true;
        try {
          await apiPost("/api/peer/friend-respond", { node_id: rq.node_id, action: "reject" });
          await loadPeerStage({ probe: false });
        } finally { if (ba.isConnected) ba.disabled = false; if (br.isConnected) br.disabled = false; }
      };
      g.append(ba, br);
      rc.appendChild(g);
      side.appendChild(rc);
    });
  }

  // Outgoing Pending Requests
  const outReqs = d.outgoing_requests || [];
  if (outReqs.length) {
    const oLbl = document.createElement("div");
    oLbl.className = "peer-sec-lbl";
    oLbl.innerHTML = `<span>等待对方同意 (${outReqs.length})</span>`;
    side.appendChild(oLbl);
    outReqs.forEach((oq) => {
      const oc = document.createElement("div");
      oc.className = "peer-req-sub";
      oc.style.padding = "4px 6px";
      oc.textContent = `⏳ ${oq.alias || oq.node_id} (${String(oq.endpoint || "").replace(/^https?:\/\//, "")})`;
      side.appendChild(oc);
    });
  }

  // Friends Roster
  const peers = d.peers || [];
  const fLbl = document.createElement("div");
  fLbl.className = "peer-sec-lbl";
  fLbl.innerHTML = `<span>局域网好友</span><span>${peers.length}</span>`;
  side.appendChild(fLbl);

  const flist = document.createElement("div");
  flist.className = "peer-friend-list";
  if (!peers.length) {
    flist.innerHTML = `<div class="muted-sm" style="padding:10px 6px;line-height:1.5">暂无好友。在上方输入局域网同事的 IP（默认端口 18766）即可发起申请。</div>`;
  } else {
    peers.forEach((p) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "peer-friend-item" + (p.node_id === state.selectedPeerId ? " active" : "");
      const epShort = String(p.endpoint || "").replace(/^https?:\/\//, "");
      const pendingN = Number(p.pending_inbox_count || 0) + Number(p.open_tickets_count || 0);
      btn.innerHTML = `
        <span class="peer-dot ${p.online ? "online" : ""}" title="${p.online ? "在线" : "离线"}"></span>
        <span class="peer-friend-meta">
          <span class="peer-friend-name">${escapeHtml(p.alias || p.node_id)}</span>
          <span class="peer-friend-ep">${escapeHtml(epShort)}</span>
        </span>
        <span class="peer-friend-badges">
          ${p.auto_wake_agent ? `<span class="badge badge-info" title="允许该好友工单自动唤醒副驾">🤖</span>` : ""}
          ${pendingN > 0 ? `<span class="count-pill-sm">${pendingN}</span>` : ""}
        </span>
      `;
      btn.onclick = () => selectPeerFriend(p.node_id);
      flist.appendChild(btn);
    });
  }
  side.appendChild(flist);
  layout.appendChild(side);

  // ===== Right Pane: Unified Friend Conversation + Tickets + Capsules =====
  const pane = document.createElement("div");
  pane.className = "peer-chat-pane";
  renderPeerChatPaneInto(pane, draftChat);
  layout.appendChild(pane);

  box.appendChild(layout);
}

function renderPeerChatPaneInto(pane, draftChat = "") {
  pane.innerHTML = "";
  const d = state.peerRoster;
  const peer = (d?.peers || []).find((p) => p.node_id === state.selectedPeerId);
  if (!peer) {
    const lanAddr = `${d?.self?.lan_ip || "127.0.0.1"}:${d?.self?.port || 18766}`;
    pane.innerHTML = `<div class="peer-timeline"><div class="peer-empty-state">
      <div style="font-size:28px;margin-bottom:8px">🌐</div>
      <div style="font-size:16px;font-weight:650;margin-bottom:6px">局域网协同广场</div>
      <div class="muted-sm" style="line-height:1.65">
        本机地址：<code class="mono">${escapeHtml(lanAddr)}</code><br/>
        在左侧输入同事的局域网 IP 加为好友后，即可在此互发消息、派发工单、共享交付物与业务域，并一键唤醒右侧副驾替你回复或干活。
      </div>
    </div></div>`;
    return;
  }

  const conv = state.peerConv;
  const peerLive = conv?.peer || peer;
  const epShort = String(peerLive.endpoint || "").replace(/^https?:\/\//, "");
  const autoWake = !!peerLive.auto_wake_agent;

  // 1. Conversation Header
  const head = document.createElement("div");
  head.className = "peer-chat-head";
  const leftMeta = document.createElement("div");
  leftMeta.className = "row-gap";
  leftMeta.style.alignItems = "center";
  leftMeta.innerHTML = `
    <span class="peer-dot ${peerLive.online ? "online" : ""}"></span>
    <strong style="font-size:15px">${escapeHtml(peerLive.alias || peerLive.node_id)}</strong>
    <span class="muted-sm mono">${escapeHtml(epShort)}</span>
    <span class="badge ${peerLive.online ? "badge-write" : ""}">${peerLive.online ? "在线" : "离线"}</span>
  `;

  const rightActs = document.createElement("div");
  rightActs.className = "row-gap";
  rightActs.style.alignItems = "center";

  const bInbox = document.createElement("button");
  bInbox.className = "btn btn-xs";
  bInbox.textContent = "📥 只读收件箱";
  bInbox.title = "查看 分享给我/_inbox 中保存的聊天记录与压缩包附件";
  bInbox.onclick = async () => {
    state.volSelectedPath = "分享给我/_inbox";
    state.volSelectedType = "dir";
    switchNav("deliverables");
  };
  const bRem = document.createElement("button");
  bRem.className = "btn btn-xs btn-danger";
  bRem.textContent = "移除";
  bRem.onclick = async () => {
    const ok = await uiConfirm({
      title: "移除局域网好友",
      description: `确定移除好友「${peerLive.alias}」？移除后将不再接收对方消息与分享。`,
      confirmText: "确认移除",
      danger: true,
    });
    if (!ok) return;
    await apiPost("/api/peer/revoke", { node_id: peerLive.node_id });
    state.selectedPeerId = "";
    state.peerConv = null;
    await loadPeerStage({ probe: false });
  };
  rightActs.append(bInbox, bRem);
  head.append(leftMeta, rightActs);
  pane.appendChild(head);

  // 2. Unified Timeline
  const tl = document.createElement("div");
  tl.className = "peer-timeline";
  const msgs = conv?.messages || [];
  const ticketsMap = conv?.tickets || {};
  const inboxMap = conv?.inbox_map || {};

  if (!msgs.length) {
    tl.innerHTML = `<div class="muted-sm" style="margin:auto;text-align:center">已和 <strong>${escapeHtml(peerLive.alias)}</strong> 建立局域网直连。发一句消息，或点击下方「派工单 / 发交付物 / 发业务域」开始协作。</div>`;
  } else {
    msgs.forEach((ev) => {
      const dir = ev.direction === "out" ? "out" : "in";
      const isAgent = ev.author_kind === "agent";
      const roleHtml = isAgent
        ? `<span class="peer-role-pill agent">🤖 Agent</span>`
        : `<span class="peer-role-pill human">👤 人类</span>`;
      const tsShort = ev.ts ? (typeof ctx.fmtBeijingTime === "function" ? ctx.fmtBeijingTime(ev.ts, { short: true }) : String(ev.ts).replace("T", " ").slice(5, 16)) : "";

      const row = document.createElement("div");
      row.className = `peer-msg-row ${dir}`;
      row.innerHTML = `<div class="peer-msg-head">${roleHtml}<span>${escapeHtml(ev.author_name || "")}</span><span>${escapeHtml(tsShort)}</span></div>`;

      if (ev.kind === "chat") {
        const bub = document.createElement("div");
        bub.className = "peer-bubble" + (isAgent ? " is-agent" : "");
        bub.textContent = ev.text || "";
        row.appendChild(bub);
      } else if (ev.kind === "ticket_reply") {
        const bub = document.createElement("div");
        bub.className = "peer-bubble ticket-reply";
        const m = ev.meta || {};
        bub.innerHTML = `<div class="muted-sm" style="margin-bottom:4px">↩ 工单回复 · <strong>${escapeHtml(m.title || m.remote_ticket_id || "")}</strong>${m.new_status ? ` · <span class="badge">${escapeHtml(m.new_status)}</span>` : ""}</div><div>${escapeHtml(ev.text || "")}</div>`;
        row.appendChild(bub);
      } else if (ev.kind === "ticket") {
        const m = ev.meta || {};
        const rtkId = m.remote_ticket_id || "";
        const tk = ticketsMap[rtkId] || {};
        const stVal = tk.status || "open";
        const agSt = tk.agent_status || "idle";
        const agSid = tk.agent_session_id || "";
        const card = document.createElement("div");
        card.className = "peer-card-event ticket";
        card.innerHTML = `
          <div class="peer-card-top">
            <span><strong>📋 [${escapeHtml(m.ticket_type || tk.ticket_type || "PROC")}] ${escapeHtml(m.title || tk.title || rtkId)}</strong></span>
            <span class="row-gap" style="gap:5px">
              ${m.local_ticket_id ? `<span class="badge mono">${escapeHtml(m.local_ticket_id)}</span>` : ""}
              <span class="badge ${stVal === "done" ? "badge-write" : "badge-info"}">${escapeHtml(stVal)}</span>
              ${agSt === "running" ? `<span class="badge badge-sealed">⚡ 副驾处理中…</span>` : (agSt === "done" ? `<span class="badge badge-write">🤖 副驾已回传</span>` : "")}
            </span>
          </div>
          <div class="peer-card-body">${escapeHtml(ev.text || tk.body || "")}</div>
        `;
        const acts = document.createElement("div");
        acts.className = "btn-group";
        acts.style.flexWrap = "wrap";

        if (dir === "in") {
          const bRepAg = document.createElement("button");
          bRepAg.className = "btn btn-xs btn-primary";
          bRepAg.textContent = "🤖 让副驾回复";
          bRepAg.disabled = agSt === "running";
          bRepAg.onclick = async () => {
            const r = await apiPost("/api/peer/ticket/wake-agent", { remote_ticket_id: rtkId, action_mode: "reply" });
            showToast(r.ok ? `已唤醒副驾（${r.engine}）只读查证并回复工单` : (r.message || r.error_code));
            await loadPeerStage({ probe: false, preserveInput: true });
            if (r.ok && r.session_id) openTicketCopilotSession(r.session_id);
          };
          const bWorkAg = document.createElement("button");
          bWorkAg.className = "btn btn-xs";
          bWorkAg.textContent = "⚡ 按指令干活";
          bWorkAg.disabled = agSt === "running";
          bWorkAg.onclick = async () => {
            const r = await apiPost("/api/peer/ticket/wake-agent", { remote_ticket_id: rtkId, action_mode: "work" });
            showToast(r.ok ? `已唤醒副驾（${r.engine}）按指令干活` : (r.message || r.error_code));
            await loadPeerStage({ probe: false, preserveInput: true });
            if (r.ok && r.session_id) openTicketCopilotSession(r.session_id);
          };
          acts.append(bRepAg, bWorkAg);
        }

        const bHumanRep = document.createElement("button");
        bHumanRep.className = "btn btn-xs";
        bHumanRep.textContent = dir === "in" ? "💬 我来回复" : "💬 追加回复";
        bHumanRep.onclick = () => {
          state.peerOpenReplyTicketId = state.peerOpenReplyTicketId === rtkId ? "" : rtkId;
          renderPeerChatPaneInto(pane, $("peer-chat-input")?.value || "");
        };
        acts.appendChild(bHumanRep);

        if (agSid) {
          const bView = document.createElement("button");
          bView.className = "btn btn-xs";
          bView.textContent = "✨ 在右侧副驾查看";
          bView.onclick = () => openTicketCopilotSession(agSid);
          acts.appendChild(bView);
        }
        card.appendChild(acts);

        if (state.peerOpenReplyTicketId === rtkId) {
          const ir = document.createElement("div");
          ir.className = "peer-inline-reply";
          const ta = document.createElement("textarea");
          ta.placeholder = "输入人工回复内容（将标为 👤 人类 同步回对方工单）…";
          const fRow = document.createElement("div");
          fRow.className = "row-gap";
          fRow.style.justifyContent = "space-between";
          const chkLbl = document.createElement("label");
          chkLbl.className = "muted-sm";
          chkLbl.style.cssText = "display:inline-flex;align-items:center;gap:5px;cursor:pointer";
          const doneChk = document.createElement("input");
          doneChk.type = "checkbox";
          chkLbl.append(doneChk, document.createTextNode("同时标记工单为 done"));
          const bSendRep = document.createElement("button");
          bSendRep.className = "btn btn-xs btn-primary";
          bSendRep.textContent = "发送回复";
          bSendRep.onclick = async () => {
            const txt = ta.value.trim();
            if (!txt) { showToast("请输入回复内容"); return; }
            const r = await apiPost("/api/peer/ticket/reply", {
              remote_ticket_id: rtkId,
              text: txt,
              new_status: doneChk.checked ? "done" : "in_progress",
            });
            showToast(r.ok ? (r.synced ? "回复已同步给对方" : "已记入本机工单（对方暂不在线）") : (r.message || r.error_code));
            state.peerOpenReplyTicketId = "";
            await loadPeerStage({ probe: false, preserveInput: true });
          };
          fRow.append(chkLbl, bSendRep);
          ir.append(ta, fRow);
          card.appendChild(ir);
        }
        row.appendChild(card);
      } else if (ev.kind === "zip_bundle") {
        const m = ev.meta || {};
        const bk = m.bundle_kind || "files";
        const ico = bk === "workpod" ? "🏛️ 工作舱包" : (bk === "volume" ? "📦 数据卷包" : "📎 文件包");
        const card = document.createElement("div");
        card.className = "peer-card-event deliverable";
        const subInfo = [m.zip_name, m.file_count ? `${m.file_count} 项` : "", m.total_raw_bytes ? fmtBytes(m.total_raw_bytes) : ""].filter(Boolean).join(" · ");
        card.innerHTML = `
          <div class="peer-card-top">
            <span><strong>${ico} · ${escapeHtml(m.title || m.zip_name || "压缩包")}</strong></span>
            ${subInfo ? `<span class="badge">${escapeHtml(subInfo)}</span>` : ""}
          </div>
          <div class="muted-sm">${escapeHtml(ev.text || "")}</div>
          ${m.inbox_rel ? `<div class="muted-sm mono" style="margin-top:4px">📥 只读归档：${escapeHtml(m.inbox_rel)}</div>` : ""}
        `;
        if (dir === "in" && m.inbox_rel) {
          const acts = document.createElement("div");
          acts.className = "btn-group";
          acts.style.marginTop = "8px";
          const bCop = document.createElement("button");
          bCop.className = "btn btn-xs btn-primary";
          bCop.textContent = "✨ 交给副驾处理";
          bCop.onclick = () => handoffBundleToCopilot(m.inbox_rel, bk, m.title || m.zip_name);
          const bView = document.createElement("button");
          bView.className = "btn btn-xs";
          bView.textContent = "👁️ 只读查看";
          bView.onclick = () => {
            state.volSelectedPath = m.inbox_rel;
            state.volSelectedType = "file";
            state.volSelectedFileMeta = { rel_path: m.inbox_rel, name: m.zip_name || m.inbox_rel.split("/").pop(), ext: ".zip", readonly_mount: true };
            switchNav("deliverables");
          };
          acts.append(bCop, bView);
          if (bk === "workpod") {
            const bInst = document.createElement("button");
            bInst.className = "btn btn-xs";
            bInst.textContent = "🏛️ 一键安装工作舱";
            bInst.onclick = async () => {
              bInst.disabled = true;
              const r = await apiPost("/api/domains/import", { inbox_rel: m.inbox_rel });
              bInst.disabled = false;
              if (r.ok) {
                showToast(`已从收件箱安装工作舱「${r.title || r.domain_id}」！`, 4000);
                loadDomainsOverview();
              } else {
                showToast(r.message || r.error_code || "安装失败", 4500);
              }
            };
            acts.appendChild(bInst);
          }
          card.appendChild(acts);
        }
        row.appendChild(card);
      } else if (ev.kind === "deliverable" || ev.kind === "domain") {
        const m = ev.meta || {};
        const txId = m.tx_id || "";
        const inb = inboxMap[txId];
        const card = document.createElement("div");
        card.className = `peer-card-event ${ev.kind}`;
        const ico = ev.kind === "deliverable" ? "📦 交付物" : "🏛️ 业务域";
        const subInfo = [m.domain_id, m.topic, m.file_count ? `${m.file_count} 文件` : "", m.total_raw_bytes ? fmtBytes(m.total_raw_bytes) : ""].filter(Boolean).join(" · ");
        card.innerHTML = `
          <div class="peer-card-top">
            <span><strong>${ico} · ${escapeHtml(m.title || txId)}</strong></span>
            ${subInfo ? `<span class="badge">${escapeHtml(subInfo)}</span>` : ""}
          </div>
          <div class="muted-sm">${escapeHtml(ev.text || "")}</div>
        `;
        if (dir === "in") {
          const acts = document.createElement("div");
          acts.className = "btn-group";
          if (!inb) {
            acts.innerHTML = `<span class="badge badge-write">✅ 已接收落盘或已处理</span>`;
          } else if (ev.kind === "deliverable") {
            if (inb.status !== "mounted_readonly") {
              const bm = document.createElement("button");
              bm.className = "btn btn-xs btn-primary";
              bm.textContent = "📚 只读挂载参考";
              bm.onclick = async () => {
                bm.disabled = true;
                try {
                  const r = await apiPost("/api/peer/accept", { tx_id: txId, mode: "mount" });
                  showToast(r.ok ? `已只读挂载至 ${r.mount_rel}` : (r.message || r.error_code));
                  await loadPeerStage({ probe: false, preserveInput: true });
                  loadVaultTree();
                } finally { if (bm.isConnected) bm.disabled = false; }
              };
              acts.appendChild(bm);
            } else {
              acts.innerHTML += `<span class="badge badge-write">已只读挂载</span>`;
            }
            const bc = document.createElement("button");
            bc.className = "btn btn-xs";
            bc.textContent = "🧬 克隆为我的新任务";
            bc.onclick = async () => {
              bc.disabled = true; br.disabled = true;
              try {
                const r = await apiPost("/api/peer/accept", { tx_id: txId, mode: "clone" });
                showToast(r.ok ? `已克隆为独立任务：${r.domain_id}/${r.scope}` : (r.message || r.error_code), 4500);
                await loadPeerStage({ probe: false, preserveInput: true });
                loadVaultTree();
                loadDomainsOverview();
              } finally { if (bc.isConnected) bc.disabled = false; if (br.isConnected) br.disabled = false; }
            };
            const br = document.createElement("button");
            br.className = "btn btn-xs btn-danger";
            br.textContent = "拒绝";
            br.onclick = async () => {
              bc.disabled = true; br.disabled = true;
              try {
                await apiPost("/api/peer/reject", { tx_id: txId });
                showToast("已拒绝并销毁暂存包裹");
                await loadPeerStage({ probe: false, preserveInput: true });
              } finally { if (bc.isConnected) bc.disabled = false; if (br.isConnected) br.disabled = false; }
            };
            acts.append(bc, br);
          } else {
            const ba = document.createElement("button");
            ba.className = "btn btn-xs btn-primary";
            ba.textContent = "🏛️ 体检并安装上线";
            ba.onclick = async () => {
              ba.disabled = true; br.disabled = true;
              try {
                const r = await apiPost("/api/peer/accept", { tx_id: txId, domains: ["*"] });
                showToast(r.ok ? `已安装业务域「${m.title || m.domain_id}」` : (r.message || r.error_code), 4500);
                await loadPeerStage({ probe: false, preserveInput: true });
                loadDomainsOverview();
              } finally { if (ba.isConnected) ba.disabled = false; if (br.isConnected) br.disabled = false; }
            };
            const br = document.createElement("button");
            br.className = "btn btn-xs btn-danger";
            br.textContent = "拒绝";
            br.onclick = async () => {
              ba.disabled = true; br.disabled = true;
              try {
                await apiPost("/api/peer/reject", { tx_id: txId });
                showToast("已拒绝该业务域包");
                await loadPeerStage({ probe: false, preserveInput: true });
              } finally { if (ba.isConnected) ba.disabled = false; if (br.isConnected) br.disabled = false; }
            };
            acts.append(ba, br);
          }
          card.appendChild(acts);
        }
        row.appendChild(card);
      }
      tl.appendChild(row);
    });
  }
  pane.appendChild(tl);
  requestAnimationFrame(() => { tl.scrollTop = tl.scrollHeight; });

  // 3. Collapsible Inline Action Panel (Files / Volume / WorkPod / Copilot Agent Join)
  if (state.peerActionMode) {
    const panel = document.createElement("div");
    panel.className = "peer-action-panel";

    if (state.peerActionMode === "files") {
      const topR = document.createElement("div");
      topR.className = "row-gap";
      topR.style.justifyContent = "space-between";
      topR.innerHTML = `<strong style="font-size:13px">📎 选择单个或多个文件（自动打包 .zip 发送给 ${escapeHtml(peerLive.alias)}）</strong>`;
      const bX = document.createElement("button"); bX.className = "btn btn-xs"; bX.textContent = "收起";
      bX.onclick = () => { state.peerActionMode = ""; renderPeerChatPaneInto(pane, $("peer-chat-input")?.value || ""); };
      topR.appendChild(bX);

      const listBox = document.createElement("div");
      listBox.style.cssText = "max-height:170px;overflow-y:auto;border:1px solid var(--border);border-radius:8px;padding:6px 8px;display:flex;flex-direction:column;gap:4px;background:var(--panel)";
      listBox.innerHTML = `<div class="muted-sm">正在加载数据卷文件列表…</div>`;

      const footR = document.createElement("div");
      footR.className = "row-gap";
      footR.style.justifyContent = "space-between";
      const cntSpan = document.createElement("span");
      cntSpan.className = "muted-sm";
      cntSpan.textContent = "已选 0 个文件";
      const bGo = document.createElement("button");
      bGo.className = "btn btn-sm btn-primary";
      bGo.textContent = "🗜️ 打包并发送";
      const chosenSet = new Set();
      bGo.onclick = async () => {
        if (!chosenSet.size) { showToast("请先勾选至少一个文件"); return; }
        bGo.disabled = true;
        bGo.textContent = "打包发送中…";
        const r = await apiPost("/api/peer/send-bundle", { target: peerLive.node_id, bundle_kind: "files", rel_paths: Array.from(chosenSet) });
        bGo.disabled = false;
        bGo.textContent = "🗜️ 打包并发送";
        if (r.ok) {
          showToast(`已打包发送 ${r.zip_name || ""}（共 ${r.item_count} 项）`);
          state.peerActionMode = "";
          await loadPeerStage({ probe: false, preserveInput: true });
        } else {
          showToast(r.message || r.error_code || "发送失败", 4500);
        }
      };
      footR.append(cntSpan, bGo);
      panel.append(topR, listBox, footR);

      apiGet("/api/volumes/browse?show_system=0&depth=0").then((res) => {
        if (!listBox.isConnected) return;
        const allF = _flattenVolumeFiles(res?.roots || []).filter((f) => !String(f.rel_path || "").startsWith("分享给我/"));
        listBox.innerHTML = "";
        if (!allF.length) {
          listBox.innerHTML = `<div class="muted-sm">数据卷中暂无可发送文件</div>`;
          return;
        }
        allF.slice(0, 200).forEach((f) => {
          const lbl = document.createElement("label");
          lbl.style.cssText = "display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer;padding:2px 4px;border-radius:6px";
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.onchange = () => {
            if (cb.checked) chosenSet.add(f.rel_path); else chosenSet.delete(f.rel_path);
            cntSpan.textContent = `已选 ${chosenSet.size} 个文件`;
          };
          const sp = document.createElement("span");
          sp.className = "mono";
          sp.style.cssText = "overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1";
          sp.textContent = f.rel_path;
          lbl.append(cb, sp);
          listBox.appendChild(lbl);
        });
      });
    } else if (state.peerActionMode === "volume") {
      const topR = document.createElement("div");
      topR.className = "row-gap";
      topR.style.justifyContent = "space-between";
      topR.innerHTML = `<strong style="font-size:13px">📦 打包发送数据卷或单个任务给 ${escapeHtml(peerLive.alias)}（自动打成 .zip）</strong>`;
      const bX = document.createElement("button"); bX.className = "btn btn-xs"; bX.textContent = "收起";
      bX.onclick = () => { state.peerActionMode = ""; renderPeerChatPaneInto(pane, $("peer-chat-input")?.value || ""); };
      topR.appendChild(bX);

      const tasks = (state.tasksTree || []).filter((t) => t.scope && t.scope !== "default");
      const doms = state.domOverview || [];
      const rRow = document.createElement("div");
      rRow.className = "row-gap";
      const tSel = document.createElement("select");
      tSel.style.flex = "1";
      doms.forEach((dm) => tSel.add(new Option(`📁 整卷：${dm.title} (${dm.domain_id}-data)`, `${dm.domain_id}::::整卷 ${dm.title}`)));
      tasks.forEach((t) => tSel.add(new Option(`📋 任务：[${t.domain}] ${t.title || t.scope}`, `${t.domain}::${t.scope}::${t.title || t.scope}`)));
      if (!tSel.options.length) tSel.add(new Option("（暂无可发送数据卷）", ""));
      const bGo = document.createElement("button");
      bGo.className = "btn btn-sm btn-primary";
      bGo.textContent = "🗜️ 打包并发送";
      bGo.onclick = async () => {
        if (!tSel.value) return;
        const [domId, sc, ttl] = tSel.value.split("::");
        bGo.disabled = true;
        bGo.textContent = "打包发送中…";
        const r = await apiPost("/api/peer/send-bundle", { target: peerLive.node_id, bundle_kind: "volume", domain_id: domId, scope: sc, title: ttl });
        bGo.disabled = false;
        bGo.textContent = "🗜️ 打包并发送";
        if (r.ok) {
          showToast(`已打包发送「${r.zip_name || ttl}」（共 ${r.item_count} 项）`);
          state.peerActionMode = "";
          await loadPeerStage({ probe: false, preserveInput: true });
        } else {
          showToast(r.message || r.error_code || "发送失败", 4500);
        }
      };
      rRow.append(tSel, bGo);
      panel.append(topR, rRow);
    } else if (state.peerActionMode === "workpod") {
      const topR = document.createElement("div");
      topR.className = "row-gap";
      topR.style.justifyContent = "space-between";
      topR.innerHTML = `<strong style="font-size:13px">🏛️ 打包发送工作舱给 ${escapeHtml(peerLive.alias)}（自动剥离 runtime 并打成 .zip）</strong>`;
      const bX = document.createElement("button"); bX.className = "btn btn-xs"; bX.textContent = "收起";
      bX.onclick = () => { state.peerActionMode = ""; renderPeerChatPaneInto(pane, $("peer-chat-input")?.value || ""); };
      topR.appendChild(bX);

      const doms = state.domOverview || [];
      const rRow = document.createElement("div");
      rRow.className = "row-gap";
      const dSel = document.createElement("select");
      dSel.style.flex = "1";
      doms.forEach((dm) => dSel.add(new Option(`${dm.title} (${dm.domain_id})`, `${dm.domain_id}::${dm.title}`)));
      const bGo = document.createElement("button");
      bGo.className = "btn btn-sm btn-primary";
      bGo.textContent = "🗜️ 打包并发送";
      bGo.onclick = async () => {
        if (!dSel.value) return;
        const [domId, ttl] = dSel.value.split("::");
        bGo.disabled = true;
        bGo.textContent = "打包发送中…";
        const r = await apiPost("/api/peer/send-bundle", { target: peerLive.node_id, bundle_kind: "workpod", domain_id: domId, title: ttl });
        bGo.disabled = false;
        bGo.textContent = "🗜️ 打包并发送";
        if (r.ok) {
          showToast(`已打包发送工作舱「${r.zip_name || ttl}」`);
          state.peerActionMode = "";
          await loadPeerStage({ probe: false, preserveInput: true });
        } else {
          showToast(r.message || r.error_code || "发送失败", 4500);
        }
      };
      rRow.append(dSel, bGo);
      panel.append(topR, rRow);
    } else if (state.peerActionMode === "agent") {
      const topR = document.createElement("div");
      topR.className = "row-gap";
      topR.style.justifyContent = "space-between";
      topR.innerHTML = `<strong style="font-size:13px">🤖 邀请副驾接入本对话（严格标注 Agent 身份，绝不冒充人类）</strong>`;
      const bX = document.createElement("button"); bX.className = "btn btn-xs"; bX.textContent = "收起";
      bX.onclick = () => { state.peerActionMode = ""; renderPeerChatPaneInto(pane, $("peer-chat-input")?.value || ""); };
      topR.appendChild(bX);

      const rRow = document.createElement("div");
      rRow.className = "row-gap";
      const insIn = document.createElement("input");
      insIn.type = "text";
      insIn.style.flex = "1";
      insIn.placeholder = "留空则结合聊天上下文自动回复，或输入复杂任务指令交给副驾完成…";
      const bGo = document.createElement("button");
      bGo.className = "btn btn-sm btn-primary";
      bGo.textContent = "🤖 以 Agent 身份接入";
      bGo.onclick = async () => {
        bGo.disabled = true;
        const r = await apiPost("/api/peer/chat/agent-reply", { target: peerLive.node_id, instruction: insIn.value.trim() });
        bGo.disabled = false;
        if (r.ok) {
          showToast("副驾已以 🤖 Agent 身份接入对话，完成后将自动发送答复", 3200);
          state.peerActionMode = "";
          if (r.session_id) openTicketCopilotSession(r.session_id);
          renderPeerChatPaneInto(pane, $("peer-chat-input")?.value || "");
        } else {
          showToast(r.message || r.error_code || "副驾接入失败", 4500);
        }
      };
      rRow.append(insIn, bGo);
      panel.append(topR, rRow);
    }
    pane.appendChild(panel);
  }

  // 4. Bottom Unified Chat & Basic Actions Bar
  const comp = document.createElement("div");
  comp.className = "peer-composer";
  const tools = document.createElement("div");
  tools.className = "peer-composer-tools";
  const actGrp = document.createElement("div");
  actGrp.className = "btn-group";
  [
    ["files", "📎 发文件"],
    ["volume", "📦 发数据卷"],
    ["workpod", "🏛️ 发工作舱"],
    ["agent", "🤖 副驾接入"],
  ].forEach(([mKey, label]) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn btn-xs" + (state.peerActionMode === mKey ? " btn-primary" : "");
    b.textContent = label;
    b.onclick = () => {
      state.peerActionMode = state.peerActionMode === mKey ? "" : mKey;
      renderPeerChatPaneInto(pane, $("peer-chat-input")?.value || "");
    };
    actGrp.appendChild(b);
  });
  const idHint = document.createElement("span");
  idHint.className = "muted-sm";
  idHint.textContent = "发消息：👤 人类 · 副驾接入：🤖 Agent · 附件自动只读存至 分享给我/_inbox";
  tools.append(actGrp, idHint);

  const inRow = document.createElement("div");
  inRow.className = "peer-composer-input-row";
  const ta = document.createElement("textarea");
  ta.id = "peer-chat-input";
  ta.placeholder = `给 ${peerLive.alias} 发消息…（Enter 发送，Shift+Enter 换行）`;
  ta.value = draftChat;
  const bSend = document.createElement("button");
  bSend.type = "button";
  bSend.className = "btn btn-sm btn-primary";
  bSend.textContent = "发送";
  const doSendChat = async () => {
    const txt = ta.value.trim();
    if (!txt) return;
    bSend.disabled = true;
    const r = await apiPost("/api/peer/chat/send", { target: peerLive.node_id, text: txt });
    bSend.disabled = false;
    if (r.ok) {
      ta.value = "";
      await loadPeerStage({ probe: false });
    } else {
      showToast(r.message || r.error_code || "发送失败", 4000);
    }
  };
  bSend.onclick = doSendChat;
  ta.onkeydown = (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      doSendChat();
    }
  };
  inRow.append(ta, bSend);
  comp.append(tools, inRow);
  pane.appendChild(comp);
}

async function loadPacks() {
  const d = await apiGet("/api/packs");
  const box = $("packs-list-box");
  if (!box) return;
  box.innerHTML = "";
  const packs = d.packs || [];
  const bp = $("badge-packs");
  if (bp) { bp.textContent = String(packs.length); bp.classList.toggle("hidden", packs.length === 0); }
  if (!packs.length) { box.innerHTML = "<div class='card-meta'>尚未导入第三方 Skill 包；可直接拖拽 .zip 到上方体检区。</div>"; return; }
  packs.forEach((p) => {
    const c = document.createElement("div"); c.className = "card";
    const p0 = Number(p.audit?.counts?.P0 || 0);
    const badgeCls = p.status === "approved" ? "badge-write" : (p.status === "quarantined" ? "badge-danger" : "badge-sealed");
    c.innerHTML = `<div class="card-title"><span>${escapeHtml(p.pack_id)} v${escapeHtml(p.version)} (${escapeHtml(p.track)})</span><span class="badge ${badgeCls}">${escapeHtml(p.status)} · P0=${p0}</span></div><div class="card-meta">${escapeHtml(p.summary || "")}</div>`;
    const g = document.createElement("div"); g.className = "btn-group";
    if (p.status === "draft") {
      const ba = document.createElement("button"); ba.className = "btn btn-sm btn-primary"; ba.textContent = "批准启用";
      ba.onclick = async () => { const r = await apiPost("/api/packs/approve", { pack_id: p.pack_id, domains: ["*"] }); showToast(r.ok ? `已启用 ${p.pack_id}` : (r.message || "被拦截")); loadPacks(); };
      g.appendChild(ba);
    } else if (p.status === "approved") {
      const br = document.createElement("button"); br.className = "btn btn-sm btn-danger"; br.textContent = "吊销";
      br.onclick = async () => { const r = await apiPost("/api/packs/revoke", { pack_id: p.pack_id }); showToast(r.ok ? `已吊销 ${p.pack_id}` : (r.message || "失败")); loadPacks(); };
      g.appendChild(br);
    }
    c.appendChild(g); box.appendChild(c);
  });
}

async function uploadPackZip(file) {
  if (!file) return;
  $("pack-import-msg").textContent = `正在上传并执行双面安全体检：${file.name}…`;
  const buf = await file.arrayBuffer();
  const bytes = new Uint8Array(buf);
  const chunks = [];
  for (let i = 0; i < bytes.length; i += 0x8000) {
    chunks.push(String.fromCharCode(...bytes.subarray(i, i + 0x8000)));
  }
  const r = await apiPost("/api/packs/import", { filename: file.name, zip_base64: btoa(chunks.join("")) });
  $("pack-import-msg").textContent = r.ok ? `导入完成：${r.pack_id}（状态=${r.status}，P0=${r.audit?.counts?.P0 || 0}）` : `导入失败：${r.message || r.error_code}`;
  loadPacks();
}


  const _api = { loadPacks, loadPeerStage, openTicketCopilotSession, renderPeerChatPaneInto, renderPeerSelfChips, renderPeerWorkspace, selectPeerFriend, updatePeerDockBadge, uploadPackZip };
  Object.assign(ctx, _api);
  ctx["_ready_peer_plaza"] = true;
  return _api;
}
