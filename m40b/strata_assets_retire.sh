#!/bin/bash
# Archive unreferenced ~/strata_assets parts (iq3xxs pack = retired model; MTP = loaded only via --mtp, unused by iq3s/iq3s-max) -> 6TB, sha verify per file, then delete.
set -uo pipefail
D=/mnt/c/ai_projects/workstation_ops/m40b; A=/mnt/backup6tb/retired_m40b_$(cat $D/archive_ts.txt)/home_strata_assets
LOG=$D/strata_assets_retire.log; mkdir -p $A
cd $HOME/strata_assets
T=(packs/iq3xxs mtp mtp_fetch mtp-q2_0.gguf mtp-q2_0.gguf.report.json)
nice -n 10 ionice -c3 rsync -a --relative "${T[@]}" $A/ >>$LOG 2>&1; echo "rsync rc=$?" | tee -a $LOG
find "${T[@]}" -type f -print0 | sort -z | xargs -0 sha256sum > $D/strata_assets_src.sha256
(cd $A && sha256sum -c --quiet $D/strata_assets_src.sha256) >>$LOG 2>&1; rc=$?
echo "verify rc=$rc files=$(wc -l < $D/strata_assets_src.sha256)" | tee -a $LOG
if [ $rc = 0 ]; then cp $D/strata_assets_src.sha256 $A/SHA256SUMS.txt; rm -rf -- "${T[@]}"; echo "removed" | tee -a $LOG; else echo "KEPT (verify failed)" | tee -a $LOG; fi
