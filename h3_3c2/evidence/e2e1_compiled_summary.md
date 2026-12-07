# E2E-1 自由創作端到端乾跑摘要 (H3-3c-2 DryRun E2E1)

- 抽取並自動登錄為 `draft` 的場景數：`2`
- 規劃 Beat/Clip 數：`2` -> `r5-v3.4` 展開總 Clip 數：`18`（最大總幀數：`141` `<= 141`）
- 同場景 `5/5` 轉場：`16` 次；跨場景 `START` 轉場：`1` 次
- 驗證結果：`PASS=True`（`issues=[]`）

## 自動登錄場景 (`prompt_scenes`, `status=draft`)
| scene_id | status | location | time_of_day | lighting |
|---|---|---|---|---|
| `rocky_cove_sunset` | `draft` | Rocky cove breakwater. | sunset | warm orange and pink sunset light. |
| `martas_farmhouse_kitchen` | `draft` | Rustic farmhouse kitchen. | daytime | bright natural sunlight streaming through the window. |

## 展開後逐 Clip 編譯結果 (`r5-v3.4`)
| # | scene_id | role / ctx | speaker | frames | spoken `<d>` |
|---|---|---|---|---|---|
| 1 | `rocky_cove_sunset` | `START/0` | `s2` | 73 | Look! Under that rock! |
| 2 | `rocky_cove_sunset` | `SPEAKER_FIX/5` | `s1` | 124 | Whoa! Is it... treasure? A curse? A message from the Sirens?! |
| 3 | `rocky_cove_sunset` | `SPEAKER_FIX/5` | `s2` | 107 | Let me see! It's MY find! |
| 4 | `rocky_cove_sunset` | `SPEAKER_FIX/5` | `s1` | 107 | "Where three rocks meet the setting sun..." |
| 5 | `rocky_cove_sunset` | `SPEAKER_FIX/5` | `s2` | 107 | That's RIGHT HERE! We're standing on it! |
| 6 | `rocky_cove_sunset` | `SPEAKER_FIX/5` | `s1` | 107 | Alberto, stop! We need Marta! She knows everything! |
| 7 | `rocky_cove_sunset` | `SPEAKER_FIX/5` | `s2` | 90 | Race you there! |
| 8 | `martas_farmhouse_kitchen` | `START/0` | `s3` | 73 | Boys! What's all the commotion— |
| 9 | `martas_farmhouse_kitchen` | `SPEAKER_FIX/5` | `s2` | 107 | Marta! Marta! We found it! Look! |
| 10 | `martas_farmhouse_kitchen` | `SPEAKER_FIX/5` | `s1` | 90 | It's a map! |
| 11 | `martas_farmhouse_kitchen` | `SPEAKER_FIX/5` | `s1` | 141 | It says "where three rocks meet the setting sun" and we think it means— |
| 12 | `martas_farmhouse_kitchen` | `SPEAKER_FIX/5` | `s3` | 141 | The old cove... / I haven't seen that bottle since... Oh my. |
| 13 | `martas_farmhouse_kitchen` | `SPEAKER_FIX/5` | `s3` | 107 | Boys, do you know what you've found? |
| 14 | `martas_farmhouse_kitchen` | `SPEAKER_FIX/5` | `s1` | 90 | WHAT?! |
| 15 | `martas_farmhouse_kitchen` | `SPEAKER_FIX/5` | `s2` | 90 | WHAT?! |
| 16 | `martas_farmhouse_kitchen` | `SPEAKER_FIX/5` | `s3` | 124 | The legendary Map of Forgotten Places... and if that's real— |
| 17 | `martas_farmhouse_kitchen` | `SPEAKER_FIX/5` | `s2` | 90 | There's MORE like this?! |
| 18 | `martas_farmhouse_kitchen` | `SPEAKER_FIX/5` | `s3` | 107 | The whole island is full of them. |
