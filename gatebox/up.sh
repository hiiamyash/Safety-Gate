#!/bin/sh
# Bring up the Safety Gate box network: firewall first, then the bridge.
#
#   AI_PORT=eth0 PLC_PORT=eth1 PLC_IP=192.168.50.10 BRIDGE_IP=192.168.50.2/24 \
#   MGMT=wlan0 gatebox/up.sh
#
# Order matters. The bridge is created without ports, the firewall is loaded, and only
# then are the two ports attached. If the firewall fails to load, the script stops and
# the ports stay detached, so no traffic passes at all (fail closed).
set -eu
: "${AI_PORT:?}" "${PLC_PORT:?}" "${PLC_IP:?}" "${BRIDGE_IP:?}"
MGMT=${MGMT:-none}
GATE_MODBUS=${GATE_MODBUS:-5502}
GATE_OPCUA=${GATE_OPCUA:-4840}
NFT=${NFT:-nft}
BR=br0
HERE=$(cd "$(dirname "$0")" && pwd)

ip link show "$BR" >/dev/null 2>&1 || ip link add "$BR" type bridge
ip link set "$BR" down
for p in "$AI_PORT" "$PLC_PORT"; do ip link set "$p" nomaster 2>/dev/null || true; done
BR_MAC=$(ip -br link show "$BR" | awk '{print $3}')

sed -e "s|@AI_PORT@|$AI_PORT|; s|@PLC_PORT@|$PLC_PORT|; s|@PLC_IP@|$PLC_IP|; s|@BR_MAC@|$BR_MAC|" \
    -e "s|@MGMT@|$MGMT|; s|@GATE_MODBUS@|$GATE_MODBUS|; s|@GATE_OPCUA@|$GATE_OPCUA|" \
    "$HERE/gatebox.nft.in" > "${RENDERED:-/run/gatebox.nft}"
"$NFT" -f "${RENDERED:-/run/gatebox.nft}"

for p in "$AI_PORT" "$PLC_PORT"; do
    ip link set "$p" master "$BR"
    ip link set "$p" up
done
ip addr replace "$BRIDGE_IP" dev "$BR"
ip link set "$BR" up
echo "gatebox up: $AI_PORT <-> $PLC_PORT via $BR ($BRIDGE_IP); PLC $PLC_IP:502/4840 -> Gate :$GATE_MODBUS/:$GATE_OPCUA"
