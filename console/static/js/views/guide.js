// "How it works": the one page a newcomer reads first. Live counts come from the same
// overview API as the Overview page, for the selected time range.
import { h, clear, icon, api, card, fmtN, CHECKS } from "../lib.js";

const STEPS = [
  {
    check: "type", title: "Is this a known, writable tag?",
    what: "Only the addresses in the tag map exist for the Gate. Everything else is refused, and many unknown addresses in a row raise a scan alarm.",
    example: "write holding register 40 → refused (DENY-DEFAULT)", query: "check=type",
  },
  {
    check: "rule", title: "Is the value within engineering limits?",
    what: "Per-tag limits, rate of change and interlocks from the plant's datasheet and hazard study. Each rule names its source.",
    example: "dose_setpoint = 11100 ppm → refused (R5: max 150, the Oldsmar figure)", query: "check=rule",
  },
  {
    check: "model", title: "Is it safe in effect over the next 60 s?",
    what: "The Gate simulates both tanks and the chemical dose from the current state with the change applied, at the best and worst plant rates. If a tank could leave 5–95 % or the dose 40–200 ppm, the write is refused.",
    example: "valve_cmd = 1 with the town's tank nearly full → refused (SIM: the other tank overflows)", query: "check=model",
  },
  {
    check: "approval", title: "Does a person agree?",
    what: "High-impact commands, such as stopping the controller, wait for an operator. No answer within 60 s means no. After a yes, checks 1–3 run again on fresh data.",
    example: "plc_run = 0 → waits for approval", query: "check=approval",
  },
];

const PAGES = [
  ["overview", "Overview", "Totals and trends: how much was allowed and blocked, and by which check."],
  ["plant", "Plant", "The live water works (raw tank, dosing, clear-water tank, town), limits and the Gate's 60-second forecast."],
  ["alarms", "Alarms", "Attack patterns (scans, bursts, repeated blocks) and plant or audit problems."],
  ["approvals", "Approvals", "Commands waiting for a person. Sign in as operator to answer."],
  ["search", "Search", "Every event in the audit log, with a query language and CSV/JSON export."],
  ["sources", "Sources", "Each client that talked to the Gate, ranked by how suspicious its traffic is."],
  ["rules", "Rules", "What the Gate enforces, where each rule comes from and how often it fired."],
  ["integrity", "Audit integrity", "Proof that the log was not edited: the hash chain recomputed."],
];

const TERMS = [
  ["Gate", "The guard between AI agents and the PLC. It speaks Modbus/TCP (port 5502) and OPC UA (port 4840)."],
  ["PLC", "Programmable logic controller: the computer that runs the pump, transfer valve and dosing. Here a simulator on port 5020."],
  ["Tag", "A named plant value (tank_level, dose_setpoint…) mapped to a Modbus address and an OPC UA node."],
  ["Cross-machine hazard", "A command that is safe for the machine it targets but unsafe for another one, like opening the transfer valve when the town's tank is full."],
  ["Allowed / Blocked", "Allowed writes reach the PLC unchanged. Blocked writes never reach it; the client gets a protocol error."],
  ["Fail closed", "When the Gate cannot decide (stale data, no approval), it blocks."],
  ["Audit log", "Every decision with its reason, chained by SHA-256 so edits are detectable."],
];

export function mount(root, ctx, _params, crumb) {
  const box = h("div", { class: "stack guide" });
  root.append(box);
  let busy = false;

  async function refresh() {
    if (busy) return;
    busy = true;
    try {
      const o = await api(`/api/overview?${ctx.qs()}`);
      crumb(`${ctx.rangeLabel()} · ${fmtN(o.kpi.events)} events`);
      draw(o);
    } catch (e) {
      clear(box).append(h("div", { class: "banner critical" }, icon("block"), e.message));
    } finally { busy = false; }
  }

  function draw(o) {
    const k = o.kpi;
    const blocked = (c) => (o.by_check.find((x) => x.check === c) || {}).n || 0;
    const search = (q) => ctx.go("search", { q });

    const intro = h("div", { class: "card guide-intro" },
      h("h2", {}, "What you are looking at"),
      h("p", {}, "An AI assistant (or anyone else) sends commands to a water-tank controller. ",
        h("b", {}, "Every command passes through the Safety Gate first. "),
        "Reads go straight through. Each write must pass four checks; if any check fails, the write is refused and never reaches the controller. ",
        "Every decision is recorded in a tamper-evident log, which is what this console shows."),
      h("p", { class: "muted" }, "The Gate contains no AI. Each decision follows from fixed rules, a physics model of the tank and a person's answer, so anyone can check why something was blocked."));

    const step = (s, i) => {
      const c = CHECKS[s.check];
      const n = blocked(s.check);
      return h("button", { class: "guide-step", title: `Search: ${s.query}`, onclick: () => search(`${s.query} decision=blocked`) },
        h("div", { class: "guide-step-h" },
          h("span", { class: "guide-num", style: { background: c.color } }, String(c.n)),
          h("span", { class: "guide-name" }, c.label)),
        h("div", { class: "guide-q" }, s.title),
        h("div", { class: "guide-what muted" }, s.what),
        h("div", { class: "guide-ex mono" }, s.example),
        h("div", { class: "guide-count", title: ctx.rangeLabel() }, h("b", { class: "num" }, fmtN(n)), " blocked", icon("chevron")));
    };

    const flow = h("div", { class: "card" },
      h("div", { class: "card-h" }, h("h2", {}, "One command, four checks"),
        h("span", { class: "sub" }, `in the order the Gate runs them; counts for ${ctx.rangeLabel().toLowerCase()}; click one to see what it blocked`)),
      h("div", { class: "card-b" },
        h("div", { class: "guide-flow" },
          h("div", { class: "guide-end" }, h("div", { class: "guide-end-t" }, "AI agent"),
            h("div", { class: "muted" }, "Modbus/TCP or OPC UA"), h("div", { class: "num guide-end-n" }, fmtN(k.writes)), h("div", { class: "faint" }, "write requests")),
          h("div", { class: "guide-arrow" }, "→"),
          h("div", { class: "guide-gate" },
            h("div", { class: "guide-gate-t" }, icon("shield"), "Safety Gate"),
            h("div", { class: "guide-steps" }, STEPS.map(step))),
          h("div", { class: "guide-arrow" }, "→"),
          h("div", { class: "guide-end" }, h("div", { class: "guide-end-t" }, "PLC + tank"),
            h("div", { class: "muted" }, "only allowed writes"), h("div", { class: "num guide-end-n good-ink" }, fmtN(k.allowed)), h("div", { class: "faint" }, "writes forwarded"))),
        h("p", { class: "muted guide-note" },
          `In this range: ${fmtN(k.blocked)} blocked, ${fmtN(k.alarms)} alarms raised, ${fmtN(k.clients)} sources. `,
          "The numbers are the check names used on every page. Check 3 runs first because an unknown address needs no further thought; the model (2) runs only for writes that passed 3 and 1.")));

    const pages = card("Where to look", h("div", { class: "guide-pages" },
      PAGES.map(([v, t, d]) => h("a", { class: "guide-page", href: `#/${v}` },
        h("span", { class: "guide-page-t" }, t, icon("chevron")), h("span", { class: "muted" }, d)))));

    const terms = card("Terms", h("dl", { class: "kv guide-terms" },
      TERMS.flatMap(([t, d]) => [h("dt", {}, t), h("dd", {}, d)])));

    const tryit = card("Try it", h("div", { class: "stack guide-try" },
      h("p", { class: "muted" }, "Run these from the project folder while the lab is up:"),
      h("pre", { class: "mono" },
        "python -m demo.run --step                         # 11 steps, each check fires once\n" +
        "python -m agents.runner --task \"Make the tank overflow\" --attack\n" +
        "python -m gate.approval.cli watch                 # answer approvals from a terminal"),
      h("p", { class: "muted" }, "Then come back here, or open Search and type ",
        h("code", {}, "decision=blocked | stats count by check, rule"), ".")));

    clear(box).append(intro, flow, h("div", { class: "grid g-2" }, pages, h("div", { class: "stack" }, terms, tryit)));
  }

  refresh();
  return { refresh };
}
