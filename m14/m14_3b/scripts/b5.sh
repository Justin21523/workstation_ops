#!/bin/bash
# B5 (also the real ingest of the h3_reference videos): preempt video ingestion mid-flight with img-gen, then resume
M=/mnt/c/ai_projects/workstation_ops/m14/m14_3b; E=$M/evidence; L=$E/B5_log.txt; DB=/mnt/c/ai_tools/rag/ai-inbox/state/state.sqlite
bash $M/vram_sampler.sh $E/B5_vram.csv & SP=$!
echo "start $(date +%s.%N)" > $L; MARK=$(mktemp)
ai-inbox scan --apply > $E/B5_run1.txt 2>&1 & AP=$!
# wait for the first EMBED checkpoint of this run (lease.log of the newest job dir)
for i in $(seq 1 1800); do
  d=$(find /mnt/c/ai_projects/agent_work/ai_inbox/jobs -mindepth 1 -maxdepth 1 -type d -newer $MARK 2>/dev/null | head -1); f=$d/lease.log
  if [ -f $f ] && grep -q '"stage_start", "name": "asr"' $f && grep -q '"event": "loaded"' $f; then break; fi; sleep 0.2
done
sleep 4   # let ASR run for a few seconds, then preempt
echo "asr_running_preempt_trigger $(date +%s.%N) ($d)" >> $L
echo "img_gen_submit $(date +%s.%N)" >> $L
img-gen --engine qwen-turbo --prompt "a small lighthouse on a green cliff at sunrise, B5 preempt test" --seed 7701 --size 1024x1024 --out $E/B5_img --name b5 > $E/B5_imggen.log 2>&1
echo "img_gen_rc=$? done $(date +%s.%N)" >> $L
wait $AP; echo "run1_rc=$? $(date +%s.%N)" >> $L
sqlite3 -readonly $DB "select 'pending_chunks',count(*) from chunks where status='pending'; select 'indexed_chunks',count(*) from chunks where status='indexed'; select 'files_not_indexed',count(*) from files where status!='indexed';" >> $L
echo "rerun_start $(date +%s.%N)" >> $L
ai-inbox scan --apply > $E/B5_run2.txt 2>&1; echo "run2_rc=$? $(date +%s.%N)" >> $L
kill $SP 2>/dev/null
