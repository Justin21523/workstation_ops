# H3 語意覆蓋對照表（H3-3b 改合約的依據）

現行檢查在 `backend/src/h3_studio/planning/h3_prompt_semantic_coverage.py::evaluate_h3_prompt_semantic_coverage`。多數是「ClipSpec 原文必須逐字出現在 prompt」或「某句固定英文必須存在」。v3 會改寫自由文字、丟掉規劃散文與否定句，所以**這些原文比對必然不過**，H3-3b 必須改成：先在 ClipSpec 層驗證權威資料存在且正確，再用 v3 的**編譯紀錄**（每一筆保留／改寫／丟棄）與結構比對確認投影。

狀態：✅ v3 已表達且可機器驗證；◐ 有表達但不是逐字，需靠編譯紀錄；✖ v3 沒有表達（需要決定）。

| Obligation | 現行檢查 | v3 的表達形式 | H3-3b 在 ClipSpec 層的驗證 | 狀態 |
|---|---|---|---|---|
| PRESENT_SUBJECTS | `<Subject subject_index>` 在 subject_definitions | `<Subject k>`，k＝episode 角色順序（不是 `subject_index`） | present_subject_keys ⊆ roster；ref_images 清單＝出場角色。空景：兩者皆空 | ◐ 需改用 roster 對應 |
| CANONICAL_ENTRY_STATE | CONTINUE 時來源須為 APPROVED_CANONICAL | 不寫進 prompt（畫面由 22 幀 context 承接） | 保留對 story packet 來源的檢查，移除「文字出現在 prompt」 | ✖ |
| PREVIOUS_APPROVED_ENDING | 上一段結尾原文出現 | 不寫 | 同上；若要寫，改成一句正面的開場狀態 | ✖ |
| SCHEDULED_DRAMATIC_OBJECTIVE | `purpose`、`story_intent` 逐字出現 | 刻意不寫（規劃散文） | 只驗欄位非空、對得上 beat；改為 NOT_PROMPT_BOUND | ✖（刻意） |
| ACTIONS_PERFORMANCE | `spec.actions` 逐字 | 去掉說話動詞與否定後的動作句 | 紀錄中 `actions` 至少保留一句；丟棄句列出原因供審 | ◐ |
| CAMERA_FRAMING | `spec.camera` 或 director_prose 逐字 | 景別句＋官方運鏡用語句 | 從 `camera`／`shot_intent.camera_movement` 對到官方詞彙表；比對詞彙而非原文 | ◐ 景別以外的構圖描述會遺失 |
| DIRECTOR_SCENE_PLAN | 計畫各欄逐字 | 不寫 | ClipSpec 層驗證即可 | ✖（刻意） |
| DIRECTOR_SHOT_PURPOSE | Shot purpose 句 | 不寫 | 同上 | ✖（刻意） |
| DIRECTOR_SHOT_INTENT | 景別／運鏡語句 | 併入 CAMERA_FRAMING | camera_movement → 詞彙 | ◐ |
| DIRECTOR_SPATIAL_BLOCKING | blocking 欄位出現 | 左右站位句（目前取自 roster 預設） | **應改成讀 `spatial_blocking.horizontal_zone`**；v3 原型尚未讀 | ✖ 待補 |
| DIRECTOR_TRANSITION_INTENT | 固定片語 | 單一連續鏡頭；有 "cut to" 只記警告 | 結構檢查 `[Shot N]` 數量與切鏡要求 | ◐ |
| DIALOGUE_EXACT_SEGMENT | `<d>[lang] text</d>` 逐字 | 相同（缺句末標點時補 `.`） | 沿用，容許補標點 | ✅ |
| DIALOGUE_ORDER | `<d>` 順序 | 相同 | 沿用 | ✅ |
| SPEAKER_DIALOGUE_ASSOCIATION | `<d>` 前 200 字有該 `<Subject subject_index>` | `<Subject k> (Sk) … <Audio k>, <d>` | 改用 roster k | ◐ 需改對應 |
| SPEAKER_VOICE_MOUTH_IDENTITY | `(Sx)` 依**開口順序**（`build_h3_speaker_token_map`） | `(Sk)` 依 **roster 順序** | token map 改為 roster；`<Audio k>`＝`ref_audio_{k-1}` 一一比對 | ◐ 規則改變 |
| LISTENER_MOUTH_BEHAVIOR | 固定片語 "keeps their lips fully closed" | "…listens with lips gently closed and a small attentive reaction…" | 結構：每個 `<d>` 後有聆聽者正面描述 | ◐ |
| SPEAKER_HANDOFF_SEMANTIC | 固定片語 "the previous speaker's mouth closes" | 每句後 "closes his lips" | 結構：每個 `</d>` 後緊接該說話者閉口句 | ✅ |
| NO_DIALOGUE_SILENCE_CONTRACT | 無 `<d>`／`<Audio>` | 相同，另寫 "lips gently closed"；不掛參考音 | 沿用 | ✅ |
| INTENTIONAL_VOCAL_EVENTS | 事件文字在 soundscape | **未實作**（現有 32 個 clip 都沒有） | 需補：事件寫進 soundscape／敘事 | ✖ 待補 |
| INTENTIONAL_VOCAL_EVENT_OWNER_BINDING | 事件綁定角色 | 未實作 | 需補 | ✖ 待補 |
| ENVIRONMENT_TEMPORAL_AUTHORITY | env 各值逐字在 detailed | 只寫 location、lighting_phase | 其餘（模式、id）移出 prompt 檢查 | ◐ |
| CONTINUITY_ENDING_STATE | `ending_state` 逐字 | 改寫後的結束狀態句＋"at rest with mouths closed" | 紀錄中 ending_state 保留情形；全被丟棄要擋 | ◐ |
| EXPECTED_ENDING_HANDOFF | 同上 | 同上 | 同上 | ◐ |
| CONTINUITY_AUTHORED_INSTRUCTION | `continuity` 逐字在 retention | 清理後的句子寫在 `[Shot 1]` 敘事 | 改檢查位置；常整句被當規劃散文丟棄 | ◐ |
| AMBIENCE_FOLEY | `spec.audio` 逐字在 soundscape | 去掉否定與規劃語句後的 `audio` | 紀錄中至少保留一句 | ◐ |
| MUSIC_INTENT | N/A | `non_diegetic_music: N/A` | 沿用 | ✅ |
| REFERENCE_VOICE_ROLES | reference／voice authority valid | `<Audio k>: reference - …` | 沿用權威檢查＋k 對應 | ✅ |
| DIALOGUE_TURN_DELIVERY | `_delivery_prefix` 括號句 | 副詞片語（quickly and urgently／slowly and deliberately） | delivery_intent → 詞彙表；`delivery[]`、`speech_rate` **未實作** | ◐ |
| DIALOGUE_PERFORMANCE_DIRECTION | performance 欄位逐字 | **未實作**（subtext、body_action、listener_behavior） | 需決定哪些進 prompt | ✖ 待補 |
| DIALOGUE_INTERRUPTION_SEMANTICS | 固定片語 | **未實作**（官方用 `<cutoff>`） | 需補 | ✖ 待補 |
| ARC_SEGMENT.*（7 項） | arc 欄位投影 | 未實作 | ClipSpec／arc 層驗證 | ✖ 待決定 |

另外：`production/contract.py` 的 `PROMPT_RUNTIME_PARITY` 需比對 v3 prompt 的雜湊；SHADOW_ORIGIN 需改成用 v3 重新編譯比對；`RUNTIME_BUDGET` 要接受每段不同幀數。
