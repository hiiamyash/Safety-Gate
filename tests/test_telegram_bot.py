"""Telegram bot against a fake Telegram API (httpx.MockTransport) and a real approvals queue."""
import json
import time

import httpx

from gate.approval.base import ApprovalRequest
from gate.approval.queue import ApprovalQueue
from gate.approval.telegram_bot import TelegramBot

TOKEN = "123:SECRET"


class FakeTelegram:
    def __init__(self):
        self.calls, self.updates, self.next_msg = [], [], 100

    def handler(self, req: httpx.Request) -> httpx.Response:
        assert req.url.path.startswith(f"/bot{TOKEN}/")
        method = req.url.path.rsplit("/", 1)[1]
        body = json.loads(req.content or b"{}")
        self.calls.append((method, body))
        if method == "sendMessage":
            self.next_msg += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": self.next_msg}})
        if method == "getUpdates":
            ups, self.updates = self.updates, []
            return httpx.Response(200, json={"ok": True, "result": ups})
        return httpx.Response(200, json={"ok": True, "result": True})

    def press(self, uid: int, data: str, update_id: int):
        self.updates.append({"update_id": update_id,
                             "callback_query": {"id": f"cb{update_id}", "from": {"id": uid}, "data": data}})

    def of(self, method):
        return [b for m, b in self.calls if m == method]


def make(tmp_path):
    fake = FakeTelegram()
    q = ApprovalQueue(tmp_path / "approvals.sqlite")
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    bot = TelegramBot(q, TOKEN, [555], {42}, http, api="https://tg.test", poll_timeout=0)
    return fake, q, bot


REQ = ApprovalRequest("10.0.0.5:4000", {"plc_run": 0}, {"plc_run": 1, "tank_level": 50},
                      "tank_level stays at 50% over the next 60 s")


async def test_request_is_sent_with_buttons_and_prediction(tmp_path):
    fake, q, bot = make(tmp_path)
    rid = q.submit(REQ, 60)
    await bot.step()
    await bot.step()                                   # no duplicate message
    (msg,) = fake.of("sendMessage")
    assert msg["chat_id"] == 555 and "plc_run = 0" in msg["text"] and "stays at 50%" in msg["text"]
    assert "s left" in msg["text"]
    datas = [b["callback_data"] for b in msg["reply_markup"]["inline_keyboard"][0]]
    assert datas == [f"approve:{rid}", f"deny:{rid}"]


async def test_only_allow_listed_user_can_answer(tmp_path):
    fake, q, bot = make(tmp_path)
    rid = q.submit(REQ, 60)
    await bot.step()
    fake.press(999, f"approve:{rid}", 1)               # stranger
    await bot.poll_updates()
    assert q.get(rid).status == "pending"
    assert fake.of("answerCallbackQuery")[-1]["show_alert"] is True
    fake.press(42, f"approve:{rid}", 2)                # allow-listed
    await bot.poll_updates()
    a = q.get(rid)
    assert a.status == "approved" and a.decided_by == "telegram:42"
    assert "APPROVED by telegram:42" in fake.of("editMessageText")[-1]["text"]
    assert bot.offset == 3


async def test_deny_button(tmp_path):
    fake, q, bot = make(tmp_path)
    rid = q.submit(REQ, 60)
    await bot.step()
    fake.press(42, f"deny:{rid}", 7)
    await bot.poll_updates()
    assert q.get(rid).status == "denied"


async def test_timeout_counts_as_deny_and_late_press_is_refused(tmp_path):
    fake, q, bot = make(tmp_path)
    rid = q.submit(REQ, 0.3)
    await bot.step()
    time.sleep(0.4)
    await bot.step()                                   # the Gate's timeout has passed
    assert "Expired" in fake.of("editMessageText")[-1]["text"]
    fake.press(42, f"approve:{rid}", 9)
    await bot.poll_updates()
    assert q.get(rid).status != "approved"
    assert "Too late" in fake.of("answerCallbackQuery")[-1]["text"]


async def test_token_never_in_error_message(tmp_path):
    fake, q, bot = make(tmp_path)
    bot.http = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(401, json={"ok": False, "description": "Unauthorized"})))
    try:
        await bot.call("getMe")
    except RuntimeError as e:
        assert "SECRET" not in str(e) and "Unauthorized" in str(e)


async def test_end_to_end_plc_stop_through_gate(tmp_path):
    """A plc_run write through the real Gate waits for the bot; Approve lets it through, Deny blocks it."""
    import asyncio

    from pymodbus.client import AsyncModbusTcpClient

    from gate.approval.queue import QueueApprover
    from gate.audit.log import AuditLog
    from gate.proxy.modbus_proxy import SafetyGate
    from plant.sim.tank_plc import TankPLC
    from tests.test_integration import PHYS, RULES, TAGS

    fake, q, bot = make(tmp_path)
    plc = TankPLC(TAGS, PHYS)
    plc_srv = await asyncio.start_server(plc.serve_client, "127.0.0.1", 0)
    gate = SafetyGate(TAGS, RULES, PHYS, ("127.0.0.1", plc_srv.sockets[0].getsockname()[1]), AuditLog(":memory:"),
                      approver=QueueApprover(q, timeout=5, poll_s=0.05), poll_interval=0.1, approval_timeout=5)
    gate_srv = await asyncio.start_server(gate.handle_client, "127.0.0.1", 0)
    poll = asyncio.create_task(gate.state.run())
    while not gate.state.fresh():
        await asyncio.sleep(0.05)
    c = AsyncModbusTcpClient("127.0.0.1", port=gate_srv.sockets[0].getsockname()[1], timeout=10)
    await c.connect()

    async def operator(action, uid=42):
        for i in range(100):
            await bot.step()
            if bot.sent:
                rid = next(iter(bot.sent))
                fake.press(uid, f"{action}:{rid}", 100 + i)
                await bot.poll_updates()
                return
            await asyncio.sleep(0.05)
        raise AssertionError("no Telegram message for the approval request")

    try:
        write = asyncio.create_task(c.write_coil(TAGS["plc_run"].address, False))
        await operator("deny")
        assert (await write).isError() and plc.get("plc_run") == 1
        write = asyncio.create_task(c.write_coil(TAGS["plc_run"].address, False))
        await operator("approve")
        assert not (await write).isError() and plc.get("plc_run") == 0
        assert len(fake.of("sendMessage")) == 2
    finally:
        c.close()
        poll.cancel()
        gate_srv.close()
        plc_srv.close()
