#!/bin/bash
# usage: vram_sampler.sh OUT.csv  (0.25 s samples of 5080 used MiB + util + comfy queue sizes, runs until killed)
out=$1; echo "epoch,used_mib,util,comfy_running,comfy_pending" > $out
while true; do
  r=$(nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader,nounits | tr -d ' ')
  q=$(curl -s -m 1 127.0.0.1:8188/queue | python3 -c 'import sys,json;d=json.load(sys.stdin);print(len(d["queue_running"]),len(d["queue_pending"]),sep=",")' 2>/dev/null || echo "x,x")
  echo "$(date +%s.%N),$r,$q" >> $out; sleep 0.2
done
