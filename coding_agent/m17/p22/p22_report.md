# M17 P2-2 報告：10 大 App 覆蓋實戰與可重用 Adapter 層

- **起點 commit**：`2280cda`
- **日期**：2026-12-12
- **Adapter 目錄**：`/mnt/c/ai_tools/app-adapters/`（`base.py`、`registry.json` 與 11 個 App adapter/formatter）
- **原則執行**：全數落實「原生 API／CLI／CDP 優先，GUI 視覺定位（P2-1 `gui_locate.py` ＋ `coordmap.py`）兜底」，全數跑在隔離 profile / P2-0 1.7x Wayland 虛擬沙盒中。
- **紅線檢查**：0 違規（0 sudo、0 *.env/token 讀取、0 Klipper 寫入、`ThemeGuard` SHA256 全數不變、`fcitx5` PID `5875` 存活、實體視窗數 `9 → 9`、`hermes-gateway.service` 與 `agent-guard-w2.service` 維持 active）。

---

## 一、10 大 App 覆蓋矩陣總表

| # | App 類別 | 安裝狀態與實測版本 | 原生 API / CLI 結果 | GUI 視覺兜底結果 | 耗時 | 坑點與備援（Workaround） |
|---|---|---|---|---|---|---|
| 1 | **Brave** | `/usr/bin/brave-browser` `155.1.97.56` | **PASS**：隔離 profile CDP 抽取文章事實 100% 吻合 DOM（補齊 C3 遺留缺口）＋繁中表單送出通過 | **PASS**：`L2_rapidocr` 點擊 `(656, 817)` 觸發 `CLICKED_VIA_GUI`；另見證對無字星號按鈕走 `Holo2-4B` L3 點擊 `(612, 688)` 成功 | `5.84s` | 隔離 `--user-data-dir=/tmp/...`，絕不碰預設 profile；Wayland 沙盒需 `--ozone-platform=wayland --no-sandbox` |
| 2 | **Dolphin / KDE** | `dolphin 25.12.3`, `kwriteconfig6`, `gio 2.88.0` | **PASS**：副檔名分類、`gio trash` 驗證、隔離 `HOME` `kwriteconfig6` 讀寫一致 | **PASS**：1.7x 沙盒啟動 Dolphin，`L2_rapidocr` 點擊 `(1052, 531)`，實體 `~/.config` 零變動 | `6.56s` | `/mnt/c` 與 `$HOME` 不同掛載點，跨碟 `gio trash` 會落於 `/mnt/c/.Trash-1000/`（`gio list trash:///` 回報反斜線格式），adapter 已自動相容 |
| 3 | **LibreOffice** | `soffice 26.2.7.3`, `python3-uno`, `pdftotext` | **PASS**：`pyuno` Calc 含繁中與 `SUM=800.0` 公式 `.ods` ＋ Writer `.odt` 轉 PDF，`pdftotext` 驗過 | **PASS**：`SAL_USE_VCLPLUGIN=kf6` 渲染清晰（`mean_luma=199.64, std=92.43`），`L2_rapidocr` 點擊 `(204, 304)` | `6.60s` | 本機 **未安裝 `libreoffice-gtk3`**（缺 `libvclplug_gtk3lo.so`），在無 X11 的 Wayland 沙盒強用 `gtk3` 會回退 `gen` 報 `Can't open display`；已自動記錄並切用原生 `kf6` |
| 4 | **VS Code** | `/usr/bin/code 1.141.0`（另備 `kate 25.12.3`） | **PASS**：`code --version` ＋暫存專案執行真實 `unittest` 過關 | **PASS**：`--ozone-platform=wayland` 隔離 `--user-data-dir`，非白底（`white_pct=0.02`, `std=16.12`），`L1_atspi` 點擊 `(1129, 646)` | `7.24s` | 已確認在 `XDG_SESSION_TYPE=wayland` 1.7x 下字體與深色主題銳利無模糊 |
| 5 | **Blender** | `/mnt/c/ai_tools/blender/current/blender 4.5.17 LTS` | **PASS**：同步無頭模式自動另存 `.before_edit.blend` 快照、`bmesh` 驗 `0` non-manifold 與外向體積法線、CPU 算圖 2 視角 640×360 | N/A（無頭同步與雙視角渲染驗收） | `1.15s` | 禁止 `bpy.app.timers`；全程 CPU Cycles/Workbench 算圖，`RTX 5080 +0 MiB` |
| 6a | **Godot** | `Godot 4.7.2-stable` ＋ `godot_mcp.py` | **PASS**：真實 MCP stdio 跑 `godot_check`（`.uid`）、`godot_test` (`scene_load_and_nodes PASS`)、`godot_screenshot` (`igpu-radeonsi`, `2523` colors) | N/A（`game` MCP 直接截圖驗收） | `13.25s` | 1) FastMCP stdio 若提前關 `stdin` 會觸發 EOF 提早結束；2) `gl_compatibility` 灰盒預設單調僅 6 色，加 `WorldEnvironment` 漸層天空＋`StandardMaterial3D` 後達 `2523` 色 |
| 6b | **Unity** | Editor `6000.4.9f1`, CLI `v1.0.0-beta.12`, `unityhub` | **FAIL（誠實阻塞）**：實跑 `-batchmode -nographics -quit` 回傳 `rc=198`（`No valid Unity Editor license found`, `.ulf` 計數 `0`） | N/A（待授權） | `0.46s` | 執行檔與 CLI 皆就位，僅差 Justin 登入 Unity ID 啟用免費 Personal 授權後即可解鎖 Spoke B |
| 7 | **Three.js** | `node v24.18.0` ＋ 離線 `three@0.187.0` ＋ Playwright | **PASS**：本機 HTTP 無頭 WebGL 實測 `frame 31 -> 58`（`cube_rot_y 1.86 -> 3.48`, `sphere_y 0.0208 -> -0.2323`），`0 console/page error`，`1726` colors | N/A（Playwright Canvas 驗證） | `1.82s` | 先透過 npm 預裝離線 `three@0.187.0` 至 `/mnt/c/ai_tools/app-adapters/vendor/`，避免 CDN 依賴 |
| 8 | **ComfyUI** | `0.47.1`（`127.0.0.1:8188` 運行中） | **PASS**：Seed 隨機化防快取單測通過、`/system_stats`＋`/queue` 就緒、`EmptyLatentImage` 最小測試圖譜執行通過（`prompt_id=c450d272...`），輸出已清理、5080 VRAM `283 -> 283 MiB` | 嚴禁（依規絕不拖拉節點畫布） | `0.40s` | 任何實圖生成一律先過 `gpu-lease`，不動既有 H3 腳本或 LoRA |
| 9 | **Kdenlive / MLT / FFmpeg** | `kdenlive 25.12.3`, `melt 7.36.1`, `ffmpeg 8.0.1` | **PASS**：程式產出合法 `.kdenlive` (MLT XML) → `melt`＋AMD iGPU VA-API (`renderD129`) 算圖 4.0s 1280×720（`100` 幀、`25,722` B），`blackdetect=0`、`freezedetect=0` | **PASS**：1.7x 沙盒開啟 Kdenlive GUI 顯示 Welcome/MLT 7.36.1 畫面正常 | `2.90s` | `melt 7.36.1` 已安裝可用；預設用 iGPU VA-API，RTX 5080 佔用 `0 MB` |
| 10 | **Discord（安全裝頁與防護）** | Flatpak `1.0.174`（`vesktop` 未安裝） | **PASS**：`discord_formatter.py` 實測 5,500 字元自動分 3 頁（欄位 ≤1,024 字、跨頁 ``` 語法標籤自動閉合重開、`allowed_mentions: {"parse": []}`） | **PASS**：1.7x 沙盒本地 L3 敏感欄防護頁實測未碰密碼欄與付款鈕，點擊安全鈕 `(1003, 718)` 生效 | `6.44s` | 嚴守 Self-Bot 紅線：`hermes-gateway.service` 與 `agent-guard-w2.service` 全程 active 未被觸碰 |

---

## 二、P2-2 盤點確認之缺少或未啟用系統套件清單

1. **`gamescope`**：`not installed`（未安裝；若有需求可手動 `sudo apt install gamescope`）。
2. **`vesktop`**：`not installed`（本機已裝官方 Flatpak `com.discordapp.Discord 1.0.174`）。
3. **`libreoffice-gtk3`**：`not installed`（缺 `libvclplug_gtk3lo.so`；目前以原生 `SAL_USE_VCLPLUGIN=kf6` 正常取代，如有舊腳本強制依賴 `gtk3` VCL 可手動 `sudo apt install libreoffice-gtk3`）。
4. **Unity Editor `.ulf` 授權**：`Unity 6000.4.9f1` 已安裝，但系統上無 `.ulf` 授權檔（需由 Justin 手動透過 Unity Hub 登入啟用 Personal/Pro license）。

---

## 三、iGPU 見證錄影與 Holo2-4B 顯存歸還壓測（Step 4）

- **見證腳本**：`coding_agent/m17/p22/record_witness_p22.py`
- **錄影檔**：`coding_agent/m17/witness/p22_apps_1080p15_fmp4.mp4`
  - 編碼管線：AMD iGPU `varenderD129h264enc`（`/proc/<pid>/fdinfo` 實證 `drm-driver: amdgpu`, `drm-pdev: 0000:7c:00.0`, `drm-engine-enc: 96530438 ns`）
  - 規格：`1920×1080` H.264、`15/1` fps、`34.67s`、`24,742,368` bytes、`104` moof boxes、`decodable=true`
  - RTX 5080 編碼佔用：錄影前後 `encoder.stats.sessionCount,averageFps` 均為 `0, 0`
- **Holo2-4B L3 盲區點擊與 25 秒看門狗釋放實測**：
  - 目標：Brave 沙盒內無文字 SVG 星號按鈕 → `Holo2-4B` 冷啟 `1.05s`、推理 `937.61ms`，定位 `(612, 688)` 點擊後 DOM 綠標 `STAR_CLICKED_BY_HOLO2_4B` 確認命中
  - RTX 5080 VRAM 曲線：`283 MiB`（ComfyUI 基線）→ `5483 MiB`（`Holo2-4B` 峰值）→ `283 MiB`（`27.6s` 後看門狗自動退出，`100%` 歸還，`delta=0 MiB`）
  - 系統可用記憶體最低值：`MemAvailable >= 38.51 GiB`（0 OOM）
- **6TB 鏡像路徑**：`/mnt/backup6tb/m17_witness_p22_20261212_223255/`（`sha256sum -c SHA256SUMS.txt` 兩檔皆 `OK`）
