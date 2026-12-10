"""Attacker-behaviour alarms, per client, over a sliding window:

  * blocked  - too many blocked commands;
  * burst    - too many writes;
  * scan     - too many distinct unknown addresses / nodes / function codes probed
               (reading unmapped Modbus addresses, guessing OPC UA node ids, odd function codes).

Each alarm fires once, then stays quiet for that client until its window empties.
"""
from __future__ import annotations

import time
from collections import defaultdict, deque


class AlarmDetector:
    def __init__(self, cfg: dict, clock=time.monotonic):
        self.window = cfg.get("window_s", 60)
        self.max_blocked = cfg.get("max_blocked", 5)
        self.max_writes = cfg.get("max_writes", 30)
        self.max_probes = cfg.get("max_probes", 20)
        self.clock = clock
        self.blocked: dict[str, deque] = defaultdict(deque)
        self.writes: dict[str, deque] = defaultdict(deque)
        self.probes: dict[str, deque] = defaultdict(deque)     # (time, target)
        self.active: set[tuple[str, str]] = set()

    def _push(self, q: deque, now: float, item=None) -> None:
        q.append((now, item))
        self._trim(q, now)

    def _trim(self, q: deque, now: float) -> None:
        while q and q[0][0] < now - self.window:
            q.popleft()

    def observe(self, client: str, *, write: bool, blocked: bool) -> list[str]:
        """Record a command; return newly raised alarm messages."""
        now = self.clock()
        out = []
        if write:
            self._push(self.writes[client], now)
            if len(self.writes[client]) > self.max_writes:
                out += self._raise(client, "burst", f"{len(self.writes[client])} writes in {self.window}s")
        if blocked:
            self._push(self.blocked[client], now)
            if len(self.blocked[client]) > self.max_blocked:
                out += self._raise(client, "blocked",
                                   f"{len(self.blocked[client])} blocked commands in {self.window}s")
        self._expire(client, now)
        return out

    def observe_probe(self, client: str, targets: list[str]) -> list[str]:
        """Record probes of unknown targets (e.g. 'holding_register:40', 'ns=2;s=PLC.Config')."""
        now = self.clock()
        q = self.probes[client]
        for t in targets:
            self._push(q, now, t)
        distinct = {t for _, t in q}
        out = []
        if len(distinct) > self.max_probes:
            sample = ", ".join(sorted(distinct)[:5])
            out = self._raise(client, "scan", f"{len(distinct)} unknown addresses/nodes probed in "
                                              f"{self.window}s (e.g. {sample})")
        self._expire(client, now)
        return out

    def _expire(self, client: str, now: float) -> None:
        for kind, q in (("burst", self.writes[client]), ("blocked", self.blocked[client]),
                        ("scan", self.probes[client])):
            self._trim(q, now)
            if (client, kind) in self.active and not q:
                self.active.discard((client, kind))

    def _raise(self, client: str, kind: str, msg: str) -> list[str]:
        if (client, kind) in self.active:
            return []
        self.active.add((client, kind))
        return [f"ATTACK ALARM [{kind}] {client}: {msg}"]
