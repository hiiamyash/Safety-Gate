"""Telegram approval bot (T3.2). A separate process; the Gate never imports it.

    .venv/bin/python -m gate.approval.telegram_bot --bot config/telegram.local.yaml

It watches the approvals queue (`docs/interfaces.md` section 2). For each new request it
sends a message with the command, the plant state, the model's prediction, the time left,
and **Approve** / **Deny** buttons. A button press from an allow-listed Telegram user id
calls `ApprovalQueue.decide(id, approve, by="telegram:<user id>")`. Anyone else is refused
and logged. When the Gate's 60 s run out first, the message is changed to say the request
expired and counted as **deny**.

`config/telegram.local.yaml` (never commit it; `.gitignore` excludes `*.local.yaml`):

    token: "123456:ABC..."            # from @BotFather; or set TELEGRAM_BOT_TOKEN instead
    chat_ids: [123456789]             # where requests are sent (your private chat with the bot)
    allowed_user_ids: [123456789]     # who may press the buttons
    approvals_db: data/approvals.sqlite
"""
from __future__ import annotations

import argparse
import asyncio
import html
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from gate.approval.queue import Approval, ApprovalQueue
from gate.config import ROOT, load_yaml

log = logging.getLogger("gate.telegram")


@dataclass
class Sent:
    chat_id: int
    message_id: int


@dataclass
class TelegramBot:
    queue: ApprovalQueue
    token: str
    chat_ids: list[int]
    allowed: set[int]
    http: httpx.AsyncClient
    api: str = "https://api.telegram.org"
    poll_timeout: int = 10
    sent: dict[int, list[Sent]] = field(default_factory=dict)   # approval id -> messages
    offset: int = 0

    # Telegram API -------------------------------------------------------------------------
    async def call(self, method: str, **params) -> dict:
        r = await self.http.post(f"{self.api}/bot{self.token}/{method}", json=params,
                                 timeout=self.poll_timeout + 10)
        body = r.json()
        if not body.get("ok"):
            # the URL contains the token: never log it, only the method and description
            raise RuntimeError(f"Telegram {method} failed: {body.get('description', r.status_code)}")
        return body["result"]

    # requests -> messages -------------------------------------------------------------------
    @staticmethod
    def text(a: Approval, status: str | None = None) -> str:
        left = max(0, round(a.expires - time.time()))
        changes = ", ".join(f"<b>{html.escape(k)} = {v}</b>" for k, v in a.changes.items())
        state = ", ".join(f"{html.escape(k)}={v}" for k, v in a.current.items())
        lines = [f"🔐 <b>Approval #{a.id}</b>: {changes}",
                 f"From: <code>{html.escape(a.client)}</code>",
                 f"Plant now: {state}",
                 f"Model: {html.escape(a.prediction or '-')}"]
        lines.append(status if status else f"⏱ {left} s left. No answer = deny.")
        return "\n".join(lines)

    @staticmethod
    def keyboard(rid: int) -> dict:
        return {"inline_keyboard": [[{"text": "✅ Approve", "callback_data": f"approve:{rid}"},
                                     {"text": "⛔ Deny", "callback_data": f"deny:{rid}"}]]}

    async def announce_new(self) -> None:
        for a in self.queue.pending():
            if a.id in self.sent:
                continue
            self.sent[a.id] = []
            for chat in self.chat_ids:
                m = await self.call("sendMessage", chat_id=chat, text=self.text(a), parse_mode="HTML",
                                    reply_markup=self.keyboard(a.id))
                self.sent[a.id].append(Sent(chat, m["message_id"]))
            log.info("sent approval #%d to %d chat(s)", a.id, len(self.chat_ids))

    async def close_finished(self) -> None:
        """Rewrite messages whose request was answered elsewhere or expired."""
        for rid in list(self.sent):
            a = self.queue.get(rid)
            if a is None:
                del self.sent[rid]
                continue
            if a.status == "pending" and a.expires > time.time():
                continue
            if a.status == "pending" or a.status == "expired":
                status = "⌛ Expired: no answer in time, counted as DENY."
            else:
                who = a.decided_by or "?"
                status = f"{'✅ APPROVED' if a.status == 'approved' else '⛔ DENIED'} by {html.escape(who)}"
            await self.edit(rid, a, status)
            del self.sent[rid]

    async def edit(self, rid: int, a: Approval, status: str) -> None:
        for s in self.sent.get(rid, []):
            try:
                await self.call("editMessageText", chat_id=s.chat_id, message_id=s.message_id,
                                text=self.text(a, status), parse_mode="HTML")
            except RuntimeError as e:
                log.warning("%s", e)

    # button presses ----------------------------------------------------------------------------
    async def handle_update(self, u: dict) -> None:
        q = u.get("callback_query")
        if not q:
            return
        uid = q.get("from", {}).get("id")
        data = q.get("data", "")
        action, _, rid_s = data.partition(":")
        if uid not in self.allowed:
            log.warning("refused button press from Telegram user %s (not on the allow-list)", uid)
            await self.call("answerCallbackQuery", callback_query_id=q["id"],
                            text="You are not allowed to answer approvals.", show_alert=True)
            return
        if action not in ("approve", "deny") or not rid_s.isdigit():
            await self.call("answerCallbackQuery", callback_query_id=q["id"], text="Unknown button.")
            return
        rid = int(rid_s)
        ok = self.queue.decide(rid, action == "approve", by=f"telegram:{uid}")
        if ok:
            log.info("approval #%d %s by telegram:%s", rid, action, uid)
            reply = "Approved. The Gate re-checks the plant before sending it." if action == "approve" else "Denied."
        else:
            reply = "Too late: this request already expired or was answered."
        await self.call("answerCallbackQuery", callback_query_id=q["id"], text=reply)
        await self.close_finished()

    async def poll_updates(self) -> None:
        updates = await self.call("getUpdates", offset=self.offset, timeout=self.poll_timeout,
                                  allowed_updates=["callback_query"])
        for u in updates:
            self.offset = max(self.offset, u["update_id"] + 1)
            await self.handle_update(u)

    async def step(self) -> None:
        await self.announce_new()
        await self.close_finished()

    async def run(self) -> None:
        async def queue_loop():
            while True:
                try:
                    await self.step()
                except Exception as e:
                    log.warning("queue loop: %s", e)
                await asyncio.sleep(1.0)

        async def update_loop():
            while True:
                try:
                    await self.poll_updates()
                except Exception as e:
                    log.warning("update loop: %s", e)
                    await asyncio.sleep(3.0)

        await asyncio.gather(queue_loop(), update_loop())


def load_bot_config(path: Path) -> dict:
    cfg = load_yaml(path)
    cfg["token"] = os.environ.get("TELEGRAM_BOT_TOKEN") or cfg.get("token")
    if not cfg.get("token"):
        raise SystemExit("no bot token: set token in the bot config or TELEGRAM_BOT_TOKEN")
    if not cfg.get("allowed_user_ids"):
        raise SystemExit("allowed_user_ids is empty: nobody could answer, refusing to start")
    if not cfg.get("chat_ids"):
        raise SystemExit("chat_ids is empty: requests would go nowhere")
    mode = path.stat().st_mode & 0o077
    if mode:
        log.warning("%s is readable by other users; run: chmod 600 %s", path, path)
    return cfg


async def amain(bot_cfg: Path) -> None:
    cfg = load_bot_config(bot_cfg)
    queue = ApprovalQueue(ROOT / cfg.get("approvals_db", "data/approvals.sqlite"))
    async with httpx.AsyncClient() as http:
        bot = TelegramBot(queue, cfg["token"], [int(c) for c in cfg["chat_ids"]],
                          {int(u) for u in cfg["allowed_user_ids"]}, http,
                          api=cfg.get("api", "https://api.telegram.org"))
        me = await bot.call("getMe")
        log.info("Telegram bot @%s running; %d allowed user(s)", me.get("username"), len(bot.allowed))
        await bot.run()


def main() -> None:
    ap = argparse.ArgumentParser(description="Telegram approval bot for the Safety Gate")
    ap.add_argument("--bot", default="config/telegram.local.yaml")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)   # its request log would print the token
    asyncio.run(amain(Path(args.bot)))


if __name__ == "__main__":
    main()
