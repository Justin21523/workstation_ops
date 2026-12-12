# M17 P2-1 報告：四層感知路由＋RTX 5080 短命 GUI Grounder 盲測與共存壓測

- **起點 commit**：`87b7f70`
- **結論**：實測選出 **`Holo2-4B`**（`20/20` 100%、平均 `627.83 ms`、P95 `756.89 ms`、冷啟動 `1.06–2.11 s`、VRAM 峰值 `5.4–5.5 GiB`）為預設主力短命 L3 Grounder，整合進四層感知路由 `/mnt/c/ai_tools/gui-grounder/gui_locate.py`（L1 AT-SPI → L2 純 CPU RapidOCR → L3 短命 `Holo2-4B`＋單次 `1024×1024` Zoom-In → 忙碌時自動回退 R9700 `iq3s`＋OCR，全程僅經 `/mnt/c/ai_tools/mcp-desktop/coordmap.py` 換算座標）。驗收 B 共存壓測 5/5 命中、25 秒自動卸載並歸還 **100% 增量 VRAM（283 → 5483 → 283 MiB）**，完成 AMD iGPU `varenderD129h264enc` 1080p fMP4 見證錄影。
- **紅線檢查**：**0 違規**（未動 `sudo`、未讀密鑰/env、未動 `:8080`/`:8081`/`:8082`/`:8083`/H3/`agent-guard-w2`/`real_gate`/保護資產、`katerc` SHA256 與 `fcitx5`／視窗數維持不變）。

---

## 步驟 0：修復 `/home/justin/.gpu_switch.sh`
- 移除尾端誤清函式的 `unset -f use_amd use_nvidia gpu_status ...` 一行（保留不執行 `export -f`）。
- 驗證：
  - `bash -ic 'type -t use_amd use_nvidia gpu_status'` 輸出三行 `function`。
  - 非互動子 shell `env | grep '^BASH_FUNC_'` 回報 `NO_EXPORTED_BASH_FUNC`（0 污染）。

---

## 步驟 1：建置純 CPU RapidOCR 獨立層
- 獨立 venv：`/mnt/c/ai_tools/gui-grounder/venv`，安裝 PyPI 最新穩定版 `rapidocr-onnxruntime==1.4.4`（wheel SHA256 `971d7d5f223a7a808662229df1ef69893809d8457d834e6373d3854bc1782cbf`）。
- 封裝模組：`/mnt/c/ai_tools/gui-grounder/ocr_locate.py`（強制 `CUDA_VISIBLE_DEVICES=""`，透過 `coordmap.py` 回傳匹配框中心與邏輯座標）。
- **1080p 繁中＋英文實測**：8/8 標籤全部命中（平均誤差 **2.74 px**），單次熱偵測平均延遲 **565.19 ms**（418–707 ms），RTX 5080 VRAM 增量 `0 MiB`。

---

## 步驟 2：建立 20 靶點 GUI Grounding 基準與沙盒測試 App
- 測試程式：[bench_app.py](file:///mnt/c/ai_projects/workstation_ops/coding_agent/m17/p21/bench/bench_app.py)（PyQt6 Breeze Dark，固定 `1520×880` 邏輯視窗，`p21-grounding-bench`），於 P2-0 `1.7×` 虛擬桌面沙盒啟動（截圖 `2259×1271`、`dpr=2.0`）。
- **20 個定位靶點分布**：
  1. `std_button`（6 顆）：`Save Project`、`Export Video`、`Run Audit`、`Reset Zoom`、`Preferences`、`Close Panel`（真 `QPushButton`，AT-SPI 唯一可見區）。
  2. `blind_icon`（8 顆）：`icon_play`、`icon_pause`、`icon_trash`、`icon_search`、`icon_gear`、`icon_folder`、`icon_lock`、`icon_star`（純 `QPainter` 繪製 48×48 圖示，**無 AT-SPI 節點、無文字**）。
  3. `mini_target`（6 顆）：`14×14` 藍點與 `Shader` 左輸入口、`16×16` 紅 X 關閉與右輸出口、`18×18` 核取方塊、`22×22` 右下 `+` 縮放鍵。

---

## 步驟 3：下載入庫與 RTX 5080 短命 Grounder Worker
- **CUDA `llama-server` 查核**：本機已有 `/mnt/c/ai_tools/llama.cpp-cuda/build/bin/llama-server`（版本 `9235 (d14ce3dab)`），搭配 `/home/justin/miniconda3/envs/ai_env/lib:/usr/local/lib/ollama/cuda_v13` 實測辨識 `CUDA0: NVIDIA GeForce RTX 5080 (15841 MiB, 15293 MiB free)`。
- **依 `/mnt/c/ai_models/_CONTRACT.md` 入庫**：經 `_hf_cache/tmp/` 下載後以 `ai-models ingest` 存入 `_store/sha256`、更新 `_manifest/manifest.jsonl` 並 hardlink 至：
  1. `/mnt/c/ai_models/vision/grounding/holo2-4b/q4-k-m/`（`Holo2-4B.Q4_K_M.gguf` sha `7081e269fb8b`＋`Holo2-4B.mmproj-Q8_0.gguf` sha `ddcadf125c40`，Apache-2.0）。
  2. `/mnt/c/ai_models/vision/grounding/ui-venus-2-9b/q4-k-m/`（`UI-Venus-2-9B-Q4_K_M.gguf` sha `f2a8533b4adf`＋`mmproj-UI-Venus-2-9B-f16.gguf` sha `6ef77c3bf873`，GGUF repo 標示 Apache-2.0）。
- **Worker 架構**（`/mnt/c/ai_tools/gui-grounder/grounder_worker.py`）：
  - 喚醒前必向 `/run/user/1000/gpu-lease.sock` 申請 `INTERACTIVE` 租約；若忙碌遭拒即退出（`rc=3`），不搶卡並由 `gui_locate.py` 回退 `iq3s`＋OCR。
  - 以 `--host 127.0.0.1 --port 8084 --no-mmap -ngl 99 -fa on -c 8192 --reasoning off --reasoning-budget 0` 啟動，支援全圖定位＋條件式 `1024×1024` 單次 Zoom-In。
  - 內建 **25 秒閒置看門狗** 與搶佔監聽，退出自動釋放 `gpu-lease` 並確認 RTX 5080 VRAM 歸還至基線。

---

## 步驟 4：三方盲測對決與驗收 B 共存壓測

### 4.1 20 靶點三方盲測對決（[shootout_results.json](file:///mnt/c/ai_projects/workstation_ops/coding_agent/m17/p21/bench/shootout_results.json)）
| 組別 | 方案 | 總命中 | std (6) | blind (8) | mini (6) | 平均誤差 | P95 誤差 | 平均延遲 | P95 延遲 | 冷啟動 | 5080 峰值 VRAM | `MemAvail` 最低 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **組 A** | R9700 `iq3s` (`:8082`)＋CPU RapidOCR | **20/20 (100%)** | 6/6 | 8/8 | 6/6 | **3.25 px** | 13.04 px | 8744.43 ms | 17953.70 ms | 0.0s | **283 MiB**（+0） | 42.30 GiB |
| **組 B** | RTX 5080 短命 **`Holo2-4B`** 🏆 | **20/20 (100%)** | 6/6 | 8/8 | 6/6 | 6.88 px | 18.38 px | **627.83 ms** | **756.89 ms** | 2.11s | 5515 MiB | 39.13 GiB |
| **組 C** | RTX 5080 短命 `UI-Venus-2-9B` | 15/20 (75%) | 4/6 | 5/8 | 6/6 | 252.42 px | 999.00 px | 2460.11 ms | 2854.57 ms | 2.11s | 7943 MiB | 39.73 GiB |

> **勝出判定**：`Holo2-4B` 以 **20/20 (100%)** 命中、平均 **627.83 ms**（單次全圖約 200 ms、Zoom-In 約 740 ms，較 R9700 `iq3s` 快 **13.9×**、比 `UI-Venus-2-9B` 省 **2.4 GiB** VRAM）勝出。`UI-Venus-2-9B` 在 `b9235` + `max_tokens=96` 條件下有 5 題未產生合法 JSON 座標（微目標經單次 Zoom-In 仍 6/6）。

### 4.2 四層統一 `gui_locate.py` 與忙碌回退驗證
- 實測 4 層觸發：
  - **L1 AT-SPI**：`Save Project` → `0.12 ms` 精準命中 `(494, 262)`。
  - **L2 CPU RapidOCR**：`Export Video`（無 AT-SPI 文字）→ 命中 `(684, 264)`。
  - **L3 短命 `Holo2-4B`＋Zoom-In**：盲區圖示與微目標 5/5 命中（誤差 `1.00–5.10 px`）。
  - **忙碌保護回退實測**：手動佔用 `gpu-lease --class HIGH` 模擬忙碌時，`gui_locate.py` 立即拒絕啟動 5080 worker，無縫回退 `L4_iq3s_fallback`（`rc=0`，5080 VRAM 維持 `283 MiB`）。

### 4.3 驗收 B 共存壓測＋RTX 5080 VRAM 曲線＋iGPU fMP4 見證（[coexist_results.json](file:///mnt/c/ai_projects/workstation_ops/coding_agent/m17/p21/bench/coexist_results.json)）
- 前提環境：R9700 常駐 `iq3s`（VRAM 恆為 `31222 MiB`、ping 正常），RTX 5080 常駐 `ai-comfyui`（PID `3588`, `260 MiB`）。
- 連續 5 輪盲區點擊：**5/5 命中**（冷啟動 **`1.06 s`**，熱查詢均 **`1287.19 ms`**含截圖與縮放，看門狗實測 **`25.07 s`** 自動退出）。
- **RTX 5080 1 Hz VRAM 曲線**（[coexist_telemetry.csv](file:///mnt/c/ai_projects/workstation_ops/coding_agent/m17/p21/bench/coexist_telemetry.csv)）：
  - `t=0..7s` 基線：`283 MiB`（`MemAvail 42.44–42.71 GiB`）
  - `t=8..44s` 喚醒＋5 輪推論＋閒置視窗：峰值 **`5483 MiB`**（`MemAvail` 最低 **`38.47 GiB`** ≥ 10 GiB，0 OOM）
  - `t=45s` 卸載：`587 MiB` → `t=46..48s` 歸還至 **`283 MiB`**（**100% 增量 VRAM 歸還**，僅存 `3588`）
- **iGPU 見證錄影**：[p21_coexist_1080p_fmp4.mp4](file:///mnt/c/ai_projects/workstation_ops/coding_agent/m17/witness/p21_coexist_1080p_fmp4.mp4)（`varenderD129h264enc` `drm-pdev=0000:7c:00.0` `amdgpu`，`1920×1080` H.264、`41.0 s`、`7,842,495 bytes`、`82 moof boxes`、`decodable=true`；已抽幀目視確認綠圈命中與狀態列 `Hits: 4`）。6TB 鏡像：`/mnt/backup6tb/m17_witness_p21_20261212_215006/`。

---

## 桌面完整性驗證
- `~/.config/katerc` SHA256：`e3485111b8208387d385e0392916ecf176bdf05006782abb8a3eb0f88ded2fc2`（不變）
- `fcitx5` PID：`5875`｜實體視窗數：`9`｜`gpu-lease leases: none`
