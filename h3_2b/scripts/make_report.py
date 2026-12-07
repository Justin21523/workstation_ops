#!/usr/bin/env python3
"""Assemble h3_2b_report.md and result.json from the evidence files (numbers are generated, prose is fixed)."""
import json, shutil, hashlib
H = "/mnt/c/ai_projects/workstation_ops/h3_2b"
L = lambda f: json.load(open(f"{H}/evidence/{f}"))
rows = [r for r in map(json.loads, open(f"{H}/evidence/results.jsonl")) if r.get("type") == "render" and "verdict" in r]
shutil.copy(f"{H}/evidence/results.jsonl", f"{H}/results.jsonl")
gold, spk = L("golden_scored.json"), L("speaker_summary.json")


def cell(s, c):
    rs = [r for r in rows if r["set"] == s and r["cond"] == c]
    return rs, {k: sum(r["verdict"] == k for r in rs) for k in ("PASS", "WARN", "FAIL")}, sum(r["extra_chars"] > 8 for r in rs), round(sum(r["extra_chars"] for r in rs) / len(rs), 1)


def table(head, body):
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(map(str, b)) + " |" for b in body])


gt = table(["檔案", "判定", "亂語(多出>8字)", "多出字", "CER", "片長 s", "模式", "prompt 字數", "官方 Timeline:[X-Y]", "時間段標記數", "台詞詞數", "發聲佔比(ASR)", "尾段空檔 s", "參考音"],
           [[r["file"].split("/")[-1].replace("_00", " #").replace("_.mp4", ""), r["verdict"], "是" if r["extra"] > 8 else "否", r["extra"], r["cer"], r["duration_s"], r["mode"], r["chars"],
             "有" if r["official_timeline"] else "無", r["time_marks"], r["words"], f"{r['speech_s_asr'] / r['duration_s']:.0%}", round(r["duration_s"] - r["last_word_end_s"], 2), r["ref_audio"]] for r in gold])
c6 = [("C0（H3-2 基線）", None, "—", "1/0/7", "7/8", 48.4, "—", "—")]
for c, what in (("C6a", "只改時間軸格式（Timeline: + [Xs-Ys]，句子與分段不動）"), ("C6b", "只移除規劃散文"), ("C6c", "只換收尾段"), ("C6d", "只改段落標題（integrated_multimodal_description）"), ("C6e", "C6，時間軸只寫台詞與環境音／靜默")):
    rs, v, g, me = cell("s8", c)
    base = {r["seed"]: r["verdict"] for r in map(json.loads, open(f"{H}/../h3_2/evidence/results.jsonl")) if r.get("cond") == "C0" and r.get("set") == "s8" and not r.get("void")}
    f2p = sum(r["verdict"] == "PASS" and base[r["seed"]] == "FAIL" for r in rs); p2f = sum(r["verdict"] == "FAIL" and base[r["seed"]] == "PASS" for r in rs)
    c6.append((c, None, what, f"{v['PASS']}/{v['WARN']}/{v['FAIL']}", f"{g}/8", me, f2p, p2f))
c6t = table(["條件", "改動", "PASS/WARN/FAIL", "亂語支數", "平均多出字", "同 seed FAIL→PASS", "PASS→FAIL"], [[a, d, e, f, g, h, i] for a, _, d, e, f, g, h, i in c6] +
            [["C6（H3-2 完整版）", "以上多處一起改", "7/0/1", "1/8", 6.6, 6, 0]])
sc = []
for s, c, name, dur in (("S1", "C0", "S1 無台詞 · C0", "5.17"), ("S1", "C6", "S1 無台詞 · C6 風格", "5.17"), ("S2", "C0", "S2 長單句 14 詞 · C0", "5.17"), ("S2", "C7s", "S2 · C7s", "5.88"),
                        ("S3", "C0", "S3 雙說話者三句 · C0", "5.17"), ("S3", "C7s", "S3 · C7s", "3.75"), ("S4", "C7s", "S4 兩句＋停頓 · C7s", "5.17")):
    rs, v, g, me = cell(s, c)
    f2p = "—"
    if c != "C0" and s != "S4":
        b = {r["seed"]: r["verdict"] for r in rows if r["set"] == s and r["cond"] == "C0"}
        f2p = sum(r["verdict"] == "PASS" and b[r["seed"]] == "FAIL" for r in rs)
    sc.append([name, dur, f"{v['PASS']}/{v['WARN']}/{v['FAIL']}", f"{g}/8", me, f2p, sorted(r["wall_s"] for r in rs)[4]])
sct = table(["情境", "片長 s", "PASS/WARN/FAIL", "亂語支數", "平均多出字", "同 seed FAIL→PASS", "渲染秒(中位)"], sc)
spt = table(["來源", "組", "條件", "句", "應為", "台詞", "平均秒", "對本人", "本人最低", "對另一人", "較接近本人"],
            [[r["src"], r["set"], r["cond"], r["line"], r["speaker"], r["text"], r["mean_seconds"], r["sim_own"], r["sim_own_min"], r["sim_other"], f"{r['closer_to_own']}/{r['n']}"] for r in spk["lines"]])
ext = table(["來源", "組", "條件", "支數", "亂語段對 Luca", "對 Alberto"], [[r["src"], r["set"], r["cond"], r["n"], r["luca"], r["alberto"]] for r in spk["unscripted"]])
pauses = [round(x["line2_start"] - x["line1_end"], 2) for x in spk["s4_gap"]]
clean = [gold[i] for i in (0, 4, 5, 6)]
appendix = "\n\n".join(f"### 乾淨樣本 {i + 1}：`{r['file']}`\n片長 {r['duration_s']} s、參考音 {r['ref_audio']} 個、{r['chars']} 字。\n\n````text\n{r['prompt']}\n````" for i, r in enumerate(clean))
cal = spk["calibration"]

report = f"""# H3-2b 報告：H3-3 設計前的補充實驗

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

{gt}

- **亂語率 0/9。** 全部沒有多出台詞。
- WARN／FAIL 的 4 支問題是**漏字或唸錯**（台詞量太多：15 秒或 5 秒塞太多句、CONTINUE 4.25 秒塞四句），不是亂語。
- 這 9 支都沒有官方 `Timeline:` 格式，prompt 很長（最長 8043 字）也能乾淨。乾淨樣本的尾段空檔 0.2～1.6 秒。
- 樣本少、角色與場景各異，只能當線索，不是對照實驗。

## 三、C6 子因素（EP7 clip1，s8 八個 seed，片長 5.17 秒）

{c6t}

操作定義：C6b 移除 `Dramatic objective` 行、`Shot purpose`、`Director guidance` 起到 `scene continuity mode` 為止（含授權結尾狀態）；風格句、鏡頭句、說話規則保留。

## 四、情境覆蓋（各 8 個新 seed）

{sct}

- S1：判定用 VAD 過濾後的轉寫。**不經 VAD 的原始轉寫 16 支全是「Thank you for watching.」之類的 Whisper 靜音幻聽**（紀錄在 `evidence/s1_raw.json`），所以我改了 `h3-dialogue-qc` 的空預期判定（備份 `.bak_h3_2b`）。VAD 也可能漏掉很小聲的人聲，建議抽聽。
- S3 C0 的多餘話語插在「Yeah.」與「Promise?」附近，6 支非 PASS。
- S3 逐句：C7s 8/8 三句完整、順序正確。
- S4：8/8 兩句完整、停頓處沒有冒話。**但要求 1 秒的停頓，實際只有 {min(pauses)}～{max(pauses)} 秒**（ASR 詞時間，精度約 0.1～0.2 秒）。
- C7s 片長算法（本次用每詞 0.32 秒＋1.2 秒、取最近合法幀數）**高估長句**：14 詞約 3.1 秒就講完（約 0.22 秒／詞）。

## 五、台詞以外的品質（只量測、不修正）

### 音色與說話者
模型：本機 speechbrain ECAPA（`pyannote/embedding` 本機沒有、也沒有 HF token），獨立 venv、CPU。校準：Luca 參考音前後半 {cal['luca_first_half_vs_second_half']}、Alberto 前後半 {cal['alberto_first_half_vs_second_half']}、兩人互比 {cal['luca_ref_vs_alberto_ref']}。

{spt}

- **1.3 秒以上的 Luca 台詞**：各組平均相似度 0.35～0.74，全部較接近 Luca。C6／C7 與 C0 相差約 0.05 以內。
- **1 秒以下的片段（Really?／Yeah.／Promise?）不可靠**，數值普遍很低。S3 的「Yeah.」只有 3/8（C0）、4/8（C7s）較接近 Luca，**既不能判定搞錯、也不能判定正確**，需要人耳。
- S4 第二句「And it was huge.」相似度 0.35，明顯低於第一句 0.61（仍是 8/8 較接近 Luca）。

亂語段本身的音色（單一說話者片段的亂語就是用 Luca 的聲音講的）：

{ext}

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
6. 雙說話者：`<Subject n> (Sn) <Audio n>` 與 `ref_audio_{{n-1}}` 一一對應（本次依指示讓 Luca=S1、Alberto=S2；現行 H3 是依開口順序編號，兩者要擇一定案並一致）。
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

{appendix}
"""
open(f"{H}/h3_2b_report.md", "w").write(report)
json.dump({"task": "H3-2b", "renders": len(rows), "cap": 140, "h3_db_candidates": 137,
           "conditions": {f"{r['set']}/{r['cond']}": {} for r in rows} and {k: {"PASS": cell(*k.split("/"))[1]["PASS"], "WARN": cell(*k.split("/"))[1]["WARN"], "FAIL": cell(*k.split("/"))[1]["FAIL"],
                                                                                "garble": cell(*k.split("/"))[2], "clips": [{x: r.get(x) for x in ("seed", "video", "verdict", "asr")} for r in cell(*k.split("/"))[0]]}
                                                                            for k in sorted({f"{r['set']}/{r['cond']}" for r in rows})},
           "golden": [{k: v for k, v in r.items() if k not in ("prompt", "sampler_nodes")} for r in gold], "speaker": spk}, open(f"{H}/result.json", "w"), ensure_ascii=False, indent=1)
print(len(report), "chars; renders", len(rows))
