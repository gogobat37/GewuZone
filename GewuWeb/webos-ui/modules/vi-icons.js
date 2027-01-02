// Gewu WebOS Visual Identity (VI) Inline SVG Icon Library
// Geometry & color tokens sourced verbatim from docs/vi-assets/svg/*.svg
// Outer G-frame uses currentColor so every WorkPod & brand mark adapts seamlessly to light & dark themes.

const G_FRAME_512 =
  "M 152 64 L 360 64 A 88 88 0 0 1 448 152 L 448 193 A 11 11 0 0 1 437 204 L 415 204 A 11 11 0 0 1 404 193 L 404 152 A 44 44 0 0 0 360 108 L 152 108 A 44 44 0 0 0 108 152 L 108 360 A 44 44 0 0 0 152 404 L 360 404 A 44 44 0 0 0 404 360 L 404 300 A 4 4 0 0 0 400 296 L 365 296 A 11 11 0 0 1 354 285 L 354 263 A 11 11 0 0 1 365 252 L 437 252 A 11 11 0 0 1 448 263 L 448 360 A 88 88 0 0 1 360 448 L 152 448 A 88 88 0 0 1 64 360 L 64 152 A 88 88 0 0 1 152 64 Z";

const GEWU_DIAMOND_LEFT =
  "M 240.69 185.31 A 16.00 16.00 0 0 1 263.31 185.31 L 322.69 244.69 A 16.00 16.00 0 0 1 322.69 267.31 L 263.31 326.69 A 16.00 16.00 0 0 1 240.69 326.69 L 181.31 267.31 A 16.00 16.00 0 0 1 181.31 244.69 Z";

const GEWU_DIAMOND_RIGHT =
  "M 252.00 180.63 A 16.00 16.00 0 0 1 263.31 185.31 L 322.69 244.69 A 16.00 16.00 0 0 1 322.69 267.31 L 263.31 326.69 A 16.00 16.00 0 0 1 252.00 331.37 Z";

const POD_INNER_SVG = Object.freeze({
  product:
    `<rect x="176" y="182" width="132" height="118" rx="18" fill="#8B5CF6" opacity="0.42"/>` +
    `<rect x="198" y="206" width="132" height="118" rx="18" fill="#6256F9"/>` +
    `<circle cx="226" cy="234" r="8" fill="#FFFFFF"/>` +
    `<rect x="244" y="228" width="60" height="12" rx="6" fill="#FFFFFF" opacity="0.88"/>` +
    `<rect x="218" y="258" width="92" height="44" rx="10" fill="#FFFFFF" opacity="0.24"/>`,

  research:
    `<line x1="212" y1="214" x2="296" y2="214" stroke="#0284C7" stroke-width="16" stroke-linecap="round"/>` +
    `<line x1="212" y1="214" x2="212" y2="298" stroke="#0284C7" stroke-width="16" stroke-linecap="round"/>` +
    `<line x1="212" y1="298" x2="296" y2="298" stroke="#38BDF8" stroke-width="16" stroke-linecap="round"/>` +
    `<line x1="212" y1="214" x2="296" y2="298" stroke="#38BDF8" stroke-width="14" stroke-linecap="round"/>` +
    `<circle cx="212" cy="214" r="24" fill="#0284C7"/>` +
    `<circle cx="296" cy="214" r="22" fill="#38BDF8"/>` +
    `<circle cx="212" cy="298" r="22" fill="#0284C7"/>` +
    `<circle cx="296" cy="298" r="24" fill="#0284C7"/>`,

  ticket:
    `<path fill="#059669" d="M 192 184 L 312 184 A 16 16 0 0 1 328 200 L 328 236 A 20 20 0 0 0 328 276 L 328 312 A 16 16 0 0 1 312 328 L 192 328 A 16 16 0 0 1 176 312 L 176 276 A 20 20 0 0 0 176 236 L 176 200 A 16 16 0 0 1 192 184 Z"/>` +
    `<path d="M 224 258 L 245 279 L 286 236" stroke="#FFFFFF" stroke-width="20" stroke-linecap="round" stroke-linejoin="round" fill="none"/>`,

  audit:
    `<path fill="#DC2626" d="M 252 168 L 324 198 L 324 264 C 324 306 292 338 252 352 C 212 338 180 306 180 264 L 180 198 Z"/>` +
    `<circle cx="252" cy="254" r="30" fill="#FFFFFF"/>` +
    `<circle cx="252" cy="254" r="14" fill="#F43F5E"/>`,

  forge:
    `<rect x="180" y="182" width="144" height="52" rx="14" fill="#D97706"/>` +
    `<path fill="#F59E0B" d="M 196 254 L 308 254 L 326 326 A 10 10 0 0 1 316 338 L 188 338 A 10 10 0 0 1 178 326 Z"/>`,

  compile:
    `<line x1="184" y1="204" x2="256" y2="256" stroke="#7C3AED" stroke-width="15" stroke-linecap="round"/>` +
    `<line x1="184" y1="308" x2="256" y2="256" stroke="#7C3AED" stroke-width="15" stroke-linecap="round"/>` +
    `<line x1="256" y1="256" x2="332" y2="216" stroke="#A78BFA" stroke-width="15" stroke-linecap="round"/>` +
    `<line x1="256" y1="256" x2="332" y2="296" stroke="#A78BFA" stroke-width="15" stroke-linecap="round"/>` +
    `<circle cx="184" cy="204" r="20" fill="#7C3AED"/>` +
    `<circle cx="184" cy="308" r="20" fill="#7C3AED"/>` +
    `<rect x="234" y="234" width="44" height="44" rx="10" fill="#6D28D9"/>` +
    `<circle cx="332" cy="216" r="18" fill="#A78BFA"/>` +
    `<circle cx="332" cy="296" r="18" fill="#A78BFA"/>`,

  mark:
    `<path class="vi-accent-primary" fill="#6256F9" d="${GEWU_DIAMOND_LEFT}"/>` +
    `<path class="vi-accent-secondary" fill="#8B5CF6" d="${GEWU_DIAMOND_RIGHT}"/>`,

  mono:
    `<path fill="currentColor" d="${GEWU_DIAMOND_LEFT}"/>`,
});

const CHRONICLE_SEAL_INNER =
  `<rect class="vi-seal-bg" x="64" y="64" width="384" height="384" rx="56" stroke="#991B1B" stroke-width="26" fill="#FEF2F2"/>` +
  `<rect x="104" y="104" width="304" height="304" rx="32" stroke="#DC2626" stroke-width="8" stroke-dasharray="16 10" fill="none" opacity="0.55"/>` +
  `<line x1="256" y1="124" x2="256" y2="388" stroke="#DC2626" stroke-width="8" opacity="0.35"/>` +
  `<text x="180" y="236" text-anchor="middle" fill="#991B1B" font-family="'Noto Serif CJK SC','Songti SC',Georgia,serif" font-size="98" font-weight="700">格</text>` +
  `<text x="180" y="356" text-anchor="middle" fill="#991B1B" font-family="'Noto Serif CJK SC','Songti SC',Georgia,serif" font-size="98" font-weight="700">物</text>` +
  `<text x="332" y="256" text-anchor="middle" fill="#991B1B" font-family="'Noto Serif CJK SC','Songti SC',Georgia,serif" font-size="98" font-weight="700">志</text>` +
  `<path fill="#DC2626" d="M 332 308 L 360 336 L 332 364 L 304 336 Z"/>`;

const UI_STROKE_ICONS = Object.freeze({
  "folder-plus":
    `<path d="M12 11v6"/><path d="M9 14h6"/><path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>`,
  "file-plus":
    `<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M9 15h6"/><path d="M12 12v6"/>`,
  "folder-open":
    `<path d="m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2"/>`,
  "trash":
    `<path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/><line x1="10" x2="10" y1="11" y2="17"/><line x1="14" x2="14" y1="11" y2="17"/>`,
  "expand-toggle":
    `<path d="m7 15 5 5 5-5"/><path d="m7 9 5-5 5 5"/>`,
  "refresh":
    `<path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/>`,
});

// Cache rendered SVG markup by (kind, size, extraClass) to avoid repeated string allocation
const _svgCache = new Map();

export function resolvePodIconKey(dom) {
  const id = String(dom?.domain_id || dom?.cli_alias || dom || "").toLowerCase();
  if (id.includes("product")) return "product";
  if (id.includes("research") || id.includes("atlas")) return "research";
  if (id.includes("ticket")) return "ticket";
  if (id.includes("audit")) return "audit";
  if (id.includes("forge")) return "forge";
  if (id.includes("compile") || id === "semc" || id.includes("semc")) return "compile";
  return "mark";
}

export function viIconHtml(kind, size = 18, extraClass = "") {
  const k = String(kind || "mark");
  const sz = Math.max(12, Math.min(96, Number(size) || 18));
  const cls = String(extraClass || "").trim();
  const cacheKey = `${k}|${sz}|${cls}`;
  const cached = _svgCache.get(cacheKey);
  if (cached) return cached;

  let svg = "";
  if (k === "topbar") {
    svg =
      `<svg class="vi-svg vi-topbar-svg${cls ? " " + cls : ""}" viewBox="0 0 24 24" width="${sz}" height="${sz}" fill="none" aria-hidden="true">` +
      `<path fill="currentColor" d="M 7.0 2.5 L 17.0 2.5 A 4.5 4.5 0 0 1 21.5 7.0 L 21.5 8.9 A 0.6 0.6 0 0 1 20.9 9.5 L 19.7 9.5 A 0.6 0.6 0 0 1 19.1 8.9 L 19.1 7.0 A 2.1 2.1 0 0 0 17.0 4.9 L 7.0 4.9 A 2.1 2.1 0 0 0 4.9 7.0 L 4.9 17.0 A 2.1 2.1 0 0 0 7.0 19.1 L 17.0 19.1 A 2.1 2.1 0 0 0 19.1 17.0 L 19.1 14.3 A 0.2 0.2 0 0 0 18.9 14.1 L 17.1 14.1 A 0.6 0.6 0 0 1 16.5 13.5 L 16.5 12.3 A 0.6 0.6 0 0 1 17.1 11.7 L 20.9 11.7 A 0.6 0.6 0 0 1 21.5 12.3 L 21.5 17.0 A 4.5 4.5 0 0 1 17.0 21.5 L 7.0 21.5 A 4.5 4.5 0 0 1 2.5 17.0 L 2.5 7.0 A 4.5 4.5 0 0 1 7.0 2.5 Z"/>` +
      `<path class="vi-accent-primary" fill="#6256F9" d="M 11.27 8.38 A 0.75 0.75 0 0 1 12.33 8.38 L 15.42 11.47 A 0.75 0.75 0 0 1 15.42 12.53 L 12.33 15.62 A 0.75 0.75 0 0 1 11.27 15.62 L 8.18 12.53 A 0.75 0.75 0 0 1 8.18 11.47 Z"/>` +
      `<path class="vi-accent-secondary" fill="#8B5CF6" d="M 11.80 8.16 A 0.75 0.75 0 0 1 12.33 8.38 L 15.42 11.47 A 0.75 0.75 0 0 1 15.42 12.53 L 12.33 15.62 A 0.75 0.75 0 0 1 11.80 15.84 Z"/>` +
      `</svg>`;
  } else if (k === "chronicle" || k === "journal") {
    svg =
      `<svg class="vi-svg vi-chronicle-svg${cls ? " " + cls : ""}" viewBox="0 0 512 512" width="${sz}" height="${sz}" fill="none" aria-hidden="true">` +
      CHRONICLE_SEAL_INNER +
      `</svg>`;
  } else if (Object.prototype.hasOwnProperty.call(UI_STROKE_ICONS, k)) {
    svg =
      `<svg class="vi-svg vi-ui-svg${cls ? " " + cls : ""}" viewBox="0 0 24 24" width="${sz}" height="${sz}" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">` +
      UI_STROKE_ICONS[k] +
      `</svg>`;
  } else {
    const inner = Object.prototype.hasOwnProperty.call(POD_INNER_SVG, k)
      ? POD_INNER_SVG[k]
      : POD_INNER_SVG.mark;
    svg =
      `<svg class="vi-svg vi-pod-svg vi-pod-${k}${cls ? " " + cls : ""}" viewBox="0 0 512 512" width="${sz}" height="${sz}" fill="none" aria-hidden="true">` +
      `<path class="vi-g-frame" fill="currentColor" d="${G_FRAME_512}"/>` +
      inner +
      `</svg>`;
  }
  const out = `<span class="vi-ico-wrap" aria-hidden="true">${svg}</span>`;
  _svgCache.set(cacheKey, out);
  return out;
}

export function domainIconHtml(dom, size = 18, extraClass = "") {
  return viIconHtml(resolvePodIconKey(dom), size, extraClass);
}

export function domainIconText(dom) {
  const k = resolvePodIconKey(dom);
  if (k === "product") return "📱";
  if (k === "research") return "🧭";
  if (k === "ticket") return "🎫";
  if (k === "audit") return "🛡️";
  if (k === "forge") return "⚒️";
  if (k === "compile") return "🧬";
  const id = String(dom?.domain_id || dom || "").toLowerCase();
  if (id.includes("legal") || id.includes("contract")) return "⚖️";
  if (dom?.is_overlay) return "✨";
  return "🏛️";
}
