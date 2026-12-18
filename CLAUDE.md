# workstation\_ops Agent 指引

共用硬規則（語言、Klipper、W2／L3、目錄與備份契約、測試紀律）見單一正本：/mnt/c/ai\_tools/agents/AGENTS.md。

## 任務收尾規則

- 每個任務的最後一步必須執行 `tools/finish.sh <task_tag> <base_commit>`，並在回報中完整貼出它的輸出（含 sha256sum \-c 結果）。