"""media_tools (B2b): FFmpeg import / probe / 3-part QC / sandboxed ffmpeg (+NVENC under gpu-lease) for the create group.
Loaded by blender_mcp.py (same backend, same per-job dirs, ACL, tickets, gpu-lease). Every ffmpeg/ffprobe call runs in the agent-exec sandbox
(no network, /work read-only, only the job dir writable). Long work runs in the detached ticket worker."""
import hashlib, json, os, re, shutil, statistics, subprocess, time, uuid

FFMPEG, FFPROBE = "/usr/bin/ffmpeg", "/usr/bin/ffprobe"
H3_VAR = "/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project"
IMPORT_ROOTS = [f"{H3_VAR}/videos", f"{H3_VAR}/exports", "/mnt/c/ai_tools/comfyui/output"]   # plus the client's own create-<client>-* job dirs
MAX_IMPORT = 4 * 1024 ** 3

BASE = {"width": None, "height": None, "fps": None, "fps_tol": 0.5, "vcodec": None, "pix_fmt": None, "a_rate": None, "a_channels": None, "audio": True,
        "dur": [0.5, 7200], "lufs": -16.0, "lufs_tol": 1.5, "tp_max": -1.0, "vfr": "error",
        "black_d": 0.5, "black_pix_th": 0.10, "freeze_d": 2.0, "freeze_n": 0.001, "silence_d": 1.0, "silence_db": -50, "edge_s": 1.0,
        "loudness_level": "error", "sync_marker": False, "flash_jump": 60, "beep_db": -40, "skip": []}
PRESETS = {
    "web_1080p": {**BASE, "width": 1920, "height": 1080, "fps": 30, "vcodec": ["h264", "hevc"], "pix_fmt": ["yuv420p"], "a_rate": [44100, 48000], "a_channels": [2], "dur": [1, 3600]},
    "h3_clip": {**BASE, "width": 736, "height": 416, "fps": 24, "vcodec": ["h264"], "pix_fmt": ["yuv420p"], "a_rate": [32000, 44100, 48000], "a_channels": [2], "dur": [1, 600], "vfr": "warn", "loudness_level": "warn"},  # raw H3 clip: loudness is only a Warning
    "h3_preview": {**BASE, "width": 736, "height": 416, "fps": 24, "vcodec": ["h264"], "pix_fmt": ["yuv420p"], "a_rate": [32000, 44100, 48000], "a_channels": [2], "dur": [1, 600], "vfr": "warn"},
}
ALLOWED_F = {"lavfi", "mp4", "mov", "matroska", "webm", "null", "wav", "mp3", "flac", "ogg", "image2", "image2pipe", "rawvideo", "gif", "mpegts"}
SCHEME = re.compile(r"^(file|http|https|ftp|ftps|tcp|udp|rtp|rtsp|rtmp|rtmps|rtmpt|srt|tls|crypto|concat|subfile|data|pipe|gopher|mms|mmsh|mmst|hls|unix|zmq|sftp|smb|cache|async|md5|sap|sdp|icecast|librtmp|tee|ipfs|ipns)\s*:", re.I)
BAD_FILTER = re.compile(r"(^|[,;\[\] =])(a?movie|subtitles|ass|drawtext|lut3d|haldclut|sendcmd|asendcmd|zmq|azmq|frei0r|frei0r_src|openclsrc|ladspa|lv2)\s*(=|@|,|;|$)", re.I)
FILTER_OPTS = {"-vf", "-af", "-lavfi", "-filter_complex", "-filter", "-vf:v", "-af:a"}
FORBID = ("-protocol_whitelist", "-loglevel", "-v", "-report", "-passlogfile", "-vstats_file", "-vstats", "-attach", "-dump_attachment", "-sdp_file",
          "-headers", "-user_agent", "-cookies", "-http_proxy", "-listen", "-method", "-content_type", "-filter_script", "-filter_complex_script", "-n")
PATHLIKE = re.compile(r"\.[A-Za-z][A-Za-z0-9]{1,4}$")


# ---------- sandbox helpers ----------
def _agent_cmd(name, argv, timeout, gpu=False):
    c = ["sudo", "-n", "/usr/local/sbin/agent-exec", "--ro", "--rw-dir", name]
    if gpu: c += ["--gpu", "--env", "GPU_LEASE_ACTIVE=1"]
    return c + ["--timeout", str(timeout), "--"] + argv


def sbx(name, argv, timeout=300):
    try:
        r = subprocess.run(_agent_cmd(name, argv, timeout), capture_output=True, text=True, timeout=timeout + 30, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return -9, "", "TIMEOUT"


def resolve_in_job(M, job, file):
    jd, sb, _, name = M._job(job)
    p = file if os.path.isabs(file) else os.path.join(jd, file)
    rp, rj = os.path.realpath(p), os.path.realpath(jd)
    if not (rp == rj or rp.startswith(rj + os.sep)): raise ValueError("file must be inside the job dir (symlinks leaving it are refused)")
    return rp, rp.replace(rj, sb, 1), name


def get_spec(spec):
    if isinstance(spec, dict): return {**PRESETS["web_1080p"], **spec}
    s = (spec or "web_1080p").strip()
    if s.startswith("{"): return {**PRESETS["web_1080p"], **json.loads(s)}
    if s not in PRESETS: raise ValueError(f"unknown spec preset '{s}' (presets: {', '.join(PRESETS)}; or pass a JSON object)")
    return dict(PRESETS[s])


def _frac(x):
    try:
        a, b = str(x).split("/"); return float(a) / float(b) if float(b) else None
    except (ValueError, ZeroDivisionError): return None


# ---------- probe ----------
def probe(name, sbfile, spec):
    items = []
    def add(level, section, msg, **kw): items.append({"level": level, "section": section, "msg": msg, **kw})
    rc, out, err = sbx(name, [FFPROBE, "-v", "error", "-show_format", "-show_streams", "-of", "json", sbfile], 60)
    try: j = json.loads(out)
    except ValueError: j = {}
    if rc != 0 or not j.get("streams"):
        add("Error", "format", "unreadable or corrupt container", detail=(err or out)[-200:]); return {"items": items, "info": {}}
    vs = [s for s in j["streams"] if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")]
    au = [s for s in j["streams"] if s.get("codec_type") == "audio"]
    fdur = float(j.get("format", {}).get("duration") or 0)
    info = {"format": j.get("format", {}).get("format_name"), "duration": fdur, "video": None, "audio": None}
    if not vs: add("Error", "format", "no video stream"); return {"items": items, "info": info}
    v = vs[0]; avg, rr = _frac(v.get("avg_frame_rate")), _frac(v.get("r_frame_rate")); fps = avg or rr or 0
    info["video"] = {k: v.get(k) for k in ("codec_name", "width", "height", "pix_fmt", "avg_frame_rate", "r_frame_rate", "start_time", "duration")}
    if spec.get("width") and (v.get("width"), v.get("height")) != (spec["width"], spec["height"]):
        add("Error", "format", "resolution mismatch", got=f'{v.get("width")}x{v.get("height")}', want=f'{spec["width"]}x{spec["height"]}')
    if spec.get("fps") and abs(fps - spec["fps"]) > spec["fps_tol"]: add("Error", "format", "fps mismatch", got=round(fps, 3), want=spec["fps"])
    if spec.get("vcodec") and v.get("codec_name") not in spec["vcodec"]: add("Error", "format", "video codec mismatch", got=v.get("codec_name"), want=spec["vcodec"])
    if spec.get("pix_fmt") and v.get("pix_fmt") not in spec["pix_fmt"]: add("Error", "format", "pix_fmt mismatch", got=v.get("pix_fmt"), want=spec["pix_fmt"])
    lo, hi = spec["dur"]
    if not (lo <= fdur <= hi): add("Error", "format", "duration out of range", got=round(fdur, 2), want=[lo, hi])
    a = au[0] if au else None
    if a:
        info["audio"] = {k: a.get(k) for k in ("codec_name", "sample_rate", "channels", "start_time", "duration")}
        if spec.get("a_rate") and int(a.get("sample_rate", 0)) not in spec["a_rate"]: add("Error", "format", "audio sample rate mismatch", got=a.get("sample_rate"), want=spec["a_rate"])
        if spec.get("a_channels") and a.get("channels") not in spec["a_channels"]: add("Error", "format", "audio channels mismatch", got=a.get("channels"), want=spec["a_channels"])
    elif spec.get("audio", True): add("Error", "format", "no audio stream")
    # VFR: avg vs r frame rate, and uneven packet spacing
    sev = "Error" if spec.get("vfr", "error") == "error" else "Warning"
    if avg and rr and abs(avg - rr) / rr > 0.001: add(sev, "format", "VFR: avg_frame_rate != r_frame_rate", avg=v.get("avg_frame_rate"), r=v.get("r_frame_rate"))
    rc2, out2, _ = sbx(name, [FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", sbfile], 120)
    try:
        pts = sorted(float(x) for x in out2.split() if x.strip() not in ("", "N/A"))[:30000]
        d = [b - a_ for a_, b in zip(pts, pts[1:])]
        if len(d) > 3:
            med = statistics.median(d)
            if med > 0 and (max(d) > 1.5 * med or min(d) < 0.5 * med): add(sev, "format", "VFR: uneven frame spacing", median_ms=round(med * 1000, 2), min_ms=round(min(d) * 1000, 2), max_ms=round(max(d) * 1000, 2))
    except ValueError: pass
    # sync: stream durations and start_time offsets (<= 1 frame)
    frame = 1 / fps if fps else 0.04
    if a:
        vd, ad = float(v.get("duration") or fdur), float(a.get("duration") or fdur)
        info["av_duration_diff_ms"] = round((ad - vd) * 1000, 1)
        if abs(ad - vd) > frame + 1e-6: add("Error", "sync", "audio/video duration differ by more than 1 frame", diff_ms=round((ad - vd) * 1000, 1), frame_ms=round(frame * 1000, 1))
        vs0, as0 = float(v.get("start_time") or 0), float(a.get("start_time") or 0)
        info["av_start_diff_ms"] = round((as0 - vs0) * 1000, 1)
        if abs(as0 - vs0) > frame + 1e-6: add("Error", "sync", "audio/video start_time differ by more than 1 frame", diff_ms=round((as0 - vs0) * 1000, 1), frame_ms=round(frame * 1000, 1))
    info["fps"] = round(fps, 3)
    return {"items": items, "info": info}


# ---------- QC ----------
def _edge(start, end, total, edge):
    return start <= edge or (total and end >= total - edge)


def qc(name, sbfile, spec, jd):
    P = probe(name, sbfile, spec); info = P["info"]; total = info.get("duration") or 0; fps = info.get("fps") or 0
    sec = {"format": [i for i in P["items"] if i["section"] == "format"], "content": [], "sync": [i for i in P["items"] if i["section"] == "sync"]}
    skip = set(spec.get("skip") or []); metrics = {}
    def add(level, msg, **kw): sec["content"].append({"level": level, "section": "content", "msg": msg, **kw})
    if not info.get("video"):
        return _pack(sec, info, metrics)
    # video pass: black + freeze
    vf = []
    if "black" not in skip: vf.append(f"blackdetect=d={spec['black_d']}:pix_th={spec['black_pix_th']}")
    if "freeze" not in skip: vf.append(f"freezedetect=n={spec['freeze_n']}:d={spec['freeze_d']}")
    if vf:
        rc, out, err = sbx(name, [FFMPEG, "-hide_banner", "-nostdin", "-i", sbfile, "-an", "-vf", ",".join(vf), "-f", "null", "-"], 1800)
        for m in re.finditer(r"black_start:([\d.]+) black_end:([\d.]+) black_duration:([\d.]+)", err):
            s, e, dd = map(float, m.groups())
            if not _edge(s, e, total, spec["edge_s"]): add("Error", "black frames in the middle", start=s, end=e, duration=dd)
        fs = [float(x) for x in re.findall(r"freeze_start:\s*([\d.]+)", err)]; fd = [float(x) for x in re.findall(r"freeze_duration:\s*([\d.]+)", err)]
        for k, s in enumerate(fs):
            dd = fd[k] if k < len(fd) else max(0.0, total - s)
            if not _edge(s, s + dd, total, spec["edge_s"]): add("Error", "frozen video in the middle", start=s, duration=dd)
    # audio pass: silence + loudness
    if info.get("audio"):
        af = []
        if "silence" not in skip: af.append(f"silencedetect=n={spec['silence_db']}dB:d={spec['silence_d']}")
        if "loudness" not in skip and spec.get("lufs") is not None: af.append("ebur128=peak=true:framelog=quiet")
        if af:
            rc, out, err = sbx(name, [FFMPEG, "-hide_banner", "-nostdin", "-i", sbfile, "-vn", "-af", ",".join(af), "-f", "null", "-"], 1800)
            ss = [float(x) for x in re.findall(r"silence_start:\s*(-?[\d.]+)", err)]; se = {float(a_): float(b) for a_, b in re.findall(r"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)", err)}
            ends = re.findall(r"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)", err)
            for k, s in enumerate(ss):
                s = max(0.0, s); e = float(ends[k][0]) if k < len(ends) else total; dd = float(ends[k][1]) if k < len(ends) else max(0.0, total - s)
                if not _edge(s, e, total, spec["edge_s"]): add("Error", "silence in the middle", start=s, duration=dd)
            mi = re.search(r"I:\s*(-?[\d.]+|-inf)\s*LUFS", err.split("Summary:")[-1]) if "Summary:" in err else None
            mp = re.search(r"True peak:\s*Peak:\s*(-?[\d.]+|-inf)\s*dBFS", err.split("Summary:")[-1]) if "Summary:" in err else None
            if "loudness" not in skip and spec.get("lufs") is not None:
                if not mi: add("Error", "loudness could not be measured")
                else:
                    I = float(mi.group(1)) if mi.group(1) != "-inf" else -99.0; tp = float(mp.group(1)) if mp and mp.group(1) != "-inf" else -99.0
                    metrics.update(lufs=I, true_peak_dbtp=tp)
                    LL = "Error" if spec.get("loudness_level", "error") == "error" else "Warning"
                    if abs(I - spec["lufs"]) > spec["lufs_tol"]: add(LL, "integrated loudness out of range", got_lufs=I, want=f'{spec["lufs"]}±{spec["lufs_tol"]}')
                    if tp > spec["tp_max"]: add(LL, "true peak too high", got_dbtp=tp, max=spec["tp_max"])
    # full decode
    rc, out, err = sbx(name, [FFMPEG, "-v", "error", "-nostdin", "-i", sbfile, "-f", "null", "-"], 1800)
    if rc != 0 or err.strip(): add("Error", "decode errors", rc=rc, first_lines=err.strip().splitlines()[:5])
    # sync marker: flash frame vs beep onset
    if spec.get("sync_marker") and info.get("audio"):
        rc, out, err = sbx(name, [FFMPEG, "-hide_banner", "-nostdin", "-i", sbfile, "-an", "-vf", "signalstats,metadata=mode=print:key=lavfi.signalstats.YAVG:file=-", "-f", "null", "-"], 1800)
        pts, ys = re.findall(r"pts_time:([\d.]+)", out), re.findall(r"lavfi.signalstats.YAVG=([\d.]+)", out)
        flash = None
        for k in range(1, min(len(pts), len(ys))):
            if float(ys[k]) - float(ys[k - 1]) > spec["flash_jump"]: flash = float(pts[k]); break
        rc, out, err = sbx(name, [FFMPEG, "-hide_banner", "-nostdin", "-i", sbfile, "-vn", "-af", f"silencedetect=n={spec['beep_db']}dB:d=0.3", "-f", "null", "-"], 1800)
        m = re.search(r"silence_end:\s*([\d.]+)", err); beep = float(m.group(1)) if m else None
        if flash is None or beep is None:
            sec["sync"].append({"level": "Error", "section": "sync", "msg": "sync marker not found", "flash_s": flash, "beep_s": beep})
        else:
            off_ms = (beep - flash) * 1000; frame_ms = 1000 / (fps or 25); metrics.update(sync_offset_ms=round(off_ms, 1), sync_offset_frames=round(off_ms / frame_ms, 2), flash_s=flash, beep_s=beep)
            if abs(off_ms) > frame_ms + 1e-6: sec["sync"].append({"level": "Error", "section": "sync", "msg": "A/V offset exceeds 1 frame (positive = audio late)", "offset_ms": round(off_ms, 1), "frame_ms": round(frame_ms, 1)})
    return _pack(sec, info, metrics)


def _pack(sec, info, metrics):
    out = {}
    for k, items in sec.items():
        out[k] = {"verdict": "FAIL" if any(i["level"] == "Error" for i in items) else "PASS", "items": items}
    return {"verdict": "FAIL" if any(v["verdict"] == "FAIL" for v in out.values()) else "PASS", "sections": out, "metrics": metrics,
            "info": {k: info.get(k) for k in ("format", "duration", "fps", "video", "audio", "av_duration_diff_ms", "av_start_diff_ms")}}


# ---------- ffmpeg argument policy ----------
def check_ffmpeg_args(M, args, job, gpu):
    """-> (argv_for_sandbox, outputs_host, problems). Paths only inside the job dir; no URLs/protocols/network formats; -f lavfi sources allowed."""
    jd, sb, _, name = M._job(job); rj = os.path.realpath(jd)
    problems, out, host_outputs = [], ["-hide_banner", "-nostdin", "-y", "-loglevel", "info"], []
    if not isinstance(args, list) or not args or not all(isinstance(a, str) for a in args): return None, [], ["args must be a non-empty list of strings"]
    i, lavfi_next, has_i, nvenc = 0, False, False, False
    while i < len(args):
        a = args[i]; prev = args[i - 1] if i else ""
        if SCHEME.match(a) or "://" in a: problems.append(f"protocol/URL refused: {a[:60]}"); i += 1; continue
        if a in FORBID or a.startswith(("-filter_script", "-filter_complex_script", "-protocol_whitelist")): problems.append(f"option refused: {a}"); i += 2; continue
        if a == "-f":
            fmt = args[i + 1] if i + 1 < len(args) else ""
            if fmt not in ALLOWED_F: problems.append(f"-f {fmt!r} not allowed (allowed: {', '.join(sorted(ALLOWED_F))})")
            lavfi_next = lavfi_next or fmt == "lavfi"
            out += [a, fmt]; i += 2; continue
        if a == "-i":
            val = args[i + 1] if i + 1 < len(args) else ""; has_i = True
            if SCHEME.match(val) or "://" in val: problems.append(f"protocol/URL refused: {val[:60]}"); i += 2; continue
            if lavfi_next:
                lavfi_next = False
                if BAD_FILTER.search(val) or SCHEME.match(val) or "://" in val: problems.append(f"lavfi source refused: {val[:60]}")
                out += ["-protocol_whitelist", "file,pipe", "-i", val]
            else:
                p = val if os.path.isabs(val) else os.path.join(jd, val); rp = os.path.realpath(p)
                if not (rp.startswith(rj + os.sep)): problems.append(f"input outside job dir: {val[:80]}")
                elif "%" not in val and not os.path.isfile(rp): problems.append(f"input not found: {val[:80]}")
                out += ["-protocol_whitelist", "file,pipe", "-i", rp.replace(rj, sb, 1)]
            i += 2; continue
        if prev in FILTER_OPTS or a in FILTER_OPTS:
            if a in FILTER_OPTS: out.append(a)
            else:
                if BAD_FILTER.search(a): problems.append(f"filter refused (reads external files): {a[:80]}")
                out.append(a)
            i += 1; continue
        if re.search(r"nvenc", a) and not a.startswith("-"): nvenc = True
        if a == "-" :
            if "-f" in args and args[args.index("-f") + 1:args.index("-f") + 2] == ["null"] or ("null" in args): out.append(a)
            else: problems.append("'-' (stdin/stdout) only allowed with -f null")
            i += 1; continue
        if not a.startswith("-") and "=" not in a and (a.startswith(("/", "~")) or "../" in a or a == ".." or PATHLIKE.search(a)):
            p = a if os.path.isabs(a) else os.path.join(jd, a); rp = os.path.realpath(p)
            if not rp.startswith(rj + os.sep): problems.append(f"path outside job dir: {a[:80]}"); i += 1; continue
            out.append(rp.replace(rj, sb, 1)); host_outputs.append(rp); i += 1; continue
        out.append(a); i += 1
    if not has_i: problems.append("no -i input")
    if gpu and not nvenc: problems.append("gpu=true is for NVENC encodes: add -c:v hevc_nvenc / h264_nvenc / av1_nvenc")
    if nvenc and not gpu: problems.append("NVENC needs gpu=true (gpu-lease BATCH); CPU fallback is not allowed")
    return [FFMPEG] + out, host_outputs, problems


NVENC_MAP = re.compile(r"\((?:h264|hevc|av1)_nvenc\)\)")
SOFT_ENC = re.compile(r"libx26[45]|libsvtav1|libaom|libvpx", re.I)


# ---------- ticket kinds ----------
def run_ticket(M, kind, d, jd, sb, name):
    if kind == "qc":
        res = qc(name, d["file_sb"], d["spec"], jd)
        d.update(status="done", verdict=res["verdict"], result=res, finished=time.time(), started=d.get("started") or time.time()); return
    if kind == "ffmpeg":
        gpu = d["gpu"]; out_p, err_p = f"{jd}/logs/ffmpeg_{d['ticket']}.out", f"{jd}/logs/ffmpeg_{d['ticket']}.err"; tmo = d["timeout"]
        argv = d["argv"]; d.update(status="running", started=time.time()) if not gpu else None; M._save(d)
        if gpu:
            cmd = [M.GPU_LEASE, "run", "--class", "BATCH", "--tag", f"create-{M.CLIENT}-{d['job']}-ffmpeg", "--max-wait", str(d["max_wait"]), "--"] + _agent_cmd(name, argv, tmo, True)
            rc, out, err, lease = M.leased(d, cmd, out_p, err_p, d["max_wait"], tmo + 60)
        else:
            rc, out, err = sbx(name, argv, tmo); lease = None
            open(out_p, "w").write(out); open(err_p, "w").write(err)
        problems = []
        if rc != 0: problems.append(f"ffmpeg exit code {rc}")
        outs = [{"path": p, "bytes": os.path.getsize(p)} for p in d["outputs"] if os.path.isfile(p)]
        if not outs and d["outputs"]: problems.append("no output file was produced")
        nv = None
        if gpu:
            outpart = err.split("Output #0", 1)[-1] if "Output #0" in err else ""   # input metadata may mention libx264; only the output side counts
            mapping = err.split("Stream mapping:", 1)[-1].split("Press [q]", 1)[0] if "Stream mapping:" in err else ""
            nv = {"nvenc_in_log": bool(NVENC_MAP.search(mapping)) or bool(re.search(r"encoder\s*:\s*Lavc\S*\s+(?:h264|hevc|av1)_nvenc", outpart)),
                  "software_encoder_in_log": sorted(set(m.lower() for m in SOFT_ENC.findall(outpart + "\n" + mapping))), "lease": lease}
            if not lease: problems.append("no gpu-lease grant observed")
            if not nv["nvenc_in_log"]: problems.append("NVENC encoder not confirmed in the ffmpeg log")
            if nv["software_encoder_in_log"]: problems.append(f"software encoder fallback in log: {nv['software_encoder_in_log']}")
        tail = [l for l in err.strip().splitlines() if l.strip()][-8:]
        d.update(status="done" if not problems else "failed", verdict="PASS" if not problems else "FAIL", problems=problems, lease=lease,
                 queue_wait_s=(lease or {}).get("wait_s"), finished=time.time(), log=err_p,
                 result={"rc": rc, "outputs": outs, "nvenc": nv, "stderr_tail": tail}, error=None if not problems else "; ".join(problems)[:300])
        return
    raise ValueError(f"unknown ticket kind {kind}")


# ---------- MCP tools ----------
def register(mcp, M):
    def start(kind, job, payload, wait):
        jd, sb, _, name = M._job(job)
        t = uuid.uuid4().hex[:12]
        d = {"ticket": t, "client": M.CLIENT, "job": job, "blend": "scene.blend", "dirname": name, "kind": kind, "status": "queued", "created": time.time(), "pid": None, **payload}
        M._save(d); how = M._launch(M._tpath(t)); M._audit({"tool": kind, "job": job, "ticket": t, "ok": None, "note": f"queued ({how})"})
        end = time.time() + max(0, min(60, int(wait)))
        while time.time() < end:
            time.sleep(1); d = M._refresh(json.load(open(M._tpath(t))))
            if d["status"] in ("done", "failed"): break
        return json.dumps(M._view(d), ensure_ascii=False)

    @mcp.tool()
    def media_import(src: str, job: str = "main") -> str:
        """Copy a video from the H3 / ComfyUI output dirs (or one of your own job dirs) into job/inputs/. Max 4 GB."""
        jd, sb, _, name = M._job(job)
        try:
            rp = os.path.realpath(src); roots = [os.path.realpath(r) for r in IMPORT_ROOTS] + [os.path.realpath(f"{M.TOOL_OUT}/{n}") for n in os.listdir(M.TOOL_OUT) if n.startswith(f"create-{M.CLIENT}-")]
            if not any(rp.startswith(r + os.sep) for r in roots): raise ValueError("src is outside the allowed roots (H3 videos/exports, ComfyUI output, your own job dirs; symlinks leaving them are refused)")
            if not os.path.isfile(rp): raise ValueError("src is not a regular file")
            size = os.path.getsize(rp)
            if size > MAX_IMPORT: raise ValueError(f"file too large ({size} > 4 GB)")
            os.makedirs(f"{jd}/inputs", exist_ok=True); dst = f"{jd}/inputs/{re.sub(r'[^A-Za-z0-9_.-]', '_', os.path.basename(rp))}"
            if os.path.exists(dst): dst = f"{jd}/inputs/{uuid.uuid4().hex[:6]}_{os.path.basename(dst)}"
            shutil.copyfile(rp, dst)
        except (ValueError, OSError) as e:
            M._audit({"tool": "media_import", "job": job, "ok": False, "note": str(e)[:120]}); return json.dumps({"ok": False, "error": str(e)})
        M._audit({"tool": "media_import", "job": job, "ok": True, "bytes": size})
        return json.dumps({"ok": True, "file": dst, "bytes": size})

    @mcp.tool()
    def media_probe(file: str, job: str = "main", spec: str = "web_1080p") -> str:
        """ffprobe format check vs a spec (preset h3_clip|h3_preview|web_1080p or JSON: width,height,fps,vcodec[],pix_fmt[],a_rate[],a_channels[],dur[min,max],vfr). Also VFR, A/V duration and start_time diffs."""
        try:
            hp, sbp, name = resolve_in_job(M, job, file); sp = get_spec(spec)
        except (ValueError, OSError) as e: return json.dumps({"ok": False, "error": str(e)})
        M._access(name, +1)
        try: P = probe(name, sbp, sp)
        finally: M._access(name, -1)
        err = any(i["level"] == "Error" for i in P["items"])
        M._audit({"tool": "media_probe", "job": job, "ok": True, "verdict": "FAIL" if err else "PASS"})
        return json.dumps({"ok": True, "verdict": "FAIL" if err else "PASS", "items": P["items"], "info": P["info"]}, ensure_ascii=False)

    @mcp.tool()
    def media_qc(file: str, job: str = "main", spec: str = "web_1080p", wait: int = 55) -> str:
        """3-part QC: format, content (black/freeze/silence, -16 LUFS & true peak, full decode), sync (A/V offset <=1 frame; sync_marker=true measures flash vs beep). PASS/FAIL per part. Long files return a ticket: poll read_log(ticket)."""
        try:
            hp, sbp, name = resolve_in_job(M, job, file); sp = get_spec(spec)
        except (ValueError, OSError) as e: return json.dumps({"ok": False, "error": str(e)})
        return start("qc", job, {"file_sb": sbp, "spec": sp}, wait)

    @mcp.tool()
    def media_ffmpeg(args: list[str], job: str = "main", gpu: bool = False, wait: int = 55) -> str:
        """Run ffmpeg in the sandbox. args = ffmpeg arguments (no 'ffmpeg'); paths relative to the job dir; -f lavfi sources ok; no URLs. gpu=true for hevc_nvenc/h264_nvenc (gpu-lease). Returns done or a ticket: poll read_log(ticket)."""
        try:
            argv, outs, problems = check_ffmpeg_args(M, args, job, bool(gpu))
        except (ValueError, OSError) as e: return json.dumps({"ok": False, "error": str(e)})
        if problems:
            M._audit({"tool": "media_ffmpeg", "job": job, "ok": False, "note": "; ".join(problems)[:160]}); return json.dumps({"ok": False, "error": "refused", "problems": problems})
        return start("ffmpeg", job, {"argv": argv, "outputs": outs, "gpu": bool(gpu), "timeout": 900, "max_wait": 1800}, wait)
