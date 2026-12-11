# Phase B 結案（統一 MCP 閘道）— 2026-12-09

閘道：`/mnt/c/ai_tools/mcp-gateway/gateway.py`（FastMCP proxy，127.0.0.1:8770，每 client 一個 Bearer token，稽核 JSONL 在 `/mnt/c/ai_projects/agent_audit/`）。

## 1. 各組工具數與 token（tool description 的 token）
| 組 | 工具數 | token | 備註 |
|---|---|---|---|
| knowledge | 4 | 916 | RAG 查詢 |
| web | 25 | 4,919 | 完整瀏覽器（Playwright MCP），含需 Owner 確認的動作；不進任何 profile |
| web-read | 8 | 1,662 | 唯讀瀏覽 |
| create | 10 | 1,569 | Blender 6＋媒體 4（media_import/probe/qc/ffmpeg）；舊 6 個為 1,005，媒體 4 個 762 |
| game | 4 | 759 | godot_check/test/screenshot/log |
| desktop（C1 新增） | 13 | 1,848 | kwin-mcp 整個在沙盒內，裁剪後的 13 個工具；原 kwin 直連為 37 個／10,112 |

## 2. 隔離模型
- **沙盒**：create、game 的後端都在 `agent-exec`（bwrap，root 安裝、未改）內：無網路、`/work` 唯讀、只可寫 `agent_work/tool_out/<組>-<client>/<job>`；GPU 只掛 `/dev/nvidia*`（AMD 不可見）。
- **per-job ACL**：job 目錄靜止時 `u:agent:---`，執行中以 refcount＋flock 暫時授予 `rwx`，結束即收回。
- **ticket**：長工作（渲染、截圖）非同步，ticket 檔記 pid＋/proc start time，獨立 `systemd-run --user --scope`（CPUQuota）worker，閘道重啟後可恢復。
- **gpu-lease**：用 GPU 的工作先取 BATCH 租約（NVENC、Blender 渲染）；Godot 截圖實測 GPU 不可用，走 llvmpipe。
- **閒置回收**：每 (後端, client) lazy 啟動，閒置逾時回收（有 active ticket 不回收）。
- **7 天清理**：job 目錄保留 7 天，閘道定期清理（create、game 皆涵蓋）。
- **agent-gate**：`code-run` 以 git worktree 隔離，gate 檢查 outside_writes／history_rewrite／test_tamper／regression／godot_uid；Godot 專案回歸在沙盒內跑。

## 3. 各 profile 組成
| profile | 組成 | 工具 token |
|---|---|---|
| coding | knowledge | 916 |
| interactive（預設） | knowledge＋web-read | 2,377 |
| create | knowledge＋create | 2,284 |
| game | knowledge＋game | 1,474 |
| desktop | knowledge＋web-read＋kwin（直連 kwin-mcp-audit；C1 已改走閘道 /mcp/desktop，見 C1 報告，現為 4,024） | 12,288（C1 前） |

切換：claude-local／pi-local 用 profile 檔，omp `--only-mcp`，hermes `-t`（以 `reload-clients` 重載 ailocal gateway），opencode 用 `--agent`（其他 agent 對不屬於它的組一律 deny）。

## 4. 已知限制（彙整 B1～B2c）
- Bearer token 只能辨識 client／寫稽核，擋不住同一使用者下的 agent；閘道只綁 127.0.0.1（B1）。
- `web` 為單一共享瀏覽器；需 Owner 確認的動作在閘道下一律拒絕（B1）。
- create：同 client 的不同 job 彼此不隔離（client 之間隔離）；排隊渲染可能超過 CLI 的 MCP 逾時；llvmpipe 純 CPU 渲染吃 CPU（B2a）。
- 媒體：`media_ffmpeg` 以副檔名辨認輸出；`freezedetect` 對超過 2 秒的靜止圖片判凍結；h3 clip 用 `h3_clip` preset（響度只警告）（B2b）。
- hermes ailocal gateway 的工具清單啟動時固定，增減工具需 `reload-clients`；opencode 擷取需接管線且每 agent 一組實例（B2b）。
- Godot：本機無 xvfb-run，截圖走沙盒內 `kwin_wayland --virtual`＋llvmpipe；NVIDIA 路徑不可用（EGL 取不到 display）；`godot_uid` 對自編 uid 嚴格，新資源缺 `.uid` 只警告；gate 依賴 `tests/run_tests.gd` 約定（B2c）。
- 截圖只代表第 N 幀，互動行為靠測試驗證（B2c）。

## 5. 各輪 commit
| 輪 | commit |
|---|---|
| B1 | 573fb5b |
| B1b | 8520456 |
| B2a | 1d1f538 |
| B2a-fix | b896d62 |
| B2b | ea41845、221f7cf |
| B2c | 3de5742 |
| C0c（pyc 移出版控） | c1260a8 |
| C1 | 見 `coding_agent/phase_c/c1/c1_report.md` |
