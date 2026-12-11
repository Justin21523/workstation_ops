import sys, subprocess, re, os; sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c2")
from c2r_common import *
out = {}; h0 = hist()
g = gate("c2-test")
r = g.call("launch_app", app="konsole"); wid = json.loads(r["text"])["window_id"]; time.sleep(3)
out["t1"] = g.call("type_text", text="sudo -k; sudo true", window_id=wid)["text"][:80]; g.call("key", key="Enter", window_id=wid); time.sleep(2)
out["ptys"] = subprocess.run("for p in $(pgrep -x sudo); do echo sudo $p; ls -l /proc/$p/fd/0 /proc/$p/fd/2 | cut -c40-; stty -F /proc/$p/fd/0 -a | tr ';' '\n' | grep -E 'echo|icanon' | head -3; done", shell=True, capture_output=True, text=True).stdout
r = g.call("type_text", text="x", window_id=wid); out["type_x"] = [r["ok"], r["text"][:200]]
import importlib.util
spec = importlib.util.spec_from_file_location("rg", "/mnt/c/ai_tools/real-desktop/real_gate.py"); sys.argv = ["x", "--client", "c2-test"]; mm = importlib.util.module_from_spec(spec); spec.loader.exec_module(mm)
tab = mm._proc_table(); kid = {}
for p,(pp,c) in tab.items(): kid.setdefault(pp,[]).append((p,c))
w0 = [w for w in mm.windows() if w["window_id"] == wid]
def walk(x,d=0):
    r=[]
    try: f0=os.readlink(f"/proc/{x}/fd/0")
    except OSError as e: f0="ERR "+e.strerror
    r.append("  "*d+f"{x} {tab.get(x,(0,'?'))[1]} fd0={f0}")
    for k,_ in kid.get(x,[]): r+=walk(k,d+1)
    return r
out["stty"] = subprocess.run("stty -F /dev/pts/%s -a" % re.search(r"pts/(\d+)", " ".join(map(str, walk(w0[0]["pid"])))).group(1), shell=True, capture_output=True, text=True).stdout.replace("\n"," ")[-330:]
out["tree"] = [walk(w["pid"]) for w in w0]
out["internal"] = [(w["title"][:25], w.get("pid"), mm.sensitive_reason(w, tab)) for w in mm.windows() if w["window_id"] == wid]
g.call("key", key="ctrl+c", window_id=wid)
json.dump(out, open("result_pw_probe.json", "w"), indent=1, ensure_ascii=False); print(json.dumps(out, indent=1, ensure_ascii=False)); g.close()
