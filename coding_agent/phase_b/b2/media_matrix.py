"""B2b 3a: 9 synthetic files (lavfi, generated through media_ffmpeg itself) -> media_qc, each must match its expected verdict."""
import asyncio, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from media_client import client, call, final
JOB = "mx"
SPEC = {"width": 1280, "height": 720, "fps": 30, "vcodec": ["h264"], "pix_fmt": ["yuv420p"], "a_rate": [48000], "a_channels": [2], "dur": [4, 20]}
MSPEC = {**SPEC, "sync_marker": True, "skip": ["black", "freeze", "silence", "loudness"]}
ENC = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-movflags", "+faststart"]
V = ["-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=10"]; A = ["-f", "lavfi", "-i", "sine=f=440:r=48000:d=10"]
async def gen(c, out, vin, ain, vf=None, af="", extra=()):
    a = list(vin) + list(ain) + (["-vf", vf] if vf else []) + (["-af", af] if af else []) + list(ENC) + list(extra) + [out]
    r = await final(c, await call(c, "media_ffmpeg", {"args": a, "job": JOB}))
    assert r.get("status") == "done", (out, r); return r
async def main():
    async with client() as c:
        # calibrate the sine to -16 LUFS
        await gen(c, "cal.mp4", V, A, af="aformat=channel_layouts=stereo,volume=-30dB")
        q = await final(c, await call(c, "media_qc", {"file": "cal.mp4", "job": JOB, "spec": json.dumps({**SPEC, "skip": ["black", "freeze", "silence"]})}))
        I = q["result"]["metrics"]["lufs"]; g = -30 + (-16 - I); print("calibration: -30 dB gave", I, "LUFS -> gain", round(g, 2), "dB")
        base = f"aformat=channel_layouts=stereo,volume={g:.2f}dB"
        await gen(c, "good.mp4", V, A, af=base)
        await gen(c, "black.mp4", V, A, vf="drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='between(t,4,6)'", af=base)
        await gen(c, "freeze.mp4", V, A, vf="loop=loop=89:size=1:start=120,trim=end_frame=300,setpts=N/30/TB", af=base)
        await gen(c, "silence.mp4", V, A, af=base + ",volume=enable='between(t,4,6)':volume=0")
        await gen(c, "loud.mp4", V, A, af=f"aformat=channel_layouts=stereo,volume={g + 10:.2f}dB")
        MV = ["-f", "lavfi", "-i", "color=c=black:s=1280x720:r=30:d=6"]
        for nm, delay in (("sync_late200.mp4", 2200), ("sync_ok.mp4", 2000)):
            await gen(c, nm, MV, ["-f", "lavfi", "-i", "sine=f=1000:r=48000:d=0.2"], vf="drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='eq(n,60)'",
                      af=f"adelay={delay}|{delay},apad=whole_dur=6,aformat=channel_layouts=stereo")
        await gen(c, "vfr.mp4", V, A, vf="select='lt(mod(n,5),3)'", af=base, extra=("-fps_mode", "vfr"))
        data = open(os.path.expanduser("~/.nothing"), "rb").read() if False else None
        jd = f"/mnt/c/ai_projects/agent_work/tool_out/create-probe-{JOB}"
        b = open(f"{jd}/good.mp4", "rb").read(); open(f"{jd}/truncated.mp4", "wb").write(b[: int(len(b) * 0.55)])
        cases = [("good.mp4", SPEC, "PASS"), ("black.mp4", SPEC, "FAIL"), ("freeze.mp4", SPEC, "FAIL"), ("silence.mp4", SPEC, "FAIL"), ("loud.mp4", SPEC, "FAIL"),
                 ("sync_late200.mp4", MSPEC, "FAIL"), ("sync_ok.mp4", MSPEC, "PASS"), ("vfr.mp4", SPEC, "FAIL"), ("truncated.mp4", SPEC, "FAIL")]
        out = []
        for f, sp, exp in cases:
            r = await final(c, await call(c, "media_qc", {"file": f, "job": JOB, "spec": json.dumps(sp)}))
            res = r.get("result") or {}; secs = res.get("sections", {})
            row = {"file": f, "expected": exp, "verdict": res.get("verdict", "ERROR"), "match": res.get("verdict") == exp,
                   "sections": {k: v["verdict"] for k, v in secs.items()}, "metrics": res.get("metrics"),
                   "errors": [f'{k}:{i["msg"]}' for k, v in secs.items() for i in v["items"] if i["level"] == "Error"]}
            out.append(row); print(f, exp, "->", row["verdict"], row["sections"], row["errors"][:3], row["metrics"])
        print("ALL_MATCH" if all(x["match"] for x in out) else "MISMATCH")
        json.dump(out, open("media_matrix.json", "w"), indent=1, ensure_ascii=False)
asyncio.run(main())
