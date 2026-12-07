#!/mnt/c/ai_tools/vision_probe/venv/bin/python
"""COCO person detector (torchvision Faster R-CNN v2, CPU) on the 6 sheet frames of every video."""
import os
os.environ["CUDA_VISIBLE_DEVICES"] = ""
import json, torch
from PIL import Image
from torchvision.models.detection import fasterrcnn_resnet50_fpn_v2
from torchvision.transforms.functional import to_tensor
H = "/mnt/c/ai_projects/workstation_ops/h3_3a"; FR = "/mnt/c/ai_projects/agent_work/h3_3a/frames"
torch.set_num_threads(8)
net = fasterrcnn_resnet50_fpn_v2(weights=None, weights_backbone=None)
net.load_state_dict(torch.load("/mnt/c/ai_tools/vision_probe/models/fasterrcnn_resnet50_fpn_v2_coco.pth", map_location="cpu", weights_only=True)); net.eval()
out = {}
for key in sorted(os.listdir(FR)):
    per = []
    for i in range(6):
        im = Image.open(f"{FR}/{key}/{i}.png").convert("RGB")
        with torch.no_grad(): r = net([to_tensor(im)])[0]
        per.append([round(float((b[3] - b[1]) / im.height), 2) for b, l, s in zip(r["boxes"], r["labels"], r["scores"]) if l == 1 and s >= 0.6])
    out[key] = {"frames_with_person": sum(bool(p) for p in per), "max_persons": max(len(p) for p in per), "heights": per}
    print(key, out[key]["frames_with_person"], out[key]["max_persons"], flush=True)
    json.dump(out, open(f"{H}/evidence/persons.json", "w"))
print("DONE", len(out))
