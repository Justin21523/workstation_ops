# real_gate.py 其他自行換算座標的位置（root 鎖定，D2 未修改；供 Justin 下次 root bootstrap 評估）
檔案：/usr/local/lib/agent-guard/real_gate.py（chattr +i）
- L355/L409-410：`_shot["cap_per_img"]`、`_shot["logical_per_img"] = ls[0]/im.width`（自算縮放比）
- L1066：`pt = float(a["x"]) * _shot["logical_per_img"]`（用於 ACL/區域判斷，連續座標，無取整規則）
- L1195：`x=int(float(a["x"]) * _shot["cap_per_img"])`（**int() 截斷**，對照 coordmap 的「連續座標、半格進位」會產生最大約 1 px 的偏差）
建議：改為 `import coordmap`（/mnt/c/ai_tools/mcp-desktop/coordmap.py），以 `coordmap.image_to_logical` + `coordmap.to_int_click` 取代上述三處，刪除 `_shot` 比例欄位。
未驗證：此建議未在 real_gate 實測（不得修改該檔）；實測需 Justin 執行 root bootstrap。
