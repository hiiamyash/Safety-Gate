// Shared helpers. All text from the audit log is untrusted: it is only ever inserted with
// textContent (h() below), never as HTML.

export function h(tag, attrs, ...kids) {
  const svg = tag.startsWith("svg:");
  const el = svg ? document.createElementNS("http://www.w3.org/2000/svg", tag.slice(4)) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.setAttribute("class", v);
    // styles go through CSSOM: the CSP (style-src 'self') blocks style="" attributes
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k === "style") el.style.cssText = v;
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(el.dataset, v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  add(el, kids);
  return el;
}

function add(el, kids) {
  for (const k of kids) {
    if (k === null || k === undefined || k === false) continue;
    if (Array.isArray(k)) add(el, k);
    else el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  }
}

export const s = (tag, attrs, ...kids) => h("svg:" + tag, attrs, ...kids);
export const clear = (el) => { while (el.firstChild) el.firstChild.remove(); return el; };

// ------------------------------------------------------------------ icons (stroke, 24 grid)

const ICONS = {
  overview: "M3 13h8V3H3zM13 21h8V11h-8zM3 21h8v-6H3zM13 3v6h8V3z",
  search: "M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM21 21l-5-5",
  plant: "M5 3h14v14a4 4 0 0 1-4 4H9a4 4 0 0 1-4-4zM5 11h14",
  alarm: "M12 3l9 16H3zM12 10v4M12 17h.01",
  approval: "M9 12l2 2 4-4M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7z",
  sources: "M4 6h16M4 12h16M4 18h10M18 16l2 2-2 2",
  rules: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
  integrity: "M7 11V7a5 5 0 0 1 10 0v4M5 11h14v10H5zM12 15v2",
  check: "M5 12l5 5L20 7",
  x: "M6 6l12 12M18 6L6 18",
  ok: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM8 12l3 3 5-6",
  block: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM6 6l12 12",
  warn: "M12 3l9 16H3zM12 10v4M12 17h.01",
  info: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 11v5M12 8h.01",
  clock: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 7v5l3 2",
  download: "M12 4v11M7 10l5 5 5-5M5 20h14",
  refresh: "M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7",
  sun: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4",
  moon: "M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z",
  menu: "M4 6h16M4 12h16M4 18h16",
  play: "M7 4l13 8-13 8z",
  pause: "M7 4h4v16H7zM14 4h4v16h-4z",
  star: "M12 3l2.8 5.8 6.2.9-4.5 4.4 1 6.3L12 17.5 6.5 20.4l1-6.3L3 9.7l6.2-.9z",
  key: "M15 7a4 4 0 1 1-3.9 5H3v3h3v3h3v-3h2.1A4 4 0 0 1 15 7z",
  link: "M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1",
  chevron: "M9 6l6 6-6 6",
  shield: "M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7z",
};

export function icon(name, cls = "") {
  return s("svg", { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 1.8,
    "stroke-linecap": "round", "stroke-linejoin": "round", class: cls, "aria-hidden": "true" },
    s("path", { d: ICONS[name] || ICONS.info }));
}

// ------------------------------------------------------------------ status vocabulary

// decision -> status role; colour never stands alone: icon + label everywhere
export const DECISION = {
  allowed: { role: "good", label: "Allowed", icon: "ok", color: "var(--good)" },
  blocked: { role: "critical", label: "Blocked", icon: "block", color: "var(--critical)" },
  plc_error: { role: "warning", label: "PLC error", icon: "warn", color: "var(--warning)" },
  bypassed: { role: "serious", label: "Passed, protection off", icon: "warn", color: "var(--serious)" },
  info: { role: "info", label: "Info", icon: "info", color: "var(--text-tertiary)" },
};
export const SEVERITY = {
  critical: { label: "Critical", icon: "block", color: "var(--critical)", rank: 0 },
  serious: { label: "Serious", icon: "warn", color: "var(--serious)", rank: 1 },
  warning: { label: "Warning", icon: "warn", color: "var(--warning)", rank: 2 },
  cleared: { label: "Cleared", icon: "ok", color: "var(--text-tertiary)", rank: 3 },
};
// Gate checks, in build-plan order; fixed categorical slots
export const CHECKS = {
  rule: { label: "Rules", n: 1, color: "var(--check-rule)" },
  model: { label: "Process model", n: 2, color: "var(--check-model)" },
  type: { label: "Deny by default", n: 3, color: "var(--check-type)" },
  approval: { label: "Human approval", n: 4, color: "var(--check-approval)" },
};

export function decisionBadge(d) {
  const m = DECISION[d] || { role: "info", label: d || "-", icon: "info" };
  return h("span", { class: `status ${m.role}` }, icon(m.icon), m.label);
}
export function severityBadge(sev) {
  const m = SEVERITY[sev] || SEVERITY.warning;
  return h("span", { class: `status ${sev}` }, icon(m.icon), m.label);
}
export function checkTag(c) {
  if (!c) return h("span", { class: "faint" }, "-");
  const m = CHECKS[c] || { label: c, color: "var(--series-5)" };
  return h("span", { class: "check-tag" }, h("span", { class: "swatch", style: { background: m.color } }), m.label);
}
export function ruleId(r) {
  return r ? h("span", { class: "rule-id" }, r) : h("span", { class: "faint" }, "-");
}

// ------------------------------------------------------------------ formatting

const pad = (n) => String(n).padStart(2, "0");
export function fmtTime(ts, withDate = true) {
  if (ts === null || ts === undefined) return "-";
  const d = new Date(ts * 1000);
  const t = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${String(d.getMilliseconds()).padStart(3, "0")}`;
  return withDate ? `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${t}` : t;
}
export function fmtShort(ts, span) {
  const d = new Date(ts * 1000);
  if (span >= 172800) return `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  if (span >= 60) return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}
export function ago(ts) {
  if (!ts) return "never";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return `${Math.round(s)} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${(s / 3600).toFixed(1)} h ago`;
  return `${(s / 86400).toFixed(1)} d ago`;
}
export function dur(s) {
  if (s < 60) return `${Math.round(s)} s`;
  if (s < 3600) return `${Math.round(s / 60)} min`;
  if (s < 86400) return `${+(s / 3600).toFixed(1)} h`;
  return `${+(s / 86400).toFixed(1)} d`;
}
export const fmtN = (n) => (n === null || n === undefined ? "-" : Number(n).toLocaleString());

// ------------------------------------------------------------------ api

export async function api(path, opts = {}) {
  const headers = { Accept: "application/json", ...(opts.body ? { "Content-Type": "application/json" } : {}), ...(opts.headers || {}) };
  const r = await fetch(path, { ...opts, headers, credentials: "same-origin" });
  let body = null;
  try { body = await r.json(); } catch { /* not json */ }
  if (r.status === 401 && !["/api/session", "/api/login"].includes(path) && document.querySelector(".shell")) {
    location.reload();          // session expired: back to the sign-in page
  }
  if (!r.ok) {
    const e = new Error((body && body.error) || `${r.status} ${r.statusText}`);
    e.status = r.status;
    e.body = body;
    throw e;
  }
  return body;
}

export function toast(msg, kind = "") {
  const el = h("div", { class: `toast ${kind}`, role: "status" }, msg);
  document.getElementById("toasts").append(el);
  setTimeout(() => el.remove(), 4500);
}

// ------------------------------------------------------------------ tooltip

let tipEl = null;
export function tip(x, y, build) {
  if (!tipEl) { tipEl = h("div", { class: "tooltip" }); document.body.append(tipEl); }
  clear(tipEl);
  build(tipEl);
  tipEl.style.display = "block";
  const r = tipEl.getBoundingClientRect();
  let left = x + 14, top = y + 14;
  if (left + r.width > innerWidth - 8) left = x - r.width - 14;
  if (top + r.height > innerHeight - 8) top = y - r.height - 14;
  tipEl.style.left = `${Math.max(8, left)}px`;
  tipEl.style.top = `${Math.max(8, top)}px`;
}
export function untip() { if (tipEl) tipEl.style.display = "none"; }
export function tipRow(color, value, label, line = true) {
  return h("div", { class: "tt-row" },
    color ? h("i", { class: line ? "keyline" : "swatch", style: { background: color } }) : null,
    h("b", {}, value), h("span", {}, label));
}

// ------------------------------------------------------------------ drawer / modal

export function drawer(title, body, actions) {
  const close = () => { scrim.remove(); panel.remove(); removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  const scrim = h("div", { class: "drawer-scrim", onclick: close });
  const panel = h("aside", { class: "drawer", role: "dialog", "aria-label": title },
    h("div", { class: "drawer-h" }, h("h3", {}, title), h("div", { class: "row", style: { marginLeft: "auto" } },
      actions || null, h("button", { class: "btn icon ghost", title: "Close (Esc)", onclick: close }, icon("x")))),
    h("div", { class: "drawer-b" }, body));
  addEventListener("keydown", onKey);
  document.body.append(scrim, panel);
  return close;
}

export function modal(title, body, buttons) {
  const close = () => scrim.remove();
  const scrim = h("div", { class: "modal-scrim", onclick: (e) => { if (e.target === scrim) close(); } },
    h("div", { class: "modal", role: "dialog", "aria-label": title },
      h("div", { class: "modal-h" }, title), h("div", { class: "modal-b" }, body),
      h("div", { class: "modal-f" }, buttons(close))));
  document.body.append(scrim);
  return close;
}

// ------------------------------------------------------------------ tables

// cols: [{key, label, render?(row), cls?, sort?: (row)=>value}]
export function table(cols, rows, { onRow, empty = "No results", sortable = true, rowClass } = {}) {
  let sortKey = null, dir = 1;
  const tbody = h("tbody");
  const draw = () => {
    clear(tbody);
    let rs = rows;
    if (sortKey) {
      const c = cols.find((c) => c.key === sortKey);
      const get = c.sort || ((r) => r[c.key]);
      rs = [...rows].sort((a, b) => {
        const x = get(a), y = get(b);
        return (x === y ? 0 : x === null || x === undefined ? 1 : y === null || y === undefined ? -1 : x < y ? -1 : 1) * dir;
      });
    }
    if (!rs.length) tbody.append(h("tr", {}, h("td", { colspan: cols.length, class: "empty" }, empty)));
    for (const r of rs) {
      tbody.append(h("tr", { class: [onRow ? "clickable" : "", rowClass ? rowClass(r) : ""].join(" "),
        onclick: onRow ? () => onRow(r) : null },
        cols.map((c) => h("td", { class: c.cls || "" }, c.render ? c.render(r) : (r[c.key] ?? "")))));
    }
  };
  const head = h("tr", {}, cols.map((c) => h("th", {
    class: `${c.cls || ""} ${sortable && c.key ? "sortable" : ""}`,
    onclick: sortable && c.key ? () => { dir = sortKey === c.key ? -dir : -1; sortKey = c.key; draw(); } : null,
  }, c.label)));
  draw();
  return h("div", { class: "tbl-wrap" }, h("table", { class: "tbl" }, h("thead", {}, head), tbody));
}

export function card(title, body, { sub, tools, flush, cls } = {}) {
  return h("section", { class: `card ${cls || ""}` },
    title ? h("div", { class: "card-h" }, h("h2", {}, title), sub ? h("span", { class: "sub" }, sub) : null,
      tools ? h("div", { class: "tools" }, tools) : null) : null,
    h("div", { class: `card-b ${flush ? "flush" : ""}` }, body));
}

export function meter(pct, color) {
  return h("div", { class: "meter" }, h("i", { style: { width: `${Math.max(0, Math.min(100, pct))}%`, background: color } }));
}
