#!/usr/bin/env python3
"""media_prepare (M17 P1-3): turn an image / video / audio / PDF into things a local coding agent can use.  stdlib only;
shells out to ffmpeg, ffprobe, tesseract (chi_tra+eng), pdftotext, pdftoppm, pdfinfo, exiftool (optional) and the CPU ASR in
/mnt/c/ai_tools/asr_probe (faster-whisper large-v3, int8).  No GPU is used, so gpu-lease / H3 are never touched.

Output goes to <project>/.media/<name>_<sha8>/ (a self-ignoring dir: it holds its own .gitignore with "*") together with manifest.json.
Input files must live inside the project dir (realpath-checked); nothing outside the project is read or written.

usage: media_prepare.py PATH [--project DIR] [--ocr auto|always|never] [--max-frames 12] [--pdf-pages 10] [--json]
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

ASR_PY = os.environ.get("MEDIA_ASR_PY", "/mnt/c/ai_tools/asr_probe/venv/bin/python")
ASR_WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "media_asr.py")
LLM_MODELS = os.environ.get("MEDIA_LLM_MODELS", "http://127.0.0.1:8082/v1/models")
IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
VID_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv", ".wmv"}
AUD_EXT = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".wma"}
PDF_EXT = {".pdf"}
MAX_THUMB = 1568          # longest side of the image handed to the agent
OCR_LANG = os.environ.get("MEDIA_OCR_LANG", "chi_tra+eng")


class MediaError(Exception):
    pass


def run(cmd, timeout=600, check=True):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise MediaError(f"{cmd[0]} failed rc={p.returncode}: {(p.stderr or p.stdout).strip()[-400:]}")
    return p


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def engine_vision():
    """Ask the live engine (through the sidecar) whether it accepts images.  Never loads or switches a model."""
    try:
        with urllib.request.urlopen(LLM_MODELS, timeout=4) as r:
            d = json.load(r)
        for m in d.get("data", []):
            mods = (m.get("architecture") or {}).get("input_modalities") or []
            if "image" in mods:
                return True, "input_modalities includes image"
        return False, "input_modalities has no image"
    except Exception as ex:
        return False, "engine query failed: " + type(ex).__name__


def ocr_image(path, lang=OCR_LANG):
    if not shutil.which("tesseract"):
        raise MediaError("tesseract not installed")
    p = run(["tesseract", path, "-", "-l", lang, "--psm", "6"], timeout=120, check=False)
    return p.stdout.strip()


def probe(path):
    p = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path], timeout=60)
    return json.loads(p.stdout)


def exif_summary(path):
    keep = ("Make", "Model", "Software", "DateTimeOriginal", "CreateDate", "ModifyDate", "Orientation", "ImageWidth", "ImageHeight",
            "ExifImageWidth", "ExifImageHeight", "ColorSpace", "XResolution", "YResolution", "LensModel", "ISO", "ExposureTime", "FNumber", "Flash")
    out = {}
    if shutil.which("exiftool"):
        p = run(["exiftool", "-json", "-n", path], timeout=30, check=False)
        try:
            d = json.loads(p.stdout)[0]
            out = {k: d[k] for k in keep if k in d}
            if any(k.startswith("GPS") for k in d):
                out["gps"] = "present (coordinates not copied)"
        except Exception:
            pass
    return out


def scale_filter():
    return f"scale='if(gt(iw,ih),min({MAX_THUMB},iw),-2)':'if(gt(iw,ih),-2,min({MAX_THUMB},ih))'"


# ----------------------------------------------------------------------------- per-kind handlers
def do_image(src, out, o):
    res = {"outputs": [], "notes": []}
    ext = os.path.splitext(src)[1].lower()
    thumb = os.path.join(out, "image.png" if ext in (".png", ".gif", ".webp", ".bmp") else "image.jpg")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", src, "-vf", scale_filter(), "-frames:v", "1"]
    cmd += ["-q:v", "3"] if thumb.endswith(".jpg") else []
    run(cmd + [thumb], timeout=120)
    info = probe(src)
    st = next((s for s in info["streams"] if s.get("codec_type") == "video"), {})
    res["image"] = {"original_size": [st.get("width"), st.get("height")], "exif": exif_summary(src)}
    res["outputs"].append({"type": "image", "path": thumb, "note": f"longest side <= {MAX_THUMB}px"})
    do_ocr = o["ocr"] == "always" or (o["ocr"] == "auto" and not o["vision"])
    if do_ocr:
        txt = ocr_image(thumb)
        tp = os.path.join(out, "ocr.txt"); open(tp, "w").write(txt)
        res["outputs"].append({"type": "ocr_text", "path": tp, "chars": len(txt)})
        res["ocr_text"] = txt
        res["notes"].append("OCR used because the engine cannot see images" if not o["vision"] else "OCR forced")
    return res


def do_pdf(src, out, o):
    res = {"outputs": [], "notes": []}
    info = run(["pdfinfo", src], timeout=60).stdout
    m = re.search(r"^Pages:\s+(\d+)", info, re.M)
    npages = int(m.group(1)) if m else 0
    res["pdf"] = {"pages": npages, "title": (re.search(r"^Title:\s+(.*)$", info, re.M) or [None, ""])[1]}
    pdir = os.path.join(out, "pages"); os.makedirs(pdir, exist_ok=True)
    npng = min(npages, o["pdf_pages"])
    if npng:
        run(["pdftoppm", "-r", "110", "-png", "-f", "1", "-l", str(npng), src, os.path.join(pdir, "page")], timeout=300)
    imgs = {int(re.search(r"-(\d+)\.png$", f).group(1)): os.path.join(pdir, f) for f in os.listdir(pdir) if f.endswith(".png")}
    texts, empty = [], 0
    for pg in range(1, npages + 1):
        t = run(["pdftotext", "-layout", "-f", str(pg), "-l", str(pg), src, "-"], timeout=60, check=False).stdout.strip()
        src_kind = "text-layer"
        if len(t) < 20 and pg in imgs and shutil.which("tesseract"):    # scanned page: OCR the page image
            t = ocr_image(imgs[pg]); src_kind = "ocr"
        if len(t) < 20: empty += 1
        tf = os.path.join(pdir, f"page_{pg:03d}.txt"); open(tf, "w").write(t)
        texts.append({"page": pg, "path": tf, "chars": len(t), "source": src_kind, "image": imgs.get(pg)})
    full = os.path.join(out, "text.md")
    with open(full, "w") as f:
        for t in texts:
            f.write(f"\n\n<!-- page {t['page']} ({t['source']}) -->\n" + open(t["path"]).read())
    res["outputs"].append({"type": "pdf_text", "path": full, "chars": sum(t["chars"] for t in texts)})
    res["pages"] = texts
    for pg in sorted(imgs):
        res["outputs"].append({"type": "page_image", "page": pg, "path": imgs[pg]})
    if npages > npng: res["notes"].append(f"page images only for the first {npng} of {npages} pages (text for all pages)")
    if empty: res["notes"].append(f"{empty} page(s) with almost no text even after OCR")
    return res


def transcribe(src, out):
    """audio track -> transcript via CPU faster-whisper.  Returns dict or None if there is no audio stream."""
    info = probe(src)
    if not any(s.get("codec_type") == "audio" for s in info["streams"]):
        return None
    wav = os.path.join(out, "audio_16k.wav")
    run(["ffmpeg", "-y", "-v", "error", "-i", src, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav], timeout=600)
    seg = os.path.join(out, "transcript.json")
    if not os.path.exists(ASR_PY): raise MediaError("ASR python not found: " + ASR_PY)
    t0 = time.time()
    p = run([ASR_PY, ASR_WORKER, wav, seg], timeout=1800, check=False)
    if p.returncode != 0: raise MediaError("ASR failed: " + (p.stderr or p.stdout).strip()[-400:])
    d = json.load(open(seg))
    txt = "\n".join(f"[{s['start']:.1f}-{s['end']:.1f}] {s['text']}" for s in d["segments"])
    tp = os.path.join(out, "transcript.txt"); open(tp, "w").write(txt)
    os.remove(wav)
    return {"text": txt, "path": tp, "json": seg, "language": d.get("language"), "language_prob": d.get("language_probability"),
            "asr_seconds": round(time.time() - t0, 1), "model": d.get("model"), "device": d.get("device")}


def do_audio(src, out, o):
    res = {"outputs": [], "notes": []}
    info = probe(src)
    res["audio"] = {"duration_s": round(float(info["format"].get("duration", 0)), 2)}
    t = transcribe(src, out)
    if t is None:
        res["notes"].append("no audio stream"); return res
    res["transcript"] = t
    res["outputs"].append({"type": "transcript", "path": t["path"], "language": t["language"], "chars": len(t["text"])})
    return res


def scene_frames(src, out, max_frames, dur):
    """Scene-change keyframes (<= max_frames).  If the picture barely changes (typical for screen recordings) top up with evenly spaced frames."""
    fdir = os.path.join(out, "frames"); os.makedirs(fdir, exist_ok=True)
    tmp = os.path.join(out, "_scene"); os.makedirs(tmp, exist_ok=True)
    stamps = []
    for thr in (0.3, 0.15, 0.06):
        for f in os.listdir(tmp): os.remove(os.path.join(tmp, f))
        p = run(["ffmpeg", "-y", "-v", "info", "-i", src, "-vf", f"select='gt(scene,{thr})',showinfo,{scale_filter()}", "-vsync", "vfr",
                 "-frames:v", "80", "-q:v", "3", os.path.join(tmp, "s_%03d.jpg")], timeout=600, check=False)
        stamps = [float(x) for x in re.findall(r"pts_time:([0-9.]+)", p.stderr)]
        if len(stamps) >= 3: break
    files = sorted(os.listdir(tmp))
    picks = [(stamps[i] if i < len(stamps) else 0.0, os.path.join(tmp, files[i])) for i in range(min(len(files), len(stamps)))]
    if len(picks) > max_frames:   # evenly thin out
        idx = [round(i * (len(picks) - 1) / (max_frames - 1)) for i in range(max_frames)]
        picks = [picks[i] for i in sorted(set(idx))]
    kind = "scene-change"
    have = {round(t, 1) for t, _ in picks}
    want_min = min(max_frames, 6, max(2, int(dur // 2)))
    if len(picks) < want_min:     # top up with uniform samples
        kind = "scene-change + uniform top-up" if picks else "uniform (no scene changes)"
        n = want_min - len(picks)
        for i in range(n):
            t = dur * (i + 0.5) / n
            if any(abs(t - x) < 0.8 for x in have): continue
            fp = os.path.join(tmp, f"u_{i:02d}.jpg")
            run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", src, "-vf", scale_filter(), "-frames:v", "1", "-q:v", "3", fp], timeout=120, check=False)
            if os.path.exists(fp): picks.append((t, fp)); have.add(round(t, 1))
    picks.sort(key=lambda x: x[0]); picks = picks[:max_frames]
    outs = []
    for i, (t, fp) in enumerate(picks, 1):
        dst = os.path.join(fdir, f"frame_{i:02d}_t{t:06.2f}s.jpg"); shutil.move(fp, dst)
        outs.append({"type": "keyframe", "t_s": round(t, 2), "path": dst})
    shutil.rmtree(tmp, ignore_errors=True)
    return kind, outs


def do_video(src, out, o):
    res = {"outputs": [], "notes": []}
    info = probe(src)
    dur = float(info["format"].get("duration", 0) or 0)
    st = next((s for s in info["streams"] if s.get("codec_type") == "video"), {})
    res["video"] = {"duration_s": round(dur, 2), "size": [st.get("width"), st.get("height")], "has_audio": any(s.get("codec_type") == "audio" for s in info["streams"])}
    kind, frames = scene_frames(src, out, o["max_frames"], dur)
    res["video"]["frame_selection"] = kind
    res["outputs"] += frames
    if o["ocr"] == "always" or (o["ocr"] == "auto" and not o["vision"]):
        lines = []
        for fr in frames:
            t = ocr_image(fr["path"]); fr["ocr_chars"] = len(t)
            if t: lines.append(f"[t={fr['t_s']}s] {t}")
        tp = os.path.join(out, "frames_ocr.txt"); open(tp, "w").write("\n\n".join(lines))
        res["outputs"].append({"type": "ocr_text", "path": tp, "chars": sum(len(x) for x in lines)})
        res["ocr_text"] = "\n\n".join(lines)
        res["notes"].append("keyframes were OCR'd because the engine cannot see images")
    t = transcribe(src, out) if res["video"]["has_audio"] else None
    if t:
        res["transcript"] = t
        res["outputs"].append({"type": "transcript", "path": t["path"], "language": t["language"], "chars": len(t["text"])})
    else:
        res["notes"].append("no audio track")
    return res


# ----------------------------------------------------------------------------- entry
def inside(root, p):
    root, p = os.path.realpath(root), os.path.realpath(p)
    return p == root or p.startswith(root + os.sep)


def prepare(path, project=None, ocr="auto", max_frames=12, pdf_pages=10, force=False):
    t0 = time.time()
    project = os.path.realpath(project or os.getcwd())
    src = path if os.path.isabs(path) else os.path.join(project, path)
    src = os.path.realpath(src)
    if not os.path.isfile(src): raise MediaError(f"file not found: {path}")
    if not inside(project, src): raise MediaError(f"refused: {src} is outside the project dir {project}")
    ext = os.path.splitext(src)[1].lower()
    kind = "image" if ext in IMG_EXT else "video" if ext in VID_EXT else "audio" if ext in AUD_EXT else "pdf" if ext in PDF_EXT else None
    if kind is None: raise MediaError(f"unsupported file type: {ext or '(none)'}")
    sha = sha256_file(src)
    out = os.path.join(project, ".media", f"{re.sub(r'[^A-Za-z0-9._-]', '_', os.path.splitext(os.path.basename(src))[0])[:40]}_{sha[:8]}")
    os.makedirs(out, exist_ok=True)
    opts = {"ocr": ocr, "max_frames": max(1, min(int(max_frames), 12)), "pdf_pages": max(1, min(int(pdf_pages), 10))}
    mp = os.path.join(out, "manifest.json")
    if os.path.exists(mp) and not force:                       # same bytes + same options -> reuse (ASR is the slow part)
        try:
            cached = json.load(open(mp))
            if cached.get("options") == opts:
                cached["manifest_path"] = mp; cached["cached"] = True
                return cached
        except Exception:
            pass
    gi = os.path.join(project, ".media", ".gitignore")
    if not os.path.exists(gi): open(gi, "w").write("*\n")           # self-ignoring: the project's own .gitignore is not touched
    vision, why = engine_vision()
    o = {"ocr": ocr, "max_frames": max(1, min(int(max_frames), 12)), "pdf_pages": max(1, min(int(pdf_pages), 10)), "vision": vision}
    res = {"image": do_image, "video": do_video, "audio": do_audio, "pdf": do_pdf}[kind](src, out, o)
    man = {"manifest_version": 1, "kind": kind, "created": time.strftime("%F %T"), "seconds": round(time.time() - t0, 1),
           "source": {"path": src, "rel": os.path.relpath(src, project), "sha256": sha, "bytes": os.path.getsize(src)},
           "options": opts, "engine_vision": {"can_see_images": vision, "reason": why}, "out_dir": out, **res}
    json.dump(man, open(mp, "w"), ensure_ascii=False, indent=1)
    man["manifest_path"] = mp
    return man


def brief(man, text_cap=4000):
    """Compact view for an LLM tool result: full text stays on disk, only a capped head is inlined."""
    b = {k: v for k, v in man.items() if k not in ("transcript", "ocr_text", "pages", "outputs")}
    b["outputs"] = [{k: v for k, v in x.items()} for x in man.get("outputs", [])]
    if "transcript" in man:
        t = man["transcript"]; b["transcript"] = {"language": t["language"], "path": t["path"], "text": t["text"][:text_cap] + ("\n…(truncated, see path)" if len(t["text"]) > text_cap else "")}
    if "ocr_text" in man:
        b["ocr_text"] = man["ocr_text"][:text_cap] + ("\n…(truncated, see ocr file)" if len(man["ocr_text"]) > text_cap else "")
    if "pages" in man:
        b["pages"] = [{"page": p["page"], "chars": p["chars"], "source": p["source"], "text_path": p["path"], "image": p["image"]} for p in man["pages"]]
        first = "".join(open(p["path"]).read() + "\n" for p in man["pages"][:3])
        b["pdf_text_head"] = first[:text_cap]
    return b


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("path"); ap.add_argument("--project"); ap.add_argument("--ocr", choices=["auto", "always", "never"], default="auto")
    ap.add_argument("--max-frames", type=int, default=12); ap.add_argument("--pdf-pages", type=int, default=10); ap.add_argument("--json", action="store_true", help="print the full manifest")
    a = ap.parse_args()
    try:
        man = prepare(a.path, a.project, a.ocr, a.max_frames, a.pdf_pages)
    except (MediaError, subprocess.TimeoutExpired) as ex:
        print(f"media-prepare: {ex}", file=sys.stderr); sys.exit(1)
    print(json.dumps(man if a.json else brief(man), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
