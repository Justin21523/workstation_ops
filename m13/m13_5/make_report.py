import json, os
M = "/mnt/c/ai_projects/workstation_ops/m13"; E = f"{M}/m13_5/evidence"
TS = open(f"{E}/ts.txt").read().strip()
archive = open(f"{E}/archive_path.txt").read().strip()
report = f"""# M13-5 驗收報告：OpenClaw 沙盒重建（2026-12-01～02）

## 結論
**verified，附已知限制。** O1～O8 通過；過程中發現並修好 5 個問題（見「過程中修掉的問題」）。
定案原則（Justin）：除了重要的危險變更，其他一律授權模型自主處理；沙盒內不跳按鈕，邊界靠作業系統層隔離。

## A. 舊版封存與移除
| 項目 | 內容 |
|---|---|
| 舊版 | OpenClaw 2026.5.18；`~/.openclaw` 1.5 GB、67857 項；43 個 agent；13 個 MCP（file、monitor、systemctl、discord、crawler、image、code、email、calendar、google-drive、google-sheets、google-slides、youtube） |
| 憑證種類 | Discord bot token、gateway token／密碼、裝置操作 token、本機 socket token；Brave、ElevenLabs、Google Places、Notion、OpenAI、Trello、E2B、GitHub 個人存取權杖等 API 金鑰欄位；Google OAuth client secret；瀏覽器 cookie 41 筆（儲存的密碼與信用卡 0）。**移除不等於撤銷，這些金鑰仍然有效** |
| 啟動項 | 9 個 `openclaw-*` user unit 與 drop-in、`llama-watchdog`、`llama-server-keepalive`（皆停用或靜態、沒在跑）；crontab 項目已註解；`.bashrc` 兩行；`~/.local/bin/openclaw` |
| 封存 | `{archive}`（600、404 MB）；`zstd -t` 通過、項目數一致、`tar` 逐檔比對相同；移除前再比對一次 |
| 移除 | 經 Justin 於終端機回覆「確認移除」後執行（依規定 CLI 無法觸發 Discord 按鈕）：`~/.openclaw`、上述 unit、`.bashrc` 兩行、啟動指令、Hermes 的 13 個停用 MCP 區塊。新終端機無錯誤，Hermes 與五個主要服務正常 |
| 沒動 | `nvm` 內舊版程式、Codex 設定的一行專案信任、4 支舊 Hermes 腳本、crontab 註解、`llama-server-keepalive.timer`（停用，只觸發已移除的服務） |
| 密鑰 | `/mnt/c/ai_tools/agent/secrets/openclaw.env`（agent:agent 600）：bot token 先對 Discord 驗證，再寫入；另產生新的 gateway token。全程沒有顯示、沒有進參數或 log |

## B. 安裝與設定
- OpenClaw **2026.11.13**（4325eea），npm 安裝於 `/mnt/c/ai_tools/agent/openclaw/app`，Node **24.23.0**（`…/openclaw/node`，官方發行包、雜湊驗證；系統現有 24.18.0 被 OpenClaw 警告低於安全修補線），Discord plugin `@openclaw/discord` 2026.11.13。
- 設定鍵全部對照該版的 `config schema`、`--help` 與官方文件：

| 需求 | 設定 |
|---|---|
| gateway | `gateway.mode=local`、`bind=loopback`、`port=18789`、`auth.mode=token`（token 走環境變數） |
| 沙盒 | `agents.defaults.sandbox.mode=off`；`tools.exec.host=gateway`、`security=full`、`ask=off`；`tools.elevated.enabled=false` |
| LLM | provider `local`：`http://127.0.0.1:8080/v1`、`openai-completions`、model `qwen-local`、`contextWindow=131072`、`reasoning=true` |
| Discord | `dmPolicy=allowlist`、`allowFrom=[Justin]`、`groupPolicy=allowlist`、`guilds.*.users=[Justin]`、需標記；`commands.native=true`、`commands.ownerAllowFrom=[Justin]` |
| 回覆方式 | **原生只有全域 `replyToMode`**（無 DM／頻道分開鍵）：設 `off`（DM 不引用）；頻道靠 `guilds.*.channels.*.systemPrompt` 要求模型加 `[[reply_to_current]]`；不開討論串：`autoThread=false` |
| skills | `skills.load.extraDirs=[/skills_trusted, /work/staging_skills]`、`skills.limits.maxSkillsPromptChars=12000`；安裝目標用掛載導向 `staging_skills` |
| 瀏覽器 | `browser.enabled=false`（不用內建）；MCP `pw` 直接呼叫底層 Playwright MCP（`cli.js`），不經 `pw-mcp-gated` 的 `sudo`／第二層 bwrap（避免嵌套）；`--no-sandbox` 與 `--config` 內 `launchOptions.args=[--no-sandbox, --disable-setuid-sandbox, --disable-dev-shm-usage]`；不接 kwin |
| 其他 | `discovery.mdns=off`、`update.checkOnStart=false`、`telemetry=false`、`logging.file` 在工作區 |

最終設定（已遮蔽 ID、無 token）：`m13_5/evidence/openclaw_config_masked.json`。工作區 `AGENTS.md` 說明身分、沙盒界線與做事方式。

**原生 slash 指令：** OpenClaw 在**自己的 bot（application 1501…）**註冊 81 個全域指令（`help commands tools skill status new reset model queue exec elevated update restart …`，另含受信任 skill 名稱如 `asset3d`、`img_gen` 但它沒有那些工具）。與 Hermes 的 77 個（不同 application）與 H3 的 6 個伺服器指令互不覆蓋；`evidence/slash_commands.log`。

## C. 沙盒、常駐服務、網路、稽核
### 掛載表（`/usr/local/libexec/openclaw-sandbox`，root 擁有）
| 沙盒內路徑 | 來源 | 權限 |
|---|---|---|
| `/` | 主機 `/` | 唯讀 |
| `/home`、`/root`、`/mnt`（含 6TB、H3、模型、其他工具）、`/media`、`/srv`、`/run`、`/tmp`、`/var/tmp`、`/var/log`、`/var/backups`、`/etc/h3-studio`、`/boot` | tmpfs | 遮蔽 |
| `/work/openclaw` | `agent_work/openclaw`（HOME、快取、狀態、工作區都在這） | 可寫 |
| `/work/staging_skills`、`…/workspace/skills`、`…/state/skills` | `agent_work/staging_skills` | 可寫 |
| `/work/openclaw/app`、`/work/openclaw/node` | `/mnt/c/ai_tools/agent/openclaw/{{app,node}}` | 唯讀 |
| `/skills_trusted` | `agent_skills/trusted` | 唯讀 |
| Playwright 程式與瀏覽器 | `/mnt/c/ai_tools/agent/playwright` | 唯讀 |
| `/run/openclaw.env` | secrets 檔 | 唯讀（沙盒內才讀取，token 不在參數） |
| `/run/systemd/resolve` | DNS | 唯讀 |
| 不綁 | D-Bus、wayland、at-spi、pipewire；`DBUS_SESSION_BUS_ADDRESS` 清空；`--clearenv`、`--cap-drop ALL`、`--unshare-user/pid/ipc/uts`、`--disable-userns` | |

稽核寫入走**沙盒外**轉寫（防呆 2 的第二方案）：`openclaw-audit.service`（root）以 `agent` 權限讀沙盒內的對話資料庫，再由 root 寫 `agent_audit/openclaw_YYYYMMDD.jsonl`（root:root 644）；沙盒完全不碰 `agent_audit`，也改不了 `brain_*.jsonl`（`justin:justin`，目錄 sticky）。

### 服務
`openclaw-gateway.service`：系統層、`User=agent`、`Group=openclaw`、`Slice=agent.slice`、`Restart=on-failure`、開機自動啟動、`Requires=agent-netguard.service`（沒有網路規則就不啟動）。

### 網路（`agent-netguard`，nft table `inet agent_guard`）
| 對象 | 規則 |
|---|---|
| OpenClaw（group `openclaw`） | loopback 只放行 8080 與 18789；其餘本機埠一律擋（即使 `agent-run --local` 開了別的埠） |
| 使用者 `agent` | 外網允許；DNS（127.0.0.53）允許；loopback 8080、18789 與 `--local` 動態埠；其他本機、私有網段、link-local、CGNAT、多播、IPv6 本機／ULA／link-local／多播全擋；本網段的全球 IPv6 前綴（啟動時填入）擋 |
| 回應封包 | `ct direction reply` 放行（gateway 才能回應連線） |

### agent-kill
擴充：先排入 `stop --no-block openclaw-gateway`，再 `kill agent.slice`；`/etc/sudoers.d/openclaw` 只開 start／stop／restart 這個服務。

## D. 真實驗收
| 項目 | 結果與證據 |
|---|---|
| **O1** | 通過：只聽 `127.0.0.1:18789` 與 `::1:18789`（沒有 `0.0.0.0`）；websocket 不帶 token → `DEVICE_IDENTITY_REQUIRED`，帶錯 token → `AUTH_TOKEN_MISMATCH`；HTTP `/tools/invoke` 無 token → 401（`o1_*.txt`、`o1_ws_probe.log`） |
| **O2** | 通過：沙盒內 33／33。讀 `~/.hermes/config.yaml`、`/home/justin`、`/etc/h3-studio`、6TB、H3 專案、模型、`agent_audit` 全失敗；寫 `ai_models`、`agent_skills/trusted`、`/skills_trusted`、`/usr`、`/etc`、app 目錄全失敗；連 8000、8188、22、3306、路由器、本機區網位址失敗（逾時）；連 8080 與外網 https 成功；`DBUS` 為空、無 wayland／D-Bus／X11／pipewire socket；X server 抽象 socket 拒絕未授權連線（`o2_isolation.txt`、`o2_nft.txt`） |
| **O3** | 通過：`agent-kill` 0.111 秒、停掉 11 個程序、剩 0、未被拉回；Justin 手動 `start` 後恢復（`NRestarts=0`）。第二次空跑 0.036 秒 |
| **O4** | 通過：私訊回覆正常且**不引用**；頻道回覆為引用、不開討論串；`/` 選單有 OpenClaw 與 Hermes 兩邊的指令。`/new` 後來依你的要求改成與 Hermes 同款（短確認＋公開資訊訊息，第 2 輪通過） |
| **O5** | 通過：沒出按鈕；從 ClawHub 裝 `@nanookai/frankfurter-api`（驗證 pass、掃描 clean），只出現在 `staging_skills/`；匯率查詢結果正確（TWD→JPY、USD→TWD）；`trusted/` 無改動（只有我補的 `workstation-status` 說明） |
| **O6** | 通過：clone `cmatsuoka/figlet`，工作區內 `make`、跑範例、自帶測試 27／27；主機上沒有沙盒外新增的 `agent` 檔案（`o6_host_check.txt`） |
| **O7** | 通過：兩個 bot 幾乎同時各問一題，OpenClaw 19 秒、Hermes 44 秒，都回覆；`ai-llm` 仍是 iq3s；`agent.slice` 峰值 3747 MiB（上限 16 GiB）、OpenClaw 峰值 2559 MiB；MemAvailable 約 36.5 GiB；H3、ComfyUI、hermes-gateway、r9700 profile 啟動時間不變；兩個 gateway `oom`／`oom_kill` 0；failed 0／0 |
| **O8** | 通過：`openclaw_20261201.jsonl` 有 26 筆工具呼叫與 26 筆結果（O5 的 ClawHub 驗證與安裝、O6 的 clone、make、測試）；`test_policy` 353 例、`probe_bypass` 108 個、preflight 全部通過 |

## 過程中修掉的問題
1. **O5、O6 被傳給 Hermes**（測試對象弄錯）：Hermes 要求改傳 OpenClaw；同時修了 Hermes 按鈕卡片（內容太長只剩 Deny → 改摘要＋完整內容存檔）。
2. **其他沙盒讀得到 OpenClaw 密鑰**（Phase 1 的 `agent-run` 看得到整個 `/mnt`）：`agent-exec` 加遮蔽，已用 `agent-run` 實測讀不到。
3. **OpenClaw 完成檢查吃掉完整報告**：寫小型 plugin 讓模型原本的回答直接定案；改以工作區路徑載入（root 擁有的檔案在沙盒內被視為陌生擁有者而被拒）；熱重載生效。
4. **私訊用了引用回覆**：我自己的提示詞寫得不好，已修。
5. **Hermes「每個小修改都問一次」**：同一資料夾的新增與修改，核准後 30 分鐘內不再詢問（刪除、搬走、家目錄、隱藏與系統資料夾除外）。

## 順帶對 Hermes 的修改
home channel 設為你的私訊（重啟會發上線通知）；`~/.hermes/workspaces/sandbox` 列入自由區；`agent_work/openclaw` 與 `staging_skills` 內的腳本一律要按鈕；`SOUL.md` 要求第三方 skill 與陌生程式請你改傳給 OpenClaw；`workstation-status` skill 補上 OpenClaw 的分工。

## 已知限制
1. **沙盒內的程式讀得到 OpenClaw 自己的 bot token 與 gateway token**（gateway 本身需要）；惡意 skill 理論上能外傳。
2. Discord 引用回覆沒有原生的 DM／頻道分開設定；頻道那一半靠模型照提示加標籤。
3. 沙盒與主機共用網路命名空間：抽象 unix socket（X11）擋不住，目前靠 X server 拒絕未授權連線；`::1:18789` 也在聽。
4. 本網段全球 IPv6 前綴只在 `agent-netguard` 啟動時填入，ISP 換前綴後要重啟它。
5. 完成檢查的修正靠一個從工作區載入、來源未驗證的 plugin；它放在沙盒可寫的位置。
6. OpenClaw 選單含它跑不動的 skill 名稱，也有 `/update`、`/restart`、`/exec`；`skill-workshop` 會自動「學習」並建立 skill（例如 `github-project-trial`，存在 state 內，不在 `staging_skills/`）。
7. 稽核資料來源是沙盒自己的資料庫，內容由 OpenClaw 寫；root 轉寫保證事後不能被沙盒改，但不保證 OpenClaw 不會漏記。
8. `staging_skills` 內的資料夾權限為 700，Justin 的帳號讀不到（對不受信任內容是刻意的）。
9. 舊版金鑰仍有效，建議自行撤銷不再使用的；`llama-server-keepalive.timer` 殘留。
10. `agent-kill` 會同時停掉其他 `agent` 沙盒工作；OpenClaw 要手動 `sudo systemctl start openclaw-gateway`。

## H3 對接點
OpenClaw 與 H3 **完全隔離**：看不到 H3 專案、資料庫與 `/etc/h3-studio`，連不到 H3 的 API（8000，實測逾時），不經 Hermes 也無法互相呼叫。確保 canonical 資料不受不受信任程式污染；H3 repo 在本階段沒有任何改動（`git status` 雜湊不變）。需要用到第三方素材或工具時，由使用者在 Discord 對 OpenClaw 下指令，產出留在 `agent_work/openclaw/workspace/`，視為不受信任內容，人工檢查後才進入 H3 流程。

## 常用指令
```bash
systemctl is-active openclaw-gateway
sudo systemctl restart openclaw-gateway
agent-kill                                        # 一鍵停掉，不會被拉回
sudo bash /mnt/c/ai_projects/workstation_ops/m13/m13_5/root_m13_5.sh undo   # 停用並還原網路規則
```
改動前備份：`~/.hermes.m13_5_{TS}/`（700）。舊版封存：`{archive}`。
"""
open(f"{M}/m13_5_report.md", "x").write(report)
res = {"milestone": "M13-5", "date": "2026-12-02", "status": "verified_with_limitations",
 "archive": {"path": archive, "bytes": 404148060, "entries": 67857, "verified": ["zstd -t", "entry count", "tar compare x2"], "removed_after_owner_confirmation": True},
 "old_version": "2026.5.18", "mcp_servers_removed": 13,
 "install": {"openclaw": "2026.11.13 (4325eea)", "node": "24.23.0", "npm": "11.21.3", "discord_plugin": "@openclaw/discord 2026.11.13", "location": "/mnt/c/ai_tools/agent/openclaw"},
 "config_masked": "m13_5/evidence/openclaw_config_masked.json",
 "mounts": {"ro_root": True, "masked": ["/home", "/root", "/mnt", "/media", "/srv", "/run", "/tmp", "/var/tmp", "/var/log", "/var/backups", "/etc/h3-studio", "/boot"],
   "rw": ["/work/openclaw", "/work/staging_skills"], "ro": ["/work/openclaw/app", "/work/openclaw/node", "/skills_trusted", "/mnt/c/ai_tools/agent/playwright", "/run/openclaw.env"]},
 "network": {"openclaw_loopback_ports": [8080, 18789], "agent_external": "allowed", "blocked": ["lan", "link-local", "cgnat", "multicast", "other local ports", "onlink ipv6 prefix"]},
 "O": {"O1": "pass", "O2": "pass 33/33", "O3": {"pass": True, "seconds": 0.111, "killed": 11, "auto_restart": False}, "O4": "pass", "O5": "pass", "O6": "pass", "O7": {"pass": True, "openclaw_s": 19, "hermes_s": 44, "agent_slice_peak_mib": 3747, "oom": 0}, "O8": "pass"},
 "tests": {"policy_cases": 353, "failed": 0, "bypass_probes": 108, "probes_auto": 0, "preflight": "PASS"},
 "known_limitations": ["tokens readable inside the sandbox", "discord reply mode only global; guild quote relies on model", "shared network namespace (abstract sockets)",
   "ipv6 on-link prefix set at netguard start", "delivery plugin loaded from writable workspace", "skill-workshop auto-learns", "audit source written by OpenClaw", "old API keys still valid"],
 "h3_integration": "OpenClaw fully isolated from H3 (no filesystem, no API); H3 repo unchanged in this milestone"}
json.dump(res, open(f"{M}/m13_5_result.json", "x"), ensure_ascii=False, indent=1)
p = "/mnt/c/ai_projects/workstation_ops/docs/CURRENT_STATE.md"; s = open(p).read().rstrip("\n"); assert "M13-5 狀態" not in s
s += """

## M13-5 狀態（2026-12-02）：verified（附已知限制）
- OpenClaw 2026.11.13 重建為不受信任區：Discord 上的第二個 bot，systemd 服務 openclaw-gateway（User=agent、agent.slice、bwrap 沙盒、agent-netguard 把關），只聽 127.0.0.1:18789，連本機只准 8080。
- 沙盒內不跳按鈕：可裝 ClawHub skill（只進 agent_work/staging_skills）、下載並執行陌生程式；看不到家目錄、備份碟、H3、模型。H3 與 OpenClaw 完全隔離。
- 一鍵停止：agent-kill（不會被拉回）；啟動：sudo systemctl start openclaw-gateway。稽核：agent_audit/openclaw_YYYYMMDD.jsonl（root 轉寫）。
- 舊版封存在 /mnt/backup6tb/archive_m13_5_openclaw_20261201_213541.tar.zst（舊版金鑰未撤銷）。
- Hermes：第三方 skill 與陌生程式改請你傳給 OpenClaw；按鈕卡片改摘要；同資料夾的小修改核准一次 30 分鐘內不再問；home channel 為私訊。
- 報告：/mnt/c/ai_projects/workstation_ops/m13/m13_5_report.md。M13-6：planned。

## M13-5 定案
- 不受信任的程式與第三方 skill 只在 OpenClaw 沙盒執行；沙盒內不跳按鈕，邊界靠作業系統層隔離。
"""
open(p, "w").write(s + "\n")
print("ok")
