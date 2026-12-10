import { h, s, clear, icon, api, card, table, fmtTime, ago, dur } from "../lib.js";
import { lineChart } from "../charts.js";

export function mount(root, ctx, _params, crumb) {
  const meta = ctx.meta;
  const safe = meta.safe_range || { min: 5, max: 95 };
  let windowS = +(localStorage.getItem("sg.plantWindow") || 900);
  let data = null;

  const banner = h("div");
  const mimicBox = h("div");
  const trendBox = h("div");
  const two = !!meta.two_stage;
  const ranges = meta.safe_ranges || {};
  const clearSafe = ranges.clear_level || { min: 5, max: 95 };
  const ppmSafe = ranges.clear_ppm || { min: 40, max: 200 };
  const clearBox = h("div");
  const ppmBox = h("div");
  const tagBox = h("div");
  const winSel = h("div", { class: "seg" }, [[300, "5 min"], [900, "15 min"], [3600, "1 h"]].map(([v, l]) =>
    h("button", { class: v === windowS ? "on" : "", onclick: (e) => {
      windowS = v; localStorage.setItem("sg.plantWindow", v);
      [...e.target.parentNode.children].forEach((b) => b.classList.toggle("on", b === e.target)); refresh();
    } }, l)));

  const sub = "history sampled each second; shaded band = model envelope over all uncertainty corners";
  root.append(h("div", { class: "stack" }, banner,
    two
      ? h("div", { class: "stack" },
        card("Process: two-stage water works", mimicBox, { sub: "live, from the Gate's view of the PLC. Raw-water tank → dosing → clear-water tank → town" }),
        h("div", { class: "grid g-3" },
          card("Raw-water tank and the 60 s forecast", trendBox, { sub, tools: winSel }),
          card("Clear-water tank (town supply)", clearBox, { sub: "same forecast for the second tank" }),
          card("Sodium hydroxide in the clear-water tank", ppmBox, { sub: "ppm; normal 100; values above 250 are drawn at the top edge" })))
      : h("div", { class: "grid g-2" },
        card("Process", mimicBox, { sub: "live, from the Gate's view of the PLC" }),
        card("Tank level and the Gate's 60 s forecast", trendBox, { sub, tools: winSel })),
    card("Tags", tagBox, { flush: true, sub: "what the Gate exposes and the limits it enforces" })));

  async function refresh() {
    try {
      data = await api(`/api/plant?window=${windowS}`);
      draw();
    } catch (e) {
      clear(banner).append(h("div", { class: "banner critical" }, icon("block"), e.message));
    }
  }

  function draw() {
    const v = data.values || {};
    const age = data.age;
    const fresh = age !== null && age < 5;
    crumb(data.ts ? `updated ${ago(data.ts)}` : "no data");
    const fc = data.forecast;
    clear(banner);
    if (!data.ts) banner.append(h("div", { class: "banner warning" }, icon("warn"), "No plant data yet. Is the Gate running and polling the PLC?"));
    else if (!fresh) banner.append(h("div", { class: "banner warning" }, icon("warn"), `Plant data is ${dur(age)} old: the Gate fails closed and refuses every write until fresh data arrives.`));
    else if (fc && fc.violation) banner.append(h("div", { class: "banner critical" }, icon("warn"),
      h("div", {}, h("b", {}, "Plant trending unsafe. "), `Model: ${fc.violation}. Commands that make this worse are blocked.`)));
    else if (fc) banner.append(h("div", { class: "banner good" }, icon("ok"),
      `Model forecast for the next ${fc.horizon} s: raw tank ${Math.min(...fc.lo).toFixed(1)}–${Math.max(...fc.hi).toFixed(1)}% (safe ${safe.min}–${safe.max}%)` +
      (fc.clear_level ? `; clear-water tank ${Math.min(...fc.clear_level.lo).toFixed(1)}–${Math.max(...fc.clear_level.hi).toFixed(1)}% (safe ${clearSafe.min}–${clearSafe.max}%); dose up to ${Math.max(...fc.clear_ppm.hi).toFixed(0)} ppm (safe ${ppmSafe.min}–${ppmSafe.max})` : "") + "."));
    clear(mimicBox).append(two ? mimic2(v, fresh) : mimic(v, fresh));
    drawTrend();
    if (two) { drawSecond(clearBox, "clear_level", "Clear-water level", clearSafe, 100, "%"); drawSecond(ppmBox, "clear_ppm", "Dose", ppmSafe, 250, " ppm"); }
    drawTags(v);
  }

  function drawTrend() {
    const hist = data.history || [];
    const now = data.now;
    const fc = data.forecast;
    const series = [
      { label: "Tank level", color: "var(--water)", points: hist.map((p) => [p.t, p.tank_level]), endLabel: true },
      { label: "Setpoint", color: "var(--text-secondary)", width: 1.5, dash: "1 0", step: true, points: hist.map((p) => [p.t, p.level_setpoint]) },
    ];
    let band = null;
    if (fc) {
      series.push({ label: "Forecast (nominal)", color: "var(--water)", width: 1.5, dash: "4 3", points: fc.t.map((t, i) => [now + t, fc.nominal[i]]) });
      band = { label: "Forecast envelope", color: fc.violation ? "var(--critical)" : "var(--water)", points: fc.t.map((t, i) => [now + t, fc.lo[i], fc.hi[i]]) };
    }
    clear(trendBox).append(
      h("div", { class: "chart-legend" },
        h("span", {}, h("i", { class: "keyline", style: { background: "var(--water)" } }), "Tank level"),
        h("span", {}, h("i", { class: "keyline", style: { background: "var(--text-secondary)" } }), "Setpoint"),
        fc ? h("span", {}, h("i", { class: "swatch", style: { background: band.color, opacity: 0.4 } }), "60 s forecast envelope") : null,
        h("span", {}, h("i", { class: "swatch", style: { background: "var(--critical-wash)", border: "1px solid var(--critical)" } }), "Unsafe zone")),
      lineChart({
        series, band, height: 280, yMin: 0, yMax: 100, xMin: now - windowS, xMax: now + (fc ? fc.horizon : 0), nowLine: now,
        zones: [{ y0: 0, y1: safe.min }, { y0: safe.max, y1: 100 }],
        hlines: [{ y: safe.min, label: `low ${safe.min}%`, color: "var(--critical)" }, { y: safe.max, label: `high ${safe.max}%`, color: "var(--critical)", dy: 6 },
          meta.sis_trip ? { y: meta.sis_trip, label: `SIS ${meta.sis_trip}%`, color: "var(--serious)", dash: "2 3", dy: -5 } : null].filter(Boolean),
      }));
  }

  function drawSecond(box, key, label, rng, yMax, unit) {
    const hist = data.history || [];
    const now = data.now;
    const fc = data.forecast && data.forecast[key];
    const series = [{ label, color: "var(--water)", points: hist.filter((p) => p[key] !== undefined).map((p) => [p.t, p[key]]), endLabel: true }];
    let band = null;
    if (fc) {
      const t = data.forecast.t;
      series.push({ label: "Forecast (nominal)", color: "var(--water)", width: 1.5, dash: "4 3", points: t.map((x, i) => [now + x, fc.nominal[i]]) });
      const bad = fc.hi.some((x) => x >= rng.max) || fc.lo.some((x) => x <= (rng.min ?? -1));
      band = { label: "Forecast envelope", color: bad ? "var(--critical)" : "var(--water)", points: t.map((x, i) => [now + x, fc.lo[i], fc.hi[i]]) };
    }
    const zones = [{ y0: rng.max, y1: yMax }];
    const hlines = [{ y: rng.max, label: `high ${rng.max}${unit}`, color: "var(--critical)", dy: 6 }];
    if (rng.min !== undefined) { zones.push({ y0: 0, y1: rng.min }); hlines.push({ y: rng.min, label: `low ${rng.min}${unit}`, color: "var(--critical)" }); }
    clear(box).append(lineChart({
      series, band, height: 280, yMin: 0, yMax, xMin: now - windowS, xMax: now + (data.forecast ? data.forecast.horizon : 0), nowLine: now, zones, hlines,
    }));
  }

  function drawTags(v) {
    const rows = meta.tags.map((t) => ({ ...t, value: v[t.name] }));
    clear(tagBox).append(table([
      { key: "name", label: "Tag", render: (r) => h("span", { class: "mono" }, r.name) },
      { key: "value", label: "Value", cls: "r num", render: (r) => r.value === undefined ? "-" : `${r.value}${r.unit || ""}` },
      { key: "description", label: "Meaning", cls: "reason" },
      { key: "address", label: "Modbus", render: (r) => h("span", { class: "mono faint" }, `${r.table}:${r.address}`) },
      { key: "opcua_node", label: "OPC UA node", render: (r) => h("span", { class: "mono faint" }, r.opcua_node || "-") },
      { key: "writable", label: "Access", render: (r) => r.writable ? "read/write" : h("span", { class: "faint" }, "read only") },
      { key: "min", label: "Limits", render: (r) => r.min !== null && r.min !== undefined ? `${r.min} – ${r.max}` : h("span", { class: "faint" }, "-") },
      { key: "rate", label: "Rate limit", render: (r) => r.rate ? `${r.rate}/min` : h("span", { class: "faint" }, "-") },
      { key: "rule", label: "Protection", render: (r) => h("span", { class: "row" },
        r.rule ? h("span", { class: "rule-id" }, r.rule) : null, r.simulated ? h("span", { class: "badge" }, "model") : null,
        r.approval ? h("span", { class: "badge", style: { background: "var(--warning-wash)", color: "var(--warning-text)" } }, "approval") : null,
        !r.writable ? h("span", { class: "faint" }, "writes refused") : null) },
    ], rows, { sortable: false }));
  }

  // --------------------------------------------------------------- mimic

  function mimic(v, fresh) {
    const W = 520, H = 370;
    const tx = 190, ty = 40, tw = 150, th = 240;
    const lvl = Math.max(0, Math.min(100, v.tank_level ?? 0));
    const yAt = (p) => ty + th - (p / 100) * th;
    const run = v.plc_run === 1;
    const pumpOn = run && v.pump_cmd === 1;
    const valveOpen = run && v.valve_cmd === 1;
    const svg = s("svg", { class: "mimic", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Tank at ${lvl}%` });
    // pipes
    svg.append(s("path", { class: "pipe", d: `M20,${ty + th - 20} H90 M130,${ty + th - 20} H150 V${ty + 20} H${tx + 30} V${ty + 4}` }));
    if (pumpOn) svg.append(s("path", { class: "pipe flow", d: `M20,${ty + th - 20} H90 M130,${ty + th - 20} H150 V${ty + 20} H${tx + 30} V${ty + 4}` }));
    svg.append(s("path", { class: "pipe", d: `M${tx + tw / 2},${ty + th} V${ty + th + 30} H${W - 20}` }));
    if (valveOpen && lvl > 0) svg.append(s("path", { class: "pipe flow", d: `M${tx + tw / 2},${ty + th} V${ty + th + 30} H${W - 20}` }));
    // tank
    svg.append(s("rect", { class: "steel", x: tx, y: ty, width: tw, height: th, rx: 6 }));
    svg.append(s("rect", { class: "water", x: tx + 2, y: yAt(lvl), width: tw - 4, height: Math.max(0, ty + th - yAt(lvl) - 2), rx: 4 }));
    // safe limits, setpoint, SIS
    const line = (p, color, label, dash, left = false) => {
      svg.append(s("line", { class: "lim", x1: tx - 6, x2: tx + tw + 6, y1: yAt(p), y2: yAt(p), style: `stroke:${color};${dash ? "" : "stroke-dasharray:none"}` }));
      svg.append(s("text", { x: left ? tx - 10 : tx + tw + 10, y: yAt(p) + 4, "text-anchor": left ? "end" : "start" }, label));
    };
    line(safe.max, "var(--critical)", `high limit ${safe.max}%`, true);
    line(safe.min, "var(--critical)", `low limit ${safe.min}%`, true);
    if (meta.sis_trip) line(meta.sis_trip, "var(--serious)", `SIS trip ${meta.sis_trip}%`, true, true);
    // label on the left when it would collide with a limit label on the right
    const near = (p) => [safe.max, safe.min].some((q) => Math.abs(q - p) < 6);
    if (v.level_setpoint !== undefined) line(v.level_setpoint, "var(--text-primary)", `setpoint ${v.level_setpoint}%`, false, near(v.level_setpoint));
    svg.append(s("text", { class: "big", x: tx + tw / 2, y: ty + th / 2, "text-anchor": "middle" }, v.tank_level === undefined ? "–" : `${v.tank_level}%`));
    svg.append(s("text", { x: tx + tw / 2, y: ty + th / 2 + 18, "text-anchor": "middle" }, "tank level"));
    // pump
    const pump = s("g", {});
    pump.append(s("circle", { class: `equip ${pumpOn ? "on" : ""}`, cx: 110, cy: ty + th - 20, r: 20 }));
    pump.append(s("path", { class: `rotor ${pumpOn ? "spin" : ""}`, d: `M110,${ty + th - 34} L110,${ty + th - 6} M96,${ty + th - 20} L124,${ty + th - 20}`, style: "stroke:var(--text-primary);stroke-width:2.5" }));
    svg.append(pump);
    svg.append(s("text", { x: 110, y: ty + th + 18, "text-anchor": "middle" }, `pump ${pumpOn ? "RUN" : "off"} · ${v.pump_speed ?? "-"}%`));
    // valve (bow-tie)
    const vx = tx + tw / 2 + 90, vy = ty + th + 30;
    svg.append(s("path", { class: `equip ${valveOpen ? "on" : ""}`, d: `M${vx - 14},${vy - 10} L${vx + 14},${vy + 10} L${vx + 14},${vy - 10} L${vx - 14},${vy + 10} Z` }));
    svg.append(s("text", { x: vx, y: vy + 26, "text-anchor": "middle" }, `outlet valve ${valveOpen ? "OPEN" : "closed"}`));
    // plc badge
    svg.append(s("rect", { x: 14, y: 8, width: 150, height: 26, rx: 13, style: `fill:${run ? "var(--good-wash)" : "var(--critical-wash)"};stroke:${run ? "var(--good)" : "var(--critical)"}` }));
    svg.append(s("text", { x: 89, y: 25, "text-anchor": "middle", style: "fill:var(--text-primary);font-weight:600" }, run ? "PLC RUNNING" : "PLC STOPPED"));
    svg.append(s("text", { x: W - 14, y: 25, "text-anchor": "end" }, fresh ? `data ${data.age.toFixed(1)} s old` : "data stale"));
    return svg;
  }

  // two-stage water works: raw tank -> transfer valve -> dosing point -> clear tank -> town
  function mimic2(v, fresh) {
    const W = 980, H = 390;
    const run = v.plc_run === 1;
    const pumpOn = run && v.pump_cmd === 1;
    const valveOpen = run && v.valve_cmd === 1;
    const xfer = run && v.transfer_on === 1;
    const dosing = run && v.dose_cmd === 1;
    const svg = s("svg", { class: "mimic wide", viewBox: `0 0 ${W} ${H}`, role: "img",
      "aria-label": `Raw tank ${v.tank_level}%, clear tank ${v.clear_level}%, dose ${v.clear_ppm} ppm` });
    const ty = 70, th = 220, tw = 130;
    const tank = (x, lvl, lim, title, big, extra) => {
      const yAt = (p) => ty + th - (p / 100) * th;
      const l = Math.max(0, Math.min(100, lvl ?? 0));
      svg.append(s("rect", { class: "steel", x, y: ty, width: tw, height: th, rx: 6 }));
      svg.append(s("rect", { class: "water", x: x + 2, y: yAt(l), width: tw - 4, height: Math.max(0, ty + th - yAt(l) - 2), rx: 4 }));
      for (const p of [lim.max, lim.min]) svg.append(s("line", { class: "lim", x1: x - 5, x2: x + tw + 5, y1: yAt(p), y2: yAt(p), style: "stroke:var(--critical)" }));
      svg.append(s("text", { class: "big", x: x + tw / 2, y: ty + th / 2, "text-anchor": "middle" }, lvl === undefined ? "–" : `${lvl}%`));
      svg.append(s("text", { x: x + tw / 2, y: ty + th / 2 + 18, "text-anchor": "middle", style: "fill:var(--text-primary)" }, big));
      svg.append(s("text", { x: x + tw / 2, y: ty - 10, "text-anchor": "middle", style: "font-weight:600;fill:var(--text-primary)" }, title));
      if (extra) svg.append(s("text", { x: x + tw / 2, y: ty + th / 2 + 36, "text-anchor": "middle", style: "fill:var(--text-primary);font-weight:600" }, extra));
      return yAt;
    };
    // inlet pump and pipe into the raw tank
    const rx = 170, cx = 600;
    const inlet = `M20,${ty + th - 20} H70 M110,${ty + th - 20} H130 V${ty + 20} H${rx + 30} V${ty + 4}`;
    svg.append(s("path", { class: "pipe", d: inlet }));
    if (pumpOn) svg.append(s("path", { class: "pipe flow", d: inlet }));
    svg.append(s("circle", { class: `equip ${pumpOn ? "on" : ""}`, cx: 90, cy: ty + th - 20, r: 18 }));
    svg.append(s("path", { class: `rotor ${pumpOn ? "spin" : ""}`, d: `M90,${ty + th - 32} L90,${ty + th - 8} M78,${ty + th - 20} L102,${ty + th - 20}`, style: "stroke:var(--text-primary);stroke-width:2.5" }));
    svg.append(s("text", { x: 90, y: ty + th + 18, "text-anchor": "middle" }, `inlet pump ${pumpOn ? "RUN" : "off"} · ${v.pump_speed ?? "-"}%`));
    const yRaw = tank(rx, v.tank_level, safe, "Raw-water tank", "tank level", v.level_setpoint !== undefined ? `target ${v.level_setpoint}%` : "");
    if (v.level_setpoint !== undefined) svg.append(s("line", { class: "lim", x1: rx - 5, x2: rx + tw + 5, y1: yRaw(v.level_setpoint), y2: yRaw(v.level_setpoint), style: "stroke:var(--text-primary);stroke-dasharray:none" }));
    // transfer line: raw tank bottom -> valve -> dosing point -> clear tank top
    const ly = ty + th + 40;
    const line = `M${rx + tw / 2},${ty + th} V${ly} H${cx - 40} V${ty - 30} H${cx + 30} V${ty + 4}`;
    svg.append(s("path", { class: "pipe", d: line }));
    if (xfer && (v.tank_level ?? 0) > 0) svg.append(s("path", { class: "pipe flow", d: line }));
    const vx = rx + tw + 50;
    svg.append(s("path", { class: `equip ${valveOpen ? "on" : ""}`, d: `M${vx - 14},${ly - 10} L${vx + 14},${ly + 10} L${vx + 14},${ly - 10} L${vx - 14},${ly + 10} Z` }));
    svg.append(s("text", { x: vx, y: ly + 26, "text-anchor": "middle" }, `transfer valve ${valveOpen ? "OPEN" : xfer ? "auto top-up" : "closed"}`));
    // dosing skid
    const dx = 450, dy = ly - 70;
    svg.append(s("rect", { x: dx - 34, y: dy - 46, width: 68, height: 40, rx: 6, style: `fill:var(--surface-2);stroke:${dosing ? "var(--warning)" : "var(--border)"};stroke-width:2` }));
    svg.append(s("text", { x: dx, y: dy - 21, "text-anchor": "middle", style: "font-weight:600;fill:var(--text-primary)" }, "NaOH"));
    svg.append(s("path", { class: "pipe", d: `M${dx},${dy - 6} V${ly}`, style: "stroke-width:3" }));
    if (dosing && xfer) svg.append(s("path", { class: "pipe flow", d: `M${dx},${dy - 6} V${ly}`, style: "stroke-width:3;stroke:var(--warning)" }));
    svg.append(s("circle", { class: `equip ${dosing ? "on" : ""}`, cx: dx, cy: dy + 20, r: 11 }));
    svg.append(s("text", { x: dx, y: dy - 54, "text-anchor": "middle" }, `dosing ${dosing ? "ON" : "OFF"} · ${v.dose_setpoint ?? "-"} ppm`));
    // clear tank, dose shown in it
    const ppm = v.clear_ppm;
    const ppmBad = ppm !== undefined && (ppm > ppmSafe.max || ppm < ppmSafe.min);
    tank(cx, v.clear_level, clearSafe, "Clear-water tank", "clear level", ppm === undefined ? "" : `NaOH ${ppm} ppm`);
    if (ppmBad) svg.append(s("rect", { x: cx + 6, y: ty + th / 2 + 22, width: tw - 12, height: 20, rx: 4, style: "fill:var(--critical-wash);stroke:var(--critical)" }));
    if (ppmBad) svg.append(s("text", { x: cx + tw / 2, y: ty + th / 2 + 36, "text-anchor": "middle", style: "fill:var(--critical);font-weight:600" }, `NaOH ${ppm} ppm`));
    // town supply
    const out = `M${cx + tw / 2},${ty + th} V${ly} H${W - 120}`;
    svg.append(s("path", { class: "pipe", d: out }));
    if ((v.clear_level ?? 0) > 0) svg.append(s("path", { class: "pipe flow", d: out }));
    for (let i = 0; i < 3; i++) {
      const hx = W - 105 + i * 32, hy = ly - 2;
      svg.append(s("path", { d: `M${hx},${hy} v-18 l11,-10 l11,10 v18 z`, style: `fill:var(--surface-2);stroke:${ppmBad ? "var(--critical)" : "var(--text-secondary)"};stroke-width:1.5` }));
    }
    svg.append(s("text", { x: W - 72, y: ly + 22, "text-anchor": "middle" }, "town"));
    // PLC badge and freshness
    svg.append(s("rect", { x: 14, y: 8, width: 150, height: 26, rx: 13, style: `fill:${run ? "var(--good-wash)" : "var(--critical-wash)"};stroke:${run ? "var(--good)" : "var(--critical)"}` }));
    svg.append(s("text", { x: 89, y: 25, "text-anchor": "middle", style: "fill:var(--text-primary);font-weight:600" }, run ? "PLC RUNNING" : "PLC STOPPED"));
    svg.append(s("text", { x: W - 14, y: 25, "text-anchor": "end" }, fresh ? `data ${data.age.toFixed(1)} s old` : "data stale"));
    return svg;
  }

  const off = ctx.onLive((kind) => { if (kind === "plant") refresh(); });
  refresh();
  return { refresh, destroy: off };
}
