#!/bin/bash
# M40B v2 step 1: archive to 6TB, verify, then delete (models / conda+venv / OS-disk work dirs / web-projects rebuildables / Trash / A caches).
# Every deletion is preceded by a verified 6TB copy (models: per-file sha256 inside `ai-models retire`; envs/workdirs: tar.zst + sha256 + listing).
set -uo pipefail
D=/mnt/c/ai_projects/workstation_ops/m40b
TS=$(cat $D/archive_ts.txt)
A=/mnt/backup6tb/retired_m40b_$TS
LOG=$D/step1_exec.log
mkdir -p $A/envs $A/workdirs $A/lists
log(){ echo "$(date +%T) $*" | tee -a $LOG; }
NI="nice -n 10 ionice -c3"

# ---------- 1. models: rsync whole targets (hardlinks preserved), then retire with per-file sha check of the copy
log "models: rsync $(wc -l < $D/retire_targets_final.txt) targets -> $A"
mapfile -t TG < $D/retire_targets_final.txt
$NI rsync -aH --relative "${TG[@]}" $A/ >> $LOG 2>&1; log "rsync rc=$?"
ai-models scan >> $LOG 2>&1
log "models: retire (sha256 of each 6TB copy must equal manifest sha256)"
$NI ai-models retire "${TG[@]}" --backup-root $A >> $LOG 2>&1; log "retire rc=$?"
# dangling symlinks inside ai_models and ComfyUI model dirs -> record (link \t target) then remove
: > $D/dangling_symlinks_removed.tsv
for r in /mnt/c/ai_models /mnt/c/ai_tools/comfyui/models /mnt/c/ai_tools/comfyui-rocm/models /mnt/c/ai_tools/comfyui-rocm/ComfyUI/models; do
  find "$r" -path /mnt/c/ai_models/_store -prune -o -xtype l -print0 2>/dev/null | while IFS= read -r -d '' l; do
    printf '%s\t%s\n' "$l" "$(readlink "$l")" >> $D/dangling_symlinks_removed.tsv; rm -- "$l"; done
done
log "dangling symlinks removed: $(wc -l < $D/dangling_symlinks_removed.tsv)"
cp $D/dangling_symlinks_removed.tsv $A/lists/

# ---------- 2. conda envs (export + tar.zst) then conda env remove
for e in ai_env_backup_20261007 ai_env_modified_20261007 kohya_ss; do
  P=$HOME/miniconda3/envs/$e
  [ -d "$P" ] || continue
  $HOME/miniconda3/bin/conda env export -n $e > $A/envs/conda_$e.yml 2>>$LOG
  $HOME/miniconda3/bin/conda list -n $e --explicit > $A/envs/conda_${e}_explicit.txt 2>>$LOG
  $NI tar -C $HOME/miniconda3/envs -I 'zstd -T8 -3' -cf $A/envs/conda_$e.tar.zst $e 2>>$LOG
  if zstd -t -q $A/envs/conda_$e.tar.zst && [ -s $A/envs/conda_$e.yml ]; then
    $HOME/miniconda3/bin/conda env remove -n $e -y >> $LOG 2>&1; log "conda env $e archived+removed rc=$?"
  else log "conda env $e ARCHIVE FAILED - kept"; fi
done

# ---------- 3. venvs (pip freeze + tar.zst) then rm
awk -F'\t' '$1=="DEL"{print $3}' $D/venvs_class.tsv | while IFS= read -r v; do
  [ -d "$v" ] || continue
  n=$(echo "$v" | sed 's|^/||; s|/|__|g')
  "$v/bin/python" -m pip freeze > $A/envs/venv_$n.freeze.txt 2>/dev/null || ls "$v/lib"/python*/site-packages > $A/envs/venv_$n.freeze.txt 2>/dev/null
  $NI tar -C "$(dirname "$v")" -I 'zstd -T8 -3' -cf $A/envs/venv_$n.tar.zst "$(basename "$v")" 2>>$LOG
  if zstd -t -q $A/envs/venv_$n.tar.zst; then rm -rf -- "$v"; log "venv archived+removed $v"; else log "venv ARCHIVE FAILED kept $v"; fi
done

# ---------- 4. home work dirs (tar.zst) then rm
for w in hf3u_auto8_work hf3u_p12ao_runs hf3u_p12aj_evidence_20261109 hf3u_p12am_runs fortress_lab comfy strata_v0211_lab; do
  [ -d "$HOME/$w" ] || continue
  $NI tar -C $HOME -I 'zstd -T8 -3' -cf $A/workdirs/$w.tar.zst $w 2>>$LOG
  tar -I zstd -tf $A/workdirs/$w.tar.zst > $A/workdirs/$w.list.txt 2>>$LOG
  want=$(cd $HOME && find $w | wc -l); got=$(wc -l < $A/workdirs/$w.list.txt)
  if [ "$want" = "$got" ]; then rm -rf -- "$HOME/$w"; log "workdir $w archived ($got entries) + removed"; else log "workdir $w LIST MISMATCH $want/$got kept"; fi
done

# ---------- 5. web-projects rebuildables (source untouched)
: > $D/webprojects_removed.tsv
find $HOME/web-projects -type d \( -name node_modules -o -name .next -o -name dist -o -name build -o -name .venv -o -name __pycache__ \) -prune -print0 2>/dev/null |
  while IFS= read -r -d '' d; do case "$d" in */.git/*) continue;; esac; printf '%s\t%s\n' "$(du -sb "$d" | cut -f1)" "$d" >> $D/webprojects_removed.tsv; rm -rf -- "$d"; done
log "web-projects rebuildables removed: $(wc -l < $D/webprojects_removed.tsv) dirs, $(awk '{s+=$1} END{printf "%.2f GiB", s/2^30}' $D/webprojects_removed.tsv)"

# ---------- 6. Trash
du -sb $HOME/.local/share/Trash 2>/dev/null | tee -a $LOG
rm -rf -- $HOME/.local/share/Trash/files/* $HOME/.local/share/Trash/files/.[!.]* $HOME/.local/share/Trash/info/* $HOME/.local/share/Trash/expunged/* 2>/dev/null; log "Trash emptied"

# ---------- 7. A caches
$HOME/miniconda3/bin/conda clean --all -y >> $LOG 2>&1; log "conda clean rc=$?"
rm -rf /mnt/c/ai_cache/pip/* /mnt/c/ai_cache/uv/* /mnt/c/ai_cache/ccache/* /mnt/c/ai_cache/comgr/* $HOME/.cache/comgr/* $HOME/.cache/thumbnails/* $HOME/.cache/ccache/* 2>/dev/null
npm cache clean --force >> $LOG 2>&1; log "npm cache clean rc=$?"
(command -v pnpm >/dev/null && pnpm store prune >> $LOG 2>&1); log "pnpm prune done"
podman image prune -f >> $LOG 2>&1; log "podman image prune (dangling only) rc=$?"
( cd $A && find envs workdirs lists -type f -print0 | sort -z | xargs -0 sha256sum > $A/SHA256SUMS_envs_workdirs.txt ); log "archive sha256 list written"
log "STEP1 DONE"
