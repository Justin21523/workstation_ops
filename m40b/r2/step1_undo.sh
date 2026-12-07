#!/bin/bash
D=/mnt/c/ai_projects/workstation_ops/m40b/r2; TS=$(cat $D/ts.txt)
OLD=/mnt/c/ai_projects/ai_workstation_migration/phase_qwen38_agent_macro1_2026-10-08/results/stage_f9_eight_hour_campaign_20261011_012000/results_f9_douda_audit_20261011/flash_next/venv_strata
NEW=/mnt/c/ai_tools/llm/strata/venv_strata; U=$HOME/.config/systemd/user
ai-llm stop
while IFS= read -r f; do cp -a "$D/venv_orig/$(basename "$f")" "$f"; done < $D/venv_rewritten_files.txt
mv "$NEW" "$OLD"
for u in ai-llm-iq3s ai-llm-iq3s-max; do cp -a $U/$u.service.bak_$TS $U/$u.service; done
systemctl --user daemon-reload; echo undone
for f in /mnt/c/ai_tools/ai-llm/strata_iq3s.json /mnt/c/ai_tools/ai-llm/strata_iq3s_max.json; do cp -a $f.bak_20261122_101816 $f; done
