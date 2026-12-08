# Phase A1：opencode 常駐服務化與權限修正（2026-12-08）

## 做了什麼
1. 備份 `~/.config/opencode/` 到 `backup/`（不含 node_modules；備份時 server.env 尚未建立）。舊 `config.json` 改名 `config.json.legacy.bak`。
2. `opencode.json`（最終版 `opencode.json.final`）：provider 仍為 127.0.0.1:8080/v1 `qwen-local`，limit 131072 / 16384，`enabled_providers` 只剩 `local`。
   - 權限語法依官方 schema（`PermissionRuleConfig` 可為「路徑 pattern → ask/allow/deny」物件）：`external_directory: {"*":"deny", "<docs>/**":"allow"}`；`edit: {"*":"allow", "<docs>/**":"deny"}`；bash/read/glob/grep/list allow。
   - LSP：`lsp.python` 指向本機既有的 pyright（`~/.hermes/lsp/bin/pyright-langserver --stdio`，借用 Hermes 的安裝，未修改它），`opencode debug lsp diagnostics` 對測試檔回傳了 Pyright 診斷。
3. `opencode-server.service`（user unit，見 `opencode-server.service`）：`opencode serve --hostname 127.0.0.1 --port 4096`，密碼由 `server.env`（600）載入，明確設定 HOME/PATH/XDG_*（XDG_CACHE_HOME 與互動終端機相同為 `/mnt/c/ai_cache`），`OPENCODE_DISABLE_LSP_DOWNLOAD=true`，`Restart=on-failure`。啟動前確認 4096 沒被佔用；已 enable --now。密碼沒有出現在任何證據檔（已 grep 檢查）。
4. 雙介面驗證：無密碼 → HTTP 401，有密碼 → 200；`opencode run --attach` 的 session 出現在 server `/session` 清單（Web UI 讀同一份）；`restart` 後 session 仍在。

## 回歸驗收（opencode，attach 模式，同一套 grader）
| 項目 | A0 | A1 |
|---|---|---|
| T1 完成 | 1/2（中位 73.5 s） | **2/2**（中位 95.7 s） |
| T2 完成 | 0/2（中位 27.4 s） | **2/2**（中位 41.6 s） |
| stderr `auto-rejecting` | 7 次 | **0 次** |
| 改到複本以外的檔案 | 0 | 0 |

4/4 達成，不需重跑。其他三套未重測，沿用 A0 結果（pi/hermes/claude 皆 4/4）。

## 已知限制（照實記錄）
- **docs 寫入拒絕沒有驗證成功**：用絕對路徑 pattern `edit` deny 時，write 工具對 `docs/` 寫入成功了（探測檔已立刻刪除）；改用 `**/workstation_ops/docs/**` 的探測則是 client 卡住 150～300 秒、沒建立 session、沒寫檔，原因未查。依停止條件不展開調查，最終設定維持回歸測試時用的版本（絕對路徑）。因此「docs 唯讀」目前只有 read 放行與其他外部路徑被拒（`/etc/hostname` 實測被規則拒絕）有驗證，docs 寫入保護不可依賴 opencode 設定，要靠檔案權限或 git。
- 這次 4 筆實測 agent 都沒有去讀 docs，所以 A0 缺陷的直接情境（讀 PRINCIPLES.md）是用另外的探測驗證放行（read completed），不是 driver 內觸發。
- pyright 是借用 Hermes 目錄的安裝，Hermes 若重整 `~/.hermes/lsp` 會讓 opencode LSP 失效。
- docs 寫入保護改由 Phase A 的 worktree＋Stop Hook 負責，不靠 opencode 設定。
- 測試基準已搬到 `/mnt/c/ai_tools/local-agent-bench/a0_fixtures/`（base、base_t2、_grader/hidden，附 SHA256SUMS.txt）；a0／a1 driver 已改指向新位置，拋棄式 runs 在 `local-agent-bench/scratch/runs/`。本報告的 A1 實測是在搬移前於 `/tmp` 下跑的。
- `opencode-server.service` 已加 `RequiresMountsFor=/mnt/c`、`After/Wants=network-online.target`，Linger 為 yes。
- `/tmp` 下 `opencode_T*` 複本被 A1 覆蓋重建（A0 證據在 `a0/`，未動）。

## 證據
`result.json`、`runs/`、`a1_driver.py`（A0 driver 副本，opencode 改 `--attach --dir`）、`opencode.json.final`、`opencode-server.service`、`backup/`、`driver.log`。

---
**A1 結案**（2026-12-08；後續 A2a 見 `../a2a/a2a_report.md`）
