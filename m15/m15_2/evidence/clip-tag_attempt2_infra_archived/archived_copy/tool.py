#!/usr/bin/env python3
"""clip-tag: Zero-shot scene tagging with open_clip ViT-B-32."""

import os
import sys

# ─── GPU lease (MUST be before any torch import) ───────────────────────────
if os.environ.get('GPU_LEASE_ACTIVE') != '1':
    os.environ['GPU_LEASE_ACTIVE'] = '1'
    # Resolve a Python interpreter that is accessible inside the bwrap sandbox.
    # sys.executable may point to a uv-managed path that bwrap cannot bind-mount.
    _py = sys.executable
    if 'uv' in _py or not os.path.isfile(_py):
        for _cand in ('/usr/bin/python3', '/usr/local/bin/python3'):
            if os.path.isfile(_cand):
                _py = _cand
                break
    # Ensure site-packages of the *current* interpreter are visible to the
    # sandboxed child (in case it uses a different interpreter binary).
    try:
        import site as _site
        _sp = _site.getsitepackages() + [_site.getusersitepackages()]
        _existing = os.environ.get('PYTHONPATH', '')
        os.environ['PYTHONPATH'] = ':'.join(_sp + ([_existing] if _existing else []))
    except Exception:
        pass
    os.execvp('gpu-lease', ['gpu-lease', 'run', '--class', 'BATCH', '--tag', 'clip-tag', '--', _py] + sys.argv)
# ─── End GPU lease logic ────────────────────────────────────────────────────

import argparse
import json

import torch
import open_clip
from PIL import Image

# Force offline
os.environ['HF_HUB_OFFLINE'] = '1'

# Person-related tags for safety filtering
PERSON_TAGS = {'person', 'people', 'man', 'woman', 'child'}

DEFAULT_VOCAB = (
    "harbor, pier, beach, forest, mountain, city, park, desert, lake, river, "
    "street, garden, kitchen, bedroom, living_room, bathroom, office, library, "
    "garage, hallway, night, day, empty, crowded, "
    "person, people, man, woman, child"
)

IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.bmp', '.tiff', '.tif', '.webp'}


def parse_args():
    p = argparse.ArgumentParser(description='clip-tag: zero-shot scene tagging')
    p.add_argument('--input-dir',
                   default='/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/',
                   help='Directory containing images to tag')
    p.add_argument('--out-dir',
                   default='/mnt/c/ai_projects/agent_work/tool_out/clip-tag',
                   help='Output directory for tags.json')
    p.add_argument('--model-path',
                   default='/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors',
                   help='Path to open_clip .safetensors weights')
    p.add_argument('--top-k', type=int, default=5,
                   help='Number of top tags per image')
    p.add_argument('--vocab', default=DEFAULT_VOCAB,
                   help='Comma-separated candidate scene labels')
    return p.parse_args()


def validate_paths(args):
    """Validate input paths; exit 1 on failure."""
    if not os.path.isdir(args.input_dir):
        print(f"ERROR: input directory does not exist or is not accessible: {args.input_dir}",
              file=sys.stderr)
        sys.exit(1)
    if not os.path.isfile(args.model_path):
        print(f"ERROR: model weights file does not exist or is not accessible: {args.model_path}",
              file=sys.stderr)
        sys.exit(1)
    if not os.access(args.input_dir, os.R_OK):
        print(f"ERROR: no read permission on input directory: {args.input_dir}",
              file=sys.stderr)
        sys.exit(1)
    if not os.access(args.model_path, os.R_OK):
        print(f"ERROR: no read permission on model file: {args.model_path}",
              file=sys.stderr)
        sys.exit(1)


def collect_images(input_dir):
    """Collect image files from input_dir."""
    images = []
    for entry in sorted(os.listdir(input_dir)):
        ext = os.path.splitext(entry)[1].lower()
        if ext in IMAGE_EXTS:
            full = os.path.join(input_dir, entry)
            if os.path.isfile(full):
                images.append(full)
    return images


def load_model(model_path, device):
    """Load open_clip ViT-B-32 from local safetensors."""
    model, preprocess = open_clip.create_model_and_transforms(
        'ViT-B-32', pretrained=None
    )
    from safetensors.torch import load_file
    state_dict = load_file(model_path)
    # Handle potential key prefix differences
    if any(k.startswith('module.') for k in state_dict):
        state_dict = {k.replace('module.', ''): v for k, v in state_dict.items()}
    model.load_state_dict(state_dict, strict=False)
    model = model.to(device)
    model.eval()
    tokenizer = open_clip.get_tokenizer('ViT-B-32')
    return model, preprocess, tokenizer


def classify_images(model, preprocess, tokenizer, images, labels, top_k, device):
    """Run zero-shot classification on all images."""
    # Encode text prompts
    text_prompts = [f"a photo of a {lbl.replace('_', ' ')}" for lbl in labels]
    text_tokens = tokenizer(text_prompts).to(device)
    with torch.no_grad():
        text_features = model.encode_text(text_tokens)
        text_features = text_features / text_features.norm(dim=-1, keepdim=True)

    results = {}
    for img_path in images:
        try:
            img = Image.open(img_path).convert('RGB')
        except Exception as e:
            print(f"WARNING: cannot open image {img_path}: {e}", file=sys.stderr)
            continue

        image_tensor = preprocess(img).unsqueeze(0).to(device)
        with torch.no_grad():
            image_features = model.encode_image(image_tensor)
            image_features = image_features / image_features.norm(dim=-1, keepdim=True)

        # Cosine similarity -> softmax
        logit_scale = model.logit_scale.exp()
        logits = logit_scale * image_features @ text_features.T
        probs = logits.softmax(dim=-1).squeeze(0).cpu().tolist()

        # Pair labels with scores
        scored = list(zip(labels, probs))
        scored.sort(key=lambda x: x[1], reverse=True)

        # Safety filter: remove person-related tags with very low scores
        # (empty scenes should naturally score these near-zero, but add guard)
        filtered = []
        for lbl, sc in scored:
            if lbl in PERSON_TAGS and sc < 0.10:
                continue
            filtered.append((lbl, sc))

        top = filtered[:top_k]
        results[os.path.basename(img_path)] = {lbl: round(sc, 4) for lbl, sc in top}

    return results


def main():
    args = parse_args()
    validate_paths(args)

    # Create output directory
    os.makedirs(args.out_dir, exist_ok=True)

    # Collect images
    images = collect_images(args.input_dir)
    if not images:
        print(f"ERROR: no images found in {args.input_dir}", file=sys.stderr)
        sys.exit(1)

    # Parse vocab
    labels = [lbl.strip() for lbl in args.vocab.split(',') if lbl.strip()]
    if not labels:
        print("ERROR: empty vocabulary", file=sys.stderr)
        sys.exit(1)

    # Device
    if torch.cuda.is_available():
        device = 'cuda'
    else:
        print("ERROR: CUDA not available. GPU lease may have failed.", file=sys.stderr)
        sys.exit(1)

    # Load model
    try:
        model, preprocess, tokenizer = load_model(args.model_path, device)
    except Exception as e:
        print(f"ERROR: failed to load model: {e}", file=sys.stderr)
        sys.exit(1)

    # Classify
    results = classify_images(model, preprocess, tokenizer, images, labels, args.top_k, device)

    if not results:
        print("ERROR: no images were successfully processed", file=sys.stderr)
        sys.exit(1)

    # Write tags.json
    out_json = os.path.join(args.out_dir, 'tags.json')
    with open(out_json, 'w', encoding='utf-8') as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    # Print summary to stdout
    for fname, tags in results.items():
        tag_str = ', '.join(tags.keys())
        print(f"{fname}: {tag_str}")

    sys.exit(0)


if __name__ == '__main__':
    main()
