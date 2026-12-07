import json,re,os
qs=json.load(open("scripts/c3_questions.json"))
roots=["/mnt/c/ai_projects/workstation_ops","/home/justin/.hermes/hermes-agent","/mnt/c/ai_tools","/mnt/c/ai_tools/agent","/mnt/c/ai_tools/voice_intake/data/06e7950c-0690-4853-9da3-74474b101ff0","/mnt/c/ai_projects"]
res={}
for q in qs:
    a=json.load(open(f"evidence/C3/q{q['n']:02d}.json"))["answer"]
    paths=set(re.findall(r"/(?:mnt|home|tmp)/[^\s`'\"<>()（）,，、；;：:）]+|(?<![\w/])(?:[\w.-]+/)+[\w.-]+\.(?:md|py|json|mp4|jpg|txt)|(?<![\w/])[\w.-]+\.(?:md|py|json|mp4|jpg)",a))
    bad=[]
    for p in paths:
        p=re.split(r"[^\x00-\x7f]",p)[0].rstrip(".,;:*")
        ok=os.path.exists(p) if p.startswith("/") else any(os.path.exists(os.path.join(r,p)) for r in roots)
        if not ok: bad.append(p)
    res[q["n"]]={"expect":q["expect_files"],"cited_n":len(paths),"nonexistent":bad,"expected_cited":any(e in a for e in q["expect_files"])}
    print(q["n"],res[q["n"]])
json.dump(res,open("evidence/C3/C3_paths_recheck.json","w"),ensure_ascii=False,indent=1)
