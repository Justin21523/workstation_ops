# H3-1 報告：對白 QC 工具＋相容性檢查修正（prompt 修正未採用）（2026-12-02）

## 一句話結論
- **做好了**：`h3-dialogue-qc`（用語音辨識驗證台詞有沒有講對）、`/h3qc`、相容性檢查改指向實際運行的 comfyui-next（`h3_1_compat`）、本機分支 `ws/patches`。
- **沒過關**：prompt 編譯器修正（`h3_1_prompt`）。EP7 驗證 2 輪都只有 1/4 通過（要求 3/4），而且新編譯器的 prompt 在這個 H3 版本上根本不能直接走正式 reroll。依停損原則，**已撤回（`--undo`），沒有套用在線上**，記成已知限制。
- **重要更正 H3-0 的結論**：H3-0 推測「台詞前的鋪陳描述（lead-in）和 delivery 提示」是亂語主因。H3-1 的實驗不支持：同一個 seed，換掉 lead-in 與提示後亂語仍然出現，只是位置從台詞前移到台詞後。**亂語主要取決於 seed（隨機種子）**，不是 prompt 文字。

## 1. h3-dialogue-qc（已完成）
- 指令：`h3-dialogue-qc <candidate_id|latest>`、`--clip <clip_id> --latest N`、`--episode N [--latest N]`；另外加了 `--file <影片> --script "台詞"` 供 H3 以外的實驗使用。
- 做法與 H3-0 相同：ffmpeg 取音訊 → faster-whisper large-v3 int8，只用 CPU（`cpu_threads=8`、nice 10）→ 和資料庫的 `dialogue_turns` 比對。判定：PASS＝CER ≤ 0.15 且多出字數 ≤ 8；WARN＝CER ≤ 0.40；其餘 FAIL。結果 JSON 寫到 `/mnt/c/ai_projects/agent_work/h3_qc/`。同一時間只跑一個（鎖檔），單支約 5～30 秒。
- 註冊：`~/.local/bin/h3-dialogue-qc` 軟連結；trusted skill `h3-studio` 新增使用說明；Hermes 快捷指令 `/h3qc <candidate_id 或 latest>`（不經 LLM，只回一行）；已重啟 `hermes-gateway`（user service，不需 sudo）。
- discord-guard（`policy.py`）：加入唯讀自動放行，參數嚴格白名單；實測 `latest`、前 8 碼、`--clip --latest`、`--episode --latest`、`--json` 全部 auto，帶 `;`、`$()`、未知參數的一律 deny。所以 `/h3qc` 與自然語言查詢都不會跳 W2 按鈕。（`policy.py`、`slash.py` 的備份在同資料夾 `*.bak_h3_1`。）
- 單元測試：H3-0 的 11 支樣本跑一遍（`test_h3_dialogue_qc.py`），判定和 H3-0 完全一致：真實片段 6 支 PASS，EP7 對照組 5 支 FAIL（CER 2.7～3.2，多出 51～61 字）。

## 2. prompt 編譯器修正 h3_1_prompt（未採用）
### 做了什麼
- P1：移除「Continued physical lead-in before speaking」，第一句台詞固定從 0.20 秒靜音頭後開始，時段長度用 adaptive 模型的 `safe_duration_sec`。
- P2：FAST_URGENT 提示改成 `(delivery: brisk, urgent pace)`。P3：其他文字不動。
- 單元測試 85 項全過（含 EP7/EP5/EP1 真實 ClipSpec：EP7 不出現 lead-in、台詞從 0.20 秒開始；EP5、EP1 除時間軸外與修改前完全相同）；全測試套件失敗集合與修改前完全一樣（既有的 3 個失敗、61 個錯誤，和這次無關）。
### 為什麼不能走正式 reroll 驗證
- H3 的 `/reroll` 不會重新編譯 prompt，而是沿用那個 clip 已凍結的 prompt、只換 seed。送出前 production contract 會用目前的編譯器重編一次並比對雜湊。
- 所以套用 P1/P2 後，EP7 的 reroll 直接回 `HTTP 409：H3_PROMPT_CONTRACT_AUDIT_FAILED: SHADOW_ORIGIN`（沒有建立候選，沒有渲染）。**這代表：任何改動編譯器輸出的 patch，都會讓所有「已經規劃好的舊 clip」無法 reroll，直到重新規劃。** 新 prompt 只會在 H3 重新規劃的新 clip 上生效。
- 我拿未修改的版本確認這個因果：撤回 patch 後同一個 reroll 立刻成功（候選 #80）。
- 正式路徑要編譯新 prompt，只能經 Planner 規劃新 clip（`plan-next`／`auto-produce-next`）；EP7 是手動模式，且那會呼叫 LLM、建立新 clip，我沒有擅自做。
### 改用直接送 ComfyUI 的驗證（不經 H3 資料庫，所以不可能進 canonical）
同一個 workflow、只換 prompt 的 Execution timeline 區塊，用 4 個 seed（其中 3 個是之前亂語的、1 個是之前通過的）：
| seed | 舊 prompt（同 seed） | 第 1 輪：P1＋P2 | 第 2 輪：P1＋NATURAL 提示 |
|---|---|---|---|
| …974125（#79） | FAIL，多 55 字 | FAIL，多 46 字 | FAIL，多 57 字 |
| …516325（#78） | FAIL，多 58 字 | FAIL，多 58 字 | FAIL，多 54 字 |
| …430（#77） | FAIL，多 52 字 | FAIL，多 54 字 | FAIL，多 67 字 |
| …649（#80） | PASS，0 字 | PASS，0 字 | PASS，0 字 |
- 通過標準 3/4 沒達到（兩輪都 1/4）；平均多出字數 41.25 → 39.5 → 44.5，沒有實質下降。
- 結論：每個 seed 的結果在三種 prompt 下幾乎一樣，亂語取決於 seed。依停損規定：P1 沒有讓平均多出字數下降 → 全部撤回。EP6 回歸對照（2 次）因 patch 不採用而沒有執行。
- 重要：未修改的正式路徑上，#75～#80 共 6 次裡只有 #80 通過；H3-0「幾乎必出亂語」要改成「這個 clip 約 6 次中 1 次乾淨（樣本很小）」。
- patch 內容已封存在 `h3_1/rejected_patch_h3_1_prompt/`，並從 `h3-patches` 移除，避免誤套用。

## 3. 相容性檢查 h3_1_compat（已套用）
- 期望雜湊改為實際運行中的 `/mnt/c/ai_tools/comfyui-next/comfy_extras/nodes_minimax_h3.py` 的真實 SHA256：`32da0ea654f884b6c9dac74caaf81f1354dfd27686109b1b81952a24689f6492`。我用 git 驗證過，該檔與 ComfyUI tag **v0.47.1 的官方檔逐位元相同**（不是本機修改版）。
- 檢查的根目錄改為 comfyui-next（`core/config.py` 的 `comfyui_installation_root` 預設值；仍可用環境變數 `H3_STUDIO_COMFYUI_INSTALLATION_ROOT` 覆寫）；輸出／輸入資料夾仍是共用的舊路徑，沒動。
- 舊目錄 `/mnt/c/ai_tools/comfyui/comfy_extras/nodes_minimax_h3.py` 保留，沒有刪除。
- 驗證：套用後檢查回報 READY；之後經正式 H3 reroll 的 #80 渲染通過（該 gate 在每次送出時都會跑）。測試 27 項通過；既有「fallback 到 output.parent」的兩個測試改成明確傳 `comfyui_installation_root=None`，並新增 2 項（預設指向 comfyui-next、雜湊等於真實檔）。
- 還原：`h3-apply-patch h3_1_compat --undo`（舊目錄那份檔案必須還在）。

## 4. 本機分支 ws/patches
- 開分支前確認：HEAD 是 `main` 的 `30e5387`；既有分支（含 `planner-v1-20261126`）一個都沒動；工作樹有大量既有未提交修改。
- 4 個 patch 都能無衝突地逐一套到 HEAD 的索引上，所以各自獨立成一個 commit（只用 `git apply --cached`，不碰工作樹）：`m13_4c`、`m13_4c_public`、`h3_0_notify`、`h3_1_compat`。訊息寫了來源、檔案與還原方式。**沒有 push。** `h3_1_prompt` 因為不採用，沒有 commit。
- 零淨差異驗證：提交前後 202 個有改動／未追蹤檔案的 SHA256 全部一致；其餘既有修改（config.py、runtime.py 等）仍維持未提交。patch 測試 69 項（含 m13_4c、public、h3_0、pr5a、milestone5）通過。
- `h3-apply-patch --check`：`m13_4c` 一直是「目標檔案已被別的修改動過」（因為 `m13_4c_public` 疊在同一個檔上，H3-0 前就如此，不是這次造成）；其餘三個顯示已套用。

## H3 對接點
- 台詞品質閘門：`h3-dialogue-qc`（或 `/h3qc`）可在每次渲染後 10 秒內判定。H3 的 whisper_timeline 本來就有轉寫，M14 可以直接用同一套規則做硬性 QC（FAIL 自動拒絕、提示 reroll）。
- 對白 reroll 策略：既然結果取決於 seed，最實際的辦法是「渲染 → h3-dialogue-qc → FAIL 就換 seed reroll」，這條路本來就是 H3 正式支援的。
- prompt 編譯器：改編譯輸出會讓舊 clip 的 reroll 被 SHADOW_ORIGIN 擋下。要改編譯器，必須同時有「重新編譯凍結 prompt」的正式流程（H3 專屬階段的 prompt 架構重構）。
- 相容性檢查現在檢 comfyui-next；之後清理舊 ComfyUI 目錄時，舊檔不再被檢查，但仍請保留 output／input。

## 已知限制
- 亂語原因未解：已排除 lead-in、delivery 提示、結尾禁止句（H3-0）；剩下的可能是 seed／音訊參考／模型本身。每個條件只有 1～4 次樣本。
- 直接送 ComfyUI 的驗證與正式 H3 路徑不是同一條（只換 prompt 文字，其餘 workflow 相同），所以沒有證明新編譯器在 H3 全流程的結果。
- EP6 回歸對照沒有執行。

## 還需要 Justin 決定的事
1. 是否要做 M14 的「ASR 硬性 QC＋自動 reroll」（目前證據最支持這個方向）。
2. 是否要在 H3 專屬階段設計「重新編譯凍結 prompt」流程；沒有它，任何編譯器改動都會卡住舊 clip。

## 附錄 A：h3_1_compat 完整 diff
```diff
diff --git a/backend/src/h3_studio/integrations/comfyui/h3_compatibility.py b/backend/src/h3_studio/integrations/comfyui/h3_compatibility.py
--- a/backend/src/h3_studio/integrations/comfyui/h3_compatibility.py
+++ b/backend/src/h3_studio/integrations/comfyui/h3_compatibility.py
@@ -26,8 +26,13 @@
 # Qualified during Tier-2 H3 production readiness (P1-P11); see
 # docs/19_CURRENT_MACHINE_AND_PROJECT_HANDOFF_2026-09-14_TIER2_COMPLETE.md.
 H3_COMPATIBILITY_RELATIVE_PATH = "comfy_extras/nodes_minimax_h3.py"
+# H3-1 (h3_1_compat): the check now follows the ComfyUI that is actually running (/mnt/c/ai_tools/comfyui-next,
+# see core/config.py comfyui_installation_root). Expected hash = the real SHA256 of its
+# comfy_extras/nodes_minimax_h3.py, which is the OFFICIAL ComfyUI v0.47.1 file (byte-identical to the blob of
+# git tag v0.47.1; no local overlay any more). The old qualified overlay hash was
+# 6c38809a29e0f604cbd2dd8dc3612949670bcea67c25a08bd3183c3b5c05e2b7 (legacy 0.33 tree, kept on disk, no longer checked).
 H3_COMPATIBILITY_EXPECTED_SHA256 = (
-    "6c38809a29e0f604cbd2dd8dc3612949670bcea67c25a08bd3183c3b5c05e2b7"
+    "32da0ea654f884b6c9dac74caaf81f1354dfd27686109b1b81952a24689f6492"
 )
 
 H3CompatibilityStatus = Literal[
diff --git a/backend/src/h3_studio/core/config.py b/backend/src/h3_studio/core/config.py
--- a/backend/src/h3_studio/core/config.py
+++ b/backend/src/h3_studio/core/config.py
@@ -79,10 +79,11 @@
     comfyui_output_root: Path = Path("/mnt/c/ai_tools/comfyui/output")
     comfyui_input_root: Path = Path("/mnt/c/ai_tools/comfyui/input")
     # PR-5A: the ComfyUI installation root (where comfy_extras/ lives), for
-    # the H3 compatibility readiness check. Optional override; when unset,
-    # resolved_comfyui_installation_root falls back to
-    # comfyui_output_root.parent rather than a second hardcoded path.
-    comfyui_installation_root: Path | None = None
+    # the H3 compatibility readiness check. H3-1: defaults to the ComfyUI that
+    # is actually running (comfyui-next, v0.47.1); input/output stay in the
+    # shared directories above. Set it to None explicitly to fall back to
+    # comfyui_output_root.parent.
+    comfyui_installation_root: Path | None = Path("/mnt/c/ai_tools/comfyui-next")
     candidate_video_root: Path = Path("videos/candidates")
     canonical_video_root: Path = Path("videos/canonical")
     candidate_latent_root: Path = Path("latents/candidates")
diff --git a/backend/tests/test_pr5a_operational_readiness.py b/backend/tests/test_pr5a_operational_readiness.py
--- a/backend/tests/test_pr5a_operational_readiness.py
+++ b/backend/tests/test_pr5a_operational_readiness.py
@@ -221,11 +221,32 @@
     (comfyui_output_root.parent) exists -- this is NOT MISSING_ROOT, it is
     a normally-resolved real root."""
     output_root = tmp_path / "comfyui" / "output"
-    settings = AppSettings(environment="development", comfyui_output_root=output_root)
-    assert settings.comfyui_installation_root is None  # no explicit override
+    settings = AppSettings(
+        environment="development", comfyui_output_root=output_root, comfyui_installation_root=None
+    )
+    assert settings.comfyui_installation_root is None  # explicitly no override (H3-1: the default is comfyui-next)
     resolved = settings.resolved_h3_compatibility_root
     assert resolved is not None
     assert resolved == output_root.resolve().parent
+
+
+def test_default_compatibility_root_is_the_running_comfyui_next(tmp_path: Path) -> None:
+    """H3-1: the production default points at the ComfyUI that actually runs, not at the legacy tree that only
+    happens to be the parent of the shared output directory."""
+    settings = AppSettings(environment="development", comfyui_output_root=tmp_path / "comfyui" / "output")
+    assert settings.resolved_h3_compatibility_root == Path("/mnt/c/ai_tools/comfyui-next").resolve()
+
+
+def test_expected_hash_is_the_official_v0_47_1_node_file() -> None:
+    """H3-1: the contract hash equals the real file of the running comfyui-next tree (official v0.47.1)."""
+    from h3_studio.integrations.comfyui.h3_compatibility import H3_COMPATIBILITY_EXPECTED_SHA256
+
+    target = Path("/mnt/c/ai_tools/comfyui-next/comfy_extras/nodes_minimax_h3.py")
+    if not target.exists():
+        pytest.skip("comfyui-next is not installed on this machine")
+    assert hashlib.sha256(target.read_bytes()).hexdigest() == H3_COMPATIBILITY_EXPECTED_SHA256
+    report = check_h3_comfyui_compatibility(target.parents[1])
+    assert report.status == "READY"
 
 
 def test_resolved_h3_compatibility_root_honors_explicit_override(tmp_path: Path) -> None:
@@ -404,7 +425,9 @@
         lambda root: check_h3_comfyui_compatibility(root, expected_sha256=sha),
     )
 
-    settings = AppSettings(environment="development", comfyui_output_root=output_root)
+    settings = AppSettings(
+        environment="development", comfyui_output_root=output_root, comfyui_installation_root=None
+    )
     assert settings.comfyui_installation_root is None
     resolved_root = settings.resolved_h3_compatibility_root
     assert resolved_root == output_root.resolve().parent
```
## 附錄 B：h3_1_prompt（未採用）原始碼 diff
```diff
--- a/planning/target_timeline.py
+++ b/planning/target_timeline.py
@@ -74,6 +74,21 @@
     return max(0.8, round(words / max(wps, 0.1), 2))
 
 
+_ADAPTIVE_DELIVERY_BY_INTENT = {"SLOW_DELIBERATE": "SLOW", "NATURAL": "NORMAL", "FAST_URGENT": "FAST"}
+
+
+def _safe_speech_duration_sec(turn) -> float:
+    """H3-1: ``safe_duration_sec`` of the adaptive duration model (the one dialogue_timing_budget reports) for this turn."""
+    from h3_studio.production.adaptive_speech_timing import AdaptiveSpeechDurationModel, delivery_from_speech_rate
+
+    intent = getattr(turn, "delivery_intent", None)
+    delivery = _ADAPTIVE_DELIVERY_BY_INTENT.get(getattr(intent, "value", intent)) or delivery_from_speech_rate(getattr(turn, "speech_rate", None))
+    estimate = AdaptiveSpeechDurationModel(legacy_gate_consistent=False).estimate_text(
+        turn.text, turn.speaker_key, delivery=delivery, language=getattr(turn, "language", None) or "English"
+    )
+    return round(float(estimate.safe_duration_sec), 2)
+
+
 def _sanitize_silent_event_prose(text: str) -> str:
     """LF2-R4T-F16: Ensure silent timeline intervals never contain speech prose."""
     cleaned = re.sub(r"\bevent-\d+\s*", "", text, flags=re.I)
@@ -176,10 +191,13 @@
     bindings_by_key = {b.speaker_key: b for b in spec.bindings}
 
     estimated_turn_durs = [
-        _estimate_speech_duration_sec(
-            turn.text,
-            speech_rate=getattr(turn, "speech_rate", None),
-            delivery_intent=getattr(turn, "delivery_intent", None),
+        max(
+            _estimate_speech_duration_sec(
+                turn.text,
+                speech_rate=getattr(turn, "speech_rate", None),
+                delivery_intent=getattr(turn, "delivery_intent", None),
+            ),
+            _safe_speech_duration_sec(turn),
         )
         for turn in ordered_turns
     ]
@@ -190,59 +208,10 @@
     if total_est_speech > available_speech_window:
         scale = available_speech_window / total_est_speech
 
-    # Bounded closure on BOTH edges: when a turn carries a typed
-    # SpeechDeliveryIntent and the spec authored an explicit
-    # silent_tail_seconds, cap how much silent time can concentrate into
-    # any single contiguous span. A first fix (commit f6ffdec) anchored
-    # the tail to the authored duration and put 100% of the remaining
-    # slack into ONE pre-dialogue lead-in span -- a real, confirmed
-    # improvement (the tail no longer balloons for a fast/short line),
-    # but a real post-fix GPU diagnostic (T2-A FAST_URGENT, candidate
-    # b1888626, seed 80304) showed unauthorized speech during that new,
-    # now-longest, lead-in span instead -- the dead-air-filling behavior
-    # relocated rather than disappeared. Direct computation confirmed
-    # WHY: concentrating 100% of slack into the lead-in made FAST's lead-in
-    # (2.73s) the single LONGEST silent span across all three conditions
-    # (SLOW 2.04s, NATURAL 2.48s, FAST 2.73s) -- worse than the original
-    # bug's uniform 2.97s tail was for none of the three specifically, but
-    # comparably long. The delivery-prose text itself ("speaking quickly,
-    # with urgency") is embedded only inside the DIALOGUE_TURN event, never
-    # present during the lead-in span, which argues against a prose-
-    # semantic cause and for a pure silent-span-length cause instead.
-    # Next single-variable test: split the leftover slack across BOTH
-    # edges (lead-in and tail) instead of concentrating it in one, so no
-    # single silent span grows disproportionately long for any rate.
-    any_typed_delivery = any(
-        getattr(turn, "delivery_intent", None) is not None for turn in ordered_turns
-    )
-    tail_reserve = float(getattr(spec, "silent_tail_seconds", 0.0) or 0.0)
-    if any_typed_delivery and tail_reserve > 0.0:
-        total_scaled_speech = sum(max(0.6, round(d * scale, 2)) for d in estimated_turn_durs)
-        handoff_count = sum(
-            1
-            for i in range(1, len(ordered_turns))
-            if ordered_turns[i - 1].speaker_key != ordered_turns[i].speaker_key
-        )
-        total_span = total_scaled_speech + handoff_count * 0.25
-        excess_slack = max(0.0, duration - silent_head - total_span - tail_reserve)
-        lead_in_extra = round(excess_slack / 2.0, 2)
-        shifted_head = round(silent_head + lead_in_extra, 2)
-        shifted_head = min(shifted_head, duration - 0.15)
-        if shifted_head > silent_head + 0.05:
-            clean_actions = _sanitize_silent_event_prose(spec.actions)
-            events.append(
-                TimelineEvent(
-                    start_sec=silent_head,
-                    end_sec=shifted_head,
-                    event_type="SILENT_LEAD_IN",
-                    description=(
-                        f"Continued physical lead-in before speaking: {clean_actions}. "
-                        "All visible subjects remain silent with closed lips."
-                    ),
-                )
-            )
-        t = shifted_head
-
+    # H3-1 (P1): the first spoken turn starts right after the silent head (0.20 s on the approved clips). The earlier
+    # "Continued physical lead-in before speaking" span (and its shifted speech start) is gone: H3-0 measured that the
+    # model read that narration aloud / filled the long silent span with garbled speech (74/75 lead-in candidates
+    # failed QC; the real approved clips have no lead-in).
     for idx, turn in enumerate(ordered_turns):
         turn_dur = max(0.6, round(estimated_turn_durs[idx] * scale, 2))
         speaker_binding = bindings_by_key.get(turn.speaker_key)
--- a/production/speech_delivery.py
+++ b/production/speech_delivery.py
@@ -20,19 +20,9 @@
 _PROSE_BY_INTENT: dict[SpeechDeliveryIntent, str] = {
     SpeechDeliveryIntent.SLOW_DELIBERATE: "speaking slowly and deliberately",
     SpeechDeliveryIntent.NATURAL: "speaking at a natural pace",
-    # T2-A FAST_URGENT diagnostic finding (2026-09-09): with geometry
-    # confirmed balanced (both silent edges bounded, no span dominates)
-    # and pure stochasticity ruled out (0/3 same-checkpoint reroll
-    # seeds clean), the open-ended "with urgency" framing is the next
-    # single variable under test -- it describes a quality without
-    # explicitly bounding it to this one line, which may read as an
-    # invitation to continue rather than a bounded instruction. This
-    # phrasing keeps the quick/urgent rate descriptor (never weakened
-    # to a slower rate) but explicitly bounds it to the single
-    # authorized line and an immediate stop.
-    SpeechDeliveryIntent.FAST_URGENT: (
-        "speaking this single line quickly and urgently, then stopping at once"
-    ),
+    # H3-1 (P2): H3-0 found "this single line ... then stopping at once" next to short lines in a 5 s clip
+    # coincided with garbled extra speech; keep only the pace/urgency descriptor (rate stays in the timing table).
+    SpeechDeliveryIntent.FAST_URGENT: "brisk, urgent pace",
 }
 
 _PROFILE_KEY_BY_RATE: dict[SpeechRate, str] = {
```
## 附錄 C：h3-dialogue-qc 原始碼
```python
#!/mnt/c/ai_tools/asr_probe/venv/bin/python
"""h3-dialogue-qc: verify that an H3 clip really says its scripted dialogue (read-only, CPU only, no LLM).

  h3-dialogue-qc <candidate_id | latest>          one candidate (full id, 32-hex id, or unique 8+ char prefix)
  h3-dialogue-qc --clip <clip_id> --latest N      the N newest rendered candidates of a clip
  h3-dialogue-qc --episode <n> [--latest N]       every rendered candidate of episode n (newest N if given)
  h3-dialogue-qc --file <video.mp4> --script "text"   score any video against a given line (experiments outside H3)
  options: --json (print the result JSON instead of one line per candidate)

Method (same as H3-0 asr_eval.py): ffmpeg extracts the audio, faster-whisper large-v3 int8 on the CPU (cpu_threads=8,
nice 10, never the GPU) transcribes it with word timestamps, CER is computed against the dialogue_turns in the H3 database.
Verdict: PASS  CER <= 0.15 and extra_chars <= 8;  WARN  CER <= 0.40;  anything else FAIL.
extra_chars = letters/digits heard beyond the script length (the garbled babble H3-0 found).
Results are written to /mnt/c/ai_projects/agent_work/h3_qc/<candidate_id>.json. Nothing in H3 is modified."""
import fcntl
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave

os.environ["CUDA_VISIBLE_DEVICES"] = ""          # never touch the 5080
os.nice(10)

DB = "file:/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db?mode=ro"
API = "http://127.0.0.1:8000/api/v1"
OUTDIR = "/mnt/c/ai_tools/comfyui/output"
MODEL = "/mnt/c/ai_tools/asr_probe/models/faster-whisper-large-v3"
RESULTS = "/mnt/c/ai_projects/agent_work/h3_qc"
PASS_CER, PASS_EXTRA, WARN_CER = 0.15, 8, 0.40


def norm(text):
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9'\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def verdict(cer, extra):
    if cer <= PASS_CER and extra <= PASS_EXTRA:
        return "PASS"
    return "WARN" if cer <= WARN_CER else "FAIL"


def dashed(cid):
    cid = cid.replace("-", "")
    return f"{cid[:8]}-{cid[8:12]}-{cid[12:16]}-{cid[16:20]}-{cid[20:]}"


def resolve(args):
    db = sqlite3.connect(DB, uri=True, timeout=15)
    base = ("select ca.id from candidates ca join clips cl on cl.id=ca.clip_id join episodes e on e.id=cl.episode_id "
            "where ca.rendered_at is not null ")
    if args["clip"]:
        rows = db.execute(base + "and (ca.clip_id=? or ca.clip_id like ?) order by ca.candidate_number desc limit ?",
                          (args["clip"].replace("-", ""), args["clip"].replace("-", "") + "%", args["latest"] or 1)).fetchall()
    elif args["episode"] is not None:
        rows = db.execute(base + "and e.episode_number=? order by cl.clip_index, ca.candidate_number desc", (args["episode"],)).fetchall()
        if args["latest"]:
            rows = rows[: args["latest"]]
    elif args["candidate"] == "latest":
        rows = db.execute(base + "order by ca.rendered_at desc limit 1").fetchall()
    else:
        key = args["candidate"].replace("-", "").lower()
        if not re.fullmatch(r"[0-9a-f]{8,32}", key):
            sys.exit("h3-dialogue-qc: candidate id must be hex (8-32 chars) or 'latest'")
        rows = db.execute("select ca.id from candidates ca where ca.id like ?", (key + "%",)).fetchall()
        if len(rows) > 1:
            sys.exit(f"h3-dialogue-qc: prefix {key} matches {len(rows)} candidates, give more characters")
    if not rows:
        sys.exit("h3-dialogue-qc: no rendered candidate found")
    return [r[0] for r in rows]


def load(cid):
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"{API}/review/candidates/{dashed(cid)}/detail", timeout=30) as r:
        d = json.load(r)
    turns = sorted(((d.get("clip_spec") or {}).get("dialogue_turns") or []), key=lambda t: t.get("order", 0))
    art = ((d.get("output_metadata") or {}).get("video_artifact") or {})
    video = os.path.join(OUTDIR, art.get("subfolder") or "", art.get("filename") or "")
    return d, turns, video


def transcribe(model, video):
    import numpy as np
    with tempfile.TemporaryDirectory(prefix="h3_dlg_qc_") as tmp:
        wav = f"{tmp}/a.wav"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav], check=True)
        with wave.open(wav) as wf:
            audio = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    segs, info = model.transcribe(audio, language="en", beam_size=5, word_timestamps=True,
                                  condition_on_previous_text=False, vad_filter=False)
    segs = list(segs)
    words = [w for s in segs for w in (s.words or [])]
    return " ".join(s.text.strip() for s in segs).strip(), words, info.duration


def evaluate(model, cid):
    import jiwer
    d, turns, video = load(cid)
    cand = {"candidate_id": cid, "candidate_number": d.get("candidate_number"), "status": d.get("status"), "video": video,
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    script = " ".join(t.get("text", "") for t in turns).strip()
    if not turns or not norm(script):
        return {**cand, "verdict": "SKIP", "reason": "no dialogue_turns"}
    if not os.path.isfile(video):
        return {**cand, "verdict": "SKIP", "reason": "video file not found"}
    text, words, duration = transcribe(model, video)
    ref, hyp = norm(script), norm(text)
    cer = jiwer.cer(ref, hyp) if hyp else 1.0
    ref_n, hyp_n = ref.replace(" ", ""), hyp.replace(" ", "")
    extra = max(0, len(hyp_n) - len(ref_n))
    return {**cand, "script": script, "asr": text, "cer": round(cer, 3), "extra_chars": extra, "script_chars": len(ref_n), "asr_chars": len(hyp_n),
            "speech_start_s": round(words[0].start, 2) if words else None, "speech_end_s": round(words[-1].end, 2) if words else None,
            "audio_duration_s": round(duration, 2), "verdict": verdict(cer, extra)}


def label(cid):
    db = sqlite3.connect(DB, uri=True, timeout=15)
    r = db.execute("select e.episode_number, cl.clip_index, ca.candidate_number from candidates ca join clips cl on cl.id=ca.clip_id "
                   "join episodes e on e.id=cl.episode_id where ca.id=?", (cid,)).fetchone()
    return f"EP{r[0]} clip{r[1]} #{r[2]}" if r else cid[:8]


def parse(argv):
    a = {"candidate": None, "clip": None, "episode": None, "latest": None, "json": False}
    it = iter(argv)
    for x in it:
        if x == "--clip":
            a["clip"] = next(it, None)
        elif x == "--episode":
            v = next(it, "")
            if not v.isdigit():
                sys.exit(__doc__)
            a["episode"] = int(v)
        elif x == "--latest":
            v = next(it, "")
            if not v.isdigit() or int(v) < 1:
                sys.exit(__doc__)
            a["latest"] = int(v)
        elif x == "--json":
            a["json"] = True
        elif x.startswith("-"):
            sys.exit(__doc__)
        else:
            a["candidate"] = x
    if not (a["candidate"] or a["clip"] or a["episode"] is not None):
        sys.exit(__doc__)
    if a["clip"] and not a["latest"]:
        a["latest"] = 1
    return a


def main():
    if sys.argv[1:2] == ["--file"]:
        if len(sys.argv) < 5 or sys.argv[3] != "--script" or not os.path.isfile(sys.argv[2]):
            sys.exit(__doc__)
        import jiwer
        from faster_whisper import WhisperModel
        os.makedirs(RESULTS, exist_ok=True)
        fcntl.flock(open(f"{RESULTS}/.lock", "w"), fcntl.LOCK_EX)
        text, words, duration = transcribe(WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=8), sys.argv[2])
        ref, hyp = norm(sys.argv[4]), norm(text)
        cer = jiwer.cer(ref, hyp) if hyp else 1.0
        extra = max(0, len(hyp.replace(" ", "")) - len(ref.replace(" ", "")))
        res = {"video": sys.argv[2], "script": sys.argv[4], "asr": text, "cer": round(cer, 3), "extra_chars": extra, "verdict": verdict(cer, extra),
               "speech_start_s": round(words[0].start, 2) if words else None, "speech_end_s": round(words[-1].end, 2) if words else None}
        print(json.dumps(res, ensure_ascii=False) if "--json" in sys.argv else f"{os.path.basename(sys.argv[2])}: {res['verdict']} · CER {res['cer']} · extra {extra} chars · heard: {text[:80]!r}")
        return 0
    args = parse(sys.argv[1:])
    ids = resolve(args)
    os.makedirs(RESULTS, exist_ok=True)
    lock = open(f"{RESULTS}/.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)                  # one ASR job at a time (CPU heavy)
    from faster_whisper import WhisperModel
    model = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=8)
    out = []
    for cid in ids:
        res = evaluate(model, cid)
        res["label"] = label(cid)
        json.dump(res, open(f"{RESULTS}/{cid}.json", "w"), ensure_ascii=False, indent=1)
        out.append(res)
        if not args["json"]:
            if res["verdict"] == "SKIP":
                print(f"{res['label']}: SKIP ({res['reason']})")
            else:
                print(f"{res['label']}: {res['verdict']} · CER {res['cer']} · extra {res['extra_chars']} chars · speech {res['speech_start_s']}-{res['speech_end_s']} s · heard: {res['asr'][:80]!r}")
    if args["json"]:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
```
