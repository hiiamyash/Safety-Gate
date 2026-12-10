import { h, clear, icon, api, card, toast, decisionBadge, checkTag, ruleId, fmtTime, fmtN, DECISION, CHECKS, modal } from "../lib.js";
import { stackedColumns, hbars, lineChart, spanLabel } from "../charts.js";

const FIELDS = {
  decision: "allowed | blocked | plc_error | info", kind: "read | write | unknown | alarm | approval",
  check: "rule | model | type | approval", rule: "R1, R2, IL1, SIM, DENY-DEFAULT, APPROVAL ...",
  tag: "tag name (Modbus addresses are mapped)", client: "source, e.g. 127.0.0.1:5000 or opcua:...",
  protocol: "modbus | opcua | gate", value: "written value (numeric compare: value>50)",
  function: "Modbus function code", reason: "explanation text", id: "event id", hash: "event hash",
};
const COMMANDS = {
  "stats count by": "count grouped by fields", "top": "most common values", "rare": "least common values",
  "timechart span=1m count by": "counts over time", "sort -": "sort descending", "head": "first N",
  "table": "choose columns", "dedup": "latest event per value",
};
const PRESETS = [
  ["Blocked commands", "decision=blocked kind=write OR decision=blocked kind=unknown"],
  ["Blocks by check and rule", "decision=blocked | stats count by check, rule"],
  ["Process-model blocks", "check=model"],
  ["Reconnaissance", "rule=DENY-DEFAULT OR rule=UNMAPPED-READ OR kind=unknown"],
  ["Attack alarms", "kind=alarm \"ATTACK ALARM\""],
  ["Approval decisions", "kind=approval"],
  ["OPC UA traffic over time", "protocol=opcua | timechart span=5m count by decision"],
  ["Who writes pump speed", "tag=pump_speed | stats count by client, decision"],
  ["Large setpoint requests", "tag=level_setpoint value>90"],
];
const ALL_COLS = ["time", "client", "protocol", "kind", "function", "tag", "value", "decision", "check", "rule", "reason", "id"];
const DEFAULT_COLS = ["time", "client", "kind", "tag", "value", "decision", "check", "rule", "reason"];

export function mount(root, ctx, params, crumb) {
  let q = params.get("q") ?? "";
  let offset = 0;
  const pageSize = 50;
  let cols = JSON.parse(localStorage.getItem("sg.cols") || "null") || DEFAULT_COLS;
  let live = false, liveTimer = null, lastRes = null;
  const openFields = new Set(["decision", "check", "rule"]);

  // ---- query box with suggestions
  const ta = h("textarea", { rows: 1, spellcheck: "false", "aria-label": "Search query", placeholder: 'decision=blocked check=rule | stats count by rule      (press / to focus, Enter to run)' });
  ta.value = q;
  const sugg = h("div", { class: "suggest hidden" });
  const qerr = h("div", { class: "qerror hidden" });
  const qbox = h("div", { class: "qbox" }, ta, sugg);
  let sIdx = 0, sItems = [];

  function currentWord() {
    const pos = ta.selectionStart;
    const before = ta.value.slice(0, pos);
    const m = before.match(/([\w-]*)$/);
    const afterPipe = /\|\s*[\w ]*$/.test(before) && !/=/.test(before.split("|").pop());
    return { word: m ? m[1] : "", start: pos - (m ? m[1].length : 0), pos, afterPipe };
  }
  function suggest() {
    const { word, afterPipe } = currentWord();
    const src = afterPipe ? COMMANDS : FIELDS;
    sItems = Object.entries(src).filter(([k]) => word && k.startsWith(word.toLowerCase()) && k !== word).slice(0, 8);
    clear(sugg);
    if (!sItems.length) { sugg.classList.add("hidden"); return; }
    sIdx = 0;
    sItems.forEach(([k, d], i) => sugg.append(h("div", { class: i === sIdx ? "on" : "", onpointerdown: (e) => { e.preventDefault(); pick(i); } },
      afterPipe ? k : `${k}=`, h("small", {}, d))));
    sugg.classList.remove("hidden");
  }
  function pick(i) {
    const { start, pos, afterPipe } = currentWord();
    const [k] = sItems[i];
    const ins = afterPipe ? k + (k.endsWith("-") ? "" : " ") : `${k}=`;
    ta.value = ta.value.slice(0, start) + ins + ta.value.slice(pos);
    ta.selectionStart = ta.selectionEnd = start + ins.length;
    sugg.classList.add("hidden");
    ta.focus();
  }
  ta.addEventListener("input", () => { suggest(); autosize(); });
  ta.addEventListener("blur", () => setTimeout(() => sugg.classList.add("hidden"), 100));
  ta.addEventListener("keydown", (e) => {
    const open = !sugg.classList.contains("hidden");
    if (open && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      e.preventDefault();
      sIdx = (sIdx + (e.key === "ArrowDown" ? 1 : -1) + sItems.length) % sItems.length;
      [...sugg.children].forEach((c, i) => c.classList.toggle("on", i === sIdx));
    } else if (open && (e.key === "Tab")) { e.preventDefault(); pick(sIdx); }
    else if (e.key === "Escape") sugg.classList.add("hidden");
    else if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sugg.classList.add("hidden"); runNew(); }
  });
  const autosize = () => { ta.style.height = "auto"; ta.style.height = `${Math.min(140, ta.scrollHeight + 2)}px`; };

  const liveBtn = h("button", { class: "btn", title: "Re-run every 2 s", onclick: () => toggleLive() }, icon("play"), "Live");
  const bar = h("div", { class: "searchbar" }, qbox,
    h("button", { class: "btn primary", onclick: () => runNew() }, icon("search"), "Search"), liveBtn,
    h("button", { class: "btn icon", title: "Save this search", onclick: save }, icon("star")),
    h("button", { class: "btn icon", title: "Syntax help", onclick: help }, icon("info")));

  const savedRow = h("div", { class: "saved" });
  const summary = h("div", { class: "row wrap muted", style: { minHeight: "30px" } });
  const tlBox = h("div");
  const sidebar = h("div", { class: "card fields" });
  const results = h("div", { class: "card", style: { minWidth: 0 } });
  const layout = h("div", { class: "search-layout" }, sidebar, results);
  root.append(h("div", { class: "stack" }, bar, qerr, savedRow, summary, h("div", { class: "card" }, h("div", { class: "card-b" }, tlBox)), layout));
  autosize();
  drawSaved();

  // ---- saved searches
  function savedList() { return JSON.parse(localStorage.getItem("sg.saved") || "[]"); }
  function drawSaved() {
    clear(savedRow).append(h("span", { class: "faint", style: { alignSelf: "center", marginRight: "4px" } }, "Searches:"));
    for (const [name, query] of PRESETS) savedRow.append(h("button", { class: "chip", title: query, onclick: () => setQ(query) }, name));
    for (const sv of savedList()) {
      savedRow.append(h("button", { class: "chip on", title: sv.q, onclick: () => setQ(sv.q),
        oncontextmenu: (e) => { e.preventDefault(); localStorage.setItem("sg.saved", JSON.stringify(savedList().filter((x) => x.name !== sv.name))); drawSaved(); } },
        icon("star"), sv.name));
    }
  }
  function save() {
    const name = h("input", { class: "input", placeholder: "name", maxlength: 40 });
    modal("Save search", [h("div", { class: "mono muted" }, ta.value || "(all events)"), h("label", {}, "Name", name),
      h("div", { class: "faint" }, "Saved in this browser. Right-click a saved search to delete it.")], (close) => [
      h("button", { class: "btn", onclick: close }, "Cancel"),
      h("button", { class: "btn primary", onclick: () => {
        if (!name.value.trim()) return;
        localStorage.setItem("sg.saved", JSON.stringify([...savedList().filter((x) => x.name !== name.value.trim()), { name: name.value.trim(), q: ta.value }]));
        drawSaved(); close();
      } }, "Save")]);
    setTimeout(() => name.focus(), 0);
  }
  function help() {
    const row = (c, d) => [h("code", {}, c), h("span", { class: "muted" }, d)];
    modal("Search syntax", h("div", { class: "help-grid" },
      row("decision=blocked", "field equals value (case-insensitive)"), row("tag=pump_*", "* is a wildcard"),
      row("client!=gate", "not equal"), row("value>90", "numeric compare: > >= < <= (id, value, function)"),
      row('"outlet closed"', "phrase anywhere in source, tag, value, rule, reason"),
      row("a OR b, NOT a, (a b)", "boolean logic; AND is implicit"),
      row("| stats count by rule", "count, grouped"), row("| top 5 client", "most common values"),
      row("| timechart span=5m count by decision", "counts over time"), row("| sort -value | head 10", "order and limit"),
      row("| table time tag value", "choose columns"), row("| dedup tag", "latest event per tag"),
      h("span", { style: { gridColumn: "1/-1", marginTop: "8px" } }, h("b", {}, "Fields: "), Object.keys(FIELDS).join(", "))),
      (close) => [h("button", { class: "btn primary", onclick: close }, "Close")]);
  }

  function setQ(v) { ta.value = v; autosize(); runNew(); }
  function addTerm(field, value, negate) {
    const v = /[\s"|()]/.test(String(value)) ? `"${String(value).replace(/"/g, '\\"')}"` : value;
    const term = `${field}${negate ? "!=" : "="}${v}`;
    const [head, ...pipes] = ta.value.split("|");
    ta.value = [`${head.trim()} ${term}`.trim(), ...pipes].join(" |");
    autosize(); runNew();
  }

  function toggleLive() {
    live = !live;
    clear(liveBtn).append(icon(live ? "pause" : "play"), live ? "Live on" : "Live");
    liveBtn.classList.toggle("primary", live);
    clearInterval(liveTimer);
    if (live) liveTimer = setInterval(() => run(true), 2000);
  }

  function runNew() { offset = 0; q = ta.value; history.replaceState(null, "", `#/search?${new URLSearchParams({ q })}`); run(); }

  let seq = 0;
  async function run(quiet = false) {
    const my = ++seq;
    if (!quiet) results.style.opacity = "0.6";
    try {
      const res = await api(`/api/search?${ctx.qs({ q: ta.value, offset, limit: pageSize })}`);
      if (my !== seq) return;
      qbox.classList.remove("error"); qerr.classList.add("hidden");
      lastRes = res;
      draw(res, quiet);
    } catch (e) {
      if (my !== seq) return;
      qbox.classList.add("error");
      qerr.textContent = e.message; qerr.classList.remove("hidden");
    } finally {
      results.style.opacity = "1";
    }
  }

  function draw(res, quiet) {
    crumb(`${ctx.rangeLabel()}`);
    // summary
    const exp = (fmt) => h("a", { class: "btn sm", href: `/api/export?${ctx.qs({ q: ta.value, format: fmt })}`, download: "" }, icon("download"), fmt.toUpperCase());
    clear(summary).append(
      h("b", { style: { color: "var(--text-primary)" } }, fmtN(res.total)), " events matched",
      res.type === "events" && res.matched !== res.total ? ` (${fmtN(res.matched)} after commands)` : "",
      h("span", { class: "faint" }, `· ${res.elapsed_ms} ms · ${ctx.rangeLabel()}`),
      h("span", { style: { marginLeft: "auto" }, class: "row" }, exp("csv"), exp("json")));
    // timeline
    const tl = res.timeline || {};
    clear(tlBox).append(stackedColumns({
      start: tl.start, end: tl.end, span: tl.span, height: 110, unit: "events",
      rows: (tl.rows || []).map((r) => ({ t: r.t, key: r.decision, n: r.n })),
      series: ["allowed", "blocked", "plc_error", "info"].filter((d) => (tl.rows || []).some((r) => r.decision === d))
        .map((d) => ({ key: d, label: DECISION[d].label, color: DECISION[d].color })),
      onBrush: (a, b) => ctx.setRange({ key: "custom", earliest: a, latest: b }),
    }));
    // field sidebar
    clear(sidebar).append(h("div", { class: "card-h" }, h("h2", {}, "Fields"), h("span", { class: "sub" }, "click to filter, alt-click to exclude")));
    const fs = res.field_summary || {};
    if (!Object.keys(fs).length) sidebar.append(h("div", { class: "empty" }, res.type === "events" ? "No fields" : "Field list shows for event searches"));
    for (const [f, info] of Object.entries(fs)) {
      const vals = h("div", { class: "vals" + (openFields.has(f) ? "" : " hidden") });
      const top = info.values[0] ? info.values[0][1] : 1;
      for (const [v, n] of info.values) {
        const label = f === "check" ? checkTag(v) : f === "decision" ? decisionBadge(v) : h("span", { class: "mono" }, String(v));
        vals.append(h("div", { class: "fval", title: `${f}=${v} (alt-click: exclude)`, onclick: (e) => addTerm(f, v, e.altKey) },
          h("span", { class: "t" }, label), h("span", { class: "n" }, fmtN(n)),
          h("div", { class: "bar" }, h("i", { style: { width: `${(100 * n) / Math.max(res.total, 1)}%` } }))));
      }
      if (info.distinct > info.values.length) vals.append(h("a", { href: "#", class: "faint", style: { fontSize: "12px", padding: "4px" }, onclick: (e) => { e.preventDefault(); setQ(`${ta.value.split("|")[0].trim()} | top 20 ${f}`); } }, `top 20 of ${info.distinct} values →`));
      sidebar.append(h("div", { class: "field" },
        h("button", { class: openFields.has(f) ? "open" : "", onclick: (e) => { vals.classList.toggle("hidden"); e.currentTarget.classList.toggle("open"); openFields.has(f) ? openFields.delete(f) : openFields.add(f); } },
          icon("chevron"), h("span", { class: "fname" }, f), h("span", { class: "fcount" }, `${info.distinct}`)), vals));
    }
    // results
    clear(results);
    if (res.type === "table") return drawTable(res);
    if (res.type === "timechart") return drawTimechart(res);
    drawEvents(res, quiet);
  }

  function drawEvents(res, quiet) {
    const colBtn = h("button", { class: "btn sm", onclick: () => {
      const boxes = ALL_COLS.map((c) => h("label", { class: "row", style: { color: "var(--text-primary)" } },
        h("input", { type: "checkbox", value: c, checked: cols.includes(c) ? "" : null }), c));
      modal("Columns", h("div", { class: "grid g-3" }, boxes), (close) => [
        h("button", { class: "btn", onclick: () => { cols = DEFAULT_COLS; localStorage.removeItem("sg.cols"); close(); draw(lastRes); } }, "Reset"),
        h("button", { class: "btn primary", onclick: () => {
          cols = boxes.map((b) => b.querySelector("input")).filter((i) => i.checked).map((i) => i.value);
          localStorage.setItem("sg.cols", JSON.stringify(cols)); close(); draw(lastRes);
        } }, "Apply")]);
    } }, "Columns");
    const render = {
      time: (e) => h("span", { class: "num nowrap", title: fmtTime(e.time) }, fmtTime(e.time).slice(5)),
      decision: (e) => decisionBadge(e.decision), check: (e) => checkTag(e.check), rule: (e) => ruleId(e.rule),
      client: (e) => h("span", { class: "cell-link mono", onclick: (ev) => { ev.stopPropagation(); addTerm("client", e.client); } }, e.client),
      tag: (e) => e.tag ? h("span", { class: "cell-link mono", onclick: (ev) => { ev.stopPropagation(); addTerm("tag", e.tag); } }, e.tag) : h("span", { class: "faint" }, "-"),
      value: (e) => h("span", { class: "mono trunc", title: e.value || "" }, e.value ?? "-"),
      reason: (e) => h("span", { title: e.reason || "" }, e.reason || ""),
      id: (e) => h("span", { class: "num" }, e.id),
    };
    const show = cols.filter((c) => ALL_COLS.includes(c));
    const tbody = h("tbody");
    for (const e of res.events) {
      tbody.append(h("tr", { class: `clickable ${quiet ? "" : ""}`, onclick: () => ctx.openEvent(e.id) },
        show.map((c) => h("td", { class: c === "reason" ? "ellip" : "" }, (render[c] || ((x) => x[c] ?? "-"))(e)))));
    }
    if (!res.events.length) tbody.append(h("tr", {}, h("td", { colspan: show.length, class: "empty" }, "No events match. Widen the time range or change the query.")));
    const pages = Math.max(1, Math.ceil(res.matched / pageSize));
    const page = Math.floor(offset / pageSize) + 1;
    results.append(
      h("div", { class: "card-h flush-h" }, h("h2", {}, "Events"), h("span", { class: "sub" }, "newest first; click a row for details"), h("div", { class: "tools" }, colBtn)),
      h("div", { class: "tbl-wrap", style: { maxHeight: "calc(100vh - 330px)" } }, h("table", { class: "tbl" },
        h("thead", {}, h("tr", {}, show.map((c) => h("th", {}, c)))), tbody)),
      h("div", { class: "pager" },
        h("button", { class: "btn sm", disabled: page <= 1 ? "" : null, onclick: () => { offset = Math.max(0, offset - pageSize); run(); } }, "‹ Prev"),
        h("span", { class: "muted num" }, `Page ${page} of ${fmtN(pages)} · events ${fmtN(Math.min(res.matched, offset + 1))}–${fmtN(Math.min(res.matched, offset + pageSize))} of ${fmtN(res.matched)}`),
        h("button", { class: "btn sm", disabled: page >= pages ? "" : null, onclick: () => { offset += pageSize; run(); } }, "Next ›")));
  }

  function drawTable(res) {
    const countIdx = res.columns.indexOf("count");
    const labelCols = res.columns.filter((c) => c !== "count" && c !== "percent");
    const bars = countIdx >= 0 && res.rows.length > 1 && res.rows.length <= 25 ? hbars(res.rows.map((r) => {
      const lab = labelCols.map((c) => r[res.columns.indexOf(c)] ?? "(none)").join(" · ");
      const checkCol = res.columns.indexOf("check");
      const decCol = res.columns.indexOf("decision");
      const color = checkCol >= 0 && CHECKS[r[checkCol]] ? CHECKS[r[checkCol]].color
        : decCol >= 0 && DECISION[r[decCol]] ? DECISION[r[decCol]].color : "var(--accent)";
      return { label: h("span", { class: "mono" }, lab), title: lab, segs: [{ v: r[countIdx], color, name: "events" }],
        onClick: () => { const head = ta.value.split("|")[0].trim(); setQ(`${head} ${labelCols.map((c) => `${c}=${fmtVal(r[res.columns.indexOf(c)])}`).join(" ")}`.trim()); } };
    })) : null;
    const tbl = h("table", { class: "tbl" }, h("thead", {}, h("tr", {}, res.columns.map((c) => h("th", { class: c === "count" || c === "percent" ? "r" : "" }, c)))),
      h("tbody", {}, res.rows.map((r) => h("tr", {}, r.map((v, i) => {
        const c = res.columns[i];
        const node = c === "check" ? checkTag(v) : c === "decision" ? decisionBadge(v) : c === "rule" ? ruleId(v)
          : c === "percent" ? `${v}%` : c === "count" ? fmtN(v) : h("span", { class: "mono" }, v ?? "(none)");
        return h("td", { class: c === "count" || c === "percent" ? "r num" : "" }, node);
      })))));
    results.append(h("div", { class: "card-h" }, h("h2", {}, "Statistics"), h("span", { class: "sub" }, `${res.rows.length} rows`)),
      bars ? h("div", { class: "card-b" }, bars) : null, h("div", { class: "card-b flush" }, h("div", { class: "tbl-wrap" }, tbl)));
  }

  function drawTimechart(res) {
    if (!res.points.length) { results.append(h("div", { class: "empty" }, "No events")); return; }
    const series = res.series.slice(0, 8);
    const palette = ["var(--check-rule)", "var(--check-model)", "var(--check-type)", "var(--check-approval)", "var(--series-5)", "#0aac23", "#9887ef", "#eb6263"];
    const color = (s, i) => (res.by === "decision" && DECISION[s] ? DECISION[s].color : res.by === "check" && CHECKS[s] ? CHECKS[s].color : palette[i]);
    const ts = [...new Set(res.points.map((p) => p.t))];
    const start = Math.min(...ts), end = Math.max(...ts);
    results.append(h("div", { class: "card-h" }, h("h2", {}, "Time chart"), h("span", { class: "sub" }, `count per ${spanLabel(res.span)}${res.by ? ` by ${res.by}` : ""}${res.series.length > 8 ? " (top 8 series)" : ""}`)),
      h("div", { class: "card-b" }, stackedColumns({
        start, end, span: res.span, height: 260,
        rows: res.points.filter((p) => series.includes(p.series)).map((p) => ({ t: p.t, key: p.series, n: p.n })),
        series: series.map((s, i) => ({ key: s, label: String(s), color: color(s, i) })),
      })),
      h("div", { class: "card-b flush" }, h("div", { class: "tbl-wrap", style: { maxHeight: "300px" } }, h("table", { class: "tbl" },
        h("thead", {}, h("tr", {}, h("th", {}, "time"), series.map((s) => h("th", { class: "r" }, String(s))))),
        h("tbody", {}, ts.map((t) => h("tr", {}, h("td", { class: "num" }, fmtTime(t)),
          series.map((s) => h("td", { class: "r num" }, fmtN((res.points.find((p) => p.t === t && p.series === s) || { n: 0 }).n))))))))));
  }

  const fmtVal = (v) => (v === null || v === undefined ? '""' : /[\s"|()]/.test(String(v)) ? `"${v}"` : v);

  run();
  return {
    refresh: (quiet) => run(quiet),
    update: (p) => { if ((p.get("q") ?? "") !== ta.value) { ta.value = p.get("q") ?? ""; autosize(); offset = 0; run(); } },
    destroy: () => clearInterval(liveTimer),
  };
}
