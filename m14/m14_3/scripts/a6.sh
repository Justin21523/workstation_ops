#!/bin/bash
# A6: ingest in progress -> img-gen qwen-turbo (queue non-empty) -> worker preempted (rc 75) -> rerun after cooldown resumes from checkpoints
M=/mnt/c/ai_projects/workstation_ops/m14/m14_3; E=$M/evidence; L=$E/A6_log.txt; DB=/mnt/c/ai_tools/rag/ai-inbox/state/state.sqlite
bash $M/vram_sampler.sh $E/A6_vram.csv & SP=$!
echo "start $(date +%s.%N)" > $L
ai-inbox scan --apply > $E/A6_run1.txt 2>&1 & AP=$!
# wait until at least 1 checkpoint of a job are written while its worker is running
for i in $(seq 1 600); do n=$(sqlite3 -readonly $DB "select count(*) from checkpoints where path like '%a6_sample%'" 2>/dev/null); [ "${n:-0}" -ge 1 ] && break; sleep 0.3; done
echo "checkpoints_before_preempt=$n at $(date +%s.%N)" >> $L
echo "img_gen_submit $(date +%s.%N)" >> $L
img-gen --engine qwen-turbo --prompt "a small lighthouse on a green cliff at sunrise, A6 preempt test" --seed 7601 --size 1024x1024 --out $E/A6_img --name a6 > $E/A6_imggen.log 2>&1
echo "img_gen_rc=$? done $(date +%s.%N)" >> $L
wait $AP; echo "run1_rc=$? $(date +%s.%N)" >> $L
sqlite3 -readonly $DB "select 'pending_chunks',count(*) from chunks where status='pending'; select 'indexed_chunks',count(*) from chunks where status='indexed'; select 'checkpoints',count(*) from checkpoints;" >> $L
echo "rerun_start $(date +%s.%N)" >> $L
ai-inbox scan --apply > $E/A6_run2.txt 2>&1; echo "run2_rc=$? $(date +%s.%N)" >> $L
kill $SP 2>/dev/null
