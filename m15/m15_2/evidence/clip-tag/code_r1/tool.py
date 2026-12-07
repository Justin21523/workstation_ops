#!/usr/bin/env python3
"""clip-tag: Zero-shot scene tagging with open_clip ViT-B-32."""

import os
import sys

# ── GPU lease (MUST be before any torch import) ──────────────────────────────
if os.environ.get('GPU_LEASE_ACTIVE') != '1':
    os.environ['GPU_LEASE_ACTIVE'] = '1'
    os.execvp('gpu-lease',
              ['gpu-lease', 'run', '--class', 'BATCH', '--tag', 'clip-tag',
               '--', sys.executable] + sys.argv)

# ── Offline guard ────────────────────────────────────────────────────────────
os.environ['HF_HUB_OFFLINE'] = '1'

import argparse
import json
import glob
from pathlib import Path

import torch
import open_clip
from PIL import Image

# ── Built-in vocabulary (25 labels) ─────────────────────────────────────────
BUILTIN_VOCAB = [
    "harbor", "pier", "dock", "port", "beach",
    "forest", "mountain", "city street", "park", "desert",
    "kitchen", "dining room", "restaurant", "living room", "bedroom",
    "bathroom", "office", "warehouse", "garage", "hallway",
    "person", "people", "man", "woman", "child",
]

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".tif", ".webp"}


def parse_args():
    p = argparse.ArgumentParser(description="clip-tag: zero-shot scene tagging")
    p.add_argument("input_dir", help="Directory containing images to tag")
    p.add_argument("--out-dir",
                   default=os.environ.get("TF_OUT_DIR",
                                          "/mnt/c/ai_projects/agent_work/tool_out/clip-tag"),
                   help="Output directory for tags.json")
    p.add_argument("--top-k", type=int, default=5, help="Number of tags per image")
    p.add_argument("--model", default="ViT-B-32", help="open_clip model name")
    p.add_argument("--weights",
                   default="/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors",
                   help="Path to open_clip weights (.safetensors)")
    p.add_argument("--vocab-file", default=None,
                   help="Optional custom vocabulary file (one label per line)")
    return p.parse_args()


def load_vocab(args):
    if args.vocab_file:
        vp = Path(args.vocab_file)
        if not vp.is_file():
            print(f"ERROR: vocab file not found: {vp}", file=sys.stderr)
            sys.exit(1)
        labels = [line.strip() for line in vp.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not labels:
            print("ERROR: vocab file is empty", file=sys.stderr)
            sys.exit(1)
        return labels
    return list(BUILTIN_VOCAB)


def collect_images(input_dir):
    d = Path(input_dir)
    if not d.is_dir():
        print(f"ERROR: input directory does not exist or is not a directory: {d}", file=sys.stderr)
        sys.exit(1)
    images = sorted(
        str(p) for p in d.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS
    )
    if not images:
        print(f"ERROR: no image files found in {d}", file=sys.stderr)
        sys.exit(1)
    return images


def main():
    args = parse_args()

    # Validate weights path
    weights_path = Path(args.weights)
    if not weights_path.is_file():
        print(f"ERROR: weights file not found: {weights_path}", file=sys.stderr)
        sys.exit(1)

    # Validate / create output directory
    out_dir = Path(args.out_dir)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"ERROR: cannot create output directory {out_dir}: {e}", file=sys.stderr)
        sys.exit(1)

    # Collect images
    image_paths = collect_images(args.input_dir)

    # Load vocabulary
    vocab = load_vocab(args)

    # ── Device ───────────────────────────────────────────────────────────────
    device = "cuda" if torch.cuda.is_available() else "cpu"

    # ── Build model ──────────────────────────────────────────────────────────
    try:
        model, preprocess, _ = open_clip.create_model_and_transforms(
            args.model, pretrained=None
        )
    except Exception as e:
        print(f"ERROR: failed to create model '{args.model}': {e}", file=sys.stderr)
        sys.exit(1)

    # Load weights from local safetensors
    try:
        from safetensors.torch import load_file as load_safetensors
        state_dict = load_safetensors(str(weights_path))
    except ImportError:
        # Fallback: torch.load (works for .pt / .bin; for .safetensors need safetensors pkg)
        state_dict = torch.load(str(weights_path), map_location="cpu", weights_only=True)
    except Exception as e:
        print(f"ERROR: failed to load weights from {weights_path}: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        model.load_state_dict(state_dict)
    except Exception as e:
        print(f"ERROR: state_dict mismatch: {e}", file=sys.stderr)
        sys.exit(1)

    model = model.to(device).eval()

    # ── Encode text prompts ──────────────────────────────────────────────────
    prompts = [f"a photo of a {label}" for label in vocab]
    try:
        text_tokens = open_clip.tokenize(prompts).to(device)
        with torch.no_grad():
            text_features = model.encode_text(text_tokens)
            text_features = text_features / text_features.norm(dim=-1, keepdim=True)
    except Exception as e:
        print(f"ERROR: text encoding failed: {e}", file=sys.stderr)
        sys.exit(1)

    # ── Process images ───────────────────────────────────────────────────────
    results = {}
    failures = 0

    for img_path in image_paths:
        fname = Path(img_path).name
        try:
            img = Image.open(img_path).convert("RGB")
            img_tensor = preprocess(img).unsqueeze(0).to(device)
            with torch.no_grad():
                img_features = model.encode_image(img_tensor)
                img_features = img_features / img_features.norm(dim=-1, keepdim=True)

            # Cosine similarity → softmax for scores
            logit_scale = model.logit_scale.exp()
            logits = (logit_scale * img_features @ text_features.T).squeeze(0)
            probs = torch.softmax(logits, dim=-1)

            top_k = min(args.top_k, len(vocab))
            scores, indices = torch.topk(probs, top_k)
            scores_list = [round(float(s), 4) for s in scores.tolist()]
            tags_list = [vocab[i] for i in indices.tolist()]

            results[fname] = {"tags": tags_list, "scores": scores_list}

            # stdout line
            tag_str = ", ".join(f"{t}({s:.4f})" for t, s in zip(tags_list, scores_list))
            print(f"{fname}: {tag_str}")

        except Exception as e:
            failures += 1
            print(f"ERROR processing {fname}: {e}", file=sys.stderr)

    # ── Write JSON ───────────────────────────────────────────────────────────
    out_file = out_dir / "tags.json"
    try:
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print(f"ERROR: cannot write {out_file}: {e}", file=sys.stderr)
        sys.exit(1)

    # ── Exit code ────────────────────────────────────────────────────────────
    if failures > 0 and results:
        sys.exit(2)
    elif failures > 0 and not results:
        sys.exit(1)
    else:
        sys.exit(0)


if __name__ == "__main__":
    main()
