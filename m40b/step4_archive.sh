#!/bin/bash
# M40B step 4b: archive records + unreferenced ai_tools dirs + old .bak/.disabled + Downloads m1-m40 flat backups
# to /mnt/backup6tb/archive_records_<ts>/ (tar.zst, zstd -t, entry-count check, SHA256SUMS), then delete the originals.
# ai_workstation_migration: venv_strata (iq3s runtime; venvs are not moved) is excluded from the archive and kept.
set -uo pipefail
D=/mnt/c/ai_projects/workstation_ops/m40b
TS=$(cat $D/step4_ts.txt)
ARC=/mnt/backup6tb/archive_records_$TS
LOG=$D/step4_archive.log
mkdir -p $ARC/lists
log(){ echo "$(date +%T) $*" | tee -a $LOG; }
NI="nice -n 10 ionice -c3"
P=/mnt/c/ai_projects
VS_REL=ai_workstation_migration/phase_qwen38_agent_macro1_2026-10-08/results/stage_f9_eight_hour_campaign_20261011_012000/results_f9_douda_audit_20261011/flash_next/venv_strata
OK=$D/step4_archived_ok.tsv; : > $OK

arch(){ # name parent rel [exclude-rel]
  local name=$1 parent=$2 rel=$3 ex=${4:-}
  local out=$ARC/$name.tar.zst
  if [ -n "$ex" ]; then
    $NI tar -C "$parent" --exclude="$ex" -I 'zstd -T8 -3' -cf "$out" "$rel" 2>>$LOG
    want=$(cd "$parent" && find "$rel" -path "$ex" -prune -o -print | grep -vxF "$ex" | wc -l)
  else
    $NI tar -C "$parent" -I 'zstd -T8 -3' -cf "$out" "$rel" 2>>$LOG
    want=$(cd "$parent" && find "$rel" | wc -l)
  fi
  zstd -t -q "$out" || { log "ZSTD TEST FAILED $name - kept"; return 1; }
  tar -I zstd -tf "$out" > $ARC/lists/$name.list.txt 2>>$LOG
  got=$(wc -l < $ARC/lists/$name.list.txt)
  [ "$want" = "$got" ] || { log "LIST MISMATCH $name $want/$got - kept"; return 1; }
  printf '%s\t%s\t%s\n' "$name" "$parent/$rel" "$got" >> $OK
  log "archived $name ($got entries, $(du -h "$out" | cut -f1))"
}

# ---- (a) records
arch ai_workstation_migration $P ai_workstation_migration "$VS_REL"
for x in bench_results m15_effort m15_proxy m1_smoke m2_coexist m2s3a_power m2s3c2 m2s3c3 m2s4 m2s4b m2s4c m3 m40 power_sweeps proxy_logs; do
  [ -d $P/workstation_ops/$x ] && arch workstation_ops__$x $P/workstation_ops $x
done
arch minimax-h3-comfyui__benchmarks__p12 $P/minimax-h3-comfyui/benchmarks p12
# ---- (b) unreferenced ai_tools dirs
for x in $(cat $D/step4_tools_archive.txt); do arch ai_tools__$x /mnt/c/ai_tools $x; done
# ---- (c) old .bak/.disabled (before 4-0b start), (d) Downloads m1-m40 flat backups
for f in oldbak downloads_m1_m40; do
  $NI tar -P -I 'zstd -T8 -3' -cf $ARC/$f.tar.zst -T $D/step4_$f.txt 2>>$LOG
  zstd -t -q $ARC/$f.tar.zst && [ "$(tar -I zstd -tf $ARC/$f.tar.zst | wc -l)" = "$(wc -l < $D/step4_$f.txt)" ] \
    && { printf '%s\t%s\t%s\n' $f "filelist:$D/step4_$f.txt" "$(wc -l < $D/step4_$f.txt)" >> $OK; cp $D/step4_$f.txt $ARC/lists/; log "archived $f ($(wc -l < $D/step4_$f.txt) files)"; } \
    || log "ARCHIVE FAILED $f - kept"
done
( cd $ARC && find . -type f ! -name SHA256SUMS.txt -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS.txt ) && log "SHA256SUMS written ($(wc -l < $ARC/SHA256SUMS.txt))"
( cd $ARC && sha256sum -c --quiet SHA256SUMS.txt ) && log "SHA256SUMS verified" || { log "SHA256 VERIFY FAILED - nothing deleted"; exit 1; }

# ---- delete only what was archived OK
while IFS=$'\t' read -r name src n; do
  case "$src" in
    filelist:*) fl=${src#filelist:}; while IFS= read -r f; do rm -f -- "$f"; done < "$fl"; log "deleted files of $name" ;;
    $P/ai_workstation_migration)
      python3 - "$P/ai_workstation_migration" "$P/$VS_REL" <<'EOF'
import os, shutil, stat, sys
root, keep = sys.argv[1], sys.argv[2]
def writable(p):
    for r, ds, fs in os.walk(p):
        os.chmod(r, os.stat(r).st_mode | stat.S_IWUSR)
cur = root
while cur != keep:
    nxt = keep[:keep.index("/", len(cur) + 1)] if "/" in keep[len(cur) + 1:] else keep
    os.chmod(cur, os.stat(cur).st_mode | stat.S_IWUSR)
    for e in os.listdir(cur):
        p = os.path.join(cur, e)
        if p == nxt: continue
        if os.path.isdir(p) and not os.path.islink(p):
            writable(p); shutil.rmtree(p)
        else:
            os.remove(p)
    cur = nxt
print("kept only", keep)
EOF
      log "deleted $name (venv_strata kept)" ;;
    *) chmod -R u+w -- "$src" 2>/dev/null; rm -rf -- "$src"; [ -e "$src" ] && log "DELETE INCOMPLETE $src" || log "deleted $src" ;;
  esac
done < $OK
log "STEP4 ARCHIVE DONE -> $ARC"
