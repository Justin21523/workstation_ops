#!/usr/bin/env python3
"""Write m40b/cleanup_plan.tsv (step 1, read-only).  Columns:
類別 | 路徑 | 實際可釋放大小_bytes | 理由 | 是否有任何地方引用 | 本次處理"""
import csv, json, os, subprocess

D = os.path.dirname(os.path.abspath(__file__))
H = os.path.expanduser("~")
GiB = 2**30
rows = []


def du(p):
    r = subprocess.run(["du", "-sb", p], capture_output=True, text=True)
    return int(r.stdout.split()[0]) if r.returncode == 0 and r.stdout else 0


def add(cat, path, size, why, ref, action):
    rows.append([cat, path, int(size), why, ref, action])


# ---- A
add("A", "/var/cache/apt/archives", du("/var/cache/apt/archives"), "apt 下載快取（OS 碟），可重新下載", "無", "清：sudo apt-get clean（印給 Owner）")
add("A", "journal（/var/log/journal）", int(4 * GiB - 1 * GiB), "journal 4G → vacuum 到 1G（OS 碟；估計值）", "無", "清：sudo journalctl --vacuum-size=1G（印給 Owner）")
add("A", f"{H}/miniconda3/pkgs", du(f"{H}/miniconda3/pkgs"), "conda 套件快取（OS 碟）；env 不動", "無", "清：conda clean --all -y")
for p, why in [("/mnt/c/ai_cache/pip", "pip cache（PIP 快取在 XDG_CACHE_HOME）"), ("/mnt/c/ai_cache/uv", "uv cache"),
               ("/mnt/c/ai_cache/npm", "npm cache"), ("/mnt/c/ai_cache/ccache", "ccache 編譯快取"),
               ("/mnt/c/ai_cache/comgr", "ROCm comgr 編譯快取（會重建）"), (f"{H}/.cache/comgr", "ROCm comgr 編譯快取（OS 碟）"),
               (f"{H}/.cache/thumbnails", "縮圖快取（OS 碟）")]:
    add("A", p, du(p), why, "無", "清")
add("A", "/mnt/c/ai_cache/pnpm", du("/mnt/c/ai_cache/pnpm"), "pnpm store；只 prune 未被專案引用的部分（實際釋放 ≤ 此值）", "專案 node_modules 以 hardlink 引用部分內容", "清：pnpm store prune")
add("A", "podman 懸空映像 / 建置快取", 0, "podman system df：Images 2（alpine:latest、vllm-radiance <none> 為 fast 使用中），無懸空映像、無建置快取", "vllm-radiance 為 fast 使用", "不處理（0）")
add("A", "HF *.incomplete", 0, "/mnt/c/ai_cache 與 /mnt/c/ai_models 內 0 個 *.incomplete", "無", "不處理（0）")
# ---- B
units = json.load(open(f"{D}/b_units.json"))
EXCL = {"/mnt/c/ai_models/language/llm/PAITON_P2_LAB", "/mnt/c/ai_models/language/llm/paiton_w3a4"}
for u in units:
    p, g = u["unit"], u["grade"]
    if u["named"]:
        add("B-執行", p, u["freed"], f"Owner 點名退役；00002 分片與 iq3s 使用中的 IQ3_S 00002 同一 inode（{u['shared'] / GiB:.2f} GiB 共用，不釋放、store 保留）",
            "h3 llm_profiles/director_planner.json（status DECLARED）；p12 僅歷史引用（1029 檔）", "備份 6TB → retire")
    elif g == "none" and p not in EXCL:
        why = ("HF xet 下載 chunk 快取（可重建）" if "/xet/" in p else "HF 下載中斷殘留暫存檔" if "/hub/tmp" in p else
               "HF dataset（非模型）" if "datasets--" in p else "舊 ollama 模型庫（llama3、qwen2.5-coder:14b；目前 OLLAMA_MODELS 指向 ollama/models）" if p.endswith("language/llm/blobs") else
               "timm CLIP HF cache，ComfyUI 清單不可見" if "timm" in p else "未被引用")
        add("B-執行", p, u["freed"], why, "無（strong/weak/hist 皆無）", "備份 6TB → retire")
        if p.endswith("language/llm/blobs"):
            add("B-執行", "/mnt/c/ai_models/language/llm/manifests", 0, "舊 ollama manifests（配 blobs）", "無", "備份 6TB → retire")
    elif g == "none":
        add("B-不處理", p, u["freed"], "實驗室目錄，可釋放極少且含共用 inode", "無", "保留")
    elif u["superseded"]:
        add("B-4A後", p, u["freed"], f"已被 M4 選型取代（{u['superseded']}），新模型尚未驗收", f"{g}：{(u['key'] or '')[:80]} @ {(u['source'] or '')[-90:]}", "4-A 驗收後再退役（本次不刪）")
    elif g in ("weak", "hist"):
        lab = "僅歷史引用" if g == "hist" else "僅弱引用"
        add(f"B-{lab}", p, u["freed"], "沒有 strong 引用；名稱只出現在第三方程式目錄、文件、停用設定或 h3 DISCOVERED 登錄表" if g == "weak" else "僅 p12 歷史腳本引用",
            f"{g}：{(u['key'] or '')[:80]} @ {(u['source'] or '')[-90:]}" + (f"；ComfyUI 清單可見 {u['comfy_visible']} 檔" if u.get("comfy_visible") else ""), "保留（Owner 可指定加入）")
# ---- C
for l in open(f"{D}/c_class.tsv"):
    c, p, s = l.rstrip("\n").split("\t")
    add("C", p, s, {"C": "只列出", "C-venv": "venv（不搬不刪）", "C-conda": "conda env（不搬不刪）"}[c], "—", "不處理")
add("C", "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project", du("/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project"), "h3-studio 資料", "h3-studio", "不處理")
# ---- OS top 20
for l in open(f"{D}/os_top_dirs.txt"):
    s, p = l.split(None, 1)
    add("OS-前20大目錄", p.strip(), s, "du -x --max-depth=3 /（一般使用者權限，不可讀目錄未計）", "—", "只列出")
with open(f"{D}/cleanup_plan.tsv", "w", newline="") as f:
    w = csv.writer(f, delimiter="\t", lineterminator="\n")
    w.writerow(["類別", "路徑", "實際可釋放大小_bytes", "理由", "是否有任何地方引用", "本次處理"])
    w.writerows(rows)
import collections
tot = collections.Counter()
for r in rows:
    tot[r[0]] += r[2]
for k, v in tot.items():
    print(f"{k}\t{v / GiB:.2f} GiB")
