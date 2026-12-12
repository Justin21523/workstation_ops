"""tracebuf.py (M17 P1-2): in-memory trace ring buffer + 127.0.0.1:8083 viewer for ai-llm-sidecar.  stdlib only.

* Memory only: last MAX_SESSIONS sessions, MAX_BYTES total.  Nothing touches disk unless recording was switched on
  (POST /api/record {"on":true,"tag":...} from ai-witness); then each event of every session is appended to
  <TRACE_DIR>/<tag>/<session>.jsonl until recording is switched off.
* Every hook is wrapped by the caller in try/except: a trace bug must never affect the chat path.
"""
import asyncio
import hashlib
import json
import os
import re
import time
from collections import OrderedDict

MAX_SESSIONS = 50
MAX_BYTES = 64 * 1024 * 1024
CAP_REASON = 512 * 1024
CAP_CONTENT = 256 * 1024
CAP_ARGS = 64 * 1024
CAP_RESULT = 2048
CAP_RESULT_FULL = 32768
NEW_SESSION_GAP_S = 600

_BASH_FUNC_NOISE_RE = re.compile(
    r"^.*(?:error importing function definition|syntax error: unexpected end of file from `\{' command on line 0).*$",
    re.M,
)
_EXPLICIT_ERR_RE = re.compile(
    r"(?:\[is_error\]\s*$|command exited with code [1-9]\d*|process exited with code [1-9]\d*|"
    r"\bexited with (?:status |code )?[1-9]\d*\b|\bexit code:? *[1-9]\d*\b|"
    r"traceback \(most recent call last\):|\b(?:SyntaxError|ReferenceError|TypeError|ModuleNotFoundError|ImportError|AssertionError|ENOENT|EACCES|PermissionError):|"
    r"^\s*(?:Error|ERROR|FATAL|Fatal):|\bcommand not found\b|\bpermission denied\b|"
    r"\bno such file or directory\b|\bstatus:\s*[45]\d\d\b)",
    re.I | re.M,
)


def is_tool_error(txt):
    """Identify genuine tool failures without false positives on harmless bash function warnings or '0 failed' summaries."""
    if not txt:
        return False
    if txt.rstrip().endswith("[is_error]"):
        return True
    cleaned = _BASH_FUNC_NOISE_RE.sub("", txt).strip()
    if not cleaned:
        return False
    # Check full text for explicit exit codes / tracebacks, and head for line-anchored Error: prefixes
    return bool(_EXPLICIT_ERR_RE.search(cleaned[:4000]))


def detect_cli(ua, headers_lc):
    """Label = CLI name plus the version found in the User-Agent (so pi 1.5.2 / pi 1.9.1 and opencode 1.x / 2.x stay distinguishable)."""
    u = (ua or "").lower()
    ver = re.search(r"(\d+\.\d+\.\d+)", u)
    v = " " + ver.group(1) if ver else ""
    if "opencode" in u: return "opencode" + v
    if "claude-cli" in u or "claude-code" in u or "claude_code" in u or ("anthropic" in u and "claude" in u): return "claude-local" + v
    if "hermes" in u or u.startswith("openai/python"): return "hermes-local" + v   # hermes is the only openai-python client among the five
    if "omp/" in u or "oh-my-pi" in u or u.startswith("omp"): return "omp-local" + v
    if u.startswith("pi/") or "pi-coding-agent" in u or u.startswith("pi "): return "pi" + v
    if "x-opencode-session" in headers_lc or "x-opencode-request" in headers_lc: return "opencode"
    if "x-stainless-lang" in headers_lc: return "openai-sdk(" + (ua or "?")[:40] + ")"
    return "unknown(" + (ua or "-")[:40] + ")"


def _text_of(c):
    if isinstance(c, str): return c
    if isinstance(c, list):
        out = []
        for p in c:
            if isinstance(p, dict):
                if p.get("type") in ("text", "input_text", "output_text"): out.append(str(p.get("text", "")))
                elif p.get("type") in ("image_url", "image", "input_image"): out.append("[image]")
                elif p.get("type") == "tool_result": out.append(_text_of(p.get("content")))
                elif "text" in p: out.append(str(p["text"]))
        return "\n".join(out)
    return "" if c is None else json.dumps(c, ensure_ascii=False)


def _cap(s, n):
    return s if len(s) <= n else s[:n] + f"\n…[truncated {len(s) - n} chars]"


def _tool_results(msgs):
    """role=tool messages (or anthropic tool_result blocks) after the last assistant message -> [(id, text)]."""
    out = []
    for m in reversed(msgs):
        if not isinstance(m, dict): continue
        role = m.get("role")
        if role == "assistant": break
        if role == "tool":
            out.append((m.get("tool_call_id") or m.get("id") or "", _text_of(m.get("content"))))
        elif role == "user" and isinstance(m.get("content"), list):
            for p in m["content"]:
                if isinstance(p, dict) and p.get("type") == "tool_result":
                    out.append((p.get("tool_use_id", ""), _text_of(p.get("content")) + ("" if not p.get("is_error") else "\n[is_error]")))
    out.reverse()
    return out


class Turn:
    __slots__ = ("idx", "ts", "t0", "engine", "stream", "api", "status", "reasoning", "content", "calls", "usage", "ttft_ms", "ms",
                 "tps", "chunks", "done", "err", "n_msgs", "_calls_by_i", "_idx_of", "bytes")

    def __init__(self, idx, engine, stream, api, n_msgs):
        self.idx, self.ts, self.t0 = idx, time.time(), time.time()
        self.engine, self.stream, self.api, self.n_msgs = engine, stream, api, n_msgs
        self.status = None; self.reasoning = ""; self.content = ""; self.calls = []; self.usage = {}
        self.ttft_ms = None; self.ms = None; self.tps = None; self.chunks = 0; self.done = False; self.err = None
        self._calls_by_i = {}; self._idx_of = {}; self.bytes = 0

    def to_dict(self):
        return {"idx": self.idx, "ts": self.ts, "engine": self.engine, "stream": self.stream, "api": self.api, "status": self.status,
                "reasoning": self.reasoning, "content": self.content, "calls": self.calls, "usage": self.usage, "ttft_ms": self.ttft_ms,
                "ms": self.ms, "tps": self.tps, "done": self.done, "err": self.err, "n_msgs": self.n_msgs}


class Session:
    def __init__(self, sid, cli, ua, title, role="", parent="", agent_id="", task=""):
        self.sid, self.cli, self.ua, self.title = sid, cli, ua, title
        self.role, self.parent, self.agent_id, self.task = role, parent, agent_id, task
        self.t_first = self.t_last = time.time()
        self.turns = []
        self.last_n_msgs = 0
        self.bytes = 0
        self.seen_results = set()

    def summary(self):
        last = self.turns[-1] if self.turns else None
        ncalls = sum(len(t.calls) for t in self.turns)
        nerr = sum(1 for t in self.turns for c in t.calls if (c.get("result") or {}).get("err")) + sum(1 for t in self.turns if t.err)
        return {"sid": self.sid, "cli": self.cli, "title": self.title, "role": self.role, "parent": self.parent,
                "agent_id": self.agent_id, "task": self.task, "t_first": self.t_first, "t_last": self.t_last,
                "turns": len(self.turns), "calls": ncalls, "errors": nerr,
                "engine": last.engine if last else "", "live": bool(last and not last.done), "bytes": self.bytes}

    def full(self):
        d = self.summary(); d["ua"] = self.ua; d["turn_list"] = [t.to_dict() for t in self.turns]
        return d


class TurnHandle:
    """Per-request recorder.  All methods are cheap and exception-safe by caller."""

    def __init__(self, store, sess, turn):
        self.s, self.sess, self.t = store, sess, turn

    def _add(self, n):
        n *= 2; self.t.bytes += n; self.sess.bytes += n; self.s.total += n

    def reasoning(self, d):
        if not d: return
        t = self.t
        if self.s._first(t): pass
        if len(t.reasoning) < CAP_REASON:
            t.reasoning += d; self._add(len(d))
        t.chunks += 1
        self.s.emit({"t": "reasoning", "sid": self.sess.sid, "turn": t.idx, "d": d})

    def text(self, d):
        if not d: return
        t = self.t
        self.s._first(t)
        if len(t.content) < CAP_CONTENT:
            t.content += d; self._add(len(d))
        t.chunks += 1
        self.s.emit({"t": "content", "sid": self.sess.sid, "turn": t.idx, "d": d})

    def tool_delta(self, i, tid, name, args_piece):
        t = self.t
        self.s._first(t)
        c = t._calls_by_i.get(i)
        if c is None:
            c = {"id": tid or "", "name": name or "", "arguments": "", "result": None}
            t._calls_by_i[i] = c; t.calls.append(c); c_n = len(t.calls) - 1
            t._idx_of[id(c)] = c_n
            self.s.emit({"t": "tool_call", "sid": self.sess.sid, "turn": t.idx, "i": c_n, "id": c["id"], "name": c["name"]})
        if tid and not c["id"]: c["id"] = tid
        if name and not c["name"]: c["name"] = name
        if args_piece and len(c["arguments"]) < CAP_ARGS:
            c["arguments"] += args_piece; self._add(len(args_piece))
        self.s.emit({"t": "tool_args", "sid": self.sess.sid, "turn": t.idx, "i": t._idx_of[id(c)], "id": c["id"], "name": c["name"], "d": args_piece or ""})

    def feed_chunk(self, o):
        """normalized chat.completion.chunk"""
        for ch in o.get("choices") or []:
            d = ch.get("delta") or {}
            self.reasoning(d.get("reasoning_content") or d.get("reasoning") or "")
            self.text(d.get("content") or "")
            for tc in d.get("tool_calls") or []:
                fn = tc.get("function") or {}
                self.tool_delta(tc.get("index", 0), tc.get("id"), fn.get("name"), fn.get("arguments"))
            if ch.get("finish_reason"): self.t.usage["finish"] = ch["finish_reason"]
        self._usage(o)

    def feed_response(self, obj):
        """normalized non-stream chat.completion"""
        for ch in obj.get("choices") or []:
            m = ch.get("message") or {}
            self.reasoning(m.get("reasoning_content") or m.get("reasoning") or "")
            self.text(m.get("content") or "")
            for i, tc in enumerate(m.get("tool_calls") or []):
                fn = tc.get("function") or {}
                self.tool_delta(i, tc.get("id"), fn.get("name"), fn.get("arguments"))
            if ch.get("finish_reason"): self.t.usage["finish"] = ch["finish_reason"]
        self._usage(obj)

    def _usage(self, o):
        u, tm, t = o.get("usage"), o.get("timings"), self.t
        if isinstance(u, dict):
            t.usage["prompt"] = u.get("prompt_tokens", t.usage.get("prompt")); t.usage["completion"] = u.get("completion_tokens", t.usage.get("completion"))
        if isinstance(tm, dict):
            t.usage.setdefault("prompt", tm.get("prompt_n")); t.usage.setdefault("completion", tm.get("predicted_n"))
            if tm.get("predicted_per_second"): t.tps = round(float(tm["predicted_per_second"]), 1)
            if tm.get("cache_n") is not None: t.usage["cached"] = tm.get("cache_n")

    # anthropic /v1/messages tap
    def feed_anthropic_event(self, ev):
        ty = ev.get("type")
        if ty == "content_block_start":
            cb = ev.get("content_block") or {}
            if cb.get("type") == "tool_use":
                self.tool_delta(ev.get("index", 0), cb.get("id"), cb.get("name"), "")
            self._anth_kind = getattr(self, "_anth_kind", {}); self._anth_kind[ev.get("index", 0)] = cb.get("type")
        elif ty == "content_block_delta":
            d = ev.get("delta") or {}
            dt = d.get("type")
            if dt == "thinking_delta": self.reasoning(d.get("thinking", ""))
            elif dt == "text_delta": self.text(d.get("text", ""))
            elif dt == "input_json_delta": self.tool_delta(ev.get("index", 0), None, None, d.get("partial_json", ""))
        elif ty == "message_start":
            u = (ev.get("message") or {}).get("usage") or {}
            if u.get("input_tokens") is not None: self.t.usage["prompt"] = u["input_tokens"]
        elif ty == "message_delta":
            u = ev.get("usage") or {}
            if u.get("output_tokens") is not None: self.t.usage["completion"] = u["output_tokens"]
            if u.get("input_tokens") is not None: self.t.usage["prompt"] = u["input_tokens"]
            sr = (ev.get("delta") or {}).get("stop_reason")
            if sr: self.t.usage["finish"] = sr

    def end(self, status, ms, err=None):
        t = self.t
        t.status, t.ms, t.done = status, ms, True
        if err: t.err = err
        if status and status != 200 and not t.err: t.err = f"HTTP {status}"
        comp = t.usage.get("completion")
        if comp is None and t.chunks:
            t.usage["completion"] = comp = t.chunks; t.usage["approx"] = True
        if t.tps is None and comp and ms:
            gen_ms = ms - (t.ttft_ms or 0)
            if gen_ms > 50: t.tps = round(comp * 1000.0 / gen_ms, 1)
        self.sess.t_last = time.time()
        self.s.emit({"t": "turn_end", "sid": self.sess.sid, "turn": t.idx, "status": status, "ms": ms, "ttft_ms": t.ttft_ms, "tps": t.tps,
                     "usage": t.usage, "err": t.err})
        self.s.evict()


class TraceStore:
    def __init__(self, trace_dir):
        self.sessions = OrderedDict()
        self.total = 0
        self.subs = set()
        self.trace_dir = trace_dir
        self.rec = None        # {"tag","dir","files":{sid:fh},"t0","events"}
        self.seq = 0

    # ---- session / turn creation -------------------------------------------------
    def begin(self, hdrs, req, engine, stream, api="chat"):
        ua = ""; hl = {}
        for k, v in hdrs:
            k = k.strip().lower(); v = v.strip()
            hl[k] = v
            if k == "user-agent": ua = v
        cli = detect_cli(ua, hl)
        role = hl.get("x-agent-role", "")[:64]
        parent = hl.get("x-parent-session", "")[:96]
        agent_id = hl.get("x-agent-id", "")[:64]
        task = hl.get("x-agent-task", "")[:120]
        msgs = req.get("messages") if isinstance(req.get("messages"), list) else []
        first_user = next((_text_of(m.get("content")) for m in msgs if isinstance(m, dict) and m.get("role") == "user"), "")
        sysmsg = next((_text_of(m.get("content")) for m in msgs if isinstance(m, dict) and m.get("role") in ("system", "developer")), "")
        if not sysmsg and req.get("system"): sysmsg = _text_of(req.get("system"))
        lane_tag = ("\x00" + role + "\x00" + parent + "\x00" + agent_id) if (role or parent or agent_id) else ""
        key = hashlib.sha1((cli + lane_tag + "\x00" + first_user[:2000] + "\x00" + sysmsg[:300]).encode("utf-8", "replace")).hexdigest()[:10]
        n = len(msgs)
        sess = None
        for sid in reversed(self.sessions):
            if sid.startswith(key + "-"):
                s = self.sessions[sid]
                if n > s.last_n_msgs and time.time() - s.t_last < NEW_SESSION_GAP_S:
                    sess = s
                break
        if sess is None:
            self.seq += 1
            sid = f"{key}-{self.seq}"
            tt = re.sub(r"<system-reminder>.*?</system-reminder>", "", first_user, flags=re.S).strip() or first_user.strip()
            title = (tt.replace("\n", " ")[:90]) or "(no user text)"
            sess = Session(sid, cli, ua[:120], title, role=role, parent=parent, agent_id=agent_id, task=task)
            self.sessions[sid] = sess
            self.emit({"t": "session", "s": sess.summary()})
        else:
            if role and not sess.role: sess.role = role
            if parent and not sess.parent: sess.parent = parent
            if agent_id and not sess.agent_id: sess.agent_id = agent_id
            if task and not sess.task: sess.task = task
        self.sessions.move_to_end(sess.sid)
        sess.last_n_msgs = n
        turn = Turn(len(sess.turns), engine, stream, api, n)
        sess.turns.append(turn)
        # results of the previous turn's tool calls
        for tid, txt in _tool_results(msgs):
            if (tid, len(sess.turns)) in sess.seen_results: continue
            self._attach_result(sess, tid, txt)
        self.emit({"t": "turn_start", "sid": sess.sid, "turn": turn.idx, "ts": turn.ts, "engine": engine, "stream": stream, "api": api,
                   "cli": cli, "title": sess.title, "role": sess.role, "parent": sess.parent, "agent_id": sess.agent_id, "task": sess.task, "n_msgs": n})
        return TurnHandle(self, sess, turn)

    def _attach_result(self, sess, tid, txt):
        for t in reversed(sess.turns[:-1]):
            for ci, c in enumerate(t.calls):
                if c["result"] is None and (c["id"] == tid or (not tid and not c["id"])):
                    err = is_tool_error(txt)
                    lines = txt.count("\n") + (1 if txt else 0)
                    res_obj = {"text": _cap(txt, CAP_RESULT), "err": err, "len": len(txt), "lines": lines, "ts": time.time()}
                    if len(txt) > CAP_RESULT:
                        res_obj["full"] = _cap(txt, CAP_RESULT_FULL)
                        n = len(res_obj["text"]) + len(res_obj["full"])
                    else:
                        n = len(res_obj["text"])
                    c["result"] = res_obj
                    sess.bytes += n; self.total += n
                    self.emit({"t": "tool_result", "sid": sess.sid, "turn": t.idx, "i": ci, "id": c["id"], **c["result"]})
                    return

    def _first(self, t):
        if t.ttft_ms is None:
            t.ttft_ms = int((time.time() - t.t0) * 1000)
        return True

    # ---- eviction ----------------------------------------------------------------
    def evict(self):
        while self.sessions and (len(self.sessions) > MAX_SESSIONS or self.total > MAX_BYTES):
            sid, s = next(iter(self.sessions.items()))
            if len(self.sessions) == 1 and self.total <= MAX_BYTES * 2: break
            self.sessions.popitem(last=False)
            self.total -= s.bytes
            self.emit({"t": "evict", "sid": sid})

    # ---- fan-out / recording -----------------------------------------------------
    def emit(self, ev):
        ev["at"] = round(time.time(), 3)
        if self.rec is not None:
            try: self._write(ev)
            except Exception: pass
        if not self.subs: return
        data = ("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode()
        for q in list(self.subs):
            try: q.put_nowait(data)
            except asyncio.QueueFull: pass

    def _write(self, ev):
        sid = ev.get("sid") or (ev.get("s") or {}).get("sid")
        if not sid: return
        fh = self.rec["files"].get(sid)
        if fh is None:
            fh = open(os.path.join(self.rec["dir"], sid + ".jsonl"), "a", encoding="utf-8")
            self.rec["files"][sid] = fh
            s = self.sessions.get(sid)
            if s: fh.write(json.dumps({"t": "session_header", "s": s.summary(), "ua": s.ua}, ensure_ascii=False) + "\n")
        fh.write(json.dumps(ev, ensure_ascii=False) + "\n"); fh.flush()
        self.rec["events"] += 1

    def record(self, on, tag=None):
        if on:
            if self.rec is not None: return {"recording": True, "tag": self.rec["tag"], "dir": self.rec["dir"], "note": "already recording"}
            tag = re.sub(r"[^A-Za-z0-9_-]", "_", tag or "trace")[:60]
            d = os.path.join(self.trace_dir, f"{tag}_{time.strftime('%Y%m%d_%H%M%S')}")
            os.makedirs(d, exist_ok=True)
            self.rec = {"tag": tag, "dir": d, "files": {}, "t0": time.time(), "events": 0}
            return {"recording": True, "tag": tag, "dir": d}
        if self.rec is None: return {"recording": False, "note": "not recording"}
        r, self.rec = self.rec, None
        files = []
        for sid, fh in r["files"].items():
            try: fh.close()
            except Exception: pass
            files.append(os.path.join(r["dir"], sid + ".jsonl"))
        return {"recording": False, "tag": r["tag"], "dir": r["dir"], "files": files, "events": r["events"], "seconds": round(time.time() - r["t0"], 1)}

    def status(self):
        return {"recording": self.rec is not None, "tag": self.rec and self.rec["tag"], "dir": self.rec and self.rec["dir"],
                "n_sessions": len(self.sessions), "bytes": self.total, "max_bytes": MAX_BYTES, "max_sessions": MAX_SESSIONS}


# ------------------------- Anthropic /v1/messages response tap (read-only copy of the bytes) -------------------------
class AnthropicTap:
    """Parses a raw upstream HTTP response (head + maybe chunked body) as it streams by; never alters the bytes."""

    def __init__(self, handle):
        self.h = handle; self.buf = b""; self.head_done = False; self.chunked = False; self.sse = False; self.body = b""
        self.status = None; self._raw = b""; self._cbuf = b""; self._left = 0

    def feed(self, data):
        if not self.head_done:
            self._raw += data
            i = self._raw.find(b"\r\n\r\n")
            if i < 0: return
            head = self._raw[:i].decode("latin-1").lower()
            self.chunked = "transfer-encoding: chunked" in head
            self.sse = "text/event-stream" in head
            try: self.status = int(head.split(" ", 2)[1])
            except Exception: pass
            self.head_done = True
            data = self._raw[i + 4:]; self._raw = b""
        if self.chunked: data = self._dechunk(data)
        if self.sse: self._sse(data)
        else:
            if len(self.body) < 4 * 1024 * 1024: self.body += data

    def _dechunk(self, data):
        out = b""; b = self._cbuf + data; self._cbuf = b""
        while b:
            if self._left == 0:
                i = b.find(b"\r\n")
                if i < 0: self._cbuf = b; break
                try: self._left = int(b[:i].split(b";")[0].strip() or b"0", 16)
                except ValueError: break
                b = b[i + 2:]
                if self._left == 0: break
            take = b[:self._left]; out += take; self._left -= len(take); b = b[len(take):]
            if self._left == 0 and b[:2] == b"\r\n": b = b[2:]
            elif self._left == 0 and len(b) < 2 and b: self._cbuf = b; break
        return out

    def _sse(self, data):
        self.buf += data
        while True:
            i = self.buf.find(b"\n\n")
            if i < 0: break
            ev, self.buf = self.buf[:i], self.buf[i + 2:]
            for line in ev.decode("utf-8", "replace").split("\n"):
                if line.startswith("data:"):
                    try: self.h.feed_anthropic_event(json.loads(line[5:].strip()))
                    except Exception: pass

    def finish(self):
        if not self.sse and self.body:
            try:
                o = json.loads(self.body)
                for i, b in enumerate(o.get("content") or []):
                    if b.get("type") == "thinking": self.h.reasoning(b.get("thinking", ""))
                    elif b.get("type") == "text": self.h.text(b.get("text", ""))
                    elif b.get("type") == "tool_use": self.h.tool_delta(i, b.get("id"), b.get("name"), json.dumps(b.get("input"), ensure_ascii=False))
                u = o.get("usage") or {}
                self.h.t.usage["prompt"] = u.get("input_tokens"); self.h.t.usage["completion"] = u.get("output_tokens")
            except Exception: pass


# ------------------------- 127.0.0.1:8083 HTTP server -------------------------
class TraceServer:
    def __init__(self, store, ui_path, port=8083):
        self.s, self.ui, self.port = store, ui_path, port

    async def start(self):
        return await asyncio.start_server(self.handle, "127.0.0.1", self.port, backlog=64)

    async def _resp(self, w, status, ctype, body, extra=""):
        w.write(f"HTTP/1.1 {status}\r\ncontent-type: {ctype}\r\ncontent-length: {len(body)}\r\ncache-control: no-store\r\n"
                f"x-content-type-options: nosniff\r\nconnection: close\r\n{extra}\r\n".encode() + body)
        await w.drain()

    async def handle(self, r, w):
        try:
            head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 10)
            lines = head.decode("latin-1").split("\r\n")
            method, path, _ = lines[0].split(" ", 2)
            h = {k.strip().lower(): v.strip() for k, v in (x.split(":", 1) for x in lines[1:] if ":" in x)}
            if h.get("host", "") not in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):   # DNS-rebinding guard
                return await self._resp(w, "403 Forbidden", "text/plain", b"bad host")
            body = b""
            n = int(h.get("content-length", "0") or 0)
            if n: body = await asyncio.wait_for(r.readexactly(min(n, 65536)), 10)
            bare = path.split("?")[0]
            if method == "GET" and bare in ("/", "/index.html"):
                with open(self.ui, "rb") as f: return await self._resp(w, "200 OK", "text/html; charset=utf-8", f.read(),
                                                                       "content-security-policy: default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'\r\n")
            if method == "GET" and bare == "/favicon.ico":
                return await self._resp(w, "204 No Content", "image/x-icon", b"")
            if method == "GET" and bare == "/api/sessions":
                return await self._resp(w, "200 OK", "application/json", json.dumps({"sessions": [s.summary() for s in reversed(self.s.sessions.values())], **self.s.status()}).encode())
            if method == "GET" and bare.startswith("/api/session/"):
                s = self.s.sessions.get(bare[len("/api/session/"):])
                if not s: return await self._resp(w, "404 Not Found", "application/json", b'{"error":"no such session"}')
                return await self._resp(w, "200 OK", "application/json", json.dumps(s.full(), ensure_ascii=False).encode())
            if bare == "/api/record":
                if method == "GET": return await self._resp(w, "200 OK", "application/json", json.dumps(self.s.status()).encode())
                if method == "POST":
                    if h.get("x-trace-control") != "1":   # custom header => browsers need a CORS preflight we never grant
                        return await self._resp(w, "403 Forbidden", "application/json", b'{"error":"missing X-Trace-Control"}')
                    try: req = json.loads(body or b"{}")
                    except Exception: req = {}
                    return await self._resp(w, "200 OK", "application/json", json.dumps(self.s.record(bool(req.get("on")), req.get("tag"))).encode())
            if method == "GET" and bare == "/events":
                w.write(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ncache-control: no-store\r\nconnection: close\r\n\r\n: hello\n\n")
                await w.drain()
                q = asyncio.Queue(maxsize=4000); self.s.subs.add(q)
                try:
                    while True:
                        try: data = await asyncio.wait_for(q.get(), 15)
                        except asyncio.TimeoutError: data = b": ping\n\n"
                        w.write(data); await w.drain()
                finally:
                    self.s.subs.discard(q)
            return await self._resp(w, "404 Not Found", "text/plain", b"not found")
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, OSError, asyncio.CancelledError):
            pass
        except Exception:
            try: await self._resp(w, "500 Error", "text/plain", b"error")
            except Exception: pass
        finally:
            try: w.close()
            except Exception: pass
