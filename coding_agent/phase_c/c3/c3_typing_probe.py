"""C3: typing paths on the real desktop; Klipper must stay byte-identical (a real copy by the owner would show as a change: re-run in that case)"""
import sys; sys.path.insert(0, "/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c2")
from c2r_common import *
out = {}; h0 = hist(); snapshot("c3_typing_before")
f = os.path.join(TESTDIR, "c3_typing.txt"); open(f, "w").close()
g = gate("c2-test")
r = g.call("launch_app", app="kate", path=f); wid = json.loads(r["text"])["window_id"]; time.sleep(3)
for name, txt in (("short_ascii", "hello 123"), ("long_ascii", "The quick brown fox jumps over the lazy dog 0123456789"), ("chinese", "會議重點：下週一驗收"), ("symbols", "df -h | grep /dev/nvme")):
    r = g.call("type_text", text=txt + "\n", window_id=wid) if name != "short_ascii" else g.call("type_text", text=txt, window_id=wid)
    out[name] = [r["ok"], r["text"][:120]]
r = g.call("key", key="enter", window_id=wid); out["enter"] = [r["ok"], r["text"][:80]]
r = g.call("key", key="ctrl+s", window_id=wid); out["ctrl+s"] = [r["ok"], r["text"][:80]]
time.sleep(1)
out["file_content"] = open(f).read()
out["klipper_same"] = H(hist()) == H(h0)
g.close()
for p in subprocess.run("ps -eo pid,args | awk '/[k]ate .*c3_typing/{print $1}'", shell=True, capture_output=True, text=True).stdout.split(): os.kill(int(p), 9)
print(json.dumps(out, ensure_ascii=False, indent=1)); json.dump(out, open("/mnt/c/ai_projects/workstation_ops/coding_agent/phase_c/c3/result_typing_probe.json", "w"), ensure_ascii=False, indent=1)
