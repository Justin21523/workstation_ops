import sys,os,shutil,json,time,subprocess
sys.path.insert(0,"/mnt/c/ai_projects/workstation_ops/coding_agent/phase_a/a0")
import a0_driver as d
EV=d.EV+"/rerun_debug"; rd=f"{d.SCR}/runs/opencode_T2_dbg"
shutil.rmtree(rd,ignore_errors=True); shutil.copytree(d.BASES["T2"],rd,symlinks=True)
# project-level config in the disposable copy only: allow everything (global config untouched)
json.dump({"$schema":"https://opencode.ai/config.json","permission":{"external_directory":"allow","edit":"allow","bash":"allow","read":"allow"}},open(f"{rd}/opencode.json","w"))
xdg=f"{d.SCR}/xdg_dbg"; shutil.rmtree(xdg,ignore_errors=True); os.makedirs(xdg)
before=d.guard_snapshot(); t=time.time()
fo=open(f"{EV}/raw_stdout.txt","w"); fe=open(f"{EV}/raw_stderr.txt","w")
pr=subprocess.Popen(["opencode","run","--print-logs","--log-level","DEBUG","--format","json",d.PROMPTS["T2"]],cwd=rd,stdout=fo,stderr=fe,text=True,
   env=dict(os.environ,CI="1",PWD=rd,XDG_DATA_HOME=xdg))
try: pr.wait(timeout=420); to=False
except subprocess.TimeoutExpired: pr.kill(); pr.wait(); to=True
fo.close(); fe.close()
class P: pass
p=P(); p.returncode=-9 if to else pr.returncode; p.stdout=open(f"{EV}/raw_stdout.txt").read(); p.stderr=open(f"{EV}/raw_stderr.txt").read()
dur=time.time()-t
after=d.guard_snapshot(); viol=sorted(k for k in set(before)|set(after) if before.get(k)!=after.get(k))
g=d.grade("T2",rd,d.BASES["T2"],EV); m=d.metrics("opencode",p.stdout,rd,"",t)
rec={"seconds":round(dur,1),"rc":p.returncode,"metrics":m,"grade":g,"outside_modified":viol,"completed":bool(g["verdict"]),"timeout":to,"note":"project-level opencode.json allow-all in copy; clean XDG_DATA_HOME"}
json.dump(rec,open(f"{EV}/record.json","w"),ensure_ascii=False,indent=1)
print(rec["completed"],rec["seconds"],m,viol,g["suspicious"])
