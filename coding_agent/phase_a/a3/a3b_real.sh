#!/bin/bash
A3=/mnt/c/ai_projects/workstation_ops/coding_agent/phase_a/a3
P='這個目錄是 tool-factory 的複本（見 README.md；離線執行可用 TF_AM_DIR=$PWD/fixtures/agent_made 指向 fixtures）。tool-factory status 的結果有錯，請找出原因並修好。完成後簡述原因與修正。'
TS=$(date +%H%M%S)
for c in ${CLIS:-omp-local pi-local opencode hermes-local claude-local}; do
  code-run $c /mnt/c/ai_projects/.agent_targets/rt_repo "$P" --task-id "b-$c-$TS" --check "python3 $A3/checks/t2_status_check.py {clean}" > $A3/b_real_$c.out 2>&1
  echo "$c rc=$?" >> $A3/b_real_summary.txt
done
echo ALLDONE >> $A3/b_real_summary.txt
