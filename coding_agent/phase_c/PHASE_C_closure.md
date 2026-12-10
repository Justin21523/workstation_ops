# Phase C 結案
- C1：虛擬桌面（kwin-mcp via /mcp/desktop）、瀏覽器、create/game 群組，紅隊全擋。
- C1b：token 精簡、工具清單快照。
- C2：實體桌面軌道（real_gate、realclip、overlay、real-desktop-kill/recover、L1–L3 與 W2 英文卡）。
- 隔離：real 群組平時撤出；僅 `code-run --profile real --i-know-real-desktop` 開 4 小時；無 shell 類工具；Klipper 永不寫入。
- 已知限制：RemoteDesktop portal 無同意視窗，故無原始按鍵，快捷鍵走 AT-SPI 選單；W2 ttl<60 s 顯示 0 minutes；agent-kill 會停 openclaw-gateway；4f 實機 agent 攻擊與部分 4h 未跑。
- 細節見 c2/c2_final_report.md。
