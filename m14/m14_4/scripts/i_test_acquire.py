import socket,json,time,os,glob
S=f"/run/user/{os.getuid()}/gpu-lease.sock"
def acq(cls,wait_s):
    s=socket.socket(socket.AF_UNIX); s.connect(S); t=time.time()
    s.sendall((json.dumps({"op":"acquire","cls":cls,"tag":"t","pid":os.getpid(),"wait_s":wait_s})+"\n").encode())
    f=s.makefile("r")
    while True:
        m=json.loads(f.readline())
        if m.get("event") in("granted","denied","error"): return s,f,m,round(time.time()-t,3)
s1,f1,m1,t1=acq("INTERACTIVE",1); print("first:",m1,t1)
s2,f2,m2,t2=acq("INTERACTIVE",1); print("second (must be denied fast):",m2,t2)
s1.close(); time.sleep(1)
for l in open(sorted(glob.glob("/mnt/c/ai_projects/agent_audit/gpu_lease_*.jsonl"))[-1]):
    j=json.loads(l)
    if j["event"] in("grant","interactive_denied","release") and "INTER" in json.dumps(j): print(j["ts"][11:23],j["event"],{k:j.get(k) for k in("lease","queued_s","reasons","why","free_vram_gib")})
