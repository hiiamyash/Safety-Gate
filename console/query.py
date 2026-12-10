"""GQL, the console's search language: a small Splunk-style language compiled to SQLite.

    decision=blocked check=rule tag=pump_* NOT client=gate | stats count by rule
    "outlet closed" OR rule=IL1 | head 20
    kind=write | timechart span=5m count by decision

Search part (before the first `|`):
    field=value   field!=value   (`*` is a wildcard; matching ignores case)
    field>N  field>=N  field<N  field<=N  (numeric fields: id, value, function)
    bare words and "quoted phrases" match client, tag, value, rule, reason
    AND (implicit), OR, NOT, parentheses

Commands after `|`:
    stats count [by f1[, f2]]     count, grouped
    top [N] f   /   rare [N] f    most / least common values, with percentages
    timechart [span=1m] count [by f]
    sort [-]f   head N   table f1 f2 ...   dedup f

Field names are checked against a fixed list and every value is a bound SQL parameter,
so a query can never reach SQL directly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# public field name -> SQL column
FIELDS = {
    "id": "id", "time": "ts", "client": "client", "src": "client", "kind": "kind",
    "function": "function", "fc": "function", "tag": "tag", "value": "value",
    "decision": "decision", "check": "check_", "rule": "rule_id", "reason": "reason",
    "hash": "hash", "protocol": "protocol",
}
NUMERIC = {"id", "function", "value", "time"}
TEXT_SEARCH = ("client", "tag", "value", "rule_id", "reason")
DISPLAY = ["id", "time", "client", "protocol", "kind", "function", "tag", "value", "decision",
           "check", "rule", "reason"]
# protocol is derived from the client id
PROTOCOL_SQL = "(CASE WHEN client LIKE 'opcua:%' THEN 'opcua' WHEN client='gate' THEN 'gate' ELSE 'modbus' END)"
# value is stored as text ("[40]" from Modbus, "{'pump_speed': 50}" from OPC UA); numeric
# comparisons and sorting use the first number in it.
VALUE_NUM_SQL = "CAST(TRIM(value, '[]{}'' :_abcdefghijklmnopqrstuvwxyz') AS REAL)"
SPANS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
MAX_ROWS = 10_000


class QueryError(ValueError):
    def __init__(self, msg: str, pos: int | None = None):
        super().__init__(msg)
        self.pos = pos


@dataclass
class Compiled:
    where: str
    params: list
    commands: list[tuple[str, dict]] = field(default_factory=list)


# The Modbus front-end logs a write by its address ("holding_register:0"), OPC UA by tag name.
# configure() turns addresses back into tag names so `tag=pump_speed` finds both.
TAG_SQL = "tag"


def configure(tags: dict) -> None:
    """tags: the `tags` mapping of tags.yaml."""
    global TAG_SQL
    pairs = []
    for name, t in (tags or {}).items():
        addr = f"{t.get('table')}:{t.get('address')}"
        if re.fullmatch(r"[\w:.-]+", addr) and re.fullmatch(r"\w+", name):
            pairs.append(f"WHEN '{addr}' THEN '{name}'")
    TAG_SQL = f"(CASE tag {' '.join(pairs)} ELSE tag END)" if pairs else "tag"


def col(name: str) -> str:
    name = name.lower()
    if name not in FIELDS:
        raise QueryError(f"unknown field '{name}'; fields: {', '.join(sorted(set(FIELDS) - {'src', 'fc'}))}")
    c = FIELDS[name]
    return PROTOCOL_SQL if c == "protocol" else TAG_SQL if c == "tag" else c


# ---------------------------------------------------------------- tokenizer

TOKEN = re.compile(r'''
    (?P<ws>\s+)
  | (?P<pipe>\|)
  | (?P<lp>\()
  | (?P<rp>\))
  | (?P<cmp>(?P<f>[A-Za-z_]+)\s*(?P<op>!=|>=|<=|=|>|<)\s*(?P<v>"(?:[^"\\]|\\.)*"|[^\s()|"]+))
  | (?P<str>"(?:[^"\\]|\\.)*")
  | (?P<word>[^\s()|"]+)
''', re.X)


def _unquote(s: str) -> str:
    if len(s) >= 2 and s[0] == s[-1] == '"':
        return re.sub(r'\\(.)', r'\1', s[1:-1])
    return s


def tokenize(text: str) -> list[tuple[str, object, int]]:
    out, i = [], 0
    while i < len(text):
        m = TOKEN.match(text, i)
        if not m:
            raise QueryError(f"cannot read the query at character {i + 1}: {text[i:i + 12]!r}", i)
        kind = m.lastgroup if m.lastgroup not in ("f", "op", "v") else "cmp"
        if m.group("cmp"):
            out.append(("cmp", (m.group("f"), m.group("op"), _unquote(m.group("v"))), i))
        elif kind == "str":
            out.append(("term", _unquote(m.group("str")), i))
        elif kind == "word":
            w = m.group("word")
            out.append(("kw", w.upper(), i) if w.upper() in ("AND", "OR", "NOT") else ("term", w, i))
        elif kind != "ws":
            out.append((kind, m.group(0), i))
        i = m.end()
    return out


# ---------------------------------------------------------------- search expression

def _like(v: str) -> str:
    v = v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return v.replace("*", "%")


class _Parser:
    def __init__(self, toks):
        self.t, self.i, self.params = toks, 0, []

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None, None)

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def parse(self) -> str:
        if not self.t:
            return "1=1"
        sql = self.or_()
        if self.i < len(self.t):
            _, v, pos = self.peek()
            raise QueryError(f"unexpected {v!r}", pos)
        return sql

    def or_(self):
        parts = [self.and_()]
        while self.peek()[:2] == ("kw", "OR"):
            self.take()
            parts.append(self.and_())
        return parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")"

    def and_(self):
        parts = [self.not_()]
        while True:
            kind, v, _ = self.peek()
            if (kind, v) == ("kw", "AND"):
                self.take()
                parts.append(self.not_())
            elif kind in ("term", "cmp", "lp") or (kind, v) == ("kw", "NOT"):
                parts.append(self.not_())
            else:
                break
        return parts[0] if len(parts) == 1 else "(" + " AND ".join(parts) + ")"

    def not_(self):
        if self.peek()[:2] == ("kw", "NOT"):
            self.take()
            return f"NOT {self.not_()}"
        return self.atom()

    def atom(self):
        kind, v, pos = self.take()
        if kind == "lp":
            inner = self.or_()
            if self.take()[0] != "rp":
                raise QueryError("missing ')'", pos)
            return f"({inner})"
        if kind == "term":
            like = f"%{_like(v)}%"
            cols = TEXT_SEARCH + ((TAG_SQL,) if TAG_SQL != "tag" else ())
            self.params.extend([like] * len(cols))
            return "(" + " OR ".join(f"COALESCE({c},'') LIKE ? ESCAPE '\\'" for c in cols) + ")"
        if kind == "cmp":
            f, op, val = v
            c = col(f)
            fname = f.lower()
            if op in (">", ">=", "<", "<="):
                if fname not in NUMERIC:
                    raise QueryError(f"'{op}' needs a numeric field (id, value, function)", pos)
                try:
                    num = float(val)
                except ValueError:
                    raise QueryError(f"'{val}' is not a number", pos) from None
                self.params.append(num)
                expr = VALUE_NUM_SQL if fname == "value" else f"CAST({c} AS REAL)"
                return f"{expr} {op} ?"
            neg = op == "!="
            if val in ("", "null", "NULL"):
                return f"COALESCE({c},'') {'!=' if neg else '='} ''"
            if "*" in val:
                self.params.append(_like(val))
                expr = f"COALESCE({c},'') LIKE ? ESCAPE '\\'"
            else:
                self.params.append(val)
                expr = f"LOWER(COALESCE({c},'')) = LOWER(?)"
            return f"NOT {expr}" if neg else expr
        if kind is None:
            raise QueryError("the query ends too early")
        raise QueryError(f"unexpected {v!r}", pos)


# ---------------------------------------------------------------- commands

def _fields_list(words: list[str]) -> list[str]:
    out = []
    for w in words:
        for f in w.split(","):
            if f:
                col(f)
                out.append(f.lower())
    return out


def parse_command(text: str) -> tuple[str, dict]:
    words = text.split()
    if not words:
        raise QueryError("empty command after '|'")
    name, args = words[0].lower(), words[1:]
    if name == "stats":
        if not args or args[0].lower() != "count":
            raise QueryError("stats supports: stats count [by field, ...]")
        by = _fields_list(args[2:]) if len(args) > 1 and args[1].lower() == "by" else []
        if len(args) > 1 and args[1].lower() != "by":
            raise QueryError("expected 'by' after 'stats count'")
        return "stats", {"by": by}
    if name in ("top", "rare"):
        n = 10
        if args and args[0].isdigit():
            n, args = int(args[0]), args[1:]
        rest = [a for a in args if not a.startswith("limit=")]
        for a in args:
            if a.startswith("limit="):
                n = int(a.split("=", 1)[1])
        if len(rest) != 1:
            raise QueryError(f"{name} needs exactly one field: {name} [N] field")
        return name, {"field": _fields_list(rest)[0], "n": min(n, 1000)}
    if name == "timechart":
        span = 60
        rest = []
        for a in args:
            if a.startswith("span="):
                m = re.fullmatch(r"(\d+)([smhd])", a[5:])
                if not m:
                    raise QueryError("span looks like span=30s, span=5m, span=1h")
                span = int(m.group(1)) * SPANS[m.group(2)]
            else:
                rest.append(a)
        if not rest or rest[0].lower() != "count":
            raise QueryError("timechart supports: timechart [span=1m] count [by field]")
        by = _fields_list(rest[2:])[:1] if len(rest) > 2 and rest[1].lower() == "by" else []
        return "timechart", {"span": max(1, span), "by": by[0] if by else None}
    if name == "head":
        if len(args) != 1 or not args[0].isdigit():
            raise QueryError("head N")
        return "head", {"n": min(int(args[0]), MAX_ROWS)}
    if name == "sort":
        if len(args) != 1:
            raise QueryError("sort [-]field")
        f = args[0]
        desc = f.startswith("-")
        return "sort", {"field": _fields_list([f.lstrip("+-")])[0], "desc": desc}
    if name in ("table", "fields"):
        return "table", {"fields": _fields_list(args) or DISPLAY}
    if name == "dedup":
        return "dedup", {"fields": _fields_list(args)}
    raise QueryError(f"unknown command '{name}'; commands: stats, top, rare, timechart, sort, head, table, dedup")


def split_pipes(text: str) -> list[str]:
    parts, cur, q = [], [], False
    for ch in text:
        if ch == '"':
            q = not q
        if ch == "|" and not q:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def compile_query(text: str) -> Compiled:
    parts = split_pipes(text.strip())
    p = _Parser(tokenize(parts[0]))
    where = p.parse()
    cmds = [parse_command(c) for c in parts[1:]]
    return Compiled(where, p.params, cmds)


# ---------------------------------------------------------------- run

def run(db, text: str, earliest: float | None, latest: float | None, *, offset: int = 0,
        limit: int = 100, buckets: int = 60) -> dict:
    """Run a query on an open (read-only) connection. Returns a dict the UI renders."""
    c = compile_query(text)
    where, params = c.where, list(c.params)
    if earliest is not None:
        where += " AND ts >= ?"
        params.append(earliest)
    if latest is not None:
        where += " AND ts <= ?"
        params.append(latest)
    base = f"FROM events WHERE {where}"
    total = db.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]

    # timeline histogram over the matched events, stacked by decision
    t0, t1 = db.execute(f"SELECT MIN(ts), MAX(ts) {base}", params).fetchone()
    lo = earliest if earliest is not None else t0
    hi = latest if latest is not None else t1
    timeline = {"span": None, "start": lo, "rows": []}
    if total and lo is not None and hi is not None:
        span = nice_span(max(hi - lo, 1) / buckets)
        start = (lo // span) * span
        rows = db.execute(f"SELECT CAST((ts - ?) / ? AS INTEGER) AS b, decision, COUNT(*) {base} "
                          f"GROUP BY b, decision ORDER BY b", [start, span] + params).fetchall()
        timeline = {"span": span, "start": start, "end": hi,
                    "rows": [{"t": start + b * span, "decision": d, "n": n} for b, d, n in rows]}

    sel = ", ".join(f'{col(f)} AS "{f}"' for f in DISPLAY if f != "time") + ', ts AS "time"'
    order, dedup, table_fields, head = "id DESC", None, None, None
    agg = None
    for name, a in c.commands:
        if name in ("stats", "top", "rare", "timechart"):
            agg = (name, a)
        elif name == "sort":
            key = VALUE_NUM_SQL if a["field"] == "value" else col(a["field"])
            order = f"{key} {'DESC' if a['desc'] else 'ASC'}"
            if agg:
                agg = (agg[0], {**agg[1], "sort": a})
        elif name == "head":
            head = a["n"]
        elif name == "table":
            table_fields = a["fields"]
        elif name == "dedup":
            dedup = a["fields"]

    if agg:
        result = _aggregate(db, base, params, *agg, head=head)
        result.update(total=total, timeline=timeline, query=text)
        return result

    sql_params = list(params)
    inner = f"SELECT {sel} {base}"
    if dedup:
        cols = ", ".join(col(f) for f in dedup)
        inner = f"SELECT {sel} FROM events WHERE id IN (SELECT MAX(id) {base} GROUP BY {cols})"
        sql_params = list(params)
    matched = total if not dedup else db.execute(f"SELECT COUNT(*) FROM ({inner})", sql_params).fetchone()[0]
    if head is not None:
        matched = min(matched, head)
        limit = max(0, min(limit, head - offset))
    rows = db.execute(f"{inner} ORDER BY {order} LIMIT ? OFFSET ?", sql_params + [limit, offset]).fetchall()
    names = [n for n in DISPLAY if n != "time"] + ["time"]
    events = [dict(zip(names, r)) for r in rows]
    fields_out = table_fields or DISPLAY
    return {"type": "events", "query": text, "total": total, "matched": matched, "offset": offset,
            "events": events, "columns": fields_out, "timeline": timeline,
            "field_summary": field_summary(db, base, params)}


def _aggregate(db, base, params, name, a, head=None) -> dict:
    limit = min(head or MAX_ROWS, MAX_ROWS)
    if name == "stats":
        by = a["by"]
        if not by:
            n = db.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0]
            return {"type": "table", "columns": ["count"], "rows": [[n]]}
        cols = ", ".join(col(f) for f in by)
        order = "count DESC"
        if a.get("sort"):
            s = a["sort"]
            order = ("count" if s["field"] == "count" else col(s["field"])) + (" DESC" if s["desc"] else " ASC")
        rows = db.execute(f"SELECT {cols}, COUNT(*) AS count {base} GROUP BY {cols} ORDER BY {order} LIMIT ?",
                          params + [limit]).fetchall()
        return {"type": "table", "columns": by + ["count"], "rows": [list(r) for r in rows], "chart": "bar"}
    if name in ("top", "rare"):
        c = col(a["field"])
        total = db.execute(f"SELECT COUNT(*) {base}", params).fetchone()[0] or 1
        direction = "DESC" if name == "top" else "ASC"
        rows = db.execute(f"SELECT {c}, COUNT(*) AS n {base} GROUP BY {c} ORDER BY n {direction} LIMIT ?",
                          params + [min(a["n"], limit)]).fetchall()
        return {"type": "table", "columns": [a["field"], "count", "percent"],
                "rows": [[v, n, round(100 * n / total, 2)] for v, n in rows], "chart": "bar"}
    if name == "timechart":
        span = a["span"]
        t0 = db.execute(f"SELECT MIN(ts) {base}", params).fetchone()[0]
        if t0 is None:
            return {"type": "timechart", "span": span, "series": [], "points": []}
        start = (t0 // span) * span
        by = a["by"]
        if by:
            c = col(by)
            rows = db.execute(f"SELECT CAST((ts - ?) / ? AS INTEGER) AS b, COALESCE({c}, '(none)'), COUNT(*) {base} "
                              f"GROUP BY b, 2 ORDER BY b", [start, span] + params).fetchall()
        else:
            rows = db.execute(f"SELECT CAST((ts - ?) / ? AS INTEGER) AS b, 'count', COUNT(*) {base} "
                              f"GROUP BY b ORDER BY b", [start, span] + params).fetchall()
        totals: dict = {}
        for _, s, n in rows:
            totals[s] = totals.get(s, 0) + n
        series = sorted(totals, key=lambda s: -totals[s])
        return {"type": "timechart", "span": span, "by": by, "series": series,
                "points": [{"t": start + b * span, "series": s, "n": n} for b, s, n in rows]}
    raise QueryError(name)


def field_summary(db, base, params, top: int = 8) -> dict:
    out = {}
    for f in ("decision", "kind", "check", "rule", "tag", "client", "protocol", "function"):
        c = col(f)
        rows = db.execute(f"SELECT {c}, COUNT(*) AS n {base} GROUP BY {c} ORDER BY n DESC LIMIT ?",
                          params + [top + 1]).fetchall()
        rows = [(v, n) for v, n in rows if v not in (None, "")]
        distinct = db.execute(f"SELECT COUNT(DISTINCT {c}) {base}", params).fetchone()[0]
        if rows:
            out[f] = {"distinct": distinct, "values": [[v, n] for v, n in rows[:top]]}
    return out


def nice_span(raw: float) -> int:
    for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400):
        if s >= raw:
            return s
    return int(86400 * (raw // 86400 + 1))
