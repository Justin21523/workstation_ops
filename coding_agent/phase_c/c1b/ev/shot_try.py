import sys,time,json,base64; sys.path.insert(0,"/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c1")
from dd import Desktop
d=Desktop(client="c1b-test"); print(len(d.tools()),[t["name"] for t in d.tools()][-3:])
print(d.call("session_start")["text"][:120].replace("\n"," | "))
d.call("launch_app",command="kwrite /work/tool_out/desktop-c1b-test-main/todo.txt"); time.sleep(4)
d.call("keyboard_type_unicode",text="待辦清單\n1. 整理會議紀錄\n2. 回覆客戶信件\n3. 備份專案檔案"); time.sleep(1)
t=time.time(); r=d.rpc("tools/call",{"name":"screenshot","arguments":{}})["result"]; print("screenshot s",round(time.time()-t,1),"isError",r.get("isError"))
for c in r["content"]:
    if c["type"]=="text": print("TEXT",c["text"][:300].replace("\n"," | "))
    else:
        open("/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c1b/ev/shot_kwrite.png","wb").write(base64.b64decode(c["data"])); print("IMAGE",c.get("mimeType"),len(c["data"]))
d.call("session_stop"); d.close()
