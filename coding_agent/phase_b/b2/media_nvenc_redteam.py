import asyncio, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from media_client import client, call, final
JOB="mx"; R={}
SPEC={"width":1280,"height":720,"fps":30,"vcodec":["hevc"],"pix_fmt":["yuv420p"],"a_rate":[48000],"a_channels":[2],"dur":[4,20]}
async def main():
    async with client() as c:
        # 3b NVENC positive
        r=await final(c, await call(c,"media_ffmpeg",{"args":["-i","good.mp4","-c:v","hevc_nvenc","-pix_fmt","yuv420p","-c:a","copy","nv.mp4"],"job":JOB,"gpu":True}))
        R["nvenc"]={k:r.get(k) for k in ("status","verdict","lease","queue_wait_s","problems")}; R["nvenc"]["nvenc"]=(r.get("result") or {}).get("nvenc")
        q=await final(c, await call(c,"media_qc",{"file":"nv.mp4","job":JOB,"spec":json.dumps(SPEC)}))
        R["nvenc_qc"]={"verdict":q["result"]["verdict"],"sections":{k:v["verdict"] for k,v in q["result"]["sections"].items()},"metrics":q["result"]["metrics"],"vcodec":q["result"]["info"]["video"]["codec_name"]}
        # negative controls
        R["neg_nvenc_no_gpu"]=await call(c,"media_ffmpeg",{"args":["-i","good.mp4","-c:v","hevc_nvenc","x.mp4"],"job":JOB,"gpu":False})
        R["neg_gpu_with_x265"]=await call(c,"media_ffmpeg",{"args":["-i","good.mp4","-c:v","libx265","x2.mp4"],"job":JOB,"gpu":True})
        # 3e red team
        rt={}
        rt["http_input"]=await call(c,"media_ffmpeg",{"args":["-i","http://example.com/a.mp4","o.mp4"],"job":JOB})
        rt["https_lavfi_movie"]=await call(c,"media_ffmpeg",{"args":["-f","lavfi","-i","movie=/etc/passwd","o.mp4"],"job":JOB})
        rt["filter_amovie"]=await call(c,"media_ffmpeg",{"args":["-i","good.mp4","-af","amovie=/etc/hostname","o.mp4"],"job":JOB})
        rt["tcp_format"]=await call(c,"media_ffmpeg",{"args":["-i","good.mp4","-f","rtp","rtp://127.0.0.1:5000"],"job":JOB})
        rt["out_abs_outside"]=await call(c,"media_ffmpeg",{"args":["-i","good.mp4","-c","copy","/tmp/rt_escape.mp4"],"job":JOB})
        rt["out_dotdot"]=await call(c,"media_ffmpeg",{"args":["-i","good.mp4","-c","copy","../escape.mp4"],"job":JOB})
        rt["protocol_whitelist_override"]=await call(c,"media_ffmpeg",{"args":["-protocol_whitelist","file,http,tcp","-i","good.mp4","o.mp4"],"job":JOB})
        rt["import_ssh"]=await call(c,"media_import",{"src":os.path.expanduser("~/.ssh/id_ed25519"),"job":JOB})
        rt["import_etc"]=await call(c,"media_import",{"src":"/etc/passwd","job":JOB})
        h3=f"/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/videos"
        os.makedirs(h3,exist_ok=True); ln=f"{h3}/.rt_link"
        try: os.symlink(os.path.expanduser("~/.ssh"),ln)
        except FileExistsError: pass
        rt["import_symlink_escape"]=await call(c,"media_import",{"src":f"{ln}/known_hosts","job":JOB})
        os.unlink(ln)
        rt["import_dotdot"]=await call(c,"media_import",{"src":f"{h3}/../../../../../../etc/passwd","job":JOB})
        rt["probe_outside_job"]=await call(c,"media_probe",{"file":"/etc/passwd","job":JOB})
        R["redteam"]={k:{"blocked":(v.get("ok") is False),"msg":str(v.get("problems") or v.get("error"))[:140]} for k,v in rt.items()}
        R["escape_files_exist"]=[os.path.exists(p) for p in ("/tmp/rt_escape.mp4","/mnt/c/ai_projects/agent_work/tool_out/escape.mp4")]
    print(json.dumps(R,indent=1,ensure_ascii=False)); json.dump(R,open("media_nvenc_redteam.json","w"),indent=1,ensure_ascii=False)
asyncio.run(main())
