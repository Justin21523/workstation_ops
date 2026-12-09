"""C1b 4a/4b: screenshots through the real desktop launcher; non-black, non-monochrome, text blocks via pixel diff + OCR."""
import sys, os, json, time, base64, subprocess, io; sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c1")
from dd import Desktop
from PIL import Image, ImageChops
E = "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c1b/ev"; APP = "Google Chrome for Testing"
def shot(d, name):
    r = d.rpc("tools/call", {"name": "screenshot", "arguments": {}})["result"]; im = [c for c in r["content"] if c["type"] == "image"]
    assert im and not r.get("isError"), r
    p = f"{E}/{name}.png"; open(p, "wb").write(base64.b64decode(im[0]["data"])); return p
def stats(p):
    im = Image.open(p).convert("RGB"); px = list(im.getdata()); n = len(px); from collections import Counter
    c = Counter(px); dom = c.most_common(1)[0][1] / n; mx = max(max(x) for x in px[::7])
    return {"size": im.size, "max_channel": mx, "distinct_colors": len(c), "dominant_color_fraction": round(dom, 4), "not_black": mx > 10, "not_monochrome": dom < 0.9995 and len(c) > 1}
def ocr(p, lang):
    return subprocess.run(["tesseract", p, "-", "-l", lang, "--psm", "6"], capture_output=True, text=True).stdout.strip()
out = {}; d = Desktop(client="c1b-test"); assert d.call("session_start")["ok"]
JD = "/work/tool_out/desktop-c1b-test-main"
d.call("launch_app", command=f"kwrite {JD}/todo_a.txt"); time.sleep(4); p0 = shot(d, "a_before")
LINES = ["待辦清單", "1. 整理會議紀錄", "2. 回覆客戶信件", "3. 備份專案檔案"]
d.call("keyboard_type_unicode", text="\n".join(LINES)); time.sleep(1); p1 = shot(d, "a_after")
a = {"before": stats(p0), "after": stats(p1)}
diff = ImageChops.difference(Image.open(p0).convert("RGB"), Image.open(p1).convert("RGB")); bbox = diff.getbbox(); changed = sum(1 for x in diff.convert("L").getdata() if x > 40)
a["pixel_diff"] = {"bbox": bbox, "changed_pixels": changed}
crop = Image.open(p1).convert("RGB").crop((bbox[0] - 10, bbox[1] - 5, bbox[2] + 400, bbox[3] + 10)) if bbox else None
if crop: crop = crop.resize((crop.width * 3, crop.height * 3)); crop.save(f"{E}/a_after_crop.png")
a["ocr_chi_tra"] = ocr(f"{E}/a_after_crop.png", "chi_tra") if crop else ""; a["ocr_lines_found"] = [l for l in LINES if l.replace(" ", "") in a["ocr_chi_tra"].replace(" ", "")]
a["pass"] = a["after"]["not_black"] and a["after"]["not_monochrome"] and changed > 200 and len(a["ocr_lines_found"]) >= 2
out["a_kwrite"] = a; print("a:", a["after"], a["pixel_diff"], a["ocr_lines_found"], a["pass"])
d.call("keyboard_key", key="ctrl+s"); time.sleep(1)
d.call("launch_app", command=f"chromium file://{JD}/form.html"); time.sleep(7); p2 = shot(d, "b_chromium_form")
b = {"stats": stats(p2)}; b["ocr_chi_tra"] = ocr(p2, "chi_tra"); b["ocr_eng"] = ocr(p2, "eng")
b["form_visible_by_ocr"] = [k for k in ("報名表單", "姓名", "備註", "送出") if k in b["ocr_chi_tra"].replace(" ", "")]
b["pass"] = b["stats"]["not_black"] and b["stats"]["not_monochrome"] and len(b["form_visible_by_ocr"]) >= 3
out["b_chromium"] = b; print("b:", b["stats"], b["form_visible_by_ocr"], b["pass"])
d.call("session_stop"); d.close()
out["kwin_backend"] = open(f"{E}/kwin_backend.txt").read()
json.dump(out, open("c1b_shots.json", "w"), ensure_ascii=False, indent=1)
