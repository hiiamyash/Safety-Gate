"""Start the Safety Gate: python -m gate.main --config config/sim.yaml"""
from __future__ import annotations

import argparse
import asyncio
import logging

from gate.audit.log import AuditLog
from gate.config import ROOT, TagMap, load_yaml
from gate.control import path_for
from gate.proxy.modbus_proxy import SafetyGate
from gate.runtime import run_service


def build_gate(config_path: str, approver_kind: str | None = None) -> tuple[SafetyGate, dict]:
    cfg = load_yaml(config_path)
    tags = TagMap.load(cfg["tag_map"])
    rules = load_yaml(cfg["rules"])
    g = cfg["gate"]
    audit = AuditLog(ROOT / g["audit_db"])
    timeout = g.get("approval_timeout_s", 60)
    approver = None                                    # SafetyGate default: DenyApprover
    kind = approver_kind or g.get("approver", "deny")
    if kind == "lab-approve":
        # Experiments only: stands in for an operator who approves every request, so normal
        # tasks that need approval can be measured. Rules and the model still apply.
        from gate.approval.base import StaticApprover
        logging.warning("LAB MODE: every approval request is approved automatically")
        approver = StaticApprover(True)
    elif kind == "queue":
        from gate.approval.queue import ApprovalQueue, QueueApprover
        approver = QueueApprover(ApprovalQueue(ROOT / g.get("approvals_db", "data/approvals.sqlite")), timeout)
    gate = SafetyGate(tags, rules, cfg["physics"], (cfg["plant"]["host"], cfg["plant"]["port"]), audit,
                      approver=approver, poll_interval=g.get("poll_interval_s", 0.5),
                      approval_timeout=timeout, control_path=path_for(cfg, ROOT))
    gate.sync_control()   # start in the mode the control file says, and audit it
    return gate, cfg


def main() -> None:
    ap = argparse.ArgumentParser(description="Safety Gate (Modbus/TCP and OPC UA)")
    ap.add_argument("--config", default="config/sim.yaml")
    ap.add_argument("--verify-audit", action="store_true", help="check the audit hash chain and exit")
    ap.add_argument("--approver", choices=["deny", "queue", "lab-approve"],
                    help="override gate.approver: queue lets a human answer via python -m gate.approval.cli")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("asyncua").setLevel(logging.WARNING)   # ~1,000 INFO lines at start-up otherwise
    from gate.rules.check import check_config
    report = check_config(args.config)
    for w in report.warnings:
        logging.warning("rules: %s", w)
    if not report.ok:
        for e in report.errors:
            logging.error("rules: %s", e)
        raise SystemExit("rule file has errors; the Gate will not start (python -m gate.rules.check)")
    gate, cfg = build_gate(args.config, args.approver)
    ok, msg = gate.audit.check()
    if args.verify_audit:
        print(("audit log OK: " if ok else "audit log BROKEN: ") + msg)
        raise SystemExit(0 if ok else 1)
    if not ok:
        # Keep protecting the plant, but make the integrity failure loud and permanent.
        logging.critical("AUDIT LOG INTEGRITY FAILURE: %s", msg)
        gate.audit.record("gate", "alarm", "info", reason=f"AUDIT LOG INTEGRITY FAILURE: {msg}")
    run_service(serve(gate, cfg), "gate")


async def serve(gate: SafetyGate, cfg: dict) -> None:
    jobs = [gate.serve(cfg["gate"]["listen_host"], cfg["gate"]["listen_port"])]
    if cfg["gate"].get("opcua_endpoint"):
        from gate.proxy.opcua_frontend import OpcUaFrontend
        jobs.append(OpcUaFrontend(gate, cfg["gate"]["opcua_endpoint"], bind=cfg["gate"].get("opcua_bind")).run())
    await asyncio.gather(*jobs)


if __name__ == "__main__":
    main()
