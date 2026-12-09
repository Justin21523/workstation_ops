import json, os, subprocess, sys, time
T="/mnt/c/ai_projects/agent_work/tool_out"; N="desktop-probe-main"; jd=f"{T}/{N}"
if not os.path.isdir(jd):
    os.makedirs(jd); subprocess.run(["setfacl","-d","-m","u:agent:rwx",jd]); 
subprocess.run(["setfacl","-m","u:agent:rwx",jd])
KC=os.environ.get("KC","KWIN_COMPOSE=Q")
INNER='export XDG_RUNTIME_DIR=$(mktemp -d /tmp/xdg.XXXXXX); export XDG_DATA_DIRS=/mnt/c/ai_tools/mcp-desktop/share:/usr/local/share:/usr/share; export PATH=/mnt/c/ai_tools/mcp-desktop/bin:$PATH; export HOME=/tmp/home; export GTK_USE_PORTAL=0 QT_NO_XDG_DESKTOP_PORTAL=1; mkdir -p $HOME; export LIBGL_ALWAYS_SOFTWARE=1 $KC MESA_SHADER_CACHE_DISABLE=true; exec /mnt/c/ai_tools/agent/kwin-mcp/venv/bin/kwin-mcp'
INNER=INNER.replace("$KC",KC)
cmd=["sudo","-n","/usr/local/sbin/agent-exec","--ro","--rw-dir",N,"--timeout","300","--","/bin/bash","-c",INNER]
p=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=open(f"{jd}/stderr.txt","wb"),text=True)
i=[0]
def rpc(m,params=None,timeout=60):
    i[0]+=1; p.stdin.write(json.dumps({"jsonrpc":"2.0","id":i[0],"method":m,"params":params or {}})+"\n"); p.stdin.flush()
    while True:
        l=json.loads(p.stdout.readline())
        if l.get("id")==i[0]: return l
def call(n,a=None):
    t=time.time(); r=rpc("tools/call",{"name":n,"arguments":a or {}}); 
    txt="".join(c.get("text","") for c in r.get("result",{}).get("content",[]) if c.get("type")=="text")
    print(f"[{n} {time.time()-t:.1f}s]",txt[:3000].replace("\n"," | ")); return r
rpc("initialize",{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"f","version":"1"}})
p.stdin.write(json.dumps({"jsonrpc":"2.0","method":"notifications/initialized"})+"\n"); p.stdin.flush()
call("session_start",{"isolate_home":True})
call("launch_app",{"command":sys.argv[1] if len(sys.argv)>1 else "kwrite"})
time.sleep(4); call("list_windows")
time.sleep(3); call("list_windows"); call("accessibility_tree",{"app_name":sys.argv[2] if len(sys.argv)>2 else "kwrite","max_depth":12})
t=time.time(); call("session_stop"); print("stop",time.time()-t)
p.stdin.close(); t=time.time(); p.wait(30); print("server exit",time.time()-t)
