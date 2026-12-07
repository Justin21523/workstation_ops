#!/bin/bash
export DELIVERY="speaking at a natural pace"
cd /mnt/c/ai_projects/workstation_ops/h3_1
OUT=evidence/B3_direct_round2.jsonl; : > $OUT
EP7=9bedd4e63c7744e8a8e14a353862340f
for seed in 6735884027234974125 4174500121166516325 2000630318705923430 4498706805538219649; do
  r=$(python3 h3_1_direct.py $EP7 "EP7c1#79(base,H3-path)" $seed ep7nat | tail -1)
  v=$(echo "$r" | python3 -c "import sys,json;print(json.load(sys.stdin)['video'][0])")
  q=$(h3-dialogue-qc --file "/mnt/c/ai_tools/comfyui/output/$v" --script "I finally saw it myself." --json)
  python3 -c "import sys,json;a=json.loads(sys.argv[1]);b=json.loads(sys.argv[2]);a.update(qc=b);print(json.dumps(a,ensure_ascii=False))" "$r" "$q" >> $OUT
done
echo DONE >> $OUT
