// ============================================================================
// Gewu WebOS — Offline Rich Markdown Rendering Engine
// Zero External CDN · Callouts · Wikilinks · Embeds · Highlights · Tags ·
// Extended Tasks · Footnotes · Offline LaTeX Math · Offline Mermaid SVG · Code
// ============================================================================

let _mermaidUid = 0;

export function escapeHtml(s) {
  return String(s || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export async function copyTextSafe(txt) {
  const s = String(txt || "");
  if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(s);
      return true;
    } catch (_) {
      // Fall through to execCommand fallback on HTTP LAN origins
    }
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = s;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.top = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return Boolean(ok);
  } catch (_) {
    return false;
  }
}

function slugHeading(txt) {
  return String(txt || "")
    .trim()
    .toLowerCase()
    .replace(/[^\w\u4e00-\u9fa5\s-]/g, "")
    .replace(/\s+/g, "-");
}

// ================= 1. Frontmatter Properties Parser =================

export function parseMarkdownFrontmatter(raw) {
  const text = String(raw || "").replace(/\r\n/g, "\n");
  if (!text.startsWith("---\n")) return { meta: {}, order: [], body: text };
  let end = text.indexOf("\n---\n", 4);
  let bodyStart = end + 5;
  if (end < 0 && text.endsWith("\n---")) {
    end = text.length - 4;
    bodyStart = text.length;
  }
  if (end < 0) return { meta: {}, order: [], body: text };
  const fmText = text.slice(4, end);
  const body = text.slice(bodyStart);
  const meta = {};
  const order = [];
  const lines = fmText.split("\n");
  let curKey = "";

  const cleanScalar = (v) => {
    const s = String(v || "").trim();
    if ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
      return s.slice(1, -1);
    }
    return s;
  };

  for (let i = 0; i < lines.length; i++) {
    const ln = lines[i];
    if (!ln.trim() || ln.trim().startsWith("#")) continue;
    const listM = ln.match(/^\s+-\s+(.*)$/);
    if (listM && curKey) {
      if (!Array.isArray(meta[curKey])) meta[curKey] = meta[curKey] ? [meta[curKey]] : [];
      const item = cleanScalar(listM[1]);
      if (item) meta[curKey].push(item);
      continue;
    }
    const kv = ln.match(/^([A-Za-z0-9_\u4e00-\u9fa5-]+)\s*:\s*(.*)$/);
    if (kv) {
      curKey = kv[1].trim();
      const rhs = kv[2].trim();
      if (!order.includes(curKey)) order.push(curKey);
      if (!rhs) {
        meta[curKey] = [];
      } else if (rhs.startsWith("[") && rhs.endsWith("]")) {
        const inner = rhs.slice(1, -1).trim();
        meta[curKey] = inner ? inner.split(",").map((x) => cleanScalar(x)).filter(Boolean) : [];
      } else {
        meta[curKey] = cleanScalar(rhs);
      }
    }
  }
  return { meta, order, body };
}

// ================= 2. Offline LaTeX Math Renderer ($...$ & $$...$$) =================

const TEX_SYMBOLS = {
  alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ϵ", varepsilon: "ε",
  zeta: "ζ", eta: "η", theta: "θ", vartheta: "ϑ", iota: "ι", kappa: "κ",
  lambda: "λ", mu: "μ", nu: "ν", xi: "ξ", pi: "π", varpi: "ϖ", rho: "ρ",
  sigma: "σ", varsigma: "ς", tau: "τ", upsilon: "υ", phi: "ϕ", varphi: "φ",
  chi: "χ", psi: "ψ", omega: "ω",
  Gamma: "Γ", Delta: "Δ", Theta: "Θ", Lambda: "Λ", Xi: "Ξ", Pi: "Π",
  Sigma: "Σ", Upsilon: "Υ", Phi: "Φ", Psi: "Ψ", Omega: "Ω",
  times: "×", cdot: "·", div: "÷", pm: "±", mp: "∓", ast: "∗", star: "⋆",
  circ: "∘", bullet: "•", oplus: "⊕", otimes: "⊗",
  le: "≤", leq: "≤", ge: "≥", geq: "≥", ne: "≠", neq: "≠", approx: "≈",
  equiv: "≡", sim: "∼", simeq: "≃", cong: "≅", propto: "∝", ll: "≪", gg: "≫",
  in: "∈", notin: "∉", ni: "∋", subset: "⊂", subseteq: "⊆", supset: "⊃", supseteq: "⊇",
  cup: "∪", cap: "∩", setminus: "∖", emptyset: "∅", varnothing: "∅",
  forall: "∀", exists: "∃", nexists: "∄", neg: "¬", lnot: "¬", land: "∧", lor: "∨",
  to: "→", rightarrow: "→", leftarrow: "←", leftrightarrow: "↔",
  Rightarrow: "⇒", Leftarrow: "⇐", Leftrightarrow: "⇔", implies: "⟹", iff: "⟺",
  mapsto: "↦", uparrow: "↑", downarrow: "↓",
  infty: "∞", partial: "∂", nabla: "∇", aleph: "ℵ", ell: "ℓ", hbar: "ℏ",
  sum: "∑", prod: "∏", coprod: "∐", int: "∫", iint: "∬", iiint: "∭", oint: "∮",
  bigcup: "⋃", bigcap: "⋂", bigoplus: "⨁", bigotimes: "⨂",
  cdots: "⋯", ldots: "…", dots: "…", vdots: "⋮", ddots: "⋱",
  angle: "∠", perp: "⊥", parallel: "∥", triangle: "△", square: "□",
  langle: "⟨", rangle: "⟩", lfloor: "⌊", rfloor: "⌋", lceil: "⌈", rceil: "⌉",
  quad: "\u2001", qquad: "\u2001\u2001", ",": "\u2009", ";": "\u2005", ":": "\u2005", "!": "",
  "{": "{", "}": "}", "%": "%", "$": "$", "&": "&", "#": "#", "_": "_",
};

const TEX_BB = { R: "ℝ", N: "ℕ", Z: "ℤ", Q: "ℚ", C: "ℂ", E: "𝔼", P: "ℙ", F: "𝔽", H: "ℍ", K: "𝕂" };
const TEX_FUNCS = new Set(["sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "log", "ln", "exp", "lim", "limsup", "liminf", "sup", "inf", "max", "min", "arg", "det", "dim", "gcd", "ker", "Pr", "hom", "deg", "mod"]);

function parseTexGroup(str, idx) {
  while (idx < str.length && str[idx] === " ") idx++;
  if (idx >= str.length) return { content: "", next: idx };
  if (str[idx] === "{") {
    let depth = 1, j = idx + 1;
    while (j < str.length && depth > 0) {
      if (str[j] === "\\" && j + 1 < str.length) { j += 2; continue; }
      if (str[j] === "{") depth++;
      else if (str[j] === "}") depth--;
      j++;
    }
    return { content: str.slice(idx + 1, depth === 0 ? j - 1 : j), next: j };
  }
  if (str[idx] === "\\") {
    const m = str.slice(idx).match(/^\\(?:[A-Za-z]+|.)/);
    if (m) return { content: m[0], next: idx + m[0].length };
  }
  return { content: str[idx], next: idx + 1 };
}

function renderTexFragment(src, depth = 0) {
  const s = String(src || "").trim();
  if (depth > 28) return escapeHtml(s);
  let out = "";
  let i = 0;

  while (i < s.length) {
    // Environments: matrix, pmatrix, bmatrix, vmatrix, cases, aligned, align
    if (s.startsWith("\\begin{", i)) {
      const mEnv = s.slice(i).match(/^\\begin\{([a-zA-Z*]+)\}([\s\S]*?)\\end\{\1\}/);
      if (mEnv) {
        const envName = mEnv[1].replace(/\*$/, "");
        const inner = mEnv[2].trim();
        const rows = inner.split(/\\\\/).map((r) => r.trim()).filter(Boolean);
        const rowsHtml = rows.map((r) => {
          const cells = r.split("&").map((c) => `<span class="math-cell">${renderTexFragment(c, depth + 1)}</span>`).join("");
          return `<span class="math-row">${cells}</span>`;
        }).join("");
        let lDel = "", rDel = "";
        if (envName === "pmatrix") { lDel = "("; rDel = ")"; }
        else if (envName === "bmatrix") { lDel = "["; rDel = "]"; }
        else if (envName === "Bmatrix") { lDel = "{"; rDel = "}"; }
        else if (envName === "vmatrix") { lDel = "|"; rDel = "|"; }
        else if (envName === "cases") { lDel = "{"; rDel = ""; }
        out += `<span class="math-matrix-wrap">${lDel ? `<span class="math-delim">${lDel}</span>` : ""}<span class="math-matrix ${envName === "cases" ? "is-cases" : ""}">${rowsHtml}</span>${rDel ? `<span class="math-delim">${rDel}</span>` : ""}</span>`;
        i += mEnv[0].length;
        continue;
      }
    }

    const ch = s[i];
    if (ch === "\\") {
      if (s[i + 1] === "\\") { out += "<br/>"; i += 2; continue; }
      const cmdM = s.slice(i + 1).match(/^([A-Za-z]+|.)/);
      if (!cmdM) { i++; continue; }
      const cmd = cmdM[1];
      i += 1 + cmd.length;

      if (cmd === "frac" || cmd === "dfrac" || cmd === "tfrac") {
        const num = parseTexGroup(s, i);
        const den = parseTexGroup(s, num.next);
        i = den.next;
        out += `<span class="math-frac"><span class="math-num">${renderTexFragment(num.content, depth + 1)}</span><span class="math-den">${renderTexFragment(den.content, depth + 1)}</span></span>`;
        continue;
      }
      if (cmd === "sqrt") {
        let rootIdx = "";
        if (s[i] === "[") {
          const closeB = s.indexOf("]", i);
          if (closeB > i) { rootIdx = s.slice(i + 1, closeB); i = closeB + 1; }
        }
        const arg = parseTexGroup(s, i);
        i = arg.next;
        out += `<span class="math-sqrt">${rootIdx ? `<sup class="math-root-idx">${renderTexFragment(rootIdx, depth + 1)}</sup>` : ""}<span class="math-rad">√</span><span class="math-rad-body">${renderTexFragment(arg.content, depth + 1)}</span></span>`;
        continue;
      }
      if (cmd === "text" || cmd === "textrm" || cmd === "operatorname") {
        const arg = parseTexGroup(s, i); i = arg.next;
        out += `<span class="math-text">${escapeHtml(arg.content)}</span>`;
        continue;
      }
      if (cmd === "mathbf" || cmd === "boldsymbol" || cmd === "bm") {
        const arg = parseTexGroup(s, i); i = arg.next;
        out += `<strong class="math-bf">${renderTexFragment(arg.content, depth + 1)}</strong>`;
        continue;
      }
      if (cmd === "mathrm" || cmd === "mathsf") {
        const arg = parseTexGroup(s, i); i = arg.next;
        out += `<span class="math-rm">${renderTexFragment(arg.content, depth + 1)}</span>`;
        continue;
      }
      if (cmd === "mathbb") {
        const arg = parseTexGroup(s, i); i = arg.next;
        const mapped = arg.content.split("").map((c) => TEX_BB[c] || c).join("");
        out += `<span class="math-rm">${escapeHtml(mapped)}</span>`;
        continue;
      }
      if (cmd === "mathcal") {
        const arg = parseTexGroup(s, i); i = arg.next;
        out += `<span class="math-cal">${escapeHtml(arg.content)}</span>`;
        continue;
      }
      if (["hat", "bar", "overline", "vec", "tilde", "dot"].includes(cmd)) {
        const arg = parseTexGroup(s, i); i = arg.next;
        const acc = cmd === "hat" ? "^" : (cmd === "vec" ? "→" : (cmd === "tilde" ? "~" : (cmd === "dot" ? "·" : "¯")));
        if (cmd === "overline" || cmd === "bar") {
          out += `<span class="math-overline">${renderTexFragment(arg.content, depth + 1)}</span>`;
        } else {
          out += `<span class="math-accent-wrap"><span class="math-accent-mark">${acc}</span>${renderTexFragment(arg.content, depth + 1)}</span>`;
        }
        continue;
      }
      if (cmd === "left" || cmd === "right") {
        const d = parseTexGroup(s, i); i = d.next;
        const rawKey = d.content.startsWith("\\") ? d.content.slice(1) : "";
        const sym = d.content === "." ? "" : (rawKey ? (Object.prototype.hasOwnProperty.call(TEX_SYMBOLS, rawKey) ? TEX_SYMBOLS[rawKey] : rawKey) : d.content);
        if (sym) out += `<span class="math-delim">${escapeHtml(sym)}</span>`;
        continue;
      }
      if (TEX_FUNCS.has(cmd)) {
        out += `<span class="math-op">${escapeHtml(cmd)}</span>`;
        continue;
      }
      if (Object.prototype.hasOwnProperty.call(TEX_SYMBOLS, cmd)) {
        const isBig = ["sum", "prod", "coprod", "int", "iint", "iiint", "oint", "bigcup", "bigcap"].includes(cmd);
        out += isBig ? `<span class="math-bigop">${escapeHtml(TEX_SYMBOLS[cmd])}</span>` : `<span class="math-sym">${escapeHtml(TEX_SYMBOLS[cmd])}</span>`;
        continue;
      }
      out += `<span class="math-rm">${escapeHtml(cmd)}</span>`;
      continue;
    }

    if (ch === "^" || ch === "_") {
      const tag = ch === "^" ? "sup" : "sub";
      const g = parseTexGroup(s, i + 1);
      i = g.next;
      out += `<${tag} class="math-script">${renderTexFragment(g.content, depth + 1)}</${tag}>`;
      continue;
    }

    if (ch === "{") {
      const g = parseTexGroup(s, i);
      i = g.next;
      out += renderTexFragment(g.content, depth + 1);
      continue;
    }

    if (/[A-Za-z]/.test(ch)) {
      out += `<var class="math-var">${ch}</var>`;
      i++;
      continue;
    }
    if (ch === "-") { out += `<span class="math-sym">−</span>`; i++; continue; }
    if (["+", "=", "<", ">"].includes(ch)) { out += `<span class="math-bin"> ${escapeHtml(ch)} </span>`; i++; continue; }
    if (ch === " ") { out += " "; i++; continue; }
    out += escapeHtml(ch);
    i++;
  }
  return out;
}

export function renderTeXToHtml(tex, displayMode = false) {
  const rendered = renderTexFragment(tex);
  if (displayMode) {
    return `<div class="obs-math-block" title="LaTeX"><span class="obs-math-inner">${rendered}</span></div>`;
  }
  return `<span class="obs-math-inline">${rendered}</span>`;
}

// ================= 3. Offline Mermaid SVG Renderer (Flowchart / Sequence / State / Pie) =================

function stripMermaidQuotes(s) {
  const t = String(s || "").trim();
  if ((t.startsWith('"') && t.endsWith('"')) || (t.startsWith("'") && t.endsWith("'"))) return t.slice(1, -1);
  return t;
}

function parseMermaidNodeDef(token) {
  const t = String(token || "").trim();
  if (!t) return null;
  const patterns = [
    { rx: /^([A-Za-z0-9_.-]+)\(\[([\s\S]+?)\]\)$/, shape: "stadium" },
    { rx: /^([A-Za-z0-9_.-]+)\[\(([\s\S]+?)\)\]$/, shape: "db" },
    { rx: /^([A-Za-z0-9_.-]+)\(\(([\s\S]+?)\)\)$/, shape: "circle" },
    { rx: /^([A-Za-z0-9_.-]+)\{\{([\s\S]+?)\}\}$/, shape: "hex" },
    { rx: /^([A-Za-z0-9_.-]+)\{([\s\S]+?)\}$/, shape: "diamond" },
    { rx: /^([A-Za-z0-9_.-]+)\[([\s\S]+?)\]$/, shape: "rect" },
    { rx: /^([A-Za-z0-9_.-]+)\(([\s\S]+?)\)$/, shape: "round" },
    { rx: /^([A-Za-z0-9_.-]+)$/, shape: "rect" },
  ];
  for (const p of patterns) {
    const m = t.match(p.rx);
    if (m) {
      return { id: m[1], label: m[2] !== undefined ? stripMermaidQuotes(m[2]) : m[1], shape: p.shape };
    }
  }
  return null;
}

function renderMermaidFlowchartSvg(code, isState = false) {
  const lines = code.split("\n").map((l) => l.trim()).filter((l) => l && !l.startsWith("%%"));
  const head = lines[0] || "";
  const dirM = head.match(/\b(TD|TB|LR|RL|BT)\b/i);
  const dir = dirM ? dirM[1].toUpperCase() : "TD";
  const horizontal = dir === "LR" || dir === "RL";

  const nodes = new Map();
  const edges = [];
  const subgraphs = [];
  let curSub = null;

  const ensureNode = (def) => {
    if (!def || !def.id) return;
    if (!nodes.has(def.id)) {
      nodes.set(def.id, { id: def.id, label: def.label || def.id, shape: def.shape || "rect", subgraph: curSub ? curSub.id : "" });
    } else if (def.label && def.label !== def.id) {
      const ex = nodes.get(def.id);
      ex.label = def.label;
      if (def.shape) ex.shape = def.shape;
    }
    if (curSub && !curSub.nodes.includes(def.id)) curSub.nodes.push(def.id);
  };

  for (let idx = 1; idx < lines.length; idx++) {
    let ln = lines[idx].replace(/;$/, "").trim();
    if (!ln || /^(classDef|class|style|linkStyle|click|direction)\b/i.test(ln)) continue;
    if (/^subgraph\b/i.test(ln)) {
      const sm = ln.match(/^subgraph\s+([^\[\n]+?)(?:\[([^\]]+)\])?$/i);
      const title = stripMermaidQuotes((sm && (sm[2] || sm[1])) || `Group ${subgraphs.length + 1}`);
      curSub = { id: `sg_${subgraphs.length}`, title, nodes: [] };
      subgraphs.push(curSub);
      continue;
    }
    if (ln === "end") { curSub = null; continue; }

    if (isState) {
      const stM = ln.match(/^(\[\*\]|[A-Za-z0-9_.-]+)\s*-->\s*(\[\*\]|[A-Za-z0-9_.-]+)(?:\s*:\s*(.+))?$/);
      if (stM) {
        const fromId = stM[1] === "[*]" ? "__start__" : stM[1];
        const toId = stM[2] === "[*]" ? "__end__" : stM[2];
        ensureNode({ id: fromId, label: fromId === "__start__" ? "●" : fromId, shape: fromId === "__start__" ? "circle" : "round" });
        ensureNode({ id: toId, label: toId === "__end__" ? "◎" : toId, shape: toId === "__end__" ? "circle" : "round" });
        edges.push({ from: fromId, to: toId, label: (stM[3] || "").trim(), style: "solid" });
        continue;
      }
      const stLbl = ln.match(/^state\s+"([^"]+)"\s+as\s+([A-Za-z0-9_.-]+)/i);
      if (stLbl) { ensureNode({ id: stLbl[2], label: stLbl[1], shape: "round" }); continue; }
    }

    // Parse edge expressions: A -->|label| B, A -- label --> B, A -.-> B, A ==> B, A --> B
    const edgeRx = /^(.+?)\s*(?:--\s+([^->\n]+?)\s+(-->|-\.->|==>)|(-->|--->|-\.->|==>|--o|--x)(?:\|([^|]+)\|)?)\s*(.+)$/;
    const em = ln.match(edgeRx);
    if (em) {
      const leftRaw = em[1].trim();
      const arrow = em[3] || em[4] || "-->";
      const label = stripMermaidQuotes(em[2] || em[5] || "");
      const rightRaw = em[6].trim();
      const leftParts = leftRaw.split(/\s*&\s*/);
      const rightParts = rightRaw.split(/\s*&\s*/);
      const style = arrow.includes(".") ? "dashed" : (arrow.includes("=") ? "thick" : "solid");
      leftParts.forEach((lp) => {
        const ld = parseMermaidNodeDef(lp);
        if (!ld) return;
        ensureNode(ld);
        rightParts.forEach((rp) => {
          const rd = parseMermaidNodeDef(rp);
          if (!rd) return;
          ensureNode(rd);
          edges.push({ from: ld.id, to: rd.id, label, style });
        });
      });
      continue;
    }

    const solo = parseMermaidNodeDef(ln);
    if (solo) ensureNode(solo);
  }

  if (!nodes.size) return null;

  // Topological BFS layering
  const inDeg = new Map();
  const adj = new Map();
  nodes.forEach((_, id) => { inDeg.set(id, 0); adj.set(id, []); });
  edges.forEach((e) => {
    if (e.from !== e.to && adj.has(e.from) && inDeg.has(e.to)) {
      adj.get(e.from).push(e.to);
      inDeg.set(e.to, (inDeg.get(e.to) || 0) + 1);
    }
  });
  const layerOf = new Map();
  const queue = [];
  inDeg.forEach((deg, id) => { if (deg === 0) { queue.push(id); layerOf.set(id, 0); } });
  if (!queue.length) {
    const first = nodes.keys().next().value;
    queue.push(first); layerOf.set(first, 0);
  }
  const visited = new Set(queue);
  let headIdx = 0;
  while (headIdx < queue.length) {
    const u = queue[headIdx++];
    const lu = layerOf.get(u) || 0;
    (adj.get(u) || []).forEach((v) => {
      if (!visited.has(v)) {
        visited.add(v);
        layerOf.set(v, lu + 1);
        queue.push(v);
      } else if ((layerOf.get(v) || 0) < lu + 1 && lu < 18) {
        layerOf.set(v, lu + 1);
      }
    });
  }
  nodes.forEach((_, id) => { if (!layerOf.has(id)) layerOf.set(id, 0); });

  const layers = [];
  layerOf.forEach((l, id) => {
    while (layers.length <= l) layers.push([]);
    layers[l].push(id);
  });

  // Measure node dimensions
  const pos = new Map();
  const PAD = 26;
  const GAP_MAIN = horizontal ? 72 : 56;
  const GAP_CROSS = horizontal ? 34 : 36;

  const measureNode = (n) => {
    const txtLen = Array.from(n.label).reduce((acc, c) => acc + (c.charCodeAt(0) > 255 ? 14 : 8.2), 0);
    if (n.shape === "circle") {
      const d = Math.max(40, Math.min(64, txtLen + 22));
      return { w: d, h: d };
    }
    const w = Math.max(96, Math.min(240, Math.round(txtLen + (n.shape === "diamond" ? 44 : 32))));
    const h = n.shape === "diamond" ? 56 : 44;
    return { w, h };
  };

  const layerMetrics = layers.map((ids) => {
    const sizes = ids.map((id) => ({ id, ...measureNode(nodes.get(id)) }));
    const maxW = Math.max(...sizes.map((s) => s.w), 96);
    const maxH = Math.max(...sizes.map((s) => s.h), 44);
    const totalCross = horizontal
      ? sizes.reduce((a, s) => a + s.h, 0) + Math.max(0, sizes.length - 1) * GAP_CROSS
      : sizes.reduce((a, s) => a + s.w, 0) + Math.max(0, sizes.length - 1) * GAP_CROSS;
    return { sizes, maxW, maxH, totalCross };
  });

  const maxCrossSpan = Math.max(...layerMetrics.map((m) => m.totalCross), 180);
  let cursorMain = PAD;
  layerMetrics.forEach((lm) => {
    let cursorCross = PAD + (maxCrossSpan - lm.totalCross) / 2;
    lm.sizes.forEach((s) => {
      if (horizontal) {
        pos.set(s.id, { x: cursorMain + (lm.maxW - s.w) / 2, y: cursorCross, w: s.w, h: s.h });
        cursorCross += s.h + GAP_CROSS;
      } else {
        pos.set(s.id, { x: cursorCross, y: cursorMain + (lm.maxH - s.h) / 2, w: s.w, h: s.h });
        cursorCross += s.w + GAP_CROSS;
      }
    });
    cursorMain += (horizontal ? lm.maxW : lm.maxH) + GAP_MAIN;
  });

  const svgW = Math.round(horizontal ? cursorMain - GAP_MAIN + PAD : maxCrossSpan + PAD * 2);
  const svgH = Math.round(horizontal ? maxCrossSpan + PAD * 2 : cursorMain - GAP_MAIN + PAD);

  const markerId = `obs-m-arr-${++_mermaidUid}`;
  const svgParts = [
    `<svg class="obs-mermaid-svg" viewBox="0 0 ${svgW} ${svgH}" width="${svgW}" height="${svgH}" xmlns="http://www.w3.org/2000/svg">`,
    `<defs><marker id="${markerId}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 1 L10 5 L0 9 Z" fill="var(--accent)"/></marker></defs>`,
  ];

  // Subgraph boxes
  subgraphs.forEach((sg) => {
    const pts = sg.nodes.map((id) => pos.get(id)).filter(Boolean);
    if (!pts.length) return;
    const minX = Math.min(...pts.map((p) => p.x)) - 14;
    const minY = Math.min(...pts.map((p) => p.y)) - 28;
    const maxX = Math.max(...pts.map((p) => p.x + p.w)) + 14;
    const maxY = Math.max(...pts.map((p) => p.y + p.h)) + 14;
    svgParts.push(`<rect x="${minX}" y="${minY}" width="${maxX - minX}" height="${maxY - minY}" rx="12" fill="var(--panel-2)" stroke="var(--border-strong)" stroke-dasharray="5,4"/>`);
    svgParts.push(`<text x="${minX + 12}" y="${minY + 18}" font-size="12" font-weight="600" fill="var(--muted)">${escapeHtml(sg.title)}</text>`);
  });

  // Edges
  edges.forEach((e) => {
    const p1 = pos.get(e.from);
    const p2 = pos.get(e.to);
    if (!p1 || !p2) return;
    let x1, y1, x2, y2, mx, my, dPath;
    if (horizontal) {
      x1 = p1.x + p1.w; y1 = p1.y + p1.h / 2;
      x2 = p2.x - 2; y2 = p2.y + p2.h / 2;
      mx = (x1 + x2) / 2; my = (y1 + y2) / 2;
      if (p2.x <= p1.x) {
        const arcY = Math.min(p1.y, p2.y) - 24;
        dPath = `M ${p1.x + p1.w / 2} ${p1.y} Q ${mx} ${arcY}, ${p2.x + p2.w / 2} ${p2.y}`;
        my = arcY + 6;
      } else {
        dPath = `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`;
      }
    } else {
      x1 = p1.x + p1.w / 2; y1 = p1.y + p1.h;
      x2 = p2.x + p2.w / 2; y2 = p2.y - 2;
      mx = (x1 + x2) / 2; my = (y1 + y2) / 2;
      if (p2.y <= p1.y) {
        const arcX = Math.max(p1.x + p1.w, p2.x + p2.w) + 28;
        dPath = `M ${p1.x + p1.w} ${p1.y + p1.h / 2} Q ${arcX} ${my}, ${p2.x + p2.w} ${p2.y + p2.h / 2}`;
        mx = arcX - 8;
      } else {
        dPath = `M ${x1} ${y1} C ${x1} ${my}, ${x2} ${my}, ${x2} ${y2}`;
      }
    }
    const dash = e.style === "dashed" ? ` stroke-dasharray="5,4"` : "";
    const sw = e.style === "thick" ? "2.6" : "1.8";
    svgParts.push(`<path d="${dPath}" fill="none" stroke="var(--accent)" stroke-width="${sw}"${dash} marker-end="url(#${markerId})"/>`);
    if (e.label) {
      const lw = Math.max(44, e.label.length * 10 + 16);
      svgParts.push(`<rect x="${mx - lw / 2}" y="${my - 11}" width="${lw}" height="22" rx="11" fill="var(--panel)" stroke="var(--border-default)"/>`);
      svgParts.push(`<text x="${mx}" y="${my + 4}" text-anchor="middle" font-size="12" fill="var(--text-soft)">${escapeHtml(e.label)}</text>`);
    }
  });

  // Nodes
  nodes.forEach((n, id) => {
    const p = pos.get(id);
    if (!p) return;
    const cx = p.x + p.w / 2;
    const cy = p.y + p.h / 2;
    if (n.shape === "diamond") {
      svgParts.push(`<polygon points="${cx},${p.y} ${p.x + p.w},${cy} ${cx},${p.y + p.h} ${p.x},${cy}" fill="var(--accent-soft)" stroke="var(--accent)" stroke-width="1.6"/>`);
    } else if (n.shape === "circle") {
      svgParts.push(`<circle cx="${cx}" cy="${cy}" r="${p.w / 2}" fill="var(--accent-soft)" stroke="var(--accent)" stroke-width="1.6"/>`);
    } else if (n.shape === "stadium") {
      svgParts.push(`<rect x="${p.x}" y="${p.y}" width="${p.w}" height="${p.h}" rx="${p.h / 2}" fill="var(--panel)" stroke="var(--accent)" stroke-width="1.6"/>`);
    } else {
      const rx = n.shape === "round" ? 14 : 10;
      svgParts.push(`<rect x="${p.x}" y="${p.y}" width="${p.w}" height="${p.h}" rx="${rx}" fill="var(--panel)" stroke="var(--border-strong)" stroke-width="1.5"/>`);
    }
    const shortLbl = n.label.length > 26 ? `${n.label.slice(0, 25)}…` : n.label;
    svgParts.push(`<text x="${cx}" y="${cy + 5}" text-anchor="middle" font-size="13.5" font-weight="550" fill="var(--text)">${escapeHtml(shortLbl)}</text>`);
  });

  svgParts.push("</svg>");
  return svgParts.join("");
}

function renderMermaidSequenceSvg(code) {
  const lines = code.split("\n").map((l) => l.trim()).filter((l) => l && !l.startsWith("%%"));
  const participants = [];
  const pLabels = new Map();
  const events = [];

  const ensureP = (id, lbl) => {
    if (!participants.includes(id)) participants.push(id);
    if (lbl) pLabels.set(id, lbl);
    else if (!pLabels.has(id)) pLabels.set(id, id);
  };

  for (let i = 1; i < lines.length; i++) {
    const ln = lines[i];
    const pm = ln.match(/^(?:participant|actor)\s+([A-Za-z0-9_.-]+)(?:\s+as\s+(.+))?$/i);
    if (pm) { ensureP(pm[1], (pm[2] || pm[1]).trim()); continue; }
    const nm = ln.match(/^Note\s+(?:over|right of|left of)\s+([^:]+):\s*(.+)$/i);
    if (nm) {
      const ps = nm[1].split(",").map((x) => x.trim()).filter(Boolean);
      ps.forEach((p) => ensureP(p));
      events.push({ kind: "note", targets: ps, text: nm[2].trim() });
      continue;
    }
    const mm = ln.match(/^([A-Za-z0-9_.-]+?)\s*(-->>|->>|-->|->|--x|-x)\s*([A-Za-z0-9_.-]+?)\s*:\s*(.*)$/);
    if (mm) {
      ensureP(mm[1]); ensureP(mm[3]);
      events.push({ kind: "msg", from: mm[1], arrow: mm[2], to: mm[3], text: mm[4].trim() });
    }
  }
  if (!participants.length) return null;

  const COL_W = 164;
  const PAD = 26;
  const HEAD_H = 38;
  const ROW_H = 46;
  const svgW = Math.max(380, PAD * 2 + participants.length * COL_W);
  const svgH = PAD * 2 + HEAD_H + Math.max(1, events.length) * ROW_H + 24;
  const xOf = (id) => PAD + participants.indexOf(id) * COL_W + COL_W / 2;

  const seqMarkerId = `obs-seq-arr-${++_mermaidUid}`;
  const parts = [
    `<svg class="obs-mermaid-svg" viewBox="0 0 ${svgW} ${svgH}" width="${svgW}" height="${svgH}" xmlns="http://www.w3.org/2000/svg">`,
    `<defs><marker id="${seqMarkerId}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 1 L10 5 L0 9 Z" fill="var(--accent)"/></marker></defs>`,
  ];

  participants.forEach((id) => {
    const cx = xOf(id);
    parts.push(`<line x1="${cx}" y1="${PAD + HEAD_H}" x2="${cx}" y2="${svgH - PAD}" stroke="var(--border-strong)" stroke-dasharray="4,4"/>`);
    parts.push(`<rect x="${cx - 64}" y="${PAD}" width="128" height="${HEAD_H}" rx="10" fill="var(--panel)" stroke="var(--border-strong)" stroke-width="1.5"/>`);
    parts.push(`<text x="${cx}" y="${PAD + 24}" text-anchor="middle" font-size="13.5" font-weight="600" fill="var(--text)">${escapeHtml(pLabels.get(id) || id)}</text>`);
  });

  events.forEach((ev, idx) => {
    const y = PAD + HEAD_H + 30 + idx * ROW_H;
    if (ev.kind === "note") {
      const xs = ev.targets.map(xOf);
      const minX = Math.min(...xs) - 56;
      const maxX = Math.max(...xs) + 56;
      parts.push(`<rect x="${minX}" y="${y - 16}" width="${maxX - minX}" height="28" rx="8" fill="var(--warn-soft)" stroke="var(--warn-border)"/>`);
      parts.push(`<text x="${(minX + maxX) / 2}" y="${y + 2}" text-anchor="middle" font-size="12.5" fill="var(--warn-text)">${escapeHtml(ev.text)}</text>`);
    } else {
      const x1 = xOf(ev.from);
      const x2 = xOf(ev.to);
      const dashed = ev.arrow.startsWith("--") ? ` stroke-dasharray="5,4"` : "";
      if (x1 === x2) {
        parts.push(`<path d="M ${x1} ${y - 6} C ${x1 + 48} ${y - 6}, ${x1 + 48} ${y + 16}, ${x1 + 2} ${y + 16}" fill="none" stroke="var(--accent)" stroke-width="1.8"${dashed} marker-end="url(#${seqMarkerId})"/>`);
        parts.push(`<text x="${x1 + 54}" y="${y + 8}" font-size="12.5" fill="var(--text-soft)">${escapeHtml(ev.text)}</text>`);
      } else {
        parts.push(`<line x1="${x1}" y1="${y}" x2="${x2}" y2="${y}" stroke="var(--accent)" stroke-width="1.8"${dashed} marker-end="url(#${seqMarkerId})"/>`);
        parts.push(`<text x="${(x1 + x2) / 2}" y="${y - 8}" text-anchor="middle" font-size="12.5" fill="var(--text-soft)">${escapeHtml(ev.text)}</text>`);
      }
    }
  });
  parts.push("</svg>");
  return parts.join("");
}

function renderMermaidPieSvg(code) {
  const lines = code.split("\n").map((l) => l.trim()).filter((l) => l && !l.startsWith("%%"));
  let title = "";
  const slices = [];
  lines.forEach((ln) => {
    const tm = ln.match(/^(?:pie\s+)?title\s+(.+)$/i);
    if (tm) { title = tm[1].trim(); return; }
    const sm = ln.match(/^"([^"]+)"\s*:\s*([\d.]+)$/);
    if (sm) slices.push({ label: sm[1], val: parseFloat(sm[2]) || 0 });
  });
  const total = slices.reduce((a, b) => a + b.val, 0);
  if (!slices.length || total <= 0) return null;

  const palette = ["#6256f9", "#16a34a", "#f59e0b", "#0ea5e9", "#ec4899", "#8b5cf6", "#14b8a6", "#ef4444"];
  const cx = 110, cy = 115, r = 78;
  let angle = -Math.PI / 2;
  const parts = [`<svg class="obs-mermaid-svg" viewBox="0 0 420 230" width="420" height="230" xmlns="http://www.w3.org/2000/svg">`];
  if (title) parts.push(`<text x="210" y="22" text-anchor="middle" font-size="14" font-weight="650" fill="var(--text)">${escapeHtml(title)}</text>`);

  slices.forEach((sl, idx) => {
    const frac = sl.val / total;
    const sweep = frac * Math.PI * 2;
    const x1 = cx + r * Math.cos(angle);
    const y1 = cy + r * Math.sin(angle);
    const x2 = cx + r * Math.cos(angle + sweep);
    const y2 = cy + r * Math.sin(angle + sweep);
    const large = sweep > Math.PI ? 1 : 0;
    const col = palette[idx % palette.length];
    if (frac >= 0.999) {
      parts.push(`<circle cx="${cx}" cy="${cy}" r="${r}" fill="${col}"/>`);
    } else {
      parts.push(`<path d="M ${cx} ${cy} L ${x1} ${y1} A ${r} ${r} 0 ${large} 1 ${x2} ${y2} Z" fill="${col}" stroke="var(--panel)" stroke-width="2"/>`);
    }
    angle += sweep;
    const ly = 54 + idx * 24;
    parts.push(`<rect x="220" y="${ly - 10}" width="12" height="12" rx="3" fill="${col}"/>`);
    parts.push(`<text x="240" y="${ly}" font-size="13" fill="var(--text)">${escapeHtml(sl.label)} (${(frac * 100).toFixed(1)}%)</text>`);
  });
  parts.push("</svg>");
  return parts.join("");
}

function renderMermaidCardHtml(code) {
  const src = String(code || "").trim();
  const firstLine = (src.split("\n").map((l) => l.trim()).find((l) => l && !l.startsWith("%%")) || "").toLowerCase();
  let svg = null;
  if (/^(?:flowchart|graph)\b/.test(firstLine)) svg = renderMermaidFlowchartSvg(src, false);
  else if (/^statediagram/.test(firstLine)) svg = renderMermaidFlowchartSvg(src, true);
  else if (/^sequencediagram/.test(firstLine)) svg = renderMermaidSequenceSvg(src);
  else if (/^pie\b/.test(firstLine)) svg = renderMermaidPieSvg(src);

  if (!svg) {
    return renderCodeBlockHtml("mermaid", src);
  }
  return `
    <div class="obs-mermaid-card">
      <div class="obs-code-head">
        <span class="obs-code-lang">mermaid</span>
        <div class="row-gap" style="gap:6px">
          <button type="button" class="obs-code-btn" data-mermaid-toggle="1">查看源码</button>
          <button type="button" class="obs-code-btn" data-copy-code="1">复制</button>
        </div>
      </div>
      <div class="obs-mermaid-view">${svg}</div>
      <pre class="obs-mermaid-src hidden"><code>${escapeHtml(src)}</code></pre>
    </div>
  `;
}

// ================= 4. Code Block Header + Copy + Lightweight Syntax Highlighting =================

function highlightCodeSafe(lang, code) {
  let s = escapeHtml(code);
  const l = String(lang || "").toLowerCase();
  if (!l || l === "text" || l === "txt" || l === "plain" || s.length > 25000) return s;

  const slots = [];
  const hold = (cls, txt) => {
    const id = slots.length;
    slots.push(`<span class="tok-${cls}">${txt}</span>`);
    return `\x01T${id}\x01`;
  };

  // Comments & strings first
  if (["js", "javascript", "ts", "typescript", "java", "c", "cpp", "go", "rust", "css"].includes(l)) {
    s = s.replace(/(\/\/[^\n]*|\/\*[\s\S]*?\*\/)/g, (m) => hold("cmt", m));
  } else if (["py", "python", "sh", "bash", "zsh", "yaml", "yml", "toml", "star"].includes(l)) {
    s = s.replace(/(#[^\n]*)/g, (m) => hold("cmt", m));
  } else if (l === "sql") {
    s = s.replace(/(--[^\n]*)/g, (m) => hold("cmt", m));
  }
  s = s.replace(/(&quot;(?:\\.|[^&]|&(?!quot;))*?&quot;|'(?:\\.|[^'])*?')/g, (m) => hold("str", m));

  if (l === "json") {
    s = s.replace(/\x01T(\d+)\x01(\s*:)/g, (m, idx, col) => {
      const i = Number(idx);
      if (slots[i]) slots[i] = slots[i].replace("tok-str", "tok-key");
      return `\x01T${idx}\x01${col}`;
    });
    s = s.replace(/\b(true|false|null)\b/g, (m) => hold("kw", m));
    s = s.replace(/\b(-?\d+(?:\.\d+)?)\b/g, (m) => hold("num", m));
  } else if (l === "yaml" || l === "yml") {
    s = s.replace(/^(\s*[A-Za-z0-9_.-]+)(\s*:)/gm, (_, k, c) => hold("key", k) + c);
    s = s.replace(/\b(true|false|null|yes|no)\b/gi, (m) => hold("kw", m));
    s = s.replace(/\b(-?\d+(?:\.\d+)?)\b/g, (m) => hold("num", m));
  } else {
    s = s.replace(/\b(def|class|return|import|from|as|if|elif|else|for|while|try|except|finally|with|async|await|const|let|var|function|export|default|new|true|false|null|None|True|False|SELECT|FROM|WHERE|JOIN|GROUP|BY|ORDER|LIMIT|INSERT|UPDATE|DELETE|CREATE|TABLE)\b/g, (m) => hold("kw", m));
    s = s.replace(/\b(\d+(?:\.\d+)?)\b/g, (m) => hold("num", m));
  }

  return s.replace(/\x01T(\d+)\x01/g, (_, idx) => slots[Number(idx)] || "");
}

function renderCodeBlockHtml(lang, code) {
  const cleanLang = String(lang || "").trim();
  const highlighted = highlightCodeSafe(cleanLang, code);
  return `
    <div class="obs-code-block">
      <div class="obs-code-head">
        <span class="obs-code-lang">${escapeHtml(cleanLang || "code")}</span>
        <button type="button" class="obs-code-btn" data-copy-code="1">复制</button>
      </div>
      <pre><code data-raw-code="1">${highlighted}</code></pre>
    </div>
  `;
}

function renderDataviewJsCardHtml(code) {
  const highlighted = highlightCodeSafe("javascript", code);
  return `
    <div class="obs-dv-card" data-obs-dvjs="1">
      <div class="obs-code-head">
        <span class="obs-code-lang">⚡ dataviewjs</span>
        <div class="btn-group" style="gap:6px">
          <button type="button" class="obs-code-btn" data-dv-toggle="1">查看源码</button>
          <button type="button" class="obs-code-btn" data-copy-code="1">复制</button>
        </div>
      </div>
      <div class="obs-dv-view"><div class="obs-dv-empty">正在加载 DataviewJS 视图…</div></div>
      <div class="obs-dv-src hidden"><pre><code data-raw-code="1">${highlighted}</code></pre></div>
    </div>
  `;
}

// ================= 4b. Offline Sandboxed DataviewJS Execution Engine =================

const _DV_BEIJING_OFFSET_MS = 8 * 3600 * 1000;

function makeDvDate(val) {
  if (val && val.__dvDate) return val;
  let d = null;
  if (val instanceof Date) d = val;
  else if (typeof val === "number" && Number.isFinite(val) && val > 0) d = new Date(val < 1e12 ? val * 1000 : val);
  else if (typeof val === "string" && val.trim()) {
    const raw = val.trim();
    const norm = /^\d{4}-\d{2}-\d{2}$/.test(raw)
      ? `${raw}T00:00:00+08:00`
      : (/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?$/.test(raw) ? `${raw.replace(" ", "T")}+08:00` : raw);
    const parsed = Date.parse(norm);
    if (!Number.isNaN(parsed)) d = new Date(parsed);
  }
  if (!d || Number.isNaN(d.getTime())) return null;
  const bj = new Date(d.getTime() + _DV_BEIJING_OFFSET_MS);
  const pad2 = (n) => String(n).padStart(2, "0");
  const dt = {
    __dvDate: true,
    ts: d.getTime(),
    year: bj.getUTCFullYear(),
    month: bj.getUTCMonth() + 1,
    day: bj.getUTCDate(),
    hour: bj.getUTCHours(),
    minute: bj.getUTCMinutes(),
    second: bj.getUTCSeconds(),
    toFormat(fmt = "yyyy-MM-dd") {
      return String(fmt || "yyyy-MM-dd")
        .replace(/yyyy/g, String(bj.getUTCFullYear()))
        .replace(/MM/g, pad2(bj.getUTCMonth() + 1))
        .replace(/dd/g, pad2(bj.getUTCDate()))
        .replace(/HH/g, pad2(bj.getUTCHours()))
        .replace(/mm/g, pad2(bj.getUTCMinutes()))
        .replace(/ss/g, pad2(bj.getUTCSeconds()));
    },
    toISO() { return `${dt.toFormat("yyyy-MM-dd")}T${dt.toFormat("HH:mm:ss")}+08:00`; },
    valueOf() { return d.getTime(); },
    toString() { return dt.toFormat("yyyy-MM-dd"); },
  };
  return dt;
}

function makeDvLink(path, embed = false, display = "") {
  const cleanP = String(path || "").trim();
  const stem = cleanP.split("/").pop()?.replace(/\.md$/i, "") || cleanP;
  return {
    __dvLink: true,
    path: cleanP,
    embed: Boolean(embed),
    display: String(display || stem),
    toString() { return String(display || stem); },
  };
}

function hydrateDvPageObj(raw) {
  if (!raw || typeof raw !== "object") return null;
  const f = raw.file || {};
  const pathStr = String(f.path || "");
  const nameStr = String(f.name || "");
  const fileObj = {
    path: pathStr,
    folder: String(f.folder || ""),
    name: nameStr,
    ext: String(f.ext || "md"),
    size: Number(f.size || 0),
    mtime: makeDvDate(Number(f.mtime_ms || Date.now())),
    ctime: makeDvDate(Number(f.ctime_ms || f.mtime_ms || Date.now())),
    link: makeDvLink(pathStr, false, nameStr),
    tags: makeDvArray(Array.isArray(f.tags) ? f.tags : []),
    etags: makeDvArray(Array.isArray(f.tags) ? f.tags : []),
  };
  const out = { ...raw, file: fileObj };
  for (const dk of ["created_at", "updated_at", "date", "reviewed_at"]) {
    if (typeof out[dk] === "string" && /^\d{4}-\d{2}-\d{2}/.test(out[dk])) {
      const parsed = makeDvDate(out[dk]);
      if (parsed) out[dk] = parsed;
    }
  }
  return out;
}

function makeDvArray(items) {
  const arr = Array.isArray(items) ? items.slice() : Array.from(items || []);
  const wrap = {
    values: arr,
    get length() { return arr.length; },
    array() { return arr.slice(); },
    where(fn) { return makeDvArray(arr.filter(fn)); },
    filter(fn) { return makeDvArray(arr.filter(fn)); },
    map(fn) { return makeDvArray(arr.map(fn)); },
    flatMap(fn) { return makeDvArray(arr.flatMap(fn)); },
    limit(n) { return makeDvArray(arr.slice(0, Math.max(0, Number(n) || 0))); },
    slice(a, b) { return makeDvArray(arr.slice(a, b)); },
    forEach(fn) { arr.forEach(fn); },
    find(fn) { return arr.find(fn); },
    some(fn) { return arr.some(fn); },
    every(fn) { return arr.every(fn); },
    includes(v) { return arr.includes(v); },
    first() { return arr[0]; },
    last() { return arr[arr.length - 1]; },
    sort(keyFn, dir = "asc") {
      const desc = String(dir || "asc").toLowerCase() === "desc" ? -1 : 1;
      const copy = arr.slice();
      copy.sort((a, b) => {
        const ka = typeof keyFn === "function" ? keyFn(a) : a;
        const kb = typeof keyFn === "function" ? keyFn(b) : b;
        if (ka === kb) return 0;
        if (ka == null) return 1 * desc;
        if (kb == null) return -1 * desc;
        if (typeof ka === "number" && typeof kb === "number") return (ka - kb) * desc;
        if (ka.__dvDate && kb.__dvDate) return (ka.ts - kb.ts) * desc;
        return String(ka).localeCompare(String(kb)) * desc;
      });
      return makeDvArray(copy);
    },
    groupBy(keyFn) {
      const groups = new Map();
      arr.forEach((it) => {
        const k = typeof keyFn === "function" ? keyFn(it) : it;
        const ks = String(k ?? "");
        if (!groups.has(ks)) groups.set(ks, { key: k, rows: [] });
        groups.get(ks).rows.push(it);
      });
      return makeDvArray(Array.from(groups.values()).map((g) => ({ key: g.key, rows: makeDvArray(g.rows) })));
    },
    [Symbol.iterator]() { return arr[Symbol.iterator](); },
  };
  return wrap;
}

function matchDvPageSource(page, query) {
  const q = String(query || "").trim();
  if (!q) return true;
  const checkAtom = (atom) => {
    const t = atom.trim();
    if (!t) return true;
    const neg = t.startsWith("-") || t.startsWith("!");
    const body = neg ? t.slice(1).trim() : t;
    let matched = true;
    if (body.startsWith('"') && body.endsWith('"')) {
      const folder = body.slice(1, -1).replace(/^\/+|\/+$/g, "");
      const pf = String(page.file?.folder || "");
      const pp = String(page.file?.path || "");
      matched = !folder || pf === folder || pf.startsWith(folder + "/") || pp === folder || pp === folder + ".md";
    } else if (body.startsWith("#")) {
      const want = body.toLowerCase();
      const tags = (page.file?.tags?.values || []).map((x) => String(x).toLowerCase());
      matched = tags.some((tg) => tg === want || tg.startsWith(want + "/"));
    }
    return neg ? !matched : matched;
  };
  return q.split(/\s+OR\s+/i).some((orClause) =>
    orClause.split(/\s+AND\s+/i).every((andAtom) => checkAtom(andAtom))
  );
}

function appendDvValue(parentEl, val, onOpenFile) {
  if (val === null || val === undefined) return;
  if (val.__dvLink) {
    const a = document.createElement("a");
    a.className = "wikilink";
    a.href = "javascript:void(0)";
    a.dataset.dvPath = val.path;
    a.textContent = val.display || val.path;
    a.onclick = (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (onOpenFile && val.path) onOpenFile(val.path, "");
    };
    parentEl.appendChild(a);
    return;
  }
  if (val.__dvDate) {
    parentEl.appendChild(document.createTextNode(val.toFormat("yyyy-MM-dd")));
    return;
  }
  if (Array.isArray(val)) {
    val.forEach((item, idx) => {
      if (idx > 0) parentEl.appendChild(document.createTextNode(", "));
      appendDvValue(parentEl, item, onOpenFile);
    });
    return;
  }
  if (val && typeof val === "object" && Array.isArray(val.values)) {
    appendDvValue(parentEl, val.values, onOpenFile);
    return;
  }
  const str = String(val);
  // Support inline [[path|alias]] or [[path]] strings returned by custom scripts
  const rx = /\[\[([^\]\n]+)\]\]/g;
  if (rx.test(str)) {
    rx.lastIndex = 0;
    let last = 0, m;
    while ((m = rx.exec(str)) !== null) {
      if (m.index > last) parentEl.appendChild(document.createTextNode(str.slice(last, m.index)));
      const [rawT, rawA] = m[1].split(/\\?\|/, 2);
      appendDvValue(parentEl, makeDvLink((rawT || "").trim(), false, (rawA || rawT || "").trim()), onOpenFile);
      last = rx.lastIndex;
    }
    if (last < str.length) parentEl.appendChild(document.createTextNode(str.slice(last)));
    return;
  }
  parentEl.appendChild(document.createTextNode(str));
}

function tryRenderBuiltinManifestDv(code, dv) {
  const src = String(code || "");
  if (!src.includes("G02-source") || (!src.includes("G06-artifacts") && !src.includes("G07-artifacts")) || !src.includes("dv.table(")) {
    return false;
  }
  const cur = dv.current();
  const base = String(cur?.file?.folder || "");
  const pages = dv.pages('"' + base + '"')
    .where((p) =>
      !p.file.path.includes("/_inactive/") &&
      !p.file.path.includes("/G03-slices/") &&
      !p.file.path.includes("/G01-dropzone/") &&
      !p.file.path.includes("/S10-system/") &&
      p.status !== "retired"
    )
    .array();
  const inDir = (p, sub) => p.file.folder === `${base}/${sub}` || p.file.folder.startsWith(`${base}/${sub}/`);
  const docLink = (p) => (p.title ? dv.fileLink(p.file.path, false, String(p.title)) : p.file.link);
  const fmtDate = (p) => {
    const d = p.updated_at ? (typeof p.updated_at.toFormat === "function" ? p.updated_at : dv.date(String(p.updated_at))) : null;
    return d ? d.toFormat("yyyy-MM-dd HH:mm") : (p.file.mtime ? p.file.mtime.toFormat("yyyy-MM-dd HH:mm") : "");
  };
  const byRound = (a, b) => String(a.round ?? "").localeCompare(String(b.round ?? "")) || a.file.name.localeCompare(b.file.name);
  const byName = (a, b) => a.file.name.localeCompare(b.file.name);
  const byPath = (a, b) => a.file.path.localeCompare(b.file.path);
  const figLabel = src.includes("G04-figures（图解卡）") ? "G04-figures（图解卡）" : "G04-figures（读图与图解）";
  const legAtomLabel = src.includes("G05-atoms（原子与书签）") ? "G05-atoms（原子与书签）" : "G05-atoms（原子卡与书签）";
  const knownSpecs = new Map([
    ["G02-source", ["G02-source（来源与问询）", ["编号", "文档", "类型", "状态", "审批/已读", "更新时间"], (p) => [p.id ?? "", docLink(p), p.object_type ?? "", p.status ?? "", p.review_by ?? "", fmtDate(p)], byName]],
    ["G04-atoms", ["G04-atoms（原子与书签）", ["编号", "文档", "认识论", "状态", "审批/已读", "更新时间"], (p) => [p.id ?? "", docLink(p), p.epistemic_type ?? "", p.status ?? "", p.review_by ?? "", fmtDate(p)], byName]],
    ["G05-moc", ["G05-moc（概念地图）", ["编号", "文档", "覆盖领域", "状态", "审批/已读", "更新时间"], (p) => [p.id ?? "", docLink(p), p.coverage_domain ?? "", p.status ?? "", p.review_by ?? "", fmtDate(p)], byName]],
    ["G06-artifacts", ["G06-artifacts（成果物与图解）", ["编号", "文档", "框架/类型", "状态", "审批/已读", "更新时间"], (p) => [p.id ?? "", docLink(p), p.report_framework ?? p.figure_kind ?? "", p.status ?? "", p.review_by ?? "", fmtDate(p)], byRound]],
    ["G04-figures", [figLabel, ["编号", "文档", "图解类型", "状态", "更新时间"], (p) => [p.id ?? "", docLink(p), p.figure_kind ?? "", p.status ?? "", fmtDate(p)], byName]],
    ["G05-atoms", [legAtomLabel, ["编号", "文档", "认识论", "状态", "审批/已读", "更新时间"], (p) => [p.id ?? "", docLink(p), p.epistemic_type ?? "", p.status ?? "", p.review_by ?? "", fmtDate(p)], byName]],
    ["G06-moc", ["G06-moc（概念地图）", ["编号", "文档", "覆盖领域", "状态", "审批/已读", "更新时间"], (p) => [p.id ?? "", docLink(p), p.coverage_domain ?? "", p.status ?? "", p.review_by ?? "", fmtDate(p)], byName]],
    ["G07-artifacts", ["G07-artifacts（成果物）", ["编号", "文档", "框架", "状态", "审批/已读", "更新时间"], (p) => [p.id ?? "", docLink(p), p.report_framework ?? "", p.status ?? "", p.review_by ?? "", fmtDate(p)], byRound]],
    ["M01-decision", ["M01-decision（冲突裁决）", ["文档", "状态", "更新时间"], (p) => [docLink(p), p.status ?? "", fmtDate(p)], byName]],
    ["M02-workbench", ["M02-workbench（人类工作台）", ["文档", "子目录", "修改时间"], (p) => [docLink(p), p.file.folder === `${base}/M02-workbench` ? "-" : p.file.folder.slice(`${base}/M02-workbench/`.length), p.file.mtime ? p.file.mtime.toFormat("yyyy-MM-dd HH:mm") : ""], byPath]],
  ]);
  // Parse explicit section order/labels declared in the MANIFEST dataviewjs block, then dynamically append any other active partition folders
  const orderedSubs = [];
  const customTitles = new Map();
  const secRe = /\[\s*["']([^"'\n]+)["']\s*,\s*["']([A-Za-z0-9._-]+)["']\s*,/g;
  let sm;
  while ((sm = secRe.exec(src)) !== null) {
    const lbl = sm[1].trim();
    const sub = sm[2].trim();
    if (sub && !orderedSubs.includes(sub)) {
      orderedSubs.push(sub);
      customTitles.set(sub, lbl);
    }
  }
  for (const sub of knownSpecs.keys()) {
    if (!orderedSubs.includes(sub)) orderedSubs.push(sub);
  }
  const basePref = base ? `${base}/` : "";
  const extraSubs = new Set();
  for (const p of pages) {
    const fld = String(p?.file?.folder || "");
    if (!fld || fld === base) continue;
    const rel = basePref && fld.startsWith(basePref) ? fld.slice(basePref.length) : fld;
    const top = rel.split("/")[0];
    if (top && !top.startsWith(".") && !top.startsWith("_") && !orderedSubs.includes(top)) {
      extraSubs.add(top);
    }
  }
  for (const sub of Array.from(extraSubs).sort()) orderedSubs.push(sub);
  for (const sub of orderedSubs) {
    const rows = pages.filter((p) => inDir(p, sub));
    if (!rows.length) continue;
    const spec = knownSpecs.get(sub);
    const title = customTitles.get(sub) || (spec ? spec[0] : sub);
    const cols = spec ? spec[1] : ["编号", "文档", "类型", "状态", "更新时间"];
    const rowFn = spec ? spec[2] : ((p) => [p.id ?? "", docLink(p), p.object_type ?? "", p.status ?? "", fmtDate(p)]);
    const cmp = spec ? spec[3] : byName;
    rows.sort(cmp);
    dv.header(3, title);
    dv.table(cols, rows.map(rowFn));
  }
  return true;
}

function executeDataviewJsBlock(code, payload, viewEl, { onOpenFile } = {}) {
  viewEl.innerHTML = "";
  const frag = document.createDocumentFragment();
  const curPage = hydrateDvPageObj(payload?.current);
  const allPages = (payload?.pages || []).map(hydrateDvPageObj).filter(Boolean);
  const SAFE_EL_TAGS = new Set(["div", "span", "p", "b", "strong", "em", "code", "pre", "small", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "hr"]);

  const dv = {
    current: () => curPage,
    pages: (query = "") => makeDvArray(allPages.filter((p) => matchDvPageSource(p, query))),
    page: (path) => {
      const q = String(path || "").trim().replace(/\.md$/i, "");
      return allPages.find((p) => p.file.path === path || p.file.path.replace(/\.md$/i, "") === q || p.file.name === q) || null;
    },
    fileLink: (path, embed = false, display = "") => makeDvLink(path, embed, display),
    date: (val) => makeDvDate(val),
    array: (items) => makeDvArray(items),
    header(level, text) {
      const lvl = Math.min(6, Math.max(1, Number(level) || 3));
      const h = document.createElement(`h${lvl}`);
      h.className = "obs-dv-heading";
      appendDvValue(h, text, onOpenFile);
      frag.appendChild(h);
    },
    paragraph(text) {
      const p = document.createElement("p");
      appendDvValue(p, text, onOpenFile);
      frag.appendChild(p);
    },
    span(text) {
      const s = document.createElement("span");
      appendDvValue(s, text, onOpenFile);
      frag.appendChild(s);
    },
    el(tag, text, opts = {}) {
      const t = String(tag || "div").toLowerCase();
      const el = document.createElement(SAFE_EL_TAGS.has(t) ? t : "div");
      if (opts && typeof opts.cls === "string") el.className = opts.cls;
      appendDvValue(el, text, onOpenFile);
      frag.appendChild(el);
      return null;
    },
    list(items) {
      const arr = Array.isArray(items) ? items : (items?.values || []);
      const ul = document.createElement("ul");
      arr.forEach((it) => {
        const li = document.createElement("li");
        appendDvValue(li, it, onOpenFile);
        ul.appendChild(li);
      });
      frag.appendChild(ul);
    },
    table(headers, rows) {
      const hdrs = Array.isArray(headers) ? headers : (headers?.values || []);
      const rws = Array.isArray(rows) ? rows : (rows?.values || []);
      const wrap = document.createElement("div");
      wrap.className = "md-table-wrap";
      const tbl = document.createElement("table");
      if (hdrs.length) {
        const thead = document.createElement("thead");
        const tr = document.createElement("tr");
        hdrs.forEach((h) => {
          const th = document.createElement("th");
          appendDvValue(th, h, onOpenFile);
          tr.appendChild(th);
        });
        thead.appendChild(tr);
        tbl.appendChild(thead);
      }
      const tbody = document.createElement("tbody");
      rws.forEach((row) => {
        const tr = document.createElement("tr");
        const cells = Array.isArray(row) ? row : (row?.values || [row]);
        cells.forEach((cell) => {
          const td = document.createElement("td");
          appendDvValue(td, cell, onOpenFile);
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });
      tbl.appendChild(tbody);
      wrap.appendChild(tbl);
      frag.appendChild(wrap);
    },
  };

  try {
    if (!tryRenderBuiltinManifestDv(code, dv)) {
      viewEl.innerHTML = `<div class="obs-dv-empty">出于安全策略，已禁止在主窗口执行自定义 DataviewJS 脚本（仅支持内置声明式清单视图；可点击右上角「查看源码」检视）。</div>`;
      return;
    }
    if (!frag.childNodes.length) {
      viewEl.innerHTML = `<div class="obs-dv-empty">（当前目录尚无匹配的索引文档）</div>`;
    } else {
      viewEl.appendChild(frag);
    }
  } catch (err) {
    viewEl.innerHTML = `<div class="obs-dv-err">DataviewJS 渲染异常：${escapeHtml(err?.message || String(err))}（可点击右上角「查看源码」）</div>`;
  }
}

// ================= 5. Callouts Config (All 13+ Built-in Families) =================

const CALLOUT_TYPES = {
  note: { fam: "note", ico: "📝", label: "Note" },
  abstract: { fam: "abstract", ico: "📋", label: "Abstract" },
  summary: { fam: "abstract", ico: "📋", label: "Summary" },
  tldr: { fam: "abstract", ico: "📋", label: "TL;DR" },
  info: { fam: "info", ico: "ℹ️", label: "Info" },
  todo: { fam: "info", ico: "☑️", label: "Todo" },
  tip: { fam: "tip", ico: "💡", label: "Tip" },
  hint: { fam: "tip", ico: "💡", label: "Hint" },
  important: { fam: "tip", ico: "🔥", label: "Important" },
  success: { fam: "success", ico: "✅", label: "Success" },
  check: { fam: "success", ico: "✅", label: "Check" },
  done: { fam: "success", ico: "✅", label: "Done" },
  question: { fam: "question", ico: "❓", label: "Question" },
  help: { fam: "question", ico: "❓", label: "Help" },
  faq: { fam: "question", ico: "❓", label: "FAQ" },
  warning: { fam: "warning", ico: "⚠️", label: "Warning" },
  caution: { fam: "warning", ico: "⚠️", label: "Caution" },
  attention: { fam: "warning", ico: "⚠️", label: "Attention" },
  failure: { fam: "danger", ico: "❌", label: "Failure" },
  fail: { fam: "danger", ico: "❌", label: "Fail" },
  missing: { fam: "danger", ico: "❌", label: "Missing" },
  danger: { fam: "danger", ico: "⚡", label: "Danger" },
  error: { fam: "danger", ico: "⚡", label: "Error" },
  bug: { fam: "danger", ico: "🐛", label: "Bug" },
  example: { fam: "example", ico: "🧪", label: "Example" },
  quote: { fam: "quote", ico: "❝", label: "Quote" },
  cite: { fam: "quote", ico: "❝", label: "Cite" },
};

const EXT_TASK_MAP = {
  " ": { cls: "todo", sym: "" },
  "x": { cls: "done", sym: "✓" },
  "X": { cls: "done", sym: "✓" },
  "/": { cls: "doing", sym: "◐" },
  "-": { cls: "cancelled", sym: "—" },
  ">": { cls: "forwarded", sym: "›" },
  "<": { cls: "scheduled", sym: "‹" },
  "?": { cls: "question", sym: "?" },
  "!": { cls: "important", sym: "!" },
  "*": { cls: "star", sym: "★" },
  "i": { cls: "info", sym: "i" },
};

function transformCalloutsInDom(root) {
  // Process innermost blockquotes first so nested callouts work cleanly!
  const bqs = Array.from(root.querySelectorAll("blockquote")).reverse();
  bqs.forEach((bq) => {
    const firstP = bq.firstElementChild;
    if (!firstP || firstP.tagName !== "P") return;
    const rawHtml = firstP.innerHTML || "";
    const m = rawHtml.match(/^\[!([A-Za-z0-9_-]+)\]([+-])?(?:[ \t]+([^\n<]*(?:<(?!br\s*\/?>)[^>]+>[^\n<]*)*))?(?:<br\s*\/?>|\n)?([\s\S]*)$/i);
    if (!m) return;
    const rawType = m[1].toLowerCase();
    const fold = m[2] || "";
    const cfg = Object.prototype.hasOwnProperty.call(CALLOUT_TYPES, rawType)
      ? CALLOUT_TYPES[rawType]
      : { fam: "note", ico: "📌", label: m[1] };
    const titleHtml = (m[3] || "").trim() || escapeHtml(cfg.label);
    const restInFirstP = (m[4] || "").trim();

    const isFoldable = fold === "+" || fold === "-";
    const wrap = document.createElement(isFoldable ? "details" : "div");
    wrap.className = `obs-callout obs-callout-${cfg.fam}`;
    if (isFoldable && fold === "+") wrap.open = true;

    const head = document.createElement(isFoldable ? "summary" : "div");
    head.className = "obs-callout-title";
    head.innerHTML = `<span class="obs-callout-ico" aria-hidden="true">${cfg.ico}</span><span class="obs-callout-lbl">${titleHtml}</span>${isFoldable ? `<span class="obs-callout-fold" aria-hidden="true">▾</span>` : ""}`;
    wrap.appendChild(head);

    const body = document.createElement("div");
    body.className = "obs-callout-body";
    if (restInFirstP) {
      const np = document.createElement("p");
      np.innerHTML = restInFirstP;
      body.appendChild(np);
    }
    let sib = firstP.nextSibling;
    while (sib) {
      const next = sib.nextSibling;
      body.appendChild(sib);
      sib = next;
    }
    if (body.childNodes.length) wrap.appendChild(body);
    bq.replaceWith(wrap);
  });
}

// ================= 6. Main Rich Markdown Pipeline =================

const IMG_EXT_RX = /\.(png|jpe?g|webp|gif|svg|bmp)$/i;
const SAFE_MD_TAGS = new Set([
  "P", "BR", "HR", "DIV", "SPAN", "SECTION", "ARTICLE",
  "H1", "H2", "H3", "H4", "H5", "H6",
  "STRONG", "B", "EM", "I", "U", "S", "DEL", "INS", "MARK", "SUB", "SUP", "SMALL", "KBD", "ABBR",
  "BLOCKQUOTE", "PRE", "CODE",
  "UL", "OL", "LI", "DL", "DT", "DD",
  "TABLE", "THEAD", "TBODY", "TFOOT", "TR", "TH", "TD", "CAPTION",
  "A", "IMG", "FIGURE", "FIGCAPTION", "DETAILS", "SUMMARY",
]);
const SAFE_MD_ATTRS = new Set([
  "href", "src", "alt", "title", "open", "colspan", "rowspan", "align",
  "start", "reversed", "width", "height", "target", "rel",
]);

function isSafeMarkdownUrl(val, isImg = false) {
  const norm = String(val || "").replace(/[\u0000-\u0020]+/g, "");
  if (!norm) return true;
  if (norm.startsWith("//")) return false;
  if (norm.startsWith("#") || norm.startsWith("/") || norm.startsWith("./") || norm.startsWith("../")) return true;
  if (/^(?:https?:|mailto:)/i.test(norm)) return true;
  if (isImg && /^data:image\/(?:png|jpe?g|webp|gif);base64,[A-Za-z0-9+/=]+$/i.test(norm)) return true;
  // Allow plain relative paths without a scheme (no colon before first slash)
  if (!/^[A-Za-z][A-Za-z0-9+.-]*:/i.test(norm)) return true;
  return false;
}

function closeOpenFencesForPreview(src) {
  const lines = src.split("\n");
  let openFence = null;
  for (const ln of lines) {
    const m = ln.match(/^([`~]{3,})(.*)$/);
    if (!m) continue;
    const ch = m[1][0];
    const len = m[1].length;
    if (!openFence) {
      openFence = { ch, len };
    } else if (openFence.ch === ch && len >= openFence.len && !m[2].trim()) {
      openFence = null;
    }
  }
  if (openFence) {
    return `${src}\n${openFence.ch.repeat(openFence.len)}`;
  }
  return src;
}

export function renderRichMarkdown(bodyText, { streaming = false } = {}) {
  let src = String(bodyText || "").replace(/\r\n/g, "\n");
  if (!src.trim()) {
    return `<div class="muted-sm" style="padding:12px 0">（文档正文为空）</div>`;
  }
  if (streaming) {
    src = closeOpenFencesForPreview(src);
  }

  const slotNonce = Math.random().toString(36).slice(2, 10);
  const bSlotAttr = `data-rmd-b-${slotNonce}`;
  const iSlotAttr = `data-rmd-i-${slotNonce}`;
  const blockSlots = [];
  const inlineSlots = [];
  const putBlock = (html) => {
    const id = blockSlots.length;
    blockSlots.push(html);
    return `\n\n<div ${bSlotAttr}="${id}"></div>\n\n`;
  };
  const putInline = (html) => {
    const id = inlineSlots.length;
    inlineSlots.push(html);
    return `<span ${iSlotAttr}="${id}"></span>`;
  };

  // A. Protect fenced code blocks (```lang ... ``` or ~~~lang ... ~~~)
  src = src.replace(/(^|\n)(`{3,}|~{3,})([^\n]*)\n([\s\S]*?)\n\2[ \t]*(?=\n|$)/g, (_, lead, _f, info, code) => {
    const lang = String(info || "").trim().split(/\s+/)[0] || "";
    const low = lang.toLowerCase();
    const html = low === "mermaid"
      ? (streaming ? renderCodeBlockHtml("mermaid", code) : renderMermaidCardHtml(code))
      : (low === "dataviewjs" ? renderDataviewJsCardHtml(code) : renderCodeBlockHtml(lang, code));
    return `${lead}${putBlock(html)}`;
  });

  // B. Protect inline code (`...` bounded per line so stray backticks during streaming never backtrack across the doc)
  src = src.replace(/(`+)([^`\n]+?)\1/g, (_, _bt, inner) => {
    const clean = (inner.length >= 2 && inner.startsWith(" ") && inner.endsWith(" ") && inner.trim()) ? inner.slice(1, -1) : inner;
    return putInline(`<code>${escapeHtml(clean)}</code>`);
  });

  // C. Strip wiki comments (%% ... %%)
  src = src.replace(/%%[\s\S]*?%%/g, "");

  // D. Extract Footnote Definitions [^id]: ...
  const fnDefs = new Map();
  const fnOrder = [];
  const rawLines = src.split("\n");
  const keptLines = [];
  for (let i = 0; i < rawLines.length; i++) {
    const fm = rawLines[i].match(/^\[\^([^\]]+)\]:\s*(.*)$/);
    if (fm) {
      const fid = fm[1].trim();
      const buf = [fm[2]];
      while (i + 1 < rawLines.length && /^(?: {2,}|\t)/.test(rawLines[i + 1])) {
        buf.push(rawLines[++i].trim());
      }
      fnDefs.set(fid, buf.join(" ").trim());
      continue;
    }
    keptLines.push(rawLines[i]);
  }
  src = keptLines.join("\n");

  // E. Display Math ($$ ... $$) and Inline Math ($...$)
  src = src.replace(/\$\$([\s\S]+?)\$\$/g, (_, tex) => putBlock(renderTeXToHtml(tex.trim(), true)));
  src = src.replace(/(^|[^\\$])\$(?!\s)([^$\n]+?)(?<!\s)\$(?!\$)/g, (m, pre, tex) => {
    // Avoid false positives on currency like "$100 to $200"
    if (/^\d+(?:[.,]\d+)?$/.test(tex.trim())) return m;
    return `${pre}${putInline(renderTeXToHtml(tex.trim(), false))}`;
  });

  // F. Document & Image Embeds ![[target|size_or_alias]]
  src = src.replace(/!\[\[([^\]\n]+)\]\]/g, (_, rawInner) => {
    const [rawTarget, rawAlias] = rawInner.split(/\\?\|/, 2);
    const [tgtPath, tgtHeading] = (rawTarget || "").split("#", 2);
    const cleanTarget = (tgtPath || "").trim();
    const alias = (rawAlias || "").trim();
    if (IMG_EXT_RX.test(cleanTarget)) {
      let styleAttr = "";
      if (/^\d+(?:x\d+)?$/i.test(alias)) {
        const [w, h] = alias.toLowerCase().split("x");
        styleAttr = ` style="width:${w}px;${h ? `height:${h}px;object-fit:contain;` : ""}"`;
      }
      const altTxt = alias && !/^\d+(?:x\d+)?$/i.test(alias) ? alias : cleanTarget;
      return putInline(`<figure class="obs-img-embed"><img data-obs-asset="${escapeHtml(cleanTarget)}" alt="${escapeHtml(altTxt)}"${styleAttr} /><figcaption>${escapeHtml(altTxt)}</figcaption></figure>`);
    }
    return putBlock(
      `<div class="obs-embed-card" data-obs-embed="${escapeHtml(cleanTarget)}" data-obs-heading="${escapeHtml((tgtHeading || "").trim())}">` +
      `<div class="obs-embed-head"><span class="obs-embed-title">📎 ${escapeHtml(alias || cleanTarget)}${tgtHeading ? ` › ${escapeHtml(tgtHeading)}` : ""}</span><a class="wikilink" data-card="${escapeHtml(cleanTarget)}" data-heading="${escapeHtml((tgtHeading || "").trim())}" href="javascript:void(0)">打开原卡 →</a></div>` +
      `<div class="obs-embed-body"><span class="muted-sm">正在加载嵌入内容…</span></div></div>`
    );
  });

  // G. Wikilinks [[target#heading|alias]]
  src = src.replace(/\[\[([^\]\n]+)\]\]/g, (_, rawInner) => {
    const [rawTarget, rawAlias] = rawInner.split(/\\?\|/, 2);
    const [tgtPath, tgtHeading] = (rawTarget || "").split("#", 2);
    const cleanTarget = (tgtPath || "").trim();
    const cleanHeading = (tgtHeading || "").trim();
    const label = (rawAlias || "").trim() || (cleanTarget ? (cleanHeading ? `${cleanTarget} › ${cleanHeading}` : cleanTarget) : cleanHeading);
    return putInline(`<a class="wikilink" data-card="${escapeHtml(cleanTarget)}" data-heading="${escapeHtml(cleanHeading)}" href="javascript:void(0)">${escapeHtml(label)}</a>`);
  });

  // H. Footnote inline references [^id]
  src = src.replace(/\[\^([^\]]+)\]/g, (m, fidRaw) => {
    const fid = fidRaw.trim();
    if (!fnDefs.has(fid)) return m;
    if (!fnOrder.includes(fid)) fnOrder.push(fid);
    const num = fnOrder.indexOf(fid) + 1;
    return putInline(`<sup class="obs-fn-ref"><a href="javascript:void(0)" data-fn-jump="${escapeHtml(fid)}" id="obs-fnref-${escapeHtml(fid)}">[${num}]</a></sup>`);
  });

  // I. Highlights ==@bookmark== and ==text== (preserve nested inline placeholder slots without escaping them)
  const _preserveSlotsInMark = (raw) => {
    const slotRx = new RegExp(`(<span\\s+${iSlotAttr}="\\d+"><\\/span>)`, "g");
    return raw.split(slotRx).map((part, idx) => (idx % 2 === 1 ? part : escapeHtml(part))).join("");
  };
  src = src.replace(/==@([^=\n]+?)==/g, (_, inner) => putInline(`<mark class="obs-mark obs-bookmark">@${_preserveSlotsInMark(inner.trim())}</mark>`));
  src = src.replace(/==([^=\n]+?)==/g, (_, inner) => putInline(`<mark class="obs-mark">${_preserveSlotsInMark(inner)}</mark>`));

  // J. Extended Task List Checkboxes (- [/], - [-], - [>], - [?], - [!], - [*], - [i], - [ ], - [x])
  src = src.replace(/^(\s*[-*+]\s+)\[([ xX/\-><?!*i])\](\s+)/gm, (_, lead, ch, sp) => {
    const tInfo = EXT_TASK_MAP[ch] || EXT_TASK_MAP[" "];
    return `${lead}${putInline(`<span class="obs-task-box is-${tInfo.cls}" data-task-state="${escapeHtml(ch)}">${tInfo.sym}</span>`)}${sp}`;
  });

  // K. Run marked.parse (GFM + tables + strikethrough + lists)
  let html = "";
  if (typeof window !== "undefined" && window.marked && typeof window.marked.parse === "function") {
    try {
      html = window.marked.parse(src, { gfm: true, breaks: true });
    } catch (_) {
      html = `<p>${escapeHtml(src).replace(/\n\n/g, "</p><p>").replace(/\n/g, "<br/>")}</p>`;
    }
  } else {
    html = `<p>${escapeHtml(src).replace(/\n\n/g, "</p><p>").replace(/\n/g, "<br/>")}</p>`;
  }

  // L. Strict Allowlist Sanitize & Hydrate Protected Slots + DOM Transforms
  const tpl = document.createElement("template");
  tpl.innerHTML = html;

  const sanitizeWalk = (node) => {
    Array.from(node.childNodes).forEach((ch) => {
      if (ch.nodeType === 1) {
        if (!SAFE_MD_TAGS.has(ch.tagName)) {
          ch.remove();
          return;
        }
        const isImg = ch.tagName === "IMG";
        Array.from(ch.attributes).forEach((attr) => {
          const nm = attr.name.toLowerCase();
          if (nm === bSlotAttr || nm === iSlotAttr) return;
          if (!SAFE_MD_ATTRS.has(nm)) {
            ch.removeAttribute(attr.name);
            return;
          }
          if (nm === "href" || nm === "src") {
            if (!isSafeMarkdownUrl(attr.value, isImg)) {
              ch.removeAttribute(attr.name);
            }
          }
        });
        sanitizeWalk(ch);
      }
    });
  };
  sanitizeWalk(tpl.content);

  // Restore block & inline slots (already HTML-safe, nonce-isolated)
  tpl.content.querySelectorAll(`[${bSlotAttr}]`).forEach((el) => {
    const idx = Number(el.getAttribute(bSlotAttr));
    const t2 = document.createElement("template");
    t2.innerHTML = blockSlots[idx] || "";
    el.replaceWith(t2.content);
  });
  tpl.content.querySelectorAll(`[${iSlotAttr}]`).forEach((el) => {
    const idx = Number(el.getAttribute(iSlotAttr));
    const t2 = document.createElement("template");
    t2.innerHTML = inlineSlots[idx] || "";
    el.replaceWith(t2.content);
  });

  // Transform Callouts (including nested!)
  transformCalloutsInDom(tpl.content);

  // Mark extended task <li> parents for clean styling & done/cancelled strikethrough
  tpl.content.querySelectorAll("li").forEach((li) => {
    const tb = li.querySelector(":scope > .obs-task-box, :scope > p > .obs-task-box");
    if (tb) {
      li.classList.add("obs-task-li");
      if (tb.classList.contains("is-done") || tb.classList.contains("is-cancelled")) {
        li.classList.add("is-completed");
      }
    }
  });

  // Add deduplicated heading anchor IDs for [[#Heading]] jumps
  const seenSlugs = new Map();
  let hIdx = 0;
  tpl.content.querySelectorAll("h1, h2, h3, h4, h5, h6").forEach((h) => {
    hIdx += 1;
    const txt = (h.textContent || "").trim();
    h.dataset.headingText = txt;
    const base = slugHeading(txt) || `section-${hIdx}`;
    const cnt = seenSlugs.get(base) || 0;
    seenSlugs.set(base, cnt + 1);
    h.id = cnt === 0 ? `obs-h-${base}` : `obs-h-${base}-${cnt + 1}`;
  });

  // Strip trailing block IDs (^block-id) onto data-block-id
  tpl.content.querySelectorAll("p, li").forEach((el) => {
    const last = el.lastChild;
    if (last && last.nodeType === 3) {
      const m = last.nodeValue.match(/\s+\^([A-Za-z0-9_-]{2,40})\s*$/);
      if (m) {
        el.dataset.blockId = m[1];
        last.nodeValue = last.nodeValue.slice(0, m.index);
      }
    }
  });

  // Enhance text nodes: bare Gewu Card IDs & #tags (never inside code/pre/a/math/mermaid/headings)
  const cardAndTagRx = /\b((?:ART|SRC|ATM|MOC|INQ|PRJ|SYS|PROC|DLV|DEC|MSG|REQ|PG|STG|SCN|GRP|CMP|THM|DAT|PT|SPEC|FIG|SLP)-[0-9a-zA-Z]{4,16})\b|(^|[\s(（[【,;，；])#([A-Za-z\u4e00-\u9fa5][A-Za-z0-9_\u4e00-\u9fa5/-]{0,36})/g;
  const skipTags = new Set(["CODE", "PRE", "A", "SVG", "MARK", "H1", "H2", "H3", "H4", "H5", "H6"]);
  const enhanceTextNodes = (rootNode) => {
    const walker = document.createTreeWalker(rootNode, NodeFilter.SHOW_TEXT);
    const toReplace = [];
    let tn;
    while ((tn = walker.nextNode())) {
      const val = tn.nodeValue;
      if (!val || (!val.includes("#") && !val.includes("-"))) continue;
      let p = tn.parentElement;
      let skip = false;
      while (p && p !== rootNode) {
        if (skipTags.has(p.tagName) || p.classList?.contains("obs-math-inline") || p.classList?.contains("obs-math-block") || p.classList?.contains("obs-mermaid-card")) {
          skip = true;
          break;
        }
        p = p.parentElement;
      }
      if (!skip) toReplace.push(tn);
    }
    for (let i = 0; i < toReplace.length; i++) {
      const ch = toReplace[i];
      const txt = ch.nodeValue || "";
      cardAndTagRx.lastIndex = 0;
      let m = cardAndTagRx.exec(txt);
      if (!m) continue;
      const frag = document.createDocumentFragment();
      let last = 0;
      do {
        if (m.index > last) frag.appendChild(document.createTextNode(txt.slice(last, m.index)));
        if (m[1]) {
          const a = document.createElement("a");
          a.className = "wikilink";
          a.href = "javascript:void(0)";
          a.dataset.card = m[1];
          a.textContent = m[1];
          frag.appendChild(a);
        } else {
          if (m[2]) frag.appendChild(document.createTextNode(m[2]));
          const sp = document.createElement("span");
          sp.className = "obs-tag";
          sp.textContent = `#${m[3]}`;
          frag.appendChild(sp);
        }
        last = cardAndTagRx.lastIndex;
      } while ((m = cardAndTagRx.exec(txt)) !== null);
      if (last < txt.length) frag.appendChild(document.createTextNode(txt.slice(last)));
      ch.replaceWith(frag);
    }
  };
  enhanceTextNodes(tpl.content);

  // Rewrite relative <img> src to lazy-resolved data-obs-asset, and relative .md <a> links
  tpl.content.querySelectorAll("img").forEach((img) => {
    const rawSrc = img.getAttribute("src") || "";
    if (rawSrc && !/^(?:https?:|data:|\/api\/)/i.test(rawSrc)) {
      img.dataset.obsAsset = rawSrc.replace(/^\.\//, "");
      img.removeAttribute("src");
    }
  });
  tpl.content.querySelectorAll("a:not(.wikilink)").forEach((a) => {
    const href = a.getAttribute("href") || "";
    if (href && !/^(?:https?:|mailto:|#|javascript:)/i.test(href)) {
      a.dataset.obsRelLink = href.replace(/^\.\//, "");
      a.setAttribute("href", "javascript:void(0)");
    } else if (/^https?:/i.test(href)) {
      a.setAttribute("target", "_blank");
      a.setAttribute("rel", "noopener noreferrer");
    }
  });

  // Wrap tables cleanly
  tpl.content.querySelectorAll("table").forEach((tbl) => {
    if (tbl.parentElement?.classList?.contains("md-table-wrap")) return;
    const wrap = document.createElement("div");
    wrap.className = "md-table-wrap";
    tbl.replaceWith(wrap);
    wrap.appendChild(tbl);
  });

  // Append Footnotes Section
  if (fnOrder.length) {
    const fnSec = document.createElement("section");
    fnSec.className = "obs-footnotes";
    const ol = document.createElement("ol");
    fnOrder.forEach((fid) => {
      const li = document.createElement("li");
      li.id = `obs-fn-${fid}`;
      li.innerHTML = `<span>${escapeHtml(fnDefs.get(fid) || "")}</span> <a href="javascript:void(0)" class="obs-fn-back" data-fn-back="${escapeHtml(fid)}" title="返回正文">↩</a>`;
      ol.appendChild(li);
    });
    fnSec.appendChild(ol);
    tpl.content.appendChild(fnSec);
  }

  return tpl.innerHTML;
}

// ================= 7. Interactive Hydration (Embeds, Images, Copy, Mermaid Toggle, Anchors) =================

export function scrollToMarkdownHeading(containerEl, headingText) {
  if (!containerEl || !headingText) return false;
  const clean = String(headingText || "").trim();
  if (clean.startsWith("^")) {
    const blk = containerEl.querySelector(`[data-block-id="${CSS.escape(clean.slice(1))}"]`);
    if (blk) { blk.scrollIntoView({ behavior: "smooth", block: "center" }); return true; }
  }
  const slug = `obs-h-${slugHeading(clean)}`;
  const byId = containerEl.querySelector(`#${CSS.escape(slug)}`);
  if (byId) { byId.scrollIntoView({ behavior: "smooth", block: "start" }); return true; }
  const hit = Array.from(containerEl.querySelectorAll("h1,h2,h3,h4,h5,h6")).find(
    (h) => (h.dataset.headingText || h.textContent || "").trim().toLowerCase() === clean.toLowerCase()
  );
  if (hit) { hit.scrollIntoView({ behavior: "smooth", block: "start" }); return true; }
  return false;
}

const _CARD_RESOLVE_CACHE = new Map();
const _CARD_RESOLVE_TTL_MS = 30000;
async function _cachedResolveCard(apiGet, id, domain, activeFile) {
  const key = `${domain}|${activeFile}|${id}`;
  const now = Date.now();
  const hit = _CARD_RESOLVE_CACHE.get(key);
  if (hit && (now - hit.ts) < _CARD_RESOLVE_TTL_MS) return hit.val;
  const r = await apiGet(`/api/cards/resolve?id=${encodeURIComponent(id)}&domain=${encodeURIComponent(domain)}&from=${encodeURIComponent(activeFile)}`);
  if (_CARD_RESOLVE_CACHE.size >= 256) {
    _CARD_RESOLVE_CACHE.delete(_CARD_RESOLVE_CACHE.keys().next().value);
  }
  _CARD_RESOLVE_CACHE.set(key, { ts: now, val: r });
  return r;
}

export function hydrateMarkdownView(containerEl, { activeFile = "", domain = "", apiGet, onOpenFile, onOpenCard, depth = 0, allowDataviewJs = true } = {}) {
  if (!containerEl) return;

  // 1. Code copy buttons (with HTTP LAN fallback)
  containerEl.querySelectorAll("[data-copy-code]").forEach((btn) => {
    btn.onclick = async (e) => {
      e.stopPropagation();
      const box = btn.closest(".obs-code-block, .obs-mermaid-card, .obs-dv-card");
      const codeEl = box?.querySelector("code");
      const txt = codeEl?.textContent || "";
      const ok = await copyTextSafe(txt);
      const orig = btn.textContent;
      btn.textContent = ok ? "✓ 已复制" : "复制失败";
      setTimeout(() => { btn.textContent = orig; }, 1600);
    };
  });

  // 2. Mermaid diagram / source toggle
  containerEl.querySelectorAll("[data-mermaid-toggle]").forEach((btn) => {
    btn.onclick = (e) => {
      e.stopPropagation();
      const card = btn.closest(".obs-mermaid-card");
      const view = card?.querySelector(".obs-mermaid-view");
      const src = card?.querySelector(".obs-mermaid-src");
      if (!view || !src) return;
      const showSrc = src.classList.contains("hidden");
      view.classList.toggle("hidden", showSrc);
      src.classList.toggle("hidden", !showSrc);
      btn.textContent = showSrc ? "查看图表" : "查看源码";
    };
  });

  // 2b. DataviewJS declarative rendering & source toggle (disabled in chat, embeds, and peer mounts)
  const dvCards = Array.from(containerEl.querySelectorAll(".obs-dv-card[data-obs-dvjs]"));
  if (dvCards.length) {
    dvCards.forEach((card) => {
      const toggleBtn = card.querySelector("[data-dv-toggle]");
      if (toggleBtn) {
        toggleBtn.onclick = (e) => {
          e.stopPropagation();
          const view = card.querySelector(".obs-dv-view");
          const src = card.querySelector(".obs-dv-src");
          if (!view || !src) return;
          const showSrc = src.classList.contains("hidden");
          view.classList.toggle("hidden", showSrc);
          src.classList.toggle("hidden", !showSrc);
          toggleBtn.textContent = showSrc ? "查看渲染" : "查看源码";
        };
      }
    });
    const isPeerMount = String(activeFile || "").startsWith("_peer-mounts/");
    if (!allowDataviewJs || depth > 0 || isPeerMount) {
      dvCards.forEach((card) => {
        const view = card.querySelector(".obs-dv-view");
        if (view) view.innerHTML = `<div class="obs-dv-empty">（当前上下文已禁用 DataviewJS 执行，可点击右上角「查看源码」）</div>`;
      });
    } else if (apiGet && activeFile) {
      apiGet(`/api/dataview/pages?path=${encodeURIComponent(activeFile)}`).then((pl) => {
        if (!containerEl.isConnected) return;
        dvCards.forEach((card) => {
          const view = card.querySelector(".obs-dv-view");
          const codeEl = card.querySelector(".obs-dv-src code");
          if (!view || !codeEl || !card.isConnected) return;
          if (!pl || !pl.ok) {
            view.innerHTML = `<div class="obs-dv-err">无法加载当前目录索引数据（${escapeHtml(pl?.message || pl?.error_code || "未知错误")}）</div>`;
            return;
          }
          executeDataviewJsBlock(codeEl.textContent || "", pl, view, { onOpenFile });
        });
      }).catch((err) => {
        if (!containerEl.isConnected) return;
        dvCards.forEach((card) => {
          const view = card.querySelector(".obs-dv-view");
          if (view) view.innerHTML = `<div class="obs-dv-err">加载 DataviewJS 数据失败：${escapeHtml(err?.message || String(err))}</div>`;
        });
      });
    } else {
      dvCards.forEach((card) => {
        const view = card.querySelector(".obs-dv-view");
        if (view) view.innerHTML = `<div class="obs-dv-empty">（当前预览上下文未绑定目录，请点击右上角「查看源码」）</div>`;
      });
    }
  }

  // 3. Footnote jumps & back-links
  containerEl.querySelectorAll("[data-fn-jump]").forEach((a) => {
    a.onclick = (e) => {
      e.preventDefault();
      containerEl.querySelector(`#obs-fn-${CSS.escape(a.dataset.fnJump)}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    };
  });
  containerEl.querySelectorAll("[data-fn-back]").forEach((a) => {
    a.onclick = (e) => {
      e.preventDefault();
      containerEl.querySelector(`#obs-fnref-${CSS.escape(a.dataset.fnBack)}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    };
  });

  // 4. Relative Markdown links ([label](./other.md))
  containerEl.querySelectorAll("[data-obs-rel-link]").forEach((a) => {
    a.onclick = async (e) => {
      e.preventDefault();
      const target = a.dataset.obsRelLink;
      if (!target || !apiGet) return;
      const [pathPart, hashPart] = target.split("#", 2);
      const r = await apiGet(`/api/cards/resolve?id=${encodeURIComponent(pathPart)}&domain=${encodeURIComponent(domain)}&from=${encodeURIComponent(activeFile)}`);
      if (r && r.ok && r.rel_path && onOpenFile) {
        onOpenFile(r.rel_path, hashPart || "");
      }
    };
  });

  // 5. Resolve relative / asset images (![[pic.png]] & ![alt](assets/pic.png))
  if (apiGet) {
    containerEl.querySelectorAll("img[data-obs-asset]").forEach(async (img) => {
      const asset = img.dataset.obsAsset;
      if (!asset) return;
      const r = await _cachedResolveCard(apiGet, asset, domain, activeFile);
      if (!img.isConnected) return;
      if (r && r.ok && r.rel_path) {
        img.src = `/api/volumes/raw?path=${encodeURIComponent(r.rel_path)}`;
      } else {
        img.classList.add("obs-img-missing");
        img.alt = `未找到图片：${asset}`;
      }
    });
  }

  // 6. Live Document Transclusion (![[OtherNote]]) with cycle guard (depth <= 1)
  if (apiGet && depth < 2) {
    containerEl.querySelectorAll(".obs-embed-card[data-obs-embed]").forEach(async (card) => {
      const target = card.dataset.obsEmbed;
      const heading = card.dataset.obsHeading || "";
      const bodyEl = card.querySelector(".obs-embed-body");
      if (!target || !bodyEl) return;
      const r = await _cachedResolveCard(apiGet, target, domain, activeFile);
      if (!card.isConnected || !bodyEl.isConnected) return;
      if (!r || !r.ok || !r.rel_path) {
        bodyEl.innerHTML = `<div class="muted-sm">未找到嵌入文档：${escapeHtml(target)}</div>`;
        return;
      }
      const doc = await apiGet(`/api/cards/read?path=${encodeURIComponent(r.rel_path)}`);
      if (!card.isConnected || !bodyEl.isConnected) return;
      if (!doc || !doc.ok) {
        bodyEl.innerHTML = `<div class="muted-sm">无法读取嵌入文档：${escapeHtml(r.rel_path)}</div>`;
        return;
      }
      const { body } = parseMarkdownFrontmatter(doc.content || "");
      bodyEl.innerHTML = renderRichMarkdown(body);
      hydrateMarkdownView(bodyEl, { activeFile: r.rel_path, domain, apiGet, onOpenFile, onOpenCard, depth: depth + 1, allowDataviewJs: false });
      if (heading) scrollToMarkdownHeading(bodyEl, heading);
    });
  }
}
