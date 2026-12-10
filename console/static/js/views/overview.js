import { h, clear, icon, api, card, table, decisionBadge, checkTag, ruleId, severityBadge, fmtTime, ago, fmtN, CHECKS, DECISION, SEVERITY } from "../lib.js";
import { stackedColumns, hbars, spanLabel } from "../charts.js";

export function mount(root, ctx, _params, crumb) {
  let busy = false;
  const body = h("div", { class: "stack" });
  root.append(body);

  async function refresh() {
    if (busy) return;
    busy = true;
    body.style.opacity = body.childElementCount ? "0.6" : "1";
    try {
      const [o, integ] = await Promise.all([api(`/api/overview?${ctx.qs()}`), api("/api/integrity")]);
      draw(o, integ);
      crumb(`${ctx.rangeLabel()} · ${fmtN(o.kpi.events)} events`);
    } catch (e) {
      clear(body).append(h("div", { class: "banner critical" }, icon("block"), e.message));
    } finally {
      body.style.opacity = "1";
      busy = false;
    }
  }

  function kpi(label, value, foot, opts = {}) {
    return h("div", { class: `card kpi ${opts.go ? "link" : ""}`, onclick: opts.go || null, tabindex: opts.go ? 0 : null },
      h("div", { class: "label" }, opts.icon ? icon(opts.icon) : null, label),
      h("div", { class: "value num" }, value), h("div", { class: "foot" }, foot));
  }

  function draw(o, integ) {
    const k = o.kpi;
    const s = (q) => () => ctx.go("search", { q });
    const kpis = h("div", { class: "grid g-kpi" },
      kpi("Commands", fmtN(k.writes), `${fmtN(k.allowed)} allowed`, { go: s("kind=write OR kind=unknown") }),
      kpi("Blocked", fmtN(k.blocked), k.bypassed
        ? h("span", { class: "status serious" }, `+${fmtN(k.bypassed)} unsafe passed (protection off)`)
        : h("span", { class: `status ${k.blocked ? "critical" : "good"}` }, `${k.block_rate}% of commands`),
        { go: s("decision=blocked kind!=approval kind!=read | stats count by check, rule") }),
      kpi("Alarms", fmtN(k.alarms), k.alarms ? "see Alarms" : "none raised", { go: () => ctx.go("alarms") }),
      kpi("Sources", fmtN(k.clients), "connections that sent traffic", { go: () => ctx.go("sources") }),
      kpi("Pending approvals", fmtN(k.pending_approvals), k.pending_approvals ? h("span", { class: "status warning" }, "waiting for an operator") : "queue empty",
        { go: () => ctx.go("approvals") }),
      kpi("Audit chain", integ.ok ? "Intact" : "BROKEN",
        h("span", { class: `status ${integ.ok ? "good" : "critical"}` }, icon(integ.ok ? "ok" : "block"),
          integ.ok ? `${fmtN(integ.events)} events verified` : `at event ${integ.first_bad ?? "?"}`),
        { go: () => ctx.go("integrity") }));

    const series = [
      { key: "allowed", label: "Allowed", color: DECISION.allowed.color },
      { key: "blocked", label: "Blocked", color: DECISION.blocked.color },
      { key: "plc_error", label: "PLC error", color: DECISION.plc_error.color },
    ].filter((sr) => sr.key !== "plc_error" || o.timeline.some((r) => r.decision === "plc_error"));
    const timeline = card("Command decisions", stackedColumns({
      start: o.start, end: o.end, span: o.span, series, height: 190,
      rows: o.timeline.map((r) => ({ t: r.t, key: r.decision, n: r.n })),
      marks: (o.alarm_marks || []).filter((m) => m.severity !== "cleared").map((m) => ({ t: m.t, color: SEVERITY[m.severity].color })),
      onBrush: (a, b) => ctx.setRange({ key: "custom", earliest: a, latest: b }),
    }), { sub: o.span ? `writes per ${spanLabel(o.span)}; drag across the chart to zoom` : "" });

    const byCheck = card("Blocks by check", hbars(
      Object.keys(CHECKS).map((c) => ({ c, n: (o.by_check.find((x) => x.check === c) || {}).n || 0 }))
        .map(({ c, n }) => ({ label: h("span", {}, h("span", { class: "faint" }, `${CHECKS[c].n} `), CHECKS[c].label),
          title: CHECKS[c].label, segs: [{ v: n, color: CHECKS[c].color, name: "blocked" }],
          onClick: () => ctx.go("search", { q: `decision=blocked check=${c}` }) }))),
      { sub: "which of the four checks stopped it" });

    const byRule = card("Top blocking rules", hbars(o.by_rule.map((r) => ({
      label: h("span", { class: "row" }, ruleId(r.rule)), title: r.rule,
      segs: [{ v: r.n, color: (CHECKS[r.check] || {}).color || "var(--series-5)", name: (CHECKS[r.check] || {}).label || r.check }],
      onClick: () => ctx.go("search", { q: `rule=${r.rule}` }),
    })), { empty: "No blocks in this range" }), { sub: "click a rule to see its events" });

    const byTag = card("Writes by tag", hbars(o.by_tag.map((r) => ({
      label: h("span", { class: "mono" }, r.tag), title: r.tag,
      segs: [{ v: r.allowed || 0, color: DECISION.allowed.color, name: "allowed" }, { v: r.blocked || 0, color: DECISION.blocked.color, name: "blocked" }],
      onClick: () => ctx.go("search", { q: `tag=${r.tag} | stats count by decision, rule` }),
    })), { empty: "No writes in this range" }), {
      sub: "allowed and blocked",
      tools: h("span", { class: "chart-legend", style: { padding: 0 } },
        h("span", {}, h("i", { class: "swatch", style: { background: DECISION.allowed.color } }), "Allowed"),
        h("span", {}, h("i", { class: "swatch", style: { background: DECISION.blocked.color } }), "Blocked")),
    });

    const recent = card("Latest blocked commands", table([
      { key: "ts", label: "Time", cls: "num nowrap", render: (r) => fmtTime(r.ts, false) },
      { key: "client", label: "Source", render: (r) => h("span", { class: "mono" }, r.client) },
      { key: "tag", label: "Tag", render: (r) => h("span", { class: "mono" }, r.tag || "-") },
      { key: "value", label: "Value", render: (r) => h("span", { class: "mono trunc" }, r.value || "-") },
      { key: "check", label: "Check", render: (r) => checkTag(r.check) },
      { key: "rule", label: "Rule", render: (r) => ruleId(r.rule) },
      { key: "reason", label: "Reason", cls: "reason" },
    ], o.recent_blocks, { onRow: (r) => ctx.openEvent(r.id), empty: "No blocked commands in this range" }), {
      flush: true, tools: h("a", { href: "#/search?q=decision%3Dblocked" }, "Open in Search"),
    });

    const al = card("Recent alarms", o.alarms.length ? h("div", { class: "stack", style: { gap: "8px" } }, o.alarms.map((a) =>
      h("div", { class: "row", style: { alignItems: "flex-start", cursor: "pointer" }, onclick: () => ctx.openEvent(a.id) },
        h("div", { style: { width: "92px", flex: "none" } }, severityBadge(a.severity)),
        h("div", { style: { minWidth: 0 } }, h("div", {}, a.title), h("div", { class: "faint", style: { fontSize: "12px" } }, `${ago(a.ts)} · ${a.message}`))))) :
      h("div", { class: "empty" }, "No alarms in this range"), { tools: h("a", { href: "#/alarms" }, "All alarms") });

    const top = card("Sources with most blocks", hbars(o.top_clients.filter((c) => c.writes).map((c) => ({
      label: h("span", { class: "mono" }, c.client), title: c.client,
      segs: [{ v: c.writes - c.blocked, color: DECISION.allowed.color, name: "allowed" }, { v: c.blocked, color: DECISION.blocked.color, name: "blocked" }],
      onClick: () => ctx.go("search", { q: `client="${c.client}"` }),
    })), { empty: "No traffic" }), { tools: h("a", { href: "#/sources" }, "All sources") });

    const intro = localStorage.getItem("sg.newcomer") === "done" ? null :
      h("div", { class: "banner info newcomer" }, icon("info"),
        h("span", { class: "grow" }, "New to this console? ", h("b", {}, "How it works"),
          " explains the four checks and what each page is for, with live counts."),
        h("a", { class: "btn sm primary", href: "#/guide" }, "Open"),
        h("button", { class: "btn sm ghost", onclick: (e) => { localStorage.setItem("sg.newcomer", "done"); e.currentTarget.parentElement.remove(); } }, "Dismiss"));
    clear(body).append(...(intro ? [intro] : []), kpis, timeline, h("div", { class: "grid g-3" }, byCheck, byRule, byTag), recent,
      h("div", { class: "grid g-2" }, al, top));
  }

  let last = 0;
  const off = ctx.onLive((kind) => {
    if (kind === "events" && Date.now() - last > 3000) { last = Date.now(); refresh(true); }
  });
  refresh();
  return { refresh, destroy: off };
}
