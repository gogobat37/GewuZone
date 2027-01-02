// GewuWeb ES Module: work-journal.js
// Single-Canvas Whole-Document WYSIWYG Real-Time Markdown Editor (Typora / Blank-Note Style)
// Continuous Daily Log Stream (date dividers) + Standalone Temporary Docs + Per-Doc Assets + Empty Auto-Delete
export function mount(ctx) {
  const { $, copyTextSafe, state } = ctx;
  const apiGet = (...a) => ctx.apiGet(...a);
  const apiPost = (...a) => ctx.apiPost(...a);
  const escapeHtml = (...a) => ctx.escapeHtml(...a);
  const handleWikilinkClick = (...a) => ctx.handleWikilinkClick(...a);
  const openDeliverableView = (...a) => ctx.openDeliverableView(...a);
  const openTaskSideQuest = (...a) => ctx.openTaskSideQuest(...a);
  const openVolumeBrowserFile = (...a) => ctx.openVolumeBrowserFile(...a);
  const parseDomainScopeFromRelPath = (...a) => ctx.parseDomainScopeFromRelPath(...a);
  const renderChrome = (...a) => ctx.renderChrome(...a);
  const renderCopilotContext = (...a) => ctx.renderCopilotContext(...a);
  const showToast = (...a) => ctx.showToast(...a);
  const switchNav = (...a) => ctx.switchNav(...a);
  const uiConfirm = (...a) => ctx.uiConfirm(...a);
  const uiPrompt = (...a) => ctx.uiPrompt(...a);

  const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
  const WEEKDAYS_CN = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
  const SIDEBAR_WIDTH_KEY = "gewu.webos.journalSidebarWidth.v2";
  const _IS_STANDALONE_JOURNAL_BROWSER = (() => {
    try {
      const qp = new URLSearchParams(window.location.search);
      return qp.get("mode") === "journal" || String(qp.get("path") || "").replace(/^\/+/, "").startsWith("__journal__/");
    } catch (_) {
      return false;
    }
  })();

  function localTodayStr() {
    const d = new Date(Date.now() + 8 * 3600 * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())}`;
  }

  function weekdayCn(dateStr) {
    if (!DATE_RE.test(dateStr)) return "";
    const [y, m, d] = dateStr.split("-").map(Number);
    const dt = new Date(y, m - 1, d);
    return WEEKDAYS_CN[dt.getDay()] || "";
  }

  // ================= Path & Frontmatter Helpers =================

  function splitFrontmatterRaw(rawContent) {
    const norm = String(rawContent || "").replace(/\ufeff/g, "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    let frontmatter = "";
    let body = norm;
    const normChk = norm.endsWith("\n") ? norm : `${norm}\n`;
    if (normChk.startsWith("---\n")) {
      const endFm = normChk.indexOf("\n---\n", 4);
      if (endFm >= 0) {
        frontmatter = normChk.slice(0, endFm + 5);
        body = normChk.slice(endFm + 5);
      }
    }
    if (body.endsWith("\n")) body = body.slice(0, -1);
    return { frontmatter, body };
  }

  function isMarkdownSemanticallyEmpty(bodyText) {
    return !String(bodyText || "")
      .replace(/\u200B/g, "")
      .split("\n")
      .some((ln) => {
        const s = ln.trim();
        if (!s) return false;
        if (/^(?:(?:[-*+]|\d+\.)\s*(?:\[[ xX/\-><?!*i]\])?\s*|#+\s*)$/.test(s)) return false;
        return true;
      });
  }

  function resolveRelativeToDoc(rawTarget, docRelPath) {
    const tgt = String(rawTarget || "").trim();
    if (!tgt) return "";
    if (/^(?:https?:|data:|mailto:|\/api\/)/i.test(tgt)) return "";
    const baseParts = String(docRelPath || "工作日志/journals/today.md")
      .replace(/^\/+/, "")
      .split("/")
      .slice(0, -1);
    const relParts = tgt.replace(/^\.\//, "").split("/");
    const stack = tgt.startsWith("/") ? [] : [...baseParts];
    for (const seg of relParts) {
      if (!seg || seg === ".") continue;
      if (seg === "..") {
        if (!stack.length) return "";
        stack.pop();
      } else {
        stack.push(seg);
      }
    }
    return stack.join("/");
  }

  function buildRawVolumeUrl(rawSrc, docRelPath, { download = false, isImg = false } = {}) {
    const s = String(rawSrc || "").trim();
    if (!s) return "";
    if (/^(?:https?:|\/api\/)/i.test(s)) return s;
    if (isImg && /^data:image\/(?:png|jpe?g|webp|gif);base64,[A-Za-z0-9+/=]+$/i.test(s)) return s;
    if (/^[A-Za-z][A-Za-z0-9+.-]*:/i.test(s)) return "";
    const resolved = resolveRelativeToDoc(s, docRelPath);
    if (!resolved) return "";
    return `/api/volumes/raw?path=${encodeURIComponent(resolved)}${download ? "&download=1" : ""}`;
  }

  function extractRelPathFromImg(imgEl) {
    if (!imgEl) return "";
    const src = imgEl.getAttribute("src") || "";
    const m = src.match(/[?&]path=([^&]+)/);
    if (m) return decodeURIComponent(m[1]);
    return "";
  }

  // ================= Markdown -> Whole-Document WYSIWYG HTML =================

  function renderInlineWysiwyg(rawLine, docRelPath = "") {
    let s = String(rawLine ?? "");
    if (!s) return "";

    const slots = [];
    const hold = (html) => {
      const id = slots.length;
      slots.push(html);
      return `\x01JW${id}\x01`;
    };

    // 1. Inline code (`...`)
    s = s.replace(/(`+)([^`\n]+?)\1/g, (_m, _bt, inner) => {
      return hold(`<code>${escapeHtml(inner)}</code>`);
    });

    // 2. Inline Obsidian image embed ![[file.png]]
    s = s.replace(/!\[\[([^\]\n]+)\]\]/g, (_m, inner) => {
      const [tgt, alias] = inner.split("|", 2);
      const cleanTgt = (tgt || "").trim();
      const alt = (alias || cleanTgt).trim();
      const url = buildRawVolumeUrl(cleanTgt, docRelPath, { isImg: true });
      return hold(
        `<img class="jrn-inline-img" ${url ? `src="${escapeHtml(url)}"` : `data-obs-asset="${escapeHtml(cleanTgt)}"`} data-md-wikilink-img="${escapeHtml(cleanTgt)}" data-md-alt="${escapeHtml(alt)}" alt="${escapeHtml(alt)}" />`
      );
    });

    // 3. Inline Markdown image ![alt](src)
    s = s.replace(/!\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g, (_m, alt, src) => {
      const url = buildRawVolumeUrl(src, docRelPath, { isImg: true });
      return hold(
        `<img class="jrn-inline-img" ${url ? `src="${escapeHtml(url)}"` : `data-obs-asset="${escapeHtml(src)}"`} data-md-src="${escapeHtml(src)}" data-md-alt="${escapeHtml(alt)}" alt="${escapeHtml(alt)}" />`
      );
    });

    // 4. Wikilinks [[target#heading|alias]]
    s = s.replace(/\[\[([^\]\n]+)\]\]/g, (_m, inner) => {
      const [rawTarget, rawAlias] = inner.split("|", 2);
      const [tgtPath, tgtHeading] = (rawTarget || "").split("#", 2);
      const cleanTarget = (tgtPath || "").trim();
      const cleanHeading = (tgtHeading || "").trim();
      const label = (rawAlias || "").trim() || (cleanTarget ? (cleanHeading ? `${cleanTarget} › ${cleanHeading}` : cleanTarget) : cleanHeading);
      return hold(
        `<a class="wikilink" data-card="${escapeHtml(cleanTarget)}" data-heading="${escapeHtml(cleanHeading)}" href="javascript:void(0)" title="点击跳转双链">${escapeHtml(label)}</a>`
      );
    });

    // 5. Standard Markdown links [label](href)
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_m, label, href) => {
      const isExt = /^(?:https?:|mailto:)/i.test(href);
      const resolvedUrl = isExt ? href : (buildRawVolumeUrl(href, docRelPath) || "javascript:void(0)");
      const cls = (!isExt && /assets\//.test(href)) ? ' class="jrn-file-link"' : "";
      const extAttrs = isExt ? ' target="_blank" rel="noopener noreferrer" title="按住 Cmd/Ctrl 点击打开链接"' : ' title="点击查看附件"';
      return hold(
        `<a${cls} href="${escapeHtml(resolvedUrl)}" data-md-href="${escapeHtml(href)}"${extAttrs}>${escapeHtml(label)}</a>`
      );
    });

    // Escape remaining plain text
    s = escapeHtml(s);

    // 6. Bold+Italic, Bold, Italic, Strikethrough, Highlight
    s = s.replace(/\*\*\*([^*\n]+?)\*\*\*/g, "<strong><em>$1</em></strong>");
    s = s.replace(/\*\*([^*\n]+?)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^*])\*([^*\s][^*\n]*?)\*(?!\*)/g, "$1<em>$2</em>");
    s = s.replace(/~~([^~\n]+?)~~/g, "<del>$1</del>");
    s = s.replace(/==([^=\n]+?)==/g, '<mark class="obs-mark">$1</mark>');

    return s.replace(/\x01JW(\d+)\x01/g, (_m, idx) => slots[Number(idx)] || "");
  }

  function buildCodeCardHtml(lang, codeText) {
    const cleanLang = String(lang || "").trim();
    return (
      `<div class="jrn-code-card obs-code-block" data-md-block="code" data-lang="${escapeHtml(cleanLang)}">` +
      `<div class="obs-code-head" contenteditable="false">` +
      `<input type="text" class="jrn-code-lang-inp" value="${escapeHtml(cleanLang)}" placeholder="code" aria-label="代码语言" spellcheck="false" />` +
      `<button type="button" class="obs-code-btn" data-copy-code="1">复制</button>` +
      `</div>` +
      `<pre class="jrn-code-pre"><code class="jrn-code-body">${escapeHtml(codeText)}\n</code></pre>` +
      `</div>`
    );
  }

  function buildImageFigureHtml(rawSrc, altText, docRelPath = "", { isWiki = false } = {}) {
    const src = String(rawSrc || "").trim();
    const alt = String(altText ?? "");
    const url = buildRawVolumeUrl(src, docRelPath);
    const dataAttr = isWiki
      ? `data-md-wikilink-img="${escapeHtml(src)}"`
      : `data-md-src="${escapeHtml(src)}"`;
    return (
      `<figure class="jrn-img-card" contenteditable="false" data-md-block="image" ${dataAttr} data-md-alt="${escapeHtml(alt)}">` +
      `<span class="jrn-inline-img-wrap">` +
      `<img ${url ? `src="${escapeHtml(url)}"` : `data-obs-asset="${escapeHtml(src)}"`} ${dataAttr} data-md-alt="${escapeHtml(alt)}" alt="${escapeHtml(alt)}" />` +
      `<span class="jrn-img-hover-bar" contenteditable="false">` +
      `<button type="button" class="jrn-img-act" data-img-zoom="1" title="放大预览">🔍</button>` +
      `<button type="button" class="jrn-img-act danger" data-img-del="1" title="删除图片">✕</button>` +
      `</span>` +
      `</span>` +
      `</figure>`
    );
  }

  function parseTableCells(line) {
    let s = String(line || "").trim();
    if (s.startsWith("|")) s = s.slice(1);
    if (s.endsWith("|")) s = s.slice(0, -1);
    return s.split("|").map((c) => c.trim());
  }

  function parseListBlock(lines, startIdx, docRelPath) {
    const items = [];
    let i = startIdx;
    while (i < lines.length) {
      const m = lines[i].match(/^(\s*)([-*+]|\d+\.)\s+(.*)$/);
      if (!m) break;
      const indent = m[1].replace(/\t/g, "  ").length;
      const ordered = /^\d+\.$/.test(m[2]);
      const startNum = ordered ? Number(m[2].slice(0, -1)) : 1;
      let rest = m[3];
      let isTask = false;
      let checked = false;
      let taskMarker = " ";
      if (!ordered) {
        const tm = rest.match(/^\[([ xX/\-><?!*i])\]\s*(.*)$/);
        if (tm) {
          isTask = true;
          taskMarker = tm[1];
          checked = tm[1].toLowerCase() === "x";
          rest = tm[2];
        }
      }
      items.push({ indent, ordered, startNum, isTask, checked, taskMarker, text: rest });
      i += 1;
    }

    function buildListHtml(idx, baseIndent) {
      const first = items[idx];
      const tag = first.ordered ? "ol" : "ul";
      const startAttr = (first.ordered && first.startNum > 1) ? ` start="${first.startNum}"` : "";
      let html = `<${tag}${startAttr}>`;
      let k = idx;
      while (k < items.length) {
        const it = items[k];
        if (it.indent < baseIndent) break;
        if (it.indent === baseIndent && it.ordered !== first.ordered && k > idx) break;
        if (it.indent > baseIndent) {
          const sub = buildListHtml(k, it.indent);
          if (html.endsWith("</li>")) {
            html = `${html.slice(0, -5)}${sub.html}</li>`;
          } else {
            html += `<li>${sub.html}</li>`;
          }
          k = sub.nextIdx;
          continue;
        }
        const inline = renderInlineWysiwyg(it.text, docRelPath) || "<br>";
        if (it.isTask) {
          const mkAttr = escapeHtml(it.taskMarker || (it.checked ? "x" : " "));
          html += `<li class="jrn-task-li${it.checked ? " is-completed" : ""}" data-checked="${it.checked ? "1" : "0"}" data-task-marker="${mkAttr}"><input type="checkbox" class="jrn-task-cb" contenteditable="false"${it.checked ? " checked" : ""} />${inline}</li>`;
        } else {
          html += `<li>${inline}</li>`;
        }
        k += 1;
      }
      html += `</${tag}>`;
      return { html, nextIdx: k };
    }

    let outHtml = "";
    let ptr = 0;
    while (ptr < items.length) {
      const res = buildListHtml(ptr, items[ptr].indent);
      outHtml += res.html;
      ptr = res.nextIdx;
    }
    return { html: outHtml, nextIdx: i };
  }

  function markdownToWysiwygHtml(rawContent, docRelPath = "") {
    const { body } = splitFrontmatterRaw(rawContent);
    if (!body) return "<p><br></p>";

    const lines = body.split("\n");
    const out = [];
    let i = 0;

    while (i < lines.length) {
      const ln = lines[i];

      // 1. Fenced code block (``` or ~~~)
      const fenceM = ln.match(/^ {0,3}(`{3,}|~{3,})([^\n]*)$/);
      if (fenceM) {
        const marker = fenceM[1];
        const lang = (fenceM[2] || "").trim().split(/\s+/)[0] || "";
        const closeRe = new RegExp(`^ {0,3}${marker[0]}{${marker.length},}\\s*$`);
        const buf = [];
        i += 1;
        while (i < lines.length) {
          if (closeRe.test(lines[i])) {
            i += 1;
            break;
          }
          buf.push(lines[i]);
          i += 1;
        }
        out.push(buildCodeCardHtml(lang, buf.join("\n")));
        continue;
      }

      // 2. Horizontal rule (--- or ***)
      if (/^ {0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/.test(ln)) {
        out.push('<hr data-md-block="hr" contenteditable="false" />');
        i += 1;
        continue;
      }

      // 3. Heading (# .. ######)
      const hM = ln.match(/^(#{1,6})\s+(.*)$/);
      if (hM) {
        const lvl = hM[1].length;
        const inner = renderInlineWysiwyg(hM[2], docRelPath) || "<br>";
        out.push(`<h${lvl}>${inner}</h${lvl}>`);
        i += 1;
        continue;
      }

      // 4. Standalone image line ![alt](src) or ![[img.png]]
      const imgMdM = ln.match(/^!\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)\s*$/);
      if (imgMdM) {
        out.push(buildImageFigureHtml(imgMdM[2], imgMdM[1], docRelPath));
        i += 1;
        continue;
      }
      const imgWikiM = ln.match(/^!\[\[([^\]\n]+)\]\]\s*$/);
      if (imgWikiM && /\.(?:png|jpe?g|webp|gif|svg|bmp)(?:\|.*)?$/i.test(imgWikiM[1])) {
        const [tgt, alias] = imgWikiM[1].split("|", 2);
        out.push(buildImageFigureHtml((tgt || "").trim(), (alias || tgt || "").trim(), docRelPath, { isWiki: true }));
        i += 1;
        continue;
      }

      // 5. GFM pipe table
      if (/^\s*\|.+\|\s*$/.test(ln) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
        const headers = parseTableCells(ln);
        i += 2;
        const rows = [];
        while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) {
          rows.push(parseTableCells(lines[i]));
          i += 1;
        }
        const colCount = Math.max(headers.length, ...rows.map((r) => r.length), 1);
        const thHtml = Array.from({ length: colCount }, (_, c) => `<th>${renderInlineWysiwyg(headers[c] || "", docRelPath) || "<br>"}</th>`).join("");
        const tbHtml = rows.map((r) => {
          const tds = Array.from({ length: colCount }, (_, c) => `<td>${renderInlineWysiwyg(r[c] || "", docRelPath) || "<br>"}</td>`).join("");
          return `<tr>${tds}</tr>`;
        }).join("");
        out.push(`<div class="md-table-wrap" data-md-block="table"><table><thead><tr>${thHtml}</tr></thead><tbody>${tbHtml || `<tr>${Array.from({ length: colCount }, () => "<td><br></td>").join("")}</tr>`}</tbody></table></div>`);
        continue;
      }

      // 6. Blockquote (> ...)
      if (/^\s*>/.test(ln)) {
        const qLines = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) {
          qLines.push(lines[i].replace(/^\s*>\s?/, ""));
          i += 1;
        }
        const qInner = qLines.map((ql) => `<p>${renderInlineWysiwyg(ql, docRelPath) || "<br>"}</p>`).join("");
        out.push(`<blockquote>${qInner || "<p><br></p>"}</blockquote>`);
        continue;
      }

      // 7. Lists (- / * / + / 1. / - [ ])
      if (/^\s*(?:[-*+]|\d+\.)\s+/.test(ln)) {
        const parsedList = parseListBlock(lines, i, docRelPath);
        out.push(parsedList.html);
        i = parsedList.nextIdx;
        continue;
      }

      // 8. Blank line
      if (!ln.trim()) {
        out.push("<p><br></p>");
        i += 1;
        continue;
      }

      // 9. Regular paragraph line
      out.push(`<p>${renderInlineWysiwyg(ln, docRelPath) || "<br>"}</p>`);
      i += 1;
    }

    return out.length ? out.join("") : "<p><br></p>";
  }

  // ================= Whole-Document WYSIWYG DOM -> Standard Markdown =================

  function wrapInlineFormatting(marker, text) {
    const raw = String(text ?? "");
    if (!raw.trim()) return raw;
    const lead = (raw.match(/^\s+/) || [""])[0];
    const trail = (raw.match(/\s+$/) || [""])[0];
    const core = raw.slice(lead.length, raw.length - trail.length);
    return `${lead}${marker}${core}${marker}${trail}`;
  }

  function serializeFigureImageDom(figNode) {
    if (!figNode) return "";
    const img = figNode.tagName?.toUpperCase() === "IMG" ? figNode : figNode.querySelector("img");
    const wikiTgt = figNode.dataset?.mdWikilinkImg || img?.dataset?.mdWikilinkImg || "";
    const alt = figNode.dataset?.mdAlt ?? img?.dataset?.mdAlt ?? img?.getAttribute("alt") ?? "";
    if (wikiTgt) {
      return (alt && alt !== wikiTgt) ? `![[${wikiTgt}|${alt}]]` : `![[${wikiTgt}]]`;
    }
    const mdSrc = figNode.dataset?.mdSrc || img?.dataset?.mdSrc || img?.dataset?.obsAsset || extractRelPathFromImg(img) || img?.getAttribute("src") || "";
    return mdSrc ? `![${alt}](${mdSrc})` : "";
  }

  function serializeInlineDom(parentNode) {
    let out = "";
    const children = Array.from(parentNode.childNodes || []);
    children.forEach((node, idx) => {
      if (node.nodeType === 3) {
        out += String(node.nodeValue || "").replace(/\u200B/g, "").replace(/\u00A0/g, " ");
        return;
      }
      if (node.nodeType !== 1) return;
      const tag = node.tagName.toUpperCase();

      if (tag === "BUTTON" || tag === "INPUT" || node.classList?.contains("jrn-img-hover-bar") || node.classList?.contains("obs-code-head")) {
        return;
      }

      if (tag === "BR") {
        // Ignore single trailing <br> browser placeholder inside block elements
        if (idx < children.length - 1) out += "\n";
        return;
      }

      if (tag === "IMG" || (tag === "FIGURE" && (node.dataset?.mdBlock === "image" || node.querySelector("img")))) {
        out += serializeFigureImageDom(node);
        return;
      }

      if (tag === "A") {
        const lbl = String(node.textContent || "").replace(/\u200B/g, "").replace(/\u00A0/g, " ").trim();
        if (node.classList.contains("wikilink") && node.dataset?.card) {
          const card = node.dataset.card;
          const hd = node.dataset.heading || "";
          const target = hd ? `${card}#${hd}` : card;
          const defaultLbl = hd ? `${card} › ${hd}` : card;
          out += (lbl && lbl !== target && lbl !== defaultLbl) ? `[[${target}|${lbl}]]` : `[[${target}]]`;
          return;
        }
        const href = node.dataset?.mdHref || node.getAttribute("href") || "";
        out += href && href !== "javascript:void(0)" ? `[${lbl || href}](${href})` : lbl;
        return;
      }

      // Skip non-content UI controls inside contenteditable
      if (node.getAttribute("contenteditable") === "false") {
        return;
      }

      if (tag === "CODE") {
        const codeTxt = String(node.textContent || "").replace(/\u200B/g, "").replace(/\u00A0/g, " ");
        if (!codeTxt) return;
        out += codeTxt.includes("`") ? `\`\` ${codeTxt} \`\`` : `\`${codeTxt}\``;
        return;
      }

      const inner = serializeInlineDom(node);
      if (!inner) return;
      if (tag === "STRONG" || tag === "B") out += wrapInlineFormatting("**", inner);
      else if (tag === "EM" || tag === "I") out += wrapInlineFormatting("*", inner);
      else if (tag === "DEL" || tag === "S" || tag === "STRIKE") out += wrapInlineFormatting("~~", inner);
      else if (tag === "MARK") out += wrapInlineFormatting("==", inner);
      else out += inner;
    });
    return out;
  }

  function serializeListDom(listEl, depth = 0) {
    const ordered = listEl.tagName.toUpperCase() === "OL";
    let num = Number(listEl.getAttribute("start") || 1) || 1;
    const indent = "  ".repeat(depth);
    const lines = [];

    Array.from(listEl.children).forEach((li) => {
      if (li.tagName.toUpperCase() !== "LI") return;
      const nestedLists = [];
      const clone = document.createElement("div");
      Array.from(li.childNodes).forEach((ch) => {
        if (ch.nodeType === 1 && (ch.tagName.toUpperCase() === "UL" || ch.tagName.toUpperCase() === "OL")) {
          nestedLists.push(ch);
        } else {
          clone.appendChild(ch.cloneNode(true));
        }
      });

      const cb = li.querySelector(":scope > input.jrn-task-cb, :scope > .obs-task-box");
      const isTask = li.classList.contains("jrn-task-li") || Boolean(cb);
      const isChecked = li.dataset?.checked === "1"
        || Boolean(cb && (cb.checked || cb.classList?.contains("is-done")));
      const rawMk = String(li.dataset?.taskMarker || "");
      const effMk = isChecked
        ? (rawMk.toLowerCase() === "x" ? rawMk : "x")
        : ((rawMk && rawMk.toLowerCase() !== "x" && /^[ /\-><?!*i]$/.test(rawMk)) ? rawMk : " ");
      const txt = serializeInlineDom(clone).replace(/\n+/g, " ").trim();

      if (isTask) {
        lines.push(`${indent}- [${effMk}] ${txt}`.replace(/\s+$/, (m) => (txt ? m : " ")));
      } else if (ordered) {
        lines.push(`${indent}${num}. ${txt}`);
        num += 1;
      } else {
        lines.push(`${indent}- ${txt}`);
      }

      nestedLists.forEach((nl) => {
        lines.push(...serializeListDom(nl, depth + 1));
      });
    });

    return lines;
  }

  function serializeTableDom(tableEl) {
    const trs = Array.from(tableEl.querySelectorAll("tr"));
    if (!trs.length) return [];
    const matrix = trs.map((tr) =>
      Array.from(tr.querySelectorAll("th, td")).map((cell) =>
        serializeInlineDom(cell).replace(/\n+/g, " ").replace(/\|/g, "\\|").trim()
      )
    );
    const cols = Math.max(...matrix.map((r) => r.length), 1);
    const fmtRow = (r) => `| ${Array.from({ length: cols }, (_, i) => r[i] || "").join(" | ")} |`;
    const sepRow = `| ${Array.from({ length: cols }, () => "---").join(" | ")} |`;
    const out = [fmtRow(matrix[0] || []), sepRow];
    for (let i = 1; i < matrix.length; i++) out.push(fmtRow(matrix[i]));
    return out;
  }

  function serializeCodeCardDom(el) {
    const langInp = el.querySelector(".jrn-code-lang-inp");
    const rawLang = langInp ? langInp.value : (el.dataset?.lang || el.querySelector(".obs-code-lang")?.textContent || "");
    const lang = String(rawLang || "").trim();
    const cleanLang = lang.toLowerCase() === "code" ? "" : lang;
    const codeEl = el.querySelector(".jrn-code-body, pre code") || el.querySelector("pre") || el;
    const rawCode = String(codeEl.textContent || "")
      .replace(/\u200B/g, "")
      .replace(/\r\n/g, "\n")
      .replace(/\n$/, ""); // strip single sentinel trailing newline
    const fence = rawCode.includes("```") ? "````" : "```";
    return `${fence}${cleanLang}\n${rawCode}\n${fence}`;
  }

  function wysiwygDomToMarkdown(editorEl, frontmatter = "") {
    if (!editorEl) return "";
    const lines = [];

    const walkBlocks = (container) => {
      Array.from(container.childNodes || []).forEach((node) => {
        if (node.nodeType === 3) {
          const t = String(node.nodeValue || "").replace(/\u200B/g, "").replace(/\u00A0/g, " ");
          if (t.trim()) lines.push(t);
          return;
        }
        if (node.nodeType !== 1) return;
        const tag = node.tagName.toUpperCase();

        if (node.dataset?.mdBlock === "code" || node.classList.contains("jrn-code-card") || node.classList.contains("obs-code-block") || tag === "PRE") {
          lines.push(serializeCodeCardDom(node));
          return;
        }

        if (node.dataset?.mdBlock === "image" || (tag === "FIGURE" && node.querySelector("img"))) {
          lines.push(serializeFigureImageDom(node));
          return;
        }

        if (node.dataset?.mdBlock === "table" || tag === "TABLE") {
          const tbl = tag === "TABLE" ? node : node.querySelector("table");
          if (tbl) lines.push(...serializeTableDom(tbl));
          return;
        }

        if (tag === "HR" || node.dataset?.mdBlock === "hr") {
          lines.push("---");
          return;
        }

        if (/^H[1-6]$/.test(tag)) {
          const lvl = Number(tag.slice(1));
          lines.push(`${"#".repeat(lvl)} ${serializeInlineDom(node).replace(/\n+/g, " ").trim()}`);
          return;
        }

        if (tag === "UL" || tag === "OL") {
          lines.push(...serializeListDom(node, 0));
          return;
        }

        if (tag === "BLOCKQUOTE") {
          const qChildren = Array.from(node.children);
          if (qChildren.length) {
            qChildren.forEach((ch) => {
              const ql = serializeInlineDom(ch);
              ql.split("\n").forEach((sub) => lines.push(sub ? `> ${sub}` : ">"));
            });
          } else {
            serializeInlineDom(node).split("\n").forEach((sub) => lines.push(sub ? `> ${sub}` : ">"));
          }
          return;
        }

        if (tag === "BR") {
          lines.push("");
          return;
        }

        // <p> or generic browser-created <div>
        const hasBlockKids = Array.from(node.children || []).some((ch) =>
          ["P", "DIV", "PRE", "UL", "OL", "BLOCKQUOTE", "TABLE", "FIGURE", "HR", "H1", "H2", "H3", "H4", "H5", "H6"].includes(ch.tagName.toUpperCase())
        );
        if (tag === "DIV" && hasBlockKids) {
          walkBlocks(node);
          return;
        }

        lines.push(serializeInlineDom(node));
      });
    };

    walkBlocks(editorEl);
    const body = lines.join("\n");
    if (isMarkdownSemanticallyEmpty(body) && (!frontmatter || !frontmatter.trim())) {
      return "";
    }
    return (frontmatter ? frontmatter.replace(/\n*$/, "\n") : "") + body;
  }

  // Backward-compatible pure helper aliases
  function splitMarkdownIntoLiveBlocks(rawContent) {
    const { frontmatter, body } = splitFrontmatterRaw(rawContent);
    return { frontmatter, blocks: [{ id: "jdoc_0", kind: "full", raw: body }] };
  }
  function joinLiveBlocksToMarkdown(blocks, frontmatter = "") {
    const body = (blocks || []).map((b) => String(b.raw ?? "")).join("\n");
    if (isMarkdownSemanticallyEmpty(body) && (!frontmatter || !frontmatter.trim())) return "";
    return (frontmatter ? frontmatter.replace(/\n*$/, "\n") : "") + body;
  }
  const parseMarkdownToAst = (raw) => splitMarkdownIntoLiveBlocks(raw);
  const serializeAstToMarkdown = (blocks, fm = "") => {
    const s = joinLiveBlocksToMarkdown(blocks, fm);
    return s ? (s.endsWith("\n") ? s : `${s}\n`) : "";
  };

  // ================= Module State =================

  function ensureJournalState() {
    if (!state.journal) {
      let savedW = 236;
      try {
        const v = Number(localStorage.getItem(SIDEBAR_WIDTH_KEY) || 236);
        if (v >= 196 && v <= 360) savedW = v;
      } catch (_) {}
      const today = localTodayStr();
      const [ty, tm] = today.split("-").map(Number);
      state.journal = {
        mode: "stream", // 'stream' (continuous daily log) | 'page' (standalone topic document)
        today,
        calYear: ty || new Date().getFullYear(),
        calMonth: tm || (new Date().getMonth() + 1),
        sidebarWidth: savedW,
        searchQuery: "",
        searchResults: null,
        focusDate: "",
        activePageName: "",
        activeDocKey: `journal:${today}`,
        docs: new Map(),
        streamOrder: [],
        allDates: [],
        datesWithTodos: [],
        todos: [],
        todoCounts: { total_open: 0, doing: 0, today_open: 0, overdue_open: 0 },
        hasMore: false,
        nextBefore: "",
        pages: [],
      };
    }
    return state.journal;
  }

  function applyStreamSidebarPayload(jst, d) {
    if (!jst || !d) return;
    jst.today = d.today || jst.today || localTodayStr();
    jst.allDates = d.calendar?.dates_with_entries || [];
    jst.datesWithTodos = d.calendar?.dates_with_todos || [];
    jst.todos = Array.isArray(d.todos) ? d.todos : [];
    jst.todoCounts = d.todo_counts || { total_open: jst.todos.length, doing: 0, today_open: 0, overdue_open: 0 };
    jst.pages = d.pages || [];
  }

  const _saveTimers = new Map();
  let _searchTimer = null;
  let _globalPasteBound = false;

  async function hydrateJournalBadgeSilent() {
    // Pure blank-document design: no todo badge on primary navigation
  }

  function upsertDocRecord(raw, kind) {
    const jst = ensureJournalState();
    const name = kind === "journal" ? (raw.date || raw.name) : raw.name;
    const key = `${kind}:${name}`;
    const existing = jst.docs.get(key);
    if (existing && (existing.dirty || existing.saving)) {
      existing.assets = Array.isArray(raw.assets) ? raw.assets : existing.assets;
      return existing;
    }
    const content = String(raw.content || "");
    const { frontmatter } = splitFrontmatterRaw(content);
    const rec = {
      key,
      kind,
      name,
      weekday: raw.weekday || (kind === "journal" ? weekdayCn(name) : ""),
      isToday: Boolean(raw.is_today || (kind === "journal" && name === jst.today)),
      exists: Boolean(raw.exists),
      relPath: raw.rel_path || (kind === "journal" ? `工作日志/journals/${name}.md` : `工作日志/pages/${name}.md`),
      sha16: raw.sha16 || "",
      frontmatter,
      markdown: content,
      dirty: false,
      saving: false,
      saveHint: "",
      assets: Array.isArray(raw.assets) ? raw.assets : [],
    };
    jst.docs.set(key, rec);
    return rec;
  }

  function getDocEditorElement(docKey) {
    const paper = $("jrn-paper-scroll");
    if (!paper) return null;
    return paper.querySelector(`[data-jrn-editor="${CSS.escape(docKey)}"]`);
  }

  function syncActiveJournalToGlobalContext(doc) {
    if (!doc || state.activeNav !== "journal") return;
    const jst = ensureJournalState();
    const changedDoc = jst.activeDocKey !== doc.key;
    jst.activeDocKey = doc.key;
    const nextFile = doc.exists ? doc.relPath : "";
    const changedFile = state.activeFile !== nextFile;
    state.activeFile = nextFile;
    updateToolbarStatusDom();
    if (changedDoc || changedFile) {
      renderChrome();
      renderCopilotContext();
    }
  }

  // ================= Data Loading & Non-Destructive Background Auto-Save =================

  let _journalViewSeq = 0;
  let _journalSearchSeq = 0;
  let _sidebarMetaTimer = 0;

  async function loadWorkJournal({ focusDate = "", silent = false } = {}) {
    const jst = ensureJournalState();
    mountJournalShellIfNeeded();
    if (jst.mode === "page" && jst.activePageName && !focusDate) {
      await Promise.all([refreshJournalSidebarMeta(), openJournalPage(jst.activePageName, { skipNav: true })]);
      return;
    }
    const seq = ++_journalViewSeq;
    const effFocus = focusDate || jst.focusDate || "";
    const qs = new URLSearchParams({ limit: "14" });
    if (effFocus && DATE_RE.test(effFocus)) qs.set("focus_date", effFocus);
    const d = await apiGet(`/api/journal/stream?${qs.toString()}`);
    if (seq !== _journalViewSeq) return;
    if (!d || !d.ok) {
      if (!silent) showToast(d?.message || "加载工作日志失败");
      return;
    }
    jst.mode = "stream";
    jst.hasMore = Boolean(d.has_more);
    jst.nextBefore = String(d.next_before || "");
    applyStreamSidebarPayload(jst, d);
    if (effFocus && DATE_RE.test(effFocus)) {
      const [fy, fm] = effFocus.split("-").map(Number);
      if (fy && fm) { jst.calYear = fy; jst.calMonth = fm; }
    }

    const order = [];
    for (const dayObj of (d.days || [])) {
      const rec = upsertDocRecord(dayObj, "journal");
      order.push(rec.name);
    }
    jst.streamOrder = order;

    const targetDate = (effFocus && order.includes(effFocus)) ? effFocus : (order[0] || jst.today);
    const activeDoc = jst.docs.get(`journal:${targetDate}`);
    if (activeDoc) syncActiveJournalToGlobalContext(activeDoc);

    renderJournalSidebar();
    renderJournalDocumentPane();

    if (effFocus && DATE_RE.test(effFocus)) {
      jst.focusDate = "";
      requestAnimationFrame(() => {
        const secEl = document.querySelector(`[data-jrn-section="journal:${CSS.escape(effFocus)}"]`);
        if (secEl) secEl.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    }
  }

  async function loadMoreJournalDays() {
    const jst = ensureJournalState();
    if (!jst.hasMore || !jst.nextBefore) return;
    const d = await apiGet(`/api/journal/stream?before=${encodeURIComponent(jst.nextBefore)}&limit=14`);
    if (!d || !d.ok) return;
    jst.hasMore = Boolean(d.has_more);
    jst.nextBefore = String(d.next_before || "");
    const sheet = document.querySelector("#jrn-paper-scroll .jrn-paper-sheet");
    const moreRow = sheet?.querySelector(".jrn-more-row");
    for (const dayObj of (d.days || [])) {
      const rec = upsertDocRecord(dayObj, "journal");
      if (!jst.streamOrder.includes(rec.name)) {
        jst.streamOrder.push(rec.name);
        if (sheet) {
          const sec = buildDocSectionElement(rec);
          if (moreRow) sheet.insertBefore(sec, moreRow);
          else sheet.appendChild(sec);
        }
      }
    }
    if (!jst.hasMore && moreRow) moreRow.remove();
  }

  async function refreshJournalSidebarMeta() {
    clearTimeout(_sidebarMetaTimer);
    return new Promise((resolve) => {
      _sidebarMetaTimer = setTimeout(async () => {
        _sidebarMetaTimer = 0;
        const jst = ensureJournalState();
        const d = await apiGet("/api/journal/stream?limit=1");
        if (d && d.ok) {
          applyStreamSidebarPayload(jst, d);
          // Do not rebuild sidebar while user is typing inside search box
          if (document.activeElement?.id !== "jrn-search-input") {
            renderJournalSidebar();
          }
        }
        resolve();
      }, 380);
    });
  }

  async function openJournalPage(pageName, { skipNav = false } = {}) {
    const clean = String(pageName || "").replace(/\.md$/i, "").trim();
    if (!clean) return;
    const jst = ensureJournalState();
    if (!skipNav && state.activeNav !== "journal") {
      jst.mode = "page";
      jst.activePageName = clean;
      switchNav("journal");
      return;
    }
    mountJournalShellIfNeeded();
    if (DATE_RE.test(clean)) {
      jst.mode = "stream";
      jst.activePageName = "";
      await loadWorkJournal({ focusDate: clean });
      return;
    }
    const seq = ++_journalViewSeq;
    const d = await apiGet(`/api/journal/page?kind=page&name=${encodeURIComponent(clean)}`);
    if (seq !== _journalViewSeq) return;
    if (!d || !d.ok) {
      showToast(d?.message || "打开主题文档失败");
      return;
    }
    jst.mode = "page";
    jst.activePageName = d.name;
    const rec = upsertDocRecord(d, "page");
    syncActiveJournalToGlobalContext(rec);
    renderJournalSidebar();
    renderJournalDocumentPane();
  }

  async function openJournalTarget(target, { kind = "" } = {}) {
    const t = String(target || "").replace(/^工作日志\/(?:journals|pages)\//, "").replace(/\.md$/i, "").trim();
    if (!t) return;
    if (kind === "journal" || DATE_RE.test(t)) {
      const jst = ensureJournalState();
      const [ty, tm] = t.split("-").map(Number);
      if (ty && tm) { jst.calYear = ty; jst.calMonth = tm; }
      if (state.activeNav === "journal" && jst.mode === "stream" && jst.streamOrder.includes(t) && jst.docs.has(`journal:${t}`)) {
        const doc = jst.docs.get(`journal:${t}`);
        syncActiveJournalToGlobalContext(doc);
        renderJournalSidebar();
        const secEl = document.querySelector(`[data-jrn-section="journal:${CSS.escape(t)}"]`);
        if (secEl) secEl.scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      }
      jst.mode = "stream";
      jst.activePageName = "";
      if (state.activeNav !== "journal") {
        jst.focusDate = t;
        switchNav("journal");
      } else {
        await loadWorkJournal({ focusDate: t });
      }
      return;
    }
    await openJournalPage(t);
  }

  async function deleteTempPage(pageName) {
    const clean = String(pageName || "").trim();
    if (!clean) return;
    const ok = await uiConfirm({
      title: "删除主题文档",
      description: `确认删除主题文档「${clean}」及其关联截图附件吗？`,
      confirmText: "删除",
      danger: true,
    });
    if (!ok) return;
    const pKey = `page:${clean}`;
    if (_saveTimers.has(pKey)) {
      clearTimeout(_saveTimers.get(pKey));
      _saveTimers.delete(pKey);
    }
    const jst = ensureJournalState();
    const existingDoc = jst.docs.get(pKey);
    if (existingDoc) existingDoc.dirty = false;
    await apiPost("/api/journal/save", { kind: "page", name: clean, content: "" });
    await apiPost("/api/journal/delete-asset", { doc_name: clean, cleanup_unused: true });
    jst.docs.delete(pKey);
    if (jst.mode === "page" && jst.activePageName === clean) {
      jst.mode = "stream";
      jst.activePageName = "";
      await loadWorkJournal({ silent: true });
    } else {
      await refreshJournalSidebarMeta();
    }
  }

  function updateEditorEmptyAttr(editorEl) {
    if (!editorEl) return;
    const hasVisualWidget = Boolean(editorEl.querySelector("img, figure, pre, .jrn-code-card, table, hr, ul, ol, blockquote"));
    const txt = String(editorEl.textContent || "").replace(/\u200B/g, "").trim();
    editorEl.dataset.empty = (!hasVisualWidget && !txt) ? "1" : "0";
  }

  function scheduleDocSave(doc, { immediate = false } = {}) {
    if (!doc) return Promise.resolve();
    const editorEl = getDocEditorElement(doc.key);
    if (editorEl) {
      updateEditorEmptyAttr(editorEl);
    }
    doc.dirty = true;
    doc.saveHint = "保存中…";
    updateToolbarStatusDom();

    if (_saveTimers.has(doc.key)) {
      clearTimeout(_saveTimers.get(doc.key));
      _saveTimers.delete(doc.key);
    }
    if (immediate) return flushDocSave(doc);
    const timer = setTimeout(() => {
      _saveTimers.delete(doc.key);
      flushDocSave(doc);
    }, 360);
    _saveTimers.set(doc.key, timer);
    return Promise.resolve();
  }

  async function flushDocSave(doc) {
    if (!doc) return;
    if (doc.saving) {
      doc._resaveAfter = true;
      return;
    }
    if (_saveTimers.has(doc.key)) {
      clearTimeout(_saveTimers.get(doc.key));
      _saveTimers.delete(doc.key);
    }
    const editorEl = getDocEditorElement(doc.key);
    if (editorEl) {
      updateEditorEmptyAttr(editorEl);
      doc.markdown = wysiwygDomToMarkdown(editorEl, doc.frontmatter);
    }
    const mdText = String(doc.markdown || "");

    if (!doc.exists && !mdText.trim()) {
      doc.dirty = false;
      doc.saving = false;
      doc.saveHint = "";
      updateToolbarStatusDom();
      return;
    }

    const payloadContent = mdText ? (mdText.endsWith("\n") ? mdText : `${mdText}\n`) : "";
    doc.saving = true;
    doc._resaveAfter = false;
    updateToolbarStatusDom();
    const wasExisting = doc.exists;
    const r = await apiPost("/api/journal/save", {
      kind: doc.kind,
      name: doc.name,
      content: payloadContent,
    });
    doc.saving = false;
    if (!r || !r.ok) {
      doc.saveHint = "保存失败";
      updateToolbarStatusDom();
      showToast(r?.message || "保存失败", 2600);
      return;
    }

    // Re-check if user typed new text while request was in flight
    const latestEditor = getDocEditorElement(doc.key);
    const latestMd = latestEditor ? wysiwygDomToMarkdown(latestEditor, doc.frontmatter) : doc.markdown;
    const latestPayload = latestMd ? (latestMd.endsWith("\n") ? latestMd : `${latestMd}\n`) : "";

    doc.exists = Boolean(r.exists);
    doc.sha16 = String(r.sha16 || "");
    if (doc._resaveAfter || latestPayload !== payloadContent) {
      doc._resaveAfter = false;
      scheduleDocSave(doc);
      return;
    }

    doc.dirty = false;
    doc.saveHint = r.deleted_empty ? (wasExisting ? "已清空并自动删档" : "") : "已保存";
    if (r.deleted_empty && doc.assets?.length) {
      await cleanupUnusedDocAssets(doc);
    }

    const jst = ensureJournalState();
    if (jst.activeDocKey === doc.key) {
      state.activeFile = doc.exists ? doc.relPath : "";
      renderCopilotContext();
    }
    updateToolbarStatusDom();
    await refreshJournalSidebarMeta();
  }

  function updateToolbarStatusDom() {
    const el = $("jrn-toolbar-status");
    const titleEl = $("jrn-toolbar-title");
    const jst = ensureJournalState();
    const doc = jst.docs.get(jst.activeDocKey);
    if (titleEl) {
      titleEl.textContent = jst.mode === "page" && jst.activePageName
        ? jst.activePageName
        : "工作日志";
    }
    if (!el) return;
    if (!doc) {
      el.textContent = "";
      return;
    }
    if (doc.saving || doc.dirty) el.textContent = "保存中…";
    else el.textContent = doc.saveHint || (doc.exists ? "已保存" : "");
  }

  // ================= Caret, Selection & Whole-Canvas WYSIWYG Manipulation =================

  function placeCaretAtStart(el) {
    if (!el) return;
    const sel = window.getSelection();
    if (!sel) return;
    const range = document.createRange();
    if (el.tagName === "LI" && el.firstElementChild?.classList.contains("jrn-task-cb")) {
      const afterCb = el.firstElementChild.nextSibling;
      if (afterCb && afterCb.nodeType === 3) {
        range.setStart(afterCb, 0);
      } else if (afterCb) {
        range.setStartBefore(afterCb);
      } else {
        range.setStartAfter(el.firstElementChild);
      }
    } else if (el.firstChild && el.firstChild.nodeType === 3) {
      range.setStart(el.firstChild, 0);
    } else {
      range.setStart(el, 0);
    }
    range.collapse(true);
    sel.removeAllRanges();
    sel.addRange(range);
  }

  function placeCaretAtEnd(el) {
    if (!el) return;
    const sel = window.getSelection();
    if (!sel) return;
    const range = document.createRange();
    if (el.classList?.contains("jrn-code-body")) {
      const txtNode = el.firstChild;
      if (txtNode && txtNode.nodeType === 3) {
        const len = txtNode.nodeValue.endsWith("\n") ? txtNode.nodeValue.length - 1 : txtNode.nodeValue.length;
        range.setStart(txtNode, Math.max(0, len));
      } else {
        range.selectNodeContents(el);
      }
      range.collapse(true);
      sel.removeAllRanges();
      sel.addRange(range);
      return;
    }
    if (el.lastChild && el.lastChild.nodeType === 1 && el.lastChild.tagName === "BR") {
      range.setStartBefore(el.lastChild);
    } else {
      range.selectNodeContents(el);
      range.collapse(false);
    }
    sel.removeAllRanges();
    sel.addRange(range);
  }

  function placeCaretAfterNode(node) {
    if (!node || !node.parentNode) return;
    const sel = window.getSelection();
    if (!sel) return;
    const range = document.createRange();
    range.setStartAfter(node);
    range.collapse(true);
    sel.removeAllRanges();
    sel.addRange(range);
  }

  function ensureNonEmptyEditorDom(editorEl) {
    if (!editorEl) return;
    const hasElement = Array.from(editorEl.childNodes).some(
      (n) => n.nodeType === 1 || (n.nodeType === 3 && n.nodeValue.trim())
    );
    if (!hasElement) {
      const p = document.createElement("p");
      p.innerHTML = "<br>";
      editorEl.replaceChildren(p);
      placeCaretAtStart(p);
    }
    updateEditorEmptyAttr(editorEl);
  }

  function findEnclosingBlock(node, editorEl) {
    let cur = node?.nodeType === 3 ? node.parentElement : node;
    while (cur && cur !== editorEl) {
      const tag = cur.tagName?.toUpperCase() || "";
      if (
        ["P", "H1", "H2", "H3", "H4", "H5", "H6", "LI", "PRE", "HR", "FIGURE", "TD", "TH"].includes(tag) ||
        cur.classList?.contains("jrn-code-card")
      ) {
        return cur;
      }
      if (tag === "DIV" && cur.parentElement === editorEl) return cur;
      cur = cur.parentElement;
    }
    return null;
  }

  function findTopLevelChild(node, editorEl) {
    let cur = node?.nodeType === 3 ? node.parentElement : node;
    while (cur && cur.parentElement && cur.parentElement !== editorEl) {
      cur = cur.parentElement;
    }
    return cur?.parentElement === editorEl ? cur : null;
  }

  function isCaretAtBlockStart(range, blockEl) {
    if (!range || !range.collapsed || !blockEl) return false;
    const pre = document.createRange();
    if (blockEl.tagName === "LI" && blockEl.firstElementChild?.classList.contains("jrn-task-cb")) {
      pre.setStartAfter(blockEl.firstElementChild);
    } else {
      pre.setStart(blockEl, 0);
    }
    pre.setEnd(range.startContainer, range.startOffset);
    return pre.toString().replace(/\u200B/g, "").length === 0 && !pre.cloneContents().querySelector("img");
  }

  function isCaretAtBlockEnd(range, blockEl) {
    if (!range || !range.collapsed || !blockEl) return false;
    const post = document.createRange();
    post.setStart(range.endContainer, range.endOffset);
    post.setEnd(blockEl, blockEl.childNodes.length);
    return post.toString().replace(/\u200B/g, "").replace(/\n$/, "").length === 0 && !post.cloneContents().querySelector("img");
  }

  // ================= Per-Document Assets (`工作日志/assets/<文档名>/<文件>`) =================

  function readFileAsBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const res = String(reader.result || "");
        const comma = res.indexOf(",");
        resolve(comma >= 0 ? res.slice(comma + 1) : res);
      };
      reader.onerror = () => reject(reader.error || new Error("读取文件失败"));
      reader.readAsDataURL(file);
    });
  }

  function normalizeUploadFilename(file) {
    const rawName = String(file?.name || "").trim();
    const mime = String(file?.type || "").toLowerCase();
    const extFromMime = mime.includes("png") ? ".png"
      : (mime.includes("jpeg") || mime.includes("jpg")) ? ".jpg"
      : mime.includes("webp") ? ".webp"
      : mime.includes("gif") ? ".gif"
      : mime.includes("svg") ? ".svg"
      : mime.includes("pdf") ? ".pdf"
      : "";
    if (!rawName || /^image\.(png|jpe?g|webp|gif)$/i.test(rawName) || rawName === "blob") {
      const d = new Date(Date.now() + 8 * 3600 * 1000);
      const pad = (n) => String(n).padStart(2, "0");
      return `paste-${pad(d.getUTCHours())}${pad(d.getUTCMinutes())}${pad(d.getUTCSeconds())}${extFromMime || ".png"}`;
    }
    if (!/\.[A-Za-z0-9]{1,8}$/.test(rawName) && extFromMime) {
      return `${rawName}${extFromMime}`;
    }
    return rawName;
  }

  function insertHtmlFragmentIntoEditor(editorEl, doc, htmlStr) {
    if (!editorEl || !htmlStr) return;
    editorEl.focus({ preventScroll: true });
    const tpl = document.createElement("template");
    tpl.innerHTML = htmlStr;
    const nodes = Array.from(tpl.content.childNodes);
    if (!nodes.length) return;

    const sel = window.getSelection();
    let topAnchor = null;
    if (sel && sel.rangeCount && editorEl.contains(sel.anchorNode)) {
      const rng = sel.getRangeAt(0);
      if (!rng.collapsed) rng.deleteContents();
      topAnchor = findTopLevelChild(rng.startContainer, editorEl);
    }

    const trailingP = document.createElement("p");
    trailingP.innerHTML = "<br>";

    if (topAnchor) {
      const anchorEmpty = topAnchor.tagName === "P"
        && !String(topAnchor.textContent || "").replace(/\u200B/g, "").trim()
        && !topAnchor.querySelector("img");
      let ref = topAnchor;
      nodes.forEach((n) => {
        ref.after(n);
        ref = n;
      });
      const lastInserted = nodes[nodes.length - 1];
      const needsTrailingP = lastInserted.nodeType === 1 && ["FIGURE", "HR", "DIV", "TABLE", "PRE"].includes(lastInserted.tagName);
      if (needsTrailingP && (!ref.nextElementSibling || ref.nextElementSibling.tagName !== "P")) {
        ref.after(trailingP);
        ref = trailingP;
      }
      if (anchorEmpty) topAnchor.remove();
      bindInteractiveWidgetsInEditor(editorEl, doc);
      if (ref === trailingP || ref.tagName === "P") placeCaretAtStart(ref);
      else placeCaretAtEnd(ref);
    } else {
      const onlyBlankP = editorEl.children.length === 1
        && editorEl.firstElementChild?.tagName === "P"
        && !String(editorEl.firstElementChild.textContent || "").replace(/\u200B/g, "").trim()
        && !editorEl.firstElementChild.querySelector("img");
      if (onlyBlankP) editorEl.innerHTML = "";
      nodes.forEach((n) => editorEl.appendChild(n));
      editorEl.appendChild(trailingP);
      bindInteractiveWidgetsInEditor(editorEl, doc);
      placeCaretAtStart(trailingP);
    }
    updateEditorEmptyAttr(editorEl);
  }

  async function uploadAndInsertAssets(doc, fileList) {
    const files = Array.from(fileList || []).filter((f) => f && f.size > 0);
    if (!doc || !files.length) return;
    const htmlChunks = [];
    for (const file of files) {
      if (file.size > 10 * 1024 * 1024) {
        showToast(`文件 ${file.name} 超过 10MB 上限`, 2800);
        continue;
      }
      let b64 = "";
      try {
        b64 = await readFileAsBase64(file);
      } catch (_) {
        continue;
      }
      const fname = normalizeUploadFilename(file);
      const r = await apiPost("/api/journal/upload-asset", {
        doc_name: doc.name,
        filename: fname,
        content_base64: b64,
      });
      if (!r || !r.ok) {
        showToast(r?.message || `上传 ${fname} 失败`, 2800);
        continue;
      }
      doc.assets = Array.isArray(r.assets) ? r.assets : doc.assets;
      htmlChunks.push(markdownToWysiwygHtml(r.markdown, doc.relPath));
    }
    if (!htmlChunks.length) return;

    const editorEl = getDocEditorElement(doc.key);
    if (editorEl) {
      insertHtmlFragmentIntoEditor(editorEl, doc, htmlChunks.join(""));
    }
    await scheduleDocSave(doc, { immediate: true });
  }

  function triggerHiddenFilePicker(doc) {
    const inp = document.createElement("input");
    inp.type = "file";
    inp.multiple = true;
    inp.accept = "image/*,.pdf,.docx,.pptx,.xlsx,.csv,.tsv,.txt,.md,.json,.yaml,.yml,.html,.zip";
    inp.onchange = async () => {
      if (inp.files && inp.files.length) {
        await uploadAndInsertAssets(doc, inp.files);
      }
    };
    inp.click();
  }

  async function cleanupUnusedDocAssets(doc) {
    if (!doc) return;
    const r = await apiPost("/api/journal/delete-asset", {
      doc_name: doc.name,
      cleanup_unused: true,
    });
    if (r && r.ok) {
      doc.assets = Array.isArray(r.assets) ? r.assets : [];
    }
  }

  function openAssetLightbox(relPath, displayName = "") {
    const rp = String(relPath || "").replace(/^\/+/, "");
    if (!rp) return;
    const name = displayName || rp.split("/").pop() || rp;
    const ext = "." + (name.split(".").pop() || "").toLowerCase();
    const isImg = [".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"].includes(ext);
    const isPdf = ext === ".pdf";
    if (!isImg && !isPdf) {
      switchNav("deliverables");
      setTimeout(() => openVolumeBrowserFile({ rel_path: rp, name, ext }), 60);
      return;
    }
    document.getElementById("jrn-asset-lightbox")?.remove();
    const rawUrl = `/api/volumes/raw?path=${encodeURIComponent(rp)}`;
    const overlay = document.createElement("div");
    overlay.id = "jrn-asset-lightbox";
    overlay.className = "modal-backdrop";
    overlay.innerHTML = `
      <div class="modal-sheet jrn-lightbox-card" role="dialog" aria-modal="true">
        <div class="modal-head">
          <div style="min-width:0">
            <strong style="font-size:14px">${escapeHtml(name)}</strong>
            <span class="muted-sm mono" style="margin-left:8px">${escapeHtml(rp)}</span>
          </div>
          <div class="btn-group">
            <a class="btn btn-sm btn-primary" style="text-decoration:none" href="${rawUrl}&download=1" download>⬇️ 下载</a>
            <button type="button" class="btn btn-sm" data-close-lb="1">✕ 关闭</button>
          </div>
        </div>
        <div class="jrn-lightbox-body">
          ${isImg
            ? `<img src="${rawUrl}" alt="${escapeHtml(name)}" class="jrn-lightbox-img" />`
            : `<iframe src="${rawUrl}&preview=1" title="${escapeHtml(name)}" class="jrn-lightbox-pdf"></iframe>`}
        </div>
      </div>
    `;
    overlay.onclick = (e) => {
      if (e.target === overlay || e.target.closest("[data-close-lb]")) overlay.remove();
    };
    document.body.appendChild(overlay);
  }

  // ================= Interactive Widgets Inside Single WYSIWYG Canvas =================

  async function handleJournalCardOpen(cardId, heading = "") {
    const cid = String(cardId || "").trim();
    if (!cid) return;
    if (DATE_RE.test(cid)) {
      await openJournalTarget(cid, { kind: "journal" });
      return;
    }
    const r = await apiGet(`/api/cards/resolve?id=${encodeURIComponent(cid)}&from=${encodeURIComponent(state.activeFile || "")}`);
    if (r && r.ok && r.rel_path) {
      if (r.rel_path.startsWith("工作日志/journals/") || r.rel_path.startsWith("工作日志/pages/")) {
        await openJournalTarget(r.rel_path);
        return;
      }
      const parsed = parseDomainScopeFromRelPath(r.rel_path);
      if (parsed.domId) {
        await openDeliverableView(parsed.domId, parsed.scope || "default", cid, r.rel_path, { skipDiscard: true });
        return;
      }
      switchNav("deliverables");
      setTimeout(() => {
        openVolumeBrowserFile({ rel_path: r.rel_path, name: r.rel_path.split("/").pop(), ext: "." + (r.rel_path.split(".").pop() || "") });
      }, 60);
      return;
    }
    for (const d of (state.domOverview || [])) {
      const hitTask = (d.tasks_preview || []).find((t) => t.scope === cid || t.title === cid);
      if (hitTask) {
        await openTaskSideQuest(d.domain_id, hitTask.scope, hitTask.title || hitTask.scope);
        return;
      }
    }
    await openJournalPage(cid);
  }

  function bindInteractiveWidgetsInEditor(editorEl, doc) {
    if (!editorEl) return;

    // 1. Lazy-resolve any vault image without direct relative path
    editorEl.querySelectorAll("img[data-obs-asset]").forEach(async (img) => {
      if (img.dataset.resolving === "1") return;
      img.dataset.resolving = "1";
      const asset = img.dataset.obsAsset;
      if (!asset) return;
      const r = await apiGet(`/api/cards/resolve?id=${encodeURIComponent(asset)}&from=${encodeURIComponent(doc.relPath)}`);
      if (!img.isConnected) return;
      if (r && r.ok && r.rel_path) {
        img.src = `/api/volumes/raw?path=${encodeURIComponent(r.rel_path)}`;
        img.removeAttribute("data-obs-asset");
      }
    });

    // 2. Code block language input & 1-click Copy button
    editorEl.querySelectorAll(".jrn-code-card").forEach((card) => {
      const langInp = card.querySelector(".jrn-code-lang-inp");
      if (langInp && !langInp.dataset.bound) {
        langInp.dataset.bound = "1";
        langInp.oninput = () => {
          card.dataset.lang = langInp.value.trim();
          scheduleDocSave(doc);
        };
        langInp.onkeydown = (e) => {
          e.stopPropagation();
          if (e.key === "Enter" || e.key === "ArrowDown") {
            e.preventDefault();
            const codeBody = card.querySelector(".jrn-code-body");
            if (codeBody) {
              editorEl.focus({ preventScroll: true });
              placeCaretAtStart(codeBody);
            }
          }
        };
      }
      const copyBtn = card.querySelector("[data-copy-code]");
      if (copyBtn && !copyBtn.dataset.bound) {
        copyBtn.dataset.bound = "1";
        copyBtn.onclick = async (e) => {
          e.preventDefault();
          e.stopPropagation();
          const codeBody = card.querySelector(".jrn-code-body");
          const rawTxt = String(codeBody?.textContent || "").replace(/\u200B/g, "").replace(/\n$/, "");
          const ok = copyTextSafe ? await copyTextSafe(rawTxt) : false;
          const orig = copyBtn.textContent;
          copyBtn.textContent = ok ? "✓ 已复制" : "复制失败";
          setTimeout(() => { copyBtn.textContent = orig; }, 1400);
        };
      }
    });

    // 3. Screenshot zoom & 1-click delete
    editorEl.querySelectorAll("figure.jrn-img-card").forEach((fig) => {
      if (fig.dataset.bound === "1") return;
      fig.dataset.bound = "1";
      const img = fig.querySelector("img");
      const openZoom = (e) => {
        e.preventDefault();
        e.stopPropagation();
        const rp = extractRelPathFromImg(img) || resolveRelativeToDoc(fig.dataset.mdSrc || "", doc.relPath);
        if (rp) openAssetLightbox(rp, img?.getAttribute("alt") || "");
      };
      if (img) {
        img.style.cursor = "zoom-in";
        img.onclick = openZoom;
      }
      const zoomBtn = fig.querySelector("[data-img-zoom]");
      if (zoomBtn) zoomBtn.onclick = openZoom;
      const delBtn = fig.querySelector("[data-img-del]");
      if (delBtn) {
        delBtn.onclick = async (e) => {
          e.preventDefault();
          e.stopPropagation();
          fig.remove();
          ensureNonEmptyEditorDom(editorEl);
          await scheduleDocSave(doc, { immediate: true });
          await cleanupUnusedDocAssets(doc);
        };
      }
    });
  }

  // ================= Typora-Style Live Markdown Input Rules =================

  function tryLiveBlockTransform(editorEl, doc) {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount || !sel.isCollapsed) return false;
    const range = sel.getRangeAt(0);
    const block = findEnclosingBlock(range.startContainer, editorEl);
    if (!block) return false;

    const tag = block.tagName.toUpperCase();

    // Allow converting `- ` bullet item into `- [ ] ` task checkbox by typing `[ ] ` at start of <li>
    if (tag === "LI" && !block.classList.contains("jrn-task-li")) {
      const pre = document.createRange();
      pre.setStart(block, 0);
      pre.setEnd(range.startContainer, range.startOffset);
      const lead = pre.toString().replace(/\u00A0/g, " ");
      const tm = lead.match(/^\[([ xX/\-><?!*i]?)\]\s$/);
      if (tm) {
        pre.deleteContents();
        const rawCh = tm[1] || " ";
        const checked = rawCh.toLowerCase() === "x";
        block.classList.add("jrn-task-li");
        if (checked) block.classList.add("is-completed");
        block.dataset.checked = checked ? "1" : "0";
        block.dataset.taskMarker = rawCh;
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.className = "jrn-task-cb";
        cb.setAttribute("contenteditable", "false");
        cb.checked = checked;
        block.insertBefore(cb, block.firstChild);
        if (!block.textContent.replace(/\u200B/g, "").trim() && !block.querySelector("br")) {
          block.appendChild(document.createElement("br"));
        }
        placeCaretAtStart(block);
        return true;
      }
      return false;
    }

    if (tag !== "P" && tag !== "DIV") return false;
    if (block.closest("pre, .jrn-code-card, table")) return false;

    const pre = document.createRange();
    pre.setStart(block, 0);
    pre.setEnd(range.startContainer, range.startOffset);
    const lead = pre.toString().replace(/\u200B/g, "").replace(/\u00A0/g, " ");

    // 1. Heading: `# ` .. `###### `
    const hm = lead.match(/^(#{1,6})\s$/);
    if (hm) {
      pre.deleteContents();
      const h = document.createElement(`h${hm[1].length}`);
      while (block.firstChild) h.appendChild(block.firstChild);
      if (!h.childNodes.length) h.innerHTML = "<br>";
      block.replaceWith(h);
      placeCaretAtStart(h);
      return true;
    }

    // 2. Task checkbox: `- [ ] ` / `- [x] ` / `[] ` / `[ ] `
    const taskM = lead.match(/^(?:[-*+]\s+)?\[([ xX]?)\]\s$/);
    if (taskM) {
      pre.deleteContents();
      const checked = (taskM[1] || "").toLowerCase() === "x";
      const ul = document.createElement("ul");
      const li = document.createElement("li");
      li.className = `jrn-task-li${checked ? " is-completed" : ""}`;
      li.dataset.checked = checked ? "1" : "0";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.className = "jrn-task-cb";
      cb.setAttribute("contenteditable", "false");
      cb.checked = checked;
      li.appendChild(cb);
      while (block.firstChild) li.appendChild(block.firstChild);
      if (li.childNodes.length === 1) li.appendChild(document.createElement("br"));
      ul.appendChild(li);
      block.replaceWith(ul);
      placeCaretAtStart(li);
      return true;
    }

    // 3. Unordered list: `- ` / `* ` / `+ `
    if (/^[-*+]\s$/.test(lead)) {
      pre.deleteContents();
      const ul = document.createElement("ul");
      const li = document.createElement("li");
      while (block.firstChild) li.appendChild(block.firstChild);
      if (!li.childNodes.length) li.innerHTML = "<br>";
      ul.appendChild(li);
      block.replaceWith(ul);
      placeCaretAtStart(li);
      return true;
    }

    // 4. Ordered list: `1. `
    const olM = lead.match(/^(\d+)\.\s$/);
    if (olM) {
      pre.deleteContents();
      const ol = document.createElement("ol");
      const startNum = Number(olM[1]) || 1;
      if (startNum !== 1) ol.setAttribute("start", String(startNum));
      const li = document.createElement("li");
      while (block.firstChild) li.appendChild(block.firstChild);
      if (!li.childNodes.length) li.innerHTML = "<br>";
      ol.appendChild(li);
      block.replaceWith(ol);
      placeCaretAtStart(li);
      return true;
    }

    // 5. Blockquote: `> `
    if (/^>\s$/.test(lead) && !block.closest("blockquote")) {
      pre.deleteContents();
      const bq = document.createElement("blockquote");
      const p = document.createElement("p");
      while (block.firstChild) p.appendChild(block.firstChild);
      if (!p.childNodes.length) p.innerHTML = "<br>";
      bq.appendChild(p);
      block.replaceWith(bq);
      placeCaretAtStart(p);
      return true;
    }

    // 6. Code fence with space: ```bash + Space
    const fullTxt = String(block.textContent || "").replace(/\u200B/g, "").replace(/\u00A0/g, " ");
    const fenceSpaceM = fullTxt.match(/^ {0,3}(?:`{3,}|~{3,})([A-Za-z0-9_+-]*)\s$/);
    if (fenceSpaceM) {
      const tpl = document.createElement("template");
      tpl.innerHTML = buildCodeCardHtml(fenceSpaceM[1] || "", "");
      const card = tpl.content.firstElementChild;
      block.replaceWith(card);
      bindInteractiveWidgetsInEditor(editorEl, doc);
      placeCaretAtStart(card.querySelector(".jrn-code-body"));
      return true;
    }

    return false;
  }

  function tryLiveInlineTransform(editorEl, doc) {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount || !sel.isCollapsed) return false;
    const node = sel.anchorNode;
    if (!node || node.nodeType !== 3) return false;
    const parentEl = node.parentElement;
    if (!parentEl || parentEl.closest("code, pre, a, .jrn-code-card")) return false;

    const offset = sel.anchorOffset;
    const before = node.nodeValue.slice(0, offset);
    const after = node.nodeValue.slice(offset);

    const applyMatch = (matchIndex, matchLen, newEl, { isBlock = false } = {}) => {
      const prefix = before.slice(0, matchIndex);
      if (isBlock && !prefix.trim() && !after.trim()) {
        const blk = findEnclosingBlock(node, editorEl);
        if (blk && blk.tagName === "P") {
          const pNext = document.createElement("p");
          pNext.innerHTML = "<br>";
          blk.replaceWith(newEl);
          newEl.after(pNext);
          bindInteractiveWidgetsInEditor(editorEl, doc);
          placeCaretAtStart(pNext);
          return true;
        }
      }
      const frag = document.createDocumentFragment();
      if (prefix) frag.appendChild(document.createTextNode(prefix));
      frag.appendChild(newEl);
      const tailNode = document.createTextNode(`\u200B${after}`);
      frag.appendChild(tailNode);
      node.replaceWith(frag);
      bindInteractiveWidgetsInEditor(editorEl, doc);
      const rng = document.createRange();
      rng.setStart(tailNode, 1);
      rng.collapse(true);
      sel.removeAllRanges();
      sel.addRange(rng);
      return true;
    };

    // 1. Inline code: `cmd`
    let m = before.match(/(^|[^`])`([^`\n]+)`$/);
    if (m) {
      const el = document.createElement("code");
      el.textContent = m[2];
      return applyMatch(m.index + m[1].length, m[0].length - m[1].length, el);
    }

    // 2. Bold: **text**
    m = before.match(/\*\*([^*\n]+)\*\*$/);
    if (m) {
      const el = document.createElement("strong");
      el.textContent = m[1];
      return applyMatch(m.index, m[0].length, el);
    }

    // 3. Strikethrough: ~~text~~
    m = before.match(/~~([^~\n]+)~~$/);
    if (m) {
      const el = document.createElement("del");
      el.textContent = m[1];
      return applyMatch(m.index, m[0].length, el);
    }

    // 4. Highlight: ==text==
    m = before.match(/==([^=\n]+)==$/);
    if (m) {
      const el = document.createElement("mark");
      el.className = "obs-mark";
      el.textContent = m[1];
      return applyMatch(m.index, m[0].length, el);
    }

    // 5. Italic: *text* (only when not preceded by *)
    m = before.match(/(^|[^*])\*([^*\s][^*\n]*)\*$/);
    if (m) {
      const el = document.createElement("em");
      el.textContent = m[2];
      return applyMatch(m.index + m[1].length, m[0].length - m[1].length, el);
    }

    // 6. Markdown image: ![alt](src)
    m = before.match(/!\[([^\]]*)\]\(([^)\s]+)\)$/);
    if (m) {
      const tpl = document.createElement("template");
      tpl.innerHTML = buildImageFigureHtml(m[2], m[1], doc.relPath);
      return applyMatch(m.index, m[0].length, tpl.content.firstElementChild, { isBlock: true });
    }

    // 7. Wikilink: [[target]]
    m = before.match(/(^|[^!])\[\[([^\]\n]+)\]\]$/);
    if (m) {
      const [rawT, rawA] = m[2].split("|", 2);
      const [tgt, hd] = (rawT || "").split("#", 2);
      const a = document.createElement("a");
      a.className = "wikilink";
      a.dataset.card = (tgt || "").trim();
      a.dataset.heading = (hd || "").trim();
      a.href = "javascript:void(0)";
      a.textContent = (rawA || "").trim() || (hd ? `${tgt.trim()} › ${hd.trim()}` : tgt.trim());
      return applyMatch(m.index + m[1].length, m[0].length - m[1].length, a);
    }

    // 8. Link: [label](url)
    m = before.match(/(^|[^!])\[([^\]]+)\]\(([^)\s]+)\)$/);
    if (m) {
      const href = m[3];
      const isExt = /^(?:https?:|mailto:)/i.test(href);
      const a = document.createElement("a");
      a.href = isExt ? href : (buildRawVolumeUrl(href, doc.relPath) || "javascript:void(0)");
      a.dataset.mdHref = href;
      if (isExt) {
        a.target = "_blank";
        a.rel = "noopener noreferrer";
      }
      a.textContent = m[2];
      return applyMatch(m.index + m[1].length, m[0].length - m[1].length, a);
    }

    return false;
  }

  // ================= Keyboard & Clipboard Handling on the Whole Canvas =================

  function getAdjacentStreamDoc(doc, dir) {
    const jst = ensureJournalState();
    if (jst.mode !== "stream" || doc.kind !== "journal") return null;
    const pos = jst.streamOrder.indexOf(doc.name);
    if (pos < 0) return null;
    const nextDate = jst.streamOrder[pos + dir];
    return nextDate ? (jst.docs.get(`journal:${nextDate}`) || null) : null;
  }

  function handleWysiwygKeyDown(e, editorEl, doc) {
    if (e.isComposing) return;
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount) return;
    const range = sel.getRangeAt(0);
    const codeBody = (range.startContainer.nodeType === 3 ? range.startContainer.parentElement : range.startContainer)?.closest?.(".jrn-code-body");

    // 1. Inside Fenced Code Block (.jrn-code-body)
    if (codeBody) {
      const codeCard = codeBody.closest(".jrn-code-card");

      // Cmd/Ctrl + A inside code block: 1st press selects code block, 2nd press selects whole document!
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "a") {
        const curSelected = sel.toString().replace(/\n$/, "");
        const allCode = String(codeBody.textContent || "").replace(/\n$/, "");
        if (allCode && curSelected !== allCode) {
          e.preventDefault();
          const r = document.createRange();
          const tn = codeBody.firstChild;
          if (tn && tn.nodeType === 3 && tn.nodeValue.endsWith("\n")) {
            r.setStart(tn, 0);
            r.setEnd(tn, tn.nodeValue.length - 1);
          } else {
            r.selectNodeContents(codeBody);
          }
          sel.removeAllRanges();
          sel.addRange(r);
          return;
        }
        // Otherwise let browser select the entire continuous document!
        return;
      }

      // Cmd/Ctrl + Enter or Shift + Enter: exit code block to paragraph below
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey || e.shiftKey)) {
        e.preventDefault();
        let nextEl = codeCard.nextElementSibling;
        if (!nextEl || nextEl.tagName !== "P") {
          nextEl = document.createElement("p");
          nextEl.innerHTML = "<br>";
          codeCard.after(nextEl);
        }
        placeCaretAtStart(nextEl);
        scheduleDocSave(doc);
        return;
      }

      // Plain Enter inside code block: insert literal \n (or exit if user typed closing ```)
      if (e.key === "Enter") {
        e.preventDefault();
        // Check if current line is a closing ``` typed out of habit
        const preR = document.createRange();
        preR.setStart(codeBody, 0);
        preR.setEnd(range.startContainer, range.startOffset);
        const beforeStr = preR.toString();
        const linesBefore = beforeStr.split("\n");
        const curLine = linesBefore[linesBefore.length - 1] || "";
        const postR = document.createRange();
        postR.setStart(range.endContainer, range.endOffset);
        postR.setEnd(codeBody, codeBody.childNodes.length);
        const afterStr = postR.toString().replace(/\n$/, "");

        if (/^ {0,3}(?:`{3,}|~{3,})\s*$/.test(curLine) && !afterStr) {
          const cleanCode = linesBefore.slice(0, -1).join("\n");
          codeBody.textContent = `${cleanCode}\n`;
          const p = document.createElement("p");
          p.innerHTML = "<br>";
          codeCard.after(p);
          placeCaretAtStart(p);
          scheduleDocSave(doc);
          return;
        }

        range.deleteContents();
        const nl = document.createTextNode("\n");
        range.insertNode(nl);
        range.setStartAfter(nl);
        range.collapse(true);
        sel.removeAllRanges();
        sel.addRange(range);
        codeBody.normalize();
        if (!String(codeBody.textContent || "").endsWith("\n")) {
          codeBody.appendChild(document.createTextNode("\n"));
        }
        scheduleDocSave(doc);
        return;
      }

      // Tab inside code block: insert 2 spaces
      if (e.key === "Tab") {
        e.preventDefault();
        range.deleteContents();
        const sp = document.createTextNode("  ");
        range.insertNode(sp);
        range.setStartAfter(sp);
        range.collapse(true);
        sel.removeAllRanges();
        sel.addRange(range);
        codeBody.normalize();
        scheduleDocSave(doc);
        return;
      }

      // Backspace on empty code block: unwrap back to normal paragraph
      if (e.key === "Backspace" && range.collapsed) {
        const rawCode = String(codeBody.textContent || "").replace(/\u200B/g, "").replace(/\n$/, "");
        if (!rawCode) {
          e.preventDefault();
          const p = document.createElement("p");
          p.innerHTML = "<br>";
          codeCard.replaceWith(p);
          placeCaretAtStart(p);
          scheduleDocSave(doc);
          return;
        }
      }

      // ArrowDown on last line of code block: step out to paragraph below
      if (e.key === "ArrowDown" && range.collapsed && !e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey) {
        const postR = document.createRange();
        postR.setStart(range.endContainer, range.endOffset);
        postR.setEnd(codeBody, codeBody.childNodes.length);
        if (!postR.toString().replace(/\n$/, "").includes("\n") && postR.toString().replace(/\n$/, "").length === 0) {
          e.preventDefault();
          let nextEl = codeCard.nextElementSibling;
          if (!nextEl) {
            nextEl = document.createElement("p");
            nextEl.innerHTML = "<br>";
            codeCard.after(nextEl);
          }
          placeCaretAtStart(nextEl);
          return;
        }
      }
      return;
    }

    const block = findEnclosingBlock(range.startContainer, editorEl);

    // 2. Step out of inline <code> / <a> with ArrowRight at right edge
    if (e.key === "ArrowRight" && range.collapsed && !e.shiftKey) {
      const inlineBox = (range.startContainer.nodeType === 3 ? range.startContainer.parentElement : range.startContainer)?.closest?.("code, a");
      if (inlineBox && editorEl.contains(inlineBox)) {
        const post = document.createRange();
        post.setStart(range.endContainer, range.endOffset);
        post.setEnd(inlineBox, inlineBox.childNodes.length);
        if (post.toString().length === 0) {
          e.preventDefault();
          if (!inlineBox.nextSibling || (inlineBox.nextSibling.nodeType === 3 && !inlineBox.nextSibling.nodeValue)) {
            inlineBox.after(document.createTextNode("\u200B"));
          }
          const nxt = inlineBox.nextSibling;
          const r = document.createRange();
          if (nxt.nodeType === 3) {
            r.setStart(nxt, nxt.nodeValue.startsWith("\u200B") ? 1 : 0);
          } else {
            r.setStartAfter(inlineBox);
          }
          r.collapse(true);
          sel.removeAllRanges();
          sel.addRange(r);
          return;
        }
      }
    }

    // 3. Inside Table Cell (<th> / <td>)
    if (block && (block.tagName === "TD" || block.tagName === "TH")) {
      const tableWrap = block.closest(".md-table-wrap") || block.closest("table");
      if (e.key === "Tab") {
        e.preventDefault();
        const cells = Array.from(tableWrap.querySelectorAll("th, td"));
        const idx = cells.indexOf(block);
        if (!e.shiftKey) {
          if (idx + 1 < cells.length) {
            placeCaretAtEnd(cells[idx + 1]);
          } else {
            const tbody = tableWrap.querySelector("tbody") || tableWrap.querySelector("table");
            const colCount = block.parentElement?.children?.length || 1;
            const tr = document.createElement("tr");
            tr.innerHTML = Array.from({ length: colCount }, () => "<td><br></td>").join("");
            tbody.appendChild(tr);
            placeCaretAtStart(tr.firstElementChild);
            scheduleDocSave(doc);
          }
        } else if (idx > 0) {
          placeCaretAtEnd(cells[idx - 1]);
        }
        return;
      }
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey || !e.shiftKey)) {
        e.preventDefault();
        if (e.metaKey || e.ctrlKey) {
          let nextEl = tableWrap.nextElementSibling;
          if (!nextEl || nextEl.tagName !== "P") {
            nextEl = document.createElement("p");
            nextEl.innerHTML = "<br>";
            tableWrap.after(nextEl);
          }
          placeCaretAtStart(nextEl);
        } else {
          const tr = block.parentElement;
          const colIdx = Array.from(tr.children).indexOf(block);
          const tbody = tableWrap.querySelector("tbody") || tableWrap.querySelector("table");
          let nextTr = tr.nextElementSibling;
          if (tr.parentElement.tagName === "THEAD") {
            nextTr = tbody.firstElementChild;
          }
          if (!nextTr) {
            nextTr = document.createElement("tr");
            nextTr.innerHTML = Array.from({ length: tr.children.length }, () => "<td><br></td>").join("");
            tbody.appendChild(nextTr);
            scheduleDocSave(doc);
          }
          placeCaretAtStart(nextTr.children[colIdx] || nextTr.firstElementChild);
        }
        return;
      }
    }

    // 4. Tab in Lists / Paragraphs
    if (e.key === "Tab") {
      e.preventDefault();
      range.deleteContents();
      const sp = document.createTextNode("  ");
      range.insertNode(sp);
      range.setStartAfter(sp);
      range.collapse(true);
      sel.removeAllRanges();
      sel.addRange(range);
      scheduleDocSave(doc);
      return;
    }

    // 5. Enter Key on Blocks (Code Fence / HR / Heading / List / Quote / Paragraph)
    if (e.key === "Enter" && !e.shiftKey && !e.metaKey && !e.ctrlKey) {
      if (!block) return;
      const tag = block.tagName.toUpperCase();
      const blockText = String(block.textContent || "").replace(/\u200B/g, "").replace(/\u00A0/g, " ");

      // 5a. ```lang + Enter -> Transform into live code block card!
      if (tag === "P" || tag === "DIV") {
        const fenceM = blockText.match(/^ {0,3}(?:`{3,}|~{3,})([A-Za-z0-9_+-]*)\s*$/);
        if (fenceM) {
          e.preventDefault();
          const tpl = document.createElement("template");
          tpl.innerHTML = buildCodeCardHtml(fenceM[1] || "", "");
          const card = tpl.content.firstElementChild;
          block.replaceWith(card);
          bindInteractiveWidgetsInEditor(editorEl, doc);
          placeCaretAtStart(card.querySelector(".jrn-code-body"));
          scheduleDocSave(doc);
          return;
        }

        // 5b. --- or *** + Enter -> Transform into horizontal divider!
        if (/^ {0,3}(?:-{3,}|\*{3,})\s*$/.test(blockText)) {
          e.preventDefault();
          const hr = document.createElement("hr");
          hr.dataset.mdBlock = "hr";
          hr.setAttribute("contenteditable", "false");
          const p = document.createElement("p");
          p.innerHTML = "<br>";
          block.replaceWith(hr);
          hr.after(p);
          placeCaretAtStart(p);
          scheduleDocSave(doc);
          return;
        }
      }

      // 5c. Inside Blockquote: Enter on empty line exits blockquote
      const bq = block.closest("blockquote");
      if (bq && (tag === "P" || tag === "DIV") && !blockText.trim() && !block.querySelector("img")) {
        e.preventDefault();
        const p = document.createElement("p");
        p.innerHTML = "<br>";
        bq.after(p);
        block.remove();
        if (!bq.children.length) bq.remove();
        placeCaretAtStart(p);
        scheduleDocSave(doc);
        return;
      }

      // 5d. Inside List Item (<li>): continue list or exit on empty item
      if (tag === "LI") {
        e.preventDefault();
        if (!range.collapsed) range.deleteContents();
        const listEl = block.parentElement;
        const isTask = block.classList.contains("jrn-task-li");
        const cleanTxt = blockText.trim();

        if (!cleanTxt && !block.querySelector("img")) {
          const p = document.createElement("p");
          p.innerHTML = "<br>";
          const nextItems = [];
          let sib = block.nextElementSibling;
          while (sib) {
            const nxt = sib.nextElementSibling;
            nextItems.push(sib);
            sib = nxt;
          }
          block.remove();
          listEl.after(p);
          if (nextItems.length) {
            const tailList = document.createElement(listEl.tagName.toLowerCase());
            nextItems.forEach((it) => tailList.appendChild(it));
            p.after(tailList);
          }
          if (!listEl.children.length) listEl.remove();
          placeCaretAtStart(p);
          scheduleDocSave(doc);
          return;
        }

        const postR = document.createRange();
        postR.setStart(range.endContainer, range.endOffset);
        postR.setEnd(block, block.childNodes.length);
        const afterFrag = postR.extractContents();
        if (!block.textContent.replace(/\u200B/g, "").trim() && !block.querySelector("br, img")) {
          block.appendChild(document.createElement("br"));
        }

        const newLi = document.createElement("li");
        if (isTask) {
          newLi.className = "jrn-task-li";
          newLi.dataset.checked = "0";
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.className = "jrn-task-cb";
          cb.setAttribute("contenteditable", "false");
          newLi.appendChild(cb);
        }
        newLi.appendChild(afterFrag);
        if (!newLi.textContent.replace(/\u200B/g, "").trim() && !newLi.querySelector("br, img")) {
          newLi.appendChild(document.createElement("br"));
        }
        block.after(newLi);
        placeCaretAtStart(newLi);
        scheduleDocSave(doc);
        return;
      }

      // 5e. Inside Heading (<h1>..<h6>) or Paragraph (<p>): clean split to <p>
      if (/^H[1-6]$/.test(tag) || tag === "P" || tag === "DIV") {
        e.preventDefault();
        if (!range.collapsed) range.deleteContents();
        if (/^H[1-6]$/.test(tag) && isCaretAtBlockStart(range, block) && blockText.trim()) {
          const pAbove = document.createElement("p");
          pAbove.innerHTML = "<br>";
          block.before(pAbove);
          placeCaretAtStart(pAbove);
          scheduleDocSave(doc);
          return;
        }
        const postR = document.createRange();
        postR.setStart(range.endContainer, range.endOffset);
        postR.setEnd(block, block.childNodes.length);
        const afterFrag = postR.extractContents();
        if (!block.childNodes.length || (!block.textContent.replace(/\u200B/g, "") && !block.querySelector("br, img"))) {
          block.innerHTML = "<br>";
        }
        const newP = document.createElement("p");
        newP.appendChild(afterFrag);
        if (!newP.childNodes.length || (!newP.textContent.replace(/\u200B/g, "") && !newP.querySelector("br, img"))) {
          newP.innerHTML = "<br>";
        }
        block.after(newP);
        placeCaretAtStart(newP);
        scheduleDocSave(doc);
        return;
      }
    }

    // 6. Backspace at Start of Heading / List / Quote / After Figure or HR
    if (e.key === "Backspace" && range.collapsed && block && isCaretAtBlockStart(range, block)) {
      const tag = block.tagName.toUpperCase();

      // Heading -> unwrap back to <p>
      if (/^H[1-6]$/.test(tag)) {
        e.preventDefault();
        const p = document.createElement("p");
        while (block.firstChild) p.appendChild(block.firstChild);
        if (!p.childNodes.length) p.innerHTML = "<br>";
        block.replaceWith(p);
        placeCaretAtStart(p);
        scheduleDocSave(doc);
        return;
      }

      // List item -> unwrap back to <p>
      if (tag === "LI") {
        e.preventDefault();
        const listEl = block.parentElement;
        block.querySelector(":scope > input.jrn-task-cb")?.remove();
        const p = document.createElement("p");
        while (block.firstChild) p.appendChild(block.firstChild);
        if (!p.childNodes.length) p.innerHTML = "<br>";

        if (!block.previousElementSibling) {
          listEl.before(p);
          block.remove();
          if (!listEl.children.length) listEl.remove();
        } else {
          const nextItems = [];
          let sib = block.nextElementSibling;
          while (sib) {
            const nxt = sib.nextElementSibling;
            nextItems.push(sib);
            sib = nxt;
          }
          block.remove();
          listEl.after(p);
          if (nextItems.length) {
            const tailList = document.createElement(listEl.tagName.toLowerCase());
            nextItems.forEach((it) => tailList.appendChild(it));
            p.after(tailList);
          }
        }
        placeCaretAtStart(p);
        scheduleDocSave(doc);
        return;
      }

      // First <p> in Blockquote -> unwrap out of blockquote
      const bq = block.closest("blockquote");
      if (bq && block === bq.firstElementChild) {
        e.preventDefault();
        bq.before(block);
        if (!bq.children.length) bq.remove();
        placeCaretAtStart(block);
        scheduleDocSave(doc);
        return;
      }

      // Delete preceding non-editable Figure / HR cleanly
      const prevEl = block.previousElementSibling;
      if (prevEl && (prevEl.dataset?.mdBlock === "image" || prevEl.tagName === "HR")) {
        e.preventDefault();
        const wasImg = prevEl.dataset?.mdBlock === "image";
        prevEl.remove();
        scheduleDocSave(doc, { immediate: wasImg }).then(() => {
          if (wasImg) cleanupUnusedDocAssets(doc);
        });
        return;
      }
    }

    // 7. Delete key right before non-editable Figure / HR
    if (e.key === "Delete" && range.collapsed && block && isCaretAtBlockEnd(range, block)) {
      const nextEl = block.nextElementSibling;
      if (nextEl && (nextEl.dataset?.mdBlock === "image" || nextEl.tagName === "HR")) {
        e.preventDefault();
        const wasImg = nextEl.dataset?.mdBlock === "image";
        nextEl.remove();
        scheduleDocSave(doc, { immediate: wasImg }).then(() => {
          if (wasImg) cleanupUnusedDocAssets(doc);
        });
        return;
      }
    }

    // 8. ArrowUp / ArrowDown across date dividers in continuous stream mode
    if (!e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey && range.collapsed) {
      const topChild = findTopLevelChild(range.startContainer, editorEl);
      if (e.key === "ArrowUp" && topChild === editorEl.firstElementChild && isCaretAtBlockStart(range, block || topChild)) {
        const newerDoc = getAdjacentStreamDoc(doc, -1);
        const newerEd = newerDoc ? getDocEditorElement(newerDoc.key) : null;
        if (newerEd) {
          e.preventDefault();
          newerEd.focus();
          placeCaretAtEnd(newerEd.lastElementChild || newerEd);
          syncActiveJournalToGlobalContext(newerDoc);
        }
      } else if (e.key === "ArrowDown" && topChild === editorEl.lastElementChild && isCaretAtBlockEnd(range, block || topChild)) {
        const olderDoc = getAdjacentStreamDoc(doc, 1);
        const olderEd = olderDoc ? getDocEditorElement(olderDoc.key) : null;
        if (olderEd) {
          e.preventDefault();
          olderEd.focus();
          placeCaretAtStart(olderEd.firstElementChild || olderEd);
          syncActiveJournalToGlobalContext(olderDoc);
        }
      }
    }
  }

  async function handleWysiwygPaste(e, editorEl, doc) {
    const files = Array.from(e.clipboardData?.items || [])
      .filter((it) => it.kind === "file")
      .map((it) => it.getAsFile())
      .filter(Boolean);
    if (files.length) {
      e.preventDefault();
      await uploadAndInsertAssets(doc, files);
      return;
    }

    const plain = String(e.clipboardData?.getData("text/plain") || "").replace(/\r\n/g, "\n");
    if (!plain) {
      if (e.clipboardData && e.clipboardData.types && e.clipboardData.types.length) {
        e.preventDefault();
      }
      return;
    }

    const sel = window.getSelection();
    if (!sel || !sel.rangeCount) return;
    const range = sel.getRangeAt(0);
    const codeBody = (range.startContainer.nodeType === 3 ? range.startContainer.parentElement : range.startContainer)?.closest?.(".jrn-code-body");

    // 1. Inside code block: always paste raw plain text without HTML/Markdown parsing
    if (codeBody) {
      e.preventDefault();
      range.deleteContents();
      const tn = document.createTextNode(plain);
      range.insertNode(tn);
      range.setStartAfter(tn);
      range.collapse(true);
      sel.removeAllRanges();
      sel.addRange(range);
      codeBody.normalize();
      if (!String(codeBody.textContent || "").endsWith("\n")) {
        codeBody.appendChild(document.createTextNode("\n"));
      }
      scheduleDocSave(doc);
      return;
    }

    // 2. Single-line plain text without block Markdown -> insert inline seamlessly
    const hasBlockSyntax = plain.includes("\n")
      || /^(?:#{1,6}\s+|[-*+]\s+|\d+\.\s+|>\s+|`{3,}|~{3,}|!\[|!\[\[)/.test(plain);
    if (!hasBlockSyntax) {
      e.preventDefault();
      const inlineHtml = renderInlineWysiwyg(plain, doc.relPath);
      if (inlineHtml === escapeHtml(plain)) {
        // Pure plain text: preserve native browser undo stack via insertText when supported
        if (!document.execCommand || !document.execCommand("insertText", false, plain)) {
          range.deleteContents();
          const tn = document.createTextNode(plain);
          range.insertNode(tn);
          range.setStartAfter(tn);
          range.collapse(true);
          sel.removeAllRanges();
          sel.addRange(range);
        }
      } else {
        range.deleteContents();
        const tpl = document.createElement("template");
        tpl.innerHTML = `${inlineHtml}\u200B`;
        const last = tpl.content.lastChild;
        range.insertNode(tpl.content);
        if (last) placeCaretAfterNode(last);
        bindInteractiveWidgetsInEditor(editorEl, doc);
      }
      scheduleDocSave(doc);
      return;
    }

    // 3. Multi-line text or Markdown blocks (code fences, headings, lists, tables, images) -> render right into WYSIWYG!
    e.preventDefault();
    const fragHtml = markdownToWysiwygHtml(plain, doc.relPath);
    insertHtmlFragmentIntoEditor(editorEl, doc, fragHtml);
    scheduleDocSave(doc);
  }

  function handleWysiwygCopyOrCut(e, editorEl, doc, { isCut = false } = {}) {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount || sel.isCollapsed) return;
    const range = sel.getRangeAt(0);
    if (!editorEl.contains(range.commonAncestorContainer)) return;

    // If copying strictly inside a single code block or single plain line without special widgets, let native text copy work
    const codeBody = (range.commonAncestorContainer.nodeType === 3 ? range.commonAncestorContainer.parentElement : range.commonAncestorContainer)?.closest?.(".jrn-code-body");
    if (codeBody) return;

    const frag = range.cloneContents();
    const hasRichElements = Boolean(frag.querySelector("h1,h2,h3,h4,h5,h6,pre,.jrn-code-card,figure,img,ul,ol,li,blockquote,table,code,strong,em,del,mark,a,hr"));
    if (!hasRichElements) return;

    const box = document.createElement("div");
    box.appendChild(frag);
    const md = wysiwygDomToMarkdown(box, "");
    if (md && e.clipboardData) {
      e.preventDefault();
      e.clipboardData.setData("text/plain", md);
      if (isCut) {
        range.deleteContents();
        ensureNonEmptyEditorDom(editorEl);
        scheduleDocSave(doc);
      }
    }
  }

  // ================= DOM Shell: Minimal Sidebar + Continuous Blank WYSIWYG Canvas =================

  function mountJournalShellIfNeeded() {
    const root = $("view-journal");
    if (!root || root.dataset.mounted === "1") return;
    const jst = ensureJournalState();
    root.dataset.mounted = "1";
    root.innerHTML = `
      <div id="jrn-layout" class="jrn-layout" style="--jrn-sidebar-w:${jst.sidebarWidth}px">
        <aside id="jrn-sidebar" class="jrn-sidebar"></aside>
        <div id="jrn-resizer" class="tree-resizer" role="separator" aria-orientation="vertical" title="拖拽调整宽度"></div>
        <div class="jrn-doc-pane">
          <div class="doc-toolbar jrn-doc-toolbar">
            <div class="row-gap" style="gap:8px;min-width:0;flex-wrap:nowrap">
              <span class="jrn-seal-ico">${ctx.viIconHtml ? ctx.viIconHtml("chronicle", 20) : "📓"}</span>
              <strong id="jrn-toolbar-title" style="font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">工作日志</strong>
              <span id="jrn-toolbar-status" class="muted-sm" style="font-size:12px;white-space:nowrap"></span>
            </div>
            <div class="row-gap" style="gap:6px;flex-wrap:nowrap;flex-shrink:0">
              <button type="button" id="btn-jrn-upload" class="btn btn-xs" title="插入图片或文件（支持直接 Cmd/Ctrl+V 粘贴截图或拖入文件）">📎 插图/附件</button>
              <button type="button" id="btn-jrn-open-dir" class="btn btn-xs" title="在系统文件管理器中打开文件夹">📂</button>
              <button type="button" id="btn-jrn-open-browser" class="btn btn-xs${_IS_STANDALONE_JOURNAL_BROWSER ? " hidden" : ""}" title="在系统默认浏览器中打开独立工作日志">🌐 用浏览器打开</button>
            </div>
          </div>
          <div id="jrn-paper-scroll" class="jrn-paper-scroll"></div>
        </div>
      </div>
    `;

    // Global screenshot paste when on Work Journal tab even before clicking into the canvas
    if (!_globalPasteBound) {
      _globalPasteBound = true;
      document.addEventListener("paste", async (e) => {
        if (state.activeNav !== "journal") return;
        const ae = document.activeElement;
        if (ae && (ae.tagName === "TEXTAREA" || ae.tagName === "INPUT" || ae.isContentEditable)) return;
        const files = Array.from(e.clipboardData?.items || [])
          .filter((it) => it.kind === "file")
          .map((it) => it.getAsFile())
          .filter(Boolean);
        if (!files.length) return;
        const st = ensureJournalState();
        const doc = st.docs.get(st.activeDocKey) || st.docs.get(`journal:${st.today}`);
        if (!doc) return;
        e.preventDefault();
        await uploadAndInsertAssets(doc, files);
      });
    }

    const resizer = $("jrn-resizer");
    const layout = $("jrn-layout");
    if (resizer && layout) {
      resizer.onpointerdown = (e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        const startX = e.clientX;
        const startW = ensureJournalState().sidebarWidth;
        const pid = e.pointerId;
        resizer.classList.add("dragging");
        document.body.classList.add("col-resizing");
        try { resizer.setPointerCapture(pid); } catch (_) {}
        const onMove = (ev) => {
          const w = Math.max(196, Math.min(360, startW + (ev.clientX - startX)));
          ensureJournalState().sidebarWidth = w;
          layout.style.setProperty("--jrn-sidebar-w", `${w}px`);
        };
        const cleanup = () => {
          resizer.classList.remove("dragging");
          document.body.classList.remove("col-resizing");
          try { resizer.releasePointerCapture(pid); } catch (_) {}
          resizer.removeEventListener("pointermove", onMove);
          resizer.removeEventListener("pointerup", cleanup);
          resizer.removeEventListener("pointercancel", cleanup);
          window.removeEventListener("blur", cleanup);
          try { localStorage.setItem(SIDEBAR_WIDTH_KEY, String(ensureJournalState().sidebarWidth)); } catch (_) {}
        };
        resizer.addEventListener("pointermove", onMove);
        resizer.addEventListener("pointerup", cleanup);
        resizer.addEventListener("pointercancel", cleanup);
        window.addEventListener("blur", cleanup);
      };
      resizer.ondblclick = () => {
        ensureJournalState().sidebarWidth = 236;
        layout.style.setProperty("--jrn-sidebar-w", "236px");
        try { localStorage.setItem(SIDEBAR_WIDTH_KEY, "236"); } catch (_) {}
      };
    }

    $("btn-jrn-upload")?.addEventListener("click", () => {
      const st = ensureJournalState();
      const doc = st.docs.get(st.activeDocKey) || st.docs.get(`journal:${st.today}`);
      if (doc) triggerHiddenFilePicker(doc);
    });

    $("btn-jrn-open-dir")?.addEventListener("click", async () => {
      const st = ensureJournalState();
      const doc = st.docs.get(st.activeDocKey);
      if (doc?.dirty) await flushDocSave(doc);
      const hasAnySaved = Boolean((st.allDates && st.allDates.length) || (st.pages && st.pages.length));
      const targetRel = doc?.exists ? doc.relPath : (hasAnySaved ? "工作日志" : "");
      let r = await apiPost("/api/volumes/open-location", { path: targetRel });
      if ((!r || !r.ok) && targetRel) {
        r = await apiPost("/api/volumes/open-location", { path: "" });
      }
      if (r && r.ok) showToast(r.opened ? `已打开：${r.rel_path || "数据卷"}` : (r.message || "已定位路径"));
      else showToast(r?.message || "打开文件夹失败");
    });

    $("btn-jrn-open-browser")?.addEventListener("click", async () => {
      const st = ensureJournalState();
      const doc = st.docs.get(st.activeDocKey);
      if (doc?.dirty) await flushDocSave(doc);
      const jKind = (st.mode === "page" && st.activePageName) ? "page" : "journal";
      const jName = jKind === "page" ? st.activePageName : (doc?.kind === "journal" ? doc.name : st.today);
      const r = await apiPost("/api/volumes/open-in-browser", {
        mode: "journal",
        kind: jKind,
        name: jName,
        path: `__journal__/${jKind}/${jName}`,
      });
      if (r && r.ok) {
        if (!r.opened && r.url) {
          window.open(r.url, "_blank", "noopener,noreferrer");
        }
        showToast(r.opened ? "已在系统浏览器中打开工作日志" : (r.message || "已打开浏览器标签页"), 2400);
      } else {
        showToast(r?.message || "浏览器打开失败", 3200);
      }
    });
  }

  function buildDocSectionElement(doc) {
    const sec = document.createElement("section");
    sec.className = `jrn-doc-section ${doc.isToday ? "is-today" : ""} ${doc.kind === "page" ? "is-page" : ""}`;
    sec.dataset.jrnSection = doc.key;

    sec.ondragover = (e) => {
      if (e.dataTransfer?.types?.includes("Files")) {
        e.preventDefault();
        sec.classList.add("is-drop-target");
      }
    };
    sec.ondragleave = (e) => {
      if (!sec.contains(e.relatedTarget)) sec.classList.remove("is-drop-target");
    };
    sec.ondrop = async (e) => {
      sec.classList.remove("is-drop-target");
      if (e.dataTransfer?.files?.length) {
        e.preventDefault();
        await uploadAndInsertAssets(doc, e.dataTransfer.files);
      }
    };

    // Date header in continuous daily stream: emoji + enlarged date label, zero horizontal divider line
    if (doc.kind === "journal") {
      const divider = document.createElement("div");
      divider.className = "jrn-date-divider";
      const dateLabel = `${doc.name}${doc.weekday ? ` · ${doc.weekday}` : ""}`;
      divider.innerHTML = `
        <span class="jrn-divider-ico" aria-hidden="true">📅</span>
        <span class="jrn-divider-title">${escapeHtml(dateLabel)}</span>
        ${doc.isToday ? `<span class="jrn-divider-today">今天</span>` : ""}
      `;
      sec.appendChild(divider);
    }

    // Single Whole-Document Continuous WYSIWYG Canvas (Zero per-line splitting!)
    const editorEl = document.createElement("div");
    editorEl.className = `jrn-wysiwyg-editor md-reader ${doc.isToday ? "is-today" : ""} ${doc.kind === "page" ? "is-full-page" : ""}`;
    editorEl.setAttribute("contenteditable", "true");
    editorEl.setAttribute("spellcheck", "false");
    editorEl.dataset.jrnEditor = doc.key;
    if (doc.isToday || doc.kind === "page") {
      editorEl.dataset.placeholder = "输入文字、粘贴指令或 Cmd/Ctrl+V 粘贴截图…";
    }
    editorEl.innerHTML = markdownToWysiwygHtml(doc.markdown, doc.relPath);
    updateEditorEmptyAttr(editorEl);
    bindInteractiveWidgetsInEditor(editorEl, doc);

    let composing = false;
    editorEl.addEventListener("compositionstart", () => { composing = true; });
    editorEl.addEventListener("compositionend", () => {
      composing = false;
      tryLiveBlockTransform(editorEl, doc);
      tryLiveInlineTransform(editorEl, doc);
      ensureNonEmptyEditorDom(editorEl);
      scheduleDocSave(doc);
    });

    editorEl.addEventListener("focus", () => {
      syncActiveJournalToGlobalContext(doc);
    });

    editorEl.addEventListener("input", (ev) => {
      if (composing || ev.isComposing) {
        updateEditorEmptyAttr(editorEl);
        return;
      }
      if (!tryLiveBlockTransform(editorEl, doc)) {
        tryLiveInlineTransform(editorEl, doc);
      }
      ensureNonEmptyEditorDom(editorEl);
      scheduleDocSave(doc);
    });

    editorEl.addEventListener("keydown", (ev) => handleWysiwygKeyDown(ev, editorEl, doc));
    editorEl.addEventListener("paste", (ev) => handleWysiwygPaste(ev, editorEl, doc));
    editorEl.addEventListener("copy", (ev) => handleWysiwygCopyOrCut(ev, editorEl, doc, { isCut: false }));
    editorEl.addEventListener("cut", (ev) => handleWysiwygCopyOrCut(ev, editorEl, doc, { isCut: true }));

    editorEl.addEventListener("change", (ev) => {
      const cb = ev.target?.closest?.("input.jrn-task-cb");
      if (cb) {
        const li = cb.closest("li");
        if (li) {
          li.dataset.checked = cb.checked ? "1" : "0";
          li.dataset.taskMarker = cb.checked ? "x" : " ";
          li.classList.toggle("is-completed", cb.checked);
        }
        scheduleDocSave(doc, { immediate: true });
      }
    });

    editorEl.addEventListener("click", (ev) => {
      // 1. Wikilink click
      const wl = ev.target.closest("a.wikilink");
      if (wl) {
        ev.preventDefault();
        handleJournalCardOpen(wl.dataset.card || "", wl.dataset.heading || "");
        return;
      }
      // 2. Attachment or external link click
      const link = ev.target.closest("a[data-md-href]");
      if (link) {
        const mdHref = link.dataset.mdHref || "";
        const isAsset = !/^(?:https?:|mailto:)/i.test(mdHref);
        if (isAsset || ev.metaKey || ev.ctrlKey) {
          ev.preventDefault();
          if (isAsset) {
            const rp = resolveRelativeToDoc(mdHref, doc.relPath);
            if (rp.startsWith("工作日志/assets/")) openAssetLightbox(rp);
            else if (rp) handleWikilinkClick(rp, "");
          } else {
            window.open(link.href, "_blank", "noopener,noreferrer");
          }
          return;
        }
      }
      // 3. Clicking blank padding below a trailing code block / image / table appends an editable paragraph
      if (ev.target === editorEl && editorEl.lastElementChild) {
        const last = editorEl.lastElementChild;
        const rect = last.getBoundingClientRect();
        if (ev.clientY > rect.bottom + 4) {
          if (last.tagName === "P" && !String(last.textContent || "").replace(/\u200B/g, "").trim()) {
            placeCaretAtStart(last);
          } else {
            const p = document.createElement("p");
            p.innerHTML = "<br>";
            editorEl.appendChild(p);
            placeCaretAtStart(p);
          }
        } else if (ev.clientY < editorEl.firstElementChild.getBoundingClientRect().top - 2) {
          const first = editorEl.firstElementChild;
          if (first.tagName !== "P") {
            const p = document.createElement("p");
            p.innerHTML = "<br>";
            editorEl.prepend(p);
            placeCaretAtStart(p);
          }
        }
      }
    });

    editorEl.addEventListener("blur", () => {
      if (doc.dirty) flushDocSave(doc);
    });

    sec.appendChild(editorEl);
    return sec;
  }

  function renderJournalDocumentPane({ preserveScroll = false } = {}) {
    const scrollEl = $("jrn-paper-scroll");
    if (!scrollEl) return;
    const jst = ensureJournalState();
    const prevTop = preserveScroll ? scrollEl.scrollTop : 0;

    const sheet = document.createElement("div");
    sheet.className = "jrn-paper-sheet";

    if (jst.mode === "page" && jst.activePageName) {
      const doc = jst.docs.get(`page:${jst.activePageName}`);
      if (doc) sheet.appendChild(buildDocSectionElement(doc));
    } else {
      for (const dt of jst.streamOrder) {
        const doc = jst.docs.get(`journal:${dt}`);
        if (doc) sheet.appendChild(buildDocSectionElement(doc));
      }
      if (jst.hasMore) {
        const moreRow = document.createElement("div");
        moreRow.className = "jrn-more-row";
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-sm";
        btn.textContent = "加载更早记录";
        btn.onclick = () => loadMoreJournalDays();
        moreRow.appendChild(btn);
        sheet.appendChild(moreRow);
      }
    }

    scrollEl.replaceChildren(sheet);
    if (preserveScroll) scrollEl.scrollTop = prevTop;
    updateToolbarStatusDom();
  }

  // ================= Left Sidebar: Search + Calendar + Uncompleted Tasks + Topic Docs =================

  async function runJournalSidebarSearch(query) {
    const jst = ensureJournalState();
    jst.searchQuery = String(query || "");
    const q = jst.searchQuery.trim();
    const seq = ++_journalSearchSeq;
    if (!q) {
      jst.searchResults = null;
      renderJournalSidebar();
      return;
    }
    const r = await apiGet(`/api/journal/search?q=${encodeURIComponent(q)}`);
    if (seq !== _journalSearchSeq) return;
    if (r && r.ok) {
      jst.searchResults = r.results || [];
      renderJournalSidebar();
    }
  }

  function buildMiniCalendarHtml(jst, activeDate, isStream) {
    const year = Number(jst.calYear) || new Date().getFullYear();
    const month = Number(jst.calMonth) || (new Date().getMonth() + 1);
    const entrySet = new Set(jst.allDates || []);
    const todoSet = new Set(jst.datesWithTodos || []);
    const pad = (n) => String(n).padStart(2, "0");
    const fmtYmd = (dt) => `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}`;

    const firstDay = new Date(year, month - 1, 1);
    const leadOffset = (firstDay.getDay() + 6) % 7; // Monday = 0 .. Sunday = 6
    const daysInMonth = new Date(year, month, 0).getDate();
    const totalCells = Math.ceil((leadOffset + daysInMonth) / 7) * 7;

    const cells = [];
    for (let idx = 0; idx < totalCells; idx++) {
      const dt = new Date(year, month - 1, 1 - leadOffset + idx);
      const ds = fmtYmd(dt);
      const inMonth = (dt.getMonth() + 1) === month;
      const isToday = ds === jst.today;
      const isSel = isStream && activeDate === ds;
      const hasEntry = entrySet.has(ds);
      const hasTodo = todoSet.has(ds);
      const cls = [
        "jrn-cal-day",
        inMonth ? "" : "is-outside",
        isToday ? "is-today" : "",
        isSel ? "is-selected" : "",
        hasEntry ? "has-entry" : "",
        hasTodo ? "has-todo" : "",
      ].filter(Boolean).join(" ");
      const dots = (hasEntry || hasTodo)
        ? `<span class="jrn-cal-dots">${hasEntry ? '<i class="jrn-cal-dot entry"></i>' : ""}${hasTodo ? '<i class="jrn-cal-dot todo"></i>' : ""}</span>`
        : '<span class="jrn-cal-dots"></span>';
      const tipParts = [ds];
      if (isToday) tipParts.push("今天");
      if (hasEntry) tipParts.push("有日志");
      if (hasTodo) tipParts.push("有待办");
      cells.push(
        `<button type="button" class="${cls}" data-cal-date="${ds}" title="${tipParts.join(" · ")}">` +
        `<span class="jrn-cal-num">${dt.getDate()}</span>${dots}` +
        `</button>`
      );
    }

    return `
      <div class="jrn-side-sec">
        <div class="jrn-side-head">
          <span>日历</span>
          <div class="jrn-cal-ctrl">
            <button type="button" class="jrn-cal-nav-btn" data-cal-shift="-1" title="上个月">‹</button>
            <span class="jrn-cal-ym">${year}年${pad(month)}月</span>
            <button type="button" class="jrn-cal-nav-btn" data-cal-shift="1" title="下个月">›</button>
            <button type="button" class="jrn-cal-today-btn" data-cal-today="1" title="回到今天">今</button>
          </div>
        </div>
        <div class="jrn-cal-card">
          <div class="jrn-cal-weekdays"><span>一</span><span>二</span><span>三</span><span>四</span><span>五</span><span>六</span><span>日</span></div>
          <div class="jrn-cal-grid">${cells.join("")}</div>
        </div>
      </div>
    `;
  }

  async function toggleSidebarTodoItem(todo) {
    if (!todo) return;
    const jst = ensureJournalState();
    const docKey = `${todo.source_kind}:${todo.source_name}`;
    const openDoc = jst.docs.get(docKey);
    if (openDoc && openDoc.dirty) {
      await flushDocSave(openDoc);
    }
    const r = await apiPost("/api/journal/todo-action", {
      action: "toggle",
      source_kind: todo.source_kind,
      source_name: todo.source_name,
      line_index: todo.line_index,
      today: jst.today,
    });
    if (!r || !r.ok) {
      showToast(r?.message || "更新任务状态失败", 2400);
      await refreshJournalSidebarMeta();
      return;
    }
    if (openDoc) {
      const pg = await apiGet(`/api/journal/page?kind=${encodeURIComponent(todo.source_kind)}&name=${encodeURIComponent(todo.source_name)}`);
      if (pg && pg.ok) {
        const updated = upsertDocRecord(pg, todo.source_kind);
        const ed = getDocEditorElement(docKey);
        if (ed) {
          ed.innerHTML = markdownToWysiwygHtml(updated.markdown, updated.relPath);
          updateEditorEmptyAttr(ed);
          bindInteractiveWidgetsInEditor(ed, updated);
        }
      }
    }
    await refreshJournalSidebarMeta();
  }

  async function jumpToSidebarTodoItem(todo) {
    if (!todo) return;
    await openJournalTarget(todo.source_name, { kind: todo.source_kind });
    requestAnimationFrame(() => {
      const docKey = `${todo.source_kind}:${todo.source_name}`;
      const ed = getDocEditorElement(docKey);
      if (!ed) return;
      const needle = String(todo.text || "").trim();
      const items = Array.from(ed.querySelectorAll("li.jrn-task-li"));
      const hit = items.find((li) => needle && String(li.textContent || "").trim() === needle)
        || items.find((li) => needle && String(li.textContent || "").includes(needle.slice(0, 24)));
      if (hit) hit.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  }

  function renderJournalSidebar() {
    const sb = $("jrn-sidebar");
    if (!sb) return;
    const jst = ensureJournalState();
    const isStream = jst.mode === "stream";
    const activeDate = isStream && jst.activeDocKey?.startsWith("journal:") ? jst.activeDocKey.slice(8) : "";

    const calendarHtml = buildMiniCalendarHtml(jst, activeDate, isStream);

    const todosList = Array.isArray(jst.todos) ? jst.todos : [];
    const totalOpenTodos = Number(jst.todoCounts?.total_open ?? todosList.length) || 0;
    const todosHtml = todosList.length
      ? `<div class="jrn-todos-list">${todosList.map((td, idx) => {
          const srcLabel = td.source_kind === "journal"
            ? (td.source_name === jst.today ? "今天" : td.source_name.slice(5))
            : td.source_name;
          return `
            <div class="jrn-side-todo-item" data-todo-idx="${idx}">
              <input type="checkbox" class="jrn-side-todo-cb" data-todo-check="${idx}" title="标记完成" />
              <button type="button" class="jrn-side-todo-btn" data-todo-jump="${idx}" title="点击跳转到 ${escapeHtml(td.source_name)}">
                <span class="jrn-side-todo-txt">${escapeHtml(td.text || "待办事项")}</span>
                <span class="jrn-side-todo-src">${escapeHtml(srcLabel)}</span>
              </button>
            </div>
          `;
        }).join("")}</div>`
      : `<div class="jrn-side-empty">暂无待完成任务</div>`;

    const pagesHtml = (jst.pages || []).length
      ? (jst.pages || []).map((p) => `
          <div class="jrn-page-item-wrap ${jst.mode === "page" && jst.activePageName === p.name ? "active" : ""}">
            <button type="button" class="jrn-page-row" data-open-page="${escapeHtml(p.name)}">
              <span class="jrn-page-nm">📄 ${escapeHtml(p.name)}</span>
              ${p.todo_open_count > 0 ? `<span class="jrn-page-todo-cnt">${p.todo_open_count}</span>` : ""}
            </button>
            <button type="button" class="jrn-page-del" data-del-page="${escapeHtml(p.name)}" title="删除主题文档">✕</button>
          </div>
        `).join("")
      : `<div class="jrn-side-empty">暂无主题文档</div>`;

    const searchResHtml = Array.isArray(jst.searchResults)
      ? `
        <div class="jrn-side-sec">
          <div class="jrn-side-head">
            <span>搜索 (${jst.searchResults.length})</span>
            <button type="button" class="jrn-link-btn" data-clear-search="1">清除</button>
          </div>
          ${jst.searchResults.length
            ? jst.searchResults.map((r) => `
                <button type="button" class="jrn-search-hit" data-hit-kind="${escapeHtml(r.kind)}" data-hit-name="${escapeHtml(r.name)}">
                  <div class="jrn-search-hit-title">${r.kind === "journal" ? "📅" : "📄"} ${escapeHtml(r.name)}</div>
                  <div class="jrn-search-hit-snip">${escapeHtml((r.snippets || [])[0] || "")}</div>
                </button>
              `).join("")
            : `<div class="jrn-side-empty">无匹配结果</div>`}
        </div>
      `
      : "";

    sb.innerHTML = `
      <div class="jrn-side-top">
        <input id="jrn-search-input" type="search" class="input jrn-search-inp" placeholder="搜索…" value="${escapeHtml(jst.searchQuery)}" />
      </div>
      <div class="jrn-side-scroll">
        ${searchResHtml}
        <div class="jrn-side-sec">
          <button type="button" id="btn-jrn-stream" class="jrn-stream-nav-btn ${isStream ? "active" : ""}">
            <span class="row-gap" style="gap:6px">${ctx.viIconHtml ? ctx.viIconHtml("chronicle", 16) : "📅"} <span>工作日志</span></span>
            <span class="muted-sm" style="font-size:11px">按日连续</span>
          </button>
        </div>
        ${calendarHtml}
        <div class="jrn-side-sec">
          <div class="jrn-side-head">
            <span>待完成任务</span>
            ${totalOpenTodos > 0 ? `<span class="jrn-side-badge">${totalOpenTodos}</span>` : ""}
          </div>
          ${todosHtml}
        </div>
        <div class="jrn-side-sec">
          <div class="jrn-side-head">
            <span>主题文档</span>
            <button type="button" id="btn-jrn-new-page" class="jrn-new-doc-btn" title="新建主题文档">＋ 新建</button>
          </div>
          <div class="jrn-pages-list">${pagesHtml}</div>
        </div>
      </div>
    `;

    const sInp = $("jrn-search-input");
    if (sInp) {
      sInp.oninput = (e) => {
        jst.searchQuery = e.target.value;
        if (_searchTimer) clearTimeout(_searchTimer);
        _searchTimer = setTimeout(() => runJournalSidebarSearch(jst.searchQuery), 200);
      };
    }
    sb.querySelector("[data-clear-search]")?.addEventListener("click", () => runJournalSidebarSearch(""));

    $("btn-jrn-stream")?.addEventListener("click", () => {
      const today = localTodayStr();
      const [ty, tm] = today.split("-").map(Number);
      if (ty && tm) { jst.calYear = ty; jst.calMonth = tm; }
      jst.mode = "stream";
      jst.activePageName = "";
      loadWorkJournal({ focusDate: today });
    });

    sb.querySelectorAll("[data-cal-shift]").forEach((btn) => {
      btn.onclick = () => {
        const delta = Number(btn.dataset.calShift || 0);
        const dt = new Date(jst.calYear, (jst.calMonth - 1) + delta, 1);
        jst.calYear = dt.getFullYear();
        jst.calMonth = dt.getMonth() + 1;
        renderJournalSidebar();
      };
    });

    sb.querySelector("[data-cal-today]")?.addEventListener("click", () => {
      const today = localTodayStr();
      const [ty, tm] = today.split("-").map(Number);
      if (ty && tm) { jst.calYear = ty; jst.calMonth = tm; }
      openJournalTarget(today, { kind: "journal" });
    });

    sb.querySelectorAll("[data-cal-date]").forEach((btn) => {
      btn.onclick = () => {
        const ds = btn.dataset.calDate;
        if (ds) openJournalTarget(ds, { kind: "journal" });
      };
    });

    sb.querySelectorAll("[data-todo-check]").forEach((cb) => {
      cb.onchange = () => {
        const idx = Number(cb.dataset.todoCheck);
        if (todosList[idx]) {
          cb.disabled = true;
          toggleSidebarTodoItem(todosList[idx]);
        }
      };
    });

    sb.querySelectorAll("[data-todo-jump]").forEach((btn) => {
      btn.onclick = () => {
        const idx = Number(btn.dataset.todoJump);
        if (todosList[idx]) jumpToSidebarTodoItem(todosList[idx]);
      };
    });

    $("btn-jrn-new-page")?.addEventListener("click", async () => {
      const nm = await uiPrompt({
        title: "新建主题文档",
        description: "空白笔记（边写边实时渲染，可直接粘贴指令与截图；内容清空自动删档）",
        defaultValue: "",
        placeholder: "输入主题文档名称",
        confirmText: "创建",
      });
      if (nm && nm.trim()) openJournalPage(nm.trim());
    });

    sb.querySelectorAll("[data-open-page]").forEach((btn) => {
      btn.onclick = () => openJournalPage(btn.dataset.openPage);
    });

    sb.querySelectorAll("[data-del-page]").forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        deleteTempPage(btn.dataset.delPage);
      };
    });

    sb.querySelectorAll("[data-hit-name]").forEach((btn) => {
      btn.onclick = () => openJournalTarget(btn.dataset.hitName, { kind: btn.dataset.hitKind });
    });
  }

  async function handleJournalExternalChange(evData = {}) {
    const jst = ensureJournalState();
    const forceNotify = Boolean(evData?.force_notify);
    for (const doc of jst.docs.values()) {
      if (doc.dirty || doc.saving) {
        if (forceNotify) showToast("副驾已更新该工作日志，当前编辑框有未保存改动，请保存或刷新核对", 3600);
        return;
      }
    }
    // Never clobber the active contenteditable canvas while the user is focused inside it (unless clean & Copilot turn just finished)
    if (!forceNotify && document.activeElement?.closest?.(".jrn-wysiwyg-editor")) return;
    const rp = String(evData?.rel_path || "");
    const incomingSha = String(evData?.sha16 || "");
    if (rp && incomingSha) {
      for (const doc of jst.docs.values()) {
        if (doc.relPath === rp && doc.sha16 === incomingSha) return;
      }
    }
    if (state.activeNav === "journal") {
      if (rp) {
        for (const [k, d] of jst.docs.entries()) {
          if (d.relPath === rp) jst.docs.delete(k);
        }
      }
      await loadWorkJournal({ silent: true });
    }
  }

  const _api = {
    ensureJournalState,
    handleJournalCardOpen,
    handleJournalExternalChange,
    hydrateJournalBadgeSilent,
    isMarkdownSemanticallyEmpty,
    joinLiveBlocksToMarkdown,
    loadWorkJournal,
    markdownToWysiwygHtml,
    openJournalPage,
    openJournalTarget,
    parseMarkdownToAst,
    renderJournalDocumentPane,
    renderJournalMainStage: renderJournalDocumentPane,
    renderJournalSidebar,
    serializeAstToMarkdown,
    splitMarkdownIntoLiveBlocks,
    wysiwygDomToMarkdown,
  };
  Object.assign(ctx, _api);
  ctx["_ready_work_journal"] = true;
  return _api;
}
