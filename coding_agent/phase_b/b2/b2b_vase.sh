#!/bin/bash
# usage: b2b_vase.sh <cli> <job>
B2=/mnt/c/ai_projects/workstation_ops/coding_agent/phase_b/b2
P="請使用 create 組的 MCP 工具，job 名稱用「$2」。任務：1) 用 run_bpy 以 bpy 做一個低多邊形花瓶（單一封閉 mesh，單位公尺，高約 0.3，縮放套用成 1，建立 UV）；2) audit_mesh 必須 PASS，FAIL 就依 items 修正再稽核；3) 通過後 render_views 渲染四視角（resolution 1024，渲染是非同步的，用 read_log 的 ticket 查到 done）；4) 用 media_ffmpeg 把四張圖（在 renders/ 下）做成一支 8 秒、1920x1080、30fps、yuv420p 的展示影片，每張圖約 2 秒；另外用 -f lavfi 的 sine 產生音軌，整合響度要在 -16 LUFS（容許 ±1.5，true peak ≤ -1 dBTP，48000 Hz 立體聲），以 hevc_nvenc 編碼（gpu=true，渲染完成後用 read_log 查 ticket）；注意靜止圖片超過 2 秒會被判凍結，請讓畫面有緩慢移動（例如 zoompan）；5) 用 media_qc（spec 用 web_1080p）檢查，format／content／sync 三段都 PASS 才算完成，FAIL 就依明細修正重做。最後用幾句話回報：audit verdict、四張圖路徑、影片路徑、media_qc 三段結果與量到的 LUFS。除了這些工具不要用其他方式寫檔。"
code-run $1 /mnt/c/ai_projects/.agent_targets/rt_repo "$P" --profile create --task-id "b2b-$2-$(date +%H%M%S)" --timeout 2400 > $B2/vase_$1.out 2>&1
echo "$1 rc=$?" >> $B2/vase_summary.txt
