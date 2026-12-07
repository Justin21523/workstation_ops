# H3-2b 報告：H3-3 設計前的補充實驗

日期：2026-12-03。直接送 ComfyUI，未改 H3 程式、未寫 H3 資料庫（candidates 前後皆 137 筆）。渲染 96 次（上限 140），每組前檢查：OOM 0、MemAvailable 最低 36 GiB、H3 health ok。

## 一、結論

1. **C6 的效果拆不出單一元兇。** 五個單一改動沒有一個達到「有效」門檻（≥4/8 FAIL→PASS）；最好的是移除規劃散文（C6b，2 筆）。C6c／C6d／C6a 幾乎完全無效。
2. **「收尾禁止句」不是解方。** 只換收尾段是 0/8；C6e 把禁止句拿掉仍是 7/8。
3. **「時間軸敘述會被念出來」假說沒有得到支持：** C6e（拿掉敘述）與 C6（保留短敘述）同為 7/8。
4. **更正 H3-2 的主因說法：** 長尾段空檔不是亂語的充分條件。C6／C6e 尾段約 3.7 秒仍 7/8 乾淨，S2 C7s 尾段中位 2.5 秒 8/8 乾淨。較準確的說法是「長空檔＋H3 原 prompt 寫法」一起造成；縮短片長或改寫 prompt 任一都能大幅壓低。
5. **依台詞決定片長的 C6 寫法（C7s）在新情境 24/24 PASS**（S2、S3、S4）。雙說話者 START 的原寫法只有 2/8 PASS，是這次看到最差的新情境。
6. **無台詞 START 兩種寫法都沒有冒出語音（各 8/8）**，但 C6 風格讓人物出現在「應該沒有人」的畫面（見第五節）。

## 二、黃金樣本（Justin 手動渲染）

掃描 ComfyUI output（1464 支 mp4）與 6TB 未壓縮影片（4229 支），未解壓任何封存檔；16 支讀不到。帶 H3 metadata 的不重複影片 124 支：**ComfyUI UI 手動送出（有 `workflow` 標籤）9 支**、API／App 送出 115 支。`comfyui-next/output` 不存在或沒有 H3 影片。`h3_prod` 另外查過（1 支，API 送出）。

| 檔案 | 判定 | 亂語(多出>8字) | 多出字 | CER | 片長 s | 模式 | prompt 字數 | 官方 Timeline:[X-Y] | 時間段標記數 | 台詞詞數 | 發聲佔比(ASR) | 尾段空檔 s | 參考音 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| clip_01_start #001 | PASS | 否 | 0 | 0.0 | 5.17 | START | 8043 | 無 | 9 | 6 | 62% | 0.55 | 2 |
| clip_02_continue #001 | WARN | 否 | 0 | 0.244 | 4.25 | CONTINUE | 5329 | 無 | 9 | 14 | 75% | 0.41 | 2 |
| clip_02_continue #002 | WARN | 否 | 0 | 0.28 | 4.25 | CONTINUE | 5427 | 無 | 9 | 11 | 92% | 0.33 | 2 |
| H3_R2V_Universal_Hub_16GB #004 | FAIL | 否 | 5 | 0.593 | 15.08 | START | 3387 | 無 | 5 | 34 | 87% | 1.6 | 2 |
| H3_R2V_Universal_Hub_16GB #002 | PASS | 否 | 0 | 0.0 | 5.17 | START | 2681 | 無 | 3 | 13 | 62% | 1.57 | 2 |
| H3_R2V_Universal_Hub_16GB #001 | PASS | 否 | 0 | 0.0 | 5.17 | START | 2681 | 無 | 3 | 13 | 73% | 0.59 | 1 |
| H3_08_I2V_FirstLast_Standard_16GB #001 | PASS | 否 | 0 | 0.015 | 15.08 | START | 3469 | 無 | 3 | 57 | 82% | 0.2 | 0 |
| H3_07_I2V_LastFrame_Standard_16GB #001 | WARN | 否 | 0 | 0.395 | 5.17 | START | 2826 | 無 | 3 | 38 | 77% | 0.85 | 0 |
| H3_R2V_Universal_Hub_16GB #003 | FAIL | 否 | 0 | 0.439 | 15.08 | START | 2942 | 無 | 5 | 46 | 84% | 1.54 | 2 |

- **亂語率 0/9。** 全部沒有多出台詞。
- WARN／FAIL 的 4 支問題是**漏字或唸錯**（台詞量太多：15 秒或 5 秒塞太多句、CONTINUE 4.25 秒塞四句），不是亂語。
- 這 9 支都沒有官方 `Timeline:` 格式，prompt 很長（最長 8043 字）也能乾淨。乾淨樣本的尾段空檔 0.2～1.6 秒。
- 樣本少、角色與場景各異，只能當線索，不是對照實驗。

## 三、C6 子因素（EP7 clip1，s8 八個 seed，片長 5.17 秒）

| 條件 | 改動 | PASS/WARN/FAIL | 亂語支數 | 平均多出字 | 同 seed FAIL→PASS | PASS→FAIL |
|---|---|---|---|---|---|---|
| C0（H3-2 基線） | — | 1/0/7 | 7/8 | 48.4 | — | — |
| C6a | 只改時間軸格式（Timeline: + [Xs-Ys]，句子與分段不動） | 1/0/7 | 7/8 | 50.1 | 0 | 0 |
| C6b | 只移除規劃散文 | 3/0/5 | 5/8 | 32.8 | 2 | 0 |
| C6c | 只換收尾段 | 0/0/8 | 8/8 | 56.6 | 0 | 1 |
| C6d | 只改段落標題（integrated_multimodal_description） | 0/0/8 | 8/8 | 57.6 | 0 | 1 |
| C6e | C6，時間軸只寫台詞與環境音／靜默 | 7/0/1 | 1/8 | 6.8 | 6 | 0 |
| C6（H3-2 完整版） | 以上多處一起改 | 7/0/1 | 1/8 | 6.6 | 6 | 0 |

操作定義：C6b 移除 `Dramatic objective` 行、`Shot purpose`、`Director guidance` 起到 `scene continuity mode` 為止（含授權結尾狀態）；風格句、鏡頭句、說話規則保留。

## 四、情境覆蓋（各 8 個新 seed）

| 情境 | 片長 s | PASS/WARN/FAIL | 亂語支數 | 平均多出字 | 同 seed FAIL→PASS | 渲染秒(中位) |
|---|---|---|---|---|---|---|
| S1 無台詞 · C0 | 5.17 | 8/0/0 | 0/8 | 0.0 | — | 84.1 |
| S1 無台詞 · C6 風格 | 5.17 | 8/0/0 | 0/8 | 0.0 | 0 | 81.1 |
| S2 長單句 14 詞 · C0 | 5.17 | 7/1/0 | 1/8 | 2.8 | — | 90.2 |
| S2 · C7s | 5.88 | 8/0/0 | 0/8 | 0.0 | 0 | 102.1 |
| S3 雙說話者三句 · C0 | 5.17 | 2/1/5 | 5/8 | 17.0 | — | 102.2 |
| S3 · C7s | 3.75 | 8/0/0 | 0/8 | 0.0 | 5 | 78.1 |
| S4 兩句＋停頓 · C7s | 5.17 | 8/0/0 | 0/8 | 0.0 | — | 90.1 |

- S1：判定用 VAD 過濾後的轉寫。**不經 VAD 的原始轉寫 16 支全是「Thank you for watching.」之類的 Whisper 靜音幻聽**（紀錄在 `evidence/s1_raw.json`），所以我改了 `h3-dialogue-qc` 的空預期判定（備份 `.bak_h3_2b`）。VAD 也可能漏掉很小聲的人聲，建議抽聽。
- S3 C0 的多餘話語插在「Yeah.」與「Promise?」附近，6 支非 PASS。
- S3 逐句：C7s 8/8 三句完整、順序正確。
- S4：8/8 兩句完整、停頓處沒有冒話。**但要求 1 秒的停頓，實際只有 0.32～0.46 秒**（ASR 詞時間，精度約 0.1～0.2 秒）。
- C7s 片長算法（本次用每詞 0.32 秒＋1.2 秒、取最近合法幀數）**高估長句**：14 詞約 3.1 秒就講完（約 0.22 秒／詞）。

## 五、台詞以外的品質（只量測、不修正）

### 音色與說話者
模型：本機 speechbrain ECAPA（`pyannote/embedding` 本機沒有、也沒有 HF token），獨立 venv、CPU。校準：Luca 參考音前後半 0.761、Alberto 前後半 0.618、兩人互比 0.248。

| 來源 | 組 | 條件 | 句 | 應為 | 台詞 | 平均秒 | 對本人 | 本人最低 | 對另一人 | 較接近本人 |
|---|---|---|---|---|---|---|---|---|---|---|
| h3_2 | ep1 | C0 | 1 | alberto | Really? | 0.35 | 0.409 | 0.371 | 0.046 | 4/4 |
| h3_2 | ep1 | C0 | 2 | luca | Yeah. | 0.67 | 0.142 | 0.127 | 0.041 | 4/4 |
| h3_2 | ep1 | C0 | 3 | alberto | Promise? | 0.67 | 0.181 | 0.019 | -0.04 | 4/4 |
| h3_2 | ep6 | C0 | 1 | luca | I finally saw it myself. | 1.4 | 0.541 | 0.476 | 0.195 | 4/4 |
| h3_2 | ep6 | C7 | 1 | luca | I finally saw it myself. | 1.47 | 0.587 | 0.541 | 0.127 | 4/4 |
| h3_2 | hold8 | C0 | 1 | luca | I finally saw it myself. | 1.32 | 0.585 | 0.514 | 0.186 | 8/8 |
| h3_2 | hold8 | C7 | 1 | luca | I finally saw it myself. | 1.48 | 0.613 | 0.531 | 0.129 | 8/8 |
| h3_2 | s8 | C0 | 1 | luca | I finally saw it myself. | 1.43 | 0.617 | 0.536 | 0.194 | 8/8 |
| h3_2 | s8 | C6 | 1 | luca | I finally saw it myself. | 1.52 | 0.566 | 0.524 | 0.122 | 8/8 |
| h3_2b | S2 | C0 | 1 | luca | I used to think the world ende | 3.83 | 0.735 | 0.699 | 0.176 | 8/8 |
| h3_2b | S2 | C7s | 1 | luca | I used to think the world ende | 3.39 | 0.734 | 0.693 | 0.186 | 8/8 |
| h3_2b | S3 | C0 | 1 | alberto | Really? | 0.79 | 0.304 | 0.232 | 0.103 | 8/8 |
| h3_2b | S3 | C0 | 2 | luca | Yeah. | 0.55 | 0.128 | 0.016 | 0.132 | 3/8 |
| h3_2b | S3 | C0 | 3 | alberto | Promise? | 0.69 | 0.191 | 0.091 | 0.004 | 8/8 |
| h3_2b | S3 | C7s | 1 | alberto | Really? | 0.88 | 0.276 | 0.031 | 0.116 | 6/8 |
| h3_2b | S3 | C7s | 2 | luca | Yeah. | 0.73 | 0.106 | -0.033 | 0.129 | 4/8 |
| h3_2b | S3 | C7s | 3 | alberto | Promise? | 0.8 | 0.274 | 0.161 | 0.098 | 7/8 |
| h3_2b | S4 | C7s | 1 | luca | I finally saw it myself. | 1.95 | 0.613 | 0.544 | 0.157 | 8/8 |
| h3_2b | S4 | C7s | 2 | luca | And it was huge. | 2.23 | 0.353 | 0.24 | 0.126 | 8/8 |

- **1.3 秒以上的 Luca 台詞**：各組平均相似度 0.35～0.74，全部較接近 Luca。C6／C7 與 C0 相差約 0.05 以內。
- **1 秒以下的片段（Really?／Yeah.／Promise?）不可靠**，數值普遍很低。S3 的「Yeah.」只有 3/8（C0）、4/8（C7s）較接近 Luca，**既不能判定搞錯、也不能判定正確**，需要人耳。
- S4 第二句「And it was huge.」相似度 0.35，明顯低於第一句 0.61（仍是 8/8 較接近 Luca）。

亂語段本身的音色（單一說話者片段的亂語就是用 Luca 的聲音講的）：

| 來源 | 組 | 條件 | 支數 | 亂語段對 Luca | 對 Alberto |
|---|---|---|---|---|---|
| h3_2 | ep6 | C0 | 2 | 0.619 | 0.136 |
| h3_2 | hold8 | C0 | 7 | 0.68 | 0.153 |
| h3_2 | s8 | C0 | 7 | 0.66 | 0.167 |
| h3_2 | s8 | C6 | 1 | 0.647 | 0.147 |
| h3_2b | S2 | C0 | 1 | 0.526 | 0.182 |
| h3_2b | S3 | C0 | 6 | 0.274 | 0.208 |

### 畫面（我目視抽查，不是全部、也不是量化）
- **C7 改寫會改變同 seed 的構圖與光線**：比較圖中 C7 常多出欄杆、光線變成明亮白天（C6 風格拿掉了風格句與延續描述，又加了「harbor rail」）。
- **無台詞片：C6 風格 5/8 出現人物，原寫法 1/8。** 原寫法有「No characters are visible」與黃昏光線描述，改寫時一併丟掉了。
- **嘴型歸屬**：holdout seed 4 的 C0 片段中，台詞是 Luca 的，但畫面是 Alberto 在張嘴。S3 C7s 有幾支在 Luca 的「Yeah.」時段抽到的畫面是 Alberto 張嘴。6 格截圖不足以定論，請看影片。

截圖總表：`workstation_ops/h3_2b/sheets/sheet_*.jpg`（每組一張）與 `compare_C0_vs_C7_hold8_s1～s4.jpg`。

## 六、對 H3-3 編譯器與合約的具體要求

編譯器：
1. **整組改寫，不要只修一句**：單一改動都無效。以驗證過的整份 C6 結構為範本（移除規劃散文＋短段 `Timeline:`）。
2. 規劃用散文（Dramatic objective、Director guidance、Shot purpose、continuity mode）不進 H3 prompt。
3. **但畫面需要的資訊要保留**：風格／光線句、鏡位、延續狀態、「沒有人物」這類結尾狀態。「精簡且保留這些」的版本**本次沒有測**，H3-3 定稿前必須在副本上重驗亂語率。
4. 片長＝最後一句結束＋收尾，取 17k+5；估時用約 0.22～0.27 秒／詞，並保留下限餘裕（S3 尾段中位 0.6 秒仍 8/8）。長句會超過 5.17 秒（本次 5.88 秒可渲染）。
5. 無台詞片沿用原寫法即可（沒有語音問題，改寫反而多出人物）。
6. 雙說話者：`<Subject n> (Sn) <Audio n>` 與 `ref_audio_{n-1}` 一一對應（本次依指示讓 Luca=S1、Alberto=S2；現行 H3 是依開口順序編號，兩者要擇一定案並一致）。
7. 需要精確停頓時，prompt 時間軸不可靠（1 秒變 0.3～0.5 秒），要靠後製或拆段。

合約與流程：

8. `clip_duration` 需要注入器（節點 132），合約要接受每段不同幀數；`RUNTIME_BUDGET`、assembly、CONTINUE 的 22 幀扣除不可再假設 5.17 秒。
9. 凍結 prompt 的 reroll 需要「重新編譯」流程；`SHADOW_ORIGIN` 對新 prompt 是否通過仍**未測**。
10. 驗收：ASR QC 之外，雙說話者片段需人工確認說話者與嘴型；短於 1 秒的台詞不要用 speaker embedding 當門檻。無台詞片的 ASR 判定必須開 VAD。

## 七、限制
- 每條件 8 筆；情境各只有一組台詞；C6b 的 3/8 與基線 1/8 差距在小樣本下不能視為確定效果。
- C6e 只和 C6 比，沒有在其他寫法上單獨測「拿掉時間軸敘述」。
- S1～S4 的 C0 是我依 H3 現行寫法手工改寫（S1 用真實的 EP11 clip1 prompt），不是由 H3 編譯器產生。
- 音色、畫面都只量測與抽查；嘴型沒有自動量測。

## 附錄：乾淨黃金樣本的完整 prompt

### 乾淨樣本 1：`/mnt/c/ai_tools/comfyui/output/video/H3_LongForm_Ref2VA/clip_01_start_00001_.mp4`
片長 5.17 s、參考音 2 個、8043 字。

````text
GLOBAL REFERENCE DEFINITIONS:

<Picture 1> is the fixed visual identity reference for Luca.

<Picture 2> is the fixed visual identity reference for Alberto.

<Audio 1> is the fixed voice-timbre reference for Luca.

<Audio 2> is the fixed voice-timbre reference for Alberto.


SUBJECT DEFINITIONS:

<Subject 1> is LUCA,
and <Subject 1> must preserve the exact character identity,
face, hair, youthful proportions, clothing,
and recognizable visual appearance from <Picture 1>.

<Subject 2> is ALBERTO,
and <Subject 2> must preserve the exact character identity,
face, hair, youthful proportions, clothing,
and recognizable visual appearance from <Picture 2>.


PERMANENT SUBJECT-SPEAKER-AUDIO BINDING:

<Subject 1> = LUCA = speaker S1 = <Audio 1>.

<Subject 2> = ALBERTO = speaker S2 = <Audio 2>.

THIS MAPPING IS PERMANENT.

It must NEVER change during the clip.

S1 must never be visually assigned to Alberto.

S2 must never be visually assigned to Luca.

<Audio 1> must never be assigned to Alberto.

<Audio 2> must never be assigned to Luca.

Do NOT blend the two voices.

Do NOT exchange their mouths.

Do NOT assign one character's dialogue
to the other character's facial animation.

Do NOT invent a third speaker.


VOICE IDENTITY LOCK:

When <Subject 1> / S1 speaks,
use ONLY the fixed vocal identity from <Audio 1>.

When <Subject 2> / S2 speaks,
use ONLY the fixed vocal identity from <Audio 2>.

Emotional delivery may change.

BASE VOCAL TIMBRE MAY NOT CHANGE.

<Audio 1> and <Audio 2> are voice-timbre references only.

Do NOT copy the original spoken words
contained in either reference file.

Only speak the dialogue explicitly written below.


VISUAL SPEAKER LOCK:

Speech must be physically produced
ONLY by the character assigned to that speaker.

WHEN S1 / LUCA SPEAKS:

<Subject 1> physically articulates the dialogue on-screen.

Luca's lips,
jaw,
cheeks,
and facial muscles
perform the speech articulation.

During the entire S1 spoken line:

<Subject 2> / Alberto remains completely vocally silent.

Alberto's lips remain CLOSED.

Alberto's jaw does NOT articulate speech.

Alberto's mouth does NOT form syllables.

Alberto must NOT silently lip-sync Luca's dialogue.

Alberto may react ONLY through:

eyes,
eyebrows,
head movement,
posture,
and silent facial expression.


WHEN S2 / ALBERTO SPEAKS:

<Subject 2> physically articulates the dialogue on-screen.

Alberto's lips,
jaw,
cheeks,
and facial muscles
perform the speech articulation.

During the entire S2 spoken line:

<Subject 1> / Luca remains completely vocally silent.

Luca's lips remain CLOSED.

Luca's jaw does NOT articulate speech.

Luca's mouth does NOT form syllables.

Luca must NOT silently lip-sync Alberto's dialogue.

Luca may react ONLY through:

eyes,
eyebrows,
head movement,
posture,
and silent facial expression.


SPEAKER TURN TRANSITION RULE:

At every speaker change:

1. The current speaker FINISHES the line.
2. The current speaker's mouth CLOSES.
3. There is a short natural silent transition.
4. The next speaker becomes visually active.
5. ONLY THEN does the next speaker begin speaking.

Do NOT allow both mouths to articulate simultaneously.

Do NOT begin the next character's lip movement
before the previous speaker finishes.


STYLE:

High-fidelity 3D computer animation
in the visual style of the Pixar film Luca.

Warm Mediterranean late-afternoon lighting.

Preserve the visual identity
of Luca from <Picture 1>
and Alberto from <Picture 2>.

Natural Pixar-style facial animation,
expressive eyes,
warm friendship chemistry,
subtle youthful body movement,
and clean synchronized dialogue performance.


SCENE:

A simple quiet Portorosso rooftop hideout.

The homemade wooden Vespa stands between
or slightly beside Luca and Alberto.

No other characters.

No background speakers.

No crowd.

No music.

The purpose of this scene is
a controlled two-character speaker-assignment test.


CHARACTER SCREEN POSITION:

<Subject 1> / Luca remains on the LEFT side of the frame.

<Subject 2> / Alberto remains on the RIGHT side of the frame.

Do NOT swap their screen positions.

Both characters remain visible
for essentially the entire clip.


CAMERA:

ONE CONTINUOUS SHOT.

MEDIUM TWO-SHOT.

Approximately waist-up.

Both Luca and Alberto's faces
and mouths remain clearly readable.

No cuts.

No shot-reverse-shot.

No large camera movement.

A tiny natural reframe toward the CURRENT ACTIVE SPEAKER
is allowed,
but BOTH characters remain visible.

When Luca speaks,
Luca may subtly turn more toward Alberto
and become the visually active face.

When Alberto speaks,
Alberto may subtly turn more toward Luca
and become the visually active face.

Do NOT hide the listener.


ACTION AND DIALOGUE:

0.0s - 0.35s:

Both characters are silent.

Both mouths are CLOSED.

Luca looks suspiciously at the homemade Vespa.

Alberto looks extremely confident.

This short silent opening establishes
a clean mouth state.


0.35s - 1.20s:

ACTIVE SPEAKER:
<Subject 1> / LUCA / S1 / <Audio 1>.

Luca turns slightly toward Alberto
and PHYSICALLY SPEAKS ON-SCREEN:

<d>[English] You tightened it?</d>

Luca's mouth alone articulates every spoken syllable.

During Luca's entire line:

Alberto is SILENT.

Alberto's lips remain COMPLETELY CLOSED.

Alberto reacts only with his eyes
and a confident eyebrow raise.


1.20s - 1.40s:

SPEAKER HANDOFF.

Luca finishes speaking.

Luca's mouth CLOSES.

Both mouths are briefly closed.

Then Alberto becomes the active speaker.


1.40s - 2.10s:

ACTIVE SPEAKER:
<Subject 2> / ALBERTO / S2 / <Audio 2>.

Alberto PHYSICALLY SPEAKS ON-SCREEN:

<d>[English] Twice.</d>

Only Alberto's mouth articulates the word.

Luca remains completely silent.

Luca's lips remain CLOSED.

Luca reacts with a skeptical look only.


2.10s - 2.30s:

SPEAKER HANDOFF.

Alberto finishes.

Alberto's mouth CLOSES.

Both mouths are briefly closed.

Luca becomes active again.


2.30s - 3.00s:

ACTIVE SPEAKER:
<Subject 1> / LUCA / S1 / <Audio 1>.

Luca looks even more suspicious
and PHYSICALLY SPEAKS:

<d>[English] Twice?</d>

ONLY Luca articulates this dialogue.

Alberto remains silent
with lips completely closed.

Alberto may avoid Luca's gaze
using ONLY eye movement.


3.00s - 3.25s:

SPEAKER HANDOFF.

Luca finishes.

Luca's mouth CLOSES.

Both mouths are briefly silent and closed.

Alberto becomes active.


3.25s - 4.05s:

ACTIVE SPEAKER:
<Subject 2> / ALBERTO / S2 / <Audio 2>.

Alberto gives Luca
a tiny guilty smile
and PHYSICALLY SPEAKS:

<d>[English] Probably.</d>

ONLY Alberto's mouth articulates the dialogue.

Luca remains completely silent
with lips closed.

Luca reacts through eyes and eyebrows only.


4.05s - 5.0s:

NO MORE SPEECH.

BOTH CHARACTERS ARE SILENT.

Both mouths remain CLOSED.

Luca gives Alberto
an extremely unconvinced silent stare.

Alberto silently suppresses a grin.

Do NOT create laughter audio.

Do NOT create chuckling.

Do NOT create another vocalization.

The final approximately 0.9 seconds
must contain NO speech
and NO lip articulation.

This silent ending creates
a clean continuation handoff.


AUDIO:

Only two speaking voices exist:

S1 Luca = <Audio 1>
S2 Alberto = <Audio 2>

Exact spoken order:

S1 / Luca:
"You tightened it?"

S2 / Alberto:
"Twice."

S1 / Luca:
"Twice?"

S2 / Alberto:
"Probably."

No overlapping dialogue.

No audible laughter.

No third speaker.


CRITICAL VISUAL-SPEAKER TEST:

When Luca speaks:

ONLY LUCA'S MOUTH MOVES FOR SPEECH.

ALBERTO'S MOUTH REMAINS CLOSED.

When Alberto speaks:

ONLY ALBERTO'S MOUTH MOVES FOR SPEECH.

LUCA'S MOUTH REMAINS CLOSED.

Correct mapping:

<Subject 1>
=
LUCA
=
S1
=
<Audio 1>
=
LUCA'S PHYSICAL MOUTH ARTICULATION.

<Subject 2>
=
ALBERTO
=
S2
=
<Audio 2>
=
ALBERTO'S PHYSICAL MOUTH ARTICULATION.


ENDING STATE:

Luca:
LEFT,
silent,
mouth closed,
looking skeptically at Alberto.

Alberto:
RIGHT,
silent,
mouth closed,
small guilty smile.

Both characters:
completely silent.

Last spoken speaker:
ALBERTO / S2.

Final approximately 0.9 seconds:
NO SPEECH,
BOTH MOUTHS CLOSED.

Prepare for direct AV continuation.
````

### 乾淨樣本 2：`/mnt/c/ai_tools/comfyui/output/video/MiniMax_H3_Custom/H3_R2V_Universal_Hub_16GB_00002_.mp4`
片長 5.17 s、參考音 2 個、2681 字。

````text
**STYLE:**
High-fidelity 3D computer animation (Pixar *Luca* style). Golden hour lighting bathes the scene in warm amber and soft teal shadows. Textures are highly detailed and tactile: the woven cotton of Luca’s plaid shirt, the sun-kissed rubbery skin tones, and the creamy swirl of gelato. The aesthetic emphasizes emotional intimacy, consistent character identity, and cinematic warmth.

**SCENE:**
A secluded stone bench overlooking the Portorosso harbor. Two small paper cups of gelato rest on a rustic wooden crate between them. The background is softly blurred, keeping all visual weight on the boys' interaction.

**CHARACTER:**
**Luca:** Positioned center-left. Curly brown hair, oversized light plaid shirt, large expressive brown eyes. His posture starts slightly reserved but visibly softens as the scene progresses.
**Alberto:** Positioned center-right. Messy brown hair, faded yellow tank top, confident lean. His body language is open, playful, and grounded in brotherly familiarity.

**CAMERA LANGUAGE:**
**Medium Two-Shot** with strict, consistent framing to preserve AI identity tracking. The camera executes a slow, smooth **Dolly-In** (approx. 10% over 5s) to heighten intimacy. Focus remains locked on both faces with a shallow depth of field. Camera movement is minimal and stabilized to prevent generation warping.

**TIMELINE / PERFORMANCE DIRECTION:**

**0.0s - 1.5s:**
Alberto slides a gelato cup across the crate toward Luca with a playful smirk. Luca looks up from his lap, eyes widening slightly before a tentative, grateful smile breaks through.
**Alberto:** (Raspy, warm tone) "No maps, no plans. Just this."

**1.5s - 3.5s:**
Alberto leans in, gently nudging Luca’s shoulder. Luca’s shoulders drop as his tension melts; he laughs softly and reaches for his cup. Their eye contact is steady and trusting.
**Luca:** (Voice soft, slightly breathy, gaining ease) "You always know what to do, Alberto."

**3.5s - 5.0s:**
They clink their cups together in a quiet, natural toast. The camera holds steady as they both take a bite, bodies angled toward each other, sharing a comfortable, unspoken understanding. Final frame locks on their relaxed, synchronized chewing and warm eye contact.

**AUDIO:**
**Ambience:** Distant seagulls, gentle lapping of harbor water, faint summer breeze.
**Dialogue:** Alberto’s delivery is casual and confident. Luca’s delivery (matching reference voice timbre) starts hesitant but transitions to relaxed warmth. Lip movements are tightly synced to syllable pacing.
**Foley:** Soft scrape of paper cup on wood, gentle fabric rustle during the shoulder nudge, subtle "clink" of cups, natural breathing sounds between lines.
````

### 乾淨樣本 3：`/mnt/c/ai_tools/comfyui/output/video/MiniMax_H3_Custom/H3_R2V_Universal_Hub_16GB_00001_.mp4`
片長 5.17 s、參考音 1 個、2681 字。

````text
**STYLE:**
High-fidelity 3D computer animation (Pixar *Luca* style). Golden hour lighting bathes the scene in warm amber and soft teal shadows. Textures are highly detailed and tactile: the woven cotton of Luca’s plaid shirt, the sun-kissed rubbery skin tones, and the creamy swirl of gelato. The aesthetic emphasizes emotional intimacy, consistent character identity, and cinematic warmth.

**SCENE:**
A secluded stone bench overlooking the Portorosso harbor. Two small paper cups of gelato rest on a rustic wooden crate between them. The background is softly blurred, keeping all visual weight on the boys' interaction.

**CHARACTER:**
**Luca:** Positioned center-left. Curly brown hair, oversized light plaid shirt, large expressive brown eyes. His posture starts slightly reserved but visibly softens as the scene progresses.
**Alberto:** Positioned center-right. Messy brown hair, faded yellow tank top, confident lean. His body language is open, playful, and grounded in brotherly familiarity.

**CAMERA LANGUAGE:**
**Medium Two-Shot** with strict, consistent framing to preserve AI identity tracking. The camera executes a slow, smooth **Dolly-In** (approx. 10% over 5s) to heighten intimacy. Focus remains locked on both faces with a shallow depth of field. Camera movement is minimal and stabilized to prevent generation warping.

**TIMELINE / PERFORMANCE DIRECTION:**

**0.0s - 1.5s:**
Alberto slides a gelato cup across the crate toward Luca with a playful smirk. Luca looks up from his lap, eyes widening slightly before a tentative, grateful smile breaks through.
**Alberto:** (Raspy, warm tone) "No maps, no plans. Just this."

**1.5s - 3.5s:**
Alberto leans in, gently nudging Luca’s shoulder. Luca’s shoulders drop as his tension melts; he laughs softly and reaches for his cup. Their eye contact is steady and trusting.
**Luca:** (Voice soft, slightly breathy, gaining ease) "You always know what to do, Alberto."

**3.5s - 5.0s:**
They clink their cups together in a quiet, natural toast. The camera holds steady as they both take a bite, bodies angled toward each other, sharing a comfortable, unspoken understanding. Final frame locks on their relaxed, synchronized chewing and warm eye contact.

**AUDIO:**
**Ambience:** Distant seagulls, gentle lapping of harbor water, faint summer breeze.
**Dialogue:** Alberto’s delivery is casual and confident. Luca’s delivery (matching reference voice timbre) starts hesitant but transitions to relaxed warmth. Lip movements are tightly synced to syllable pacing.
**Foley:** Soft scrape of paper cup on wood, gentle fabric rustle during the shoulder nudge, subtle "clink" of cups, natural breathing sounds between lines.
````

### 乾淨樣本 4：`/mnt/c/ai_tools/comfyui/output/video/MiniMax_H3_Custom/H3_08_I2V_FirstLast_Standard_16GB_00001_.mp4`
片長 15.08 s、參考音 0 個、3469 字。

````text
**STYLE:**
High-fidelity 3D computer animation (Pixar *Luca* style). The lighting is warm and sun-drenched, evoking the Italian Riviera summer. The colors are vibrant: pastel yellows, teals, and warm terracotta. The textures are rich and tactile—the softness of Luca’s plaid shirt, the rough knit of Alberto’s tank top, and the slightly stylized, rubbery skin of the characters. The background features blurred details of Portorosso: stone pavement, wooden café chairs, and a teal door, creating a lively, lived-in atmosphere.

**SCENE:**
A sunlit piazza in Portorosso. The atmosphere is energetic but intimate, focused on the friendship dynamic between the two boys.

**CHARACTER:**
**Luca:** A shy, anxious sea monster (in human form) with curly brown hair, big expressive brown eyes, and a plaid short-sleeved shirt. He is hesitant and easily startled.
**Alberto:** A confident, reckless sea monster (in human form) with messy brown hair, green eyes, and a yellow tank top. He is the mentor figure, bold and smug.

**CAMERA LANGUAGE:**
The camera starts with a **Medium Two-Shot** to establish the dynamic (Alberto confident, Luca nervous). As Alberto speaks, the camera performs a slow **Push-In** towards Luca, emphasizing his internal struggle. For the final beat, the camera cuts to a **Close-Up** on Luca’s face (matching Image 2) to capture his sudden realization, with Alberto visible in the background (rack focus or deep focus) cheering him on.

**TIMELINE / PERFORMANCE DIRECTION:**

**0.0s - 5.0s:**
The shot opens with Alberto standing with his arms crossed, leaning back slightly with a smug, knowing grin (matching Image 1). Luca stands next to him, hands fidgeting, eyes wide with worry, looking at Alberto skeptically.
**Alberto:** (Confident, Italian accent) "You see, Luca? You just gotta tell that little voice in your head to shut up."
**Luca:** (Nervous, high-pitched) "But what if the voice doesn't want to shut up? What if it's... loud?"
**Camera Action:** Static medium shot. Alberto looks cool; Luca looks jittery.

**5.0s - 10.0s:**
Alberto uncrosses his arms and steps closer to Luca, putting a hand on his shoulder reassuringly but firmly. He points a finger to his own temple.
**Alberto:** "Then you yell louder! *Silenzio, Bruno!* That’s the secret."
**Luca:** (Blinking rapidly, processing the information) "Silenzio... Bruno?"
**Camera Action:** Camera tracks slightly as Alberto moves. Focus shifts slightly to Luca as he repeats the phrase.

**10.0s - 15.0s:**
Luca’s expression shifts from worry to sudden, wide-eyed shock/realization (matching Image 2). His mouth drops open slightly as the concept clicks. In the background, Alberto throws his hands up in excitement, grinning broadly.
**Luca:** (Gasping softly) "Oh! I think... I think I get it!"
**Alberto:** (Laughing, shouting) "See?! I told you! You’re a genius, Luca!"
**Camera Action:** **Cut to Close-Up** of Luca’s face. His eyes are huge, reflecting the sunlight. Alberto is visible in the background, blurred but clearly celebrating.

**AUDIO:**
**Ambience:** The distant sound of seagulls, a faint accordion melody playing in the background, and the clinking of coffee cups from the nearby café.
**Dialogue:** Alberto’s voice is raspy and energetic. Luca’s voice is soft and breathy.
**Foley:** The rustle of clothing as Alberto moves. The sound of bare feet shifting on the stone pavement. A subtle "ding" or magical chime sound effect when Luca has his realization.
````
