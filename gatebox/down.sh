#!/bin/sh
# Take the Gate box network down. Detaches the ports first, so the two sides are
# disconnected rather than bridged without a firewall (fail closed).
set -u
NFT=${NFT:-nft}
for p in $(ip -o link show master br0 2>/dev/null | awk -F": " '{print $2}' | cut -d@ -f1); do ip link set "$p" nomaster; done
ip link set br0 down 2>/dev/null
"$NFT" delete table bridge gatebox 2>/dev/null
"$NFT" delete table inet gatebox 2>/dev/null
echo "gatebox down: ports detached, nothing crosses"
