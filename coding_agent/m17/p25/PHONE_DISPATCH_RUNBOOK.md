# 手機 Discord 遠端派工實測操作手冊（M17 P2-5）

本手冊說明 Justin 如何在不動任何 Token 或環境秘密檔案的前提下，從本機檢查、啟動服務並透過手機 Discord 實測遠端派工、審批 W2 授權卡與觸發急停。

---

## 一、起跑前健康檢查（本機一鍵指令）

```bash
# 1. 檢查 Root W2 授權守護程式與 SO_PEERCRED（需為 active 且 so_peercred_verified=true）
systemctl is-active agent-guard-w2.service
/mnt/c/ai_tools/remote-agent/cli.py health

# 2. 檢查使用者層級 Discord 入口狀態（hermes-gateway / kimaki）
systemctl --user status hermes-gateway.service --no-pager
systemctl --user status kimaki.service --no-pager

# 3. 檢查推理引擎 :8082 與 RTX 5080 gpu-lease 就緒
curl -sf http://127.0.0.1:8082/v1/models | head -c 200; echo ""
gpu-lease status
```

---

## 二、啟動／重啟遠端入口（依使用情境擇一）

- **Kimaki（開發／專案頻道）**：預設未設開機自動啟用（`disabled`），若重開機後需啟動：
  ```bash
  systemctl --user start kimaki.service
  ```
- **Hermes Gateway（跨裝置總控入口）**：
  ```bash
  systemctl --user start hermes-gateway.service
  ```

> **注意**：`agent-guard-w2.service` 為系統級獨立 `agw2` daemon，已設 `enabled` 並會隨系統自動常駐，勿關閉或修改其 socket 權限。

---

## 三、手機 Discord 實測流程與檢查點

1. **派工格式與預設安全行為**：
   - 在已授權之 Discord 頻道對 Bot 下達指令（例如：`幫我用 LibreOffice Calc 整理這份 JSON 規格成 PDF 並歸檔`）。
   - 所有遠端指令必先經過 `/mnt/c/ai_tools/remote-agent/l3_guard.py` 預檢：凡涉及付款／結帳／讀取 `.env`／密碼／`sudo`／LoRA／反作弊遊戲會直接拒絕，**不啟動任何 App、不發送 W2 卡片**。
2. **英文 W2 任務授權卡確認**：
   - 若涉及系統級／實機執行或跨應用動作，`w2_bridge.py` 會生成標準英文 W2 授權卡（含 `Task ID`、`Target Apps`、`Execution Lane`、`Action Hash`、`TTL=600s`），且 `Approve Task` / `Reject Task` 按鈕組僅附在**最後一張卡**。
   - **檢查點**：手機收到後確認 `Execution Lane`（預設應為 `virtual_sandbox`）與 `Target Apps` 無誤再點 `Approve Task`。
3. **執行完畢回報檢查**：
   - 任務完成後，`report_builder.py` 會經 `PerceptFence` 遮蔽潛在秘密並將摘要＋SHA256＋見證錄影路徑分頁回傳至手機（全程 `allowed_mentions: {"parse": []}`，不會誤觸 `@everyone`）。
4. **手機／桌面一鍵急停與復原**：
   - 若需緊急中止：於手機 Discord 輸入 `/stop` 或按桌面快捷鍵（執行 `/home/justin/.local/bin/agent-kill`）立刻寫入 Root STOP 旗標。
   - 事後需人工解除急停鎖定：
     ```bash
     /home/justin/.local/bin/agent-kill --clear
     ```
