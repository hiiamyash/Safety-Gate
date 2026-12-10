import { h, clear, api, card, table, checkTag, ruleId, ago, fmtN, toast, icon, CHECKS } from "../lib.js";
import { sparkline } from "../charts.js";

export function mount(root, ctx, _params, crumb) {
  const box = h("div");
  const limits = h("div");
  const opBox = h("div");
  root.append(h("div", { class: "stack" },
    card("Add a rule (operator)", opBox, { sub: "operator rules can only make the Gate stricter than the engineering rules; every change is audited" }),
    card("Protection rules", box, { flush: true, sub: "what each check enforces, where the rule comes from, and how often it fired; OP = added by an operator" }),
    card("Detection thresholds", limits, { sub: "config/rules.yaml: alarms and read policy" })));

  async function refresh() {
    try {
      const d = await api(`/api/rules?${ctx.qs()}`);
      const total = d.rules.reduce((a, r) => a + r.hits, 0);
      crumb(`${ctx.rangeLabel()} · ${fmtN(total)} blocks`);
      clear(box).append(table([
        { key: "id", label: "Rule", render: (r) => h("span", { class: "row" }, ruleId(r.id), r.operator ? h("span", { class: "badge op" }, "OP") : null) },
        { key: "check", label: "Check", render: (r) => h("span", { class: "row" }, h("span", { class: "faint" }, CHECKS[r.check] ? CHECKS[r.check].n : ""), checkTag(r.check)), sort: (r) => (CHECKS[r.check] || {}).n },
        { key: "kind", label: "Type" },
        { key: "target", label: "Applies to", cls: "wrap", render: (r) => h("span", { class: "mono" }, r.target || "-") },
        { key: "logic", label: "Logic", cls: "reason", render: (r) => h("span", {}, r.logic, r.reason ? h("div", { class: "faint" }, r.reason) : null) },
        { key: "source", label: "Source", cls: "reason" },
        { key: "hits", label: "Blocks", cls: "r num", render: (r) => fmtN(r.hits) },
        { key: "spark", label: "Trend", sort: (r) => r.hits, render: (r) => sparkline(r.spark, (CHECKS[r.check] || {}).color, 90) },
        { key: "last_hit", label: "Last fired", cls: "nowrap", render: (r) => r.last_hit ? ago(r.last_hit) : h("span", { class: "faint" }, "never") },
      ], d.rules, { onRow: (r) => ctx.go("search", { q: `rule=${r.id}` }) }));
      const a = d.alarm_limits || {};
      const kv = (k, v) => [h("dt", {}, k), h("dd", {}, v)];
      clear(limits).append(h("dl", { class: "kv", style: { gridTemplateColumns: "260px 1fr" } },
        kv("Window", `${a.window_s ?? "-"} s`),
        kv("Blocked-commands alarm", `more than ${a.max_blocked ?? "-"} blocked commands from one source in the window`),
        kv("Write-burst alarm", `more than ${a.max_writes ?? "-"} writes from one source in the window`),
        kv("Scan alarm", `more than ${a.max_probes ?? "-"} distinct unknown addresses, nodes or function codes`),
        kv("Reads of unmapped addresses", d.reads && d.reads.unmapped === "deny" ? "refused (Modbus exception 2)" : "allowed, audited and counted as probing")));
    } catch (e) { clear(box).append(h("div", { class: "banner critical" }, e.message)); }
  }
  // ---------------------------------------------------------------- operator rules editor
  async function change(body, okMsg) {
    try {
      await api("/api/control", { method: "POST", body: JSON.stringify(body) });
      toast(okMsg, "good");
      drawOp(); refresh();
    } catch (e) { toast(e.message, "critical"); }
  }

  async function drawOp() {
    let c;
    try { c = await api("/api/control"); } catch (e) { clear(opBox).append(h("div", { class: "banner critical" }, e.message)); return; }
    clear(opBox);
    if (!c.can_edit) opBox.append(h("div", { class: "banner warning" }, icon("key"), "Your account is view-only; an operator account can add rules here."));
    const tagSel = () => h("select", { class: "select" }, c.writable_tags.map((t) => h("option", { value: t }, t)));
    const num = (ph) => h("input", { class: "input", type: "number", min: 0, max: 65535, placeholder: ph, style: { width: "110px" } });
    const dis = c.can_edit ? null : "";

    // 1. tighten a limit
    const t1 = tagSel(), mn = num("min"), mx = num("max"), rt = num("max change/min");
    const baseOf = () => {
      const b = c.base.tags[t1.value] || {};
      return `engineering limits: ${b.min ?? "-"} to ${b.max ?? "-"}${b.max_rate_per_min ? `, ${b.max_rate_per_min}/min` : ""}`;
    };
    const baseTxt = h("span", { class: "faint" }, baseOf());
    t1.onchange = () => { baseTxt.textContent = baseOf(); };
    // 2. interlock
    const deny = h("input", { class: "input", placeholder: "e.g. dose_setpoint > 120 and clear_level > 80", style: { flex: "1", minWidth: "280px" } });
    const why = h("input", { class: "input", placeholder: "reason shown in the audit log", style: { flex: "1", minWidth: "200px" } });
    // 3. approval
    const t3 = tagSel();

    opBox.append(h("div", { class: "op-forms" },
      h("div", { class: "op-row" }, h("b", {}, "Tighten a limit"), t1, mn, mx, rt,
        h("button", { class: "btn primary", disabled: dis, onclick: () => change({ action: "add_limit", tag: t1.value, min: mn.value, max: mx.value, max_rate_per_min: rt.value }, `Limit on ${t1.value} tightened`) }, "Add"), baseTxt),
      h("div", { class: "op-row" }, h("b", {}, "Add an interlock"), deny, why,
        h("button", { class: "btn primary", disabled: dis, onclick: () => change({ action: "add_interlock", deny: deny.value, reason: why.value }, "Interlock added") }, "Add")),
      h("div", { class: "op-row" }, h("b", {}, "Require approval"), t3,
        h("button", { class: "btn primary", disabled: dis, onclick: () => change({ action: "add_approval", tag: t3.value }, `Writes to ${t3.value} now need a person`) }, "Add"),
        h("span", { class: "faint" }, "names: any tag; operators: == != < <= > >=; join with and / or"))));

    const r = c.rules;
    const rows = [
      ...Object.entries(r.tags).map(([t, l]) => ({ kind: "limit", key: t, what: `${t}: ${["min", "max"].filter((k) => l[k] !== undefined).map((k) => `${k} ${l[k]}`).join(", ")}${l.max_rate_per_min !== undefined ? ` rate ${l.max_rate_per_min}/min` : ""}` })),
      ...r.interlocks.map((i) => ({ kind: "interlock", key: i.id, what: `${i.id}: deny when ${i.deny}${i.reason && i.reason !== i.deny ? ` (${i.reason})` : ""}` })),
      ...r.approval_required.map((t) => ({ kind: "approval", key: t, what: `writes to ${t} need an operator's approval` })),
    ];
    opBox.append(h("div", { class: "op-list" }, rows.length ? rows.map((x) => h("div", { class: "op-item" },
      h("span", { class: "badge op" }, x.kind), h("span", { class: "mono" }, x.what),
      c.can_edit ? h("button", { class: "btn sm", onclick: () => change({ action: "remove", kind: x.kind, key: x.key }, "Rule removed") }, "Remove") : null))
      : h("div", { class: "faint" }, "No operator rules yet: the Gate enforces the engineering rules in config/rules.yaml."),
    c.by ? h("div", { class: "faint" }, `last change by ${c.by} ${ago(c.ts)}`) : null));
  }

  drawOp();
  refresh();
  return { refresh };
}
