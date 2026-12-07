# E2E-2 髒格式壓力測試清洗前後對照表 (H3-3c-2 DryRun E2E2)

- 驗證結果：`PASS=True`（`issues=[]`，最大總幀數：`141` `<= 141`）
- 過濾之 Narrator 行數：`4`
- 抽離之非語言人聲 (`intentional_vocal_events`)：`['Alberto laughs', 'Alberto sighs']`
- 抽離之舞台指示／演技提示樣本：`[]`
- 同場景 `5/5` 轉場：`27` 次；跨場景 `START` 轉場：`1` 次

| 測試壓測項目 | 原始髒劇本寫法 | 清洗與分流後結果 | 狀態 |
|---|---|---|---|
| 句內括弧舞台指示 | `(whispers nervously, looking over his shoulder)` 等 | 從 `<d>` 徹底移除，分流至 `performance_intent` 與 `actions` | PASS |
| 約 50 字長獨白 | Alberto 兩段長獨白（~58–63 字） | `duration_split` 自動切分為多支 `<=141` content frames 片段，且未增減原字詞 | PASS |
| 非語言人聲標籤 | `*laughs*`, `*sighs*` | 從 `<d>` 移除，轉為 `intentional_vocal_events`: `['Alberto laughs', 'Alberto sighs']` | PASS |
| 義大利語台詞保留 | `Silenzio, Bruno!` | 完整保留於 `<d>[English] ... Silenzio, Bruno! ...</d>` | PASS |
| 第三人稱旁白隔離 | `NARRATOR:` 共 4 段 | 僅留於 `narration_notes`/audit，0 句進入 `<d>` | PASS |

## 展開與編譯後純淨台詞 (`<d>`)
- Clip 1 (s1 / START:0 / 73f): Are you absolutely sure about this?  [actions: Luca looks over his shoulder nervously. Alberto laughs and sighs. Alberto steps closer to Luca, his voice dropping to a serious tone. Alberto continues his monologue with intense emotion. Luca looks away softly. Alberto gestures dismissively at the mention of Bruno.]
- Clip 2 (s1 / SPEAKER_FIX:5 / 124f): Because I'm not feeling good about this at all.  [actions: Luca holds natural engagement with the others in the scene.]
- Clip 3 (s2 / SPEAKER_FIX:5 / 141f): For the last time, yes!  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 4 (s2 / SPEAKER_FIX:5 / 141f): The shipment arrives in twenty minutes.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 4 (s2 / SPEAKER_FIX:5 / 141f): You worry too much, my friend.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 5 (s1 / SPEAKER_FIX:5 / 124f): I worry because last time you were "sure" we ended up  [actions: Luca holds natural engagement with the others in the scene.]
- Clip 6 (s1 / SPEAKER_FIX:5 / 107f): in Bruno's basement for three days!  [actions: Luca holds natural engagement with the others in the scene.]
- Clip 7 (s2 / SPEAKER_FIX:5 / 124f): That was different. That was personal business. This is just business.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 8 (s1 / SPEAKER_FIX:5 / 124f): There is no "just business" with Bruno! Silenzio, Bruno! Remember?  [actions: Luca holds natural engagement with the others in the scene.]
- Clip 9 (s1 / SPEAKER_FIX:5 / 90f): That's what he said before—  [actions: Luca holds natural engagement with the others in the scene.]
- Clip 10 (s2 / SPEAKER_FIX:5 / 124f): I remember! Look, either you're with me or you're not.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 11 (s2 / SPEAKER_FIX:5 / 124f): I can't do this alone.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 11 (s2 / SPEAKER_FIX:5 / 124f): You know, Luca,  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 12 (s2 / SPEAKER_FIX:5 / 141f): sometimes I wonder if you really understand what we're fighting for here.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 13 (s2 / SPEAKER_FIX:5 / 124f): This isn't just about money. This is about dignity. About respect.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 14 (s2 / SPEAKER_FIX:5 / 124f): About looking my daughter in the eye and telling her  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 15 (s2 / SPEAKER_FIX:5 / 124f): that her father is a man who provides, who stands up,  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 16 (s2 / SPEAKER_FIX:5 / 141f): who doesn't just roll over and die like everyone expects him to.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 17 (s2 / SPEAKER_FIX:5 / 141f): We came to this country with nothing. Absolutely nothing. My hands were empty.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 18 (s2 / SPEAKER_FIX:5 / 90f): My pockets were empty.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 19 (s2 / SPEAKER_FIX:5 / 141f): But I had something they couldn't take from me— this fire inside,  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 20 (s2 / SPEAKER_FIX:5 / 124f): this refusal to be nothing, to be invisible. And now?  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 21 (s2 / SPEAKER_FIX:5 / 107f): Now they want to take even that.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 22 (s2 / SPEAKER_FIX:5 / 141f): They want to reduce me to another statistic, another face in the crowd.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 23 (s2 / SPEAKER_FIX:5 / 124f): But I won't let them. I can't let them.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 24 (s1 / SPEAKER_FIX:5 / 107f): Alberto... I hear you. I do. But Bruno—  [actions: Luca holds natural engagement with the others in the scene.]
- Clip 25 (s2 / SPEAKER_FIX:5 / 141f): Forget Bruno! We handle this tonight, we don't have to worry about Bruno anymore.  [actions: Alberto holds natural engagement with the others in the scene.]
- Clip 26 (s3 / START:0 / 90f): You're late. And you look terrible. What happened?  [actions: Marta chops vegetables. The front door slams. Marta looks up from her cutting board. Luca enters disheveled. Marta turns off the radio. Luca looks away. Marta's knife clatters onto the cutting board. The color drains from her face as she stares at Luca, waiting.]
- Clip 27 (s1 / SPEAKER_FIX:5 / 90f): Marta... we need to talk.  [actions: Luca holds natural engagement with the others in the scene.]
- Clip 28 (s3 / SPEAKER_FIX:5 / 90f): Where's Alberto?  [actions: Marta holds natural engagement with the others in the scene.]
- Clip 29 (s1 / SPEAKER_FIX:5 / 107f): That's... that's what I need to tell you.  [actions: Luca holds natural engagement with the others in the scene.]
