import { h, clear, icon, api, card, table, toast, fmtTime, ago, fmtN, modal } from "../lib.js";

const STATUS = {
  pending: ["warning", "warn", "Pending"], approved: ["good", "ok", "Approved"], denied: ["critical", "block", "Denied"],
  expired: ["info", "clock", "Expired (denied)"],
};

export function mount(root, ctx, _params, crumb) {
  const head = h("div");
  const pendingBox = h("div", { class: "grid g-2" });
  const histBox = h("div");
  root.append(h("div", { class: "stack" }, head, h("div", {}, h("p", { class: "section-title" }, "Waiting for a decision"), pendingBox),
    card("Decision history", histBox, { flush: true, sub: "from the approvals queue" })));
  let data = null, tick = null;

  async function refresh() {
    try { data = await api("/api/approvals"); draw(); } catch (e) { clear(head).append(h("div", { class: "banner critical" }, e.message)); }
  }

  function status(st) {
    const [role, ic, label] = STATUS[st] || ["info", "info", st];
    return h("span", { class: `status ${role}` }, icon(ic), label);
  }

  function draw() {
    crumb(`${data.pending.length} pending`);
    clear(head);
    if (data.approver !== "queue") head.append(h("div", { class: "banner warning" }, icon("info"),
      `The Gate's approver is "${data.approver}", not "queue": requests are ${data.approver === "deny" ? "denied automatically (no operator on duty)" : "answered without a person"} and do not appear here. Start the Gate with --approver queue to use this page.`));
    else if (!ctx.auth) head.append(h("div", { class: "banner warning" }, icon("key"),
      "Your account is view-only. An operator account can approve or deny from here (or use the CLI or Telegram bot)."));
    clear(pendingBox);
    if (!data.pending.length) pendingBox.append(h("div", { class: "card", style: { gridColumn: "1/-1" } }, h("div", { class: "empty" }, "No requests waiting. A request appears here when a command needs a person, e.g. stopping the PLC.")));
    for (const r of data.pending) pendingBox.append(pendingCard(r));
    clearInterval(tick);
    if (data.pending.length) tick = setInterval(() => {
      for (const el of pendingBox.querySelectorAll("[data-expires]")) {
        const left = Math.max(0, Math.round(+el.dataset.expires - Date.now() / 1000));
        el.textContent = `${left} s`;
        if (!left) refresh();
      }
    }, 500);
    clear(histBox).append(table([
      { key: "id", label: "#", cls: "num" },
      { key: "created", label: "Requested", cls: "num nowrap", render: (r) => fmtTime(r.created) },
      { key: "client", label: "Source", render: (r) => h("span", { class: "mono" }, r.client) },
      { key: "changes", label: "Change", render: (r) => h("span", { class: "mono" }, Object.entries(r.changes).map(([k, v]) => `${k}: ${r.current[k] ?? "?"} → ${v}`).join(", ")) },
      { key: "status", label: "Outcome", render: (r) => status(r.status) },
      { key: "decided_by", label: "By", render: (r) => r.decided_by || h("span", { class: "faint" }, "-") },
      { key: "latency", label: "Took", cls: "r num", sort: (r) => r.decided_at ? r.decided_at - r.created : null,
        render: (r) => r.decided_at ? `${(r.decided_at - r.created).toFixed(1)} s` : "-" },
      { key: "note", label: "Note", cls: "reason" },
    ], data.history, { empty: "No requests yet" }));
  }

  function pendingCard(r) {
    const left = Math.max(0, Math.round(r.expires - Date.now() / 1000));
    const can = data.can_decide && ctx.auth;
    const decide = (decision) => {
      const note = h("input", { class: "input", maxlength: 200, placeholder: "optional note, e.g. planned maintenance" });
      modal(`${decision === "approve" ? "Approve" : "Deny"} request #${r.id}`, [
        h("div", {}, `${Object.entries(r.changes).map(([k, v]) => `${k} → ${v}`).join(", ")} from ${r.client}`),
        decision === "approve" ? h("div", { class: "banner warning" }, icon("warn"), "The Gate re-checks the rules and the model on fresh plant data before sending the command.") : null,
        h("label", {}, "Note", note)], (close) => [
        h("button", { class: "btn", onclick: close }, "Cancel"),
        h("button", { class: `btn ${decision}`, onclick: async () => {
          try {
            await api(`/api/approvals/${r.id}/decide`, { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ decision, operator: ctx.auth.operator, note: note.value }) });
            toast(`Request #${r.id} ${decision === "approve" ? "approved" : "denied"}`, decision === "approve" ? "good" : "critical");
          } catch (e) { toast(e.message, "critical"); }
          close(); refresh();
        } }, decision === "approve" ? "Approve" : "Deny")]);
    };
    return h("section", { class: "approval-card" },
      h("div", { class: "card-h" }, h("h2", {}, `Request #${r.id}`), h("span", { class: "sub mono" }, r.client),
        h("div", { class: "tools" }, h("span", { class: "muted" }, "auto-deny in"), h("span", { class: "countdown", dataset: { expires: r.expires } }, `${left} s`))),
      h("div", { class: "card-b" },
        Object.entries(r.changes).map(([k, v]) => h("div", { class: "change" }, h("span", {}, k), h("span", { class: "from" }, String(r.current[k] ?? "?")), "→", h("b", {}, String(v)))),
        h("div", {}, h("p", { class: "section-title" }, "What the model expects"), h("div", { class: "code" }, r.prediction || "(no prediction)")),
        h("div", { class: "muted" }, `Requested ${ago(r.created)}`),
        h("div", { class: "row" },
          h("button", { class: "btn approve", disabled: can ? null : "", onclick: () => decide("approve") }, icon("check"), "Approve"),
          h("button", { class: "btn deny", disabled: can ? null : "", onclick: () => decide("deny") }, icon("x"), "Deny"),
          !can ? h("span", { class: "faint" }, "sign in to answer") : null)));
  }

  refresh();
  const poll = setInterval(() => { if (!document.hidden) refresh(); }, 3000);
  return { refresh, destroy: () => { clearInterval(tick); clearInterval(poll); } };
}
