# claims_check：Gemini 研究主張對照官方原檔

研究檔：`~/Downloads/MiniMax H3 ComfyUI 技術研究.md`（2026-12-03）。**這份檔案不完整**：只有前言與 A.1 節，A.1 的官方範例在 `<Subject 4>` 之後就直接接到 Works cited，後續章節不在檔內。所以下表只能核對檔內出現的主張，以及任務點名的主題；研究沒寫到的主題標「研究未提」，再附原檔實際內容。

原檔根目錄：`minimax-h3-comfyui/docs/official/`（來源與 commit 見 `SOURCES.tsv`）。行號指該目錄下的檔案；`REF` = `MiniMax-H3/skills/h3-prompt-writing/references/ref-en.txt`、`BASE` = 同目錄 `base-en.txt`、`H3R` = `MiniMax-H3/README.md`、`MCR` = `H3-Motion-Context/README.md`。

| # | 主張 | 判定 | 原檔依據與說明 |
|---|---|---|---|
| 1 | Ref2VA 用六段結構（固定順序） | VERIFIED | REF:13–22；SKILL.md「Full-Reference Mode」 |
| 2 | base-en 只用於 FL2VA 三段式，ref-en 用於 Ref2VA | VERIFIED | SKILL.md Workflow 2–3；H3R:84–85 兩種權重分工 |
| 3 | `<Picture N>` 只作角色來源時寫進 `<Subject N>` 定義、不另起行 | VERIFIED | REF:37、REF:68 |
| 4 | `<Audio N>` 定義句 `<Audio 1> is the voice-timbre reference for <Subject 1> (S1).` | VERIFIED | REF:100–104 |
| 5 | summary 以方括號任務類型開頭，可用 ` + ` 組合 | VERIFIED | REF:123–141；範例 REF:319 `[reference generation + audio reference]` |
| 6 | retention_analysis：視覺用 fully_preserved 等、音訊用 reference 等 | VERIFIED | REF:159–205 |
| 7 | detailed_description：`[Shot 1]` 前 1–2 句畫風；之後依時間順序敘事 | VERIFIED | REF:230、234–242（建議 350–500 英文字） |
| 8 | 每句 `<d>` 後緊接具體閉口動作 | **部分** | 範例確實如此（REF:330 `She closes her lips`、REF:331 `He closes his mouth`），但**規格文字沒有把它列為規則**。BASE:136 只要求旁白（voiceover）後說明嘴唇保持閉合 |
| 9 | 官方 Ref2VA 不用 `[Xs-Ys]` 時間窗，用 `[Shot N] At MM:SS.mmm` | VERIFIED | REF:218、239；BASE:86–89 |
| 10 | ComfyUI t2v 範本／3d-animation 技能另用 `[0s-1.5s]` 寫法 | VERIFIED（t2v 範本） | `workflow_templates/.../video_minimax_h3_t2v.json` 節點 131 的 prompt 用 `Timeline: [0s-1s]…`；它是 FL2VA 權重（節點為 MiniMaxH3ImageToVideo），不是 Ref2VA。r2v 範本的 prompt 用 `CUT 1:` 敘事，也不是六段式 |
| 11 | 官方範例全程不用否定禁止句 | VERIFIED（範例） | REF:310–339 沒有否定禁止句 |
| 12 | 否定句「無效」／模型不支援 negative prompt | **部分** | H3R:191 權重是 CFG-distilled。這支持「沒有 negative prompt 輸入」；**「prompt 裡的否定句無效」官方沒有寫**（NOT_FOUND） |
| 13 | 開源版不含 H3-Context-IR，官方建議自行依指南寫 | VERIFIED | H3R:90、104、180 |
| 14 | 參考音訊限制 | VERIFIED（研究未提細節） | H3R:85：最多 3 段，每段 2–15 秒，合計 ≤15 秒。**我們的 Luca 參考音 14.4 秒＋Alberto 參考音若同時使用，合計超過 15 秒**（見報告） |
| 15 | 「參考音只用 4 秒，否則開頭 0.5 秒亂語」 | 非官方 | `issues/hf_MiniMax-H3_discussion_76.md:100`，社群使用者留言，非官方成員；研究未提 |
| 16 | 幀數 17k+5、24 fps、輸出 4–15 秒 | VERIFIED | `nodes_minimax_h3.py:118–122`；t2v 範本 Math 節點；H3R:73、76。注意：官方標示最短 4 秒，73 幀（3.04 秒）低於此值（H3-2 實測可渲染） |
| 17 | API `/prompt` 要用點號扁平鍵名 `ref_audios.ref_audio_0` | VERIFIED | `issues/comfyui_15667.md:302–317`（原回報者撤回時說明） |
| 18 | 「傳巢狀物件會**靜默丟棄**且不報錯」（#15667 是 bug） | **部分／需更正** | #15667 已關閉，回報者承認不是 ComfyUI bug，是自己鍵名寫錯；寫錯鍵名會被忽略這點成立 |
| 19 | H3 目前送出的 api_prompt 是否扁平鍵名 | VERIFIED：是 | H3 快照 api_prompt 為 `ref_audios.ref_audio_0`／`_1`；`backend/src/h3_studio/workflows/injector.py:511` |
| 20 | audio_context_length 要 3 的倍數、社群推薦 18 | VERIFIED（節點作者建議，非 MiniMax 官方） | MCR:322–332。H3 目前用 22（非 3 的倍數） |
| 21 | 音訊 latent 40 Hz | VERIFIED | H3R:147 |
| 22 | scheduler 建議 | NOT_FOUND（官方文字）；研究未提 | 官方範本實際值：`res_multistep`＋`simple`、20 步。discussion 76 有使用者用 50 步（非官方） |
| 23 | SageAttention 影響人聲 | NOT_FOUND | MCR:425 只說 sage 這類 dense attention 在續接上不需額外處理；discussion 76 開頭者沒用 Sage 仍有亂語。H3R:158 說原生 sparse attention 未隨開源版提供 |
| 24 | Turbo LoRA 影響音質 | VERIFIED（節點作者經驗） | MCR:935–941。H3 目前 turbo 關閉 |
| 25 | `<d>` 之外的敘述在長空白區會被朗讀 | NOT_FOUND（官方）| 本機 H3-2 C1 曾觀察到尾句被唸出；H3-2b C6e 沒有支持「時間軸敘述被唸出」 |
| 26 | #16155：參考音訊是亂語／時間錯亂的觸發因素 | 非官方、未定案 | issue 仍 open；留言者觀察拿掉參考音訊就正常，另有人加 `closed mouth` 部分改善但不穩定 |
| 27 | 社群：缺 overall_soundscape、`<d>` 內缺句號、不用 silently 會造成碎念 | 非官方；研究未提 | discussion 76 留言（`hf_…:83–100` 附近）。compiler_v3 會保留 soundscape 並確保 `<d>` 內以標點結尾 |
| 28 | 任務要求：S 編號依 episode 固定角色順序，不依開口順序 | CONTRADICTED（與官方寫法不同，依任務要求採固定順序） | ref-en.txt L278：`(Sx)` 依目標影片中實際發聲事件的順序指派一次。compiler_v3 依任務採 roster 順序；V3（Alberto 以 S2 先開口）8/8 通過，但這不代表官方建議的寫法 |
