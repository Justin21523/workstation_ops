#!/usr/bin/env python3
"""usage: objinfo_extract.py <object_info_full.json> <out.json> — the 7 model lists used for acceptance."""
import json, sys
o = json.load(open(sys.argv[1]))
M = {"checkpoints": ("CheckpointLoaderSimple", "ckpt_name"), "loras": ("LoraLoader", "lora_name"), "clip": ("CLIPLoader", "clip_name"),
     "text_encoders": ("DualCLIPLoader", "clip_name1"), "vae": ("VAELoader", "vae_name"), "unet/diffusion_models": ("UNETLoader", "unet_name"),
     "upscale_models": ("UpscaleModelLoader", "model_name")}
def opts(x):
    return x[0] if isinstance(x[0], list) else x[1].get("options", [])  # legacy list or new-style ["COMBO", {"options": [...]}]
out = {k: sorted(map(str, opts(o[n]["input"]["required"][i]))) for k, (n, i) in M.items()}
json.dump(out, open(sys.argv[2], "w"), indent=1, ensure_ascii=False)
print({k: len(v) for k, v in out.items()})
