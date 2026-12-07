#!/usr/bin/env bash
# M13-1 read-only measurement (B step and T3).
date -Is
echo "== ai-llm status"; ai-llm status 2>&1
echo "== /v1/models"; curl -s -m 10 127.0.0.1:8080/v1/models; echo
echo "== free"; free -g; grep -E '^(MemAvailable|SwapFree):' /proc/meminfo
echo "== ss -ltnp"; ss -ltnp
echo "== system units"
for u in r9700-production-profile h3-studio qwen-local-llm; do echo "$u is-active=$(systemctl is-active $u 2>&1)"; systemctl show $u -p LoadState -p ActiveEnterTimestamp -p MainPID -p NRestarts; done
echo "== user units"
for u in ai-llm-iq3s ai-comfyui gpu-monitor-guard.timer; do echo "$u is-active=$(systemctl --user is-active $u 2>&1)"; systemctl --user show $u -p ActiveEnterTimestamp -p MainPID -p NRestarts; done
echo "== hermes/openclaw units"; systemctl --user list-unit-files --no-legend | grep -iE 'hermes|openclaw'
echo "== failed system/user"; systemctl --failed --no-legend; systemctl --user --failed --no-legend
echo "== hermes processes"; ps -eo pid,rss,lstart,cmd | grep -i '[h]ermes'
