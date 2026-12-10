import { h, clear, icon, api, card, table, severityBadge, fmtTime, ago, fmtN, SEVERITY } from "../lib.js";
import { stackedColumns } from "../charts.js";

const CATEGORIES = { attack: "Attack", process: "Process", comms: "Communications", integrity: "Integrity", other: "Other" };

export function mount(root, ctx, _params, crumb) {
  const sevOn = new Set(["critical", "serious", "warning", "cleared"]);
  const catOn = new Set(Object.keys(CATEGORIES));
  let all = [];
  const chips = h("div", { class: "row wrap" });
  const tiles = h("div", { class: "grid g-kpi", style: { gridTemplateColumns: "repeat(5, minmax(0,1fr))" } });
  const chartBox = h("div");
  const listBox = h("div");
  root.append(h("div", { class: "stack" }, tiles, chips, card("Alarms over time", chartBox, { sub: "by severity" }),
    card("Alarm log", listBox, { flush: true, sub: "newest first; click for the full event" })));

  function drawChips() {
    clear(chips).append(h("span", { class: "faint" }, "Severity:"));
    for (const [k, m] of Object.entries(SEVERITY)) chips.append(h("button", { class: `chip ${sevOn.has(k) ? "on" : ""}`, onclick: () => { sevOn.has(k) ? sevOn.delete(k) : sevOn.add(k); draw(); } },
      h("i", { class: "swatch", style: { background: m.color } }), m.label));
    chips.append(h("span", { class: "faint", style: { marginLeft: "12px" } }, "Category:"));
    for (const [k, l] of Object.entries(CATEGORIES)) chips.append(h("button", { class: `chip ${catOn.has(k) ? "on" : ""}`, onclick: () => { catOn.has(k) ? catOn.delete(k) : catOn.add(k); draw(); } }, l));
  }

  async function refresh() {
    try {
      all = (await api(`/api/alarms?${ctx.qs()}`)).alarms;
      draw();
    } catch (e) { clear(listBox).append(h("div", { class: "banner critical" }, e.message)); }
  }

  function draw() {
    drawChips();
    const rows = all.filter((a) => sevOn.has(a.severity) && catOn.has(a.category));
    crumb(`${ctx.rangeLabel()} · ${fmtN(rows.length)} of ${fmtN(all.length)} alarms`);
    const count = (sev) => all.filter((a) => a.severity === sev).length;
    clear(tiles).append(...["critical", "serious", "warning", "cleared"].map((sev) =>
      h("div", { class: "card kpi" }, h("div", { class: "label" }, severityBadge(sev)), h("div", { class: "value num" }, fmtN(count(sev))),
        h("div", { class: "foot" }, count(sev) ? `latest ${ago(Math.max(...all.filter((a) => a.severity === sev).map((a) => a.ts)))}` : "none"))),
      h("div", { class: "card kpi" }, h("div", { class: "label" }, icon("sources"), "Sources alarmed"),
        h("div", { class: "value num" }, fmtN(new Set(all.filter((a) => a.subject).map((a) => a.subject)).size)), h("div", { class: "foot" }, "attack alarms name the source")));
    // chart
    const ts = rows.map((a) => a.ts);
    clear(chartBox);
    if (rows.length) {
      const lo = Math.min(...ts), hi = Math.max(...ts);
      const span = [10, 30, 60, 300, 600, 1800, 3600, 7200, 21600, 86400].find((s) => (hi - lo) / s <= 60) || 86400;
      const start = Math.floor(lo / span) * span;
      const b = new Map();
      for (const a of rows) { const k = `${start + Math.floor((a.ts - start) / span) * span}|${a.severity}`; b.set(k, (b.get(k) || 0) + 1); }
      chartBox.append(stackedColumns({ start, end: hi, span, height: 150,
        rows: [...b].map(([k, n]) => { const [t, sev] = k.split("|"); return { t: +t, key: sev, n }; }),
        series: Object.entries(SEVERITY).filter(([k]) => sevOn.has(k)).map(([k, m]) => ({ key: k, label: m.label, color: m.color })),
        onBrush: (a, c) => ctx.setRange({ key: "custom", earliest: a, latest: c }) }));
    } else chartBox.append(h("div", { class: "empty" }, "No alarms match"));
    clear(listBox).append(table([
      { key: "ts", label: "Time", cls: "num nowrap", render: (r) => fmtTime(r.ts) },
      { key: "severity", label: "Severity", render: (r) => severityBadge(r.severity), sort: (r) => SEVERITY[r.severity].rank },
      { key: "category", label: "Category", render: (r) => CATEGORIES[r.category] || r.category },
      { key: "title", label: "Alarm" },
      { key: "subject", label: "Source", render: (r) => r.subject ? h("span", { class: "cell-link mono", onclick: (e) => { e.stopPropagation(); ctx.go("search", { q: `client="${r.subject}"` }); } }, r.subject) : h("span", { class: "faint" }, "plant") },
      { key: "message", label: "Message", cls: "reason" },
    ], rows, { onRow: (r) => ctx.openEvent(r.id), empty: "No alarms in this range" }));
  }

  refresh();
  return { refresh };
}
