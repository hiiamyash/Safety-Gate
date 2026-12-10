// Small SVG chart kit: stacked time columns (with brush-to-zoom), line chart with crosshair
// and forecast band, horizontal bars, sparklines. Thin marks, 2px gaps, recessive grid;
// every chart has a hover layer and its numbers are also in a table elsewhere on the page.
import { h, s, clear, tip, untip, tipRow, fmtShort, fmtTime, fmtN } from "./lib.js";

function responsive(el, draw) {
  let w = 0;
  const ro = new ResizeObserver(() => {
    const nw = Math.floor(el.clientWidth);
    if (nw && nw !== w) { w = nw; draw(w); }
  });
  ro.observe(el);
  return el;
}

function niceMax(v) {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}

function timeTicks(t0, t1, n) {
  const span = t1 - t0;
  const steps = [1, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800, 604800];
  const raw = span / n;
  const step = steps.find((s) => s >= raw) || 604800;
  const out = [];
  const tz = new Date().getTimezoneOffset() * 60;
  for (let t = Math.ceil((t0 - tz) / step) * step + tz; t <= t1; t += step) out.push(t);
  return { ticks: out, step };
}

// ------------------------------------------------------------------ stacked columns over time

export function stackedColumns({ start, end, span, rows, series, marks = [], height = 170, onBrush, unit = "events" }) {
  const el = h("div", { class: "chart" });
  const legend = h("div", { class: "chart-legend" }, series.map((sr) =>
    h("span", {}, h("i", { class: "swatch", style: { background: sr.color } }), sr.label)),
    marks.length ? h("span", {}, h("i", { class: "keyline", style: { background: "var(--critical)", width: "2px", height: "10px" } }), "alarm") : null);
  const wrap = h("div", {}, series.length > 1 ? legend : null, el);
  if (!span || !rows.length) {
    el.append(h("div", { class: "empty", style: { height: `${height}px`, display: "grid", placeItems: "center" } }, "No events in this time range"));
    return wrap;
  }
  const buckets = new Map();
  for (const r of rows) {
    const b = buckets.get(r.t) || {};
    b[r.key] = (b[r.key] || 0) + r.n;
    buckets.set(r.t, b);
  }
  const t0 = start, t1 = Math.max(end || start + span, start + span);
  const n = Math.max(1, Math.round((t1 - t0) / span) + 1);
  let maxV = 0;
  for (const b of buckets.values()) maxV = Math.max(maxV, series.reduce((a, sr) => a + (b[sr.key] || 0), 0));
  const yMax = niceMax(maxV);
  const pad = { l: 40, r: 8, t: 10, b: 22 };

  responsive(el, (W) => {
    clear(el);
    const iw = W - pad.l - pad.r, ih = height - pad.t - pad.b;
    const x = (t) => pad.l + ((t - t0) / (n * span)) * iw;
    const y = (v) => pad.t + ih - (v / yMax) * ih;
    const bw = Math.max(1, iw / n - 2);
    const svg = s("svg", { height, viewBox: `0 0 ${W} ${height}`, role: "img", "aria-label": `${unit} over time` });
    for (let i = 0; i <= 4; i++) {
      const v = (yMax * i) / 4, yy = Math.round(y(v)) + 0.5;
      svg.append(s("line", { class: i ? "gridline" : "axisline", x1: pad.l, x2: W - pad.r, y1: yy, y2: yy }));
      svg.append(s("text", { x: pad.l - 6, y: yy + 3.5, "text-anchor": "end" }, fmtN(Math.round(v * 10) / 10)));
    }
    const { ticks } = timeTicks(t0, t0 + n * span, Math.max(2, Math.floor(iw / 90)));
    for (const t of ticks) svg.append(s("text", { x: x(t), y: height - 6, "text-anchor": "middle" }, fmtShort(t, t1 - t0)));
    for (const [t, b] of buckets) {
      let acc = 0;
      const g = s("g", {});
      series.forEach((sr) => {
        const v = b[sr.key] || 0;
        if (!v) return;
        const y1 = y(acc + v), y0 = y(acc);
        const hgt = Math.max(1, y0 - y1 - (acc ? 2 : 0));
        g.append(s("rect", { class: "bar", x: x(t) + 1, y: y1, width: bw, height: hgt, rx: Math.min(2, bw / 3), style: `fill:${sr.color}` }));
        acc += v;
      });
      svg.append(g);
    }
    for (const m of marks) {
      if (m.t < t0 || m.t > t0 + n * span) continue;
      svg.append(s("path", { d: `M${x(m.t) - 4},${pad.t - 8} h8 l-4,6 z`, style: `fill:${m.color}` }));
    }
    const cross = s("line", { class: "crosshair", y1: pad.t, y2: pad.t + ih, x1: -10, x2: -10 });
    const brush = s("rect", { class: "brush", y: pad.t, height: ih, width: 0, x: 0, style: "display:none" });
    const hit = s("rect", { class: "hit", x: pad.l, y: 0, width: iw, height: pad.t + ih });
    svg.append(cross, brush, hit);
    const tAt = (cx) => t0 + Math.floor(((cx - pad.l) / iw) * n) * span;
    let drag = null;
    const local = (e) => e.clientX - svg.getBoundingClientRect().left;
    hit.addEventListener("pointermove", (e) => {
      const cx = Math.min(Math.max(local(e), pad.l), pad.l + iw);
      const bt = tAt(cx);
      cross.setAttribute("x1", x(bt) + 1 + bw / 2); cross.setAttribute("x2", x(bt) + 1 + bw / 2);
      if (drag !== null) {
        const a = Math.min(drag, cx), b = Math.max(drag, cx);
        brush.setAttribute("x", a); brush.setAttribute("width", b - a); brush.style.display = "";
      }
      const b = buckets.get(bt) || {};
      const near = marks.filter((m) => m.t >= bt && m.t < bt + span);
      tip(e.clientX, e.clientY, (t) => {
        t.append(h("div", { class: "tt-title" }, `${fmtTime(bt, span < 86400)} · ${spanLabel(span)}`));
        for (const sr of series) t.append(tipRow(sr.color, fmtN(b[sr.key] || 0), sr.label, false));
        if (near.length) t.append(h("div", { class: "tt-title", style: { marginTop: "6px" } }, `${near.length} alarm(s)`));
        if (onBrush) t.append(h("div", { class: "faint", style: { marginTop: "6px" } }, "Drag to zoom"));
      });
    });
    hit.addEventListener("pointerleave", () => { cross.setAttribute("x1", -10); cross.setAttribute("x2", -10); untip(); });
    if (onBrush) {
      hit.addEventListener("pointerdown", (e) => { drag = local(e); hit.setPointerCapture(e.pointerId); });
      hit.addEventListener("pointerup", (e) => {
        if (drag === null) return;
        const a = Math.min(drag, local(e)), b = Math.max(drag, local(e));
        drag = null; brush.style.display = "none";
        if (b - a > 4) onBrush(tAt(a), tAt(b) + span);
      });
    }
    el.append(svg);
  });
  return wrap;
}

export function spanLabel(s) {
  if (s % 86400 === 0) return `${s / 86400} d`;
  if (s % 3600 === 0) return `${s / 3600} h`;
  if (s % 60 === 0) return `${s / 60} min`;
  return `${s} s`;
}

// ------------------------------------------------------------------ line chart

// series: [{label, color, points: [[t, v]], width?, step?}]
// band: {points: [[t, lo, hi]], color, label}; zones: [{y0, y1, label}] shaded unsafe areas
// hlines: [{y, label, color, dash}]
export function lineChart({ series, band, zones = [], hlines = [], yMin = 0, yMax = 100, height = 240, unit = "%", xMin, xMax, nowLine }) {
  const el = h("div", { class: "chart" });
  const all = series.flatMap((sr) => sr.points.map((p) => p[0])).concat(band ? band.points.map((p) => p[0]) : []);
  if (!all.length) {
    el.append(h("div", { class: "empty", style: { height: `${height}px`, display: "grid", placeItems: "center" } }, "Waiting for plant data"));
    return el;
  }
  const t0 = xMin ?? Math.min(...all), t1 = Math.max(xMax ?? Math.max(...all), t0 + 1);
  const pad = { l: 40, r: 64, t: 10, b: 22 };
  responsive(el, (W) => {
    clear(el);
    const iw = W - pad.l - pad.r, ih = height - pad.t - pad.b;
    const x = (t) => pad.l + ((t - t0) / (t1 - t0)) * iw;
    // values beyond the axis are pinned to its edge so a line never leaves the plot
    const y = (v) => pad.t + ih - ((Math.max(yMin, Math.min(yMax, v)) - yMin) / (yMax - yMin)) * ih;
    const svg = s("svg", { height, viewBox: `0 0 ${W} ${height}`, role: "img", "aria-label": "trend" });
    for (const z of zones) {
      svg.append(s("rect", { x: pad.l, width: iw, y: y(z.y1), height: Math.max(0, y(z.y0) - y(z.y1)), style: "fill:var(--critical-wash)" }));
    }
    for (let i = 0; i <= 4; i++) {
      const v = yMin + ((yMax - yMin) * i) / 4, yy = Math.round(y(v)) + 0.5;
      svg.append(s("line", { class: i ? "gridline" : "axisline", x1: pad.l, x2: pad.l + iw, y1: yy, y2: yy }));
      svg.append(s("text", { x: pad.l - 6, y: yy + 3.5, "text-anchor": "end" }, `${v}${unit}`));
    }
    const { ticks } = timeTicks(t0, t1, Math.max(2, Math.floor(iw / 90)));
    for (const t of ticks) svg.append(s("text", { x: x(t), y: height - 6, "text-anchor": "middle" }, fmtShort(t, 1)));
    for (const hl of hlines) {
      const yy = y(hl.y);
      svg.append(s("line", { x1: pad.l, x2: pad.l + iw, y1: yy, y2: yy, style: `stroke:${hl.color};stroke-width:1.2;stroke-dasharray:${hl.dash || "4 4"}` }));
      svg.append(s("text", { x: pad.l + iw + 6, y: yy + 3.5 + (hl.dy || 0) }, hl.label));
    }
    if (band && band.points.length) {
      const top = band.points.map((p) => `${x(p[0])},${y(p[2])}`).join(" L");
      const bot = [...band.points].reverse().map((p) => `${x(p[0])},${y(p[1])}`).join(" L");
      svg.append(s("path", { d: `M${top} L${bot} Z`, style: `fill:${band.color};opacity:0.18` }));
    }
    if (nowLine) {
      const xx = x(nowLine);
      svg.append(s("line", { x1: xx, x2: xx, y1: pad.t, y2: pad.t + ih, style: "stroke:var(--axis);stroke-dasharray:2 3" }));
      svg.append(s("text", { x: xx + 4, y: pad.t + 10 }, "now"));
    }
    for (const sr of series) {
      if (!sr.points.length) continue;
      let d = "";
      sr.points.forEach((p, i) => {
        if (sr.step && i) d += `L${x(p[0])},${y(sr.points[i - 1][1])}`;
        d += `${i ? "L" : "M"}${x(p[0])},${y(p[1])}`;
      });
      svg.append(s("path", { d, fill: "none", style: `stroke:${sr.color};stroke-width:${sr.width || 2};${sr.dash ? `stroke-dasharray:${sr.dash}` : ""}`, "stroke-linejoin": "round" }));
      if (sr.endLabel) {
        const last = sr.points[sr.points.length - 1];
        svg.append(s("circle", { cx: x(last[0]), cy: y(last[1]), r: 3.5, style: `fill:${sr.color};stroke:var(--surface-1);stroke-width:2` }));
      }
    }
    const cross = s("line", { class: "crosshair", y1: pad.t, y2: pad.t + ih, x1: -10, x2: -10 });
    const dots = s("g", {});
    const hit = s("rect", { class: "hit", x: pad.l, y: pad.t, width: iw, height: ih });
    svg.append(cross, dots, hit);
    const nearest = (pts, t) => {
      let best = null, bd = Infinity;
      for (const p of pts) { const d = Math.abs(p[0] - t); if (d < bd) { bd = d; best = p; } }
      return best;
    };
    hit.addEventListener("pointermove", (e) => {
      const cx = e.clientX - svg.getBoundingClientRect().left;
      const t = t0 + ((cx - pad.l) / iw) * (t1 - t0);
      cross.setAttribute("x1", cx); cross.setAttribute("x2", cx);
      clear(dots);
      const rowsOut = [];
      for (const sr of series) {
        const p = nearest(sr.points, t);
        if (!p || Math.abs(p[0] - t) > (t1 - t0) / 20) continue;
        dots.append(s("circle", { cx: x(p[0]), cy: y(p[1]), r: 4, style: `fill:${sr.color};stroke:var(--surface-1);stroke-width:2` }));
        rowsOut.push([sr.color, `${(+p[1]).toFixed(1)}${unit}`, sr.label]);
      }
      if (band) {
        const p = nearest(band.points, t);
        if (p && Math.abs(p[0] - t) <= (t1 - t0) / 20) rowsOut.push([band.color, `${p[1].toFixed(1)}–${p[2].toFixed(1)}${unit}`, band.label]);
      }
      tip(e.clientX, e.clientY, (tt) => {
        tt.append(h("div", { class: "tt-title" }, fmtTime(t, false).slice(0, 8)));
        for (const r of rowsOut) tt.append(tipRow(...r));
      });
    });
    hit.addEventListener("pointerleave", () => { cross.setAttribute("x1", -10); cross.setAttribute("x2", -10); clear(dots); untip(); });
    el.append(svg);
  });
  return el;
}

// ------------------------------------------------------------------ horizontal bars

// rows: [{label (string|Node), segs: [{v, color, name}], onClick?}]
export function hbars(rows, { max, empty = "Nothing to show", valueFmt = fmtN } = {}) {
  if (!rows.length) return h("div", { class: "empty" }, empty);
  const top = max || Math.max(1, ...rows.map((r) => r.segs.reduce((a, s) => a + s.v, 0)));
  return h("div", { class: "hbar" }, rows.map((r) => {
    const total = r.segs.reduce((a, s) => a + s.v, 0);
    const row = h("div", { class: `hbar-row ${r.onClick ? "link" : ""}`, onclick: r.onClick || null, tabindex: r.onClick ? 0 : null },
      h("div", { class: "hbar-label", title: typeof r.label === "string" ? r.label : null }, r.label),
      h("div", { class: "hbar-track" }, r.segs.filter((sg) => sg.v > 0).map((sg) =>
        h("div", { class: "hbar-seg", style: { width: `${(sg.v / top) * 100}%`, background: sg.color } }))),
      h("div", { class: "hbar-val" }, valueFmt(total)));
    row.addEventListener("pointermove", (e) => tip(e.clientX, e.clientY, (t) => {
      t.append(h("div", { class: "tt-title" }, typeof r.label === "string" ? r.label : r.title || ""));
      for (const sg of r.segs) t.append(tipRow(sg.color, valueFmt(sg.v), sg.name || "", false));
    }));
    row.addEventListener("pointerleave", untip);
    return row;
  }));
}

// ------------------------------------------------------------------ sparkline

export function sparkline(values, color = "var(--accent)", w = 120, hgt = 24) {
  const max = Math.max(1, ...values);
  const n = values.length;
  const bw = w / n;
  return s("svg", { class: "spark", width: w, height: hgt, viewBox: `0 0 ${w} ${hgt}`, "aria-hidden": "true" },
    s("line", { x1: 0, x2: w, y1: hgt - 0.5, y2: hgt - 0.5, style: "stroke:var(--grid)" }),
    values.map((v, i) => v ? s("rect", { x: i * bw + 0.5, width: Math.max(1, bw - 1), y: hgt - 1 - (v / max) * (hgt - 2), height: (v / max) * (hgt - 2), rx: 1, style: `fill:${color}` }) : null));
}
