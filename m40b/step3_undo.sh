#!/bin/bash
# Undo M40B step 3: restore edited configs from .bak, remove created symlinks, restore repointed symlinks, undo relocations.
set -uo pipefail
D=/mnt/c/ai_projects/workstation_ops/m40b
TS=$(cat $D/step3_ts.txt)
[ -f $D/step3_configs_edited.tsv ] && while IFS=$'\t' read -r f b; do cp -a "$b" "$f" && echo "config restored $f"; done < $D/step3_configs_edited.tsv
[ -f $D/step3_symlinks_created.tsv ] && while IFS=$'\t' read -r l t; do [ -L "$l" ] && rm -- "$l" && echo "removed symlink $l"; done < $D/step3_symlinks_created.tsv
[ -f $D/step3_symlinks_changed.tsv ] && while IFS=$'\t' read -r l t; do ln -sfn "$t" "$l" && echo "symlink restored $l -> $t"; done < $D/step3_symlinks_changed.tsv
/mnt/c/ai_tools/ai-models/ai-models relocate --undo /mnt/c/ai_models/_manifest/relocate_log.tsv --batch m40b_$TS
systemctl --user daemon-reload
systemctl --user restart r9700-sensor-watchdog.service
echo "UNDO DONE"
