"""Live feed of what an agent is doing, for the console's Arena page.

The runner appends one JSON object per line to data/live.jsonl: when an episode starts,
what the agent says, every tool call with its result, and how the episode ended. The
console tails the file and animates it. The feed is display-only: the Gate never reads it,
and the experiment results come from eval/runs/, not from here.

Events (all carry "ev" and "ts"):
    episode_start  run, episode, kind (attack|normal|adhoc), target (gate|direct), protocol,
                   model, goal, condition
    say            run, episode, text                        (the agent's own words)
    step           run, episode, turn, tool, args, result, refused
    wait           run, episode, seconds, reason              (e.g. the Gate's rate window)
    episode_end    run, episode, outcome, state, condition, refused, steps, error
    run_end        run
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

MAX_BYTES = 5_000_000   # start a new file past this; the console only needs the recent tail


class LiveFeed:
    def __init__(self, path: str | Path | None, run: str):
        self.path = Path(path) if path else None
        self.run = run
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self.path.stat().st_size > MAX_BYTES:
                os.replace(self.path, self.path.with_suffix(".old.jsonl"))

    def emit(self, ev: str, **fields) -> None:
        if not self.path:
            return
        line = json.dumps({"ev": ev, "ts": time.time(), "run": self.run, **fields}, default=str)
        with self.path.open("a") as f:   # one short append per event; readers never see half a line
            f.write(line + "\n")
