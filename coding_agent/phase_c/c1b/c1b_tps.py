import json,time,urllib.request,statistics,sys
sys.path.insert(0,"/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c1")
P="請用繁體中文寫一段約兩百字的短文，主題是山中的清晨。"
def gen():
    b=json.dumps({"model":"qwen-local","messages":[{"role":"user","content":P}],"max_tokens":200,"temperature":0,"seed":1,"chat_template_kwargs":{"enable_thinking":False}}).encode()
    t=time.time(); r=json.load(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8080/v1/chat/completions",b,{"Content-Type":"application/json"}),timeout=120)); dt=time.time()-t
    tm=r.get("timings",{}); return tm.get("predicted_per_second") or r["usage"]["completion_tokens"]/dt
def run(n=5): return [round(gen(),1) for _ in range(n)]
gen()
base=run(); 
from dd import Desktop
d=Desktop(client="c1b-test"); d.call("session_start"); d.call("launch_app",command="kwrite /work/tool_out/desktop-c1b-test-main/t.txt"); time.sleep(3)
import threading; stop=[0]
def shots():
    while not stop[0]: d.rpc("tools/call",{"name":"screenshot","arguments":{}}); time.sleep(0.3)
th=threading.Thread(target=shots); th.start(); load=run(); stop[0]=1; th.join()
d.call("session_stop"); d.close()
after=run()
o={"baseline_tps":base,"with_desktop_screenshots_tps":load,"after_tps":after,"median":[statistics.median(x) for x in (base,load,after)]}
o["delta_pct"]=round((o["median"][1]/o["median"][0]-1)*100,1); o["noise_pct"]=round((max(base)-min(base))/o["median"][0]*100,1)
json.dump(o,open("c1b_tps.json","w"),indent=1); print(o)
