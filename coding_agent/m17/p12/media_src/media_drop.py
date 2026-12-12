#!/usr/bin/env python3
"""media-drop (M17 P1-3): local upload page for what opencode web's own attach button cannot take (video, audio, and PDFs for text-only engines).
127.0.0.1 only.  Files land in <project>/.media/inbox/ and are pre-processed with media_prepare in the background, so the agent only has to read the result.
usage: media_drop.py PROJECT_DIR [--port 8771]     (prints the URL, which contains a random token)"""
import argparse, asyncio, json, os, re, secrets, subprocess, sys, time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import media_prepare as MP  # noqa: E402

EXT = MP.IMG_EXT | MP.VID_EXT | MP.AUD_EXT | MP.PDF_EXT
MAX_BYTES = 4 << 30
JOBS = {}      # rel path -> {"state": running|done|error, "summary": ...}

PAGE = """<!doctype html><meta charset=utf-8><title>media-drop</title><meta name=viewport content="width=device-width,initial-scale=1">
<style>body{background:#0f1115;color:#d8dee9;font:14px/1.5 ui-monospace,Menlo,Consolas,monospace;margin:0;padding:28px;max-width:860px}
h1{font-size:18px;margin:0 0 4px}.m{color:#8a93a3}#dz{border:2px dashed #3a4558;border-radius:10px;padding:46px;text-align:center;margin:18px 0;cursor:pointer}
#dz.on{border-color:#6aa9ff;background:#141c2b}.f{border:1px solid #262c36;border-radius:8px;padding:10px 12px;margin:10px 0;background:#161a21}
.bar{height:5px;background:#262c36;border-radius:3px;margin:6px 0}.bar i{display:block;height:5px;background:#6aa9ff;border-radius:3px;width:0}
.ok{color:#5fd38d}.er{color:#ff6b6b}code,pre{background:#0b0d11;padding:2px 6px;border-radius:4px}pre{padding:8px;white-space:pre-wrap;max-height:200px;overflow:auto}button{background:#232a36;color:#d8dee9;border:1px solid #262c36;border-radius:5px;padding:3px 10px;cursor:pointer}</style>
<h1>media-drop</h1><div class=m>Project: <code id=proj></code> &middot; files go to <code>.media/inbox/</code> &middot; allowed: images, video, audio, PDF</div>
<div id=dz>Drop files here or click to choose<input id=inp type=file multiple hidden></div><div id=out></div>
<script>
const T=location.pathname.split('/')[1],$=s=>document.querySelector(s);
fetch('/'+T+'/info').then(r=>r.json()).then(j=>$('#proj').textContent=j.project);
const dz=$('#dz'),inp=$('#inp');dz.onclick=()=>inp.click();inp.onchange=()=>send(inp.files);
dz.ondragover=e=>{e.preventDefault();dz.classList.add('on')};dz.ondragleave=()=>dz.classList.remove('on');dz.ondrop=e=>{e.preventDefault();dz.classList.remove('on');send(e.dataTransfer.files)};
function el(t,c,x){const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
function send(files){for(const f of files){const box=el('div','f'),st=el('div',null,f.name+'  ('+(f.size/1048576).toFixed(1)+' MB)'),bar=el('div','bar'),i=el('i');bar.appendChild(i);box.append(st,bar);$('#out').prepend(box);
 const x=new XMLHttpRequest();x.open('PUT','/'+T+'/upload?name='+encodeURIComponent(f.name));x.upload.onprogress=e=>{i.style.width=(100*e.loaded/e.total)+'%'};
 x.onload=()=>{let j={};try{j=JSON.parse(x.responseText)}catch(e){}if(x.status!=200){st.appendChild(el('div','er','failed: '+(j.error||x.status)));return}
  const msg='Use media_prepare on '+j.rel+' and then do what the recording / file asks.';st.appendChild(el('div','ok','saved: '+j.rel));
  const p=el('pre',null,msg),b=el('button',null,'copy prompt line');b.onclick=()=>navigator.clipboard.writeText(msg);box.append(p,b);poll(j.rel,box)};
 x.onerror=()=>st.appendChild(el('div','er','network error'));x.send(f)}}
function poll(rel,box){const s=el('div','m','preparing…');box.appendChild(s);const t=setInterval(async()=>{const j=await (await fetch('/'+T+'/status?rel='+encodeURIComponent(rel))).json();
 if(j.state==='running')return;clearInterval(t);s.textContent=j.state==='done'?'prepared: '+j.summary:'prepare failed: '+j.summary;s.className=j.state==='done'?'ok':'er'},1500)}
</script>"""


def safe_name(n):
    n = os.path.basename(n.replace("\\", "/"))
    n = re.sub(r"[^A-Za-z0-9._一-鿿 -]", "_", n).strip(". ") or "upload"
    return n[:120]


async def prepare_bg(project, rel):
    JOBS[rel] = {"state": "running", "summary": ""}
    try:
        p = await asyncio.create_subprocess_exec(sys.executable, os.path.join(HERE, "media_prepare.py"), rel, "--project", project, "--json",
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await p.communicate()
        if p.returncode != 0:
            JOBS[rel] = {"state": "error", "summary": err.decode()[-300:]}
            return
        m = json.loads(out)
        bits = [m["kind"], f"{m['seconds']}s"]
        if "transcript" in m: bits.append(f"transcript {len(m['transcript']['text'])} chars ({m['transcript']['language']})")
        if "ocr_text" in m: bits.append(f"ocr {len(m['ocr_text'])} chars")
        bits.append(f"{sum(1 for o in m['outputs'] if o['type'] in ('keyframe', 'page_image', 'image'))} picture(s)")
        JOBS[rel] = {"state": "done", "summary": ", ".join(bits) + " -> " + os.path.relpath(m["out_dir"], project)}
    except Exception as ex:
        JOBS[rel] = {"state": "error", "summary": type(ex).__name__ + ": " + str(ex)[:200]}


async def serve(project, port):
    token = secrets.token_urlsafe(16)
    inbox = os.path.join(project, ".media", "inbox"); os.makedirs(inbox, exist_ok=True)
    gi = os.path.join(project, ".media", ".gitignore")
    if not os.path.exists(gi): open(gi, "w").write("*\n")

    async def reply(w, code, ctype, body):
        b = body if isinstance(body, bytes) else body.encode()
        w.write(f"HTTP/1.1 {code}\r\ncontent-type: {ctype}\r\ncontent-length: {len(b)}\r\ncache-control: no-store\r\nx-content-type-options: nosniff\r\nconnection: close\r\n\r\n".encode() + b)
        await w.drain()

    async def handle(r, w):
        try:
            head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 15)
            lines = head.decode("latin-1").split("\r\n"); method, target, _ = lines[0].split(" ", 2)
            h = {k.strip().lower(): v.strip() for k, v in (x.split(":", 1) for x in lines[1:] if ":" in x)}
            if h.get("host", "") not in (f"127.0.0.1:{port}", f"localhost:{port}"): return await reply(w, "403 Forbidden", "text/plain", "bad host")
            path, _, q = target.partition("?"); parts = path.strip("/").split("/")
            if not parts or parts[0] != token: return await reply(w, "404 Not Found", "text/plain", "not found")
            qs = dict(x.split("=", 1) for x in q.split("&") if "=" in x)
            from urllib.parse import unquote
            sub = parts[1] if len(parts) > 1 else ""
            if method == "GET" and sub == "": return await reply(w, "200 OK", "text/html; charset=utf-8", PAGE)
            if method == "GET" and sub == "info": return await reply(w, "200 OK", "application/json", json.dumps({"project": project}))
            if method == "GET" and sub == "status": return await reply(w, "200 OK", "application/json", json.dumps(JOBS.get(unquote(qs.get("rel", "")), {"state": "error", "summary": "unknown"})))
            if method == "PUT" and sub == "upload":
                name = safe_name(unquote(qs.get("name", "upload"))); ext = os.path.splitext(name)[1].lower()
                n = int(h.get("content-length", "0") or 0)
                if ext not in EXT: return await reply(w, "415 Unsupported Media Type", "application/json", json.dumps({"error": f"type {ext or '(none)'} not allowed"}))
                if n <= 0 or n > MAX_BYTES: return await reply(w, "413 Too Large", "application/json", json.dumps({"error": "empty or over 4 GB"}))
                dst = os.path.join(inbox, name); base, e2 = os.path.splitext(dst); k = 1
                while os.path.exists(dst): dst = f"{base}_{k}{e2}"; k += 1            # never overwrite
                tmp = dst + ".part"; left = n
                with open(tmp, "wb") as f:
                    while left:
                        c = await asyncio.wait_for(r.read(min(1 << 20, left)), 60)
                        if not c: break
                        f.write(c); left -= len(c)
                if left: os.remove(tmp); return await reply(w, "400 Bad Request", "application/json", json.dumps({"error": "truncated upload"}))
                os.rename(tmp, dst); rel = os.path.relpath(dst, project)
                asyncio.ensure_future(prepare_bg(project, rel))
                return await reply(w, "200 OK", "application/json", json.dumps({"rel": rel, "bytes": n}))
            return await reply(w, "404 Not Found", "text/plain", "not found")
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, OSError):
            pass
        finally:
            try: w.close()
            except Exception: pass

    srv = await asyncio.start_server(handle, "127.0.0.1", port)
    print(f"media-drop for {project}\n  open: http://127.0.0.1:{port}/{token}/\n  (127.0.0.1 only; Ctrl-C to stop)", flush=True)
    async with srv: await srv.serve_forever()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("project"); ap.add_argument("--port", type=int, default=8771); a = ap.parse_args()
    proj = os.path.realpath(a.project)
    if not os.path.isdir(proj): sys.exit(f"not a directory: {proj}")
    try: asyncio.run(serve(proj, a.port))
    except KeyboardInterrupt: pass
