#!/usr/bin/env bash
# M17 P2-3 Layer 5 Manual Review Script: Enable systemd-journald Forward Secure Sealing (FSS).
# NOT auto-executed by AI agents (requires root / sudo by Justin).
set -euo pipefail

CONF="/etc/systemd/journald.conf"
BACKUP="/etc/systemd/journald.conf.before_fss.$(date +%Y%m%d_%H%M%S)"

echo "[1/4] Backing up $CONF -> $BACKUP"
sudo cp -a "$CONF" "$BACKUP"

echo "[2/4] Setting Storage=persistent and Seal=yes in $CONF"
sudo python3 - <<'PY'
from pathlib import Path
p = Path("/etc/systemd/journald.conf")
lines = p.read_text().splitlines()
seen_storage = seen_seal = False
out = []
for ln in lines:
    s = ln.strip()
    if s.startswith("#Storage=") or s.startswith("Storage="):
        if not seen_storage:
            out.append("Storage=persistent")
            seen_storage = True
    elif s.startswith("#Seal=") or s.startswith("Seal="):
        if not seen_seal:
            out.append("Seal=yes")
            seen_seal = True
    else:
        out.append(ln)
if not seen_storage:
    out.append("Storage=persistent")
if not seen_seal:
    out.append("Seal=yes")
p.write_text("\n".join(out) + "\n")
PY

echo "[3/4] Restarting systemd-journald"
sudo systemctl restart systemd-journald

echo "[4/4] Generating FSS sealing + verification keys (save the verification key offline!)"
sudo journalctl --setup-keys
echo "DONE: Run 'sudo journalctl --verify' periodically to verify log integrity."
