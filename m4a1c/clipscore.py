import sys, json, itertools, os
import numpy as np, torch, open_clip
from PIL import Image
from safetensors.torch import load_file
m,_,pre=open_clip.create_model_and_transforms("ViT-B-32",pretrained=None); m.load_state_dict(load_file("/mnt/c/ai_models/eval/clip/open_clip_model.safetensors")); m.eval()
def emb(p):
    with torch.no_grad(): e=m.encode_image(pre(Image.open(p).convert("RGB")).unsqueeze(0)); return (e/e.norm(dim=-1,keepdim=True))[0]
R="/mnt/c/ai_projects/workstation_ops/m4a1c"; B="/mnt/c/ai_projects/workstation_ops/m4b"
S=[424242,1001,2024,31337,777777,20261123]
sets={"euler_sage":"/mnt/c/ai_projects/workstation_ops/m4a1b/sdxl_old/old_s%d.png","euler_nosage":R+"/euler_oldnosage/old_s%d.png","euler_new":R+"/euler_new/new_s%d.png",
      "euler_newsage":R+"/euler_newsage/new_s%d.png","dpm_sage":R+"/dpmpp_2m_oldsage/old_s%d.png","dpm_nosage":R+"/dpmpp_2m_oldnosage/old_s%d.png","dpm_new":R+"/dpmpp_2m_new/new_s%d.png"}
pairs=sys.argv[1:] or ["euler_sage:euler_new","euler_sage:euler_nosage","euler_nosage:euler_new","dpm_sage:dpm_new","dpm_sage:dpm_nosage","dpm_nosage:dpm_new"]
out={}
for pr in pairs:
    a,b=pr.split(":"); row=[]
    for s in S:
        pa,pb=sets[a]%s,sets[b]%s
        c=float((emb(pa)*emb(pb)).sum()); eq=bool(np.array_equal(np.array(Image.open(pa).convert("RGB")),np.array(Image.open(pb).convert("RGB")))); row.append((s,round(c,4),eq))
    out[pr]=row; print(pr,"min=%.4f"%min(r[1] for r in row),[r[1] for r in row],"pixeq",[r[2] for r in row],flush=True)
json.dump(out,open(R+"/clip_d.json","w"),indent=1)
