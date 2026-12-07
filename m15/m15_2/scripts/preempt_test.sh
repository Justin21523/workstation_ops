# M15-2 preemption test: clip-tag (BATCH lease) running, then img-gen (ComfyUI queue => implicit HIGH) -> clip-tag must exit rc 75, img-gen must succeed
E=/mnt/c/ai_projects/workstation_ops/m15/m15_2/evidence/preempt
rm -f $E/*; date +%T.%N > $E/t0
( clip-tag /mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_load/ --out-dir /mnt/c/ai_projects/agent_work/tool_out/clip-tag > $E/clip_stdout.txt 2> $E/clip_stderr.txt; echo "rc=$?" > $E/clip_rc.txt; date +%T.%N >> $E/clip_rc.txt ) &
CP=$!
for i in $(seq 1 60); do grep -q "granted" $E/clip_stderr.txt 2>/dev/null && break; sleep 0.5; done
sleep 6   # let the model load and the GPU work start
echo "clip-tag still running before img-gen: $(kill -0 $CP 2>/dev/null && echo yes || echo no)" > $E/state_before_imggen.txt
date +%T.%N > $E/imggen_start
img-gen --prompt "a small red boat on a calm harbor at dawn, clean illustration" --size 512x512 --seed 4242 --name m15_2_preempt_test > $E/imggen_stdout.txt 2> $E/imggen_stderr.txt; echo "rc=$?" > $E/imggen_rc.txt; date +%T.%N >> $E/imggen_rc.txt
wait $CP
