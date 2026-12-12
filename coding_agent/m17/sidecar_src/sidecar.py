#!/usr/bin/env python3
"""ai-llm-sidecar (M17 D1): wire-format normalising reverse proxy 127.0.0.1:8082 -> 127.0.0.1:8080.  stdlib only.

* Every path except POST /v1/chat/completions is forwarded byte-for-byte in both directions (models, embeddings, /v1/messages ...).
* Chat completions: request mapped by normalize.normalize_request, response (SSE or JSON) by normalize.StreamNormalizer / normalize_response.
* SSE is forwarded event by event the moment it arrives (no buffering beyond a possible partial tag at the end of a text delta,
  and tool-call argument fragments which must be validated as a whole).
* Prompts and replies are never written to disk; the log has only: time, engine, path, stream flag, status, fixes, duration.
usage: sidecar.py [--listen-port 8082] [--upstream-port 8080] [--log-dir DIR]"""
import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import normalize as N  # noqa: E402
import tracebuf as TB  # noqa: E402  (M17 P1-2: in-memory trace + 127.0.0.1:8083 viewer)

PROFILES = ("q6", "fast", "iq3s", "iq3s-max", "fast-mx", "cydonia")
CHAT_PATHS = ("/v1/chat/completions", "/chat/completions")
A = None
TRACE = None
STATS = {"started": time.time(), "requests": 0, "chat": 0, "fixed": 0, "errors": 0}
_engine_cache = [0.0, "generic"]


def detect_engine():
    now = time.time()
    if now - _engine_cache[0] < 5:
        return _engine_cache[1]
    eng = "generic"
    try:
        for p in PROFILES:
            r = subprocess.run(["systemctl", "--user", "is-active", f"ai-llm-{p}.service"], capture_output=True, text=True, timeout=3)
            if r.stdout.strip() == "active":
                eng = p
                break
    except Exception:
        pass
    _engine_cache[0], _engine_cache[1] = now, eng
    return eng


def log_meta(rec):
    try:
        os.makedirs(A.log_dir, exist_ok=True)
        with open(os.path.join(A.log_dir, time.strftime("%Y%m%d") + ".jsonl"), "a") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def nodelay(w):
    s = w.get_extra_info("socket")
    if s is not None:
        try: s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception: pass


async def read_head(r):
    head = await r.readuntil(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")[:-2]
    return lines[0], [tuple(x.split(":", 1)) for x in lines[1:] if ":" in x]


def hdr(hdrs, name, default=""):
    n = name.lower()
    for k, v in hdrs:
        if k.strip().lower() == n:
            return v.strip()
    return default


async def read_req_body(r, hdrs):
    if "chunked" in hdr(hdrs, "transfer-encoding").lower():
        body = b""
        while True:
            n = int((await r.readline()).split(b";")[0].strip() or b"0", 16)
            if n == 0:
                while (await r.readline()) not in (b"\r\n", b""): pass
                return body
            body += await r.readexactly(n)
            await r.readexactly(2)
    n = int(hdr(hdrs, "content-length", "0") or 0)
    return await r.readexactly(n) if n else b""


def build_req(method, path, hdrs, body, host_port):
    skip = {"connection", "proxy-connection", "keep-alive", "transfer-encoding", "content-length", "expect", "host", "upgrade", "te"}
    out = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{host_port}"]
    out += [f"{k.strip()}: {v.strip()}" for k, v in hdrs if k.strip().lower() not in skip]
    out += ["Connection: close", f"Content-Length: {len(body)}"]
    return ("\r\n".join(out) + "\r\n\r\n").encode("latin-1") + body


async def pipe(r, w):
    try:
        while True:
            d = await r.read(65536)
            if not d: break
            w.write(d)
            await w.drain()
    except (ConnectionError, asyncio.CancelledError, OSError):
        pass
    finally:
        try: w.close()
        except Exception: pass


async def iter_body(r, hdrs):
    """Yield upstream body bytes as they arrive (de-chunked)."""
    if "chunked" in hdr(hdrs, "transfer-encoding").lower():
        while True:
            line = await r.readline()
            if not line: return
            n = int(line.split(b";")[0].strip() or b"0", 16)
            if n == 0:
                while (await r.readline()) not in (b"\r\n", b""): pass
                return
            data = await r.readexactly(n)
            await r.readexactly(2)
            yield data
    else:
        cl = hdr(hdrs, "content-length")
        left = int(cl) if cl else None
        while left is None or left > 0:
            d = await r.read(65536 if left is None else min(65536, left))
            if not d: return
            if left is not None: left -= len(d)
            yield d


def http_chunk(b):
    return f"{len(b):x}\r\n".encode() + b + b"\r\n"


async def send_json(cw, status, obj, extra=None):
    body = json.dumps(obj, ensure_ascii=False).encode()
    cw.write(f"HTTP/1.1 {status} X\r\ncontent-type: application/json\r\ncontent-length: {len(body)}\r\nconnection: close\r\n\r\n".encode() + body)
    await cw.drain()


async def handle_chat(cr, cw, method, path, hdrs, body):
    t0 = time.time()
    engine = detect_engine()
    rec = {"ts": time.strftime("%F %T"), "engine": engine, "path": path, "fixes": []}
    try:
        req = json.loads(body)
    except Exception:
        req = None
    if not isinstance(req, dict):                       # not JSON we understand: transparent
        return await passthrough(cr, cw, method, path, hdrs, body)
    stream = bool(req.get("stream"))
    tools = req.get("tools") if isinstance(req.get("tools"), list) else None
    req, rfix = N.normalize_request(req, engine)
    rec["fixes"] += rfix
    rec["stream"] = stream
    th = None
    try:   # M17 P1-2: in-memory trace only; failure here must never touch the chat path
        th = TRACE.begin(hdrs, req, engine, stream) if TRACE else None
    except Exception:
        th = None
    try:   # M17 D4: sizes only (no content is stored)
        msgs = req.get("messages") if isinstance(req.get("messages"), list) else []
        def _clen(m):
            c = m.get("content") if isinstance(m, dict) else None
            return len(c) if isinstance(c, str) else len(json.dumps(c, ensure_ascii=False)) if c else 0
        rec["req_bytes"] = len(body); rec["n_msgs"] = len(msgs); rec["n_tools"] = len(tools or [])
        rec["sys_chars"] = sum(_clen(m) for m in msgs if isinstance(m, dict) and m.get("role") in ("system", "developer"))
        rec["tools_chars"] = len(json.dumps(tools, ensure_ascii=False)) if tools else 0
    except Exception:
        pass
    ur, uw = await asyncio.open_connection("127.0.0.1", A.upstream_port)
    nodelay(uw)
    uw.write(build_req(method, path, hdrs, json.dumps(req, ensure_ascii=False).encode(), A.upstream_port))
    await uw.drain()
    try:
        status_line, uh = await read_head(ur)
        status = int(status_line.split(" ", 2)[1])
        rec["status"] = status
        ctype = hdr(uh, "content-type").lower()
        if status != 200 or not (("event-stream" in ctype) or ("json" in ctype)):
            raw_head = status_line + "\r\n" + "".join(f"{k}:{v}\r\n" for k, v in uh) + "\r\n"
            cw.write(raw_head.encode("latin-1"))
            async for d in iter_body_raw(ur):
                cw.write(d)
                await cw.drain()
            return
        if "event-stream" in ctype:
            cw.write(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream; charset=utf-8\r\ncache-control: no-cache\r\nx-accel-buffering: no\r\n"
                     b"transfer-encoding: chunked\r\nconnection: close\r\n\r\n")
            await cw.drain()
            await relay_sse(ur, uh, cw, N.StreamNormalizer(tools), rec, th)
        else:
            raw = b"".join([d async for d in iter_body(ur, uh)])
            try:
                obj, fx = N.normalize_response(json.loads(raw), tools)
                raw = json.dumps(obj, ensure_ascii=False).encode()
                rec["fixes"] += fx
                if th:
                    try: th.feed_response(obj)
                    except Exception: pass
            except Exception as ex:
                rec["fixes"].append("response_parse_failed")
                rec["err"] = type(ex).__name__
            cw.write(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: " + str(len(raw)).encode() + b"\r\nconnection: close\r\n\r\n" + raw)
            await cw.drain()
    finally:
        try: uw.close()
        except Exception: pass
        rec["ms"] = int((time.time() - t0) * 1000)
        if th:
            try: th.end(rec.get("status"), rec["ms"], rec.get("err"))
            except Exception: pass
        rec["fixes"] = sorted(set(rec["fixes"]))
        STATS["chat"] += 1
        if rec["fixes"]: STATS["fixed"] += 1
        log_meta(rec)


async def iter_body_raw(r):
    while True:
        d = await r.read(65536)
        if not d: return
        yield d


async def relay_sse(ur, uh, cw, norm, rec, th=None):
    buf = b""
    last = None
    done = False

    async def emit(objs):
        for o in objs:
            cw.write(http_chunk(b"data: " + json.dumps(o, ensure_ascii=False).encode() + b"\n\n"))
        await cw.drain()
        if th:
            for o in objs:
                try: th.feed_chunk(o)
                except Exception: pass

    async for piece in iter_body(ur, uh):
        buf += piece
        while True:
            i = buf.find(b"\n\n")
            j = buf.find(b"\r\n\r\n")
            if i < 0 and j < 0: break
            if j >= 0 and (i < 0 or j < i): ev, buf = buf[:j], buf[j + 4:]
            else: ev, buf = buf[:i], buf[i + 2:]
            for line in ev.decode("utf-8", "replace").split("\n"):
                line = line.rstrip("\r")
                if not line: continue
                if line.startswith(":"):
                    cw.write(http_chunk(line.encode() + b"\n\n")); await cw.drain(); continue
                if not line.startswith("data:"):
                    cw.write(http_chunk(line.encode() + b"\n\n")); await cw.drain(); continue
                d = line[5:].strip()
                if d == "[DONE]":
                    done = True
                    await emit(norm.end(last))
                    cw.write(http_chunk(b"data: [DONE]\n\n")); await cw.drain()
                    continue
                try:
                    o = json.loads(d)
                except Exception:
                    cw.write(http_chunk(line.encode() + b"\n\n")); await cw.drain(); rec["fixes"].append("sse_unparsed_passthrough"); continue
                if o.get("choices"): last = o
                await emit(norm.feed(o))
    if not done:
        await emit(norm.end(last))
        cw.write(http_chunk(b"data: [DONE]\n\n"))
    cw.write(b"0\r\n\r\n")
    await cw.drain()
    rec["fixes"] += norm.fixes


async def passthrough(cr, cw, method, path, hdrs, body):
    ur, uw = await asyncio.open_connection("127.0.0.1", A.upstream_port)
    nodelay(uw)
    uw.write(build_req(method, path, hdrs, body, A.upstream_port))
    await uw.drain()
    t = asyncio.ensure_future(pipe(ur, cw))
    try:
        await t
    finally:
        try: uw.close()
        except Exception: pass


async def passthrough_traced(cr, cw, method, path, hdrs, body):
    """POST /v1/messages (claude-local): bytes are forwarded unchanged; a copy is parsed for the trace (M17 P1-2)."""
    th = tap = None
    t0 = time.time()
    try:
        req = json.loads(body)
        th = TRACE.begin(hdrs, {"messages": req.get("messages"), "system": req.get("system")}, detect_engine(), bool(req.get("stream")), api="messages")
        tap = TB.AnthropicTap(th)
    except Exception:
        th = tap = None
    ur, uw = await asyncio.open_connection("127.0.0.1", A.upstream_port)
    nodelay(uw)
    uw.write(build_req(method, path, hdrs, body, A.upstream_port))
    await uw.drain()
    try:
        while True:
            d = await ur.read(65536)
            if not d: break
            cw.write(d)
            await cw.drain()
            if tap:
                try: tap.feed(d)
                except Exception: tap = None
    except (ConnectionError, OSError):
        pass
    finally:
        try: uw.close()
        except Exception: pass
        if th:
            try:
                if tap: tap.finish()
                th.end(tap.status if tap else None, int((time.time() - t0) * 1000))
            except Exception: pass


async def handle(cr, cw):
    nodelay(cw)
    try:
        line, hdrs = await read_head(cr)
        method, path, _ = line.split(" ", 2)
        if hdr(hdrs, "expect").lower() == "100-continue":
            cw.write(b"HTTP/1.1 100 Continue\r\n\r\n"); await cw.drain()
        body = await read_req_body(cr, hdrs)
        STATS["requests"] += 1
        bare = path.split("?")[0]
        if bare == "/__sidecar/health":
            return await send_json(cw, 200, {"ok": True, "engine": detect_engine(), "upstream": A.upstream_port, **STATS})
        if method == "POST" and bare in CHAT_PATHS:
            await handle_chat(cr, cw, method, path, hdrs, body)
        else:
            if method == "POST":   # M17 D4: size/path only, used to count requests of /v1/messages clients (claude-local)
                log_meta({"ts": time.strftime("%F %T"), "path": path, "passthrough": True, "req_bytes": len(body)})
            if method == "POST" and bare == "/v1/messages":
                await passthrough_traced(cr, cw, method, path, hdrs, body)
            else:
                await passthrough(cr, cw, method, path, hdrs, body)
    except (asyncio.IncompleteReadError, ConnectionError, asyncio.CancelledError, OSError):
        pass
    except Exception as ex:
        STATS["errors"] += 1
        log_meta({"ts": time.strftime("%F %T"), "error": type(ex).__name__})
        try:
            await send_json(cw, 502, {"error": {"message": "sidecar upstream error: " + type(ex).__name__, "type": "sidecar_error"}})
        except Exception:
            pass
    finally:
        try: cw.close()
        except Exception: pass


async def main():
    global TRACE
    TRACE = TB.TraceStore(A.trace_dir)
    tsrv = await TB.TraceServer(TRACE, os.path.join(os.path.dirname(os.path.abspath(__file__)), "trace_ui.html"), A.trace_port).start()
    print(f"trace viewer 127.0.0.1:{A.trace_port} (memory ring {TB.MAX_SESSIONS} sessions / {TB.MAX_BYTES >> 20} MB; disk only while recording)", flush=True)
    srv = await asyncio.start_server(handle, "127.0.0.1", A.listen_port, backlog=128)
    print(f"ai-llm-sidecar listening 127.0.0.1:{A.listen_port} -> 127.0.0.1:{A.upstream_port}", flush=True)
    async with srv:
        await srv.serve_forever()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--listen-port", type=int, default=8082)
    ap.add_argument("--upstream-port", type=int, default=8080)
    ap.add_argument("--trace-port", type=int, default=8083)
    ap.add_argument("--trace-dir", default="/mnt/c/ai_projects/workstation_ops/coding_agent/m17/witness/traces")
    ap.add_argument("--log-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs"))
    A = ap.parse_args()
    asyncio.run(main())
