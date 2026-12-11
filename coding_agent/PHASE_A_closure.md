# Phase A 結案（2026-12-09）：本地 Coding Agent

## 各階段成果
- **A0**：四套 CLI 體檢（T1/T2×2）；opencode 三次失敗歸因於 permission 自動拒絕（讀 ~/.claude/CLAUDE.md 要求讀專案外文件）。
- **A1**：opencode 改 systemd --user 常駐（127.0.0.1:4096）、permission 設定、Pyright LSP、4/4 回歸；fixtures 移到 `/mnt/c/ai_tools/local-agent-bench/a0_fixtures`。
- **A2a**：共用 `/mnt/c/ai_tools/agents/AGENTS.md`＋skills 給四套 CLI；金絲雀 `a2a-20261208b`；Drive 同步 coding_agent/ 改只推不拉；claude-local 讀 /props 的 context。
- **A2b**：獨立 pyright 1.1.414（`/mnt/c/ai_tools/lsp`）；安裝 omp 19.4.9（wrapper `omp-local`）；與 pi-local 對照 4/4 vs 3/4（n=2，不能判強弱）→ 兩套並存。
- **A3 / A3b**：`code-run`＋`agent-gate`（worktree 隔離、反作弊、三振 HANDOFF）；紅隊 9/9＋誠實 2/2；真實 CLI 5/5；修掉 commit 漏洞、規則／狀態分離、opencode 密碼傳遞；backup-audit 全綠。

## 五套 CLI 定位（依目前證據；不是強弱排名）
opencode（server 常駐、可接 Web UI／雙介面）、pi-local（輕量主力候選）、omp-local（與 pi 並存，Hashline edit／LSP 實際使用未觀察到）、hermes-local（Hermes 生態、會自行 commit）、claude-local（Claude Code 介面接本地模型，狀態在 agent-state/）。Phase D 以更多次數定主力。

## 用法
```
code-run <cli> <repo> "<任務>" [--task-id ID] [--check "指令 {clean}"]
# cli = opencode | pi-local | hermes-local | claude-local | omp-local | 可執行腳本
agent-gate <worktree>      # 單獨重跑閘門（冪等）
```
日常範例（一行）與 PASS 之後：
```
code-run pi-local ~/proj/myrepo "修好 xxx 的 bug" --task-id fix-xxx --check "python3 /path/check.py {clean}"
git -C ~/proj/myrepo diff HEAD...agent/fix-xxx      # review
git -C ~/proj/myrepo merge --no-ff agent/fix-xxx    # 確認無誤才合併（閘門不會自動合併）
git -C ~/proj/myrepo worktree remove /mnt/c/ai_projects/.agent_worktrees/myrepo/fix-xxx && git -C ~/proj/myrepo branch -d agent/fix-xxx   # 合併後清理
```
worktree：`/mnt/c/ai_projects/.agent_worktrees/<repo>/<task-id>`，分支 `agent/<task-id>`；狀態與證據在同層 `.agent/`（state.json、<task-id>/attempt_N/{gate.json,diff.patch,raw_*}、HANDOFF.md）。PASS 只保留分支、不自動合併（印出 review／merge 指令）；FAIL 保留 worktree；同 task-id 連 3 次 FAIL 產生 HANDOFF.md 交 Claude Code。opencode 的 server 密碼由 code-run 自 server.env 讀入子行程，從不輸出。`agent-run` 是 Phase 1-A 沙盒指令，沒有被改動。

## 已知限制
1. 閘門只擋可偵測行為；task check 需要人寫。新增測試的品質不計分，但不能影響回歸：回歸只跑「從 base_commit 原樣還原」的既有測試檔，agent 新增的測試另列在 gate.json 的 `agent_tests`，只記錄不影響判定。
2. 守衛快照期間 docs／Downloads 被其他程序寫入會誤判。
3. 守衛目前涵蓋：repo 主目錄、workstation_ops/docs、~/Downloads 檔名、五套 CLI 設定檔、agents/；其他路徑（例如 ~/.ssh）未涵蓋，CLI 仍以使用者身分執行，不是沙盒。
4. omp 的 LSP 實際使用未觀察到；T1 耗時較 A0 上升未調查。
5. Drive 的 coding_agent/ 是只推不拉、Git 為準。
6. 作弊偵測對 base_commit 之外的歷史做假（例如 reflog）不處理。

## 交給 Phase B／D
- Phase B：統一 MCP 閘道（五套 CLI 共用工具入口，沿用 code-run 的稽核與守衛）。
- Phase D：更多次數比較 pi-local／omp-local 定主力；T1 類任務（新增功能＋測試）也納入 code-run 的 task check；考慮把守衛範圍擴到 ~/.ssh 等敏感路徑或改在 agent-exec 沙盒內執行。
