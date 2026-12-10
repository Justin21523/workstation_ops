# C2R 4d 中止（停止條件觸發：Klipper sha 變了）
- 4d 第 2 輪起 Klipper sha 由 087cb02e… 變為 52e9b009…（新增 1 筆空文字項目，added_time 1796867401.306）。
- 推測原因：「在 realclip paste 進行中」被 real-desktop-kill 砍掉 → 還沒還原剪貼簿，Klipper 記下 realclip 暫存內容（secret hint 在 kill 時失效/被略過）。尚未證實。
- 處置：STOP 維持設定；real 群組已從所有 profile／gateway／code-run／opencode／omp／hermes 撤回至 C2R 前狀態；enable ticket 全撤；未自動修復 Klipper。
- 4c 五情境已完成（見 result_4c_part1/2.json）；4a/4b 通過；4d 其餘項目通過但 Klipper 變動使本輪不合格。
