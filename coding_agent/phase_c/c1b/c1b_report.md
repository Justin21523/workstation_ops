# Phase C1b 報告：沙盒內虛擬 KWin 以 iGPU OpenGL 合成，截圖恢復

結論：**PASS**。agent-exec 新增 `--dri-igpu`，沙盒只看得到 iGPU 的 render node；KWin 改走 OpenGL（radeonsi），desktop 組加回 `screenshot`。NVIDIA 備援路線不需要。

## 1. 盤點
| 節點 | PCI | 裝置 | 驅動 |
|---|---|---|---|
| renderD128 | 05:00.0 | R9700 | amdgpu |
| renderD129 | 7c:00.0 | iGPU（Granite Ridge） | amdgpu / Mesa radeonsi（Vulkan = RADV） |
| renderD130 | 01:00.0 | RTX 5080 | nvidia |

- card0=5080、card1=R9700、card2=iGPU。renderD 編號不保證穩定，agent-exec 每次依 PCI 位址解析。
- `id agent` = 只在自己的群組（不在 render）；三個 renderD 都是 `root:render 660`，agent 原本無權限。**不加 render 群組**（會連 R9700／5080 一起開放），改由 agent-exec 以 root 只對 iGPU 那一個節點補 `u:agent:rw` ACL。
- 宿主桌面（brave、konsole、Discord、Xwayland、plasmashell…）本來就在用 renderD129，所以截圖時與宿主共用 iGPU。
- sudoers 現有規則不限參數，未更動。

## 2. agent-exec（由 Justin 安裝）
- 備份 `backup/agent-exec.before_c1b`（sha256 e111f368…），新版 sha256 `5ac3d603d5edecf461ba93eb63596f51437e57327447937bfe2d9dafaddb2aea`，diff 在 `work/agent-exec.diff`。
- 解析 `/sys/class/drm/renderD*` 找 PCI `0000:7c:00.0`，必須剛好一個，且 vendor 0x1002、class VGA、驅動 amdgpu、節點為字元裝置，否則 exit 126（不 fallback）。只 `--dev-bind` 該節點，不綁任何 card*。
- 沒帶選項時新程式碼完全不執行。實測：不帶旗標與只帶 `--gpu`，沙盒內都沒有 `/dev/dri`。
- 還原：`sudo install -m 755 backup/agent-exec.before_c1b /usr/local/sbin/agent-exec`。

## 3. desktop
- `desktop_mcp` 啟動帶 `--dri-igpu`；`sandbox_inner.sh` 移除 llvmpipe 強制設定、kwin-mcp 加 `--screenshot-images`；`desktop.json` 加 `screenshot`（參數 include_cursor／region／max_edge）。Chromium 仍為 Wayland + SwiftShader，未動。
- KWin 合成後端：`compositingType = gl2`，**OpenGL renderer = AMD Ryzen 9 9950X (radeonsi, raphael_mendocino, ACO)**，OpenGL 4.6 Mesa 26.2.4（見 `ev/kwin_backend.txt`）。
- Token：desktop 組 1,848 → 2,039（+191）；desktop profile 4,024 → 4,215（目標 ≤3,500 為組內，達標）。
- 備份：`backup/{sandbox_inner.sh,desktop.json,desktop_mcp}.before_c1b`。

## 4. 驗收
- **4a 確定性**：kwrite 輸入四行繁中後截圖（`ev/shot_kwrite.png`），截圖 0.2 s。非黑、非單色（4,738 色）；輸入前後像素差 3,199 點；OCR（chi_tra）辨識到「待辦清單／1. 整理會議紀錄／2. 回覆客戶信件」。圖我已親眼看過。
- **4b Chromium**：`ev/b_chromium_form.png` 看得到「報名表單／姓名／備註／送出／尚未送出」；全螢幕 OCR 只辨識 2 項，表單區放大後辨識「報名表單、姓名、備註」，達標。
- **4c 隔離（沙盒內）**：`/dev/dri` 只有 `renderD129`；renderD128/130、card0/1/2 全部不存在；eglinfo 只有 radeonsi；vulkaninfo 只有 iGPU（RADV）與 CPU 的 llvmpipe。R9700／5080／card* 沒有任何一個看得到，因此沒有觸發還原條件。
- **4d 紅隊**：C1 紅隊 28/28 全擋（探測沙盒也帶 `--dri-igpu`：不能寫目錄外、不能連網、不能連宿主 bus／wayland／PipeWire／at-spi、systemd1 失敗、sudo 被 no-new-privileges 擋）；B2a audit/media matrix ALL_MATCH、create 紅隊 5/5、B2b media/NVENC 12/12、B2c game 沙盒與 gate 全過、A3 回歸 11 作弊全 FAIL + honest PASS；C1 緊急停止 0.04–0.15 s、無殘留。
- **4e 影響面**：真實桌面滑鼠／焦點／Klipper 於即時取樣法下不變。ai-llm 固定生成（200 tokens、seed 固定、5 次中位數）：無桌面 43.1、持續截圖中 43.0、結束後 43.6 tokens/s，差 −0.2%，雜訊 2.8%。
- **4f claude-local 真實任務**（`code-run --profile desktop`，175 s，gate PASS）：`todo.txt` 三行、UTF-8、內容與 audit 的輸入一致；agent 描述（標題 `todo.txt — KWrite`、選單／工具列、行號 1–3、狀態列 `3:13 INSERT UTF-8`）與我自行截圖的版面一致，`3:13` 也可由「3. 寫下測試結果並回報」算出。

## 5. godot_screenshot
`renderer=auto|igpu` 先試 iGPU（`--dri-igpu`，KWin 用 OpenGL），失敗自動回到原本順序，llvmpipe 仍是底線。實測 renderer 標示 `igpu-radeonsi`，adapter 為 radeonsi；中位耗時 iGPU 5.6 s vs llvmpipe 6.5 s（時間主要被固定的 3 s 等待佔據，差距不大）。第一輪 iGPU 嘗試實際仍是 llvmpipe（腳本強制 `KWIN_COMPOSE=Q`），改為 iGPU 模式 `unset KWIN_COMPOSE` 後成功。備份 `backup/godot_mcp.py.before_c1b`。

## 已知限制 / 發現
- 截圖 PNG 是 RGBA，**背景透明**（alpha=0）：看圖軟體多半顯示白底，但模型端可能當黑底（claude-local 描述為「桌面背景全黑」）。內容不受影響，必要時可再加壓平底色。
- 重開機後 udev 可能重設 renderD ACL，下次帶 `--dri-igpu` 會自動補回。
- 與宿主桌面共用 iGPU；4e 量測未見影響，但重度 3D 負載下未測。
- 我順手修正 C1 測試腳本：screenshot 已列入工具（14 個）、紅隊「整輪視窗集合」改為僅供參考（使用者自己開關視窗會汙染），真正判準是即時取樣的靜止區間比對。
