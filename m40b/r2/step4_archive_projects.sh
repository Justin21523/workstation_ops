#!/bin/bash
# M40B r2 step 4: archive unreferenced ai_projects dirs to /mnt/backup6tb/archive_projects_<ts>/ then delete originals.
set -uo pipefail
D=/mnt/c/ai_projects/workstation_ops/m40b/r2; TS=$(cat $D/ts.txt); P=/mnt/c/ai_projects
ARC=/mnt/backup6tb/archive_projects_$TS; LOG=$D/step4_archive_projects.log; OK=$D/step4_projects_ok.tsv
log(){ echo "$(date +%T) $*" | tee -a $LOG; }
[ -e $ARC ] && { log "exists $ARC"; exit 1; }
mkdir -p $ARC/lists; : > $OK
cp $D/step4_git_status.tsv $ARC/git_status.tsv
while read -r p; do
  [ -d "$P/$p" ] || { log "missing $p"; continue; }
  out=$ARC/$p.tar.zst
  nice -n 10 ionice -c3 tar -C $P -I 'zstd -T8 -3' -cf "$out" "$p" 2>>$LOG
  zstd -t -q "$out" || { log "ZSTD FAIL $p - kept"; continue; }
  tar -I zstd -tf "$out" > "$ARC/lists/$p.list.txt"
  want=$(cd $P && find "$p" | wc -l); got=$(wc -l < "$ARC/lists/$p.list.txt")
  [ "$want" = "$got" ] || { log "LIST MISMATCH $p $want/$got - kept"; continue; }
  (cd $ARC && sha256sum "$p.tar.zst" > "$p.tar.zst.sha256")
  printf '%s\t%s\t%s\n' "$p" "$got" "$(du -b "$out" | cut -f1)" >> $OK
  log "archived $p ($got entries, $(du -h "$out" | cut -f1))"
done < $D/step4_projects.txt
( cd $ARC && find . -type f ! -name SHA256SUMS.txt -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS.txt )
( cd $ARC && sha256sum -c --quiet SHA256SUMS.txt && for f in *.sha256; do sha256sum -c --quiet "$f" || exit 1; done ) && log "SHA256 verified ($(wc -l < $ARC/SHA256SUMS.txt))" || { log "SHA VERIFY FAILED - nothing deleted"; exit 1; }
while IFS=$'\t' read -r p n b; do
  chmod -R u+w -- "$P/$p" 2>/dev/null; rm -rf -- "$P/$p"
  [ -e "$P/$p" ] && log "DELETE INCOMPLETE $p" || log "deleted $p"
done < $OK
log "STEP4 PROJECTS DONE -> $ARC ($(wc -l < $OK) archived)"
