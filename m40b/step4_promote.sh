#!/bin/bash
# M40B step 4a: promote everything the services / tools still reference out of the record dirs, rewrite the
# references (each edited file backed up to .bak_<ts>), so the record dirs can be archived and deleted afterwards.
set -uo pipefail
D=/mnt/c/ai_projects/workstation_ops/m40b
TS=$(date +%Y%m%d_%H%M%S); echo $TS > $D/step4_ts.txt
LOG=$D/step4_promote.log
T=/mnt/c/ai_tools
U=$HOME/.config/systemd/user
AWM=/mnt/c/ai_projects/ai_workstation_migration
FN=$AWM/phase_qwen38_agent_macro1_2026-10-08/results/stage_f9_eight_hour_campaign_20261011_012000/results_f9_douda_audit_20261011/flash_next
WO=/mnt/c/ai_projects/workstation_ops
log(){ echo "$(date +%T) $*" | tee -a $LOG; }
die(){ log "FAIL: $*"; exit 1; }
: > $D/step4_configs_edited.tsv
ed(){ f=$1; shift; cp -a "$f" "$f.bak_$TS" || die "backup $f"; printf '%s\t%s\n' "$f" "$f.bak_$TS" >> $D/step4_configs_edited.tsv
      for kv in "$@"; do sed -i "s|${kv%%=>*}|${kv#*=>}|g" "$f" || die "sed $f"; done
      cmp -s "$f" "$f.bak_$TS" && die "no change in $f"; log "edited $f"; }
cpv(){ # cp -a SRC DST, then compare the full file lists + sha256
  [ -e "$2" ] && die "exists $2"; mkdir -p "$(dirname "$2")"; cp -a "$1" "$2" || die "cp $1"
  a=$(cd "$1" 2>/dev/null && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum)
  b=$(cd "$2" 2>/dev/null && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum)
  [ "$a" = "$b" ] || die "copy mismatch $1"; log "copied $1 -> $2"; }

# writers of workspace / proxy logs stopped while copying
systemctl --user stop ai-llm-proxy.service workstation-agent.service || die "stop proxy/agent"

# P1 Strata source tree: strata_src_v2 has 6 symlinks into AWM flash_next/strata_src -> make it self-contained
cpv $FN/strata_src $T/llm/strata/strata_src
find $T/llm/strata/strata_src -type l -lname "$AWM*" | grep -q . && die "strata_src has symlinks into AWM"
for n in cmake data docs include src tools; do
  l=$T/llm/strata/strata_src_v2/$n
  [ "$(readlink $l)" = "$FN/strata_src/$n" ] || die "unexpected symlink $l"
  ln -sfn ../strata_src/$n $l || die "ln $l"
done
log "strata_src_v2 symlinks -> ../strata_src/*"

# P2 p12_bench (ai-power-sweep h3_clip): P10 clipspec tools + episodes
cpv $FN/p10 $T/power/h3bench/data/p10
cpv $FN/p10_episodes $T/power/h3bench/data/p10_episodes
ed $T/power/h3bench/p12_bench.py "\"/mnt/c/ai_projects/ai_workstation_migration/phase_qwen38_agent_macro1_2026-10-08/results/\"=>\"/mnt/c/ai_tools/power/h3bench/data\"" \
   "    \"stage_f9_eight_hour_campaign_20261011_012000/results_f9_douda_audit_20261011/flash_next\"))=>    ))"
python3 -m py_compile $T/power/h3bench/p12_bench.py || die "p12_bench compile"
grep -q '"/mnt/c/ai_tools/power/h3bench/data"' $T/power/h3bench/p12_bench.py || die "P10 default not rewritten"

# P3 workstation-agent workspace
cpv $AWM/ws_agent_workspace $T/workstation-agent/workspace
ed $T/workstation-agent/config/policy.json "/mnt/c/ai_projects/ai_workstation_migration/ws_agent_workspace=>$T/workstation-agent/workspace"
python3 -c "import json;json.load(open('$T/workstation-agent/config/policy.json'))" || die "policy.json invalid"

# P4 unit documentation
mkdir -p $T/ops/docs
for f in phase_f3_llama_service_persistence_2026-09-28/F3_CURRENT_STATE.md phase_g_deepseek_harness_and_monitor_2026-09-29/G_PERSISTENCE_DESIGN.md phase_j_workstation_agent_platform_2026-09-30/J_PERSISTENCE_DESIGN.md; do
  cp -a $AWM/$f $T/ops/docs/ || die "cp $f"; done
ed $U/dsh-web.service "file://$AWM/phase_g_deepseek_harness_and_monitor_2026-09-29/=>file://$T/ops/docs/"
ed $U/workstation-agent.service "file://$AWM/phase_j_workstation_agent_platform_2026-09-30/=>file://$T/ops/docs/"

# P5 bench history (ai-llm bench writes here)
cpv $WO/bench_results $T/ai-llm/bench/results
ed $T/ai-llm/bench/ai-llm-bench.py "$WO/bench_results/=>$T/ai-llm/bench/results/"
ed $T/power/ai-power-analyze.py "$WO/bench_results/=>$T/ai-llm/bench/results/"
ed $T/ops/acceptance/m40_h3.py "$WO/bench_results/=>$T/ai-llm/bench/results/"

# P6 power sweeps output
cpv $WO/power_sweeps $T/power/sweeps
ed $T/power/ai-power-sweep "$WO/power_sweeps/=>$T/power/sweeps/"

# P7 proxy logs
cpv $WO/proxy_logs $T/ai-llm-proxy/logs
ed $U/ai-llm-proxy.service "$WO/proxy_logs=>$T/ai-llm-proxy/logs"
ed $T/ai-llm-proxy/ai_llm_proxy.py "$WO/proxy_logs=>$T/ai-llm-proxy/logs"

# P8 acceptance: m15_proxy hidden fixture is only used by the agent-group path (not called by acceptance)
ed $T/ops/acceptance/m2s3c2_group.py "^HIDDEN = .*=>HIDDEN = None  # m15_proxy archived (M40B step 4); agent-group acceptance needs the 6TB copy restored"

# P9 rocm-env-check: strata gate -> the current iq3s runtime (venv_strata stays in place)
ed $HOME/.local/bin/rocm-env-check 'strata_bin = fn_dir / "build_hip_gfx1201/strata"=>strata_bin = Path("/home/justin/strata_v0145_lab/build-gfx1201/strata")' \
   'packs_dir = Path("/home/justin/strata_assets/packs/iq3xxs")=>packs_dir = Path("/home/justin/strata_assets/packs/iq3s")'
python3 -m py_compile $HOME/.local/bin/rocm-env-check 2>/dev/null || python3 -c "import ast;ast.parse(open('$HOME/.local/bin/rocm-env-check').read())" || die "rocm-env-check syntax"

systemctl --user daemon-reload || die "daemon-reload"
systemctl --user start ai-llm-proxy.service workstation-agent.service; sleep 4
for s in ai-llm-proxy workstation-agent dsh-web; do log "$s: $(systemctl --user is-active $s)"; done
log "STEP4 PROMOTE DONE"
