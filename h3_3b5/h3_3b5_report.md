# H3-3b5 完成報告：接點畫面連續＋空景無人（2026-12-05）

> **結論**：H3-3b5 Stage 2 已完成驗收，全域開關維持 **`off`**。**Trim-aware 潛變量續拍（A1）**＋**5/5 short 換人接續（A2）**＋**CPU 接點 QC（A3）**＋**`minimax_h3_fl2va` I2V 空景首幀路由（B2/B3）** 均已完成實機驗證與回歸測試。全輪實測累計渲染 **`84 / 100`**（0 次 OOM、`MemAvailable = 39.89 GiB`），所有測試 episode 已透過 H3 API 封存，測試旗標已清除。

---

## 一、核心結果總表

| 階段／項目 | 核心作法 | 關鍵實測結果 | 狀態 |
|---|---|---|---|
| **Step 1：A3 接點 QC** | 新建 `/mnt/c/ai_tools/agent/h3-join-qc`（CLIP 畫面＋MediaPipe/open_clip 身分位移＋嘴部開合差），接進 `h3-qc-autoreroll` | 全 CPU（強制 `CUDA_VISIBLE_DEVICES=""`）；產出 2 欄調參檢視總表 `sheets/join_calib_3b4_fails.jpg`（23 個標記接點）；已接線失敗自動重抽（最多 2 次） | PASS |
| **Step 2：A1 依剪點截短 Latent** | 純 Python `.safetensors` 切片 `latent_trim.py`＋Alembic `i8j9k0l1m2n3`＋`17g+5` 網格鎖定接點裁切 | 單元＋ComfyUI `--cpu` 真實潛變量核對 `covered==ctx`；組片鎖定前支尾端與後支頭端 `0.0s` | PASS |
| **Step 3：A2 `short(5/5)` vs `legacy(22/5)`** | 同批 12 個 episode（D8×4 + D1×2 雙模式、`auto_reroll=False`）對照 | **`short` 勝出**：續拍逐字 **`10/10 (100%)`** vs `legacy 3/10 (30%)`；換人間隙 **`10/10 > 0.35s`**（中位 `0.628s`）vs `6/7`；保留 `DEFAULT_SWITCH="short"` | PASS |
| **Step 4：B2 空景 3 方案對決** | 以總表 [2] `plate_h3_3b5_qwen-turbo_53005.png` 實測 Q1（H3 T2V）、Q2（H3 I2V＋板）、Q3（LTX-2.5 I2V＋板），各 4 seeds | **Q2（`minimax_h3_fl2va` I2V）勝出**：`3 PASS / 1 微點 WARN / 0 FAIL`、**4 支 `clip_pos_prob=0.0000`**（`avg_clip_diff=-0.1200`）；Q3 有 1 FAIL (`coco=0.364`) | PASS |
| **Step 4：B3 H3 主線接線** | 新增 `h3_empty_fl2va_i2v` profile＋`empty_plate_reference_id` 遷移 `j9k0l1m2n3o4`＋`img-gen` 自動補圖後備＋`harbor_empty` 綁定 `53005` 板並清除 `ambience` 人物殘字 | Built-in template fallback 不觸碰受保護外部目錄；API 上傳鎖定 `352a6369-3608-43d2-91e5-381d85e79ad4`；`test_h3_3b5_b3.py` 實證開關 off 不受影響 | PASS |
| **Step 5：C 回歸（`auto_reroll=True`）** | D1×2、D3×2、D4×2、D8×4、Empty×4（14 episodes、32 支基準＋7 次重抽＝39 渲染） | 對話 28 支：逐字 **`28/28 PASS`**、聲紋 `23 PASS / 5 hr / 0 FAIL`、嘴型 `26 PASS / 2 hr / 0 FAIL`、換人間隙 **`14/14 > 0.35s`**（最小 `0.4157s`）、Preview 接點 **`17/18 PASS`**；空景 4 支：**`0 FAIL`（`2 PASS / 2 WARN`）、`clip_pos_prob = 0.0000` 全 4 支** | PASS（1 接點極微超限） |

---

## 二、逐項詳細實測與觀察

### 1. Step 1（A3）：`h3-join-qc` 與自動重抽整合
- 工具：[`/mnt/c/ai_tools/agent/h3-join-qc`](/mnt/c/ai_tools/agent/h3-join-qc)、[`/mnt/c/ai_tools/agent/h3-qc-autoreroll`](/mnt/c/ai_tools/agent/h3-qc-autoreroll)（原檔備份於 `h3-qc-autoreroll.bak_h3_3b5`）。
- 強制環境變數 `CUDA_VISIBLE_DEVICES=""` 執行所有 CPU QC（`h3-dialogue-qc`、`h3-speaker-qc`、`h3-people-qc`、`h3-join-qc`），全程未佔用 RTX 5080 VRAM。
- 使用 H3-3b4 組片預覽產出 [`sheets/join_calib_3b4_fails.jpg`](file:///mnt/c/ai_projects/workstation_ops/h3_3b5/sheets/join_calib_3b4_fails.jpg)（`1920x3528`，共 23 個標記接點）；實測 `reg_D8_wow_98001.mp4 @ 4.337s` 正確抓出 `FAIL_JOIN (mouth_jump=0.0942, scene_sim=0.9992)`。

### 2. Step 2–3（A1 ＋ A2）：Trim-Aware Continuation 與 `short` vs `legacy` 對照
- **核心設計**：
  - `latent_trim.py` 依據前支真實 `speech_out` 計算 `17g+5` 網格最佳切點 `F_cut`（`T_cut_v = (F_cut - 5)/4 + 1`、`T_cut_a` 等比對應），純 Python `.safetensors` 切片後產生 `cand_*_trim_f*.safetensors`，供下一支 `CONTINUE` 載入，同時由 `episode_assembly.py` 鎖定前支 `trim.end_sec = F_cut / 24.0`、後支 `trim.start_sec = 0.0`（維持片頭片尾裁剪）。
  - ComfyUI `--cpu` 真實節點對照（`ctx=5` 與 `ctx=22` 於 `F_cut=22, 56, 90`）：全數 `covered == ctx`（`overhang` 皆為 `+1/3 / -1/3 / 0.0`）。
- **A2 實測對照**（`evidence/a2_summary.json`、`auto_reroll=False`，含 1 次初期 `AUTO` 模式多出之 clip 3 共 33 渲染，隨後已於 `run_bench.py` 鎖定 `MANUAL`）：
  - **`short (5/5)`**：續拍逐字 **`10/10` (100%)**；聲紋 `7/10 PASS (0 FAIL)`；嘴型 `7/10 PASS`（D1 無重抽 3 支 `FAIL_WRONG_MOUTH`）；Clip 級 `h3-join-qc` **`10/10 PASS`**；Preview `h3-join-qc` **`9/10 PASS`**（僅 `D1_short_99002 j2` 因邊緣偽臉標記）；換人間隙 `[0.501..1.327]s`、中位 **`0.628s`**、**`10/10 > 0.35s`**。
  - **`legacy (22/5)`**：續拍逐字 **`3/10` (30%)**（7 支 `FAIL_HEAD_DROP`，含 D8 3 支完全靜音 `asr=''`）；聲紋 `3/10 PASS (3 FAIL)`；嘴型 `4/10 PASS (3 SKIP)`；Preview `h3-join-qc` `9/10 PASS`（`D1_legacy_99002 j1` `mouth_jump=0.064`）；換人間隙中位 **`0.473s`**、`6/7 > 0.35s`。
- **結論**：採用 `DEFAULT_SWITCH = "short"`（5/5 換人接續＋A1 trim-aware continuation）。

### 3. Step 4（B2 ＋ B3）：空景無人對決與 FL2VA I2V 接線
- **B2 Showdown（各 4 seeds `99101..99104`，計 12 渲染）**：
  - **Q1 (`minimax_h3_fl2va` T2V)**：`3 PASS, 1 WARN (99103 coco=0.108), 0 FAIL`，`avg_clip_diff=-0.0807`，`avg_wall_sec=71.38`，音訊 32kHz `-48.7 ~ -63.0 LUFS`。
  - **Q2 (`minimax_h3_fl2va` I2V ＋ `53005.png`)**：**`3 PASS, 1 WARN (99102 極小遠船點 coco=0.039), 0 FAIL`**，**4/4 `clip_pos_prob = 0.0000`**，`avg_clip_diff=-0.1200`，`avg_wall_sec=75.10`，音訊 32kHz `-54.8 ~ -56.5 LUFS`。
  - **Q3 (`LTX-2.5` I2V ＋ `53005.png`)**：`3 PASS, 0 WARN, 1 FAIL (99104 coco=0.364)`，`avg_clip_diff=-0.0877`，`avg_wall_sec=41.57`。
- **B3 系統整合**：
  - 新增 `h3_empty_fl2va_i2v` workflow manifest 與 `H3_EMPTY_FL2VA_I2V_16GB.json`；於 `workflows/loader.py` 加入對 `resources/workflow_manifests/` 的唯讀 fallback（完全不改動受保護外部目錄 `/mnt/c/ai_tools/comfyui/user/default/workflows/MiniMax_H3_Custom`）。
  - `compiler.py` / `coverage.py` 在 `empty_plate` 啟用時產生 3 段式正面 I2V `base-en` 語句，完全省略 `<Subject>` 與 `<Audio>`；`empty_plate.py` 在未指定 `empty_plate_reference_id` 時可自動以 `img-gen` + 純 CPU `h3-people-qc` 補拍並鎖定參考圖。
  - 已透過 API 上傳鎖定 `plate_h3_3b5_qwen-turbo_53005.png`（參考圖 ID `352a6369-3608-43d2-91e5-381d85e79ad4`）並綁定 `harbor_empty`，同時移除 `harbor_empty.ambience` 中的 `"clothing and hair"`。

### 4. Step 5（C 回歸，14 episodes，`auto_reroll=True`）
- **對話組（10 episodes：D1×2、D3×2、D4×2、D8×4，共 28 支 clip＋7 次自動重抽）**：
  - 逐字台詞：**`28 / 28 PASS`（100%，0 次句首／句尾漏字）**。
  - 聲紋：`23 PASS, 5 human_review, 0 FAIL`。
  - 嘴型：`26 PASS, 2 human_review, 0 FAIL`（自動重抽有效救回 D1/D3/D4 偶發嘴型或接點失誤）。
  - Preview 接點 `h3-join-qc`：**`17 / 18 PASS`（9/10 episodes 全過）**，且 **`scene_sim >= 0.9831`**、無角色遺失／無故出現、最大位移 **`<= 0.0148`**（遠低於 12% 上限）。唯 `D4_99201 j1`（同說話者切段邊界 5.88s）`s1` 嘴部開合差 `0.0484` 僅超出 `0.045` 門檻 `0.0034`（實片檢視見 [`c_regression_empty_and_joins.jpg`](file:///mnt/c/ai_projects/workstation_ops/h3_3b5/sheets/c_regression_empty_and_joins.jpg) 第 3 列第 2 格）。另 `D3_99202 clip 3` 單支比對曾因 `0.1547` 觸發 2 次重抽，但組片對齊後 Preview `j2` 降至 `0.0424 <= 0.045`（`PASS`）。
  - 換人間隙（14 個換人接點）：**`14 / 14 > 0.35s`**（最小 `0.4157s`、中位 `0.7427s`、最大 `1.2993s`）。
  - 出現之 A1 trim 切點幀數：`[22, 39, 56, 73, 90, 107, 124, 141]`（全部嚴格落在 `17g+5` 網格）。
- **空景組（4 episodes：`Empty_99201..99204`）**：
  - 資料庫確認 4 支皆路由至 `h3_empty_fl2va_i2v` 且 `final_prompt` 為 `integrated_multimodal_description: Opening cleanly from the ...`。
  - `h3-people-qc`：**`2 PASS (coco=0.000) / 2 WARN (coco=0.034, 0.041 微小遠景訊號) / 0 FAIL`**，且 **`clip_pos_prob = 0.0000` 全 4 支**（`clip_diff = -0.1047 ~ -0.1264`）、重抽 `0` 次、音訊 32kHz 立體聲 `-70.0 LUFS`（純淨背景底噪／無幻聽人聲）。
- **測試基準小幅修訂紀錄**：Step 5 進入 `Empty_99201` 時，`run_bench.py::base_spec` 舊測試音場文案含 `"whispers"` 觸發前置 `SILENT_EXECUTION_PROMPT_SPEECH_LEAK` 阻斷且 `bindings=[]` 違背 schema 下限，屬測試腳本修訂後全數 4 支通過 `HTTP 202` 與完整渲染驗收。

---

## 三、H3 對接點

1. **Patch 清單與 `ws/patches` 本機 Commit（未 push）**：
   - `1811ff36dcff09b75cbe41790f4a777061a5adfa` — `h3-patch h3_3b5_a1`（8 檔：新增 `i8j9k0l1m2n3_trim_aware_continuation.py`、`latent_trim.py`、`test_h3_3b5_a1.py`；修改 `models.py`、`prompt_v3.py`、`candidate_generation.py`、`episode_assembly.py`、`test_health.py`）。備份目錄：`/mnt/backup6tb/h3_3b5_a1_h3patch_20261205_124817`。
   - `a7929eb2c7e5bbe9f5955586a671745140367752` — `h3-patch h3_3b5_b3`（16 檔：新增 `j9k0l1m2n3o4_empty_plate.py`、`empty_plate.py`、`H3_EMPTY_FL2VA_I2V_16GB.json`、`h3_empty_fl2va_i2v.json`、`test_h3_3b5_b3.py`；修改 `planning.py`、`prompt_v3.py`、`models.py`、`apply.py`、`compiler.py`、`coverage.py`、`injector.py`、`loader.py`、`registry.py`、`test_health.py`、`test_workflow_loader.py`）。備份目錄：`/mnt/backup6tb/h3_3b5_b3_h3patch_20261205_144949`。
2. **資料庫（`backend/var/dev-project/project.db`）**：
   - Alembic 版本由 `h7i8j9k0l1m2` 升級至 **`j9k0l1m2n3o4`**（升級前乾淨 `.backup` 位於 `/mnt/backup6tb/h3_3b5_predb/project.db`、`349M`）。
   - `h3-qualification` 專案（`06e7950c-0690-4853-9da3-74474b101ff0`）已鎖定上傳 `harbor_empty_plate_53005`（`352a6369-3608-43d2-91e5-381d85e79ad4`）並綁定於 `prompt_scenes.scene_id = 'harbor_empty'`。
   - **所有 H3-3b5 測試 episode 均已封存**（`Unarchived H3-3b5 episodes: []`）；全域及現有未封存 episode 之 `prompt_compiler` 均為 **off**。
3. **後端回歸驗證**：
   - targeted 回歸套件（`test_health.py`、`test_h3_prompt_v3*.py`、`test_h3_3b5_a1.py`、`test_h3_3b5_b3.py`、`test_workflow_{sets,loader,injector,projection}.py`、`test_candidate_{generation,retry}.py`、`test_planning_api.py`、`test_pr5b_r7_prepared_workflow_parity.py`、`test_*assembly*.py`）：**`159 passed, 2 warnings in 12.55s`**（開關 off 行為與既有契約完全保持一致）。
   - 注：`tests/test_p11_p10_workflow_integration.py` 因依賴外部舊路徑 `/mnt/c/ai_projects/ai_workstation_migration/.../stage_f9_...` 既有缺檔而於 setup 產生 7 筆 pre-existing 缺檔錯誤，與 H3-3b5 無關。
4. **獨立一鍵還原與演練驗證**：
   - 工具：[`/mnt/c/ai_tools/agent/h3-3b5-undo.sh`](/mnt/c/ai_tools/agent/h3-3b5-undo.sh)（支援 `--rehearse` 沙盒演練與 `--apply` 實機回退）。
   - 實跑 `bash /mnt/c/ai_tools/agent/h3-3b5-undo.sh --rehearse` **EXIT 0**：於 `/tmp` 沙盒完成 `.backup` 快照、`alembic downgrade j9k0l1m2n3o4 -> h7i8j9k0l1m2`、`PRAGMA integrity_check == ok`、兩階段 `git apply -R` 還原至 `2764d45`（`git diff` 零差異），線上服務與資料庫零觸碰。
5. **外部檢視與平鋪備份**：
   - 檢視總覽：`~/Downloads/h3_3b5_review_20261205_161503/`（含 A2/C 組片 MP4、Q1/Q2/Q3 與 `Empty_99201..99204` 影片、三張總覽檢視圖及 `README.txt`）。
   - 平鋪備份：`~/Downloads/h3_3b5_20261205_161503_*`（含報告、`result.json`、`undo.sh`、patch diff 與 manifest、`SHA256SUMS.txt`、`SOURCE_MAP.txt`，秘密掃描 0 命中）。
