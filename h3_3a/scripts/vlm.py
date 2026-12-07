#!/usr/bin/env python3
"""Advisory visual reading of each sheet by the local ai-llm (127.0.0.1:8080, R9700). Fixed questions, JSON answers."""
import base64, json, sys, urllib.request
H = "/mnt/c/ai_projects/workstation_ops/h3_3a"
sys.path.insert(0, f"{H}/scripts"); sys.dont_write_bytecode = True
from frames import all_items
Q = ("This image is 6 frames (numbered 1-6, in time order) from one short 3D animated video. Reference characters: boy A = curly dark-brown hair, pale blue plaid shirt; "
     "boy B = curly hair under a brown cap, yellow tank top. Answer with ONLY one JSON object, no other text: "
     '{"max_people_in_a_frame": int, "frames_with_people": int, "boy_a_side": "left"|"right"|"center"|"absent"|"changes", "boy_b_side": "left"|"right"|"center"|"absent"|"changes", '
     '"warm_golden_evening_light": true|false, "extra_unexpected_people": true|false, "note": "at most 20 words"}')
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
path = f"{H}/evidence/vlm.json"
try: out = json.load(open(path))
except FileNotFoundError: out = {}
for r in all_items():
    key = r["key"]
    if key in out and "error" not in out[key]: continue
    img = base64.b64encode(open(f"{H}/sheets/{key}.jpg", "rb").read()).decode()
    body = {"model": "qwen-local", "temperature": 0, "max_tokens": 1200, "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + img}}, {"type": "text", "text": Q}]}]}
    try:
        with op.open(urllib.request.Request("http://127.0.0.1:8080/v1/chat/completions", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}), timeout=600) as resp:
            t = json.load(resp)["choices"][0]["message"]["content"]
        out[key] = json.loads(t[t.index("{"):t.rindex("}") + 1])
    except Exception as e:
        out[key] = {"error": str(e)[:200]}
    print(key, json.dumps(out[key])[:200], flush=True)
    json.dump(out, open(path, "w"), indent=1)
print("DONE", len(out))
