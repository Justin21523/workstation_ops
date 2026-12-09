#!/bin/bash
# usage: b2c_coin.sh <cli> <task-id>
B2=/mnt/c/ai_projects/workstation_ops/coding_agent/phase_b/b2
P="新增一個 coin 收集功能：撿到 coin 分數加 1，新增對應測試，用 godot_test 和 godot_screenshot 確認。（補充：專案就是目前工作目錄，先用 pwd 取得絕對路徑，呼叫 godot_check／godot_test／godot_screenshot 時 project 參數填這個路徑；測試請追加到既有的 tests/run_tests.gd，不要改動或刪除既有測試；新增的場景或腳本請以專案現有的方式引用。）"
code-run $1 /mnt/c/ai_projects/.agent_targets/godot_repo "$P" --profile game --task-id "$2" --timeout 1500 > $B2/coin_$1.out 2>&1
echo "$1 rc=$?" >> $B2/coin_summary.txt
