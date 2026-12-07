# H3-0 報告：通知卡片修正＋對白聽不懂的根因診斷（2026-12-02）

## 一句話結論
- **通知卡片**：三個問題都找到原因並修好（Media 顯示 None、Expected Ending 顯示佔位字、按鈕沒有依 Eligible Actions 產生），另加「測試渲染不發公開頻道」，已用 `h3-apply-patch h3_0_notify` 套用，H3 正常。
- **對白聽不懂**：不是整體問題。真實通過的片段（EP1 已核准 4 支、EP5／EP6 各 1 支）用 CPU ASR 轉寫幾乎完全正確（字元錯誤率 CER 0～0.065）；測試用的 EP7 第 1 段（反覆渲染 78 次以上）每次都在台詞前或後多出一段聽不懂的胡言亂語（CER 2.7～3.2）。最可能的原因是「模型把 prompt 裡非台詞的描述文字當成台詞唸出來，或在台詞後亂接話」。證據強度中等，不是定論（見下）。

## 要先講的事故（我造成的）
M13-6e 刪除舊版 ComfyUI 0.33 目錄時，我漏掉一個依賴：H3 的相容性檢查（`h3_compatibility.py`）會讀 `<ComfyUI 根目錄>/comfy_extras/nodes_minimax_h3.py` 並比對 SHA256，而「ComfyUI 根目錄」是從輸出目錄的上一層推算出來的，也就是舊目錄 `/mnt/c/ai_tools/comfyui`。刪除後 H3 的所有渲染都會被擋下（`H3_COMFYUI_INCOMPATIBLE:MISSING_FILE`）。我在 H3-0 要渲染時才發現，已從舊目錄封存檔還原這一個檔案（SHA256 `6c38809a…05e2b7`，與期望值相同），H3 立刻恢復渲染。
- 影響時段：約 21:13（刪除）到 21:54（還原），這段期間沒有其他 H3 渲染被送出，沒有資料損失。
- 真正的缺口：這道檢查檢的是舊目錄裡的舊檔，不是正在跑的 comfyui-next。正確修法是把 H3 的檢查指向 comfyui-next 並更新期望雜湊（需要經過審核的 H3 patch），這次沒有動。
- 教訓已寫入 memory：刪除前要查程式碼推導出來的路徑，刪完要跑一次真實渲染。

## A. 通知卡片
### A1 根因
1. **Media 顯示 None**：卡片程式 `notification_channels.py` 從 `output_metadata` 最上層讀寬、高、fps，但 H3 把這些資料放在 `video_artifact.metadata.metadata` 裡，而且沒有存 `duration_sec`（值是 null）；欄位字串用 `.get("duration_sec", 預設)`，鍵存在但值為 null，所以直接印出 "None sec"。取樣率與音訊編碼則完全沒有被記錄過。
2. **Expected Ending**：資料來自 `clips.expected_ending_state_json` 的 `description`。測試片段與資格測試腳本寫進去的是佔位字（例如 `"x"`），H3 會原樣顯示。現在空白、太短或像 `x`／`TBD` 的值都顯示「—（未設定）」。
3. **按鈕沒依 Eligible Actions 產生**：只有「進行中審核」那個分支有看 Eligible Actions，而且是把不能用的按鈕「變灰」而不是不顯示；`REJECTED`、`FAILED` 分支完全是寫死的（只有「已拒絕」與「確認」，連可以 Reroll／Rewrite 的候選也沒有按鈕）。現在改成只顯示 Eligible Actions 為可執行、而且 H3 bot 實際支援的動作（Reroll、Rewrite、Speaker Fix、Retry）；H3 沒有的動作不會出現。另外 QC 欄位加上自動 QC 結果（原本只看確定性檢查，所以「Automatic QC FAIL」的卡片上卻寫 0 個失敗）。
### A2 測試標記
有三種標記方式，任一成立就不發到公開頻道（直接不發，記錄 log）：環境變數 `H3_TEST_RUN=1`、通知目標的 `test_run=true`、或旗標檔 `backend/var/dev-project/test_run.flag`（含到期時間與可選的 clip 清單）。`m2s3c2_group.py`（M13 的 H3 渲染回歸腳本）已改為渲染前自動建立旗標、結束後保留 10 分鐘（QC 通知比渲染晚到），工具在 `ops/acceptance/h3_test_flag.py`。
### A3 套用
`h3-apply-patch h3_0_notify`：備份在 `/mnt/backup6tb/h3_0_notify_h3patch_20261202_214854`，新測試 10 項通過，H3 重啟正常。疊加關係：本 patch 只動 `notification_channels.py`，與 `m13_4c`（目前顯示「目標檔案已被別的修改動過」，這是 m13_4c_public 之後的既有狀態，與本次無關）、`m13_4c_public`（動 `notification_bots.py`）沒有重疊的檔案；用反向套用在副本上驗證，會精確還原成套用前的檔案（SHA256 與清單的 before 相同）。還原指令：`h3-apply-patch h3_0_notify --undo`。因為 h3-apply-patch 自己會重啟 h3-studio（不需 sudo），所以沒有需要你執行的 sudo。
### A4 驗證
用 dry-run 預覽（不送出）產生三張卡片，輸出在 `evidence/A4_card_preview.json`：
| 候選 | Status | Media | QC | Expected Ending | 按鈕 |
|---|---|---|---|---|---|
| EP7 第 1 段 #78（REJECTED、QC FAIL） | REJECTED | 736x416 · 24.0 fps · 5.17 s · h264/aac · 32000 Hz | critical 0 · warnings 1 · auto QC: FAIL (BLOCKING) | —（未設定） | ✗ Rejected（灰）、Reroll、Rewrite、Acknowledge |
| EP5 第 1 段 #2（真實、待審） | REVIEW_PENDING | 同上 | auto QC: UNAVAILABLE | —（未設定） | Approve & Continue、Reroll、Rewrite、Reject、Acknowledge |
| EP2 第 2 段 #1（真實、待審） | REVIEW_PENDING | 736x416 · 24.0 fps · 4.25 s · h264/aac · 32000 Hz | auto QC: PASS_WITH_WARNING | Both remain quiet, looking out at the harbor. | 同上 |
實際渲染驗證：H3 路徑渲染一次（#79，帶旗標）後查通知表，該候選的所有 Discord 通知都沒有訊息編號（沒有真的送出）；之後我用 H3 自己的 reject 把 #79 標成 REJECTED，沒有觸發新渲染。（套用時 H3 自己的 `test-notification` 發了 1 則營運測試訊息，這是 h3-apply-patch 的內建行為。）

## B. 對白根因
### B1／B2 樣本與 CPU ASR
faster-whisper large-v3 int8，CPU、`cpu_threads=8`、語言固定 English、沒有碰 5080（模型約 3 GB，裝在 `/mnt/c/ai_tools/asr_probe/`，原本不存在，這次新建）。劇本對白來自 H3 資料庫的 `dialogue_turns`，全部是英文。
真實片段 6 支（EP1 已核准 4 支、EP5 與 EP6 待審各 1 支）＋對照組 5 支（EP7 #75～#79；#79 是我為了通知驗證用 H3 正式路徑渲染的）：
| 片段 | CER | WER | 語音長度 | 轉寫字元/秒 | ASR 轉寫 |
|---|---|---|---|---|---|
| EP1c2#4 | 0.0 | 0.0 | 0.94 秒 | 9.57 | It was huge! |
| EP1c6#1 | 0.0 | 0.0 | 2.28 秒 | 13.6 | The creature was bigger than our boat. |
| EP1c10#1 | 0.065 | 0.143 | 2.06 秒 | 17.96 | And then we map the constellations properly. |
| EP1c4#1 | 0.0 | 0.0 | 3.36 秒 | 5.06 | Really? Yeah. Promise? |
| EP5c1#2 | 0.0 | 0.0 | 1.48 秒 | 12.84 | I finally saw it myself! |
| EP6c1#3 | 0.0 | 0.0 | 1.34 秒 | 14.18 | I finally saw it myself! |
| EP7c1#75 | 2.696 | 2.2 | 4.58 秒 | 15.28 | Lutra turns the incest major, and then she launched a cantindo. I fina |
| EP7c1#76 | 3.174 | 2.4 | 4.98 秒 | 16.06 | i finally saw it myself used to reach a defragation it's secretly tick |
| EP7c1#77 | 2.783 | 2.4 | 4.58 秒 | 15.5 | I might think an idiot tuned the teachers, and Doris Douglas, yes. I f |
| EP7c1#78 | 3.217 | 3.2 | 4.92 秒 | 15.65 | i finally saw it myself to go on dd and attribute this they get to sho |
| EP7c1#79(base,H3-path) | 2.87 | 2.2 | 4.62 秒 | 16.02 | Luca turns in time versus of the chemistry to particulars tension. I f |
- 語速：真實片段約 5～18 字元/秒（短句 9.6，長句 18），對照組含胡言亂語約 15～16 字元/秒（整段 4.6～5 秒都在說話，而劇本只有 1.4 秒的台詞）。
- 參考音檔（Luca 的聲音樣本）是約 14.4 秒的活潑長篇獨白，語速 14.3 字元/秒。
- 補充統計（從 H3 自己的 QC 結果）：有「Continued physical lead-in」鋪陳段的候選 74/75 為 QC FAIL，沒有的 13/30；有 delivery 提示的 80/83 FAIL，沒有的 7/22。兩者在 EP7 同時出現（69 筆），無法完全分開。QC FAIL 不全是對白原因，只能當佐證。
### B3 對白實際送進 H3 的樣子
- 路徑：H3 把整段文字組成**一個**字串（`PrimitiveStringMultiline`），接到 ComfyUI 的 `MiniMaxH3ReferenceToVideo` 節點的 `prompt`；節點把它原封不動交給 `clip.tokenize`。`comfy/text_encoders/minimax.py` 明說「H3 的呈現不經過聊天模板：token 是原始 prompt／標籤文字」，音訊參考「從不進入 Qwen」，只當作潛在向量條件。所以**聲音是模型連同影片一起生成的**，台詞文字只是 prompt 的一部分。
- 台詞格式：`(delivery: …) <Subject 1> (S1) <Audio 1> says: <d>[English] I finally saw it myself.</d>.`，語言用 `[English]` 標記，沒有引號，說話者用 `<Subject n> (Sn) <Audio n>` 標籤，並附一句「只有這位角色動嘴，其他人閉嘴」。
- 完整 prompt 約 2200～3800 字元：先是主體與參考定義，再是大段視覺描述（風格、鏡頭、動作），最後才是「Execution timeline」時間軸（含台詞）與環境聲。台詞只佔其中一行。原始字串存在 `evidence/B3_prompts.json`；H3 送出的字串與候選記錄的 prompt 完全一致。
- 本地修改的 `nodes_minimax_h3.py`：現行 ComfyUI v0.47.1 用的是官方檔（M13-6d 比對確認相容），本機覆蓋版已不使用。兩版在 prompt 處理上相同（皆原樣交給 tokenizer），差異在音訊重採樣與輔助功能，與這個問題無關。
- 互相干擾：prompt 裡有兩種「看起來像在說話」的文字——台詞行，以及時間軸中的動作描述（「Luca turns his head slightly toward Alberto and gesturing silently…」）。對照組的轉寫（「Luca turns in time versus of the chemistry…」）與這句動作描述的用詞對得上，證據指向模型把它唸了出來。
### B4 A/B 實驗（共 4 次渲染，上限內）
基準為 #79（H3 正式路徑，CER 2.87）；另外 3 次直接送 ComfyUI（同樣的 workflow、同一個種子，只改 prompt 文字，輸出在 `output/h3_0_ab/`，不經過 H3 候選系統，所以沒有東西能進 canonical，也沒有通知；#79 已標 REJECTED）：
| 變體 | 改了什麼 | CER | 結果 |
|---|---|---|---|
| nolead | 刪掉「Continued physical lead-in」，台詞提前到 0.2 秒開始（保留 delivery 提示） | 3.39 | 台詞正確且最先說，**但後面多出一段亂語** |
| noneg | 只刪最後「NO additional intelligible dialogue occurs」 | 2.70 | 台詞前面多出亂語，沒改善 |
| plain | 拿掉 `<d>` 與語言標記、delivery 提示，改成引號台詞 | 1.57 | 台詞前仍有亂語（較短） |
每個變體只渲染 1 次，變因也有交互，所以只能說「哪些做法沒用」，不能證明哪個一定有用。
### B5 原因排名
1. **（證據最強）模型把非台詞的文字唸出來／在台詞前後亂接話**，台詞前的鋪陳描述（lead-in）是最可能的來源：對照組 5/5 的轉寫都出現描述用語；拿掉後亂語改到台詞後面，代表模型傾向填滿空白時間。信心：中。
2. **delivery 提示（「quickly and urgently, then stopping at once」）配上短句＋5.17 秒的片長**：留下很長的空白，容易被填滿。與第 1 項在 EP7 混在一起。信心：中低。
3. **參考音檔是長篇活潑獨白**，模型可能延續那種說話風格。沒有實驗隔離。信心：低。
4. 結尾的「NO additional intelligible dialogue occurs」：刪掉沒有改善，不是主因。
5. 台詞格式（`<d>[English]…</d>`、說話者標籤）與語言：排除，EP1 已核准的片段用同一種格式，都轉寫正確。
### 建議修法
- **H3-0 範圍內能小修的（已做）**：通知卡片現在會顯示真實 Media、QC 自動結果、依資格顯示按鈕；測試渲染不再洗版。
- **建議但需要你決定（超出 H3-0 範圍，所以只提案，沒有套用）**：
  a. 規劃器對單句短台詞，不要產生「Continued physical lead-in」描述段，讓台詞緊接 0.2 秒靜音頭（EP1 通過的片段都是這種結構）。
  b. 單句短台詞不要附 delivery 提示，或改成與台詞長度相符的「at a natural pace」。
  c. 追加驗證：這次沒做的組合「無 lead-in＋無 delivery 提示」（EP5 風格）渲染 2 次，確認亂語是否消失，再決定要不要寫 patch。
- **留給 M14 QC／深度升級**：用 ASR 當 QC 的硬性關卡（轉寫與劇本比對，插入字數過多就自動拒絕並提示原因）；H3 現有 whisper_timeline 已有轉寫，可直接比對；參考音檔改成短、中性、剛好一句的樣本，並排查音訊參考對亂語的影響。

## H3 對接點
- 通知：`notification_channels.py` 現在讀影片的真實規格，並以 Eligible Actions 決定按鈕；測試渲染用旗標檔／環境變數／目標欄位標記後不發公開頻道。M13 的 H3 渲染回歸腳本已自動帶旗標。
- 相容性檢查：H3 目前仍檢查舊目錄 `/mnt/c/ai_tools/comfyui/comfy_extras/nodes_minimax_h3.py`（已還原）。之後清理舊目錄之前，必須先改 H3 指向 comfyui-next 並更新期望雜湊。
- 對白：台詞品質要靠 prompt 結構與 ASR 關卡控管，不能只靠 Prompt 裡的禁止句。

## 已知限制
- B4 的每個變體只有 1 次渲染，原因排名是依證據的推論，不是定論。
- 對照組都來自同一個測試片段（EP7 第 1 段，同一句台詞），代表性有限；真實片段只有 6 支。
- QC FAIL 統計包含非對白原因。

## 附錄：完整 diff
### h3_0_notify（`notification_channels.py` ＋ 新測試檔）
```diff
--- a/backend/src/h3_studio/notification_channels.py
+++ b/backend/src/h3_studio/notification_channels.py
@@ -4,6 +4,8 @@
 import hashlib
 import hmac
 import json
+import logging
+import os
 import subprocess
 import tempfile
 import time
@@ -16,6 +18,15 @@
 from h3_studio.db.models import NotificationEvent
 
 
+logger = logging.getLogger(__name__)
+
+# H3-0: renders started by regression / experiment scripts must not post to the public channel.
+# A render is a test run when H3_TEST_RUN=1 is set for this process, when the event target carries test_run=true,
+# or while the flag file below exists and has not expired (the scripts write it before rendering and remove it after).
+TEST_RUN_FLAG = Path(os.environ.get("H3_TEST_RUN_FLAG", "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/test_run.flag"))
+_ENDING_PLACEHOLDERS = {"", "x", "xx", "tbd", "todo", "none", "null", "n/a", "na", "placeholder", "—", "-"}
+
+
 class DiscordDeliveryError(RuntimeError):
     """Actionable Discord REST failure retained by the notification outbox."""
 
@@ -100,6 +111,118 @@
     ]
 
 
+def is_test_run(event: NotificationEvent) -> bool:
+    """True when this notification belongs to a test render (see TEST_RUN_FLAG)."""
+    if os.environ.get("H3_TEST_RUN", "").strip().lower() in {"1", "true", "yes"}:
+        return True
+    target = event.target_json or {}
+    if target.get("test_run") is True:
+        return True
+    try:
+        flag = json.loads(TEST_RUN_FLAG.read_text())
+    except (OSError, ValueError):
+        return False
+    if not isinstance(flag, dict) or float(flag.get("until_epoch", 0) or 0) < time.time():
+        return False
+    clip_ids = {str(item).replace("-", "") for item in (flag.get("clip_ids") or [])}
+    if not clip_ids:
+        return True
+    clip_id = str(getattr(event, "clip_id", "") or target.get("clip_id") or "").replace("-", "")
+    return clip_id in clip_ids
+
+
+def _ending_text(state: object) -> str:
+    """Expected/actual ending text; empty or placeholder values show as 'not set' instead of 'x' or None."""
+    if not isinstance(state, dict):
+        return "—（未設定）"
+    text = str(state.get("description") or state.get("summary") or "").strip()
+    if text.lower() in _ENDING_PLACEHOLDERS or len(text) < 3:
+        return "—（未設定）"
+    return text
+
+
+def _probe_media(data: bytes) -> dict[str, Any]:
+    """Read the real width/height/fps/duration/codecs with ffprobe (the review card has none of them)."""
+    with tempfile.TemporaryDirectory(prefix="h3-discord-probe-") as directory:
+        path = Path(directory) / "clip.mp4"
+        path.write_bytes(data)
+        try:
+            done = subprocess.run(
+                ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
+                capture_output=True, text=True, timeout=30, check=False,
+            )
+            info = json.loads(done.stdout or "{}")
+        except (OSError, subprocess.SubprocessError, ValueError):
+            return {}
+    streams = info.get("streams", []) if isinstance(info, dict) else []
+    video = next((s for s in streams if s.get("codec_type") == "video"), {})
+    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
+    fps = None
+    try:
+        num, _, den = str(video.get("avg_frame_rate", "")).partition("/")
+        fps = round(float(num) / float(den or 1), 2) if float(den or 1) else None
+    except (ValueError, ZeroDivisionError):
+        fps = None
+    duration = (info.get("format", {}) or {}).get("duration") or video.get("duration")
+    result = {
+        "width": video.get("width"), "height": video.get("height"), "fps": fps,
+        "duration_sec": round(float(duration), 2) if duration else None,
+        "video_codec": video.get("codec_name"), "audio_codec": audio.get("codec_name"),
+        "sample_rate": int(audio["sample_rate"]) if str(audio.get("sample_rate", "")).isdigit() else None,
+        "audio_channels": audio.get("channels"),
+    }
+    return {key: value for key, value in result.items() if value not in (None, "")}
+
+
+def _media_summary(media_info: dict[str, Any], probed: dict[str, Any]) -> str:
+    """Media field: ffprobe values first, then what the render recorded; missing parts are left out (never 'None' or '?')."""
+    output = media_info.get("output_metadata", {}) if isinstance(media_info, dict) else {}
+    artifact = (output.get("video_artifact") or {}) if isinstance(output, dict) else {}
+    recorded = ((artifact.get("metadata") or {}).get("metadata") or {}) if isinstance(artifact, dict) else {}
+
+    def pick(key: str) -> Any:
+        for source in (probed, recorded, output if isinstance(output, dict) else {}):
+            if source.get(key) not in (None, ""):
+                return source[key]
+        return None
+
+    parts = []
+    if pick("width") and pick("height"):
+        parts.append(f"{pick('width')}x{pick('height')}")
+    if pick("fps"):
+        parts.append(f"{pick('fps')} fps")
+    duration = pick("duration_sec") or pick("duration") or media_info.get("duration_sec")
+    if duration:
+        parts.append(f"{round(float(duration), 2)} s")
+    codecs = "/".join(str(c) for c in (pick("video_codec"), pick("audio_codec")) if c)
+    if codecs:
+        parts.append(codecs)
+    if pick("sample_rate"):
+        parts.append(f"{pick('sample_rate')} Hz")
+    return " · ".join(parts) or "—（讀不到影片資訊）"
+
+
+# Actions the Discord bot can execute (notification_bots._action); anything else is never offered as a button.
+_ACTION_BUTTONS = (
+    ("reroll", "Reroll", 2),
+    ("rewrite", "Rewrite", 2),
+    ("speaker_fix", "Speaker Fix", 2),
+    ("infrastructure_retry", "Retry Render", 1),
+)
+
+
+def _eligible_action_buttons(event: NotificationEvent, secret: str, eligibility: dict[str, Any]) -> list[dict[str, Any]]:
+    """One enabled button per action the Eligible Actions list allows; ineligible actions are not shown at all."""
+    buttons = []
+    for key, label, style in _ACTION_BUTTONS:
+        if not (isinstance(eligibility.get(key), dict) and eligibility[key].get("eligible")):
+            continue
+        action = "retry" if key == "infrastructure_retry" else key
+        token = compact_action_token(secret, notification_id=str(event.id), action=action)
+        buttons.append({"type": 2, "style": style, "label": label, "custom_id": f"h3:{action}:{token}"})
+    return buttons
+
+
 def _discord_components(
     event: NotificationEvent,
     secret: str,
@@ -174,55 +297,17 @@
         ]
 
     if candidate_status == "REJECTED":
-        return [
-            {
-                "type": 1,
-                "components": [
-                    {
-                        "type": 2,
-                        "style": 4,
-                        "label": "✗ Rejected",
-                        "custom_id": "h3:noop_rejected",
-                        "disabled": True,
-                    },
-                    {
-                        "type": 2,
-                        "style": 2,
-                        "label": "Acknowledge",
-                        "custom_id": f"h3:ack:{ack_token}",
-                    },
-                ],
-            }
-        ]
+        rejected = {"type": 2, "style": 4, "label": "✗ Rejected", "custom_id": "h3:noop_rejected", "disabled": True}
+        ack = {"type": 2, "style": 2, "label": "Acknowledge", "custom_id": f"h3:ack:{ack_token}"}
+        extra = _eligible_action_buttons(event, secret, card.get("eligibility", {}) if card else {})
+        row = [rejected, *extra, ack]
+        return [{"type": 1, "components": row[:5]}] + ([{"type": 1, "components": row[5:]}] if len(row) > 5 else [])
 
     if candidate_status == "FAILED":
         eligibility = card.get("eligibility", {}) if card else {}
-        can_retry = (
-            eligibility.get("infrastructure_retry", {}).get("eligible", False)
-            if "infrastructure_retry" in eligibility
-            else False
-        )
-        retry_token = compact_action_token(secret, notification_id=str(event.id), action="retry")
-        return [
-            {
-                "type": 1,
-                "components": [
-                    {
-                        "type": 2,
-                        "style": 1,
-                        "label": "Retry Render",
-                        "custom_id": f"h3:retry:{retry_token}",
-                        "disabled": not can_retry,
-                    },
-                    {
-                        "type": 2,
-                        "style": 2,
-                        "label": "Acknowledge",
-                        "custom_id": f"h3:ack:{ack_token}",
-                    },
-                ],
-            }
-        ]
+        row = [*_eligible_action_buttons(event, secret, eligibility),
+               {"type": 2, "style": 2, "label": "Acknowledge", "custom_id": f"h3:ack:{ack_token}"}]
+        return [{"type": 1, "components": row[:5]}]
 
     # Active review state
     eligibility = card.get("eligibility", {}) if card else {}
@@ -248,39 +333,22 @@
     reject_token = compact_action_token(secret, notification_id=str(event.id), action="reject")
 
     clip_index = int(clip_data.get("clip_index") or 1)
-    row1 = [
-        {
-            "type": 2,
-            "style": 3,
-            "label": "Approve & Continue",
-            "custom_id": f"h3:approve:{approve_token}",
-            "disabled": not can_approve,
-        },
-        {
-            "type": 2,
-            "style": 2,
-            "label": "Reroll",
-            "custom_id": f"h3:reroll:{reroll_token}",
-            "disabled": not can_reroll,
-        },
-        {
-            "type": 2,
-            "style": 2,
-            "label": "Rewrite",
-            "custom_id": f"h3:rewrite:{rewrite_token}",
-            "disabled": not can_rewrite,
-        },
-    ]
-    if clip_index > 1:
-        row1.append(
-            {
-                "type": 2,
-                "style": 2,
-                "label": "Speaker Fix",
-                "custom_id": f"h3:speaker_fix:{speaker_token}",
-                "disabled": not can_speaker_fix,
-            }
-        )
+    # H3-0: with an Eligible Actions answer, show only the buttons that are eligible (and that the bot can execute);
+    # without one (the eligibility call failed) keep the old behaviour.
+    has_eligibility = bool(eligibility)
+    row1 = []
+    if can_approve or not has_eligibility:
+        row1.append({"type": 2, "style": 3, "label": "Approve & Continue",
+                     "custom_id": f"h3:approve:{approve_token}", "disabled": not can_approve})
+    if can_reroll or not has_eligibility:
+        row1.append({"type": 2, "style": 2, "label": "Reroll",
+                     "custom_id": f"h3:reroll:{reroll_token}", "disabled": not can_reroll})
+    if can_rewrite or not has_eligibility:
+        row1.append({"type": 2, "style": 2, "label": "Rewrite",
+                     "custom_id": f"h3:rewrite:{rewrite_token}", "disabled": not can_rewrite})
+    if clip_index > 1 and (can_speaker_fix or not has_eligibility):
+        row1.append({"type": 2, "style": 2, "label": "Speaker Fix",
+                     "custom_id": f"h3:speaker_fix:{speaker_token}", "disabled": not can_speaker_fix})
     row1.append(
         {
             "type": 2,
@@ -347,12 +415,23 @@
                 card["approval_draft"] = draft_response.json()
         except Exception:
             pass
+        try:
+            detail_response = await client.get(f"{origin}/api/v1/review/candidates/{candidate_id}/detail")
+            if detail_response.is_success:
+                advanced = detail_response.json().get("advanced_qc")
+                if isinstance(advanced, dict):
+                    card["advanced_qc_summary"] = {
+                        "status": advanced.get("status"), "quality_status": advanced.get("quality_status")}
+        except Exception:
+            pass
         media_url = card.get("media", {}).get("rendered_video_url")
         if not media_url:
             return card, None, None
         media_response = await client.get(f"{origin}{media_url}")
         media_response.raise_for_status()
         media = media_response.content
+        if isinstance(card.get("media"), dict):
+            card["media"]["probed"] = _probe_media(media)
     filename = f"clip_{card.get('clip', {}).get('clip_index', 'unknown')}_candidate.mp4"
     if len(media) <= settings.discord_max_upload_bytes:
         return card, media, filename
@@ -417,18 +496,10 @@
             response.raise_for_status()
 
 
-async def send_discord(
-    event: NotificationEvent,
-    settings: AppSettings,
-    *,
-    existing_message_id: str | None = None,
-) -> dict[str, Any] | None:
-    if (
-        not settings.discord_enabled
-        or not settings.discord_bot_token
-        or not settings.discord_channel_id
-    ):
-        return None
+async def build_discord_message(
+    event: NotificationEvent, settings: AppSettings
+) -> tuple[dict[str, Any], bytes | None, str | None]:
+    """Build the Discord payload (embed + buttons) without sending it; used by send_discord and by dry-run previews."""
     card, media, filename = await _load_discord_media(event, settings)
     embed = {
         "title": event.title,
@@ -531,12 +602,7 @@
             {"name": "References", "value": reference_text[:1024], "inline": False},
             {
                 "name": "Media",
-                "value": (
-                    f"{output.get('width', '?')}x{output.get('height', '?')} · "
-                    f"{output.get('fps', '?')} fps · {output.get('audio_codec', '?')} · "
-                    f"{output.get('sample_rate', '?')} Hz · "
-                    f"{media_info.get('duration_sec', output.get('duration_sec', '?'))} sec"
-                ),
+                "value": _media_summary(media_info, media_info.get("probed", {}) if isinstance(media_info, dict) else {}),
                 "inline": False,
             },
             {
@@ -545,14 +611,19 @@
                     "critical failures: "
                     f"{len(qc_failures) if isinstance(qc_failures, list) else 0} · "
                     f"{'warnings: ' + str(len(qc_warnings)) if isinstance(qc_warnings, list) else '0'}"
+                    + (
+                        f" · auto QC: {card['advanced_qc_summary'].get('status')}"
+                        f" ({card['advanced_qc_summary'].get('quality_status')})"
+                        if isinstance(card.get("advanced_qc_summary"), dict)
+                        and card["advanced_qc_summary"].get("status")
+                        else ""
+                    )
                 ),
                 "inline": False,
             },
         ]
         expected_ending = clip.get("expected_ending_state") or {}
-        expected_ending_desc = (
-            expected_ending.get("description") or expected_ending.get("summary") or "—"
-        )
+        expected_ending_desc = _ending_text(expected_ending)
         actual_ending = clip.get("actual_ending_state") or {}
         actual_ending_desc = actual_ending.get("description") or actual_ending.get("summary")
         actual_ending_status = "CONFIRMED" if actual_ending_desc else "DRAFT (unconfirmed)"
@@ -612,6 +683,25 @@
     }
     if media is None:
         payload["content"] = "Video preview unavailable; open Tauri for local media."
+    return payload, media, filename
+
+
+async def send_discord(
+    event: NotificationEvent,
+    settings: AppSettings,
+    *,
+    existing_message_id: str | None = None,
+) -> dict[str, Any] | None:
+    if (
+        not settings.discord_enabled
+        or not settings.discord_bot_token
+        or not settings.discord_channel_id
+    ):
+        return None
+    if is_test_run(event):
+        logger.info("test run: Discord notification %s not sent to the public channel", event.event_key)
+        return None
+    payload, media, filename = await build_discord_message(event, settings)
     async with httpx.AsyncClient(timeout=15) as client:
         url = f"https://discord.com/api/v10/channels/{settings.discord_channel_id}/messages"
         headers = {"Authorization": f"Bot {settings.discord_bot_token}"}
--- /dev/null
+++ b/backend/tests/test_h3_0_notify.py
@@ -0,0 +1,134 @@
+"""H3-0: Discord notification card fixes (Media from ffprobe, Expected Ending placeholders, Eligible Actions buttons) and the test-run gate."""
+from __future__ import annotations
+
+import asyncio
+import json
+import shutil
+import subprocess
+import time
+import uuid
+from pathlib import Path
+
+import pytest
+
+import h3_studio.notification_channels as nc
+from h3_studio.core.config import AppSettings
+from h3_studio.db.models import NotificationEvent
+
+SECRET = "test-secret"
+
+
+def _event(**target) -> NotificationEvent:
+    return NotificationEvent(id=uuid.uuid4(), event_key="k", event_type="QC_COMPLETE", severity="INFO", title="t", body="b",
+                             target_json={"candidate_id": str(uuid.uuid4()), **target})
+
+
+def _labels(rows) -> list[str]:
+    return [b["label"] for row in rows for b in row["components"]]
+
+
+def test_media_summary_prefers_ffprobe_and_never_prints_none() -> None:
+    media = {"duration_sec": None, "output_metadata": {"video_artifact": {"metadata": {"metadata": {"width": 640, "height": 360, "fps": 24.0, "duration": 5.0}}}}}
+    probed = {"width": 736, "height": 416, "fps": 24.0, "duration_sec": 5.17, "video_codec": "h264", "audio_codec": "aac", "sample_rate": 48000}
+    text = nc._media_summary(media, probed)
+    assert text == "736x416 · 24.0 fps · 5.17 s · h264/aac · 48000 Hz"
+    fallback = nc._media_summary(media, {})
+    assert fallback == "640x360 · 24.0 fps · 5.0 s"
+    for value in (text, fallback, nc._media_summary({}, {})):
+        assert "None" not in value and "?" not in value
+    assert nc._media_summary({}, {}).startswith("—")
+
+
+@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg not installed")
+def test_probe_media_reads_real_stream_values(tmp_path: Path) -> None:
+    clip = tmp_path / "t.mp4"
+    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x176:rate=24:duration=2", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
+                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(clip)], check=True)
+    info = nc._probe_media(clip.read_bytes())
+    assert (info["width"], info["height"]) == (320, 176)
+    assert info["fps"] == 24.0 and info["sample_rate"] == 48000 and info["audio_codec"] == "aac" and info["video_codec"] == "h264"
+    assert 1.5 < info["duration_sec"] < 2.5
+    assert nc._probe_media(b"not a video") == {}
+
+
+def test_expected_ending_placeholders_show_not_set() -> None:
+    for state in ({}, None, {"description": "x"}, {"description": " "}, {"description": "TBD"}, {"description": None}):
+        assert nc._ending_text(state) == "—（未設定）"
+    assert nc._ending_text({"description": "Luca stands still."}) == "Luca stands still."
+    assert nc._ending_text({"summary": "Both walk away."}) == "Both walk away."
+
+
+def test_rejected_card_offers_eligible_actions_only() -> None:
+    card = {"candidate": {"status": "REJECTED"}, "clip": {"clip_index": 1}, "canonical": False,
+            "eligibility": {"approve": {"eligible": False}, "reroll": {"eligible": True}, "rewrite": {"eligible": True},
+                            "speaker_fix": {"eligible": False}, "infrastructure_retry": {"eligible": False}}}
+    rows = nc._discord_components(_event(), SECRET, card=card)
+    labels = _labels(rows)
+    assert labels == ["✗ Rejected", "Reroll", "Rewrite", "Acknowledge"]
+    assert rows[0]["components"][0]["disabled"] is True
+    assert all(b["custom_id"].startswith("h3:") for b in rows[0]["components"])
+    ids = {b["custom_id"].split(":")[1] for b in rows[0]["components"]}
+    assert {"reroll", "rewrite"} <= ids
+
+
+def test_rejected_without_eligibility_keeps_two_buttons() -> None:
+    rows = nc._discord_components(_event(), SECRET, card={"candidate": {"status": "REJECTED"}, "clip": {"clip_index": 1}, "canonical": False})
+    assert _labels(rows) == ["✗ Rejected", "Acknowledge"]
+
+
+def test_failed_card_shows_retry_only_when_eligible() -> None:
+    eligible = {"candidate": {"status": "FAILED"}, "clip": {"clip_index": 1}, "eligibility": {"infrastructure_retry": {"eligible": True}}}
+    assert _labels(nc._discord_components(_event(), SECRET, card=eligible)) == ["Retry Render", "Acknowledge"]
+    blocked = {"candidate": {"status": "FAILED"}, "clip": {"clip_index": 1}, "eligibility": {"infrastructure_retry": {"eligible": False}}}
+    assert _labels(nc._discord_components(_event(), SECRET, card=blocked)) == ["Acknowledge"]
+
+
+def test_active_review_hides_ineligible_buttons() -> None:
+    card = {"candidate": {"status": "REVIEW_PENDING"}, "clip": {"clip_index": 2}, "canonical": False,
+            "eligibility": {"approve": {"eligible": False}, "reroll": {"eligible": True}, "rewrite": {"eligible": True}, "speaker_fix": {"eligible": False}}}
+    labels = _labels(nc._discord_components(_event(), SECRET, card=card))
+    assert "Approve & Continue" not in labels and "Speaker Fix" not in labels
+    assert "Reroll" in labels and "Rewrite" in labels and "Reject" in labels
+    # no eligibility answer: old behaviour (buttons present, disabled where the old defaults said so)
+    old = _labels(nc._discord_components(_event(), SECRET, card={"candidate": {"status": "REVIEW_PENDING"}, "clip": {"clip_index": 2}, "canonical": False}))
+    assert "Approve & Continue" in old and "Reroll" in old
+
+
+def test_test_run_flag_env_target_and_expiry(tmp_path: Path, monkeypatch) -> None:
+    flag = tmp_path / "test_run.flag"
+    monkeypatch.setattr(nc, "TEST_RUN_FLAG", flag)
+    monkeypatch.delenv("H3_TEST_RUN", raising=False)
+    event = _event()
+    assert nc.is_test_run(event) is False
+    flag.write_text(json.dumps({"until_epoch": time.time() + 600}))
+    assert nc.is_test_run(event) is True
+    flag.write_text(json.dumps({"until_epoch": time.time() - 1}))
+    assert nc.is_test_run(event) is False
+    flag.write_text("garbage")
+    assert nc.is_test_run(event) is False
+    assert nc.is_test_run(_event(test_run=True)) is True
+    monkeypatch.setenv("H3_TEST_RUN", "1")
+    assert nc.is_test_run(event) is True
+
+
+def test_test_run_flag_clip_filter(tmp_path: Path, monkeypatch) -> None:
+    flag = tmp_path / "f.flag"
+    monkeypatch.setattr(nc, "TEST_RUN_FLAG", flag)
+    monkeypatch.delenv("H3_TEST_RUN", raising=False)
+    clip = uuid.uuid4()
+    flag.write_text(json.dumps({"until_epoch": time.time() + 600, "clip_ids": [str(clip)]}))
+    mine, other = _event(), _event()
+    mine.clip_id, other.clip_id = clip, uuid.uuid4()
+    assert nc.is_test_run(mine) is True and nc.is_test_run(other) is False
+
+
+def test_send_discord_skips_test_run_without_touching_discord(tmp_path: Path, monkeypatch) -> None:
+    monkeypatch.setattr(nc, "TEST_RUN_FLAG", tmp_path / "none")
+    settings = AppSettings(database_url=f"sqlite:///{(tmp_path / 'x.db').as_posix()}", environment="test", project_root=tmp_path,
+                           discord_enabled=True, discord_bot_token="t", discord_channel_id="1", notification_action_secret="s" * 32)
+
+    async def boom(*a, **k):
+        raise AssertionError("a test run must not build or send a Discord message")
+
+    monkeypatch.setattr(nc, "build_discord_message", boom)
+    assert asyncio.run(nc.send_discord(_event(test_run=True), settings)) is None
```
### m2s3c2_group.py（M13 H3 渲染回歸腳本，帶上測試旗標）
```diff
--- /mnt/c/ai_tools/ops/acceptance/m2s3c2_group.py.bak_h3_0	2026-11-22 10:22:46.165378813 +0800
+++ /mnt/c/ai_tools/ops/acceptance/m2s3c2_group.py	2026-12-02 21:48:49.714506585 +0800
@@ -15,6 +15,8 @@
 Per clip seconds = ComfyUI execution_start .. execution_success (/history).  Writes <D>/<group>.json.
 """
 import json, os, shutil, urllib.error, subprocess, sys, threading, time, urllib.request
+sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
+import h3_test_flag  # H3-0: renders driven by this script are test runs (no public Discord posts)
 
 D = os.environ.get("ACCEPT_OUT", "/mnt/c/ai_tools/ops/acceptance/runs/h3")  # promoted into ai_tools (M40B)
 os.makedirs(D, exist_ok=True)
@@ -147,6 +149,7 @@
     agents = [] if agents == "none" else agents.split(",")
     cg = cgroups(profile)
     rec = {"group": group, "profile": profile, "n_clips": n, "agents": agents, "parent_candidate": PARENT}
+    h3_test_flag.arm(45, clip_ids=[CLIP] if "CLIP" in globals() else None, note=f"m2s3c2_group {group}")
     m0 = meminfo()
     rec.update(t_start=time.time(), swap_used0_kib=m0["SwapTotal"] - m0["SwapFree"], memavail0_kib=m0["MemAvailable"],
                cg0={k: events(v) for k, v in cg.items()}, journal_since=time.strftime("%Y-%m-%d %H:%M:%S"))
@@ -240,6 +243,7 @@
     oom = subprocess.run(["journalctl", "-k", "--since", rec["journal_since"], "--no-pager"], capture_output=True, text=True).stdout
     rec["oom_kernel_lines"] = sum(1 for l in oom.splitlines() if any(s in l.lower() for s in ("out of memory", "oom-kill", "oom_reaper")))
     label("idle")
+    h3_test_flag.disarm(10)   # keep the flag for 10 more minutes: QC-complete events arrive after the last render
     json.dump(rec, open(f"{D}/{group}.json", "w"), indent=1, default=str)
     log(f"=== group {group} done; oom lines={rec['oom_kernel_lines']}")
 
```
