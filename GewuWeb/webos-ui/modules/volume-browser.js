// GewuWeb ES Module: volume-browser.js (lazy · zero-build native ESM)
export function mount(ctx) {
  const { $, state } = ctx;
  const apiGet = (...a) => ctx.apiGet(...a);
  const apiPost = (...a) => ctx.apiPost(...a);
  const domainIcon = (...a) => ctx.domainIcon(...a);
  const escapeHtml = (...a) => ctx.escapeHtml(...a);
  const isPreviewableImageExt = (...a) => ctx.isPreviewableImageExt(...a);
  const isPreviewableOfficeExt = (...a) => ctx.isPreviewableOfficeExt(...a);
  const isPreviewablePdfExt = (...a) => ctx.isPreviewablePdfExt(...a);
  const isReadableTextExt = (...a) => ctx.isReadableTextExt(...a);
  const mountDocShell = (...a) => ctx.mountDocShell(...a);
  const openFileInTaskSideQuest = (...a) => ctx.openFileInTaskSideQuest(...a);
  const openTaskSideQuest = (...a) => ctx.openTaskSideQuest(...a);
  const recordDocNavHistory = (...a) => ctx.recordDocNavHistory(...a);
  const renderChrome = (...a) => ctx.renderChrome(...a);
  const renderCopilotContext = (...a) => ctx.renderCopilotContext(...a);
  const renderOfficePreviewInto = (...a) => ctx.renderOfficePreviewInto(...a);
  const showToast = (...a) => ctx.showToast(...a);
  const toggleCopilot = (...a) => ctx.toggleCopilot(...a);
  const uiPrompt = (...a) => ctx.uiPrompt(...a);

function isReadonlySharePath(relPath) {
  const s = String(relPath || "").replace(/^\/+/, "");
  return s === "分享给我" || s.startsWith("分享给我/") || s === "_peer-mounts" || s.startsWith("_peer-mounts/") || s === "_nas-shared" || s.startsWith("_nas-shared/");
}

function handoffPathToCopilot(relPath, promptHint = "") {
  const rp = String(relPath || "").replace(/^\/+/, "");
  if (!rp) return;
  const nm = rp.split("/").pop() || rp;
  if (!Array.isArray(state.pinnedMentions)) state.pinnedMentions = [];
  if (!state.pinnedMentions.some((x) => x.rel_path === rp)) {
    state.pinnedMentions.push({ rel_path: rp, short_path: rp, name: nm });
  }
  renderCopilotContext();
  toggleCopilot(true);
  const inp = $("chat-input");
  if (inp) {
    inp.value = promptHint || `请帮我查看并处理只读收件箱里的内容 @${rp} ：`;
    inp.focus();
  }
  showToast(`已将 ${nm} 交给右侧副驾`, 2200);
}

async function promptCreateVolumeEntry(kind = "md", parentRelOverride = null) {
  let parentRel = parentRelOverride !== null ? String(parentRelOverride || "") : "";
  if (parentRelOverride === null) {
    if (state.volSelectedType === "dir" && state.volSelectedPath) {
      parentRel = state.volSelectedPath;
    } else if (state.volSelectedType === "file" && state.volSelectedPath) {
      const segs = state.volSelectedPath.split("/").filter(Boolean);
      parentRel = segs.length > 1 ? segs.slice(0, -1).join("/") : "";
    }
  }
  if (isReadonlySharePath(parentRel)) {
    showToast("「分享给我/_inbox」为只读挂载收件箱，不能直接新建；请交给副驾处理", 3200);
    return;
  }
  const isDir = kind === "dir";
  const raw = await uiPrompt({
    title: isDir ? "📁 新建目录" : "📝 新建 Markdown 文档",
    description: parentRel
      ? `将创建在目录「${parentRel}」下${isDir ? "（不在工作舱标准 layout 中的目录仅在巡检时发出提醒）" : ""}`
      : "将创建在数据卷根目录下",
    defaultValue: isDir ? "" : "untitled.md",
    placeholder: isDir ? "例如：参考笔记 或 notes" : "例如：调研纪要.md",
    confirmText: isDir ? "创建目录" : "创建并打开",
  });
  if (!raw || !raw.trim()) return;
  const r = await apiPost("/api/volumes/create-entry", {
    parent_rel: parentRel,
    name: raw.trim(),
    kind: isDir ? "dir" : "md",
  });
  if (!r || !r.ok) {
    showToast(r?.message || r?.error_code || "新建失败", 3800);
    return;
  }
  if (parentRel) state.volExpandedDirs.add(parentRel);
  expandAncestorsForPath(r.rel_path);
  await loadVolumeBrowser({ silent: true, full: true });
  if (isDir) {
    await selectVolumeDir(r.rel_path);
    showToast(r.notice || `已新建目录：${r.name}`, 3200);
  } else {
    state.studioViewMode = "split";
    await openVolumeBrowserFile({ rel_path: r.rel_path, name: r.name, ext: ".md", writable: true });
    showToast(`已新建文档：${r.name}`, 2400);
  }
}

// ================= Top-Level Deliverables Volume Browser (Directory & File Explorer) =================

function fmtBytes(n) {
  const b = Number(n || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(2)} MB`;
}

function fmtMtime(ts) {
  if (!ts) return "";
  try {
    const d = new Date(Number(ts) * 1000);
    const pad = (x) => String(x).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  } catch (_) {
    return "";
  }
}

function volumeFileIcon(node) {
  if (!node) return "📄";
  if (node.type === "dir") {
    if (node.name === "分享给我" || node.rel_path === "分享给我") return "📥";
    if (node.name === "_inbox") return "📬";
    return "📁";
  }
  const ext = String(node.ext || "").toLowerCase();
  const nm = String(node.name || "");
  if (/^MAI?NIFEST-.*\.md$/i.test(nm)) return "📋";
  if ([".html", ".htm"].includes(ext)) return "🌐";
  if ([".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"].includes(ext)) return "🖼️";
  if (ext === ".pdf") return "📕";
  if ([".docx", ".doc"].includes(ext)) return "📘";
  if ([".pptx", ".ppt"].includes(ext)) return "📽️";
  if ([".csv", ".tsv", ".xlsx", ".xls"].includes(ext)) return "📊";
  if ([".json", ".jsonl", ".yaml", ".yml", ".toml"].includes(ext)) return "⚙️";
  if ([".zip", ".tar", ".gz"].includes(ext)) return "🗜️";
  return node.writable ? "✏️" : (node.unlocked ? "🔓" : "📄");
}

function findVolumeNode(nodes, targetPath) {
  if (!targetPath) return null;
  for (const n of (nodes || [])) {
    if (n.rel_path === targetPath) return n;
    if (n.type === "dir" && n.children && n.children.length) {
      const hit = findVolumeNode(n.children, targetPath);
      if (hit) return hit;
    }
  }
  return null;
}

function expandAncestorsForPath(relPath) {
  const segs = String(relPath || "").split("/").filter(Boolean);
  for (let i = 1; i < segs.length; i++) {
    state.volExpandedDirs.add(segs.slice(0, i).join("/"));
  }
}

function filterVolumeNodes(nodes, query) {
  const q = String(query || "").trim().toLowerCase();
  if (!q) return nodes || [];
  const out = [];
  for (const n of (nodes || [])) {
    const selfMatch = (n.name || "").toLowerCase().includes(q) || (n.rel_path || "").toLowerCase().includes(q);
    if (n.type === "dir") {
      const sub = filterVolumeNodes(n.children || [], q);
      if (selfMatch || sub.length) {
        out.push({ ...n, children: selfMatch && !sub.length ? (n.children || []) : sub, _forceOpen: true });
      }
    } else if (selfMatch) {
      out.push(n);
    }
  }
  return out;
}

function collectAllDirPaths(nodes, acc = []) {
  (nodes || []).forEach((n) => {
    if (n.type === "dir") {
      acc.push(n.rel_path);
      collectAllDirPaths(n.children || [], acc);
    }
  });
  return acc;
}

let _volBrowseReqSeq = 0;

async function loadVolumeBrowser({ silent = false, full = false } = {}) {
  const reqSeq = ++_volBrowseReqSeq;
  const depthParam = (full || (state.volSearch && state.volSearch.trim())) ? "0" : "2";
  const d = await apiGet(`/api/volumes/browse?show_system=${state.volShowSystem ? "1" : "0"}&depth=${depthParam}`);
  if (reqSeq !== _volBrowseReqSeq) return;
  if (!d || !d.ok) {
    if (!silent) showToast(d?.message || "加载数据卷目录失败");
    return;
  }
  state.volRoots = d.roots || [];
  state.volLazyMode = !!d.lazy_mode;
  state.volTotalFiles = Number(d.total_files || 0);
  state.volTotalDirs = Number(d.total_dirs || 0);
  state.volTruncated = !!d.truncated;

  const bdg = $("badge-deliverables");
  if (bdg) {
    bdg.textContent = String(state.volTotalFiles);
    bdg.classList.toggle("hidden", state.volTotalFiles === 0);
  }

  if (!state.volBootExpanded) {
    state.volBootExpanded = true;
    state.volRoots.forEach((r) => {
      if (r.file_count > 0 || (r.children || []).length > 0) state.volExpandedDirs.add(r.rel_path);
    });
  }
  if (state.volSelectedPath && !state.volLazyMode && !findVolumeNode(state.volRoots, state.volSelectedPath)) {
    state.volSelectedPath = "";
    state.volSelectedType = "";
    state.volSelectedFileMeta = null;
    state.activeFile = "";
  }
  if (state.activeNav === "deliverables") {
    renderVolumeBrowser();
    renderChrome();
    renderCopilotContext();
  }
}

async function expandLazyVolumeDir(dirNode) {
  if (!dirNode || !dirNode.lazy || dirNode._loadingLazy) return;
  dirNode._loadingLazy = true;
  try {
    const d = await apiGet(`/api/volumes/browse?show_system=${state.volShowSystem ? "1" : "0"}&path=${encodeURIComponent(dirNode.rel_path)}&depth=2`);
    if (d && d.ok && Array.isArray(d.children)) {
      dirNode.children = d.children;
      dirNode.file_count = Number(d.file_count || dirNode.file_count || 0);
      dirNode.lazy = false;
      dirNode.has_children = d.children.length > 0;
    }
  } finally {
    dirNode._loadingLazy = false;
  }
}

async function selectVolumeDir(relPath) {
  state.volSelectedPath = relPath || "";
  state.volSelectedType = relPath ? "dir" : "";
  state.volSelectedFileMeta = null;
  state.activeFile = "";
  if (relPath) {
    expandAncestorsForPath(relPath);
    state.volExpandedDirs.add(relPath);
    const dirNode = findVolumeNode(state.volRoots, relPath);
    if (dirNode && dirNode.type === "dir" && dirNode.lazy) {
      await expandLazyVolumeDir(dirNode);
    }
  }
  renderVolumeBrowser();
  renderChrome();
  renderCopilotContext();
}

let _officePreviewReqSeq = 0;

async function openVolumeBrowserFile(fileNode, { fromHistory = false, fromTree = false } = {}) {
  if (!fileNode || !fileNode.rel_path) return;
  const resolvedMeta = findVolumeNode(state.volRoots, fileNode.rel_path) || fileNode;
  state.volSelectedPath = resolvedMeta.rel_path;
  state.volSelectedType = "file";
  state.volSelectedFileMeta = resolvedMeta;
  expandAncestorsForPath(resolvedMeta.rel_path);
  renderVolumeTree({ revealSelected: !fromTree });
  renderChrome();

  if (isPreviewableImageExt(resolvedMeta.ext) || isPreviewablePdfExt(resolvedMeta.ext) || isPreviewableOfficeExt(resolvedMeta.ext) || !isReadableTextExt(resolvedMeta.ext)) {
    if (!fromHistory) recordDocNavHistory(resolvedMeta.rel_path);
    state.activeFile = resolvedMeta.rel_path;
    renderVolumeBrowserMain();
    renderCopilotContext();
    return;
  }
  await openFileInTaskSideQuest(resolvedMeta.rel_path, { silent: false, fromHistory });
}

function renderVolumeTree({ revealSelected = false } = {}) {
  const box = $("vol-tree-list");
  if (!box) return;
  const prevScrollTop = box.scrollTop;
  const prevScrollLeft = box.scrollLeft;
  const shown = filterVolumeNodes(state.volRoots, state.volSearch);
  if (!shown.length) {
    box.innerHTML = `<div class="muted-sm" style="padding:18px 10px;text-align:center">${state.volSearch ? "没有匹配的目录或文件" : "数据卷目录为空"}</div>`;
    return;
  }

  const frag = document.createDocumentFragment();
  const renderNodes = (nodes, depth) => {
    nodes.forEach((n) => {
      const row = document.createElement("button");
      row.type = "button";
      const isSelected = state.volSelectedPath === n.rel_path;
      const isOpen = n.type === "dir" && (n._forceOpen || state.volExpandedDirs.has(n.rel_path));
      row.className = "vol-tree-row" + (depth === 0 ? " is-root" : "") + (isSelected ? " active" : "");
      row.style.paddingLeft = `${10 + depth * 16}px`;
      row.title = n.rel_path;

      if (n.type === "dir") {
        const hasKids = Boolean(n.lazy || n.has_children || (n.children || []).length > 0);
        const ico = (n.name === "分享给我" || n.rel_path === "分享给我")
          ? "📥"
          : (n.name === "_inbox" ? "📬" : (depth === 0 ? domainIcon(n.domain) : (isOpen ? "📂" : "📁")));
        const roTag = (depth === 0 && n.readonly_mount) ? `<span class="badge" style="font-size:10px;padding:1px 5px">只读</span>` : "";
        row.innerHTML = `
          <span class="vol-tree-chev ${isOpen ? "open" : ""}" style="${hasKids ? "" : "opacity:0.2"}">▸</span>
          <span class="vol-tree-ico">${ico}</span>
          <span class="vol-tree-name">${escapeHtml(n.name)}</span>
          ${roTag}
          ${n.file_count > 0 ? `<span class="vol-tree-cnt">${n.file_count}</span>` : (n.lazy ? `<span class="vol-tree-cnt">…</span>` : "")}
        `;
        row.onclick = async () => {
          const willOpen = !(state.volExpandedDirs.has(n.rel_path) && state.volSelectedPath === n.rel_path);
          if (willOpen) {
            state.volExpandedDirs.add(n.rel_path);
            if (n.lazy) {
              await expandLazyVolumeDir(n);
            }
          } else {
            state.volExpandedDirs.delete(n.rel_path);
          }
          state.volSelectedPath = n.rel_path;
          state.volSelectedType = "dir";
          state.volSelectedFileMeta = null;
          state.activeFile = "";
          renderVolumeBrowser();
          renderChrome();
          renderCopilotContext();
        };
        frag.appendChild(row);
        if (isOpen && (n.children || []).length > 0) {
          renderNodes(n.children, depth + 1);
        }
      } else {
        row.innerHTML = `
          <span class="vol-tree-chev" style="opacity:0">▸</span>
          <span class="vol-tree-ico">${volumeFileIcon(n)}</span>
          <span class="vol-tree-name">${escapeHtml(n.name)}</span>
        `;
        row.onclick = () => openVolumeBrowserFile(n, { fromTree: true });
        frag.appendChild(row);
      }
    });
  };
  renderNodes(shown, 0);
  box.replaceChildren(frag);
  const restoreScroll = () => {
    box.scrollTop = prevScrollTop;
    box.scrollLeft = prevScrollLeft;
    if (revealSelected) {
      const activeRow = box.querySelector(".vol-tree-row.active");
      if (activeRow) {
        const bRect = box.getBoundingClientRect();
        const rRect = activeRow.getBoundingClientRect();
        if (rRect.top < bRect.top || rRect.bottom > bRect.bottom) {
          activeRow.scrollIntoView({ block: "nearest" });
        }
      }
    }
  };
  restoreScroll();
  requestAnimationFrame(restoreScroll);
}

function renderVolumeBrowserMain() {
  const pane = $("vol-browser-main");
  if (!pane) return;
  pane.innerHTML = "";

  // Case 1: Selected a file
  if (state.volSelectedType === "file" && state.volSelectedPath) {
    const meta = state.volSelectedFileMeta || findVolumeNode(state.volRoots, state.volSelectedPath) || {
      name: state.volSelectedPath.split("/").pop(),
      rel_path: state.volSelectedPath,
      ext: "." + (state.volSelectedPath.split(".").pop() || ""),
    };
    if (isPreviewableImageExt(meta.ext)) {
      const stage = document.createElement("div");
      stage.className = "vol-preview-stage";
      const rawUrl = `/api/volumes/raw?path=${encodeURIComponent(meta.rel_path)}`;
      const isSvg = String(meta.ext || "").toLowerCase() === ".svg";
      stage.innerHTML = `
        <div class="vol-folder-head" style="width:100%">
          <div>
            <h2 class="stage-h1" style="font-size:20px">${escapeHtml(meta.name)}</h2>
            <div class="muted-sm mono" style="margin-top:4px">${escapeHtml(meta.rel_path)} · ${fmtBytes(meta.size_bytes)}${meta.mtime ? ` · ${fmtMtime(meta.mtime)}` : ""}</div>
          </div>
          <div class="btn-group">
            ${isSvg ? `<button type="button" class="btn btn-sm" data-svg-source-btn="1">📄 查看源码</button>` : ""}
            <a class="btn btn-sm btn-primary" style="text-decoration:none" href="${rawUrl}&download=1" download>⬇️ 下载原图</a>
          </div>
        </div>
        <div class="vol-img-frame" ${isSvg ? 'style="background:#ffffff;width:100%;min-height:220px"' : ""}><img src="${rawUrl}" alt="${escapeHtml(meta.name)}" ${isSvg ? 'style="min-width:min(480px,100%);width:auto;height:auto"' : ""} /></div>
      `;
      if (isSvg) {
        const srcBtn = stage.querySelector("[data-svg-source-btn]");
        const frameEl = stage.querySelector(".vol-img-frame");
        let srcPre = null;
        let showingSource = false;
        if (srcBtn && frameEl) {
          srcBtn.onclick = async () => {
            showingSource = !showingSource;
            if (showingSource) {
              if (!srcPre) {
                const d = await apiGet(`/api/cards/read?path=${encodeURIComponent(meta.rel_path)}`);
                srcPre = document.createElement("pre");
                srcPre.className = "mono";
                srcPre.style.cssText = "width:100%;max-height:68vh;overflow:auto;padding:14px;margin:0;border-radius:var(--radius-card);border:1px solid var(--border);background:var(--panel-2);font-size:12px;line-height:1.55;white-space:pre-wrap;word-break:break-all;";
                srcPre.textContent = (d && d.ok) ? String(d.content || "") : "无法读取 SVG 源码";
                stage.appendChild(srcPre);
              }
              frameEl.classList.add("hidden");
              srcPre.classList.remove("hidden");
              srcBtn.textContent = "🖼️ 返回图形预览";
            } else {
              frameEl.classList.remove("hidden");
              if (srcPre) srcPre.classList.add("hidden");
              srcBtn.textContent = "📄 查看源码";
            }
          };
        }
      }
      pane.appendChild(stage);
      return;
    }
    if (isPreviewablePdfExt(meta.ext)) {
      const stage = document.createElement("div");
      stage.className = "vol-preview-stage vol-preview-full";
      const pvUrl = `/api/volumes/raw?path=${encodeURIComponent(meta.rel_path)}&preview=1`;
      const dlUrl = `/api/volumes/raw?path=${encodeURIComponent(meta.rel_path)}&download=1`;
      stage.innerHTML = `
        <div class="vol-folder-head" style="width:100%">
          <div style="min-width:0">
            <h2 class="stage-h1" style="font-size:19px">📕 ${escapeHtml(meta.name)}</h2>
            <div class="muted-sm mono" style="margin-top:4px">${escapeHtml(meta.rel_path)} · ${fmtBytes(meta.size_bytes)}${meta.mtime ? ` · ${fmtMtime(meta.mtime)}` : ""}</div>
          </div>
          <div class="btn-group">
            <a class="btn btn-sm" style="text-decoration:none" href="${pvUrl}" target="_blank" rel="noopener noreferrer">↗ 新窗口打开</a>
            <a class="btn btn-sm btn-primary" style="text-decoration:none" href="${dlUrl}" download>⬇️ 下载 PDF</a>
          </div>
        </div>
        <iframe class="vol-pdf-frame" src="${pvUrl}" title="${escapeHtml(meta.name)}"></iframe>
      `;
      pane.appendChild(stage);
      return;
    }
    if (isPreviewableOfficeExt(meta.ext)) {
      const stage = document.createElement("div");
      stage.className = "vol-preview-stage vol-preview-doc";
      const dlUrl = `/api/volumes/raw?path=${encodeURIComponent(meta.rel_path)}&download=1`;
      stage.innerHTML = `
        <div class="vol-folder-head" style="width:100%">
          <div style="min-width:0">
            <h2 class="stage-h1" style="font-size:19px">${volumeFileIcon(meta)} ${escapeHtml(meta.name)}</h2>
            <div class="muted-sm mono" style="margin-top:4px">${escapeHtml(meta.rel_path)} · ${fmtBytes(meta.size_bytes)}${meta.mtime ? ` · ${fmtMtime(meta.mtime)}` : ""}</div>
          </div>
          <div class="btn-group">
            <a class="btn btn-sm btn-primary" style="text-decoration:none" href="${dlUrl}" download>⬇️ 下载原件</a>
          </div>
        </div>
        <div class="office-preview-host"><div class="muted-sm" style="padding:20px">正在离线解析文档内容…</div></div>
      `;
      pane.appendChild(stage);
      const host = stage.querySelector(".office-preview-host");
      const reqSeq = ++_officePreviewReqSeq;
      apiGet(`/api/volumes/preview-doc?path=${encodeURIComponent(meta.rel_path)}`).then((pl) => {
        if (reqSeq !== _officePreviewReqSeq || !host.isConnected) return;
        renderOfficePreviewInto(host, pl);
      });
      return;
    }
    if (!isReadableTextExt(meta.ext)) {
      const stage = document.createElement("div");
      stage.className = "vol-preview-stage";
      const dlUrl = `/api/volumes/raw?path=${encodeURIComponent(meta.rel_path)}&download=1`;
      stage.innerHTML = `
        <div class="vol-bin-card">
          <div style="font-size:40px">${volumeFileIcon(meta)}</div>
          <strong style="font-size:18px;color:var(--text)">${escapeHtml(meta.name)}</strong>
          <div class="muted-sm mono">${escapeHtml(meta.rel_path)}</div>
          <div class="row-gap" style="justify-content:center">
            <span class="badge">${fmtBytes(meta.size_bytes)}</span>
            ${meta.mtime ? `<span class="badge">${fmtMtime(meta.mtime)}</span>` : ""}
            <span class="badge">${meta.readonly_mount || isReadonlySharePath(meta.rel_path) ? "只读收件箱" : (meta.writable ? "可写" : "只读 0444")}</span>
          </div>
          <div class="btn-group" style="margin-top:8px;justify-content:center">
            <a class="btn btn-primary" style="text-decoration:none" href="${dlUrl}" download>⬇️ 下载到本地查看</a>
            <button type="button" class="btn" data-handoff-copilot="1">✨ 交给副驾处理</button>
          </div>
        </div>
      `;
      const bHo = stage.querySelector("[data-handoff-copilot]");
      if (bHo) bHo.onclick = () => handoffPathToCopilot(meta.rel_path, `请帮我查看并处理压缩包/附件 @${meta.rel_path} （如需解包或导入工作舱，请先说明内容并询问我）`);
      pane.appendChild(stage);
      return;
    }
    // Text / Markdown / Code file -> reuse rich Stitch doc shell!
    mountDocShell(pane, { files: { all: [] }, fullHeight: true });
    return;
  }

  // Case 2: Selected a directory (or Volume Root Overview)
  const dirNode = state.volSelectedPath ? findVolumeNode(state.volRoots, state.volSelectedPath) : null;
  const entries = dirNode ? (dirNode.children || []) : state.volRoots;
  const dirs = entries.filter((x) => x.type === "dir");
  const files = entries.filter((x) => x.type === "file");

  const stage = document.createElement("div");
  stage.className = "vol-folder-stage";

  const head = document.createElement("div");
  head.className = "vol-folder-head";
  const titleTxt = dirNode ? dirNode.name : "数据卷交付物总览";
  const subTxt = dirNode
    ? `${dirNode.rel_path} · ${dirs.length} 个子目录 · ${files.length} 个当前层文件（共含 ${dirNode.file_count} 个文件）`
    : `全部数据卷 · ${state.volRoots.length} 个根目录 · 共 ${state.volTotalDirs} 个目录 / ${state.volTotalFiles} 个文件${state.volTruncated ? "（已截断展示前 2500 项）" : ""}`;

  head.innerHTML = `
    <div style="min-width:0;flex:1">
      <h1 class="stage-h1" style="font-size:24px">${dirNode ? `${volumeFileIcon(dirNode)} ` : "▤ "}${escapeHtml(titleTxt)}</h1>
      <div class="muted-sm mono" style="margin-top:5px">${escapeHtml(subTxt)}</div>
    </div>
  `;
  const hActs = document.createElement("div");
  hActs.className = "btn-group";
  if (dirNode) {
    const segs = dirNode.rel_path.split("/").filter(Boolean);
    const parentPath = segs.length > 1 ? segs.slice(0, -1).join("/") : "";
    const bUp = document.createElement("button");
    bUp.className = "btn btn-sm";
    bUp.textContent = "↑ 上级目录";
    bUp.onclick = () => selectVolumeDir(parentPath);
    hActs.appendChild(bUp);

    // If inside <Domain>-data/<scope>/..., offer direct jump to Task Cockpit!
    if (segs.length >= 2 && segs[0].endsWith("-data")) {
      const domId = segs[0].slice(0, -5);
      const scId = segs[1];
      if (!["90-system", "S10-system", "_inactive"].includes(scId)) {
        const bTask = document.createElement("button");
        bTask.className = "btn btn-sm btn-soft-accent";
        bTask.textContent = "↗ 打开所属任务";
        bTask.onclick = () => openTaskSideQuest(domId, scId, scId, { topic: scId });
        hActs.appendChild(bTask);
      }
    }
  }
  const isRoDir = Boolean(dirNode && (dirNode.readonly_mount || isReadonlySharePath(dirNode.rel_path)));
  if (!isRoDir) {
    const bNewDir = document.createElement("button");
    bNewDir.className = "btn btn-sm";
    bNewDir.textContent = "📁 新建目录";
    bNewDir.onclick = () => promptCreateVolumeEntry("dir", dirNode ? dirNode.rel_path : "");
    const bNewMd = document.createElement("button");
    bNewMd.className = "btn btn-sm btn-primary";
    bNewMd.textContent = "📝 新建 MD";
    bNewMd.onclick = () => promptCreateVolumeEntry("md", dirNode ? dirNode.rel_path : "");
    hActs.append(bNewDir, bNewMd);
  } else {
    const bAsk = document.createElement("button");
    bAsk.className = "btn btn-sm btn-primary";
    bAsk.textContent = "✨ 交给副驾处理";
    bAsk.onclick = () => handoffPathToCopilot(dirNode.rel_path, `请帮我查看并处理只读目录 @${dirNode.rel_path} 里的分享内容：`);
    hActs.appendChild(bAsk);
  }
  const bLoc = document.createElement("button");
  bLoc.className = "btn btn-sm";
  bLoc.textContent = "📂 打开所在位置";
  bLoc.title = dirNode ? `在访达 / 文件资源管理器中打开 ${dirNode.rel_path}` : "在访达 / 文件资源管理器中打开数据卷根目录";
  bLoc.onclick = async () => {
    const r = await apiPost("/api/volumes/open-location", { path: dirNode ? dirNode.rel_path : "" });
    if (r.ok && r.opened) showToast(`已在系统文件管理器中打开：${r.rel_path || "volumes"}`);
    else showToast(r.message || "打开所在位置失败");
  };
  hActs.appendChild(bLoc);
  head.appendChild(hActs);
  stage.appendChild(head);

  if (isRoDir) {
    const roBanner = document.createElement("div");
    roBanner.className = "card";
    roBanner.style.cssText = "padding:10px 14px;border-color:var(--border);background:var(--panel-2);font-size:12.5px;color:var(--muted)";
    roBanner.innerHTML = `🔒 <strong>只读挂载区</strong>：<code>分享给我/_inbox</code> 保存协同广场聊天记录与收到的压缩包附件，禁止直接编辑；如需解包、分析或归档进工作舱，请点击上方「✨ 交给副驾处理」。`;
    stage.appendChild(roBanner);
  }

  if (!entries.length) {
    const empty = document.createElement("div");
    empty.className = "card";
    empty.style.cssText = "text-align:center;padding:34px 20px";
    empty.innerHTML = `<div class="card-meta" style="margin:0">此目录当前为空。</div>`;
    stage.appendChild(empty);
    pane.appendChild(stage);
    return;
  }

  const list = document.createElement("div");
  list.className = "vol-entry-list";
  entries.forEach((ent) => {
    const row = document.createElement("div");
    row.className = "vol-entry-row";
    if (ent.type === "dir") {
      const ico = !dirNode ? domainIcon(ent.domain) : "📁";
      row.innerHTML = `
        <div class="vol-entry-main">
          <span style="font-size:18px">${ico}</span>
          <span class="vol-entry-name">${escapeHtml(ent.name)}</span>
        </div>
        <div class="vol-entry-meta">
          <span class="badge">${ent.file_count} 文件</span>
          <span>›</span>
        </div>
      `;
      row.onclick = () => selectVolumeDir(ent.rel_path);
    } else {
      const lockBadge = ent.writable
        ? `<span class="badge badge-write">可写</span>`
        : (ent.unlocked ? `<span class="badge badge-sealed">已解锁</span>` : `<span class="badge">0444</span>`);
      row.innerHTML = `
        <div class="vol-entry-main">
          <span style="font-size:17px">${volumeFileIcon(ent)}</span>
          <span class="vol-entry-name">${escapeHtml(ent.name)}</span>
        </div>
        <div class="vol-entry-meta">
          ${lockBadge}
          <span class="mono">${fmtBytes(ent.size_bytes)}</span>
          ${ent.mtime ? `<span>${fmtMtime(ent.mtime)}</span>` : ""}
        </div>
      `;
      row.onclick = () => openVolumeBrowserFile(ent);
    }
    list.appendChild(row);
  });
  stage.appendChild(list);
  pane.appendChild(stage);
}

function renderVolumeBrowser() {
  renderVolumeTree();
  renderVolumeBrowserMain();
}


  const _api = { collectAllDirPaths, expandAncestorsForPath, expandLazyVolumeDir, filterVolumeNodes, findVolumeNode, fmtBytes, fmtMtime, handoffPathToCopilot, isReadonlySharePath, loadVolumeBrowser, openVolumeBrowserFile, promptCreateVolumeEntry, renderVolumeBrowser, renderVolumeBrowserMain, renderVolumeTree, selectVolumeDir, volumeFileIcon };
  Object.assign(ctx, _api);
  ctx["_ready_volume_browser"] = true;
  return _api;
}
