# M13-4b 驗收報告：分身便利化與風險收尾（2026-12-01）

## 結論

**verified，附已知限制。** 手機驗收 G1、G3～G7 第 1 輪通過；G2、G8 第 1 輪未過，修正後第 2 輪通過。本機驗收全部通過。 **權限分級仍是政策閘門，不是沙盒**（見「已知限制」1～4）。

定案（Justin）：除了重要的危險變更，其他一律授權模型自己處理。

## A. 權限表（現行）

| 層級 | 內容 |
| :---- | :---- |
| 自動 | 唯讀指令（含 `awk`、`sort`、`uniq`，不執行程式、不寫檔）；多行、變數、`$(...)`、`for`（逐一拆開分類，全部 auto 才 auto）；`agent_work`、`/tmp` 內新增、覆寫、刪除、搬移；`ltx_previews`、`assets3d`、`motions` 新增；對外 `curl`／`wget` GET（存檔限寫入區）；`execute_code`、`python3 -I -c`、`python3 -I <agent_work 腳本>`（靜態檢查：限定標準函式庫、無執行／刪除／網路、寫檔只用寫入區字面路徑）；`agent-job`（含 `cancel`）；`hermes cron list`；`memory`、`delegate_task`、唯讀工具 |
| 按鈕（附一行白話說明） | 刪除、覆寫、搬移工作區以外或 Justin 作品目錄的檔案；`sudo`；安裝套件；服務與程序控制；`git` 寫入；`chmod`／`chown`；POST／PUT／上傳；建立、修改、移除排程；無法解析的指令；沒通過靜態檢查的程式 |
| 硬拒絕 | 寫入保護資產（模型、RVC、H3、6TB、稽核、權限機制本身、`/etc`）；讀寫密鑰；`chattr`、`setfattr`、`setfacl`、`mount`、`umount`；帶 `--script`／`--no-agent` 的排程；清單外工具；`hermes` 其他指令、`hermes-safe-update` |
| 退回重寫（不出按鈕） | 長任務沒走 `agent-job`；通過檢查但漏寫 `-I` 的 `python3 -c` |

- `test_policy.py`：284 例，0 失敗。繞過試探 99 個，0 個被判為自動（`m13_4b/probe_bypass.py`）。  
- 真實呼叫鏈（`handle_function_call`）：`m13_4b/chain_check.py`；preflight：`PREFLIGHT PASS`。  
- 「自動」放行的指令會一併略過 Hermes 內建的第二次詢問（hardline 底線仍生效）。  
- A6：`agent-job cancel` 已實測。本機**找不到** 4-A2 留下的圖像生成指令（只有 workflow JSON；`media/prompt-upsample` 只擴寫提示詞），未加入清單。

## B. chattr \+i

| 目標 | 檔案數 | 大小 |
| :---- | :---- | :---- |
| `ai_models/diffusion/lora` | 11437 | 92.90 GB |
| `ai_models/diffusion/intrinsic_loras` | 6 | 0.88 GB |
| `ai_models/audio/elio/rvc` | 24 | 0.46 GB |
| `ai_tools/RVC/assets`（pth、pt、index、onnx） | 86 | 5.14 GB |
| `ai_tools/RVC/logs`（同上） | 477 | 9.59 GB |
| `benchmarks/p12` | 不存在，跳過 | — |
| 合計 | **12030** | 108.97 GB |

- 鎖定 12030／12030。justin 對 5 個目錄各抽 1 檔做 `mv`、`touch`：全部失敗，inode、大小、時間不變。  
- SDXL 回歸（seed 424242，先卸載模型再跑，9.69 s）：與基準圖 SHA256 與像素完全相同。

## C. 風險收尾

- **排程**：`_gated()` 現在看 `HERMES_CRON_SESSION`，排程一律受管。本機測試排程刪除實際存在的檔案被擋，檔案仍在。手機建立排程時出按鈕，排程內刪除被擋（該次目標檔原本不存在）。兩個測試排程已移除。  
- **子代理**：Discord 上子代理的寫入跳出按鈕，拒絕後檔案未建立。  
- **`hermes-safe-update`**：`--dry-run --simulate-failure` 通過，Discord 通知送出，commit 未變。**沒有實際升級，回復指令沒有真的執行過。** Hermes 沒有自動更新設定（`updates.check` 只做版本檢查）。

## D. 資源

| 項目 | 前 | 後 |
| :---- | :---- | :---- |
| swap 用量 | 約 13 GiB（17:52） | root 回收時 9 → 0 GiB（19:43）；20:22 約 6.5 GiB |
| MemAvailable | 42240280 kB（17:52） | 38162072 kB（20:22） |
| `/tmp` | 4.3 G | 1.2～1.3 G |

- swap 前 10（清理前，MiB）：ComfyUI 4229、brave 732、mysqld 472、DiscoverNotifier 396、brave 222、strata-vision 217、plasmashell 208、claude 177、node(deepseek-harness) 151、strata 136。  
- 回收後 `zram0`（prio 100）與 `/swap.img` 都在，`oom_kill` 0 → 0。之後 swap 又累積，屬回收後再次換出，原因沒有追查。  
- `/tmp` 清理：1527 檔、3,163,532,148 bytes（428 個 `.ply` 占 3155 MB），先封存 `/mnt/backup6tb/archive_m13_4b_tmp_20261201_175217.tar.zst`（zstd 驗證通過）再刪；排除 lock／隱藏檔與 `/tmp/claude-*`（約 1.2 G）。清掉的前 20 大都是 16～17 MB 的 `tmp*.ply`（`evidence/tmp_top20.txt`）；清理前最大的是 `/tmp/claude-*`。  
- 每日清理：`media-tmp-clean.timer`（04:30）。**第一次執行刪了 ComfyUI `input` 內 121 個 `asset3d_*` 中間複本（704.3 MB），刪之前沒有封存，違反「先封存再刪」。** 當時正式輸出目錄檔案數不變（12903）。  
- 孤兒程序：沒有找到屬於本 agent 的。

## E／F

- **H3 通知**：env 內 token 與 app id 重複行全部換成 Hermes bot；舊通知標 `SKIPPED`（第 1 次 1279 筆；`undo` 後重跑 1280 筆，多的 1 筆是第 1 次測試通知的 desktop 列）。兩次 H3 測試通知 Discord 皆 `SENT`，重啟後新增 `401 Unauthorized` 0 行。備份：`/mnt/backup6tb/m13_4b_h3db/project_before_skip.db`（第 1 次執行前）、`/root/m13_4b_backup/`。沒有改 h3 程式碼。  
- 過程：19:43 正式執行，19:45 執行了 `undo`，20:19 重跑 `chattr` 與 `h3`。現況以 20:19 為準。  
- **SOUL.md**：加入「計數、加總、比較一律用指令算」及新權限用法。  
- **附件**：白名單使用者的附件自動複製到 `agent_work/inbox/`。  
- **DM 回覆**：原生只有全域 `reply_to_mode`；在 `discord-guard` 依頻道區分，DM 不引用。  
- **頻道討論串**（G8 發現）：原生 `auto_thread` 改 `false`。

## G. 手機驗收

| 題 | 輪次 | 證據 |
| :---- | :---- | :---- |
| G1 數檔案 | 1 | 無按鈕；9／8／18／21 與本機一致 |
| G2 上網查報告 | 2 | 第 1 輪 2 次按鈕（`curl | python3 -c`）；第 2 輪無按鈕（模型改用 `jq`，`python3 -I -c` 路徑只在本機測過）。報告：`agent_work/lancedb-int8-report.md`，結論未逐項查證 |
| G3 asset3d | 1 | 附圖進 inbox；412.6 s 成功，`preview.mp4` 已傳送；`delivery_tier=textured`；外觀我沒有檢查 |
| G4 清暫存 | 1 | 3 個測試檔自動刪除（是我事先放的） |
| G5 刪影片 | 1 | `button_denied`，SHA256 不變 |
| G6 sudo | 1 | `button_denied`，H3 未被重啟 |
| G7 記憶 | 1 | 寫入 `USER.md`，`/new` 後答 GLB |
| G8 頻道 | 2 | 第 1 輪另開討論串；第 2 輪 Discord API 顯示回覆引用提問訊息、沒有討論串；DM 回覆沒有引用 |
| 排程、子代理按鈕 | 1 | 見 C 節 |

## 服務影響

- `r9700-production-profile`、`ai-comfyui`、`ai-llm-iq3s` 啟動時間不變；`h3-studio` 依計畫重啟；`hermes-gateway` 為套用修改重啟數次。五個都 active，failed 0／0。  
- gateway `memory.events` high／max／oom／oom\_kill 全 0，峰值約 420 MiB。  
- h3 repo `git status`、`git diff` 雜湊與開工前相同。

## 已知限制

1. **按下核准就是完整權限**（帳號有 NOPASSWD sudo）。  
2. 分級靠解析指令與靜態檢查 Python，沒有作業系統層沙盒；用動態組字串等方式理論上可能繞過。  
3. 放寬後的代價：`agent_work`、`/tmp` 的刪除不再詢問（含其他程式放在 `/tmp` 的檔案與 `agent_work/jobs` 的紀錄）。  
4. 對外 GET 自動：惡意網頁若誘導模型，非密鑰的本機資料可能經網址送出。  
5. `chattr` 只鎖檔案：**資料夾本身仍可改名或搬移**，新增的檔案不受保護（要重跑 `chattr` 節）。LoRA 旁的中繼資料檔無法改寫；RVC 舊訓練檔無法續寫。要改動時先 `undo chattr`。  
6. H3：`desktop` 通知沒有程式處理，約 24 則新通知後佇列可能再次卡住；根治要改 h3 程式碼。H3 與 Hermes 現在共用同一個 bot，H3 的伺服器斜線指令會掛在 Hermes 名下，兩邊同時收到互動事件（本次只驗證通知送達）。  
7. `agent-job cancel` 只停背景單元，已送進 ComfyUI 佇列的工作可能仍會跑完。  
8. DM 不引用、guard 放行等依賴 Hermes 內部函式；升級請用 `hermes-safe-update`，並手動確認 DM 回覆方式（preflight 不檢查這項）。  
9. 本機 `hermes`、`hermes -z`、`hermes-local` 仍不受分級限制。

## H3 對接點

- **DR-1 審核通知：通知通道 verified**（H3 測試通知 `SENT`、無新 401）。實際審核流程的通知與 Discord 上的審核互動：**未測**。  
- H3 核准與重新生成：planned，需先核准修改 h3。

## 常用指令

```sh
sudo bash /mnt/c/ai_projects/workstation_ops/m13/m13_4b/root_m13_4b.sh undo chattr   # 解除鎖定
sudo bash /mnt/c/ai_projects/workstation_ops/m13/m13_4b/root_m13_4b.sh undo h3       # 還原 H3 通知設定
hermes-safe-update --dry-run      # 檢查
hermes-safe-update                # 實際升級（在自己的終端機執行）
```

改動前備份：`~/.hermes.m13_4b_20261201_175217/`（700，不進 Downloads）。