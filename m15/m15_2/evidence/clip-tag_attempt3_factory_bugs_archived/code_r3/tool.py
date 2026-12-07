#!/usr/bin/env python3
"""clip-tag: Zero-shot scene tagging via open_clip ViT-B-32 (offline, GPU-leased)."""

import os
import sys

# ── GPU lease (MUST be before any torch import) ──────────────────────────────
if os.environ.get('GPU_LEASE_ACTIVE') != '1':
    os.environ['GPU_LEASE_ACTIVE'] = '1'
    os.execvp('gpu-lease', ['gpu-lease', 'run', '--class', 'BATCH', '--tag', 'clip-tag', '--', sys.executable] + sys.argv)

# ── Offline mode ─────────────────────────────────────────────────────────────
os.environ['HF_HUB_OFFLINE'] = '1'

import json
import argparse
from pathlib import Path

import torch
import open_clip
from PIL import Image

# ── Candidate vocabulary (≥ 20 tags) ─────────────────────────────────────────
VOCAB = [
    "harbor", "pier", "dock", "port", "kitchen", "restaurant", "living room",
    "bedroom", "bathroom", "office", "warehouse", "factory", "forest", "beach",
    "mountain", "city", "street", "park", "garden", "person", "people", "man",
    "woman", "child", "dog", "cat", "car", "building", "bridge", "road",
    "highway", "airport", "train station", "library", "school", "hospital",
    "church", "market", "cafe", "gym", "pool", "playground", "farm", "field",
    "lake", "river", "ocean", "desert", "snow", "night", "day", "sunset",
    "sunrise",
]

IMAGE_EXTS = {".png", ".jpg", ".jpeg"}


def parse_args():
    p = argparse.ArgumentParser(description="clip-tag: zero-shot scene tagging")
    p.add_argument("--input-dir", required=True, help="Directory containing images")
    p.add_argument("--out-dir", default="/mnt/c/ai_projects/agent_work/tool_out/clip-tag",
                   help="Output directory for tags.json")
    p.add_argument("--model-path",
                   default="/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors",
                   help="Path to open_clip safetensors weights")
    p.add_argument("--top-k", type=int, default=5, help="Number of tags per image")
    return p.parse_args()


def die(msg, code=1):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def collect_images(input_dir: str):
    """Return sorted list of image paths in input_dir."""
    p = Path(input_dir)
    if not p.exists():
        die(f"Input directory does not exist: {input_dir}")
    if not p.is_dir():
        die(f"Input path is not a directory: {input_dir}")
    try:
        entries = sorted(p.iterdir())
    except PermissionError:
        die(f"Permission denied reading: {input_dir}")
    except OSError as exc:
        die(f"Cannot read directory {input_dir}: {exc}")

    images = []
    for e in entries:
        if e.is_file() and e.suffix.lower() in IMAGE_EXTS:
            images.append(e)
    return images


def load_model(model_path: str):
    """Load open_clip ViT-B-32 from local safetensors."""
    if not os.path.isfile(model_path):
        die(f"Model weights not found: {model_path}")
    try:
        model, _, preprocess = open_clip.create_model_and_transforms(
            "ViT-B-32", pretrained=model_path
        )
    except Exception as exc:
        die(f"Failed to load model from {model_path}: {exc}")
    return model, preprocess


def resolve_out_dir(out_dir_str: str) -> Path:
    """Ensure out_dir exists and is writable."""
    out_dir = Path(out_dir_str)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        die(f"Cannot create output directory {out_dir_str}: {exc}")

    # Test writability
    test_file = out_dir / ".write_test"
    try:
        test_file.write_text("ok")
        test_file.unlink()
    except OSError as exc:
        die(f"Output directory not writable: {out_dir_str}: {exc}")

    return out_dir


def try_open_image(img_path: Path):
    """Attempt to open an image robustly; return PIL Image or None."""
    # First attempt: standard open + convert
    try:
        img = Image.open(img_path)
        img.load()  # force decode to catch corrupt data early
        img = img.convert("RGB")
        return img
    except Exception:
        pass

    # Second attempt: try with explicit format
    for fmt in ("PNG", "JPEG", "BMP", "TIFF", "WEBP"):
        try:
            img = Image.open(img_path, formats=[fmt])
            img.load()
            img = img.convert("RGB")
            return img
        except Exception:
            continue

    # Third attempt: read raw bytes and try to decode
    try:
        raw = img_path.read_bytes()
        if len(raw) == 0:
            return None
        import io
        img = Image.open(io.BytesIO(raw))
        img.load()
        img = img.convert("RGB")
        return img
    except Exception:
        return None


def run_inference(model, preprocess, images, top_k: int):
    """Run zero-shot classification; return dict {filename: {tags, scores}}.

    Every collected image WILL appear in the output, even if it cannot be
    decoded – in that case tags/scores are empty lists.
    """
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = model.to(device)
    model.eval()

    tokenizer = open_clip.get_tokenizer("ViT-B-32")

    # Encode text prompts
    text_prompts = [f"a photo of a {t}" for t in VOCAB]
    text_tokens = tokenizer(text_prompts).to(device)
    with torch.no_grad():
        text_features = model.encode_text(text_tokens)
        text_features = text_features / text_features.norm(dim=-1, keepdim=True)

    results = {}
    for img_path in images:
        fname = img_path.name
        tags = []
        scores = []

        img = try_open_image(img_path)
        if img is None:
            # Image could not be decoded – still report it
            print(f"{fname}: (unable to decode image)", file=sys.stderr)
            results[fname] = {"tags": [], "scores": []}
            # Print a stdout line so the file is "mentioned"
            print(f"{fname}: (decode error)")
            continue

        try:
            image_tensor = preprocess(img).unsqueeze(0).to(device)
            with torch.no_grad():
                image_features = model.encode_image(image_tensor)
                image_features = image_features / image_features.norm(dim=-1, keepdim=True)

            # Cosine similarity → softmax
            logits = (image_features @ text_features.T).squeeze(0)
            probs = torch.softmax(logits, dim=-1)

            k = min(top_k, len(VOCAB))
            top_probs, top_idx = torch.topk(probs, k=k)
            tags = [VOCAB[i] for i in top_idx.tolist()]
            scores = [round(float(s), 4) for s in top_probs.tolist()]
        except Exception as exc:
            print(f"WARNING: inference failed for {fname}: {exc}", file=sys.stderr)
            results[fname] = {"tags": [], "scores": []}
            print(f"{fname}: (inference error)")
            continue

        results[fname] = {"tags": tags, "scores": scores}

        # stdout line
        line = ", ".join(f"{t}({s})" for t, s in zip(tags, scores))
        print(f"{fname}: {line}")

    return results


def main():
    args = parse_args()

    # Validate model path
    if not os.path.isfile(args.model_path):
        die(f"Model weights not found: {args.model_path}")

    # Collect images
    images = collect_images(args.input_dir)
    if not images:
        die(f"No images (.png/.jpg/.jpeg) found in: {args.input_dir}")

    # Resolve output directory (writable)
    out_dir = resolve_out_dir(args.out_dir)

    # Load model
    model, preprocess = load_model(args.model_path)

    # Run inference – every image in `images` will appear in results
    results = run_inference(model, preprocess, images, args.top_k)

    # Write tags.json
    out_file = out_dir / "tags.json"
    try:
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2, ensure_ascii=False)
    except OSError as exc:
        die(f"Cannot write to {out_file}: {exc}")

    sys.exit(0)


if __name__ == "__main__":
    main()
