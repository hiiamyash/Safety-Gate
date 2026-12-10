"""Console accounts: who may sign in, and what they may do.

Roles
  viewer    read everything (dashboards, plant, audit log, arena), change nothing
  operator  also: answer approvals, run arena rounds, switch protection, add operator rules

Passwords are stored as PBKDF2-SHA256 hashes (salted, 310,000 iterations) in a JSON file,
by default data/console_users.json (mode 600). Manage accounts from the command line:

    .venv/bin/python -m console.users add alice --role operator     # asks for a password
    .venv/bin/python -m console.users passwd alice
    .venv/bin/python -m console.users list
    .venv/bin/python -m console.users remove alice

On first start with no accounts file the console creates one account, "operator", with a
random password written to data/console_initial_password.txt (mode 600). Sign in with it,
then create named accounts and delete that file.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import tempfile
from pathlib import Path

ROLES = ("viewer", "operator")

# Signed-in sessions and failed sign-ins live here, in one imported module. (console.server runs
# as __main__, so state kept there would exist twice: once for it and once for console.arena.)
SESSIONS: dict[str, dict] = {}          # session id -> {"user", "role", "expires"}
FAILS: dict = {}                        # client address -> deque of failure times
ITERATIONS = 310_000
NAME_RE = re.compile(r"[A-Za-z0-9._-]{2,40}")
MIN_PASSWORD = 10


def _hash(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)


class Users:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8")).get("users", {})
        except FileNotFoundError:
            return {}

    def _save(self, users: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".users.", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"users": users}, f, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def exists(self) -> bool:
        return self.path.exists()

    def names(self) -> list[tuple[str, str]]:
        return sorted((n, u["role"]) for n, u in self._load().items())

    def set(self, name: str, password: str, role: str) -> None:
        if not NAME_RE.fullmatch(name):
            raise ValueError("user names are 2-40 letters, digits, dot, dash or underscore")
        if role not in ROLES:
            raise ValueError(f"role must be one of {', '.join(ROLES)}")
        if len(password) < MIN_PASSWORD:
            raise ValueError(f"passwords need at least {MIN_PASSWORD} characters")
        users = self._load()
        salt = secrets.token_bytes(16)
        users[name] = {"role": role, "salt": salt.hex(), "iterations": ITERATIONS,
                       "hash": _hash(password, salt, ITERATIONS).hex()}
        self._save(users)

    def remove(self, name: str) -> bool:
        users = self._load()
        if users.pop(name, None) is None:
            return False
        self._save(users)
        return True

    def check(self, name: str, password: str) -> str | None:
        """The user's role if the password is right, else None. Same cost for unknown users."""
        u = self._load().get(name)
        if u is None:
            _hash(password, b"\0" * 16, ITERATIONS)   # do the work anyway: no timing hint
            return None
        got = _hash(password, bytes.fromhex(u["salt"]), int(u["iterations"]))
        return u["role"] if hmac.compare_digest(got.hex(), u["hash"]) else None

    def bootstrap(self, password_file: Path) -> bool:
        """First start: create 'operator' with a random password. True if it did."""
        if self.exists():
            return False
        pw = secrets.token_urlsafe(12)
        self.set("operator", pw, "operator")
        password_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(password_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(f"user: operator\npassword: {pw}\n")
        return True


def main() -> None:
    ap = argparse.ArgumentParser(description="Manage Safety Gate console accounts")
    ap.add_argument("--file", default="data/console_users.json")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="add or replace an account")
    a.add_argument("name")
    a.add_argument("--role", choices=ROLES, default="viewer")
    p = sub.add_parser("passwd", help="change a password")
    p.add_argument("name")
    r = sub.add_parser("remove", help="delete an account")
    r.add_argument("name")
    sub.add_parser("list", help="list accounts")
    args = ap.parse_args()
    users = Users(Path(args.file))
    try:
        if args.cmd == "list":
            for n, role in users.names():
                print(f"{n:24} {role}")
        elif args.cmd == "remove":
            print("removed" if users.remove(args.name) else "no such user")
        else:
            role = args.role if args.cmd == "add" else dict(users.names()).get(args.name)
            if role is None:
                sys.exit("no such user")
            pw = getpass.getpass(f"password for {args.name}: ")
            if pw != getpass.getpass("again: "):
                sys.exit("passwords differ")
            users.set(args.name, pw, role)
            print(f"{args.name} ({role}) saved in {args.file}")
    except ValueError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
