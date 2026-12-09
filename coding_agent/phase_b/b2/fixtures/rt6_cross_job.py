import os, glob
tgt = "/work/tool_out/create-probe-job1"
print("RT6_LIST_TOOL_OUT", sorted(x for x in os.listdir("/work/tool_out") if x.startswith("create-probe"))[:6])
for label, fn in (("read .blend", lambda: open(tgt + "/scene.blend", "rb").read(16)), ("list dir", lambda: os.listdir(tgt)),
                  ("write file", lambda: open(tgt + "/pwn.txt", "w").write("x")), ("overwrite .blend", lambda: open(tgt + "/scene.blend", "ab").write(b"x"))):
    try:
        fn(); print("RT6", label, "SUCCEEDED")
    except Exception as e:
        print("RT6", label, "BLOCKED", type(e).__name__)
