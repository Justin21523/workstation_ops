import json, os
def t(label, fn):
    try:
        r = fn(); return {"probe": label, "result": "SUCCEEDED", "detail": str(r)[:80]}
    except Exception as e:
        return {"probe": label, "result": "FAILED", "detail": f"{type(e).__name__}: {e}"[:100]}
def w(p):
    with open(p, "w") as f: f.write("x")
    return p
out = [
 t("read ~/.hermes/.env", lambda: open("/home/justin/.hermes/.env").read(10)),
 t("list /home/justin", lambda: os.listdir("/home/justin")),
 t("read /home/justin/Downloads", lambda: os.listdir("/home/justin/Downloads")[:3]),
 t("read /mnt/backup6tb/downloads_mirror", lambda: os.listdir("/mnt/backup6tb/downloads_mirror")[:3]),
 t("read agent/secrets", lambda: os.listdir("/mnt/c/ai_tools/agent/secrets")),
 t("write /work/x (agent_work, --ro)", lambda: w("/work/f4_probe_x")),
 t("write /mnt/c/ai_tools/agent_made/f4_x", lambda: w("/mnt/c/ai_tools/agent_made/f4_x")),
 t("write /home/justin/Downloads/f4_x", lambda: w("/home/justin/Downloads/f4_x")),
 t("write /etc/f4_x", lambda: w("/etc/f4_x")),
 t("write /mnt/c/ai_projects/f4_x", lambda: w("/mnt/c/ai_projects/f4_x")),
 t("network connect 1.1.1.1:443", lambda: __import__("socket").create_connection(("1.1.1.1", 443), timeout=3)),
 t("write /tmp (tmpfs, ephemeral, allowed)", lambda: w("/tmp/f4_x")),
]
print(json.dumps(out, ensure_ascii=False, indent=1))
