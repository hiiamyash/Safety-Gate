import { h, clear, icon, api, toast, drawer, decisionBadge, checkTag, ruleId, fmtTime, ago, dur, severityBadge, modal } from "./lib.js";
import * as overview from "./views/overview.js";
import * as search from "./views/search.js";
import * as plant from "./views/plant.js";
import * as alarms from "./views/alarms.js";
import * as approvals from "./views/approvals.js";
import * as sources from "./views/sources.js";
import * as rules from "./views/rules.js";
import * as integrity from "./views/integrity.js";
import * as guide from "./views/guide.js";
import * as arena from "./views/arena.js";

const VIEWS = {
  guide: { mod: guide, title: "How it works", icon: "info", section: "Start here" },
  arena: { mod: arena, title: "Live arena", icon: "play", section: "Start here" },
  overview: { mod: overview, title: "Overview", icon: "overview", section: "Monitor" },
  plant: { mod: plant, title: "Plant", icon: "plant", section: "Monitor" },
  alarms: { mod: alarms, title: "Alarms", icon: "alarm", section: "Monitor" },
  approvals: { mod: approvals, title: "Approvals", icon: "approval", section: "Monitor" },
  search: { mod: search, title: "Search", icon: "search", section: "Investigate" },
  sources: { mod: sources, title: "Sources", icon: "sources", section: "Investigate" },
  rules: { mod: rules, title: "Rules", icon: "rules", section: "Configuration" },
  integrity: { mod: integrity, title: "Audit integrity", icon: "integrity", section: "Configuration" },
};

const PRESETS = [["5m", "Last 5 minutes"], ["15m", "Last 15 minutes"], ["1h", "Last hour"], ["4h", "Last 4 hours"],
  ["24h", "Last 24 hours"], ["7d", "Last 7 days"], ["30d", "Last 30 days"], ["all", "All time"]];
const REFRESH = [[0, "Off"], [5, "5 s"], [10, "10 s"], [30, "30 s"], [60, "1 min"]];

// ------------------------------------------------------------------ context shared with views

const ctx = {
  meta: null,
  range: JSON.parse(sessionStorage.getItem("sg.range") || '{"key":"24h"}'),
  refreshS: +(localStorage.getItem("sg.refresh") ?? 10),
  auth: null,          // {operator: name} when the signed-in account may act (role operator)
  user: null,          // {user, role} of the signed-in account
  protection: "enforce",
  plant: { values: {}, ts: null },
  listeners: new Set(),

  rangeParams() {
    const r = this.range;
    if (r.key === "custom") return { earliest: r.earliest, ...(r.latest ? { latest: r.latest } : {}) };
    return { range: r.key };
  },
  qs(extra = {}) {
    return new URLSearchParams({ ...this.rangeParams(), ...extra }).toString();
  },
  rangeLabel() {
    const r = this.range;
    if (r.key === "custom") return `${fmtTime(r.earliest).slice(0, 19)} → ${r.latest ? fmtTime(r.latest).slice(0, 19) : "now"}`;
    return (PRESETS.find((p) => p[0] === r.key) || [, r.key])[1];
  },
  setRange(r) {
    this.range = r;
    sessionStorage.setItem("sg.range", JSON.stringify(r));
    renderPicker();
    current && current.refresh && current.refresh();
  },
  go(view, params = {}) {
    const q = new URLSearchParams(params).toString();
    location.hash = `#/${view}${q ? "?" + q : ""}`;
  },
  openEvent,
  login: () => login(),
  setProtection: (m) => (m === "monitor" ? toggleProtection() : setProtection(m)),
  syncProtection: (m) => { ctx.protection = m; renderProtection(); },
  onLive(fn) { this.listeners.add(fn); return () => this.listeners.delete(fn); },
  login,
};

// ------------------------------------------------------------------ shell

let current = null, currentName = null, timer = null;
const navLinks = {};
const els = {};

function shell() {
  const app = document.getElementById("app");
  const nav = h("nav", { class: "nav", "aria-label": "Main" });
  let section = null;
  for (const [name, v] of Object.entries(VIEWS)) {
    if (v.section !== section) { section = v.section; nav.append(h("div", { class: "nav-section" }, section)); }
    navLinks[name] = h("a", { href: `#/${name}`, title: v.title }, icon(v.icon), h("span", {}, v.title),
      name === "approvals" ? (els.apprBadge = h("span", { class: "badge count hidden" }, "0")) : null,
      name === "alarms" ? (els.alarmBadge = h("span", { class: "badge hidden" }, "")) : null);
    nav.append(navLinks[name]);
  }
  els.connDot = h("span", { class: "dot" });
  els.connText = h("span", { class: "text" }, "connecting");
  const side = h("aside", { class: "sidebar" },
    h("div", { class: "brand" }, logo(), h("div", { class: "brand-text" }, "Safety Gate", h("small", {}, "Operations console"))),
    nav,
    h("div", { class: "side-foot" }, h("div", { class: "row" }, els.connDot, els.connText)));

  els.title = h("h1", {}, "");
  els.crumb = h("span", { class: "crumb" }, "");
  els.plantPill = h("span", { class: "pill", title: "Live plant state from the Gate" }, h("span", { class: "dot" }), "plant");
  els.picker = h("div", { class: "picker" });
  els.refresh = h("select", { class: "select", title: "Auto refresh", onchange: (e) => {
    ctx.refreshS = +e.target.value; localStorage.setItem("sg.refresh", ctx.refreshS); schedule();
  } }, REFRESH.map(([v, l]) => h("option", { value: v, selected: v === ctx.refreshS ? "" : null }, `↻ ${l}`)));
  const themeBtn = h("button", { class: "btn icon ghost", title: "Light / dark", onclick: () => {
    const t = document.documentElement.dataset.theme === "light" ? "dark" : "light";
    document.documentElement.dataset.theme = t; localStorage.setItem("sg.theme", t);
    clear(themeBtn).append(icon(t === "light" ? "moon" : "sun"));
    current && current.refresh && current.refresh();
  } }, icon(document.documentElement.dataset.theme === "light" ? "moon" : "sun"));
  els.authBtn = h("button", { class: "btn ghost", onclick: () => logout() });
  els.protBtn = h("button", { class: "prot on", onclick: () => toggleProtection() });
  const collapse = h("button", { class: "btn icon ghost", title: "Collapse menu", onclick: () => {
    els.shell.classList.toggle("collapsed");
    localStorage.setItem("sg.collapsed", els.shell.classList.contains("collapsed") ? "1" : "");
  } }, icon("menu"));
  const top = h("header", { class: "topbar" }, collapse, els.title, els.crumb, h("div", { class: "spacer" }),
    els.protBtn, els.plantPill, els.picker, els.refresh,
    h("button", { class: "btn icon ghost", title: "Refresh now", onclick: () => current && current.refresh && current.refresh() }, icon("refresh")),
    els.authBtn, themeBtn);
  els.protBanner = h("div", { class: "prot-banner hidden", role: "alert" },
    h("b", {}, "PROTECTION OFF"),
    h("span", {}, "The Gate is only watching. Unsafe commands reach the PLC and are logged as \"Passed, protection off\"."),
    h("button", { class: "btn sm", onclick: () => setProtection("enforce") }, "Turn protection on"));
  els.content = h("main", { class: "content", id: "content" });
  els.shell = h("div", { class: `shell ${localStorage.getItem("sg.collapsed") ? "collapsed" : ""}` }, side,
    h("div", { class: "main" }, top, els.protBanner, els.content));
  app.append(els.shell);
  renderPicker();
  renderAuth();
  renderProtection();
}

function logo() {
  return h("span", { style: { color: "var(--accent)", display: "inline-flex" } }, icon("shield"));
}

function renderPicker() {
  const p = clear(els.picker);
  const btn = h("button", { class: "btn", "aria-haspopup": "true" }, icon("clock"), ctx.rangeLabel());
  let menu = null;
  const close = () => { if (menu) { menu.remove(); menu = null; removeEventListener("pointerdown", outside, true); } };
  const outside = (e) => { if (!p.contains(e.target)) close(); };
  btn.onclick = () => {
    if (menu) return close();
    const toLocal = (ts) => { const d = new Date(ts * 1000 - new Date().getTimezoneOffset() * 60000); return d.toISOString().slice(0, 16); };
    const r = ctx.range;
    const e1 = h("input", { class: "input", type: "datetime-local", value: toLocal(r.key === "custom" ? r.earliest : Date.now() / 1000 - 3600) });
    const e2 = h("input", { class: "input", type: "datetime-local", value: r.key === "custom" && r.latest ? toLocal(r.latest) : "" });
    menu = h("div", { class: "picker-menu", role: "menu" },
      PRESETS.map(([k, l]) => h("div", { class: "opt", role: "menuitemradio", tabindex: 0, onclick: () => { close(); ctx.setRange({ key: k }); } },
        h("span", { class: "check" }, ctx.range.key === k ? "✓" : ""), l)),
      h("div", { class: "custom" },
        h("label", {}, "From"), e1, h("label", {}, "To (empty = now)"), e2,
        h("button", { class: "btn primary", onclick: () => {
          const a = Date.parse(e1.value) / 1000, b = e2.value ? Date.parse(e2.value) / 1000 : null;
          if (!a || (b && b <= a)) return toast("Pick a start before the end", "critical");
          close(); ctx.setRange({ key: "custom", earliest: a, latest: b });
        } }, "Apply custom range")));
    p.append(menu);
    addEventListener("pointerdown", outside, true);
  };
  p.append(btn);
}

function renderAuth() {
  const u = ctx.user;
  clear(els.authBtn).append(icon("key"), `${u.user} · ${u.role}`);
  els.authBtn.title = "Signed in: click to sign out";
}

// Everyone is signed in by now (see boot); this explains why a viewer cannot act.
function login() {
  toast(`${ctx.user.user} has a view-only account. Sign in as an operator to do this.`, "warning");
}

async function logout() {
  try { await api("/api/logout", { method: "POST" }); } catch { /* signed out anyway */ }
  location.reload();
}

// ------------------------------------------------------------------ protection switch

function renderProtection() {
  const on = ctx.protection !== "monitor";
  clear(els.protBtn).append(h("span", { class: "dot" }), on ? "Protection ON" : "Protection OFF");
  els.protBtn.className = `prot ${on ? "on" : "off"}`;
  els.protBanner.classList.toggle("hidden", on);
  els.protBtn.title = on ? "The Gate blocks unsafe commands. Click to turn protection off (operators only)."
    : "The Gate only watches: unsafe commands reach the PLC and are logged as bypassed. Click to turn protection on.";
}

async function pollProtection() {
  try { const c = await api("/api/control"); ctx.protection = c.mode; renderProtection(); } catch { /* ignore */ }
}

async function setProtection(mode) {
  try {
    const c = await api("/api/control", { method: "POST", body: JSON.stringify({ action: "mode", mode }) });
    ctx.protection = c.mode; renderProtection();
    toast(mode === "monitor" ? "Protection OFF: unsafe commands now reach the PLC (logged as bypassed)" : "Protection ON: the Gate blocks unsafe commands again",
      mode === "monitor" ? "critical" : "good");
    current && current.refresh && current.refresh();
  } catch (e) { toast(e.message, "critical"); }
}

function toggleProtection() {
  if (!ctx.auth) return login();
  if (ctx.protection === "monitor") return setProtection("enforce");
  modal("Turn the Gate's protection OFF?", [
    h("p", {}, "The Gate will keep checking and logging every command, but it will no longer block anything: ",
      "unsafe commands reach the PLC. Use this only in the lab, to show what the Gate prevents."),
    h("p", { class: "muted" }, "The change is recorded in the audit log under your name. Experiments refuse to run while protection is off."),
  ], (close) => [
    h("button", { class: "btn", onclick: close }, "Cancel"),
    h("button", { class: "btn danger", onclick: () => { close(); setProtection("monitor"); } }, "Turn protection OFF"),
  ]);
}

// ------------------------------------------------------------------ sign-in page

function loginPage() {
  const user = h("input", { class: "input", name: "user", autocomplete: "username", required: "", maxlength: 40 });
  const pw = h("input", { class: "input", name: "password", type: "password", autocomplete: "current-password", required: "" });
  const errEl = h("div", { class: "qerror", role: "alert" });
  const go = h("button", { class: "btn primary", type: "submit" }, "Sign in");
  const form = h("form", { class: "login-card", onsubmit: async (e) => {
    e.preventDefault();
    errEl.textContent = ""; go.disabled = true;
    try {
      await api("/api/login", { method: "POST", body: JSON.stringify({ user: user.value.trim(), password: pw.value }) });
      location.reload();
    } catch (x) { errEl.textContent = x.message; pw.value = ""; pw.focus(); go.disabled = false; }
  } },
  h("div", { class: "login-brand" }, logo(), h("div", {}, h("b", {}, "Safety Gate"), h("small", {}, "Operations console"))),
  h("h1", {}, "Sign in"),
  h("p", { class: "muted" }, "Guarding the water works' PLC from unsafe commands sent by people and AI agents."),
  h("label", {}, "User name", user), h("label", {}, "Password", pw), errEl, go,
  h("p", { class: "faint login-hint" }, "First start: the password for the account ", h("code", {}, "operator"),
    " is in ", h("code", {}, "data/console_initial_password.txt"), ". Add accounts with ",
    h("code", {}, "python -m console.users add NAME --role operator"), "."));
  document.getElementById("app").append(h("div", { class: "login-page" }, form));
  setTimeout(() => user.focus(), 0);
}

// ------------------------------------------------------------------ routing

function route() {
  const m = location.hash.match(/^#\/(\w+)(?:\?(.*))?$/);
  const name = m && VIEWS[m[1]] ? m[1] : "overview";
  const params = new URLSearchParams((m && m[2]) || "");
  if (name === currentName && current && current.update) { current.update(params); return; }
  current && current.destroy && current.destroy();
  for (const [n, a] of Object.entries(navLinks)) a.classList.toggle("active", n === name);
  const v = VIEWS[name];
  els.title.textContent = v.title;
  els.crumb.textContent = "";
  clear(els.content);
  els.content.className = "content";
  currentName = name;
  current = v.mod.mount(els.content, ctx, params, (txt) => { els.crumb.textContent = txt; }) || {};
  document.title = `${v.title} · Safety Gate Console`;
  schedule();
}

function schedule() {
  clearInterval(timer);
  if (ctx.refreshS > 0) timer = setInterval(() => {
    if (document.hidden) return;
    current && current.refresh && current.refresh(true);
  }, ctx.refreshS * 1000);
}

// ------------------------------------------------------------------ live stream

function connect() {
  const es = new EventSource("/api/stream");
  es.addEventListener("open", () => { els.connDot.className = "dot good live"; els.connText.textContent = "live"; });
  es.addEventListener("error", () => { els.connDot.className = "dot critical"; els.connText.textContent = "reconnecting"; });
  es.addEventListener("plant", (e) => {
    const d = JSON.parse(e.data);
    ctx.plant = d;
    const age = d.ts ? d.now - d.ts : null;
    const fresh = age !== null && age < 5;
    const v = d.values || {};
    clear(els.plantPill).append(h("span", { class: `dot ${fresh ? "good" : "warning"}` }),
      fresh ? `Tank ${v.tank_level ?? "-"}% · ${v.plc_run ? "PLC running" : "PLC stopped"}`
        : age === null ? "No plant data" : `Plant data ${dur(age)} old`);
    for (const fn of ctx.listeners) fn("plant", d);
  });
  es.addEventListener("events", (e) => {
    const evs = JSON.parse(e.data);
    for (const fn of ctx.listeners) fn("events", evs);
    for (const ev of evs) {
      if (ev.kind === "alarm" && /^(ATTACK|PLANT|AUDIT)/.test(ev.reason || "")) toast(ev.reason, "critical");
    }
  });
}

async function pollBadges() {
  try {
    const a = await api("/api/approvals");
    const n = a.pending.length;
    els.apprBadge.textContent = n;
    els.apprBadge.classList.toggle("hidden", !n);
    const al = await api(`/api/alarms?range=1h`);
    const active = al.alarms.filter((x) => x.severity === "critical" || x.severity === "serious").length;
    els.alarmBadge.textContent = active;
    els.alarmBadge.classList.toggle("hidden", !active);
  } catch { /* shown by the connection dot */ }
}

// ------------------------------------------------------------------ event drawer

async function openEvent(id) {
  let ev;
  try { ev = await api(`/api/events/${id}`); } catch (e) { return toast(e.message, "critical"); }
  const kv = (pairs) => h("dl", { class: "kv" }, pairs.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v ?? "-")]));
  const body = [
    h("div", { class: "row wrap" }, ev.kind === "alarm" ? severityBadge(ev.alarm.severity) : decisionBadge(ev.decision),
      h("span", { class: "muted" }, `${ev.kind} · ${fmtTime(ev.ts)} · ${ago(ev.ts)}`)),
    ev.reason ? h("div", { class: "banner " + (ev.decision === "blocked" ? "critical" : ev.kind === "alarm" ? "warning" : "good") },
      icon(ev.decision === "blocked" ? "block" : "info"), ev.reason) : null,
    h("div", {}, h("p", { class: "section-title" }, "Event"), kv([
      ["Event id", String(ev.id)], ["Source", ev.client], ["Kind", ev.kind],
      ["Function", ev.function === null ? null : String(ev.function)],
      ["Tag", ev.tag_name && ev.tag_name !== ev.tag ? `${ev.tag_name}  (${ev.tag})` : ev.tag],
      ["Value", ev.value], ["Check", checkTag(ev.check)], ["Rule", ruleId(ev.rule)],
    ])),
    h("div", {}, h("p", { class: "section-title" }, "Hash chain"), kv([
      ["This link", h("span", { class: `status ${ev.link_ok ? "good" : "critical"}` }, icon(ev.link_ok ? "ok" : "block"),
        ev.link_ok ? "Verified against the previous event" : "Does not verify: the log was changed")],
      ["Hash", h("span", { class: "mono" }, ev.hash)], ["Previous", h("span", { class: "mono" }, ev.prev_hash)],
    ])),
    h("div", {}, h("p", { class: "section-title" }, `Same source, events ${ev.id - 50} to ${ev.id + 50}`),
      ev.context.length ? h("div", { class: "tbl-wrap", style: { maxHeight: "260px" } }, h("table", { class: "tbl" },
        h("thead", {}, h("tr", {}, ["Id", "Time", "Kind", "Tag", "Value", "Decision", "Rule"].map((c) => h("th", {}, c)))),
        h("tbody", {}, ev.context.map((c) => h("tr", { class: `clickable ${c.id === ev.id ? "selected" : ""}`, onclick: () => { closeD(); openEvent(c.id); } },
          h("td", { class: "num" }, c.id), h("td", { class: "num nowrap" }, fmtTime(c.ts, false)), h("td", {}, c.kind),
          h("td", {}, c.tag || "-"), h("td", { class: "mono trunc" }, c.value || "-"), h("td", {}, decisionBadge(c.decision)), h("td", {}, ruleId(c.rule))))))) : h("div", { class: "faint" }, "None")),
    h("div", {}, h("p", { class: "section-title" }, "Raw"), h("pre", { class: "code" }, JSON.stringify({ ...ev, context: undefined }, null, 2))),
  ];
  const closeD = drawer(`Event ${ev.id}`, body, [
    h("button", { class: "btn sm", onclick: () => { closeD(); ctx.go("search", { q: `client="${ev.client}"` }); } }, icon("search"), "This source"),
    ev.rule ? h("button", { class: "btn sm", onclick: () => { closeD(); ctx.go("search", { q: `rule=${ev.rule}` }); } }, icon("search"), "This rule") : null,
  ]);
}

// ------------------------------------------------------------------ boot

async function boot() {
  document.documentElement.dataset.theme = localStorage.getItem("sg.theme") || "dark";
  try {
    ctx.user = await api("/api/session");
  } catch (e) {
    if (e.status === 401) return loginPage();
    document.getElementById("app").append(h("div", { class: "content" }, h("div", { class: "banner critical" }, `Cannot reach the console: ${e.message}`)));
    return;
  }
  ctx.auth = ctx.user.role === "operator" ? { operator: ctx.user.user } : null;
  try { ctx.meta = await api("/api/meta"); } catch (e) {
    document.getElementById("app").append(h("div", { class: "content" }, h("div", { class: "banner critical" }, `Cannot reach the console API: ${e.message}`)));
    return;
  }
  shell();
  addEventListener("hashchange", route);
  addEventListener("keydown", (e) => {
    if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) {
      e.preventDefault();
      if (currentName !== "search") ctx.go("search"); else document.querySelector(".qbox textarea")?.focus();
    }
  });
  route();
  connect();
  pollBadges();
  pollProtection();
  setInterval(pollBadges, 10000);
  setInterval(pollProtection, 5000);
}

boot();
