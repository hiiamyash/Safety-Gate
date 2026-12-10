"""Rule engine: Checks 1 and 3 of build-plan.md Section 3a.

* Check 3 (command type): writes to unknown addresses or read-only tags are always
  blocked (deny by default); tags listed in approval_required are flagged for a human.
* Check 1 (rules): min/max, rate of change and interlocks from config/rules.yaml.

Check 2 (simulate before acting) lives in gate.model; Check 4 (human approval) in
gate.approval. The engine contains no AI: every decision is a fixed, testable rule.
"""
from __future__ import annotations

import ast
import operator
import time
from dataclasses import dataclass, field

from gate.config import TagMap


@dataclass
class Decision:
    allowed: bool
    check: str = ""            # "type" | "rule" | "model" | "approval" | ""
    rule_id: str = ""
    reason: str = ""
    needs_approval: bool = False
    needs_simulation: bool = False
    changes: dict[str, int] = field(default_factory=dict)
    bypassed: str = ""         # protection OFF: what the Gate would have blocked, else empty

    @classmethod
    def block(cls, check: str, rule_id: str, reason: str) -> Decision:
        return cls(False, check, rule_id, reason)


# --- interlock expressions ------------------------------------------------
_CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
        ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}


class ExprError(ValueError):
    pass


def compile_expr(text: str, allowed_names: set[str]) -> ast.Expression:
    """Parse an interlock expression, allowing only names, numbers, comparisons,
    and/or/not. Rejects everything else (no calls, attributes or subscripts)."""
    tree = ast.parse(text, mode="eval")
    for node in ast.walk(tree):
        if isinstance(node, (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not,
                             ast.Compare, ast.Load)) or type(node) in _CMP:
            continue
        if isinstance(node, ast.Name):
            if node.id not in allowed_names:
                raise ExprError(f"unknown tag '{node.id}' in interlock")
            continue
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
                and not isinstance(node.value, bool):
            continue
        raise ExprError(f"disallowed syntax in interlock: {type(node).__name__}")
    return tree


def eval_expr(tree: ast.AST, env: dict[str, float]) -> bool:
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.BoolOp):
            vals = (ev(v) for v in n.values)
            return all(vals) if isinstance(n.op, ast.And) else any(vals)
        if isinstance(n, ast.UnaryOp):
            return not ev(n.operand)
        if isinstance(n, ast.Compare):
            left = ev(n.left)
            for op, comp in zip(n.ops, n.comparators):
                right = ev(comp)
                if not _CMP[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(n, ast.Name):
            return env[n.id]
        if isinstance(n, ast.Constant):
            return n.value
        raise ExprError(type(n).__name__)
    return bool(ev(tree))


# --- engine ----------------------------------------------------------------
class RuleEngine:
    def __init__(self, tags: TagMap, rules: dict, clock=time.monotonic):
        self.tags = tags
        self.tag_rules: dict[str, dict] = rules.get("tags", {}) or {}
        self.approval = set(rules.get("approval_required", []) or [])
        self.simulate = set(rules.get("simulate_before_write", []) or [])
        names = set(tags.names())
        self.interlocks = []
        for il in rules.get("interlocks", []) or []:
            self.interlocks.append((il["id"], compile_expr(il["deny"], names), il.get("reason", il["deny"])))
        for name in list(self.tag_rules) + list(self.approval) + list(self.simulate):
            if name not in names:
                raise ValueError(f"rules.yaml refers to unknown tag '{name}'")
        self.clock = clock
        self.history: dict[str, list[tuple[float, int]]] = {}

    def evaluate(self, items: list[tuple[str, int, int]], state: dict[str, int]) -> Decision:
        """items: decoded (table, address, value) writes; state: latest plant values."""
        changes: dict[str, int] = {}
        # Check 3: command type / deny by default
        for table, addr, value in items:
            tag = self.tags.lookup(table, addr)
            if tag is None:
                return Decision.block("type", "DENY-DEFAULT", f"write to unmapped {table} {addr}")
            if tag.access != "write":
                return Decision.block("type", "READ-ONLY", f"write to read-only tag {tag.name}")
            changes[tag.name] = value

        # Check 1: per-tag limits
        now = self.clock()
        for name, value in changes.items():
            r = self.tag_rules.get(name)
            if not r:
                continue
            rid = r.get("id", name)
            if "min" in r and value < r["min"]:
                return Decision.block("rule", rid, f"{name}={value} below min {r['min']}")
            if "max" in r and value > r["max"]:
                return Decision.block("rule", rid, f"{name}={value} above max {r['max']}")
            if "max_rate_per_min" in r:
                worst = self._rate_worst(name, state.get(name), value, now)
                if abs(value - worst) > r["max_rate_per_min"]:
                    return Decision.block("rule", rid,
                                          f"{name} change {worst}->{value} exceeds {r['max_rate_per_min']}/min")

        # Check 1: interlocks on the state as it would be after the write
        proposed = {**state, **changes}
        for il_id, tree, reason in self.interlocks:
            try:
                if eval_expr(tree, proposed):
                    return Decision.block("rule", il_id, reason)
            except KeyError as exc:
                return Decision.block("rule", il_id, f"plant state unknown for {exc}; failing closed")

        return Decision(True, changes=changes,
                        needs_approval=any(n in self.approval for n in changes),
                        needs_simulation=any(n in self.simulate for n in changes))

    def _rate_worst(self, name: str, current: int | None, value: int, now: float) -> int:
        """Sliding-window rate check: return the value seen in the last 60 s (or the value
        in force at the window start) that is furthest from the proposed value.

        History holds both accepted writes (commit) and plant values observed at decision
        time, so changes made outside the Gate (local panel, another master) still count.
        """
        hist = self.history.setdefault(name, [])
        if current is not None and (not hist or hist[-1][1] != current):
            hist.append((now, current))          # observed plant value
        self._trim(hist, now)
        window = [v for t, v in hist if t > now - 60]
        before = [v for t, v in hist if t <= now - 60]
        candidates = window + before[-1:] or [value]
        return max(candidates, key=lambda v: abs(value - v))

    @staticmethod
    def _trim(hist: list[tuple[float, int]], now: float) -> None:
        """Keep the newest entry older than the window plus everything inside it."""
        cut = [i for i, (t, _) in enumerate(hist) if t <= now - 60]
        if len(cut) > 1:
            del hist[:cut[-1]]

    def observe(self, values: dict[str, int]) -> None:
        """Record plant values from the Gate's poller for rate limits.

        Without this, a change made outside the Gate (local panel, another master, a lab reset)
        would only be seen at the next write decision, and the window would keep treating the
        old value as the one in force: a legitimate small step would then look like a jump.
        """
        now = self.clock()
        for name, value in values.items():
            if name in self.tag_rules and "max_rate_per_min" in self.tag_rules[name]:
                hist = self.history.setdefault(name, [])
                if not hist or hist[-1][1] != value:
                    hist.append((now, value))
                    self._trim(hist, now)

    def commit(self, changes: dict[str, int]) -> None:
        """Record accepted writes (after the PLC confirmed them) for rate limits."""
        now = self.clock()
        for name, value in changes.items():
            if name in self.tag_rules and "max_rate_per_min" in self.tag_rules[name]:
                hist = self.history.setdefault(name, [])
                hist.append((now, value))
                self._trim(hist, now)
