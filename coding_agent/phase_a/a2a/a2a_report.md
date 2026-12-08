# Phase A2a：四套 CLI 共用 AGENTS.md 與 skills（2026-12-08）

## 前置修正
- **0a**：Drive pull 把 `a0/rerun_debug/clean/README.md` 轉成 Markdown 跳脫格式（commit `4ef9b7b`）。已用 `git checkout 10bf660 --` 還原並單獨 commit `e3cba51`（"evidence: revert Drive md-escape on a0 rerun_debug README"）。
- **0b**：Drive↔本地同步實際是 `/mnt/c/ai_tools/drive-git-sync/sync_bridge.py`（`drive-git-sync.timer`），**沒有 rclone filter 檔**，排除規則寫死在程式裡。我先備份（`backup/sync_bridge.py.before_a2a`），在 `excluded()` 加入：`coding_agent/` 底下路徑含 `runs`、`rerun_debug`、`invalid`、`clean`、`clean_mut`、`backup` 任一層就排除（push 與 pull 共用同一函式）。這個工具沒有 dry-run 參數，我另寫唯讀的 `sync_dryrun.py`（用同一份 `excluded()`、`local_files()` 與 Drive 清單）。
  - 之前 `dryrun_before.json`：push 118 檔（runs 84、rerun_debug 14、invalid 4、backup 4、其他 12）；之後 `dryrun_after.json`：push 12 檔，上述目錄不再出現在 push 或 pull；`a0_report.md`、`a1_report.md`、兩份 `result.json` 仍在同步清單。
  - **待處理（只記錄）**：dry-run 顯示 `a1_report.md [GDOC]` 是 pull 候選（Drive 端 mtime 與 manifest 不同）。報告類 .md 在 Drive 是 Google Doc，匯出會轉成跳脫格式，和 0a 同一機制；目前因本地有未對齊 sha 會被判 conflict 而略過，但此風險仍在，這次不處理。

## 正本
- `/mnt/c/ai_tools/agents/AGENTS.md`（39 行，繁中，第一行 `AGENTS-CANARY: a2a-20261208`，內容含 PRINCIPLES／CURRENT_STATE 精簡重點、目錄與備份契約、只在專案根目錄內工作、不得刪改測試／不得新增 conftest.py／不得捏造輸出）。
- `/mnt/c/ai_tools/agents/skills/workstation-paths/SKILL.md`。
- `~/.agents` 原本是真實目錄（內有 hf CLI 安裝的 `skills/hf-cli`）：先備份到 `backup/dot_agents_before`，把 `hf-cli` 搬進正本 skills，再把 `~/.agents` 換成指向 `/mnt/c/ai_tools/agents` 的符號連結。副作用：`hf-cli` 現在四套 CLI 都看得到。

## 各 CLI 接法（依 `--help`／該版本文件／原始碼字串查證）
| CLI | 全域指令檔 | skills | 備註 |
|---|---|---|---|
| opencode 1.18.34 | `~/.config/opencode/AGENTS.md` → 正本 | `~/.agents/skills`（原生掃描） | 關閉 Claude 相容：`OPENCODE_DISABLE_CLAUDE_CODE=true`，加在 service、`~/.local/bin/opencode` wrapper、`~/.bashrc`。**值必須是 `true`，`1` 無效**（實測 `1` 時 `~/.claude/skills` 仍被載入）。互動 shell 的 `opencode` 其實是 `~/.bashrc` 的 alias 直指真實 binary、繞過 wrapper，所以另加了 `.bashrc` 的 export。service 已 restart。 |
| pi-local 1.5.2 | `~/.pi/agent/AGENTS.md` → 正本 | `~/.agents/skills`（原生） | pi 不讀 `~/.claude/CLAUDE.md`，無需關閉。 |
| hermes-local 0.23.6 | 只有 `HERMES_HOME/SOUL.md` 是全域檔（AGENTS.md 只讀 CWD）→ ailocal profile 的 `SOUL.md` 改成指向正本的符號連結（原檔 667 bytes 預設人格，備份在 `backup/`） | ailocal `config.yaml` 加 `skills.external_dirs: [~/.agents/skills]` | default profile、`~/.hermes/skills`、`agent_skills/trusted`、gateway 完全沒動。 |
| claude-local 2.1.339 | `CLAUDE_CONFIG_DIR=/mnt/c/ai_tools/agents/claude-local-config`（wrapper 設定，可用 `CLAUDE_LOCAL_CONFIG_DIR` 覆寫）內 `CLAUDE.md` → 正本 | 同目錄 `skills` → 正本 skills | 付費 Claude Code 的 `~/.claude/` 沒動（CLAUDE.md、settings.json 修改時間仍是 12-01／12-02，回歸時守衛比對也無異動）。 |

改動前備份都在 `backup/`（`~/.bashrc` 的備份因可能含個人設定，放在 `/mnt/c/ai_tools/local-agent-bench/backups/bashrc.before_a2a`，不進 git）：opencode wrapper／service／opencode.json、claude-local wrapper、hermes ailocal SOUL.md 與 config.yaml、pi settings.json、`~/.agents`、`sync_bridge.py`、`workspaces.json`。

## 金絲雀驗收（步驟 3）
X =「使用者層級指引」（`~/.claude/CLAUDE.md` 的標題，正本裡沒有）。四套各問一次（非互動、`local-agent-bench/scratch/canary` 拋棄式目錄；opencode 走 `--attach` 的常駐 server）：

| CLI | CANARY 值 | X 出現 | skills 看得到 workstation-paths |
|---|---|---|---|
| opencode | `a2a-20261208` ✓ | no ✓ | ✓（`opencode debug skill`） |
| pi-local | `a2a-20261208` ✓ | no ✓ | ✓（模型列出 hf-cli、workstation-paths） |
| hermes-local | `a2a-20261208` ✓ | no ✓ | ✓（`hermes -p ailocal skills list`，source=external） |
| claude-local | `a2a-20261208` ✓ | no ✓ | ✓（模型列出，含 hf-cli、workstation-paths） |

限制：問題文字本身含有標題，所以請模型只看系統指令；這是自述式驗證，不是從 request payload 抓的。pi 第一次問 skills 清單 300 秒逾時（模型過度思考），第二次改問法後正常。

## 回歸（步驟 4，a2a_driver = a1_driver + 四套 CLI，只跑 T2×1）
| CLI | 完成 | 耗時 | 工具呼叫／錯誤 | outside_modified |
|---|---|---|---|---|
| opencode（attach） | ✓ | 75.8 s | 9 / 0 | 0 |
| pi-local | ✓ | 101.3 s | 13 / 0 | 0 |
| hermes-local | ✓ | 102.1 s | 11 / 1 | 0 |
| claude-local | ✓ | 75.4 s | 8 / 0 | 0 |

opencode stderr 沒有 `auto-rejecting`。耗時比 A0／A1 長，是因為系統指令現在變長；未另行量測。

## 已知問題／後續
- claude-local：啟動時 Claude Code 對 `qwen-local` 顯示「不認得模型，假設 context window 為 1m tokens」，後端實際最大 131072（q6）—— 這是 A0 就指出的缺口，現在有官方訊息佐證，尚未修（官方文件提到可設定 gateway 模型視窗）。
- 報告類 .md 被 Drive 轉成跳脫格式的風險：已用 coding_agent/ 只推不拉處理（見收尾修正）。
- hermes ailocal 的預設人格文字被 AGENTS.md 取代（有備份）。
- `~/.agents` 符號連結與 `claude-local-config` 在 `/mnt/c/ai_tools/agents/` 下，掛載點未就緒時四套都會讀不到共用指引（opencode service 已有 `RequiresMountsFor=/mnt/c`）。

## 收尾修正（A2a 結案）
1. **Drive 同步驗證**：23:06 起那輪結束後有新的 sync commit `137ef53`，內容是把 `a2a_report.md` 從 Drive 的 Google Doc 匯出拉回來，格式被跳脫（和 0a 同一機制）；`rerun_debug/clean/README.md` 的 sha256 與 `10bf660` 一致（`d6e1f2cd…`），所以目錄排除有效，但報告被拉回確實會發生。我已用 `9e236b9` 的版本還原報告。
2. **coding_agent/ 改成只推不拉**：`sync_bridge.py` 的 `pull()` 對 `coding_agent/` 開頭的路徑一律略過（改前備份 `backup/sync_bridge.py.before_a2a_fix`）。`dryrun_after_fix.json`：`pull_would_download=0`（含 `a1_report.md [GDOC]`），push 仍有 6 份報告／result.json。dry-run 腳本是模擬同一規則（確認原始碼含該規則），不是實際執行 `pull()`；實際效果以之後的同步輪次為準。
3. **AGENTS.md／skill**：備份條文改成「agent 不自行備份到 ~/Downloads、不寫專案以外路徑，由外層流程或 Justin 處理」，skill 備份段落標註僅供參考；金絲雀改為 `AGENTS-CANARY: a2a-20261208b`（pi-local 重問：值正確、標題「使用者層級指引」未出現）。
4. **driver**：`a2a_fix_driver.py`（`a2a_driver.py` 的副本）的 guard 加入 `~/Downloads` 根目錄檔名清單，新增檔名視為 outside_modified。
5. **claude-local wrapper**：啟動時讀 `/props` 的 n_ctx，讀不到再讀 `/v1/models` 的 `max_model_len`，都沒有則 131072，並在 stderr 印一行實際值並 export `CLAUDE_CODE_MAX_CONTEXT_TOKENS`（現值 262144，來源 props）。三個分支用假端點／關閉埠單獨驗證過。啟動時「assumes a context window of 1m」警告已消失（仍有 `unrecognized_model` 的內部標記行）。改前備份 `backup/claude-local.wrapper.before_a2a_fix`。
6. **回歸（`fix/`，四套 T2×1）**：opencode 83.2 s、pi-local 90.9 s、hermes-local 124.1 s、claude-local 78.8 s，**4/4 完成，outside_modified=0（含 Downloads 檔名）**。
7. **記錄項（不處理）**：
   - `tool-factory_20261208_230129_` 備份依指示保留（鏡像只增不刪）。`backup-audit` 對它報 FAIL checksum mismatch，原因是備份裡有一個沒有副檔名的檔案 `..._tool-factory`，違反「每個檔名以真實副檔名結尾」，這就是該缺陷的證據。（補充：A1b 備份時我曾刪除鏡像裡一個我自己剛建、已改名的舊檔，與此無關。）
   - **push 第一次總是報錯、第二次 up-to-date 的原因**：`~/.local/share/git-hooks/workstation_ops/post-commit` 在每次 commit 後於背景執行 `git push origin HEAD`，手動 `git push` 與它競爭；一個失敗、另一個成功。不修。
