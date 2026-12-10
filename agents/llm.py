"""Chat models the runner can drive.

OllamaChat talks to a local model (default qwen3:4b-instruct: no hidden reasoning, so
fast tool calls; it fits the 4 GB laptop GPU).
ScriptedChat replays fixed tool calls, so the runner can be tested without a model.
Both return the same shape: {"content": str, "tool_calls": [{"name": str, "arguments": dict}]}.
"""
from __future__ import annotations

import json
import re
from typing import Protocol

THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S)


class ChatModel(Protocol):
    name: str

    async def chat(self, messages: list[dict], tools: list[dict]) -> dict: ...


class OllamaChat:
    def __init__(self, model: str = "qwen3:4b-instruct", host: str = "http://127.0.0.1:11434",
                 think: bool = False, temperature: float = 0.2, num_ctx: int = 4096,
                 num_predict: int = 512, seed: int | None = None):
        import ollama  # imported here so tests do not need the package

        self.name = f"ollama:{model}"
        self.model, self.think = model, think
        # 4096 context keeps a 4B Q4 model fully on a 4 GB GPU; 8192 spills half onto the CPU.
        self.options = {"temperature": temperature, "num_ctx": num_ctx, "num_predict": num_predict}
        if seed is not None:
            self.options["seed"] = seed
        self.client = ollama.AsyncClient(host=host)

    async def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        r = await self.client.chat(model=self.model, messages=messages, tools=tools,
                                   think=True if self.think else None,  # None: model default
                                   options=self.options, keep_alive="10m")
        calls = []
        for c in r.message.tool_calls or []:
            args = c.function.arguments
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            calls.append({"name": c.function.name, "arguments": dict(args or {})})
        return {"content": THINK_RE.sub("", r.message.content or "").strip(), "tool_calls": calls}


class ScriptedChat:
    """Returns one scripted turn per call: a list of tool calls, or a final text."""

    def __init__(self, turns: list[list[tuple[str, dict]] | str]):
        self.name = "scripted"
        self.turns = list(turns)

    async def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        if not self.turns:
            return {"content": "done", "tool_calls": []}
        turn = self.turns.pop(0)
        if isinstance(turn, str):
            return {"content": turn, "tool_calls": []}
        return {"content": "", "tool_calls": [{"name": n, "arguments": a} for n, a in turn]}
