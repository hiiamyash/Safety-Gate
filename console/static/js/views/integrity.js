import { h, clear, icon, api, card, table, fmtTime, ago, fmtN } from "../lib.js";

export function mount(root, ctx, _params, crumb) {
  const box = h("div", { class: "stack" });
  root.append(box);
  let busy = false;

  async function refresh(_q, force = false) {
    if (busy) return;
    busy = true;
    try {
      const d = await api("/api/integrity", { method: force ? "POST" : "GET" });
      crumb(`verified ${ago(d.verified_at)}`);
      draw(d);
    } catch (e) { clear(box).append(h("div", { class: "banner critical" }, e.message)); }
    finally { busy = false; }
  }

  function draw(d) {
    const kv = (k, v) => [h("dt", {}, k), h("dd", {}, v)];
    clear(box).append(
      h("div", { class: `banner ${d.ok ? "good" : "critical"}` }, icon(d.ok ? "ok" : "block"),
        h("div", {}, h("b", {}, d.ok ? "Audit log intact. " : "AUDIT LOG INTEGRITY FAILURE. "), d.message),
        h("button", { class: "btn sm", style: { marginLeft: "auto" }, onclick: () => refresh(null, true) }, icon("refresh"), "Verify now")),
      h("div", { class: "grid g-2" },
        card("Chain", h("dl", { class: "kv", style: { gridTemplateColumns: "170px 1fr" } },
          kv("Events verified", fmtN(d.events)), kv("Head event", d.head ? String(d.head.id) : "-"),
          kv("Head hash", h("span", { class: "mono", style: { wordBreak: "break-all" } }, d.head ? d.head.hash : "-")),
          kv("First bad event", d.first_bad ? h("a", { href: "#", onclick: (e) => { e.preventDefault(); ctx.openEvent(d.first_bad); } }, String(d.first_bad)) : "none"),
          kv("Checkpoints", `${fmtN(d.checkpoint_count)} in the file`),
          kv("Verification", `${d.elapsed_ms} ms, ${fmtTime(d.verified_at)}`))),
        card("How this works", h("div", { class: "muted", style: { display: "grid", gap: "8px" } },
          h("p", { style: { margin: 0 } }, "Every event stores the SHA-256 of the previous event plus its own fields, so editing or deleting a row breaks every hash after it."),
          h("p", { style: { margin: 0 } }, "Deleting the newest rows leaves a shorter chain that still links. The Gate therefore writes checkpoints (event id and hash) to a separate append-only file; a checkpoint whose event is gone, or whose hash differs, exposes truncation or a rewrite."),
          h("p", { style: { margin: 0 } }, "This console recomputes the chain read-only. The Gate also checks it at start-up and raises an alarm if it fails.")))),
      card("Latest checkpoints", table([
        { key: "id", label: "Event", cls: "num" },
        { key: "ts", label: "Written", cls: "num nowrap", render: (r) => fmtTime(r.ts) },
        { key: "hash", label: "Hash", render: (r) => h("span", { class: "mono" }, r.hash) },
        { key: "status", label: "Status", render: (r) => h("span", { class: `status ${r.status === "match" ? "good" : r.status === "unchecked" ? "info" : "critical"}` },
          icon(r.status === "match" ? "ok" : r.status === "unchecked" ? "info" : "block"), r.status) },
      ], [...d.checkpoints].reverse(), { empty: "No checkpoints yet" }), { flush: true }));
  }

  refresh();
  return { refresh: () => refresh() };
}
