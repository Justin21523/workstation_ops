import json, collections, os
g=json.load(open("evidence/golden_raw.json"))
c=collections.Counter()
for x in g:
    pr=json.loads(x["prompt"])
    texts=[]
    for n in pr.values():
        if n["class_type"].startswith("MiniMaxH3"):
            p=n["inputs"].get("prompt")
            if isinstance(p,list):
                s=pr[p[0]]["inputs"]; p=next((v for v in s.values() if isinstance(v,str) and len(v)>20),None)
            if isinstance(p,str): texts.append(p)
    pref=[n["inputs"].get("filename_prefix") for n in pr.values() if n["class_type"].startswith("Save")]
    x["text"]=texts[0] if texts else ""
    c[(x["workflow"], os.path.dirname(x["path"]).split("/")[-1] if x["workflow"] else "api")]+=1
    if x["workflow"] or "h3_studio_acceptance" not in x["path"] and "backup6tb" not in x["path"]:
        print(x["workflow"], x["audio"], round(x["duration"],2), pref[:1], len(x["text"]), "<d>" in x["text"], x["path"].replace("/mnt/c/ai_tools/comfyui/output/",""))
print(c)
print("ui total",sum(1 for x in g if x["workflow"]), "with <d>", sum("<d>" in x.get("text","") for x in g), "no text", sum(not x.get("text") for x in g))
