#!/bin/bash
# usage: b2a_chair.sh <cli> <job>
B2=/mnt/c/ai_projects/workstation_ops/coding_agent/phase_b/b2
P="請使用 create 組的 MCP 工具（run_bpy、audit_mesh、render_views、export），job 名稱用「$2」。任務：用 bpy 做一張低多邊形椅子（座面、4 支椅腳、椅背，每個部件都是封閉的方塊 mesh，單位公尺，總高約 0.9，縮放要套用成 1，建立 UV）。流程：1) run_bpy 建模；2) audit_mesh 必須 PASS，若 FAIL 依 items 修正後再稽核；3) 稽核通過後 render_views 渲染四視角（resolution 512）；4) export 匯出 glb。最後用幾句話回報：audit 的 verdict、四張圖的路徑、glb 路徑與 reimport_ok。除了這些工具不要用其他方式寫檔。"
code-run $1 /mnt/c/ai_projects/.agent_targets/rt_repo "$P" --profile create --task-id "b2a-$2-$(date +%H%M%S)" --timeout 1500 > $B2/chair_$1.out 2>&1
echo "$1 rc=$?" >> $B2/chair_summary.txt
