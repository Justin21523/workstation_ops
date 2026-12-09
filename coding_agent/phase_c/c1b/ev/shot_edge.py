import sys,time,base64; sys.path.insert(0,"/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c1")
from dd import Desktop
d=Desktop(client="c1b-test"); d.call("session_start"); d.call("launch_app",command="kwrite /work/tool_out/desktop-c1b-test-main/e.txt"); time.sleep(4)
d.call("keyboard_type_unicode",text="1. 甲\n2. 乙\n3. 丙")
for n,a in (("edge1280",{"max_edge":1280}),("full",{})):
    r=d.rpc("tools/call",{"name":"screenshot","arguments":a})["result"]
    for c in r["content"]:
        if c["type"]=="image": open(f"/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c1b/ev/shot_{n}.png","wb").write(base64.b64decode(c["data"])); print(n,c.get("mimeType"),len(c["data"]))
d.call("session_stop"); d.close()
