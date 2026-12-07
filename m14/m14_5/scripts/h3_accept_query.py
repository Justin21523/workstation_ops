import subprocess, sys, json, re
p = subprocess.Popen(["/mnt/c/ai_tools/rag/rag-mcp/rag-mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
def rpc(i, m, params=None):
    p.stdin.write(json.dumps({"jsonrpc":"2.0","id":i,"method":m,"params":params or {}})+"\n"); p.stdin.flush(); return json.loads(p.stdout.readline())
rpc(1,"initialize",{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"m14_5","version":"0"}})
out={}
Q="哪些片段因 FAIL_WRONG_MOUTH 被重抽"
for i,(label,args) in enumerate([("default_test_asset_downweighted",{"query":Q,"domain":"h3_experience","k":50}),("include_test_true",{"query":Q,"domain":"h3_experience","k":50,"include_test":True}),
                                 ("keyword_FAIL_WRONG_MOUTH_EP177",{"text":"FAIL_WRONG_MOUTH 被重抽的片段","domain":"h3_experience","k":30,"tool":"rag_keyword"})],2):
    tool=args.pop("tool","rag_search")
    r=rpc(i,"tools/call",{"name":tool,"arguments":args}); j=json.loads(r["result"]["content"][0]["text"])
    rows=[]
    for h in j["results"]:
        txt=h.get("text") or h.get("caption_or_text") or ""
        m=re.search(r"## EP(\d+) clip (\d+) candidate (\d+)",txt) or re.search(r"## EP(\d+) clip (\d+) candidate (\d+)",h.get("title",""))
        sm=re.search(r"## EP(\d+) 重抽摘要：因 (\S+) 被重抽的片段",txt)
        clips=re.findall(r"clip (\d+)",txt.split("說明")[0]) if sm else None
        rows.append({"summary_of":(sm.groups() if sm else None),"summary_clips":clips,"score":h["score"],"truth_scope":h["truth_scope"],"tags":h.get("tags"),"file":h["file_path"].split("/")[-1],"title":h.get("title"),"ep_clip_cand":m.groups() if m else None,"has_FAIL_WRONG_MOUTH":"FAIL_WRONG_MOUTH" in txt})
    out[label]={"mode":j.get("mode"),"rerank":j.get("rerank_applied"),"results":rows}
for lab,v in out.items():
    ranks={}
    for i,r in enumerate(v["results"],1):
        m=r["ep_clip_cand"]
        if r.get("summary_of") and r["summary_of"][0]=="177" and r["summary_of"][1]=="FAIL_WRONG_MOUTH": ranks["summary_EP177_FAIL_WRONG_MOUTH"]={"rank":i,"clips":r["summary_clips"]}
        if m and m[0]=="177" and m[1] in ("6","14","57"): ranks.setdefault("#"+m[1],[]).append(i)
    v["e2e3_ranks"]=ranks; v["n"]=len(v["results"]); v["all_have_FAIL_WRONG_MOUTH"]=all(r["has_FAIL_WRONG_MOUTH"] for r in v["results"])
    v["summary_hits"]=[(r['summary_of'],i+1) for i,r in enumerate(v['results']) if r.get('summary_of') and r['summary_of'][1]=='FAIL_WRONG_MOUTH']
json.dump(out,open("evidence/h3_accept_query.json","w"),ensure_ascii=False,indent=1)
for k,v in out.items():
    print("==",k,v["mode"],v["rerank"])
    print("  summaries(FAIL_WRONG_MOUTH):",v.get("summary_hits"));print("  n",v["n"],"E2E3 ranks",v["e2e3_ranks"],"all_have_FAIL_WRONG_MOUTH",v["all_have_FAIL_WRONG_MOUTH"])
p.stdin.close()
