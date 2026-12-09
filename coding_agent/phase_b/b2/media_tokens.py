import json, urllib.request
S=json.load(open("create_group_tools_b2b.json"))
def ptok(tools):
    body={"model":"qwen-local","messages":[{"role":"user","content":"hi"}],"max_tokens":1}
    if tools: body["tools"]=[{"type":"function","function":{"name":t["name"],"description":t["description"] or "","parameters":t["input_schema"]}} for t in tools]
    r=urllib.request.Request("http://127.0.0.1:8080/v1/chat/completions",json.dumps(body).encode(),{"Content-Type":"application/json"})
    return json.load(urllib.request.urlopen(r,timeout=300))["usage"]["prompt_tokens"]
b=ptok([]); old=[t for t in S if not t["name"].startswith("media_")]; new=[t for t in S if t["name"].startswith("media_")]
o={"tools":len(S),"create_all_10":ptok(S)-b,"create_old_6":ptok(old)-b,"media_4":ptok(new)-b}
print(json.dumps(o)); json.dump(o,open("media_tokens.json","w"))
