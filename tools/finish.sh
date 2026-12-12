#!/usr/bin/env bash
# finish.sh <task_tag> <base_commit>
# 任務收尾：把本任務改動的檔案扁平備份到 ~/Downloads（唯一前綴、SHA256SUMS、SOURCE_MAP），並自我校驗。
# 來源：git diff --name-only <base>..HEAD、未 commit 的改動（含未追蹤）、CHANGED_OUTSIDE_REPO.txt 列出的 repo 外檔案。
# 排除（並列出）：*.env、token／secret／password、clipboard snapshot、*.cast／*.mp4（只記 SHA256）、
#   ai_models 底下 LoRA／RVC、模型權重副檔名、超過 200 MB 的檔案、含私鑰／token 樣式內容的文字檔。
# 不覆寫 Downloads 既有同名檔；校驗失敗 exit 1。
# 環境變數：FINISH_DEST（預設 ~/Downloads，測試用）、FINISH_OUTSIDE_LIST（預設依 task_tag 推導）。
set -uo pipefail

TAG="${1:-}"; BASE="${2:-}"
if [[ -z "$TAG" || -z "$BASE" ]]; then
  echo "用法: tools/finish.sh <task_tag> <base_commit>" >&2; exit 2
fi
[[ "$TAG" =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "task_tag 只允許英數、底線、點、連字號" >&2; exit 2; }

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO" || exit 2
git rev-parse --verify "${BASE}^{commit}" >/dev/null 2>&1 || { echo "base_commit 無效: $BASE" >&2; exit 2; }

DEST="${FINISH_DEST:-$HOME/Downloads}"
TS="$(date +%Y%m%d_%H%M%S)"
PFX="${TAG}_${TS}"
MAXB=$((200*1024*1024))
# m17_p12 -> coding_agent/m17/p12/CHANGED_OUTSIDE_REPO.txt
OUTLIST="${FINISH_OUTSIDE_LIST:-$REPO/coding_agent/${TAG/_//}/CHANGED_OUTSIDE_REPO.txt}"

mkdir -p "$DEST" || { echo "無法建立 $DEST" >&2; exit 1; }
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT

# 1) 收集來源（絕對路徑，去重）
{
  git diff --name-only -z "${BASE}..HEAD" | xargs -0 -r -I{} printf '%s\n' "$REPO/{}"
  git ls-files -z -m -o --exclude-standard | xargs -0 -r -I{} printf '%s\n' "$REPO/{}"
  [[ -f "$OUTLIST" ]] && grep -v '^[[:space:]]*$' "$OUTLIST" | grep -v '^#' || true
} | sort -u > "$WORK/all.txt"

# 2) 分類
: > "$WORK/copy.txt"; : > "$WORK/excluded.txt"; : > "$WORK/missing.txt"; : > "$WORK/hashonly.txt"
while IFS= read -r f; do
  [[ -z "$f" ]] && continue
  if [[ ! -e "$f" ]]; then echo "$f" >> "$WORK/missing.txt"; continue; fi   # 已刪除或不存在
  if [[ -d "$f" ]]; then echo "$f|directory(只收檔案)" >> "$WORK/excluded.txt"; continue; fi
  base="$(basename "$f")"; lower="$(printf '%s' "$f" | tr 'A-Z' 'a-z')"; lbase="$(printf '%s' "$base" | tr 'A-Z' 'a-z')"
  reason=""
  case "$lbase" in
    *.env|.env|.env.*|*.env.*|server.env) reason="env 檔";;
    *.cast|*.mp4) reason="錄影檔(只記 SHA256)"; ;;
    *.safetensors|*.gguf|*.ckpt|*.pth|*.pt|*.onnx|*.pkl|*.bin) reason="模型權重副檔名";;
    *token*|*secret*|*password*|*passwd*|*credential*|id_rsa*|*.pem|*.key) reason="token/密鑰檔名";;
    *clipboard*|*klipper*) reason="clipboard snapshot";;
  esac
  if [[ -z "$reason" && "$lower" == */ai_models/* && "$lower" =~ (lora|rvc) ]]; then reason="ai_models 底下 LoRA/RVC"; fi
  if [[ -z "$reason" ]]; then
    sz=$(stat -c %s "$f" 2>/dev/null || echo 0)
    if (( sz > MAXB )); then reason="超過 200 MB (${sz} bytes)"; fi
  fi
  if [[ -z "$reason" ]] && grep -Iq . "$f" 2>/dev/null; then
    if grep -Eqs -- '-----BEGIN [A-Z ]*PRIVATE KEY-----|(^|[^A-Za-z0-9])(sk-[A-Za-z0-9]{32,}|ghp_[A-Za-z0-9]{30,}|xox[baprs]-[A-Za-z0-9-]{20,}|AKIA[0-9A-Z]{16})' "$f"; then
      reason="內容疑似含私鑰/token"
    fi
  fi
  if [[ -n "$reason" ]]; then
    echo "$f|$reason" >> "$WORK/excluded.txt"
    [[ "$reason" == 錄影檔* ]] && echo "$f" >> "$WORK/hashonly.txt"
  else
    echo "$f" >> "$WORK/copy.txt"
  fi
done < "$WORK/all.txt"

# 3) 扁平複製（不覆寫）
SUMS="$DEST/${PFX}_SHA256SUMS.txt"; MAP="$DEST/${PFX}_SOURCE_MAP.txt"
for p in "$SUMS" "$MAP"; do [[ -e "$p" ]] && { echo "目標已存在，拒絕覆寫: $p" >&2; exit 1; }; done
: > "$WORK/copied.txt"; : > "$WORK/skipped.txt"
{
  echo "# SOURCE_MAP  tag=$TAG  ts=$TS  base=$(git rev-parse --short "$BASE")  head=$(git rev-parse --short HEAD)"
  echo "# flattened_name <- source_path"
} > "$WORK/map_copied.txt"
while IFS= read -r f; do
  rel="${f#"$REPO"/}"; [[ "$rel" == "$f" ]] && rel="${f#/}"
  flat="$(printf '%s' "$rel" | sed 's#/#__#g; s#[[:space:]]#_#g')"
  out="$DEST/${PFX}_${flat}"
  if [[ -e "$out" ]]; then echo "$f|目標已存在，未覆寫" >> "$WORK/skipped.txt"; continue; fi
  if cp --update=none -- "$f" "$out"; then
    echo "${PFX}_${flat}" >> "$WORK/copied.txt"
    echo "${PFX}_${flat} <- $f" >> "$WORK/map_copied.txt"
  else
    echo "$f|複製失敗" >> "$WORK/skipped.txt"
  fi
done < "$WORK/copy.txt"

# 4) SHA256SUMS（只含已複製檔）與 SOURCE_MAP（含排除清單與僅記 SHA256 的錄影）
( cd "$DEST" && xargs -r -d '\n' sha256sum -- < "$WORK/copied.txt" ) > "$SUMS"
{
  cat "$WORK/map_copied.txt"
  echo; echo "## EXCLUDED (not copied)"
  [[ -s "$WORK/excluded.txt" ]] && sed 's/|/  # reason: /' "$WORK/excluded.txt" || echo "(none)"
  echo; echo "## HASH-ONLY (cast/mp4, sha256 recorded, file not copied)"
  if [[ -s "$WORK/hashonly.txt" ]]; then while IFS= read -r h; do sha256sum -- "$h"; done < "$WORK/hashonly.txt"; else echo "(none)"; fi
  echo; echo "## SKIPPED"
  [[ -s "$WORK/skipped.txt" ]] && sed 's/|/  # reason: /' "$WORK/skipped.txt" || echo "(none)"
  echo; echo "## MISSING (listed but not on disk)"
  [[ -s "$WORK/missing.txt" ]] && cat "$WORK/missing.txt" || echo "(none)"
} > "$MAP"

# 5) 自我校驗（SHA256SUMS 自己與 SOURCE_MAP 不在 sums 內）
echo "== sha256sum -c ($SUMS) =="
( cd "$DEST" && sha256sum -c "$(basename "$SUMS")" ) > "$WORK/check.txt" 2>&1; rc=$?
tail -n 5 "$WORK/check.txt"; grep -c ': OK$' "$WORK/check.txt" | sed 's/^/OK 數: /'
NCOPY=$(wc -l < "$WORK/copied.txt")

echo "== 總結 =="
echo "目的地:     $DEST"
echo "前綴:       $PFX"
echo "已複製:     $NCOPY 個檔案"
echo "排除:       $(wc -l < "$WORK/excluded.txt") 個"; [[ -s "$WORK/excluded.txt" ]] && sed 's/^/  - /; s/|/  # /' "$WORK/excluded.txt"
echo "僅記 SHA256: $(wc -l < "$WORK/hashonly.txt") 個"
echo "略過(已存在): $(wc -l < "$WORK/skipped.txt") 個"; [[ -s "$WORK/skipped.txt" ]] && sed 's/^/  - /; s/|/  # /' "$WORK/skipped.txt"
echo "不存在:     $(wc -l < "$WORK/missing.txt") 個"
echo "SHA256SUMS: $SUMS"
echo "SOURCE_MAP: $MAP"
if (( rc != 0 )); then echo "FINISH FAIL: sha256sum -c 失敗 (rc=$rc)" >&2; cat "$WORK/check.txt" >&2; exit 1; fi
echo "FINISH OK: sha256sum -c 全數通過 (rc=0)"
exit 0
