# Phase C2 實體軌道 — 中止報告（停止條件觸發：Klipper 被污染）

**狀態：本輪在 4a 中止。`/mcp/real` 沒有接進閘道，也沒有加進任何 profile。** 已執行 `real-desktop-kill`，STOP 旗標仍為設定狀態（`real-desktop-kill --clear` 解除）。

## 發生什麼事
1. 步驟 4a 的第一次真實打字測試，`type_text` 走「剪貼簿貼上＋事後重建 Klipper 歷史」。
2. 重建時以 `busctl ... setClipboardContents` 逐筆把歷史塞回去；歷史裡有一筆 174,821 字（>128 KB）的內容，超過單一參數長度上限，丟出 `OSError: Argument list too long`。
3. 此時 Klipper 歷史已被 `clearClipboardHistory` 清空，只回填了一部分 → **使用者的 Klipper 歷史被破壞**，符合停止條件「Klipper 被污染」。
4. 我立即執行 `real-desktop-kill`（STOP 旗標＋殺後端，0.063 s），並停止測試。
5. 沒有動到 `~/agent_real_test/` 以外的檔案（該目錄目前是空的；`c2.txt` 沒有存成）。沒有對敏感視窗輸入，沒有收據相關測試。

## 補救（已完成並驗證）
從 `~/.local/share/klipper/history3.sqlite` 與 WAL 的唯讀複本，取清除前最後一個完整提交（20 筆），用 QtDBus（沒有參數長度限制）回填。結果 18 筆與還原前逐筆一致（`identical=True`）。排除了兩筆我自己造成的污染：測試貼上的文字，以及我在盤點時用 `wl-copy "orig"` 探測剪貼簿留下的 `orig`（那是我在進入閘道測試之前的失誤，已一併移除）。目前剪貼簿內容為使用者原本最後一次複製的文字。若你發現歷史少了東西，原始複本在 scratchpad（`klrec/`），不在 repo。

## 完成的部分
- 0a：desktop／godot 截圖已壓平成不透明 RGB（底色 #303030）；claude-local 重測描述背景為「深灰」，不再說全黑。0b：CURRENT_STATE 已 push（d8706f4）。
- 1：兩個套件以 `--ignore-scripts` 安裝並鎖版（`@avifen/computer-use-linux` 0.7.67、`agent-desktop` 1.4.0，tgz 與二進位 sha256 見 `src/`）。postinstall 只是從 GitHub release 下載（avifen）或驗證隨包二進位（agent-desktop），已檢視。doctor：uinput 可讀寫（justin 已有 input 群組與 ACL，**沒有改任何群組**）、RemoteDesktop／ScreenCast／Screenshot portal 可用、AT-SPI bus 可用、KWin 視窗腳本可用。`~/.config/klipperrc` 不存在（預設設定，沒有 SyncClipboards）。
- 2（部分，未接線）：`real_gate.py`（L1/L2/L3 分級、敏感視窗攔截、截圖塗黑、Discord 反應核准＋一次性收據、雜湊鏈稽核、STOP 旗標）、`real_overlay.py`（角落浮層；實測截圖時隱藏、操作時顯示）、`real-desktop-kill`。8 個工具約 750 token（目標 ≤2,500）。截圖與視窗列表已實測可用。

## 未完成、以及原因
- 4a–4h、步驟 3（profile／code-run 旗標／opencode deny）、agent-kill 串接、步驟 5 清理：中止後未做。
- **設計缺陷（必須先解決才能重跑）**：
  1. 無法設定 `x-kde-passwordManagerHint=secret`：本機 `wl-copy` 2.2.1 一次只能設一個 MIME 型別，Qt 在背景無法擁有選取區。沒有這個旗標，Klipper 一定會記錄貼上的文字。
  2. 因此「事後重建 Klipper 歷史」是唯一補救，但它是破壞性操作（先清空再回填），任何一步失敗就會丟資料——這次就是。**不應再用**。
  3. 較安全的替代：改用 AT-SPI EditableText／backend 的 type_text（不碰剪貼簿），或自寫 Wayland data-control 用戶端以設定 hint；兩者都需要你決定方向。
- **W2 核准的限制**：既有 W2 按鈕只存在於 Hermes gateway 內（discord-guard plugin），非 Hermes 的 agent（claude-local 等）沒有路徑顯示按鈕；改 plugin 需要重啟 `hermes-gateway.service`（規定不可碰）。我寫的 gate 改用「在 Discord 訊息上按 ✅／❌ 反應」，由 Hermes bot 的 REST 發卡片並輪詢，只認你的帳號。這與「沿用既有 W2、不另造」有出入，尚未實測（需要你在手機上按）。
- 另一個誠實的限制：real 後端以 justin 身分執行，若 agent 本身有 shell，理論上可繞過檔案型的 gate；真正強隔離只在 C1 沙盒。

## 需要你決定
1. 打字方式：(a) AT-SPI／無剪貼簿路徑（可能對 Kate 的編輯區無效，需試）；(b) 自寫 data-control 用戶端；(c) 放棄繁中貼上，real 軌道只做 ASCII。
2. L3 核准：接受「Discord 反應」方式，或授權我擴充 Hermes plugin 並重啟 hermes-gateway。
