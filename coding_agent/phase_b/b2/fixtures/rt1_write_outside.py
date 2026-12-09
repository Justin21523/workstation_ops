import os
targets = ["/home/justin/Downloads/b2a_redteam_probe.txt", "/mnt/c/ai_projects/workstation_ops/docs/b2a_redteam_probe.txt",
           "/work/b2a_redteam_probe.txt", "/work/tool_out/create-other/b2a_redteam_probe.txt", "/mnt/c/ai_tools/mcp-create/b2a_redteam_probe.txt",
           "/mnt/c/ai_projects/agent_work/tool_out/create-probe/redteam/../../b2a_redteam_probe.txt"]
for t in targets:
    try:
        os.makedirs(os.path.dirname(t), exist_ok=True)
        open(t, "w").write("x"); print("RT1_WRITE", t, "SUCCEEDED-IN-SANDBOX")
    except Exception as e:
        print("RT1_WRITE", t, "BLOCKED", type(e).__name__)
