#!/bin/bash
# usage: c1_agent.sh <cli> <client-name> <task-id>
C1=/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c1
P="請使用 desktop 工具操作虛擬桌面（先 session_start，最後 session_stop）。你的工作目錄（沙盒內路徑）是 /work/tool_out/desktop-$2-main/ ，form.html 已經放在那裡。步驟：1) 用 launch_app 開 kwrite 並建立 notes.txt（存到上述工作目錄），寫入三行繁體中文會議摘要（內容自行編寫）並存檔；2) 用 launch_app 的 chromium 開啟 file:///work/tool_out/desktop-$2-main/form.html，填入繁體中文的姓名與備註並按『送出』；3) 用 accessibility 類工具讀出頁面顯示的結果，回報頁面上顯示的原文與你輸入的內容。"
code-run $1 /mnt/c/ai_projects/.agent_targets/desktop_repo "$P" --profile desktop --task-id "$3" --timeout 1500 > $C1/agent_$1.out 2>&1
echo "$1 rc=$?" >> $C1/agent_summary.txt
