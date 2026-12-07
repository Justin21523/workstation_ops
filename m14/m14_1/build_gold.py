import json, hashlib, os, re, glob
R="/mnt/c/ai_projects/"; W=R+"workstation_ops/"
raw=json.load(open(W+"m14/m14_1/raw/corpus_chunks.json"))
chunks=[c for c in raw if "closure_report" not in c["file"] and "m13_6c/evidence" not in c["file"]]
imgs={
 "img01":W+"h3_3c2_cam/evidence/camera_motion_contact_sheet.png",
 "img02":W+"h3_3c0/sheets/h3_3c0_kitchen_plates.jpg",
 "img03":W+"h3_3c0/sheets/h3_3c0_marta_plates.jpg",
 "img04":R+"assets3d/20261128/c4_wizard_m10/concept.png",
 "img05":R+"assets3d/20261128/c1_fisherman_m10/concept.png",
 "img06":R+"assets3d/m12c/qa/sheet_chibifox_sit_stand.png",
 "img07":R+"assets3d/20261128/c5_catknight_m10/concept.png",
 "img08":W+"h3_3b5/scene_ref/plate_h3_3b5_qwen-turbo_53005.png",
 "img09":W+"h3_3b5/sheets/b2_empty_showdown.jpg",
 "img10":R+"assets3d/m12c/qa/sheet_dancer_wave_hello.png",
 "img11":R+"assets3d/bakeoff_4b3/tripo_input/robot.png",
 "img12":W+"h3_3b5/scene_ref/plate_h3_3b5_qwen-turbo_53001.png",
 "img13":W+"h3_3b5/scene_ref/plate_h3_3b5_qwen-turbo_53002.png",
 "img14":W+"h3_3b5/scene_ref/plate_h3_3b5_qwen-turbo_53003.png",
 "img15":W+"h3_3b4/scene_ref/plate_qwen-turbo_42001.png",
 "img16":W+"h3_3b4/scene_ref/plate_qwen-turbo_42002.png",
 "img17":W+"h3_3b/sheets/D3_strip.jpg",
 "img18":W+"h3_3b/sheets/D5_strip.jpg",
 "img19":W+"h3_3c1b/sheets/P7_99601_joins_strip.png",
 "img20":W+"h3_3c1b/sheets/P7_99701_joins_strip.png",
 "img21":W+"h3_3c2/evidence/stage2a_keyframes_joins_sheet.png",
 "img22":W+"h3_3c2_final/evidence/e2e3_storyboard_sheet.png",
 "img23":W+"h3_3b5/sheets/join_calib_3b4_fails.jpg",
 "img24":W+"h3_2b/sheets/sheet_h3_2b_S3_C0.jpg",
 "img25":W+"h3_2b/sheets/compare_C0_vs_C7_hold8_s1.jpg",
 "img26":W+"h3_3a/sheets/compare_EP7_s3_C0_left_v3_right.jpg",
 "img27":R+"assets3d/20261128/c2_chibifox_m10/concept.png",
 "img28":R+"assets3d/m12c/qa/pv_cat.png",
 "img29":R+"assets3d/m12c/qa/sheet_catknight_jump_forward.png",
 "img30":R+"assets3d/bakeoff_4b3/tripo_input/elf.png",
}
missing=[k for k,v in imgs.items() if not os.path.isfile(v)]; assert not missing, missing
H=lambda ids: ids
Q=[]
def q(qid,text,kind,gold,lang): Q.append({"qid":qid,"query":text,"type":kind,"gold_any":gold,"query_lang":lang})
T=[("c0001","M13-6e 刪掉舊版 ComfyUI 目錄後，為什麼 H3 所有渲染都被擋下來？"),
("c0002","通知卡片的 Media 欄位為什麼會顯示 None sec？"),
("c0009","台詞前後亂接話的可能原因排名，哪一項證據最強？"),
("c0043","C0 基線亂碼率 87% 與各條件對照的實驗結果表"),
("c0044","亂碼主因是台詞後的長空檔：只改片長就從 87% 降到 0%"),
("c0079","雙人音色根因實驗：原始 15 秒參考音與衍生短版的聲紋正確句數比較"),
("c0102","嘴型 QC 的混淆表，用 MediaPipe 與 open_clip，為什麼說是調參集而不是保留集？"),
("c0112","空景第一次渲染沒有近景人物的比例，加了 wide establishing shot 後是多少？"),
("c0118","17g+5 網格最佳切點 F_cut 如何裁切 latent 給下一支 CONTINUE 載入"),
("c0125","How many Discord notifications leaked on 2026-12-05 and what were the two root causes?"),
("c0131","三人聲紋名單校準後 margin_threshold 是多少"),
("c0143","同一場景內為什麼禁止無故切成 START？什麼情況才允許 NEW_SCENE_REESTABLISH？"),
("c0152","組片音畫不同步的根因：非整數秒的 -ss/-to 與 AAC priming offset"),
("c0168","latent 幀數減 MP4 幀數剛好等於 video_context 的 0 渲染證據"),
("c0176","Narrator 旁白與舞台指示有沒有被唸出來？*laughs* *sighs* 實測結果"),
("c0185","ASR 把 twenty 轉成 20 造成誤判，數字詞正規化怎麼修"),
("c0187","E2E-3 長片 394 秒的音畫同步差、逐幀間隔異常與渲染次數驗收表"),
("c0206","Hermes gateway 的 RSS 峰值與 MemAvailable、SwapFree 變化"),
("c0258","Discord 105 個原生 slash 指令的分類，封鎖了 23 個"),
("c0273","agent-netguard 的 nft 規則：OpenClaw 在 loopback 只放行哪些埠"),
("c0247","chattr +i 鎖定了幾個 LoRA 與 RVC 檔案、合計多少 GB"),
("c0283","ws-watch 的告警門檻：MemAvailable、swap、磁碟用量與 GPU 溫度"),
("c0315","OpenClaw 升級後回復失敗、state DB schema 41 舊版無法啟動的經過"),
("c0316","ComfyUI v0.47.1 回歸測試：冷啟動 100.24 秒超標、暖機 91.39 秒"),
("c0238","agent-job 為什麼切模型前要等回覆送出，不能只等 3 秒"),
("c0306","hermes cron 剛好 6 個排程的名稱與執行時間"),
("c0213","Discord 常駐 gateway 模型可見的工具清單，以及不含哪些工具"),
("c0120","H3-3b5 C 回歸 14 個 episodes：對話 28 支逐字全 PASS、Preview 接點通過率")]
for i,(g,t) in enumerate(T,1): q(f"T{i:02d}",t,"text",[g],"zh" if re.search(r'[一-鿿]',t) else "en")
E=[("c0059","換人說話時，前一位說完後嘴巴要閉上、下一位才開口，這條規則在 prompt 裡是怎麼寫的？"),
("c0060","Luca 說「Twice?」那一段 2.30 到 3.00 秒的時間軸 prompt 長什麼樣子？"),
("c0064","Alberto 大笑大喊說你是天才，並切到 Luca 眼睛放大特寫的鏡頭，環境音有海鷗與手風琴"),
("c0063","片長 15.08 秒、沒有參考音、首尾幀 I2V 的乾淨樣本，STYLE 寫了哪些顏色與質感？"),
("c0058","把 Picture 1 定義為 Luca 的固定視覺身分參考、Audio 1 為音色參考的全域參考定義段落"),
("c0061","有兩個參考音、黃金時刻琥珀暖光、格紋襯衫與冰淇淋質感的 STYLE 樣本"),
("c0035","程式註解裡討論 SLOW 2.04 秒、NATURAL 2.48 秒、FAST 2.73 秒尾端空檔長度的診斷"),
("c0036","『with urgency』這種開放式講法被懷疑成邀請模型繼續說話的註解"),
("c0015","通知卡片函式：每個 action 只啟用 Eligible Actions 允許的按鈕"),
("c0016","Discord 通知的 Acknowledge 按鈕 custom_id 與 ack token 的寫法")]
for i,(g,t) in enumerate(E,1): q(f"E{i:02d}",t,"zh_to_en",[g],"zh")
I=[("img03","灰髮、圓框眼鏡、綠色圍裙的老奶奶角色人像，共八張候選"),
("img02","夜晚暖黃燈光、牆上掛滿銅鍋、桌上有麵包的空廚房場景候選圖"),
("img01","兩個男孩在港邊的運鏡分鏡總覽，後段淡出黑幕再轉到廚房"),
("img04","穿米色長袍、棕色短髮的女法師 T-pose 概念圖"),
("img05","穿藍白條紋 T 恤與牛仔短褲的男孩 T-pose 立繪"),
("img07","armored cat knight character concept with silver plate armor and a long tail"),
("img06","小狐狸 sit_stand 動作的前視與側視逐幀截圖"),
("img10","穿長裙的舞者 wave_hello 揮手動畫，上排正面下排側面"),
("img11","a small grey robot with a single blue camera eye and an antenna on its head"),
("img09","三列港口空景影片對決的拼圖，Q1 Q2 Q3 標示 coco clip diff 指標"),
("img12|img13|img14|img08","無人的石板碼頭日落場景，有漁船與紅瓦屋頂的建築"),
("img03|img01","a cartoon grandmother with round glasses wearing a green apron")]
for i,(g,t) in enumerate(I,1): q(f"I{i:02d}",t,"image",g.split("|"),"zh" if re.search(r'[一-鿿]',t) else "en")
assert len(Q)==50
cid={c["id"] for c in chunks}
for x in Q:
    for g in x["gold_any"]: assert (g in cid) or (g in imgs), (x["qid"],g)
out={"version":1,"written":"2026-12-07 before any scoring","n":len(Q),
 "counts":{"image_answer":sum(x["type"]=="image" for x in Q),"zh_query_en_content":sum(x["type"]=="zh_to_en" for x in Q),"text":sum(x["type"]=="text" for x in Q)},
 "note":"image golds with several ids = any-of acceptable (near-duplicate plates / grandmother appears in both sheets)","queries":Q}
open("queries_gold.json","w",encoding="utf-8").write(json.dumps(out,ensure_ascii=False,indent=1))
corpus={"chunks":[{k:c[k] for k in("id","file","title","text")} for c in chunks],"images":[{"id":k,"path":v} for k,v in imgs.items()]}
open("raw/corpus_final.json","w",encoding="utf-8").write(json.dumps(corpus,ensure_ascii=False))
sha=hashlib.sha256(open("queries_gold.json","rb").read()).hexdigest()
open("queries_gold.sha256","w").write(f"{sha}  queries_gold.json\n")
os.chmod("queries_gold.json",0o444); os.chmod("queries_gold.sha256",0o444)
print(out["counts"],len(chunks),"chunks",len(imgs),"images",sha)
