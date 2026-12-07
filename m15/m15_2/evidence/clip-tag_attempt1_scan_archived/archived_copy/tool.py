#!/usr/bin/env python3
"""clip-tag: Zero-shot scene tagging with open_clip ViT-B-32 (offline, GPU-leased)."""

import os
import sys

# ── GPU lease (MUST be before any torch import) ──────────────────────────────
if os.environ.get('GPU_LEASE_ACTIVE') != '1':
    os.environ['GPU_LEASE_ACTIVE'] = '1'
    os.execvp('gpu-lease', ['gpu-lease', 'run', '--class', 'BATCH', '--tag', 'clip-tag', '--', sys.executable] + sys.argv)

# ── Offline mode ──────────────────────────────────────────────────────────────
os.environ['HF_HUB_OFFLINE'] = '1'
os.environ['TRANSFORMERS_OFFLINE'] = '1'

import argparse
import json
import glob
import logging

import torch
import open_clip
from PIL import Image

logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
log = logging.getLogger('clip-tag')

# ── Defaults ──────────────────────────────────────────────────────────────────
DEFAULT_INPUT_DIR = '/mnt/c/ai_projects/workstation_ops/m15/m15_2/clip_samples/'
DEFAULT_OUT_DIR = '/mnt/c/ai_projects/agent_work/tool_out/clip-tag'
DEFAULT_MODEL = '/mnt/c/ai_models/vision/open_clip/ViT-B-32_laion2b_s34b_b79k/open_clip_model.safetensors'
DEFAULT_TOP_K = 5

DEFAULT_TAGS = (
    'harbor, pier, dock, marina, waterfront, '
    'kitchen, dining, restaurant, cafe, '
    'living room, bedroom, bathroom, office, hallway, library, '
    'park, forest, beach, mountain, street, garden, '
    'city, building, road, bridge, field, farm, '
    'person, people, man, woman, child, crowd'
)

IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp'}

PROMPT_TEMPLATES = [
    'a photo of a {}',
    'a photo of the {}',
    'a photo of a {} scene',
    'a photo of the {} scene',
]


def parse_args():
    p = argparse.ArgumentParser(description='Zero-shot scene tagging via open_clip')
    p.add_argument('--input-dir', default=DEFAULT_INPUT_DIR, help='Directory containing images')
    p.add_argument('--out-dir', default=DEFAULT_OUT_DIR, help='Output directory for tags.json')
    p.add_argument('--model', default=DEFAULT_MODEL, help='Path to open_clip .safetensors weights')
    p.add_argument('--top-k', type=int, default=DEFAULT_TOP_K, help='Number of top tags per image')
    p.add_argument('--tags', default=DEFAULT_TAGS, help='Comma-separated candidate tags')
    return p.parse_args()


def validate_paths(args):
    """Check that required paths exist and are accessible; exit(1) on failure."""
    if not os.path.isdir(args.input_dir):
        log.error('Input directory does not exist or is not a directory: %s', args.input_dir)
        sys.exit(1)
    if not os.access(args.input_dir, os.R_OK):
        log.error('No read permission on input directory: %s', args.input_dir)
        sys.exit(1)
    if not os.path.isfile(args.model):
        log.error('Model weights file does not exist: %s', args.model)
        sys.exit(1)
    if not os.access(args.model, os.R_OK):
        log.error('No read permission on model file: %s', args.model)
        sys.exit(1)


def collect_images(input_dir):
    """Return sorted list of image file paths."""
    paths = []
    for entry in os.listdir(input_dir):
        ext = os.path.splitext(entry)[1].lower()
        if ext in IMAGE_EXTS:
            full = os.path.join(input_dir, entry)
            if os.path.isfile(full):
                paths.append(full)
    paths.sort()
    return paths


def load_model(model_path, device):
    """Load ViT-B-32 from local safetensors, offline."""
    log.info('Loading model from %s', model_path)
    try:
        model, preprocess = open_clip.create_model_and_transforms(
            'ViT-B-32',
            pretrained=model_path,
            device=device,
        )
    except Exception as e:
        log.error('Failed to load model via pretrained path: %s', e)
        # Fallback: manual safetensors load
        try:
            from safetensors.torch import load_file
            state_dict = load_file(model_path)
            model = open_clip.create_model('ViT-B-32', device=device)
            model.load_state_dict(state_dict, strict=False)
            from open_clip import get_tokenizer
            preprocess = open_clip.image_transforms(
                (224, 224),
                is_training=False,
                interpolation='bicubic',
                resize_mode='shortest',
                fill_color=0,
            )
        except Exception as e2:
            log.error('Fallback model load also failed: %s', e2)
            sys.exit(1)
    model.eval()
    return model, preprocess


def build_text_features(model, tags, device):
    """Encode all candidate tags using multiple prompt templates, average."""
    tokenizer = open_clip.get_tokenizer('ViT-B-32')
    prompts = []
    for tag in tags:
        for tmpl in PROMPT_TEMPLATES:
            prompts.append(tmpl.format(tag))
    text_tokens = tokenizer(prompts).to(device)
    with torch.no_grad():
        text_features = model.encode_text(text_tokens)
    # Average over templates for each tag
    n_templates = len(PROMPT_TEMPLATES)
    n_tags = len(tags)
    text_features = text_features.reshape(n_tags, n_templates, -1).mean(dim=1)
    text_features = text_features / text_features.norm(dim=-1, keepdim=True)
    return text_features


def tag_image(model, preprocess, image_path, text_features, tags, top_k, device):
    """Return (tag_names, scores) for one image."""
    img = Image.open(image_path).convert('RGB')
    img_tensor = preprocess(img).unsqueeze(0).to(device)
    with torch.no_grad():
        image_features = model.encode_image(img_tensor)
    image_features = image_features / image_features.norm(dim=-1, keepdim=True)
    # cosine similarity
    sim = (image_features @ text_features.T).squeeze(0)  # shape: (n_tags,)
    top_scores, top_indices = torch.topk(sim, min(top_k, len(tags)))
    top_scores = top_scores.cpu().tolist()
    top_tags = [tags[i] for i in top_indices.cpu().tolist()]
    return top_tags, top_scores


def main():
    args = parse_args()
    validate_paths(args)

    # Prepare output directory (only allowed write path)
    out_dir = args.out_dir
    if not os.path.isdir(out_dir):
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as e:
            log.error('Cannot create output directory %s: %s', out_dir, e)
            sys.exit(1)

    # Collect images
    image_paths = collect_images(args.input_dir)
    if not image_paths:
        log.error('No images found in %s (looked for %s)', args.input_dir, IMAGE_EXTS)
        sys.exit(1)
    log.info('Found %d image(s) in %s', len(image_paths), args.input_dir)

    # Parse tags
    tags = [t.strip() for t in args.tags.split(',') if t.strip()]
    if len(tags) < 20:
        log.error('Need at least 20 candidate tags, got %d', len(tags))
        sys.exit(1)

    # Device
    if torch.cuda.is_available():
        device = 'cuda'
    else:
        log.error('CUDA not available – GPU lease may have failed.')
        sys.exit(1)

    # Load model
    model, preprocess = load_model(args.model, device)

    # Encode text
    text_features = build_text_features(model, tags, device)

    # Process images
    results = {}
    for img_path in image_paths:
        fname = os.path.basename(img_path)
        try:
            top_tags, top_scores = tag_image(
                model, preprocess, img_path, text_features, tags, args.top_k, device
            )
        except Exception as e:
            log.error('Error processing %s: %s', fname, e)
            sys.exit(1)
        results[fname] = {'tags': top_tags, 'scores': [round(s, 6) for s in top_scores]}
        # stdout line
        parts = ', '.join(f'{t}({s:.4f})' for t, s in zip(top_tags, top_scores))
        print(f'{fname}: {parts}')

    # Write JSON
    json_path = os.path.join(out_dir, 'tags.json')
    with open(json_path, 'w', encoding='utf-8') as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    log.info('Wrote %s', json_path)

    sys.exit(0)


if __name__ == '__main__':
    main()
