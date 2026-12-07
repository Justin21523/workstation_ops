#!/bin/bash
# M40B round 2 step 1: move venv_strata into ai_tools, rewrite hardcoded paths (pyvenv.cfg + bin shebangs/activate), repoint iq3s units.
set -uo pipefail
D=/mnt/c/ai_projects/workstation_ops/m40b/r2
TS=$(date +%Y%m%d_%H%M%S); echo $TS > $D/ts.txt
LOG=$D/step1.log; log(){ echo "$(date +%T) $*" | tee -a $LOG; }
OLD=/mnt/c/ai_projects/ai_workstation_migration/phase_qwen38_agent_macro1_2026-10-08/results/stage_f9_eight_hour_campaign_20261011_012000/results_f9_douda_audit_20261011/flash_next/venv_strata
NEW=/mnt/c/ai_tools/llm/strata/venv_strata
U=$HOME/.config/systemd/user
[ -e $NEW ] && { log "exists $NEW"; exit 1; }
ai-llm stop >>$LOG 2>&1; log "ai-llm stop rc=$?"
grep -rlF "$OLD" $OLD/bin $OLD/pyvenv.cfg > $D/venv_rewritten_files_old.txt
mv "$OLD" "$NEW" || { log "mv failed"; exit 1; }
log "moved venv_strata -> $NEW"
sed "s|^$OLD|$NEW|" $D/venv_rewritten_files_old.txt > $D/venv_rewritten_files.txt
mkdir -p $D/venv_orig
while IFS= read -r f; do cp -a "$f" "$D/venv_orig/$(basename "$f")"; sed -i "s|$OLD|$NEW|g" "$f"; done < $D/venv_rewritten_files.txt
log "rewrote $(wc -l < $D/venv_rewritten_files.txt) files in venv"
for u in ai-llm-iq3s ai-llm-iq3s-max; do
  cp -a $U/$u.service $U/$u.service.bak_$TS
  sed -i "s|$OLD|$NEW|g" $U/$u.service
  log "edited $u.service (bak_$TS)"
done
systemctl --user daemon-reload
left=$(grep -rlaF "ai_workstation_migration" $NEW/pyvenv.cfg $NEW/bin $(find $NEW/lib -name '*.pth') 2>/dev/null | wc -l)
log "venv residual refs: $left"
log "python: $($NEW/bin/python -c 'import sys;print(sys.prefix)')"
log "STEP1 DONE"
