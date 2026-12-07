# E2E-1 電影鏡頭規劃 `q6` 0 渲染乾跑報告

- **Episode ID**: `2a21c45e-6756-4245-8c51-ba69de5d4229`（已封存、`dry_run=True`、`0` 次渲染）
- **耗時**：`93.98s`｜展開片段數：**`21`**｜驗證問題：`[]`
- **Discord 外洩增量**：`0`

## 鏡頭多樣性統計
- **景別 (`shot_size`, 6 種)**：`{'wide': 2, 'medium': 5, 'medium_close_up': 7, 'over_the_shoulder': 2, 'close_up': 3, 'medium_wide': 2}`
- **角度 (`camera_angle`, 4 種)**：`{'eye_level': 15, 'low_angle': 2, 'high_angle': 1, 'over_the_shoulder': 3}`
- **運鏡 (`camera_movement`, 9 種)**：`{'gentle_handheld': 3, 'push_in': 6, 'static': 3, 'pan_right': 2, 'tilt_down': 1, 'pull_out': 1, 'tracking': 1, 'orbit_left': 3, 'tilt_up': 1}`
- **跨場轉場設定**：`[{'clip_index': 1, 'scene_id': 'rocky_cove_sunset', 'transition_mode': 'NEW_SCENE_REESTABLISH', 'transition_style': 'fade_black'}, {'clip_index': 10, 'scene_id': 'marta_farmhouse_kitchen', 'transition_mode': 'NEW_SCENE_REESTABLISH', 'transition_style': 'dissolve'}]`

## 逐鏡明細
| Clip | Scene | Role | Size | Angle | Movement | Transition | Camera Prose |
|---:|---|---|---|---|---|---|---|
| 1 | `rocky_cove_sunset` | `START` | `wide` | `eye_level` | `gentle_handheld` | `fade_black` | wide shot at eye level with a gentle handheld movement. |
| 2 | `rocky_cove_sunset` | `SPEAKER_FIX` | `medium` | `eye_level` | `push_in` | `same_scene` | medium shot at eye level with a push in movement. |
| 3 | `rocky_cove_sunset` | `SPEAKER_FIX` | `medium_close_up` | `eye_level` | `static` | `same_scene` | medium_close_up at eye level with a static hold (medium close up). |
| 4 | `rocky_cove_sunset` | `SPEAKER_FIX` | `over_the_shoulder` | `eye_level` | `pan_right` | `same_scene` | over_the_shoulder from Luca's perspective with a pan_right movement (over the shoulder, pan right). |
| 5 | `rocky_cove_sunset` | `SPEAKER_FIX` | `close_up` | `low_angle` | `tilt_down` | `same_scene` | close_up at low angle with a tilt_down movement (close up, tilt down). |
| 6 | `rocky_cove_sunset` | `SPEAKER_FIX` | `medium_close_up` | `eye_level` | `push_in` | `same_scene` | medium_close_up at eye level with a push_in movement (medium close up, push in). |
| 7 | `rocky_cove_sunset` | `SPEAKER_FIX` | `medium_wide` | `high_angle` | `pull_out` | `same_scene` | medium_wide at high angle with a pull_out movement (medium wide, pull out). |
| 8 | `rocky_cove_sunset` | `SPEAKER_FIX` | `medium` | `eye_level` | `tracking` | `same_scene` | medium at eye level with a tracking movement. |
| 9 | `rocky_cove_sunset` | `SPEAKER_FIX` | `wide` | `eye_level` | `pan_right` | `same_scene` | wide at eye level with a pan_right movement (pan right). |
| 10 | `marta_farmhouse_kitchen` | `START` | `medium_wide` | `eye_level` | `gentle_handheld` | `dissolve` | medium_wide at eye level with a gentle handheld movement (medium wide). |
| 11 | `marta_farmhouse_kitchen` | `SPEAKER_FIX` | `medium` | `eye_level` | `push_in` | `same_scene` | medium at eye level with a push_in movement (push in). |
| 12 | `marta_farmhouse_kitchen` | `SPEAKER_FIX` | `over_the_shoulder` | `eye_level` | `static` | `same_scene` | over_the_shoulder from Marta's perspective with a static hold (over the shoulder). |
| 13 | `marta_farmhouse_kitchen` | `SPEAKER_FIX` | `medium_close_up` | `over_the_shoulder` | `orbit_left` | `same_scene` | Medium Close Up, over the shoulder, camera orbit left. |
| 14 | `marta_farmhouse_kitchen` | `SPEAKER_FIX` | `medium_close_up` | `eye_level` | `push_in` | `same_scene` | medium_close_up at eye level with a push_in movement (medium close up, push in). |
| 15 | `marta_farmhouse_kitchen` | `SPEAKER_FIX` | `close_up` | `eye_level` | `static` | `same_scene` | close_up at eye level with a static hold (close up). |
| 16 | `marta_farmhouse_kitchen` | `SPEAKER_FIX` | `medium_close_up` | `over_the_shoulder` | `orbit_left` | `same_scene` | Medium Close Up, over the shoulder, camera orbit left. |
| 17 | `marta_farmhouse_kitchen` | `SPEAKER_FIX` | `medium` | `low_angle` | `tilt_up` | `same_scene` | medium at low angle with a tilt_up movement (tilt up). |
| 18 | `marta_farmhouse_kitchen` | `SPEAKER_FIX` | `medium_close_up` | `over_the_shoulder` | `orbit_left` | `same_scene` | Medium Close Up, over the shoulder, camera orbit left. |
| 19 | `marta_farmhouse_kitchen` | `SPEAKER_FIX` | `medium_close_up` | `eye_level` | `gentle_handheld` | `same_scene` | medium_close_up at eye level with a gentle handheld movement (medium close up). |
| 20 | `marta_farmhouse_kitchen` | `SPEAKER_FIX` | `medium` | `eye_level` | `push_in` | `same_scene` | medium at eye level with a push_in movement (push in). |
| 21 | `marta_farmhouse_kitchen` | `SPEAKER_FIX` | `close_up` | `eye_level` | `push_in` | `same_scene` | close_up at eye level with a push_in movement (close up, push in). |
