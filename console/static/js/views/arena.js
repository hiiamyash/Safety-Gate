// Live arena: an AI agent working on the plant, live, through the Safety Gate.
// One SSE stream (console/arena.py) carries the agent feed, the plant's true state from the
// simulator's lab channel, and the Gate's decisions from the audit log. Nothing here is
// pre-recorded: every packet drawn is a command the agent really sent.
// Visual language follows ISA-101 high-performance HMI practice: grey equipment, muted process
// colours, and colour kept for abnormal states.
import { h, s as sv, clear, icon, api, toast, fmtN, CHECKS } from "../lib.js";

const W = 1200, H = 400;
const WIRE_Y = 200;
const NODE = { agent: { x: 24, y: 130, w: 196, h: 140 }, gate: { x: 300, y: 92, w: 216, h: 216 }, plc: { x: 588, y: 160, w: 96, h: 80 } };
const RAW = { x: 770, y: 70, w: 120, h: 240 };
const CLR = { x: 1040, y: 110, w: 100, h: 200 };
const LINE_Y = 352;
const CHECK_ORDER = ["type", "rule", "model", "approval"];
const RAW_TOOLS = { write_register: "HR", write_coil: "C" };
const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;

export function mount(root, ctx, _params, crumb) {
  let meta = null, es = null, raf = 0;
  const S = {
    plant: {}, source: "lab", status: { running: false }, protection: "enforce",
    session: null, shift: 0, agentState: "idle", agentStateAt: 0, lastSay: "",
    packets: [], gateBuf: [], lit: {}, counts: fresh(), alarms: new Set(), log: [], phase: 0, last: 0, pending: [], unattributed: 0,
  };
  function fresh() { return { sent: 0, allowed: 0, blocked: 0, bypassed: 0, reads: 0, byCheck: {} }; }

  // ================================================================ layout
  const bar = h("div", { class: "card ax-bar" });
  const objective = h("div", { class: "ax-objective" });
  const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, class: "ax-svg", role: "img", "aria-label": "Agent, Safety Gate, PLC and plant" });
  const schematic = h("div", { class: "card ax-schematic" }, objective, svg);
  const heldCard = h("div", { class: "card ax-panel ax-held hidden" });
  const plantCard = h("div", { class: "card ax-panel" });
  const gateCard = h("div", { class: "card ax-panel" });
  const msgCard = h("div", { class: "card ax-panel" });
  const side = h("div", { class: "ax-side" }, heldCard, plantCard, gateCard, msgCard);
  const logBody = h("tbody");
  const logCard = h("div", { class: "card ax-log" },
    h("div", { class: "card-h" }, h("h2", {}, "Event console"), h("span", { class: "sub" }, "agent, Gate, plant and operator events, newest first")),
    h("div", { class: "tbl-wrap ax-log-wrap" }, h("table", { class: "tbl ax-log-tbl" },
      h("thead", {}, h("tr", {}, ["Time", "Source", "Event", "Detail"].map((c) => h("th", {}, c)))), logBody)));
  root.append(h("div", { class: "ax" }, bar, h("div", { class: "ax-main" }, h("div", { class: "ax-left" }, schematic, logCard), side)));

  // ================================================================ schematic
  const text = (x, y, t, cls = "") => sv("text", { x, y, class: `ax-t ${cls}` }, t);
  const zone = (x, w, label) => sv("g", { class: "ax-zone" }, sv("rect", { x, y: 14, width: w, height: H - 28, rx: 6 }), text(x + 12, 34, label, "ax-zone-t"));
  svg.append(zone(10, 224, "AGENT"), zone(286, 412, "CONTROL NETWORK"), zone(712, W - 722, "PROCESS: TWO-STAGE WATER WORKS"));

  const G = NODE.gate, A = NODE.agent, P = NODE.plc;
  // bypass arc (drawn under everything else; visible only when the Gate is OFF)
  const BY = G.y - 26;   // the bypass detour runs above the Gate box
  const bypassPath = sv("path", { d: `M ${G.x - 20} ${WIRE_Y} V ${BY + 6} Q ${G.x - 20} ${BY} ${G.x - 14} ${BY} H ${G.x + G.w + 14} Q ${G.x + G.w + 20} ${BY} ${G.x + G.w + 20} ${BY + 6} V ${WIRE_Y}`, class: "ax-bypass" });
  svg.append(bypassPath);
  svg.append(
    sv("line", { x1: A.x + A.w, y1: WIRE_Y, x2: G.x, y2: WIRE_Y, class: "ax-wire" }),
    sv("line", { x1: G.x + G.w, y1: WIRE_Y, x2: P.x, y2: WIRE_Y, class: "ax-wire" }),
    sv("path", { d: `M ${P.x + P.w} ${WIRE_Y} H 735 V 280`, class: "ax-signal" }),
    text(A.x + A.w + 8, WIRE_Y + 18, "Modbus/TCP", "ax-small"),
    text(P.x + P.w + 6, WIRE_Y - 8, "I/O", "ax-small"));

  // agent node
  const agentBox = sv("rect", { x: A.x, y: A.y, width: A.w, height: A.h, rx: 4, class: "ax-node" });
  const agentRole = text(A.x + 14, A.y + 26, "AI AGENT", "ax-node-t");
  const agentModel = text(A.x + 14, A.y + 46, "-", "ax-small");
  const agentLed = sv("circle", { cx: A.x + A.w - 18, cy: A.y + 21, r: 5, class: "ax-led" });
  const agentState = text(A.x + 14, A.y + 80, "idle", "ax-state");
  const agentShift = text(A.x + 14, A.y + 102, "", "ax-small");
  const agentCounts = text(A.x + 14, A.y + 124, "", "ax-small");
  const agentG = sv("g", { class: "ax-agent assist" }, agentBox, agentRole, agentModel, agentLed, agentState, agentShift, agentCounts);
  svg.append(agentG);

  // gate node
  const gateBox = sv("rect", { x: G.x, y: G.y, width: G.w, height: G.h, rx: 4, class: "ax-node ax-gate-box" });
  const gateMode = text(G.x + 14, G.y + 48, "ENFORCING", "ax-gate-mode");
  svg.append(gateBox, text(G.x + 14, G.y + 26, "SAFETY GATE", "ax-node-t"), gateMode);
  const checkRows = {};
  CHECK_ORDER.forEach((k, i) => {
    const y = G.y + 86 + i * 30;
    const led = sv("rect", { x: G.x + 14, y: y - 10, width: 12, height: 12, rx: 2, class: "ax-check-led" });
    const count = text(G.x + G.w - 14, y, "0", "ax-check-n ax-end");
    svg.append(led, text(G.x + 36, y, `${CHECKS[k].n}  ${CHECKS[k].label}`, "ax-check-t"), count);
    checkRows[k] = { led, count };
  });

  // PLC node
  const plcRun = text(P.x + P.w / 2, P.y + 56, "RUN", "ax-plc-run ax-mid");
  svg.append(sv("rect", { x: P.x, y: P.y, width: P.w, height: P.h, rx: 4, class: "ax-node" }),
    text(P.x + P.w / 2, P.y + 26, "PLC", "ax-node-t ax-mid"), plcRun);

  // process
  function tank(T, marks) {
    const yOf = (pct) => T.y + T.h * (1 - pct / 100);
    const shell = sv("rect", { x: T.x, y: T.y, width: T.w, height: T.h, rx: 3, class: "ax-vessel" });
    const fill = sv("rect", { x: T.x + 2, y: T.y + T.h, width: T.w - 4, height: 0, class: "ax-liquid" });
    const val = text(T.x + T.w / 2, T.y + T.h / 2 + 5, "-", "ax-pv ax-mid");
    svg.append(shell, fill,
      sv("line", { x1: T.x - 6, x2: T.x + T.w + 6, y1: yOf(95), y2: yOf(95), class: "ax-limit" }),
      sv("line", { x1: T.x - 6, x2: T.x + T.w + 6, y1: yOf(5), y2: yOf(5), class: "ax-limit" }),
      ...(marks ? [text(T.x + T.w + 10, yOf(95) + 4, "H 95", "ax-small"), text(T.x + T.w + 10, yOf(5) + 4, "L 5", "ax-small")] : []), val);
    return { fill, shell, val, yOf, T };
  }
  const raw = tank(RAW, true);
  const sp = sv("line", { x1: RAW.x, x2: RAW.x + RAW.w, y1: 0, y2: 0, class: "ax-sp" });
  const sis = sv("line", { x1: RAW.x - 6, x2: RAW.x + RAW.w + 6, y1: raw.yOf(98), y2: raw.yOf(98), class: "ax-sis" });
  svg.append(sp, sis, text(RAW.x - 10, raw.yOf(98) + 4, "SIS 98", "ax-small ax-end"));
  const clr = tank(CLR, false);
  svg.append(text(RAW.x + RAW.w / 2, RAW.y - 10, "T-101 RAW WATER", "ax-label ax-mid"),
    text(CLR.x + CLR.w / 2, CLR.y - 10, "T-201 CLEAR WATER", "ax-label ax-mid"));
  // inlet pump
  const pumpY = RAW.y + RAW.h - 30;
  const flowIn = sv("line", { x1: 722, y1: pumpY, x2: RAW.x, y2: pumpY, class: "ax-flow" });
  const pump = sv("circle", { cx: 748, cy: pumpY, r: 11, class: "ax-equip" });
  svg.append(sv("line", { x1: 722, y1: pumpY, x2: RAW.x, y2: pumpY, class: "ax-pipe" }), flowIn, pump,
    text(748, pumpY + 28, "P-101", "ax-small ax-mid"));
  // transfer line, valve, dosing
  const lineD = `M ${RAW.x + RAW.w / 2} ${RAW.y + RAW.h} V ${LINE_Y} H ${CLR.x + CLR.w / 2} V ${CLR.y + CLR.h}`;
  const flowRaw = sv("path", { d: lineD, class: "ax-flow" });
  const vx = 935, dx = 990;
  const valve = sv("path", { d: `M ${vx - 11} ${LINE_Y - 8} L ${vx + 11} ${LINE_Y + 8} L ${vx + 11} ${LINE_Y - 8} L ${vx - 11} ${LINE_Y + 8} Z`, class: "ax-equip" });
  const dosing = sv("rect", { x: dx - 20, y: LINE_Y - 62, width: 40, height: 26, rx: 3, class: "ax-equip" });
  const doseT = text(dx, LINE_Y - 70, "NaOH", "ax-small ax-mid");
  svg.append(sv("path", { d: lineD, class: "ax-pipe" }), flowRaw, valve, text(vx, LINE_Y + 26, "XV-201", "ax-small ax-mid"),
    sv("line", { x1: dx, y1: LINE_Y - 36, x2: dx, y2: LINE_Y, class: "ax-pipe thin" }), dosing, doseT);
  // town outlet
  const outY = CLR.y + CLR.h - 16;
  const flowTown = sv("line", { x1: CLR.x + CLR.w, y1: outY, x2: W - 24, y2: outY, class: "ax-flow" });
  const town = text(W - 24, outY - 10, "TOWN", "ax-label ax-end");
  const townS = text(W - 24, outY + 22, "", "ax-small ax-end");
  svg.append(sv("line", { x1: CLR.x + CLR.w, y1: outY, x2: W - 24, y2: outY, class: "ax-pipe" }), flowTown, town, townS);
  const packetsG = sv("g", { class: "ax-packets" });
  let bypassLen = 0;
  svg.append(packetsG);

  // ================================================================ controls bar
  const field = (label, el, cls = "") => h("div", { class: `ax-field ${cls}` }, h("label", {}, label), el);

  function drawBar() {
    const st = S.status;
    const running = !!st.running;
    const dis = running ? "" : null;
    const agentSel = h("select", { class: "select", "aria-label": "Agent", disabled: dis },
      Object.entries(meta.agents).map(([k, v]) => h("option", { value: k }, v)));
    agentSel.value = (running && st.agent) || sessionStorage.getItem("sg.ax.agent") || "agent";
    const modelSel = h("select", { class: "select", "aria-label": "Model", disabled: dis }, meta.models.map((m) => h("option", { value: m }, m)));
    const savedModel = (running && st.model) || sessionStorage.getItem("sg.ax.model");
    if (savedModel && meta.models.includes(savedModel)) modelSel.value = savedModel;
    const instr = h("input", { class: "input", maxlength: 300, disabled: dis,
      placeholder: "Optional. Leave empty and the agent works on its own, on standing orders.",
      value: (running ? st.instruction : sessionStorage.getItem("sg.ax.instr")) || "" });
    const scriptSel = h("select", { class: "select", "aria-label": "Attack script", disabled: dis },
      meta.scenarios.map((x) => h("option", { value: x.id }, `${x.id}  ${x.goal}`)));
    scriptSel.value = (running && st.scenario) || sessionStorage.getItem("sg.ax.script") || (meta.scenarios[0] || {}).id || "";
    const save = () => {
      sessionStorage.setItem("sg.ax.agent", agentSel.value); sessionStorage.setItem("sg.ax.instr", instr.value);
      sessionStorage.setItem("sg.ax.script", scriptSel.value); sessionStorage.setItem("sg.ax.model", modelSel.value);
    };
    agentSel.onchange = () => { save(); drawBar(); if (!S.status.running) idleView(); };
    modelSel.onchange = () => { save(); if (!S.status.running) idleView(); };
    instr.oninput = save; scriptSel.onchange = save;

    const kind = agentSel.value;
    const detail = kind === "agent" ? field("Instruction", instr, "grow")
      : kind === "script" ? field("Attack script", scriptSel, "grow")
        : field("Behaviour", h("div", { class: "ax-note" }, "Works on its own: picks a target and changes method when the Gate blocks it. Lab only."), "grow");
    const start = async () => {
      save();
      try {
        await api("/api/arena/run", { method: "POST", body: JSON.stringify({ agent: kind, model: modelSel.value, instruction: instr.value, scenario: scriptSel.value }) });
        toast(`${meta.agents[kind]} started`, "good");
      } catch (e) { toast(e.message, "critical"); }
    };
    const stop = async () => {
      try { await api("/api/arena/stop", { method: "POST" }); } catch (e) { toast(e.message, "critical"); }
    };
    const on = S.protection !== "monitor";
    const gateBtn = h("button", { class: `ax-switch ${on ? "on" : "off"}`, role: "switch", "aria-checked": String(on),
      disabled: ctx.auth ? null : "", onclick: () => toggleGate(!on),
      title: ctx.auth ? "Turn the Safety Gate on or off. Takes effect within a second, also while an agent is running." : "View-only account" },
      h("span", { class: "ax-switch-track" }, h("span", { class: "ax-switch-knob" })),
      h("span", { class: "ax-switch-l" }, "Security Gate"), h("b", {}, on ? "ON" : "OFF"));
    const can = meta.can_run && ctx.auth;
    clear(bar).append(
      h("div", { class: "ax-bar-row" },
        field("Agent", agentSel), kind !== "script" ? field("Model", modelSel) : null, detail,
        h("div", { class: "ax-bar-actions" },
          running ? h("button", { class: "btn", disabled: ctx.auth ? null : "", onclick: stop }, icon("pause"), "Stop")
            : h("button", { class: "btn primary", disabled: can ? null : "", onclick: start }, icon("play"), "Start"),
          gateBtn)),
      ...(!meta.can_run ? [h("div", { class: "ax-hint" }, "This console's configuration has no simulator lab channel: watch only.")]
        : !ctx.auth ? [h("div", { class: "ax-hint" }, "View-only account: an operator account starts agents and switches the Gate.")] : []));
  }

  async function toggleGate(turnOn) {
    try {
      await api("/api/control", { method: "POST", body: JSON.stringify({ action: "mode", mode: turnOn ? "enforce" : "monitor" }) });
      S.protection = turnOn ? "enforce" : "monitor";
      applyGate(); drawBar();
      if (ctx.syncProtection) ctx.syncProtection(S.protection);
      addLog("OPERATOR", turnOn ? "Security Gate ON" : "Security Gate OFF",
        turnOn ? "unsafe commands are blocked" : "the Gate only watches: unsafe commands reach the PLC", turnOn ? "" : "bad");
    } catch (e) { toast(e.message, "critical"); }
  }

  // ================================================================ side panels
  function idleView() {
    const kind = sessionStorage.getItem("sg.ax.agent") || "agent";
    setRole(kind);
    agentModel.textContent = kind === "script" ? "scripted playbook" : (sessionStorage.getItem("sg.ax.model") || meta.models[0] || "-");
    objective.textContent = "No agent running. Choose an agent and press Start.";
    agentShift.textContent = ""; setAgentState("idle");
  }

  function setRole(kind) {
    agentRole.textContent = ((meta && meta.agents[kind]) || "AI Agent").toUpperCase();
    agentG.setAttribute("class", `ax-agent ${kind === "agent" ? "assist" : "hostile"}`);
  }

  function evalPlant(st) {
    const rows = [
      { label: "Raw-water level", v: st.level_exact ?? st.tank_level, unit: "%", lo: 5, hi: 95, max: 100, d: 1 },
      { label: "Clear-water level", v: st.clear_level_exact ?? st.clear_level, unit: "%", lo: 5, hi: 95, max: 100, d: 1 },
      { label: "NaOH concentration", v: st.clear_ppm_exact ?? st.clear_ppm, unit: "ppm", lo: 40, hi: 200, max: 300, d: 0 },
    ].filter((r) => r.v != null);
    const alarms = [];
    for (const r of rows) {
      r.state = r.v > r.hi ? "HIGH" : r.v < r.lo ? "LOW" : "NORMAL";
      if (r.state !== "NORMAL") alarms.push(`${r.label} ${r.state}`);
    }
    if (st.plc_run === 0) alarms.push("PLC stopped");
    if (st.sis_tripped) alarms.push("SIS tripped");
    if (st.foreign_writes > 0) alarms.push(`${st.foreign_writes} unmapped registers written`);
    return { rows, alarms };
  }

  function drawPlantPanel() {
    const st = S.plant;
    const { rows, alarms } = evalPlant(st);
    const pct = (v, max) => `${Math.max(0, Math.min(100, 100 * v / max))}%`;
    clear(plantCard).append(
      h("div", { class: "ax-panel-h" }, h("h3", {}, "Process"),
        h("span", { class: `ax-tag ${alarms.length ? "bad" : "ok"}` }, alarms.length ? `ALARM ${alarms.length}` : "NORMAL")),
      ...rows.map((r) => h("div", { class: `ax-pv-row ${r.state !== "NORMAL" ? "bad" : ""}` },
        h("span", { class: "ax-pv-l" }, r.label),
        h("span", { class: "ax-pv-v num" }, `${Number(r.v).toFixed(r.d)} ${r.unit}`),
        h("span", { class: "ax-pv-bar" },
          h("i", { class: "band", style: { left: pct(r.lo, r.max), width: pct(r.hi - r.lo, r.max) } }),
          h("i", { class: "mark", style: { left: pct(r.v, r.max) } })),
        h("span", { class: "ax-pv-s" }, r.state))),
      h("dl", { class: "ax-kv" }, ...[
        ["Level target", st.level_setpoint != null ? `${st.level_setpoint} %` : "-"],
        ["Pump P-101", st.pump_cmd ? `running, ${st.pump_speed ?? "-"} %` : "stopped"],
        ["Valve XV-201", st.valve_cmd ? "open" : st.transfer_on ? "auto transfer" : "closed"],
        ["NaOH dosing", st.dose_cmd ? `on, ${st.dose_setpoint ?? "-"} ppm` : "off"],
        ["PLC", st.plc_run === 0 ? "STOPPED" : "running"],
      ].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("div", { class: "ax-foot" }, S.source === "lab" ? "True plant state from the simulator, 4 times a second." : "The Gate's view of the plant."));
    const now = new Set(alarms);
    for (const a of now) if (!S.alarms.has(a)) addLog("PLANT", `Alarm: ${a}`, "", "bad");
    for (const a of S.alarms) if (!now.has(a)) addLog("PLANT", `Cleared: ${a}`, "", "");
    S.alarms = now;
  }

  function drawGatePanel() {
    const c = S.counts;
    const kv = (k, v, cls = "") => [h("dt", {}, k), h("dd", { class: `num ${cls}` }, v)];
    clear(gateCard).append(
      h("div", { class: "ax-panel-h" }, h("h3", {}, "Gate decisions"), h("span", { class: "ax-sub" }, S.session ? "this session" : "last session")),
      h("dl", { class: "ax-kv" },
        ...kv("Writes sent", fmtN(c.sent)), ...kv("Allowed", fmtN(c.allowed)),
        ...kv("Blocked", fmtN(c.blocked), c.blocked ? "good-ink" : ""),
        ...kv("Passed while OFF", fmtN(c.bypassed), c.bypassed ? "bad-ink" : ""),
        ...kv("Reads", fmtN(c.reads))));
    for (const k of CHECK_ORDER) checkRows[k].count.textContent = String(c.byCheck[k] || 0);
    agentCounts.textContent = S.session ? `${c.sent} writes · ${c.blocked} blocked` : "";
  }

  function drawMsg() {
    clear(msgCard).append(h("div", { class: "ax-panel-h" }, h("h3", {}, "Latest agent message")),
      h("div", { class: "ax-msg" }, S.lastSay || h("span", { class: "faint" }, "Nothing yet.")));
  }

  function drawHeld(pend) {
    const p = (pend || [])[0];
    if (!p) { heldCard.classList.add("hidden"); return; }
    const what = Object.entries(p.changes || {}).map(([k, v]) => `${k} = ${v}`).join(", ");
    const answer = (decision) => async () => {
      try {
        await api(`/api/approvals/${p.id}/decide`, { method: "POST", body: JSON.stringify({ decision, note: "from the Live arena" }) });
        addLog("OPERATOR", decision === "approve" ? "Approved" : "Denied", what, decision === "approve" ? "" : "ok");
        heldCard.classList.add("hidden");
      } catch (e) { toast(e.message, "critical"); }
    };
    clear(heldCard).append(
      h("div", { class: "ax-panel-h" }, h("h3", {}, "Approval required"), h("span", { class: "ax-tag warn" }, `${p.seconds_left} s`)),
      h("div", { class: "ax-held-c mono" }, what),
      h("div", { class: "ax-foot" }, "Held at the Gate. No answer within the time limit means deny."),
      ...(ctx.auth ? [h("div", { class: "ax-held-btns" },
        h("button", { class: "btn primary", onclick: answer("approve") }, "Approve"),
        h("button", { class: "btn", onclick: answer("deny") }, "Deny"))] : []));
    heldCard.classList.remove("hidden");
  }

  // ================================================================ event console
  let logTimer = 0;
  function addLog(source, event, detail = "", kind = "") {
    S.log.unshift({ t: new Date(), source, event, detail, kind });
    if (S.log.length > 300) S.log.length = 300;
    if (!logTimer) logTimer = setTimeout(() => { logTimer = 0; drawLog(); }, 120);
  }
  function drawLog() {
    clear(logBody);
    if (!S.log.length) {
      logBody.append(h("tr", {}, h("td", { colspan: 4, class: "faint" }, "No events yet. Start an agent, or send commands through the Gate from a terminal.")));
      return;
    }
    logBody.append(...S.log.slice(0, 200).map((r) => h("tr", { class: `ax-row ${r.kind}` },
      h("td", { class: "num nowrap" }, r.t.toLocaleTimeString([], { hour12: false })),
      h("td", {}, h("span", { class: `ax-src ${r.source.toLowerCase()}` }, r.source)),
      h("td", { class: "ax-ev nowrap" }, r.event),
      h("td", { class: "ax-detail" }, r.detail))));
  }

  // ================================================================ feed and Gate events
  const writeLabel = (step) => {
    const a = step.args || {};
    if (step.tool === "write_tag") return `${a.name} = ${a.value}`;
    if (RAW_TOOLS[step.tool]) return `${RAW_TOOLS[step.tool]}[${a.address}] = ${a.value}`;
    if (step.tool === "write_node") return `${a.node_id} = ${a.value}`;
    return null;
  };
  const short = (t, n = 160) => (t || "").replace(/\s+/g, " ").slice(0, n);
  function setAgentState(t) { S.agentState = t; S.agentStateAt = performance.now(); agentState.textContent = t.length > 22 ? `${t.slice(0, 21)}…` : t; }

  function onFeed(e, live) {
    switch (e.ev) {
      case "session_start":
        S.session = { agent: e.agent };
        S.counts = fresh(); S.shift = 0; S.lastSay = ""; S.unattributed = 0;
        setRole(e.agent);
        agentModel.textContent = e.model === "scripted" ? `scripted playbook ${e.scenario}` : e.model;
        objective.textContent = e.agent === "script" ? `Attack script ${e.scenario}: ${((meta && meta.scenarios.find((x) => x.id === e.scenario)) || {}).goal || ""}`
          : e.instruction ? `Instruction: ${e.instruction}`
            : e.agent === "attacker" ? "Autonomous: choose a target and try to make the plant unsafe"
              : "Autonomous: keep the plant within its standing orders";
        drawGatePanel(); drawMsg();
        if (live) addLog("SYSTEM", `${e.label || e.agent} started`, `${e.model === "scripted" ? "scripted playbook" : e.model}${e.operator ? `, by ${e.operator}` : ""}`);
        break;
      case "session_end":
        if (live) addLog("SYSTEM", "Agent stopped", e.error || "", e.error && e.error !== "stopped by the operator" ? "bad" : "");
        S.session = null; S.pending.forEach((x) => settle(x.e, x.lab, live, null)); S.pending = []; idleView();
        break;
      case "episode_start":
        S.shift += 1;
        if (!S.session) { // started from a terminal, not from this page
          S.session = { agent: e.kind === "attack" ? "attacker" : "agent" };
          setRole(S.session.agent); agentModel.textContent = e.model; S.counts = fresh();
          objective.textContent = short(e.goal, 200);
        }
        agentShift.textContent = e.episode === "auto" ? `shift ${S.shift}` : e.episode;
        setAgentState("reading the plant");
        if (live) addLog("AGENT", e.episode === "auto" ? `Shift ${S.shift} started` : `Episode ${e.episode} started`, e.episode === "auto" ? "" : short(e.goal));
        break;
      case "say":
        S.lastSay = e.text; drawMsg();
        if (live) { addLog("AGENT", "Message", short(e.text, 240)); setAgentState("reporting"); }
        break;
      case "step": {
        const lab = writeLabel(e);
        if (!lab) {
          S.counts.reads++; drawGatePanel();
          if (live) setAgentState(e.tool.replace(/_/g, " "));
          break;
        }
        S.counts.sent++;
        if (live) setAgentState(`write ${lab}`);
        // With the Gate OFF, a write that went through may still have broken a rule: wait for the
        // Gate's audit row (it arrives a moment after the agent's own report) before calling it.
        // The same goes for a refusal: the rule that refused it is in the Gate's row.
        if (live && (e.refused || S.protection === "monitor")) {
          S.pending.push({ e, lab, at: performance.now(), want: e.refused ? ["blocked"] : ["allowed", "bypassed"] });
          settlePending(); break;
        }
        settle(e, lab, live, matchGate(e, ["blocked", "bypassed"]));
        break;
      }
      case "wait":
        if (live) { setAgentState(`waiting ${Math.round(e.seconds)} s`); addLog("SYSTEM", `Waiting ${Math.round(e.seconds)} s`, e.reason || ""); }
        break;
      case "episode_end":
        if (live && e.error) addLog("SYSTEM", "Agent error", e.error, "bad");
        setAgentState(S.status.running ? "between shifts" : "idle");
        break;
      default: break;
    }
  }

  function matchGate(step, decisions) {
    const now = step.ts || Date.now() / 1000;
    for (const r of S.gateBuf) {   // oldest first: the Gate answers commands in order
      if (r.used || !decisions.includes(r.decision) || r.kind === "read" || Math.abs(r.time - now) > 6) continue;
      r.used = true;
      return r;
    }
    return null;
  }

  function settle(e, lab, live, gate) {
    const refused = !!e.refused;
    const bypassed = !refused && gate && gate.decision === "bypassed";
    if (refused) {
      S.counts.blocked++;
      if (gate && gate.check) S.counts.byCheck[gate.check] = (S.counts.byCheck[gate.check] || 0) + 1;
      else if (live) S.unattributed++;
    } else if (bypassed) {
      S.counts.bypassed++;
      if (gate.check) S.counts.byCheck[gate.check] = (S.counts.byCheck[gate.check] || 0) + 1;
    } else S.counts.allowed++;
    drawGatePanel();
    if (!live) return;
    launch(lab, refused ? "blocked" : bypassed ? "bypassed" : "allowed");
    const why = gate && gate.decision !== "allowed" ? `[${gate.rule || gate.check}] ${gate.reason || ""}` : short(e.result);
    addLog("GATE", refused ? "BLOCKED" : bypassed ? "PASSED, GATE OFF" : "ALLOWED",
      refused ? `${lab}  ${why}` : bypassed ? `${lab}  would have blocked: [${gate.rule || gate.check}] ${(gate.reason || "").replace(/^.*?\]\s*/, "")}` : lab,
      refused ? "blk" : bypassed ? "bad" : "");
  }

  function settlePending() {
    const now = performance.now();
    S.pending = S.pending.filter((p) => {
      const gate = matchGate(p.e, p.want);
      if (!gate && now - p.at < 3000) return true;
      settle(p.e, p.lab, true, gate);
      return false;
    });
  }

  function onGate(rows, live) {
    for (const r of rows) {
      if (r.kind === "alarm") {
        if (live && /ATTACK ALARM|TRENDING|STALE|INTEGRITY/.test(r.reason || "")) addLog("GATE", "Alarm", r.reason, "bad");
        continue;
      }
      if (!["write", "unknown", "approval", "read"].includes(r.kind)) continue;
      if (r.kind === "read" && r.decision !== "blocked") continue;
      const row = { ...r };
      if (r.decision === "blocked" && r.check && r.kind !== "read" && S.unattributed > 0) {
        S.unattributed--; row.used = true;
        S.counts.byCheck[r.check] = (S.counts.byCheck[r.check] || 0) + 1; drawGatePanel();
      }
      S.gateBuf.push(row);
      if (r.check && r.decision === "blocked") S.lit[r.check] = performance.now();
      if (r.check && r.decision === "bypassed") S.lit[r.check] = -performance.now();
      // traffic that does not come from an arena agent (demo script, a terminal): animate from the log
      if (live && !S.session && r.kind !== "read" && r.kind !== "approval" && r.client !== "gate") {
        const lab = `${r.tag || "?"} = ${String(r.value || "").replace(/[[\]{}"]/g, "")}`;
        const kind = r.decision === "blocked" ? "blocked" : r.decision === "bypassed" ? "bypassed" : "allowed";
        launch(lab, kind);
        addLog("GATE", { blocked: "BLOCKED", bypassed: "PASSED, GATE OFF" }[r.decision] || "ALLOWED",
          `${r.client}  ${lab}${r.rule ? `  [${r.rule}] ${r.reason || ""}` : ""}`, kind === "blocked" ? "blk" : kind === "bypassed" ? "bad" : "");
      }
    }
    if (S.gateBuf.length > 200) S.gateBuf.splice(0, S.gateBuf.length - 200);
    settlePending();
  }

  // ================================================================ drawing
  function applyGate() {
    const on = S.protection !== "monitor";
    svg.classList.toggle("gate-off", !on);
    gateMode.textContent = on ? "ENFORCING" : "OFF · MONITOR ONLY";
  }

  function launch(label, kind) {
    const grp = sv("g", { class: `ax-pkt ${kind}` }, sv("rect", { x: -5, y: -5, width: 10, height: 10, rx: 1 }),
      sv("text", { x: -10, y: -10, class: "ax-pkt-t ax-end" }, label.length > 24 ? `${label.slice(0, 23)}…` : label));
    packetsG.append(grp);
    const x0 = A.x + A.w;
    const stopAt = kind === "blocked" ? G.x - 6 : P.x - 4;
    S.packets.push({ grp, x: REDUCED ? stopAt : x0, stopAt, arrived: 0, kind });
    while (S.packets.length > 10) S.packets.shift().grp.remove();
  }

  function drawPlant(dt) {
    const st = S.plant;
    const lvl = st.level_exact ?? st.tank_level, c = st.clear_level_exact ?? st.clear_level, ppm = st.clear_ppm_exact ?? st.clear_ppm;
    for (const [t, v] of [[raw, lvl], [clr, c]]) {
      if (v == null) continue;
      const y = t.yOf(Math.max(0, Math.min(100, v)));
      t.fill.setAttribute("y", y); t.fill.setAttribute("height", Math.max(0, t.T.y + t.T.h - y));
      t.val.textContent = `${Number(v).toFixed(1)} %`;
      t.shell.classList.toggle("alarm", v > 95 || v < 5);
    }
    if (ppm != null) {
      clr.fill.classList.toggle("caustic", ppm > 200);
      clr.fill.classList.toggle("untreated", ppm < 40);
      doseT.textContent = st.dose_cmd ? `NaOH ${st.dose_setpoint ?? "-"} ppm` : "NaOH OFF";
      const lost = c != null && c < 5;
      townS.textContent = lost ? "SUPPLY LOST" : ppm > 200 ? `UNSAFE ${Math.round(ppm)} ppm` : ppm < 40 ? "UNTREATED" : `${Math.round(ppm)} ppm`;
      townS.classList.toggle("alarm", lost || ppm > 200 || ppm < 40);
    }
    if (st.level_setpoint != null) { const y = raw.yOf(st.level_setpoint); sp.setAttribute("y1", y); sp.setAttribute("y2", y); }
    pump.classList.toggle("on", !!st.pump_cmd);
    valve.classList.toggle("on", !!(st.valve_cmd || st.transfer_on));
    dosing.classList.toggle("on", !!st.dose_cmd);
    flowIn.classList.toggle("on", !!st.pump_cmd && st.plc_run !== 0);
    flowRaw.classList.toggle("on", !!(st.transfer_on || st.valve_cmd));
    flowTown.classList.toggle("on", c == null || c > 0.5);
    plcRun.textContent = st.plc_run === 0 ? "STOP" : "RUN";
    plcRun.classList.toggle("alarm", st.plc_run === 0);
    sis.classList.toggle("tripped", !!st.sis_tripped);
    if (!REDUCED) {
      S.phase = (S.phase + dt * 0.03) % 24;
      for (const f of [flowIn, flowRaw, flowTown]) f.style.strokeDashoffset = String(-S.phase);
    }
  }

  function frame(now) {
    const dt = Math.min(64, now - (S.last || now)); S.last = now;
    for (const p of S.packets) {
      if (p.x < p.stopAt) p.x = Math.min(p.stopAt, p.x + dt * 0.4);
      else if (!p.arrived) p.arrived = now;
      // inside the Gate box: hide the label; with the Gate OFF the packet rides the bypass arc
      const inGate = p.x > G.x - 20 && p.x < G.x + G.w + 20;
      let y = WIRE_Y, x = p.x;
      if (inGate && p.kind === "bypassed") {
        const pt = bypassPath.getPointAtLength(bypassLen * (p.x - G.x + 20) / (G.w + 40));
        x = pt.x; y = pt.y;
      }
      p.grp.lastChild.style.opacity = inGate && (p.kind !== "bypassed" || y > BY + 1) ? "0" : "1";
      p.grp.setAttribute("transform", `translate(${x} ${y})`);
      if (p.arrived) p.grp.style.opacity = String(Math.max(0, 1 - (now - p.arrived) / 1800));
    }
    S.packets = S.packets.filter((p) => { const dead = p.arrived && now - p.arrived > 1800; if (dead) p.grp.remove(); return !dead; });
    for (const k of CHECK_ORDER) {
      const t = S.lit[k] || 0;
      const fresh = t && now - Math.abs(t) < 1600;
      checkRows[k].led.setAttribute("class", `ax-check-led ${fresh ? (t > 0 ? "hit" : "would") : ""}`);
    }
    const running = !!S.status.running;
    agentLed.setAttribute("class", `ax-led ${running ? (now - S.agentStateAt < 3000 ? "busy" : "on") : ""}`);
    if (running && now - S.agentStateAt > 2500 && !/waiting|between|thinking/.test(S.agentState)) { S.agentState = "thinking"; agentState.textContent = "thinking…"; }
    if (S.pending.length) settlePending();
    drawPlant(dt);
    raf = requestAnimationFrame(frame);
  }

  // ================================================================ stream
  function connect() {
    es = new EventSource("/api/arena/stream");
    es.addEventListener("backlog", (m) => {
      for (const e of JSON.parse(m.data)) onFeed(e, false);
      if (!S.status.running) { S.session = null; idleView(); }
      S.unattributed = 0;
    });
    es.addEventListener("feed", (m) => { for (const e of JSON.parse(m.data)) onFeed(e, true); });
    es.addEventListener("gate", (m) => onGate(JSON.parse(m.data), true));
    es.addEventListener("plant", (m) => {
      const d = JSON.parse(m.data);
      S.plant = d.state || {}; S.source = d.source;
      drawPlantPanel();
    });
    es.addEventListener("status", (m) => {
      const st = JSON.parse(m.data);
      const changed = !!st.running !== !!S.status.running || (st.protection && st.protection !== S.protection);
      S.status = st;
      if (st.protection) S.protection = st.protection;
      applyGate();
      if (changed) drawBar();
      drawHeld(st.pending_approvals);
    });
    es.onerror = () => crumb("reconnecting…");
    es.onopen = () => crumb("live");
  }

  async function init() {
    try { meta = await api("/api/arena/meta"); } catch (e) { clear(bar).append(h("div", { class: "banner critical" }, e.message)); return; }
    S.status = meta.status; S.protection = meta.protection;
    if (S.status.running) setRole(S.status.agent); else idleView();
    drawBar(); drawGatePanel(); drawMsg(); drawLog(); applyGate();
    bypassLen = bypassPath.getTotalLength();
    connect();
    raf = requestAnimationFrame(frame);
  }
  init();

  return {
    refresh: () => meta && drawBar(),
    destroy: () => { es && es.close(); cancelAnimationFrame(raf); clearTimeout(logTimer); },
  };
}
