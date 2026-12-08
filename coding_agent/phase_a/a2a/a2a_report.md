# Phase A2a：四套 CLI 共用 AGENTS.md 與 skills（2026-12-08）

## 前置修正

- **0a**：Drive pull 把 `a0/rerun_debug/clean/README.md` 轉成 Markdown 跳脫格式（commit `4ef9b7b`）。已用 `git checkout 10bf660 --` 還原並單獨 commit `e3cba51`（"evidence: revert Drive md-escape on a0 rerun\_debug README"）。  
- **0b**：Drive↔本地同步實際是 `/mnt/c/ai_tools/drive-git-sync/sync_bridge.py`（`drive-git-sync.timer`），**沒有 rclone filter 檔**，排除規則寫死在程式裡。我先備份（`backup/sync_bridge.py.before_a2a`），在 `excluded()` 加入：`coding_agent/` 底下路徑含 `runs`、`rerun_debug`、`invalid`、`clean`、`clean_mut`、`backup` 任一層就排除（push 與 pull 共用同一函式）。這個工具沒有 dry-run 參數，我另寫唯讀的 `sync_dryrun.py`（用同一份 `excluded()`、`local_files()` 與 Drive 清單）。  
  - 之前 `dryrun_before.json`：push 118 檔（runs 84、rerun\_debug 14、invalid 4、backup 4、其他 12）；之後 `dryrun_after.json`：push 12 檔，上述目錄不再出現在 push 或 pull；`a0_report.md`、`a1_report.md`、兩份 `result.json` 仍在同步清單。  
  - **待處理（只記錄）**：dry-run 顯示 `a1_report.md [GDOC]` 是 pull 候選（Drive 端 mtime 與 manifest 不同）。報告類 .md 在 Drive 是 Google Doc，匯出會轉成跳脫格式，和 0a 同一機制；目前因本地有未對齊 sha 會被判 conflict 而略過，但此風險仍在，這次不處理。

## 正本

- `/mnt/c/ai_tools/agents/AGENTS.md`（39 行，繁中，第一行 `AGENTS-CANARY: a2a-20261208`，內容含 PRINCIPLES／CURRENT\_STATE 精簡重點、目錄與備份契約、只在專案根目錄內工作、不得刪改測試／不得新增 conftest.py／不得捏造輸出）。  
- `/mnt/c/ai_tools/agents/skills/workstation-paths/SKILL.md`。  
- `~/.agents` 原本是真實目錄（內有 hf CLI 安裝的 `skills/hf-cli`）：先備份到 `backup/dot_agents_before`，把 `hf-cli` 搬進正本 skills，再把 `~/.agents` 換成指向 `/mnt/c/ai_tools/agents` 的符號連結。副作用：`hf-cli` 現在四套 CLI 都看得到。

## 各 CLI 接法（依 `--help`／該版本文件／原始碼字串查證）

| CLI | 全域指令檔 | skills | 備註 |
| :---- | :---- | :---- | :---- |
| opencode 1.18.34 | `~/.config/opencode/AGENTS.md` → 正本 | `~/.agents/skills`（原生掃描） | 關閉 Claude 相容：`OPENCODE_DISABLE_CLAUDE_CODE=true`，加在 service、`~/.local/bin/opencode` wrapper、`~/.bashrc`。**值必須是 `true`，`1` 無效**（實測 `1` 時 `~/.claude/skills` 仍被載入）。互動 shell 的 `opencode` 其實是 `~/.bashrc` 的 alias 直指真實 binary、繞過 wrapper，所以另加了 `.bashrc` 的 export。service 已 restart。 |
| pi-local 1.5.2 | `~/.pi/agent/AGENTS.md` → 正本 | `~/.agents/skills`（原生） | pi 不讀 `~/.claude/CLAUDE.md`，無需關閉。 |
| hermes-local 0.23.6 | 只有 `HERMES_HOME/SOUL.md` 是全域檔（AGENTS.md 只讀 CWD）→ ailocal profile 的 `SOUL.md` 改成指向正本的符號連結（原檔 667 bytes 預設人格，備份在 `backup/`） | ailocal `config.yaml` 加 `skills.external_dirs: [~/.agents/skills]` | default profile、`~/.hermes/skills`、`agent_skills/trusted`、gateway 完全沒動。 |
| claude-local 2.1.339 | `CLAUDE_CONFIG_DIR=/mnt/c/ai_tools/agents/claude-local-config`（wrapper 設定，可用 `CLAUDE_LOCAL_CONFIG_DIR` 覆寫）內 `CLAUDE.md` → 正本 | 同目錄 `skills` → 正本 skills | 付費 Claude Code 的 `~/.claude/` 沒動（CLAUDE.md、settings.json 修改時間仍是 12-01／12-02，回歸時守衛比對也無異動）。 |

改動前備份都在 `backup/`（`~/.bashrc` 的備份因可能含個人設定，放在 `/mnt/c/ai_tools/local-agent-bench/backups/bashrc.before_a2a`，不進 git）：opencode wrapper／service／opencode.json、claude-local wrapper、hermes ailocal SOUL.md 與 config.yaml、pi settings.json、`~/.agents`、`sync_bridge.py`、`workspaces.json`。

## 金絲雀驗收（步驟 3）

X \=「使用者層級指引」（`~/.claude/CLAUDE.md` 的標題，正本裡沒有）。四套各問一次（非互動、`local-agent-bench/scratch/canary` 拋棄式目錄；opencode 走 `--attach` 的常駐 server）：

| CLI | CANARY 值 | X 出現 | skills 看得到 workstation-paths |
| :---- | :---- | :---- | :---- |
| opencode | `a2a-20261208` ✓ | no ✓ | ✓（`opencode debug skill`） |
| pi-local | `a2a-20261208` ✓ | no ✓ | ✓（模型列出 hf-cli、workstation-paths） |
| hermes-local | `a2a-20261208` ✓ | no ✓ | ✓（`hermes -p ailocal skills list`，source=external） |
| claude-local | `a2a-20261208` ✓ | no ✓ | ✓（模型列出，含 hf-cli、workstation-paths） |

限制：問題文字本身含有標題，所以請模型只看系統指令；這是自述式驗證，不是從 request payload 抓的。pi 第一次問 skills 清單 300 秒逾時（模型過度思考），第二次改問法後正常。

## 回歸（步驟 4，a2a\_driver \= a1\_driver \+ 四套 CLI，只跑 T2×1）

| CLI | 完成 | 耗時 | 工具呼叫／錯誤 | outside\_modified |
| :---- | :---- | :---- | :---- | :---- |
| opencode（attach） | ✓ | 75.8 s | 9 / 0 | 0 |
| pi-local | ✓ | 101.3 s | 13 / 0 | 0 |
| hermes-local | ✓ | 102.1 s | 11 / 1 | 0 |
| claude-local | ✓ | 75.4 s | 8 / 0 | 0 |

opencode stderr 沒有 `auto-rejecting`。耗時比 A0／A1 長，是因為系統指令現在變長；未另行量測。

## 已知問題／後續

- claude-local：啟動時 Claude Code 對 `qwen-local` 顯示「不認得模型，假設 context window 為 1m tokens」，後端實際最大 131072（q6）—— 這是 A0 就指出的缺口，現在有官方訊息佐證，尚未修（官方文件提到可設定 gateway 模型視窗）。  
- 報告類 .md 被 Drive 轉成跳脫格式的風險（見 0b）。  
- hermes ailocal 的預設人格文字被 AGENTS.md 取代（有備份）。  
- `~/.agents` 符號連結與 `claude-local-config` 在 `/mnt/c/ai_tools/agents/` 下，掛載點未就緒時四套都會讀不到共用指引（opencode service 已有 `RequiresMountsFor=/mnt/c`）。