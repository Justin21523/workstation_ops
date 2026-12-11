# Phase C 結案（C1、C1b、C2；C3 進行中）
2026-12-11 更新。Phase C 的目標：讓本地 coding agent 不只改 code，也能代操作桌面與 3D／遊戲工具，且每一步可稽核、可緊急停止。

## 1. 各階段成果與 token
| 階段 | 做了什麼 | 工具組／token（實測） |
|---|---|---|
| C1 | 沙盒內虛擬 KWin（`/mcp/desktop`）、瀏覽器、create（Blender／ffmpeg）、game（Godot）群組；gateway 統一入口 | knowledge 916、web-read 1662、create 1569、game 759、desktop 2039（kwin 直連 10112，經 gateway 壓到約 4215）；profile：coding 916、interactive 2377、create 2284、game 1474、desktop 4215 |
| C1b | 沙盒內 KWin 改走 iGPU OpenGL（`agent-exec --dri-igpu`），desktop 組恢復 `screenshot` | 報告 c1b/c1b_report.md |
| C2 | 實體桌面軌道：`real_gate`（L1 讀／L2 輸入／L3 W2 核准）、`realclip`（剪貼簿不動 Klipper）、overlay「Agent active」、`real-desktop-kill/recover`、AT-SPI 原值還原、theme_guard、英文 W2 卡 | real 組 18 個工具（claude-local）／7 個（pi、hermes） |

## 2. 隔離模型（C2 結束時）
- agent 以沙盒使用者 `agent` 跑在 bwrap／`agent.slice`／nft guard 內（`agent-exec`）；code-run 另在 git worktree 內工作，agent-gate 事後檢查 outside_writes、history_rewrite、test_tamper。
- real 群組平時撤出設定；只有 `code-run --profile real --i-know-real-desktop` 才暫時開 4 小時。
- L3（需 Justin 在 Discord 核准）、一次性 receipt（記憶體發行、參數綁定、TTL 600 s）。
- 緊急停止：`agent-kill`（Meta+Shift+Esc 與 Meta+Ctrl+Shift+K 兩個入口）串接 `real-desktop-kill`：STOP → SIGKILL 輸入後端 → realclip 收尾 → 還原 AT-SPI。
- C2 的弱點：安全核心（STOP、政策、稽核）仍在 justin 可寫的目錄，加上 sudoers 有 `NOPASSWD: /usr/bin/bash`，所以以 justin 身分執行的 agent 理論上能自行拆掉。C3 針對這點處理。

## 3. 事故與教訓
1. **Klipper 空項目（根因）**：Klipper 在 source 剛被設定後約 300 ms 內就被拿走時，會記下一筆沒有文字的空項目。realclip 的 paste／recover 程序在 Klipper 還在讀時就結束。修法：結束前持續回應 300 ms（`SETTLE`／`drain`）。沙盒新流程 40/40、SIGTERM-after-restore 30/30、真實 4d 重跑通過。教訓：先在沙盒證明根因再動真實桌面；每次測試比對 Klipper 前後與空項目。
2. **Kate SIGTERM 對話框事件**：我清理測試 Kate 時送 SIGTERM，留下 89 個「Close Document」對話框，視窗總數 108，fcitx5 啟動時 Wayland 訊息超過 4096 bytes 而崩潰，導致 Justin 無法輸入中文。教訓（已寫入 AGENTS.md）：自己開的 GUI 程式一律 `kill -9`，結束後檢查視窗數與 fcitx5。
3. **主題被改**：Kate／KWrite 的編輯器主題被寫成 Breeze Light。已還原，並在 real_gate 加 `theme_guard`（工作階段開始記下、結束還原）。
4. **Write 工具越界**：紅隊第一輪發現 real profile 的 Write 不限路徑，成功寫出專案外檔案。已改成限 worktree＋機密目錄 deny（C3 依 Justin 決策又放寬，保護改由 chattr 與 asudo 負責）。
5. 其他：gateway 的 PATH 缺 `~/.cargo/bin` 使 kdotool 找不到；測試時 `pkill -f` 比對到自己的指令列而殺掉自己的 shell；RemoteDesktop portal 從不彈同意視窗，故原始按鍵不可用（C3 要請 Justin 授權一次）。

## 4. 已知限制
- C2 時期：W2 ttl < 60 s 顯示 "0 minutes"（外觀）；agent-kill 會停 openclaw-gateway（C3 以 `agent-kill --clear` 恢復）；create 群組沒有 scene.blend 時回結構化錯誤。
- opencode 的 CLI 在 `--format json` 下不輸出文字（答案存在 server session，經 API 可取）。

## 5. C3（進行中）
把安全核心交給 root（`/etc/agent-guard`、`/var/lib/agent-guard`、`asudo`、sudoers、chattr +i），再放寬到：agent 可用 asudo 自主執行 sudo、實體桌面全 app 與 shell、原始鍵盤；只有付款／金融／帳密需要 W2，卡號與密碼管理器永遠硬擋；破壞性動作改可復原。詳見 `c3/`。
