import { h, clear, icon, api, card, table, fmtTime, ago, fmtN, CHECKS, meter } from "../lib.js";

const LEVEL = { critical: "var(--critical)", serious: "var(--serious)", warning: "var(--warning)", good: "var(--good)" };
const LEVEL_LABEL = { critical: "High", serious: "Elevated", warning: "Low", good: "Normal" };

export function mount(root, ctx, _params, crumb) {
  let group = localStorage.getItem("sg.group") || "host";
  const seg = h("div", { class: "seg" }, [["host", "By host"], ["connection", "By connection"]].map(([k, l]) =>
    h("button", { class: k === group ? "on" : "", onclick: (e) => {
      group = k; localStorage.setItem("sg.group", k);
      [...e.target.parentNode.children].forEach((b) => b.classList.toggle("on", b === e.target)); refresh();
    } }, l)));
  const box = h("div");
  root.append(h("div", { class: "stack" },
    h("div", { class: "banner", style: { borderColor: "var(--border)", background: "var(--surface-1)" } }, icon("info"),
      h("span", { class: "muted" }, "Triage score 0–100 = 40 × share of writes blocked + 6 per attack alarm + 0.75 per probe (max 40) + 1 per block (max 20). It ranks what to look at first; it is not a verdict.")),
    card("Sources", box, { flush: true, tools: seg, sub: "every client that talked to the Gate" })));

  async function refresh() {
    try {
      const d = await api(`/api/clients?${ctx.qs({ group })}`);
      crumb(`${ctx.rangeLabel()} · ${fmtN(d.clients.length)} sources`);
      clear(box).append(table([
        { key: "risk", label: "Triage", render: (r) => h("span", { class: "risk" }, h("b", {}, r.risk), meter(r.risk, LEVEL[r.level]),
          h("span", { class: `status ${r.level === "good" ? "good" : r.level}`, style: { fontSize: "12px" } }, LEVEL_LABEL[r.level])) },
        { key: "client", label: "Source", render: (r) => h("span", { class: "mono" }, r.client) },
        { key: "protocol", label: "Protocol", render: (r) => r.protocol === "opcua" ? "OPC UA" : "Modbus" },
        { key: "connections", label: "Conns", cls: "r num" },
        { key: "writes", label: "Writes", cls: "r num", render: (r) => fmtN(r.writes) },
        { key: "blocked", label: "Blocked", cls: "r num", render: (r) => r.blocked ? h("span", { class: "status critical" }, fmtN(r.blocked)) : "0" },
        { key: "block_ratio", label: "Block %", cls: "r num", render: (r) => `${r.block_ratio}%` },
        { key: "checks", label: "Stopped by", sort: (r) => r.blocked, render: (r) => {
          const tot = Object.values(r.checks).reduce((a, b) => a + b, 0);
          if (!tot) return h("span", { class: "faint" }, "-");
          return h("div", { class: "hbar-track", style: { width: "120px" }, title: Object.entries(r.checks).map(([k, n]) => `${(CHECKS[k] || {}).label || k}: ${n}`).join(", ") },
            Object.entries(r.checks).map(([k, n]) => h("div", { class: "hbar-seg", style: { width: `${(100 * n) / tot}%`, background: (CHECKS[k] || {}).color || "var(--series-5)", borderRadius: "2px" } })));
        } },
        { key: "probes", label: "Probes", cls: "r num" },
        { key: "approvals", label: "Approvals", cls: "r num" },
        { key: "alarms", label: "Alarms", cls: "reason", sort: (r) => r.alarms.length, render: (r) => r.alarms.length ? h("span", { class: "status serious" }, icon("warn"), `${r.alarms.length} · ${[...new Set(r.alarms)].join(", ")}`) : h("span", { class: "faint" }, "-") },
        { key: "first", label: "First seen", cls: "num nowrap", render: (r) => fmtTime(r.first) },
        { key: "last", label: "Last seen", cls: "nowrap", render: (r) => ago(r.last) },
      ], d.clients, { onRow: (r) => ctx.go("search", { q: group === "host" ? `client="${r.client}*"` : `client="${r.client}"` }), empty: "No sources in this range" }));
    } catch (e) { clear(box).append(h("div", { class: "banner critical" }, e.message)); }
  }
  refresh();
  return { refresh };
}
