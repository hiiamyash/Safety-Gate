"""Runtime operator controls: the protection switch and operator-added rules.

Both live in one small JSON file next to the audit log (default data/gate_control.json).
The console writes it (operator token required); the Gate re-reads it when it changes and
records every change in the hash-chained audit log.

    {"mode": "enforce" | "monitor",
     "rules": {"tags": {...}, "interlocks": [...], "approval_required": [...]},
     "by": "operator name", "ts": 1796864313.5}

mode "monitor" is the lab's "Gate OFF" switch: every check still runs and is logged, but
commands that would be blocked are passed to the PLC and recorded as "bypassed". It exists
to show what the Gate prevents; a real deployment would keep it disabled.

Operator rules can only make the Gate STRICTER than config/rules.yaml: a tag limit can be
narrowed (higher min, lower max, lower rate), and interlocks and approval requirements can
be added. Nothing an operator adds here can loosen an engineering rule. A file that cannot
be read or validated is ignored as a whole (with an audit event) and the Gate keeps
enforcing its engineering rules: it fails closed.
"""
from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import time
from pathlib import Path

from gate.config import TagMap
from gate.rules.engine import ExprError, compile_expr

MODES = ("enforce", "monitor")
LIMIT_KEYS = ("min", "max", "max_rate_per_min")
ID_RE = re.compile(r"OP-[A-Z0-9-]{1,20}")


class ControlError(ValueError):
    pass


def empty() -> dict:
    return {"mode": "enforce", "rules": {"tags": {}, "interlocks": [], "approval_required": []}, "by": "", "ts": 0}


def validate(data: dict, tags: TagMap) -> dict:
    """Return a normalised copy of a control document, or raise ControlError."""
    if not isinstance(data, dict):
        raise ControlError("control file must be a JSON object")
    mode = data.get("mode", "enforce")
    if mode not in MODES:
        raise ControlError(f"mode must be one of {', '.join(MODES)}")
    rules = data.get("rules") or {}
    names = set(tags.names())
    out_tags: dict[str, dict] = {}
    for name, lim in (rules.get("tags") or {}).items():
        if name not in names:
            raise ControlError(f"unknown tag '{name}'")
        if tags[name].access != "write":
            raise ControlError(f"'{name}' is read-only; limits apply to writable tags")
        if not isinstance(lim, dict) or not lim or set(lim) - set(LIMIT_KEYS):
            raise ControlError(f"limits for '{name}' may only set {', '.join(LIMIT_KEYS)}")
        clean = {}
        for k, v in lim.items():
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 65535:
                raise ControlError(f"{name}.{k} must be an integer 0-65535")
            clean[k] = v
        if "min" in clean and "max" in clean and clean["min"] > clean["max"]:
            raise ControlError(f"{name}: min is above max")
        out_tags[name] = clean
    out_il = []
    seen = set()
    for il in rules.get("interlocks") or []:
        if not isinstance(il, dict) or not ID_RE.fullmatch(str(il.get("id", ""))):
            raise ControlError("operator interlock ids look like OP-1")
        if il["id"] in seen:
            raise ControlError(f"duplicate interlock id {il['id']}")
        seen.add(il["id"])
        deny = str(il.get("deny", ""))
        if not deny or len(deny) > 300:
            raise ControlError("an interlock needs a deny condition (at most 300 characters)")
        try:
            compile_expr(deny, names)
        except ExprError as e:
            raise ControlError(f"{il['id']}: {e}") from None
        out_il.append({"id": il["id"], "deny": deny, "reason": str(il.get("reason") or deny)[:200]})
    appr = []
    for name in rules.get("approval_required") or []:
        if name not in names or tags[name].access != "write":
            raise ControlError(f"approval can only be required for a writable tag, not '{name}'")
        if name not in appr:
            appr.append(name)
    return {"mode": mode, "rules": {"tags": out_tags, "interlocks": out_il, "approval_required": appr},
            "by": str(data.get("by", ""))[:60], "ts": float(data.get("ts") or 0)}


def merge(base: dict, extra: dict) -> dict:
    """Engineering rules plus operator rules; the result is never looser than `base`."""
    out = copy.deepcopy(base)
    tag_rules = out.setdefault("tags", {})
    for name, lim in extra.get("tags", {}).items():
        r = tag_rules.setdefault(name, {"id": f"OP-{name}"})
        if "min" in lim:
            r["min"] = max(lim["min"], r.get("min", lim["min"]))
        if "max" in lim:
            r["max"] = min(lim["max"], r.get("max", lim["max"]))
        if "max_rate_per_min" in lim:
            r["max_rate_per_min"] = min(lim["max_rate_per_min"], r.get("max_rate_per_min", lim["max_rate_per_min"]))
        r["operator"] = True
    out["interlocks"] = list(out.get("interlocks") or []) + [{**il, "operator": True} for il in extra.get("interlocks", [])]
    appr = list(out.get("approval_required") or [])
    out["approval_required"] = appr + [n for n in extra.get("approval_required", []) if n not in appr]
    return out


def describe_changes(old: dict, new: dict) -> list[str]:
    msgs = []
    if old["mode"] != new["mode"]:
        msgs.append("PROTECTION OFF (monitor only: unsafe commands are passed and logged)"
                    if new["mode"] == "monitor" else "PROTECTION ON (enforcing)")
    if old["rules"] != new["rules"]:
        r = new["rules"]
        msgs.append(f"operator rules now: {len(r['tags'])} tightened limit(s), {len(r['interlocks'])} interlock(s), "
                    f"{len(r['approval_required'])} extra approval(s)")
    return msgs


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write(path: Path, data: dict) -> None:
    """Atomic replace, so the Gate never reads half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".gate_control.", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def path_for(cfg: dict, root: Path) -> Path:
    """Where a config's control file lives: gate.control_file, else next to the audit log."""
    g = cfg["gate"]
    rel = g.get("control_file") or str(Path(g["audit_db"]).parent / "gate_control.json")
    return root / rel


def current_mode(cfg: dict, root: Path) -> str:
    """'enforce' or 'monitor', as the Gate will read it ('enforce' if the file is missing or bad)."""
    path = path_for(cfg, root)
    if not path.exists():
        return "enforce"
    try:
        mode = read(path).get("mode")
    except (OSError, ValueError, AttributeError):
        return "enforce"
    return mode if mode in MODES else "enforce"


class Control:
    """The Gate's view of the control file, re-read when its modification time changes."""

    def __init__(self, path: Path | None, tags: TagMap, min_interval: float = 0.25):
        self.path = path
        self.tags = tags
        self.state = empty()
        self.error = ""
        self._mtime: float | None = None
        self._checked = 0.0
        self.min_interval = min_interval

    def refresh(self) -> list[str] | None:
        """None if nothing changed; else the change messages (or an error message) to audit."""
        if self.path is None:
            return None
        now = time.monotonic()
        if now - self._checked < self.min_interval:
            return None
        self._checked = now
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            mtime = None
        if mtime == self._mtime:
            return None
        self._mtime = mtime
        if mtime is None:
            new = empty()
        else:
            try:
                new = validate(read(self.path), self.tags)
            except (OSError, ValueError) as e:   # JSONDecodeError and ControlError are ValueErrors
                self.error = str(e)
                old, self.state = self.state, {**empty(), "by": "", "ts": time.time()}
                return [f"control file rejected ({e}); enforcing engineering rules only"] \
                    if old != self.state else [f"control file rejected ({e})"]
        self.error = ""
        msgs = describe_changes(self.state, new)
        self.state = new
        return [f"{m}, set by {new['by'] or 'unknown'}" for m in msgs] or None

    @property
    def monitor(self) -> bool:
        return self.state["mode"] == "monitor"
