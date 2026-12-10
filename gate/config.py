"""Config loading: environment file, tag map and rule file."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_yaml(path: str | Path) -> dict:
    p = Path(path)
    if not p.is_absolute():
        p = ROOT / p
    with p.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@dataclass(frozen=True)
class Tag:
    name: str
    table: str        # coil | discrete_input | holding_register | input_register
    address: int
    access: str       # read | write
    opcua_node: str = ""
    unit: str = ""
    description: str = ""


class TagMap:
    """The shared tag map (build-plan.md Section 3). Same file for sim and real."""

    def __init__(self, tags: dict[str, Tag]):
        self.by_name = tags
        self.by_addr = {(t.table, t.address): t for t in tags.values()}

    @classmethod
    def load(cls, path: str | Path) -> TagMap:
        raw = load_yaml(path)["tags"]
        return cls({n: Tag(name=n, **spec) for n, spec in raw.items()})

    def __getitem__(self, name: str) -> Tag:
        return self.by_name[name]

    def lookup(self, table: str, address: int) -> Tag | None:
        return self.by_addr.get((table, address))

    def names(self) -> list[str]:
        return list(self.by_name)
