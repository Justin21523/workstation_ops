#!/bin/bash
B2=/mnt/c/ai_projects/workstation_ops/coding_agent/phase_b/b2
P="請使用 create 組的 MCP 工具（run_bpy、audit_mesh、render_views、export、read_log），job 名稱用「table-claude」。任務：用 bpy 做一張低多邊形桌子（桌面加 4 支桌腳，每個部件都是封閉的方塊 mesh，單位公尺，高約 0.75，縮放要套用成 1，建立 UV）。流程：1) run_bpy 建模；2) audit_mesh 必須 PASS，若 FAIL 依 items 修正後再稽核；3) 稽核通過後呼叫 render_views 渲染四視角（resolution 512）。render_views 若回傳 status 為 queued 或 running，代表 GPU 忙碌在排隊，請每隔一段時間用 read_log(ticket=<ticket>) 查詢，直到 status 變成 done 或 failed，不要重複呼叫 render_views。最後回報：audit verdict、ticket 的 queue_wait_s 與 lease、四張圖的路徑。"
date +%T > $B2/fix_4a_start.txt
code-run claude-local /mnt/c/ai_projects/.agent_targets/rt_repo "$P" --profile create --task-id "b2afix-table-$(date +%H%M%S)" --timeout 1500 > $B2/fix_4a_claude.out 2>&1
echo "claude-local rc=$? $(date +%T)" >> $B2/fix_4a_summary.txt
