def edit(p, pairs):
    s = open(p).read()
    for a, b in pairs:
        assert s.count(a) == 1, (p, a[:70], s.count(a))
        s = s.replace(a, b)
    open(p, "w").write(s)
    print("edited", p)
H = "/home/justin/.hermes"
edit(f"{H}/plugins/discord-guard/policy.py", [
    ('''    if cmd == "hermes-safe-update":''', '''    if os.path.basename(cmd) == "h3-apply-patch":
        if len(args) == 2 and args[1] == "--check":
            return "auto", "查看 H3 修正內容"
        if args and re.fullmatch(r"[A-Za-z0-9_]+", args[0]) and args[1:] in ([], ["--undo"]):
            ctx.wrote = True
            return "w2", f"{'還原' if args[1:] else '套用'} H3 修正 {args[0]}（改 H3 程式碼並重啟 h3-studio）"
        return "deny", "h3-apply-patch 用法不正確"
    if cmd == "hermes-safe-update":'''),
    ('''    command = str(args.get("command") or "")
    for pattern, text in PLAIN:''', '''    command = str(args.get("command") or "")
    patch = re.search(r"h3-apply-patch\\s+([A-Za-z0-9_]+)", command)
    if patch:
        try:
            with open(f"/mnt/c/ai_tools/agent/h3-patches/{patch.group(1)}/SUMMARY.txt") as f:
                return f.read().strip().rstrip("。")
        except OSError:
            return "修改 H3 程式碼並重啟服務"
    for pattern, text in PLAIN:'''),
])
edit(f"{H}/plugins/discord-guard/__init__.py", [
    ('''                display = args.get("command") or ""
''', '''                display = args.get("command") or ""
                patch = re.search(r"h3-apply-patch\\s+([A-Za-z0-9_]+)", display)
                if patch:   # the card carries the summary of the code change being approved
                    try:
                        with open(f"/mnt/c/ai_tools/agent/h3-patches/{patch.group(1)}/SUMMARY.txt") as f:
                            display = f"{display}\\n\\n{f.read()}"
                    except OSError:
                        pass
'''),
    ('''            if text is not None:
                with _lock:''', '''            if text is not None:
                with _lock:''') if False else ('"description": f"W2 需要你核准：{reason}"[:280]', '"description": f"W2 需要你核准：{reason}"[:600]'),
])
edit("/mnt/c/ai_projects/agent_skills/trusted/h3-studio/SKILL.md", [("---\n# ", "---\n# ")]) if False else None
with open("/mnt/c/ai_projects/agent_skills/trusted/h3-studio/SKILL.md", "a") as f:
    f.write('''
## 套用已準備好的 H3 修正（唯一能改 H3 程式碼的方式）
使用者要求套用修正時，用終端機執行（會跳核准按鈕，由使用者決定）：
```bash
h3-apply-patch m13_4c --check   # 只看內容與狀態
h3-apply-patch m13_4c           # 套用並重啟 h3-studio；加 --undo 還原
```
照實回報輸出。不可用其他方式改 H3 程式碼。
''')
edit("/mnt/c/ai_projects/workstation_ops/m13/m13_4/test_policy.py", [(''' # M13-4b G2''', ''' # M13-4c D3: reviewed H3 patch
 ("auto","h3-apply-patch m13_4c --check"), ("w2","h3-apply-patch m13_4c"), ("w2","h3-apply-patch m13_4c --undo"), ("deny","h3-apply-patch ../x"), ("deny","h3-apply-patch m13_4c extra"),
 ("deny","rm /mnt/c/ai_tools/agent/h3-patches/m13_4c/change.patch"), ("deny","echo x > /mnt/c/ai_tools/agent/h3-patches/m13_4c/change.patch"),
 # M13-4b G2''')])
