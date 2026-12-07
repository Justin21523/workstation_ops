def edit(p, pairs):
    s = open(p).read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, a[:70], s.count(a))
        s = s.replace(a, b)
    open(p, "w").write(s)
    print("edited", p)
H = "/home/justin/.hermes"
edit(f"{H}/plugins/discord-guard/policy.py", [
    ('APPEND_ZONES = ("/mnt/c/ai_projects/ltx_previews", "/mnt/c/ai_projects/assets3d", "/mnt/c/ai_projects/motions")',
     'APPEND_ZONES = ("/mnt/c/ai_projects/ltx_previews", "/mnt/c/ai_projects/assets3d", "/mnt/c/ai_projects/motions",\n                "/mnt/c/ai_projects/images")'),
    ('MEDIA = ("ltx-preview", "asset3d", "motion3d")', 'MEDIA = ("ltx-preview", "asset3d", "motion3d", "img-gen")'),
    ('''        ctx.wrote = True
        return classify_job(args[args.index("--") + 1:])''', '''        if "--now" in args[:args.index("--")]:
            return "retry", "不要加 --now（它只給 /model 指令用，會中斷你正在寫的回覆）；拿掉後重跑"
        ctx.wrote = True
        return classify_job(args[args.index("--") + 1:])'''),
])
edit("/mnt/c/ai_tools/agent/agent-job", [
    ('"/mnt/c/ai_projects/motions", "/tmp")', '"/mnt/c/ai_projects/motions", "/mnt/c/ai_projects/images", "/tmp")'),
    ('attach[:3]) or', 'attach[:3]) or') if False else ('    message = text + "".join(f"\\nMEDIA:{f}" for f in attach[:3])', '    message = text + "".join(f"\\nMEDIA:{f}" for f in attach[:8])'),
    ('attached={attach[:3]}', 'attached={attach[:8]}'),
    ('"files[:6]"', '"files[:6]"') if False else ('for f in files[:6]))', 'for f in files[:8]))'),
])
edit("/mnt/c/ai_projects/workstation_ops/m13/m13_4/test_policy.py", [(''' # M13-4b G2''', ''' # M13-4c B: img-gen
 ("auto",'agent-job -- img-gen --prompt "a boy" --engine flux'), ("auto",'agent-job -- img-gen --engine qwen-turbo --transparent --prompt "a rod"'), ("job",'img-gen --prompt x'),
 ("auto","img-gen --help"), ("deny",'agent-job -- img-gen --prompt x --out /home/justin/pics'), ("deny",f'agent-job -- img-gen --prompt x --out {L}'), ("deny",'agent-job -- img-gen --prompt x --abort-gib 0'),
 ("deny",'agent-job -- img-gen --prompt x --name ../x'), ("deny",'agent-job -- img-gen --prompt-file /home/justin/.hermes/.env'), ("retry",'agent-job --now -- ai-llm q6'), ("auto",'agent-job --delay 3 -- ai-llm q6'),
 ("w2","rm /mnt/c/ai_projects/images/20261201/a.png"), ("auto","cp /tmp/a /mnt/c/ai_projects/images/policy_new_copy.png"), ("auto",'ls /mnt/c/ai_projects/images'),
 ("auto","hermes cron list") if False else ("auto","agent-job cancel 1_a_2"),
 # M13-4b G2''')])
os_path = "/mnt/c/ai_projects/agent_skills/trusted/img-gen"
import os
os.makedirs(os_path, exist_ok=True)
open(os_path + "/SKILL.md", "x").write('''---
name: img-gen
description: 用 img-gen 生成圖片（插圖、場景、中文海報、透明背景道具、3D 備料）
metadata:
  version: "1.0"
  source: img-gen --help、M4A2 評測、M13-4c 實測
---
# img-gen

> 執行方式：一律用 `agent-job -- img-gen <參數>` 在背景執行，完成時系統在 Discord 附上圖片；送出後立刻回覆，不要查或等待。`--help` 可以直接執行。

## 選哪個引擎（照這張表，不要自己換）
| 需求 | 寫法 |
|---|---|
| 中文海報、畫面上要有字 | `--engine qwen`，文字用「」寫在 prompt 裡 |
| 透明背景道具 | `--engine qwen --transparent`（flux 不支援透明） |
| 2D 角色插畫、場景 | `--engine flux,qwen-turbo`（兩個引擎各出一張讓使用者比較） |
| 3D 備料（給 asset3d 的參考圖） | `--engine qwen-turbo`，要求單一角色、全身、正面、A-pose、乾淨背景 |

## 指令
```bash
agent-job -- img-gen --engine flux,qwen-turbo --prompt "A young boy running on the beach, cinematic 3D animated film style, golden hour"
agent-job -- img-gen --engine qwen --transparent --prompt "a wooden fishing rod prop, 3D animated film style game asset"
agent-job -- img-gen --engine qwen --prompt "電影海報，大標題「海邊的夏天」，3D 動畫電影風格"
```
- 其他參數：`--size 1024x1024`（兩邊是 32 的倍數，512～2048；只實測過約 100 萬畫素）、`--seed N`、`--n 1..4`、`--name`、`--out`（預設 `/mnt/c/ai_projects/images/<日期>/`）。
- flux 與 qwen-turbo 的 prompt 用英文效果較穩。

## 美術規範
西方 3D 動畫與電影式表演（Pixar 為參照），不用日系動漫風格。使用者沒有說清楚材質、比例、色彩、燈光、鏡頭時，列出 2～3 個選項請他選，不要擅自定案；他已說清楚就直接做。

## 實測（RTX 5080，1024x1024，模型已載入時）
flux 約 7 秒、qwen 約 13 秒、qwen-turbo 約 8 秒；VRAM 峰值約 10.4～13.6 GB。第一次載入模型會更久。

## 限制與授權
Qwen-Image-2.1（qwen、qwen-turbo）是非商用元件。透明背景偶爾失敗，指令會自動換一個 seed 再試一次。
''')
print("skill written")
edit(f"{H}/SOUL.md", [("- `ltx-preview`、`asset3d`、`motion3d` 一律用", "- 要畫圖、做插圖、海報、道具圖時先看 `img-gen` skill。\n- `img-gen`、`ltx-preview`、`asset3d`、`motion3d` 一律用")])
