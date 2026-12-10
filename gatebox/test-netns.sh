#!/bin/bash
# End-to-end test of the Gate box network, without root and without hardware.
#
#   NFT=/path/to/nft gatebox/test-netns.sh
#
# Builds three Linux network namespaces inside an unprivileged user namespace:
#
#   [ai 192.168.50.20] --veth-- eth0 [gatebox: br0 192.168.50.2] eth1 --veth-- [plc 192.168.50.10]
#
# The PLC namespace runs the simulator on port 502 plus stand-in listeners for the
# CODESYS programming port, SSH and web. The gatebox namespace runs the real up.sh and
# the Gate. The ai namespace runs gatebox/check.py against the PLC's own address.
#
# Passes only if: the check passes with the box up; the same check FAILS with the
# firewall removed (so the check really detects a missing Gate); and with the Gate
# process stopped nothing reaches the PLC (fail closed).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
if [ "${IN_NS:-}" != 1 ]; then
    exec unshare --user --map-root-user --net --mount env IN_NS=1 "$0" "$@"
fi
cd "$ROOT"
NFT=${NFT:-nft}
PY=$ROOT/.venv/bin/python
W=$(mktemp -d)
PIDS=()
cleanup() { for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null || true; done; rm -rf "$W"; }
trap cleanup EXIT INT TERM
fail() { echo "NETNS TEST FAILED: $*"; for f in "$W"/*.log; do echo "--- $f"; tail -15 "$f"; done; exit 1; }

ip link set lo up
unshare --net sleep 900 & AI=$!; PIDS+=($AI)
unshare --net sleep 900 & PLC=$!; PIDS+=($PLC)
sleep 0.3
in_ai()  { nsenter -t "$AI" -n "$@"; }
in_plc() { nsenter -t "$PLC" -n "$@"; }

ip link add eth0 type veth peer name ai0;  ip link set ai0 netns "$AI"
ip link add eth1 type veth peer name plc0; ip link set plc0 netns "$PLC"
in_ai  sh -c 'ip link set lo up; ip addr add 192.168.50.20/24 dev ai0; ip link set ai0 up'
in_plc sh -c 'ip link set lo up; ip addr add 192.168.50.10/24 dev plc0; ip link set plc0 up'

# configs for this test: PLC on 0.0.0.0:502, Gate redirect target 0.0.0.0:5502 / 4840
"$PY" - "$W" <<'EOF'
import sys, yaml
w = sys.argv[1]
cfg = yaml.safe_load(open("config/sim.yaml"))
plc = dict(cfg); plc["plant"] = dict(cfg["plant"], host="0.0.0.0", port=502, lab_port=None)
yaml.safe_dump(plc, open(f"{w}/plc.yaml", "w"))
gate = dict(cfg); gate["plant"] = dict(cfg["plant"], host="192.168.50.10", port=502, lab_port=None)
gate["gate"] = dict(cfg["gate"], listen_host="0.0.0.0", listen_port=5502,
                    opcua_endpoint="opc.tcp://192.168.50.10:4840/", opcua_bind="0.0.0.0:4840",
                    audit_db=f"{w}/audit.sqlite", approvals_db=f"{w}/approvals.sqlite", approver="deny")
yaml.safe_dump(gate, open(f"{w}/gate.yaml", "w"))
EOF

# background jobs call nsenter directly (not via a shell function) so $! is the real process
nsenter -t "$PLC" -n "$PY" -m plant.sim.tank_plc --config "$W/plc.yaml" > "$W/plc.log" 2>&1 & PIDS+=($!)
for p in 11740 1217 22 80 8080; do
    nsenter -t "$PLC" -n "$PY" -c "import socket,time;s=socket.socket();s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);s.bind(('0.0.0.0',$p));s.listen();time.sleep(900)" > /dev/null 2>&1 & PIDS+=($!)
done

AI_PORT=eth0 PLC_PORT=eth1 PLC_IP=192.168.50.10 BRIDGE_IP=192.168.50.2/24 MGMT=none \
    NFT="$NFT" RENDERED="$W/gatebox.nft" gatebox/up.sh
"$PY" -m gate.main --config "$W/gate.yaml" > "$W/gate.log" 2>&1 & GATE=$!; PIDS+=($GATE)
for _ in $(seq 50); do
    "$PY" -c "import socket;socket.create_connection(('127.0.0.1',5502),0.2);socket.create_connection(('127.0.0.1',4840),0.2)" 2>/dev/null && break
    sleep 0.2
done
sleep 1

echo "== 1. box up: the check must pass"
in_ai "$PY" -m gatebox.check --plc 192.168.50.10 --timeout 3 | tee "$W/check1.txt" || fail "check failed with the box up"
"$PY" - "$W/audit.sqlite" <<'EOF' || fail "audit log does not show the AI host's own address"
import sqlite3, sys
db = sqlite3.connect(sys.argv[1])
clients = {r[0].rsplit(":", 1)[0] for r in db.execute("SELECT client FROM events WHERE kind='write'")}
print("   audit log clients:", sorted(clients))
assert "192.168.50.20" in clients, clients
EOF

echo "== 2. firewall removed (plain bridge): the same check must FAIL"
"$NFT" delete table bridge gatebox; "$NFT" delete table inet gatebox
if in_ai "$PY" -m gatebox.check --plc 192.168.50.10 --timeout 3 > "$W/check2.txt"; then
    cat "$W/check2.txt"; fail "check passed without the firewall: it cannot detect a bypassed Gate"
fi
grep -q "NOT in the path" "$W/check2.txt" || { cat "$W/check2.txt"; fail "expected 'NOT in the path'"; }
grep -q "FAIL  PLC port 11740" "$W/check2.txt" || fail "expected the programming port to be reachable"
echo "   detected: $(grep 'NOT in the path' "$W/check2.txt" | cut -c1-90)"

echo "== 3. box up again, Gate process stopped: nothing may reach the PLC"
AI_PORT=eth0 PLC_PORT=eth1 PLC_IP=192.168.50.10 BRIDGE_IP=192.168.50.2/24 MGMT=none \
    NFT="$NFT" RENDERED="$W/gatebox.nft" gatebox/up.sh > /dev/null
kill "$GATE"; wait "$GATE" 2>/dev/null || true
if in_ai "$PY" -m gatebox.check --plc 192.168.50.10 --timeout 3 > "$W/check3.txt"; then
    cat "$W/check3.txt"; fail "check passed with the Gate stopped"
fi
grep -q "fail closed" "$W/check3.txt" || { cat "$W/check3.txt"; fail "expected Modbus to be refused"; }
echo "   $(head -1 "$W/check3.txt")"
in_ai "$PY" -c "
import socket
for p in (11740, 22, 80):
    s = socket.socket(); s.settimeout(1.5)
    try: s.connect(('192.168.50.10', p)); raise SystemExit(f'port {p} reachable with the Gate down')
    except (TimeoutError, socket.timeout): pass
print('   other PLC ports: no answer')
"

echo "== 4. down.sh: ports detached, the two sides are disconnected"
NFT="$NFT" gatebox/down.sh > /dev/null
in_ai "$PY" -c "
import socket
s = socket.socket(); s.settimeout(1.5)
try: s.connect(('192.168.50.10', 502)); raise SystemExit('PLC reachable after down.sh')
except (TimeoutError, socket.timeout, OSError) as e: print('   PLC port 502:', type(e).__name__)
"
echo "ALL GATEBOX NETNS TESTS PASSED"
