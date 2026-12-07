"""M4A1C diagnostic node (kept OUTSIDE the ComfyUI trees; loaded through an extra custom_nodes path).
M4A1CDiag: MODEL -> MODEL. A model_function_wrapper dumps, inside the real server execution path, x / timestep / UNet output of every sampler call
and forward-hook activations of selected UNet modules for the first call, to <out_path>.npz."""
import numpy as np, torch
class M4A1CDiag:
    @classmethod
    def INPUT_TYPES(s): return {"required": {"model": ("MODEL",), "out_path": ("STRING", {"default": "/tmp/diag"})}}
    RETURN_TYPES = ("MODEL",); FUNCTION = "run"; CATEGORY = "m4a1c"
    @classmethod
    def IS_CHANGED(s, **k): return float("nan")
    def run(self, model, out_path):
        m = model.clone(); st = {"n": 0, "d": {}, "hooks": []}
        def wrapper(apply_model, args):
            x, t, c = args["input"], args["timestep"], args["c"]; n = st["n"]
            if n == 0:
                dm = model.model.diffusion_model
                names = ["time_embed", "middle_block", "out"] + [f"input_blocks.{i}" for i in range(len(dm.input_blocks))] + [f"output_blocks.{i}" for i in range(len(dm.output_blocks))]
                names += ["input_blocks.4.1.transformer_blocks.0.attn1", "input_blocks.4.1.transformer_blocks.0.attn2", "input_blocks.4.1.transformer_blocks.0.ff", "input_blocks.4.1.norm", "input_blocks.4.0", "input_blocks.1.0"]
                def mk(name):
                    def h(mod, inp, out):
                        if st["n"] == 0 and torch.is_tensor(out): st["d"]["act__" + name.replace(".", "_")] = out.detach().float().cpu().numpy()
                    return h
                for nm in names:
                    mod = dm
                    for p in nm.split("."): mod = mod[int(p)] if p.isdigit() else getattr(mod, p)
                    st["hooks"].append(mod.register_forward_hook(mk(nm)))
            out = apply_model(x, t, **c)
            st["d"][f"x_{n:02d}"] = x.detach().float().cpu().numpy(); st["d"][f"out_{n:02d}"] = out.detach().float().cpu().numpy(); st["d"][f"t_{n:02d}"] = t.detach().float().cpu().numpy()
            if n == 0:
                for h in st["hooks"]: h.remove()
            st["n"] += 1
            return out
        m.set_model_unet_wrapper(wrapper) if hasattr(m, "set_model_unet_wrapper") else m.set_model_unet_function_wrapper(wrapper)
        # dtype facts straight from the live model
        info = {"param_dtype": str(next(model.model.diffusion_model.parameters()).dtype), "manual_cast_dtype": str(getattr(model.model, "manual_cast_dtype", None)),
                "patch_keys": len(model.patches), "torch": torch.__version__}
        import atexit, json, os
        def save_when_done():
            pass
        m.model_options.setdefault("transformer_options", {})
        st["info"] = info; st["out_path"] = out_path; _REG.append(st)
        return (m,)
_REG = []
def flush_all():
    for st in _REG:
        if st["d"]:
            np.savez_compressed(st["out_path"] + ".npz", **st["d"], n_calls=np.array(st["n"]))
            st["d"] = {}
class M4A1CFlush:
    """pass-through on LATENT: writes the npz after sampling"""
    @classmethod
    def INPUT_TYPES(s): return {"required": {"samples": ("LATENT",)}}
    RETURN_TYPES = ("LATENT",); FUNCTION = "run"; CATEGORY = "m4a1c"
    @classmethod
    def IS_CHANGED(s, **k): return float("nan")
    def run(self, samples): flush_all(); return (samples,)
NODE_CLASS_MAPPINGS = {"M4A1CDiag": M4A1CDiag, "M4A1CFlush": M4A1CFlush}
