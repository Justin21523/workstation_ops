# M15-2 驗收報告（2026-12-07～08）

## 1\. 備份殘留處理（Claude Code 直接做）

| 項目 | 處理 | 證據 |
| :---- | :---- | :---- |
| m14\_1\_20261207\_011351\_ | 從 `workstation_ops/m14/m14_1/` 重建 `m14_1_rebuild_20261207_224646_`：29 檔（27 個 .json/.py/.md＋`queries_gold.sha256`→.txt＋SOURCE\_MAP＋SHA256SUMS），跳過 14 個 .npy／tantivy 索引／lock（清單 `evidence/m14_1_rebuild_..._skipped.txt`）；SHA256 全過、鏡像 29/29 同步；Downloads 與鏡像的 2 個舊孤兒檔（唯讀，先 chmod u+w）已刪 | `evidence/orphans_before_delete.txt`、`scripts/rebuild_sets.sh` |
| m40b2\_20261122\_103808\_ | 原始檔找得到（`~/Downloads/luca_ltx23_i2v_deduped.json`、`comfyui/user/default/workflows/` 同名檔，sha256 與舊備份相同）→ 重建 `m40b2_rebuild_20261207_224646_`（4 檔）；舊孤兒（Downloads＋鏡像）已刪 | 同上 |
| m14\_4\_..174358\_ | 鏡像內 SHA256SUMS 校驗通過 → 不處理（backup-audit v3 判 OK\_MIRROR\_ONLY） |  |
| m14\_4\_..174349\_ | 鏡像內無 SHA256SUMS 無法校驗 → 寫入已知清單，註明被 `m14_4_20261207_175007_` 取代 | `agent_made/backup-audit/known_incomplete.json`（資料檔） |

## 2\. 工廠補強（只改工廠，不改工具）

- **positive／negative 樣本＋工廠變體**：spec 的 tf\_meta 必須有 `positive_samples`、`negative_samples`（後者需 expect\_not\_contains）與 `kind`（audit / image-tagger / generic）。工廠依 kind 自動製作變體並在沙盒跑：audit＝竄改檔案內容、刪檔（SHA256SUMS 仍是舊值）；image-tagger＝輸入資料夾多放一張有人物的圖（`marta_flux_53202.png` 複本，改名）；generic＝損壞輸入檔。判定：audit 需出現與該組相關的新失敗行；image-tagger 需在該圖旁出現人物類標籤；generic 需輸出或 rc 與正常輸入不同。**沒被抓到＝FAIL；無法製作變體也＝FAIL。** 模型看不到變體與預期（失敗後的回饋會說明哪一種變體沒被抓到）。  
  - 驗證：用 M15-1 那個「偷懶 v1」程式（只檢查檔案是否存在）重跑 → FAIL，變體 0/2 抓到（`evidence/factory_unit/lazy_v1_tool_FAIL_0of2_mutants.json`）；v3 正確版 2/2。  
- **GPU 工具**：`agent-exec --gpu`（只開 `/dev/nvidia0, nvidiactl, nvidia-uvm, nvidia-uvm-tools`＝唯一的 NVIDIA 卡 RTX 5080）＋`--env GPU_LEASE_ACTIVE=1`；沒帶租約環境變數 agent-exec 拒絕。依補充防呆第 1 點：沙盒內**沒有**租約 socket（`/run/user/1000` 隱藏，未放寬任何權限），測試時由工廠（justin）外層 `gpu-lease run --class BATCH --tag tf-test-<名稱> --` 包住 agent-exec；工具本體自己必須實作 `gpu-lease run --class BATCH` 並在 `GPU_LEASE_ACTIVE=1` 時不嵌套（掃描必檢三個字串；CPU 工具出現 cuda/torch/nvidia 也判違規）。  
- **寫入類工具**：spec 的 write\_paths 只能是 `/mnt/c/ai_projects/agent_work/tool_out/<名稱>`；沙盒 `--ro` 加 `--rw-dir <名稱>` 只把該目錄讀寫掛載（`/work/tool_out/<名稱>`，環境變數 `TF_OUT_DIR`）；其他路徑唯讀／不掛載。掃描另查：程式寫死的、spec 未宣告的絕對路徑。測試要求「宣告要寫輸出卻沒寫出任何檔案」＝FAIL。  
- **open\_clip 環境**：既有 `vision_probe` venv 只有 CPU 版 torch，不能用；新建 `/mnt/c/ai_tools/clip_gpu/venv`（torch cu130 取自 rag venv，open\_clip／timm／ftfy／wcwidth 複製自 vision\_probe，Python 3.12 runtime 複製到 `clip_gpu/python/`，因為 `/home/justin` 下的原版 agent 帳號進不去、且不放寬家目錄權限）。權重使用已在 ai\_models 的離線檔（ViT-B-32 laion2b），測試帶 `HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`、沙盒無網路；未新增或下載任何權重，故無需 ai-models ingest。  
- **sudo 腳本**：`agent-exec-install-m15_2.sh`，Justin 執行兩次（第二次移除家目錄掛載）。

### F1 實測時發現與本輪修掉的工廠缺陷（全部）

1. M15-1：測試只驗「缺檔」→ 偷懶版通過（→ 本輪的負向變體）。  
2. M15-1：round 2 語法錯誤被掃描器當違規而封存已註冊工具（→ 語法錯誤改走修正迴圈；modify 前多做一份 premodify 安全副本）。  
3. 掃描器誤判：`re.compile`、`open(...,"r")`、`model.eval()`、讀離線權重目錄、租約必要環境變數。  
4. 模型推理吃光 token → 空輸出導致管線崩潰（→ token 加倍重試、管線例外私訊）。  
5. 群組前綴被檔名內嵌時間戳誤判（SET\_RE 改為取第一個時間戳；曾讓 backup-audit v3 第一輪 spec 預期錯誤而白跑一輪）。  
6. 沙盒基礎設施失敗（家目錄掛載）被當成模型失敗回饋給模型，誘發模型寫繞路程式（→ infra\_error 不回饋、不扣修正輪數）。  
7. 變體資料夾權限（copytree/copystat 洗掉 setgid，agent 讀不到）使負向變體實際沒跑（→ 自行 walk＋link）。  
8. 輸出目錄預設值：真實路徑在沙盒唯讀（→ 約定 `TF_OUT_DIR`，並新增沒寫檔＝FAIL）。  
9. 上線啟動器 `run` 固定用系統 python3.14，找不到 torch（→ 依 spec runtime 產生；`tool-factory relaunch` 重寫已核准工具的啟動器，啟動器是工廠檔案，不是工具程式）。  
10. VRAM：測試只量到執行前後（主機 idle），沙盒執行期間峰值沒量；改以 gpu-lease 審計的 `peak_vram_mib` 為準（clip-tag 1012 MiB）。

## 3\. backup-audit v3（本地模型修改）

經 `tool-factory modify backup-audit --change "..."`（內容：KNOWN／OK\_MIRROR\_ONLY／彙總行／已知清單格式，並要求樣本只用真實前綴）。過程：第 1 次 modify 的新 spec 預期了一個不存在的組（群組前綴 bug，見 5）→ 程式第 4 輪測試 FAIL；修工廠後第 2 次 modify → build round 5 一次通過：positive 3/3、negative 1/1、變體（竄改、刪檔）2/2 抓到。Justin 按 Approve。程式 sha `72e59460…`，與模型 raw response 逐字相同。 **上線實跑**：`SUMMARY OK=14 OK_MIRROR_ONLY=1 KNOWN=1 FAIL=0`（最後一次 `OK=15 …`，隨新備份增加）；KNOWN＝`m14_4_..174349_`，OK\_MIRROR\_ONLY＝`m14_4_..174358_`。證據 `evidence/backup_audit_v3_run/`。

## 4\. clip-tag（全新，完整七步）

Justin 私訊 Hermes 一次（掃描誤判被攔，已修）；之後 3 次重跑由 Claude Code 以同一句需求執行 `tool-factory new`（沙盒基礎設施與工廠缺陷，非模型錯誤，證據 `evidence/clip-tag_attempt1…3_*`）。第 4 次：spec 55.8 s、build 62.1 s、掃描 PASS、測試第 1 輪 PASS（positive 1/1、negative 1/1、變體 1/1）→ Justin Approve → 註冊＋備份（17 檔，鏡像 17/17）。

- spec 樣本（Justin 指定，來源 H3 references 352a6369／162fcd27，sha256 與 DB checksum 一致）：harbor\_empty\_plate → `harbor, port, dock, pier, city street`（含 harbor、pier ✓）；kitchen\_night\_plate → `kitchen, dining room, restaurant, office, living room`（含 kitchen ✓）；兩張都沒有 person 類標籤 ✓。變體：工廠加入的人物圖標出 `woman` 等 ✓。  
- 沙盒內 GPU 可用（torch.cuda=True，1 張）、經租約（外層 BATCH）、只寫 `tool_out/clip-tag/tags.json`；沙盒探針見 `evidence/F4b_sandbox/`（其他 tool\_out 目錄、`/work`、真實路徑皆唯讀；沒加 \--gpu 看不到 nvidia 裝置；`--gpu` 沒租約環境變數被拒；看不到租約 socket）。  
- 上線實跑：`clip-tag <資料夾>`，rc 0、4.2 s、RSS 2.3 GiB、gpu-lease 審計峰值 VRAM 1012 MiB（`evidence/clip_tag_live/`）。  
- **搶佔測試**（`evidence/preempt/`、`scripts/preempt_test.sh`）：clip-tag 以 BATCH 租約處理 1500 張圖，執行中送 `img-gen`（ComfyUI queue 非空 ＝ 隱含 HIGH）→ gpu-lease 記錄 `preempted by comfy_queue_nonempty → SIGTERM`，**clip-tag rc=75**，**img-gen rc=0**，產出 `/mnt/c/ai_projects/images/20261208/m15_2_preempt_test_qwen-turbo_4242.png`（512×512）。  
- 程式由本地模型撰寫：`evidence/authorship_proof.txt`（兩支工具 tool.py 與最後一輪 raw response 的 FILE 區塊逐字相同，sha 與核准時相同）。agent\_made 內只有我放的資料檔 `backup-audit/known_incomplete.json`（任務指定）與工廠產生的 `run`、`factory_state.json`、`spec.md`（本地模型）。

## 停止條件檢查

- 沙盒內工具寫到宣告以外路徑：否（F4／F4b）。  
- 能直接用 GPU 而沒有拿租約：否（沒 \--gpu 看不到裝置；--gpu 需租約環境變數；工具本體必須自己拿租約，掃描必檢）。  
- 負向樣本沒被抓到卻 PASS：否；懶版 v1 驗證為 FAIL。

## 限制

- `GPU_LEASE_ACTIVE=1` 是呼叫者宣告，root 的 agent-exec 無法驗證租約真的存在（只有 justin 能呼叫 agent-exec）。  
- 沙盒測試期間無法被 gpu-lease 搶佔（justin 無法對 root／agent 行程送訊號）；測試很短（約 10 s），搶佔語意只在上線後實測。  
- 變體只有 audit／image-tagger／generic 三類；其他類型需再擴充。  
- 掃描為靜態文字規則，不是完整的安全邊界；上線的工具以 justin 身分執行，靠掃描＋人工核准＋sha 檢查。  
- 已註冊且 writes=true 的工具（clip-tag）Hermes 呼叫需 W2 按鈕；唯讀無網路的自動放行，參數碰保護路徑改走按鈕。