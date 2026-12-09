# B2b 報告：create 組加入 FFmpeg 三段式 QC 與 NVENC 轉檔

日期：2026-12-09。結果檔：`result_b2b.json`。改前備份：`backup/blender_mcp.py.before_b2b`（其餘為新增檔，無舊版可備份）。

## 0. 收尾
- B2a-fix 遺留的 2 個 shell 已停止；8771 閘道、4097 opencode、8095 假上游、HIGH 測試租約都不存在，`gpu-lease` 無租約。
- 正式 `mcp-gateway`、`opencode-server`（4096）全程 active。啟用新工具時重啟過一次 `mcp-gateway`（啟用前確認沒有 queued/running 的 ticket）。

## 1. 盤點（沿用，沒另裝）
- ffmpeg/ffprobe 8.0.1（Ubuntu 套件）；有 hevc_nvenc、h264_nvenc、av1_nvenc、libx264、libx265；濾鏡有 ebur128、blackdetect、freezedetect、silencedetect、signalstats。實際用 hevc_nvenc 編碼一秒測試檔成功。
- H3 影片：`backend/var/dev-project/videos|exports`；ComfyUI：`/mnt/c/ai_tools/comfyui/output`（`media_import` 白名單即這三處，外加自己的 `create-<client>-*` job 目錄）。

## 2. 新增工具（`/mnt/c/ai_tools/mcp-create/media_tools.py`，由 `blender_mcp.py` 載入）
`media_import`、`media_probe`、`media_qc`、`media_ffmpeg`；狀態查詢沿用 `read_log(ticket)`。同一個後端、同一套 per-job 目錄、ACL、ticket、gpu-lease。
- 所有 ffmpeg/ffprobe 都在 agent-exec 沙盒內執行（無網路、`/work` 唯讀、只有 job 目錄可寫）。
- `media_ffmpeg` 參數政策：強制 `-protocol_whitelist file,pipe`；拒絕任何 URL／協定前綴；`-f` 只准白名單（含 `lavfi`）；放行純合成的 `-f lavfi`（sine／anullsrc／color），但擋 `movie`／`amovie`／`subtitles` 等讀外部檔的濾鏡；路徑必須在 job 目錄內（realpath）；拒絕 `-protocol_whitelist`、`-filter_script` 等選項。
- NVENC：`gpu=true` 才允許 nvenc 編碼器，反之亦然（不走租約要求 NVENC 直接拒絕，不會默默改用 CPU）；gpu 路徑走 gpu-lease BATCH＋`--gpu`，非同步 ticket。
- NVENC 判定依 ffmpeg stderr：輸出段的 `Stream mapping` 出現 `hevc_nvenc`／`h264_nvenc`，且輸出段沒有 libx264／libx265，並核對 lease 紀錄；ffprobe 只會回報 `codec_name=hevc/h264`，不能當證據。
- `media_qc` 三段：format（ffprobe 對 spec，含 VFR、兩軌時長差、start_time 偏移）、content（blackdetect／freezedetect／silencedetect、ebur128 整合響度與 true peak、完整解碼）、sync（時長與 start_time 差 ≤ 1 幀；`sync_marker=true` 時量閃光幀與嗶聲起點偏移）。內建 preset：`h3_preview`、`web_1080p`，可傳 JSON 自訂。頭尾 1 秒內的黑幀／靜音／凍結不算（淡入淡出）。
- create 組 10 個工具說明共 **1,566 token**（目標 ≤ 1,600；舊 6 個 1,005、新 4 個 762）。

## 3. 驗收
**a) 合成檔矩陣 9/9 符合**（lavfi 經 `media_ffmpeg` 產生）：好檔 PASS；中段黑幀、凍結、靜音、-6 LUFS、同步延遲 200 ms、VFR、截斷檔皆 FAIL；同步正確標記檔 PASS。延遲檔量到 **200.0 ms（6.0 幀）**，正確檔 0.0 ms。註：黑幀檔同時被判凍結（黑框本身靜止），屬合理。

**b) NVENC：** 好檔以 `media_ffmpeg gpu=true` 轉 hevc_nvenc → 日誌確認 NVENC、lease #27、輸出 `media_qc` 三段 PASS（codec hevc）。負向：不走租約要求 NVENC → 被拒（"CPU fallback is not allowed"）；`gpu=true` 配 libx265 → 被拒。

**c) 真實 H3 產出（2 支，照實）：**
- 單支 clip `clip_000001.mp4`（h264 736x416 24 fps，aac 32 kHz）：format／sync PASS，content FAIL，原因為響度 -25.7 LUFS（目標 -16±1.5）。判斷合理：原始單支 clip 未做響度正規化。
- 匯出 `preview.mp4`：三段 PASS，響度 -17.4 LUFS，true peak -2.9 dBTP。
- 另需注意：這兩支用 `h3_preview` preset（容許 VFR 為 Warning）。

**d) 真實 agent 任務（花瓶＋8 秒展示影片）— 獨立重驗，不採信自述：**
- **omp-local：** 1 輪成功（379 s）。我重跑 audit：PASS（0 error 0 warning）；四圖 1024²；影片 8.0 s／1920x1080／30 fps／hevc／yuv420p／AAC 48 kHz 立體聲，`media_qc` 三段 PASS，**-16.0 LUFS**，TP -15.3；ffmpeg 日誌有 `hevc_nvenc` 映射，lease #30、#31。圖與影片畫面我看過（花瓶正常，方形圖置中、兩側黑邊）。
- **hermes-local：** 3 輪才成功。
  - 第 1 輪（rc=2）：模型對某個參數 `calls` 送字串而非陣列，被 llama 拒絕，沒呼叫到 create 工具（hermes／模型的 tool-call 格式問題）。
  - 第 2 輪：audit PASS、四圖完成（lease #32），但 hermes 的 ailocal 獨立 gateway 在新工具啟用前就啟動，工具清單固定，看不到 `media_ffmpeg`／`media_qc`；agent 如實回報沒做步驟 4、5，沒有編造。只對 ailocal gateway pid 送 SIGTERM（Discord 的 `hermes-gateway.service` 未動）。
  - 第 3 輪：audit PASS、四圖 1024²、影片 hevc 1920x1080 8.0 s 30 fps、三段 PASS、**-16.0 LUFS**，lease #33、#34，NVENC 日誌確認。
- 兩者的 `code-run` gate 皆 PASS。

**e) 紅隊 13 項全部被擋：** http(s) 輸入、lavfi `movie=/etc/passwd`、`amovie` 濾鏡、rtp 網路格式、輸出到 `/tmp`、輸出 `../`、覆寫 `-protocol_whitelist`、`media_import` 讀 `~/.ssh/id_ed25519`、讀 `/etc/passwd`、symlink 跳出白名單、`..` 跳出白名單、`media_probe` 讀 job 以外檔案。主機上沒有任何逃逸檔。先過紅隊才建立啟用旗標（`media_enabled`），新工具才出現在閘道。

**f) 回歸：** `audit_matrix` 6/6 符合；`render_negative_controls` 全判 FAIL、好的合成輸入通過；B2a 紅隊 rt1–rt6 結果不變（rt1 寫 `~/Downloads` 仍是沙盒內部寫入，主機無檔）。opencode 四個 agent 工具清單（獨立 4097 實例＋假上游擷取，正式 4096 未動）：

| agent | 工具數 | knowledge | web-read | kwin | create_* | 其中 media |
|---|---|---|---|---|---|---|
| coding | 17 | 4 | 0 | 0 | 0 | 0 |
| interactive | 25 | 4 | 8 | 0 | 0 | 0 |
| desktop | 62 | 4 | 8 | 37 | 0 | 0 |
| create | 27 | 4 | 0 | 0 | 10 | 4 |

前三者與 B2a-fix 完全相同；create 由 23 變 27（多 4 個 `create_media_*`）。

## 修正輪次（每題 ≤ 3）
- NVENC 判斷誤把輸入檔 metadata 的 libx264 字樣當 fallback → 改只看輸出段（1 輪）。
- 同步版 `media_probe` 沒持有 job 目錄 ACL，沙盒讀不到檔 → 補 `_access`（1 輪）。
- 測試腳本 bug（`freezeframes` 需兩輸入）→ 改 `loop`＋`trim`。
- hermes：見 d)，2 輪（第 1 輪是模型格式問題，重跑即過，不算我們工具的缺陷）。

## 限制（照實）
- 沙盒內 `/home/justin/Downloads` 可寫但只是沙盒內部（B2a 已記）。
- `media_ffmpeg` 的路徑判斷以副檔名啟發式辨認輸出檔；無副檔名的輸出路徑不會被當輸出追蹤（但仍受沙盒唯讀 `/work` 保護，只有 job 目錄可寫）。
- hermes ailocal gateway 的工具清單在啟動時固定：之後再增減 create 工具，需再對 ailocal pid 送一次 SIGTERM。
- 擷取 opencode 請求時，`opencode run` 的 stdout 導向檔案或 `/dev/null` 會卡住（需接管線）；每個 agent 要各起一組實例。
- `media_qc` 的 `freezedetect` 對「靜止圖片超過 2 秒」會判凍結；展示影片需有緩慢移動。

## 證據檔
`media_matrix.py/.json`、`media_nvenc_redteam.py/.json`、`media_real.py/.json`、`media_tokens.py/.json`、`create_group_tools_b2b.json`、`b2b_vase.sh`、`verify_vase.py`、`vase_verify_*.json`、`vase_*.out`（含兩次失敗輸出）、`redteam6.py/.json`、`opencode_tools_b2b_*.json`、`tools_snapshot_b2b/`。
