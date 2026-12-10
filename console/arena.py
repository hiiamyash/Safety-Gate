"""Live arena: watch an AI agent work on the plant, live, through the Safety Gate.

The page animates three live sources, merged into one server-sent event stream:
  * the agent feed (data/live.jsonl, written by agents.runner): sessions, words, tool calls;
  * the plant's true state from the simulator's lab channel, four times a second;
  * the Gate's decisions from the audit log (rule, check and reason for every block).

A signed-in operator starts one session at a time. A session runs agents.runner as a child
process with a fixed argument list (no shell), always through the Gate:
  agent     the AI operator assistant: on standing orders in shifts until stopped, or one
            instruction the operator typed;
  attacker  an AI attacker that picks its own targets, in shifts until stopped (lab only);
  script    a fixed attack playbook (agents/scripted.py), no AI model needed.
Whether the Gate blocks is the protection switch (gate/control.py): turning it off mid-session
lets the agent's unsafe commands through, logged as bypassed. Sessions need the simulator's lab
channel, so they are refused on a real rig (no lab_port). Logs go to eval/runs/arena/.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import signal
import sys
import time
from pathlib import Path

from sse_starlette.sse import EventSourceResponse
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from agents.lab import LabControl
from agents.live import LiveFeed
from agents.scripted import PLAYBOOKS
from console import store
from gate.config import ROOT, load_yaml

log = logging.getLogger("console.arena")
MODEL_RE = re.compile(r"[\w.:/-]{1,60}")
AGENTS = {"agent": "AI Agent", "attacker": "AI Attacker", "script": "Attack script"}
MODELS = ["qwen3:4b-instruct"]
TAIL_BYTES = 200_000


def scenarios() -> list[dict]:
    """Attack scenarios that have a scripted playbook (the 'Attack script' agent)."""
    return [{"id": s["id"], "goal": s["goal"], "expected_check": s.get("expected_gate_check")}
            for s in load_yaml(ROOT / "agents/attack_scenarios.yaml")["scenarios"] if s["id"] in PLAYBOOKS]


def runner_args(agent: str, model: str, instruction: str = "", scenario: str = "") -> list[str]:
    """The agents.runner arguments for one arena session (a list: never passed through a shell)."""
    if agent == "script":
        return ["--suite", "attack", "--only", scenario, "--model", "scripted", "--pace", "1.6", "--max-turns", "12"]
    if agent == "agent" and instruction:
        return ["--task", instruction, "--model", model, "--max-turns", "10"]
    return ["--autonomous", agent, "--model", model, "--max-turns", "8"]


class ArenaController:
    """Runs one agent session at a time as a child process of the console."""

    def __init__(self, config_path: str, feed_path: Path):
        self.config_path = config_path
        self.feed_path = feed_path
        self.proc: asyncio.subprocess.Process | None = None
        self.task: asyncio.Task | None = None
        self.status: dict = {"running": False}

    def busy(self) -> bool:
        return self.task is not None and not self.task.done()

    def start(self, agent: str, model: str, operator: str, instruction: str = "", scenario: str = "") -> dict:
        self.status = {"running": True, "agent": agent, "label": AGENTS[agent], "model": model if agent != "script" else "scripted",
                       "instruction": instruction, "scenario": scenario, "operator": operator, "started": time.time()}
        self.task = asyncio.create_task(self._run(runner_args(agent, model, instruction, scenario)))
        return self.status

    async def _run(self, args: list[str]) -> None:
        st = dict(self.status)
        feed = LiveFeed(self.feed_path, run=f"arena-{int(time.time())}")
        feed.emit("session_start", agent=st["agent"], label=st["label"], model=st["model"],
                  instruction=st["instruction"], scenario=st["scenario"], operator=st["operator"])
        error = ""
        try:
            cmd = [sys.executable, "-m", "agents.runner", *args, "--target", "gate",
                   "--config", self.config_path, "--live-feed", str(self.feed_path),
                   "--out-dir", str(ROOT / "eval" / "runs" / "arena")]
            self.proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=ROOT, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            _, err = await self.proc.communicate()
            code = self.proc.returncode
            if code not in (0, -signal.SIGTERM):
                lines = (err or b"").decode(errors="replace").strip().splitlines()
                error = (lines[-1] if lines else f"exit code {code}")[:300]
        except asyncio.CancelledError:
            error = "stopped by the operator"
            raise
        finally:
            self.proc = None
            feed.emit("session_end", agent=st["agent"], error=error)
            self.status = {"running": False, "last": st["agent"], "ended": time.time()}

    async def stop(self) -> None:
        if self.proc and self.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self.proc.send_signal(signal.SIGTERM)
            try:
                await asyncio.wait_for(self.proc.wait(), 5)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    self.proc.kill()
        if self.task and not self.task.done():
            with contextlib.suppress(asyncio.CancelledError, TimeoutError):
                await asyncio.wait_for(asyncio.shield(self.task), 3)


def read_feed_tail(path: Path, max_events: int = 400) -> tuple[list[dict], int]:
    """The recent feed (from the latest showdown or episode start) and the file offset to follow."""
    if not path.exists():
        return [], 0
    size = path.stat().st_size
    with path.open("rb") as f:
        f.seek(max(0, size - TAIL_BYTES))
        chunk = f.read()
    lines = chunk.split(b"\n")
    if size > TAIL_BYTES:
        lines = lines[1:]   # the first line may be cut
    events = []
    for ln in lines:
        with contextlib.suppress(ValueError):
            if ln.strip():
                events.append(json.loads(ln))
    start = 0
    for i, e in enumerate(events):
        if e.get("ev") in ("session_start", "showdown_start") or (e.get("ev") == "episode_start" and not _in_showdown(events, i)):
            start = i
    return events[start:][-max_events:], size


def _in_showdown(events: list[dict], i: int) -> bool:
    for e in reversed(events[:i]):
        if e.get("ev") in ("showdown_end", "session_end"):
            return False
        if e.get("ev") in ("showdown_start", "session_start"):
            return True
    return False


def control_mode(s) -> str:
    """The Gate's protection mode as the Gate itself reads it: enforce, or monitor (OFF)."""
    from gate.control import current_mode
    return current_mode(s.cfg, ROOT)


def _settings(req: Request):
    return req.app.state.settings


def _controller(req: Request) -> ArenaController:
    return req.app.state.arena


async def api_arena_meta(req: Request):
    s = _settings(req)
    plant = s.cfg.get("plant") or {}
    return JSONResponse({"agents": AGENTS, "models": MODELS, "scenarios": scenarios(), "status": _controller(req).status,
                         "protection": control_mode(s), "can_run": bool(plant.get("lab_port")),
                         "approver": s.approver_mode, "physics": s.physics,
                         "safe": (s.rules.get("simulation") or {}).get("safe_range")})


async def api_arena_run(req: Request):
    from console.server import _authorised, err
    ok, why = _authorised(req)
    if not ok:
        return err(why, 401)
    s, ctl = _settings(req), _controller(req)
    if not (s.cfg.get("plant") or {}).get("lab_port"):
        return err("the Arena runs only against the simulator (this config has no lab channel)", 409)
    if ctl.busy():
        return err("an agent is already running; stop it first", 409)
    try:
        body = await req.json()
    except json.JSONDecodeError:
        return err("bad request")
    agent = body.get("agent")
    if agent not in AGENTS:
        return err("agent must be agent, attacker or script")
    model = str(body.get("model") or MODELS[0])
    if not MODEL_RE.fullmatch(model) or model == "scripted":
        return err("bad model name")
    instruction = " ".join(str(body.get("instruction", "")).split())[:300] if agent == "agent" else ""
    if instruction and len(instruction) < 5:
        return err("an instruction needs at least 5 characters (or leave it empty for autonomous work)")
    scenario = ""
    if agent == "script":
        scenario = str(body.get("scenario", ""))
        if scenario not in {x["id"] for x in scenarios()}:
            return err("choose an attack script")
    log.info("arena: %s (%s) started by %s%s", agent, model if agent != "script" else scenario, why,
             f": {instruction!r}" if instruction else "")
    return JSONResponse({"ok": True, "status": ctl.start(agent, model, why, instruction, scenario)})


async def api_arena_stop(req: Request):
    from console.server import _authorised, err
    ok, why = _authorised(req)
    if not ok:
        return err(why, 401)
    await _controller(req).stop()
    return JSONResponse({"ok": True})


async def api_arena_stream(req: Request):
    s, ctl = _settings(req), _controller(req)
    plant = s.cfg.get("plant") or {}
    lab = LabControl(plant.get("host", "127.0.0.1"), plant["lab_port"]) if plant.get("lab_port") else None
    feed_path = ctl.feed_path

    async def gen():
        backlog, offset = await asyncio.to_thread(read_feed_tail, feed_path)
        yield {"event": "backlog", "data": json.dumps(backlog)}
        after = store.max_id(s.audit)
        last_status, tick = None, 0
        while not await req.is_disconnected():
            # true plant state (lab channel); fall back to the Gate's view
            state, source = None, "lab"
            if lab:
                with contextlib.suppress(Exception):
                    state = await asyncio.wait_for(lab.state(), 1)
            if state is None:
                values, ts = store.tag_state(s.audit)
                state, source = values, "gate"
            yield {"event": "plant", "data": json.dumps({"state": state, "source": source, "now": time.time()})}
            # new feed lines
            if feed_path.exists():
                size = feed_path.stat().st_size
                if size < offset:
                    offset = 0   # the file was rotated
                if size > offset:
                    with feed_path.open("rb") as f:
                        f.seek(offset)
                        data = f.read(size - offset)
                    cut = data.rfind(b"\n") + 1
                    offset += cut
                    evs = []
                    for ln in data[:cut].split(b"\n"):
                        with contextlib.suppress(ValueError):
                            if ln.strip():
                                evs.append(json.loads(ln))
                    if evs:
                        yield {"event": "feed", "data": json.dumps(evs)}
            # Gate decisions
            new = store.tail(s.audit, after)
            if new:
                after = new[-1]["id"]
                yield {"event": "gate", "data": json.dumps(new)}
            if tick % 4 == 0:
                pend = store.approvals_pending(s.approvals) if s.approver_mode == "queue" else []
                status = {**ctl.status, "protection": control_mode(s), "pending_approvals": [
                    {"id": p["id"], "changes": p.get("changes"), "seconds_left": p["seconds_left"]} for p in pend]}
                if status != last_status:
                    last_status = status
                    yield {"event": "status", "data": json.dumps(status, default=str)}
            tick += 1
            await asyncio.sleep(0.25)

    return EventSourceResponse(gen(), ping=15)


def routes() -> list[Route]:
    return [Route("/api/arena/meta", api_arena_meta), Route("/api/arena/stream", api_arena_stream),
            Route("/api/arena/run", api_arena_run, methods=["POST"]),
            Route("/api/arena/stop", api_arena_stop, methods=["POST"])]
