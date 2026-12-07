set -e
D=$HOME/Downloads; EV=/mnt/c/ai_projects/workstation_ops/m15/m15_2/evidence
TS=$(date +%Y%m%d_%H%M%S)
secret='(sk-[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[bp]-|BEGIN [A-Z ]*PRIVATE KEY)'
build(){ P=$1; SRC=$2; shift 2   # remaining args = find expression
  MAP=$D/${P}SOURCE_MAP.txt; : > $MAP; : > $EV/${P}skipped.txt
  while IFS= read -r f; do rel=${f#$SRC/}; flat=$(echo "$rel" | tr / _ | sed 's/^_//')
    case "$flat" in *.json|*.py|*.md|*.txt|*.sh) ;; *.sha256) flat=$flat.txt;; *) echo "skip(no text ext) $rel" >> $EV/${P}skipped.txt; continue;; esac
    case "$rel" in *.npy|*tantivy_idx*|*__pycache__*) echo "skip(npy/index/cache) $rel" >> $EV/${P}skipped.txt; continue;; esac
    cp -p "$f" "$D/$P$flat"; echo "$P$flat <- $f" >> $MAP
  done < <(find "$SRC" -type f | sort)
}
P1=m14_1_rebuild_${TS}_; build $P1 /mnt/c/ai_projects/workstation_ops/m14/m14_1
P2=m40b2_rebuild_${TS}_; MAP=$D/${P2}SOURCE_MAP.txt
cp -p $HOME/Downloads/luca_ltx23_i2v_deduped.json $D/${P2}home__justin__Downloads__luca_ltx23_i2v_deduped.json
cp -p /mnt/c/ai_tools/comfyui/user/default/workflows/luca_ltx23_i2v_deduped.json $D/${P2}mnt__c__ai_tools__comfyui__user__default__workflows__luca_ltx23_i2v_deduped.json
printf '%s\n' "${P2}home__justin__Downloads__luca_ltx23_i2v_deduped.json <- /home/justin/Downloads/luca_ltx23_i2v_deduped.json" "${P2}mnt__c__ai_tools__comfyui__user__default__workflows__luca_ltx23_i2v_deduped.json <- /mnt/c/ai_tools/comfyui/user/default/workflows/luca_ltx23_i2v_deduped.json" > $MAP
cd $D
for P in $P1 $P2; do
  hits=$(grep -lE "$secret" ${P}* 2>/dev/null | wc -l); echo "$P secret_hits=$hits"; [ "$hits" = 0 ]
  ls ${P}* | grep -v SHA256SUMS | xargs sha256sum > ${P}SHA256SUMS.txt
  echo "$P files=$(ls ${P}* | wc -l) sha_fail=$(sha256sum -c ${P}SHA256SUMS.txt | grep -vc ': OK' || true) bad_ext=$(ls ${P}* | grep -vcE '\.(py|sh|md|json|txt)$' || true)"
done
echo $P1 $P2 > $EV/new_prefixes.txt
