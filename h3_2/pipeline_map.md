# H3-2 pipeline_map：H3 台詞亂碼的全鏈路追查（唯讀）

範例：EP7 clip1（候選 #79，亂碼）、EP1 clip2 #4（CONTINUE，乾淨）。證據檔都在 `evidence/`。
白話版一句話：**台詞本身在每一層都是乾淨的；亂碼是 ComfyUI 的 H3 模型在「台詞講完之後還剩很長一段空檔」時自己填出來的。**

```
Planner(LLM) → ClipSpec.dialogue_turns → Compiler(execution prompt) → Production contract → workflow 注入 → Tokenizer/Qwen3-VL → H3 模型(影音聯合取樣) → mp4
 乾淨            乾淨(單句)              乾淨(<d> 內單句)              只驗 prompt 雜湊/語意      固定參數            無截斷           亂碼在這裡產生
```

## A1 Planner（送給 R9700 LLM 的內容）
- 請求由 `planning/service.py::plan`（約 L300–L430）組成：1 則 system（`CLIP_SPEC_SYSTEM_PROMPT`，11 305 字元）+ 2 則 user（`stable_prefix` 與 `dynamic_suffix`，EP7 為 5 455 / 7 121 字元，EP1 為 5 402 / 9 478），搭配 `json_schema`（`LLMClipProposal`，`dialogue_turns` 最多 6 筆）。
- 取樣參數：temperature 0.25、top_p 0.9、top_k 20、min_p 0.05、repeat_penalty 1.05、max_tokens 1536，`structured_output_mode=json_schema`。
- 我用正式函式從候選內存的 `story_packet` 重建了完整請求，存於 `evidence/A1_planner_requests.json`（含 system、兩段 user、schema）。
- 解析結果（存在 candidate `clip_spec`）：
  - EP7：`dialogue_turns = [{"text": "I finally saw it myself.", "delivery_intent": "FAST_URGENT"}]`，`silent_head_seconds=0.2`，`authored_dialogue_lines=[]`，欄位來源 `dialogue_turns: LLM_PROPOSAL`，`compiler_version r4t-f7-v1`。
  - EP1：`[{"text": "It was huge!"}]`。
- **這一層的台詞是乾淨的**（單句、正常英文、無雜訊）。
- 限制：資料庫沒有保存 LLM 的原始回應文字；我嘗試用重建的請求對 8080 重送一次，兩次都沒拿到可解析的 JSON（一次在 3331 字元處被截斷、一次回傳空內容），所以**「原始回應」沒有取得**，只能以已存的 ClipSpec 為準。

## A2 Prompt compiler 與 production contract
- 編譯入口：`planning/h3_execution_prompt.py`（`_subject_definitions`、`_v2_summary_line`、`_v2_speech_detailed_description`、`_dramatic_objective_line`、`_continuity_retention_line`、`_delivery_prefix`、`_v2_soundscape_line`、`_resolve_music_intent_line` 等）與 `planning/target_timeline.py::materialize_target_timeline`（產生 `Execution timeline`）、`production/speech_delivery.py`（delivery 文字）。
- 產物六段：`subject_definitions / summary / retention_analysis / detailed_description / overall_soundscape / non_diegetic_music`。時間軸在 `detailed_description` 內：`0.00–0.20 建立畫面`、`0.20–…` 台詞（含 `(delivery: …)` 前綴）、**最後一段「保持結尾狀態」直到 5.17 秒**。EP7 的 prompt 共 3 126 字元。
- `production/contract.py::evaluate_production_contract` 共 31 項檢查（SCOPE、WORKFLOW_INJECTION、PROMPT_RUNTIME_PARITY、H3_PROMPT_SEMANTIC_COVERAGE、H3_PROMPT_CONTRACT_AUDIT(SHADOW_ORIGIN) 等）。
  - 與 workflow 相關的只有：`WORKFLOW_INJECTION`（profile、role 存在且 `injection_valid`）、`PROMPT_RUNTIME_PARITY`（送出 prompt 的 sha 與 ComfyUI 實際 prompt sha 一致）、`RUNTIME_BUDGET`（`output_frames>0`、時間預算）。
  - **沒有任何一項檢查 cfg、steps、參考音訊長度或幀數的合理性**；它驗的是 prompt 文字與雜湊，加上幾何是否存在。（以檢查名稱與關鍵欄位 grep 為準，未逐行審完 1 100 行。）
- workflow manifest（`resources/workflow_manifests/h3_start_voicelock.json`）：`full_steps=20 FIXED`、`sampler=res_multistep FIXED`、`scheduler=simple FIXED`、`turbo_enabled PARTIAL(False)`、`clip_duration PARTIAL`（註明「尚無已驗證的 semantic injector consumer」，`overrideable=false`）、`resolution PARTIAL(736x416)`、`seed/output_prefix PROTECTED`。**也就是說：片長目前在 H3 裡是寫死的 5 秒，沒有任何地方能改。**

## A3 Tokenizer
- `comfy/text_encoders/minimax.py::MiniMaxH3Tokenizer` 非 chat template；Qwen tokenizer `max_length=99999999`，**沒有靜默截斷**（超長只會報錯）。
- 實測 EP7 prompt：3 126 字元 = 684 個文字 token（含參考標記共 707）。EP1 prompt 2 730 字元，未實測，依比例約 600 token（估算）。
- 結論：prompt 不會被截斷，C6 不需要「把結尾禁止語移進上限」，改用官方風格。

## A4 ComfyUI workflow（#79 的 `workflow_snapshot.api_prompt`，27 個節點）
- 模型：UNET `minimax_h3_ref2va_pruned_int8_convrot`、CLIP `qwen3vl_32b_minimax_h3_nvfp4_awq`（type minimax）、video VAE fp16、audio VAE fp32；sage attention。
- 取樣：`SamplerCustomAdvanced` + `res_multistep`、`BasicScheduler(simple)`、**`BasicGuider`（無 CFG）**、steps 20（turbo LoRA 節點 145 存在但被 `PrimitiveBoolean=False` 關掉）。**`RandomNoise`(節點 129) 單一 seed 同時驅動影像與音訊聯合 latent。**
- 長度：節點 132 `PrimitiveFloat=5.0` → 節點 131 `max(5,round(a*24)) + (5-(…%17))%17` = **124 幀（5.17 秒，24 fps）**；合法幀數為 17k+5。音訊長度 = 影片長度（40 Hz audio latent）。
- 解析度：16:9、0.3 MP、32 倍數 → 736×416。
- `MiniMaxH3ReferenceToVideo`（節點 136）輸入：clip、vae、audio_vae、prompt、width、height、length、`ref_image_size=match`、`ref_audios.ref_audio_0`（← LoadAudio 184，Luca 參考音訊 14.4 秒、48 kHz 立體聲）、`ref_images.ref_image_0/1`（Luca／Alberto）。
- 參考音訊處理：`_encode_ref_audio` 重取樣到 audio VAE 的 32 kHz，取第 1 聲道編碼成音色 latent（`[1,32,2,T]`）；**只當音色 latent，不進 Qwen 文字路徑**（文字端只有 `<Audio N>` 標記）。
- 預設 sigma shift：video 12.0、audio 3.0（`supported_models.py`），H3 的 workflow 沒有 `MiniMaxH3SigmaShift` 節點，用預設。
- 輸出：`CreateVideo(130)` → `SaveVideo(92)`；`MiniMaxH3MotionContextSaveLatent(167)` 另存 latent 供下一段 CONTINUE 用。
- CONTINUE（EP1 clip2 #4）多出：`MiniMaxH3MotionContextLoadLatent(167)`、`MiniMaxH3MotionContext(168, context_length=22, audio_context_length=22)`、`MiniMaxH3MotionContextTrim(169)`，**輸出 = 總幀數 − 22 幀 context**（124−22=102 幀 = 4.25 秒）。

## A5 與官方對照
- 官方 blueprint／範例 workflow：同樣用 `BasicGuider + res_multistep + 20 steps`（turbo LoRA 0.8、4 steps）與同一條長度算式；沒有 CFG、沒有額外的音訊 guidance 旋鈕。
- 官方範例 prompt 風格：`integrated_multimodal_description:` + `overall_soundscape:` + `non_diegetic_music: N/A`，時間軸為 `Timeline:` 後接 `[0s-1s] …` 的短段落，沒有導演語氣的長敘述。H3 的 prompt 則多了「Dramatic objective」「Director guidance」「Shot purpose」等規劃用散文，並把靜默指示塞在每一段裡。
- repo 內 `docs/H3_OFFICIAL_REF2VA_PROMPT_CONTRACT.md` 自己寫著：「H3 偶爾產生未授權的多餘語音 = MODEL_BEHAVIOR_OBSERVATION」，缺少 `<Audio N>` 保留行「不能證明是原因」。它引用的 `ref-en.txt`/`base-en.txt` 不在磁碟上，**無法對照原文**。
- 官方文件沒有建議的參考音訊長度，也沒有說「片長應貼近台詞長度」。

## A6 歷史統計（資料庫唯讀，105 個有台詞且有渲染的候選；QC=ASR 比對）
| 分組 | 筆數 | FAIL | PASS(含警告) | 無法判定 |
|---|---|---|---|---|
| START（5.17 秒、無音訊 context） | 84 | 80 | 0 | 4 |
| CONTINUE（4.25 秒、22 幀音訊 context） | 21 | 7 | 11 | 3 |
| EP7（全為 START、FAST_URGENT） | 78 | 77 | 0 | 1 |
| EP1 | 22 | 7 | 11 | 4 |
| 台詞 ≤20 字／21–40／>40 | 8／94／3 | 2／84／1 | 3／6／2 | — |
| 單句／兩句／三句 | 100／4／1 | 87／0／0 | 8／3／0 | — |

注意：START 與 CONTINUE 在「片長、有無音訊 context、episode、delivery intent」上完全重疊，歷史資料**無法分離這些因子**，只能當線索；因果要靠 `h3_2_report.md` 的對照實驗。
