import json, os, sys
W = "/mnt/c/ai_projects/workstation_ops/h3_3b"
os.makedirs(f"{W}/dry/input", exist_ok=True)
env = dict(line.split("=", 1) for line in open("/etc/h3-studio/h3-studio.env").read().splitlines() if line.startswith("H3_STUDIO_") and "DISCORD" not in line and "SECRET" not in line)
os.environ.update(env)
os.environ.update(H3_STUDIO_PROJECT_ROOT=f"{W}/dry", H3_STUDIO_RENDER_WORKER_ENABLED="false", H3_STUDIO_DISCORD_ENABLED="false",
                  H3_STUDIO_COMFYUI_INPUT_ROOT=f"{W}/dry/input")
sys.path[:0] = [f"{W}/overlay/src", f"{W}/scripts"]
from fastapi.testclient import TestClient
from h3_studio.main import create_app
import lab

with TestClient(create_app()) as api:
    lab.setup_registry(api)
    made = lab.new_episode(api, "H3-3b dry run")
    lab.switch(api, made["episode_id"])
    s = lab.spec([("s2", "I saved this spot just for us."), ("s1", "You really waited here the whole afternoon?")])
    r = lab.prepare(api, made["clip_ids"][0], s, 91001, "dry")
    print(r.status_code, r.text[:3000])
