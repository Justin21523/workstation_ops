#!/usr/bin/env bash
# Undo the M13-1 isolation (cron pause, Discord variables, openclaw MCP, legacy gateway unit).
# WARNING: after this, starting any Hermes command is blocked again by the legacy unit.
set -euo pipefail
I="/home/justin/.hermes.m13_1_isolation_20261201_152748"
[ -d "$I" ] || { echo "missing $I" >&2; exit 1; }
hermes gateway stop >/dev/null 2>&1 || true
ts=$(date +%Y%m%d_%H%M%S); K="$HOME/.hermes.before_restore_isolation_$ts"; mkdir -m 700 "$K"
cd "$HOME/.hermes"
cp -p --parents config.yaml cron/jobs.json .env profiles/*/.env "$K"/
(cd "$I/envs" && find . -name .env -exec cp -p --parents {} "$HOME/.hermes/" \;)
cp -p "$I/cron/jobs.json" cron/jobs.json
cp -p "$I/config.yaml" config.yaml
[ -e "$HOME/.config/systemd/user/hermes-gateway.service" ] || cp -p "$I/hermes-gateway.service" "$HOME/.config/systemd/user/hermes-gateway.service"
systemctl --user daemon-reload
echo "已還原。還原前的檔案在 $K"
