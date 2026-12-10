"""Answer Gate approval requests from a terminal (lab use; the Telegram bot is T3.2).

    .venv/bin/python -m gate.approval.cli list
    .venv/bin/python -m gate.approval.cli watch            # prompt for each new request
    .venv/bin/python -m gate.approval.cli approve 7 --by alice
    .venv/bin/python -m gate.approval.cli deny 7 --by alice --note "not during the night shift"
"""
from __future__ import annotations

import argparse
import getpass
import time

from gate.approval.queue import Approval, ApprovalQueue
from gate.config import ROOT, load_yaml


def show(a: Approval) -> str:
    left = max(0, a.expires - time.time())
    changes = ", ".join(f"{k} -> {v}" for k, v in a.changes.items())
    now = ", ".join(f"{k}={a.current.get(k)}" for k in a.changes)
    return (f"#{a.id} [{a.status}] {a.client} wants {changes} (now {now})\n"
            f"     model: {a.prediction or '-'}\n"
            f"     {'expires in %.0f s' % left if a.status == 'pending' else 'by %s' % (a.decided_by or '-')}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Answer Safety Gate approval requests")
    ap.add_argument("action", choices=["list", "recent", "watch", "approve", "deny"])
    ap.add_argument("id", nargs="?", type=int)
    ap.add_argument("--by", default=getpass.getuser())
    ap.add_argument("--note", default="")
    ap.add_argument("--config", default="config/sim.yaml")
    args = ap.parse_args()
    cfg = load_yaml(args.config)
    q = ApprovalQueue(ROOT / cfg["gate"].get("approvals_db", "data/approvals.sqlite"))

    if args.action in ("list", "recent"):
        items = q.pending() if args.action == "list" else q.recent()
        print("\n".join(show(a) for a in items) or "no pending requests")
    elif args.action in ("approve", "deny"):
        if args.id is None:
            raise SystemExit("give the request id, e.g. approve 7")
        ok = q.decide(args.id, args.action == "approve", args.by, args.note)
        print(f"#{args.id} {args.action}d" if ok else f"#{args.id}: not pending (unknown, answered or expired)")
        raise SystemExit(0 if ok else 1)
    else:
        seen: set[int] = set()
        print("watching for approval requests (Ctrl+C to stop)")
        try:
            while True:
                for a in q.pending():
                    if a.id in seen:
                        continue
                    seen.add(a.id)
                    print(show(a))
                    ans = input("     approve? [y/N] ").strip().lower()
                    ok = q.decide(a.id, ans == "y", args.by)
                    print(f"     {'approved' if ans == 'y' else 'denied'}" if ok else "     too late: expired")
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
