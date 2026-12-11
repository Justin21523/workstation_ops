# M17 D2（P2-0）報告
## 結論
沙盒桌面外觀與實體桌面一致（邏輯 2259×1271、scale 1.7、Breeze Dark、字型 fc-match 四項全同）；單一座標換算模組 `coordmap.py` 已接入 desktop_mcp，20 點實測誤差皆 ≤0.65 px（軸向 ≤0.5）。iGPU fMP4 錄影完成。**未完成／待確認**：(b) 實體桌面選單字高比對、Justin 肉眼簽核、real_gate 的換算（root 鎖定，未改）。
## 步驟 0：openclaw security audit（asudo + nsenter 進 gateway 命名空間，未 --fix）
1 critical、6 warn、1 info，全文 `evidence/openclaw_audit.txt`。critical：`plugins.extensions_no_allowlist`（discord，plugins.allow 未設）。warn：trusted_proxies_missing、exec security full、hooks.default_session_key_unset、multi_user_heuristic、state_dir perms 750、tools_reachable_permissive_policy。僅回報，未修。
## 步驟 1：外觀繼承
唯讀白名單複製（appearance_snapshot.py → mcp-desktop/appearance/ → sandbox tmpfs XDG_CONFIG_HOME，由 dbus-run-session shim 呼叫 sandbox_init.py）。實體 ~/.config 未改、未鎖；theme_guard SHA256+mtime 前後相同。偏差：kwin `--scale` 只會放大尺寸，實際 scale 改由 `kwinoutputconfig.json` 設定；以 XDG_CONFIG_DIRS＋複製達成，不用環境變數覆蓋整個 fontconfig。XWayland 的 Xft.dpi=163 只寫入 .Xresources（虛擬 KWin 不啟動 Xwayland，未實測）。
## 步驟 2：coordmap
單檔單公式（連續座標，半格進位）。誤差：1.7× 原圖 0.499/0.583、實體尺寸圖 0.467/0.627、1.0× 對照 0.498/0.649（軸向／歐氏最大，px）。desktop_mcp 新增 `mouse_click(image_x,image_y)`；x,y 維持邏輯座標，兩者並給會被拒絕。其他自換算：real_gate.py L355/409/1066/1195（L1195 為 int() 截斷）→ `evidence/real_gate_proposed_patch.md`，需 Justin root 重跑，未實測。kwin-mcp 上游內部換算不動。
## 步驟 3：外觀比對
沙盒四個 app＋GTK4 視窗，皆 1200×800 邏輯。(a) 色彩對 kdeglobals 通過；(c) 無白底視窗通過。(b) 實體端未測：實體 Dolphin/Konsole 被全螢幕 Brave 蓋住、Kate/System Settings 未開，不得操作實體桌面。請 Justin 把四者置於可見後執行 `tools/host_compare.py`（唯讀截圖）。對照圖 `shots/side_by_side_d2.png`（含私人內容，不進 git）。
## 步驟 4：錄影
`varenderD129h264enc`（iGPU renderD129，fdinfo 確認 0000:7c:00.0）；`vah264enc` 綁 R9700，未使用。因沙盒無 PipeWire，改以 kwin-mcp 截圖餵 gst-launch（偏離規格，已註記）。kill -9 編碼器後 part1 仍可解碼（54 幀／13.5 s／27 moof）；part2 197 幀／49.25 s。5080 記憶體恆為 367 MiB（非本錄影，recorder 不在其程序列表）；R9700 使用率 3–4%、VRAM 不變。
## 步驟 5：安全
實體視窗數／id、Klipper hash、fcitx5、白名單 SHA256 前後一致；四個 app 皆 kill -9 後沙盒視窗歸零。
## 已知問題
Konsole 畫面有 SHELL 警告（已於 sandbox_inner.sh 修正，影片未重錄）；mcp-desktop 變更尚未在其自身 repo commit（副本在 d2/tools/）；app dpr 在 1.7× 為 2.0，實體端未測。
## 補充（Justin 簽核與授權後）
Justin 看過對照圖，OK；授權後續可操作實體桌面視窗（調整大小／最大化）。已用 kdotool 把實體 Dolphin（取消最大化→1200×800）與 Konsole（1200×800）調成與沙盒同邏輯尺寸，唯讀截圖比對後原樣還原（Dolphin 最大化、Konsole 1473×928）。結果：Dolphin 標題文字高 19/19 px（差 0）；Konsole 因標題內容不同無法逐字比較（目視字型大小相同）；選單列因實體有、沙盒沒有，無法同內容比較；System Settings 實體端未開，未比。故 (b)「≤1 px」只有 Dolphin 標題列成立，其餘未達成，如實記錄。未啟動任何實體 app（避免寫入設定），未寫 Klipper，kdeglobals SHA256 未變。
### 補測（Justin 同意開實體 System Settings）
實體 System Settings 與 Kate 調為 1200×800 對照：標題列底色兩邊皆 (41,44,48)；Kate 選單列文字高 44/44（相同）；標題文字高 System Settings 19/19，Kate 17/15（標題內容不同）；並排圖目視字型、間距、配色一致。像素差>1 的項目都因內容不同而非同條件，仍不能嚴格宣稱「≤1 px」全數成立。結束後關閉我啟動的 System Settings，Kate 還原位置；實體視窗數 8、Klipper、fcitx5、白名單 SHA256 皆未變。
