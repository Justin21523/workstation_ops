"""ai-llm-sidecar (M17 D1) pure normalisation logic.  No I/O, stdlib only, no prompt/reply persistence.

* ThinkToolParser   - streaming-safe state machine over assistant *content* text:
                      <think>..</think> -> reasoning, <tool_call>..</tool_call> -> tool call, partial tags held back across chunks.
* fix_arguments     - make a tool_calls `arguments` value valid JSON (object) and report what was fixed.
* StreamNormalizer  - feeds upstream chat.completion.chunk dicts, yields normalised chunk dicts.
* normalize_response- same for a non-stream chat.completion dict.
* normalize_request - enable_thinking / reasoning_effort mapping per backend, tool_call_id pairing.
Every function returns a list of short "fix" tags (metadata only) so the caller can log what was corrected."""
import ast
import json
import re
import secrets

OPEN_THINK, CLOSE_THINK, OPEN_TOOL, CLOSE_TOOL = "<think>", "</think>", "<tool_call>", "</tool_call>"
NORMAL_TAGS = (OPEN_THINK, OPEN_TOOL, CLOSE_THINK)


def new_call_id():
    return "call_" + secrets.token_hex(12)


def _holdback(buf, tags):
    """Length of the longest buf suffix that is a proper prefix of one of tags (must be held until resolved)."""
    best = 0
    for t in tags:
        for k in range(min(len(t) - 1, len(buf)), best, -1):
            if t.startswith(buf[-k:]):
                best = k
                break
    return best


# ----------------------------------------------------------------------------------------------------------------- arguments
def _balance(s):
    out, stack, in_str, esc = [], [], False, False
    for ch in s:
        out.append(ch)
        if in_str:
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == '"': in_str = False
            continue
        if ch == '"': in_str = True
        elif ch in "{[": stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack and stack[-1] == ch: stack.pop()
    tail = ('"' if in_str else "") + "".join(reversed(stack))
    return "".join(out) + tail


def fix_arguments(value):
    """-> (arguments_json_string, fixes, ok).  ok=False when no valid JSON *object* could be produced (string returned as-is)."""
    fixes = []
    if value is None:
        return "{}", ["args_empty"], True
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False), ["args_obj_to_str"], isinstance(value, dict)
    s = str(value)
    if not s.strip():
        return "{}", ["args_empty"], True

    def ok_obj(txt):
        try:
            v = json.loads(txt)
        except Exception:
            return None
        if isinstance(v, str):                      # double-encoded
            try:
                v2 = json.loads(v)
                if isinstance(v2, dict):
                    fixes.append("args_double_encoded")
                    return json.dumps(v2, ensure_ascii=False)
            except Exception:
                return None
        return txt if isinstance(v, dict) else None

    r = ok_obj(s)
    if r is not None:
        return (r if r != s else s), fixes, True
    t = s.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    cands = [("args_fence", t)]
    cands.append(("args_trailing_comma", re.sub(r",\s*([}\]])", r"\1", t)))
    for name, c in cands:
        r = ok_obj(c)
        if r is not None:
            return r, fixes + [name], True
    bal = _balance(re.sub(r",\s*([}\]])", r"\1", t))
    r = ok_obj(bal)
    if r is not None:
        return r, fixes + ["args_balanced"], True
    try:
        v = ast.literal_eval(t)
        if isinstance(v, dict):
            return json.dumps(v, ensure_ascii=False), fixes + ["args_pyliteral"], True
    except Exception:
        pass
    return s, fixes + ["args_unfixable"], False


def _coerce(val, schema):
    t = (schema or {}).get("type")
    if isinstance(val, str):
        sv = val.strip()
        try:
            if t == "integer": return int(sv)
            if t == "number": return float(sv) if "." in sv or "e" in sv.lower() else int(sv)
            if t == "boolean" and sv.lower() in ("true", "false"): return sv.lower() == "true"
            if t in ("array", "object"): return json.loads(sv)
        except Exception:
            return val
    return val


def parse_tool_text(text, tools=None):
    """Body of a <tool_call> block -> (name, arguments_json_str, fixes) or None.  Understands the JSON form and Qwen's XML form."""
    body = text.strip()
    if not body:
        return None
    schemas = {}
    for t in tools or []:
        f = (t or {}).get("function") or {}
        if f.get("name"): schemas[f["name"]] = (f.get("parameters") or {}).get("properties") or {}
    if body.startswith("{") or body.startswith("```"):
        b = re.sub(r"^```(?:json)?\s*|\s*```$", "", body)
        try:
            o = json.loads(b)
        except Exception:
            b2, fx, ok = fix_arguments(b)
            if not ok: return None
            o = json.loads(b2)
        if not isinstance(o, dict): return None
        fn = o.get("function") if isinstance(o.get("function"), dict) else o
        name = fn.get("name")
        if not name: return None
        args = fn.get("arguments", fn.get("parameters", {}))
        s, fx, ok = fix_arguments(args)
        return (name, s, ["toolcall_json"] + fx) if ok else None
    m = re.search(r"<function=([^>\s]+)>", body)
    if m:
        name = m.group(1)
        props = schemas.get(name, {})
        args = {}
        for pm in re.finditer(r"<parameter=([^>\s]+)>\n?(.*?)\n?</parameter>", body, re.S):
            k, v = pm.group(1), pm.group(2)
            try:
                v = json.loads(v) if (props.get(k) or {}).get("type") not in (None, "string") else v
            except Exception:
                pass
            args[k] = _coerce(v, props.get(k))
        return name, json.dumps(args, ensure_ascii=False), ["toolcall_xml"]
    return None


# ----------------------------------------------------------------------------------------------------------------- parser
class ThinkToolParser:
    """feed(text) -> [(kind, text)] with kind in content | reasoning | toolcall(raw block body) ; flush() at end of choice."""

    def __init__(self):
        self.mode = "normal"
        self.hold = ""
        self.tool_buf = ""
        self.content_started = False
        self.after_think = False        # strip the blank line models put right after </think>
        self.literal_think = False      # upstream already separates reasoning natively -> <think> in content is literal text
        self.fixes = []

    def _emit_content(self, out, text):
        if self.after_think:
            text = text.lstrip("\n")
            if text: self.after_think = False
        if text:
            out.append(("content", text)); self.content_started = True

    def feed(self, text):
        out = []
        buf = self.hold + text
        self.hold = ""
        while buf:
            if self.mode == "normal":
                tags = (OPEN_TOOL,) if self.literal_think else NORMAL_TAGS
                idxs = [(buf.find(t), t) for t in tags if buf.find(t) >= 0]
                if idxs:
                    i, t = min(idxs)
                    if i: self._emit_content(out, buf[:i])
                    buf = buf[i + len(t):]
                    if t == OPEN_THINK: self.mode = "think"; self.fixes.append("think_to_reasoning")
                    elif t == OPEN_TOOL: self.mode = "tool"; self.tool_buf = ""
                    else: self.fixes.append("stray_close_think_dropped")   # </think> with no opener: drop the residue
                    continue
                k = _holdback(buf, tags)
                if len(buf) - k: self._emit_content(out, buf[:len(buf) - k])
                self.hold = buf[len(buf) - k:]
                buf = ""
            elif self.mode == "think":
                ic, io = buf.find(CLOSE_THINK), buf.find(OPEN_TOOL)
                if ic >= 0 and (io < 0 or ic < io):
                    if ic: out.append(("reasoning", buf[:ic]))
                    buf = buf[ic + len(CLOSE_THINK):]; self.mode = "normal"; self.after_think = True
                elif io >= 0:                                  # tool call inside an unclosed <think>: implicit close
                    if io: out.append(("reasoning", buf[:io]))
                    buf = buf[io + len(OPEN_TOOL):]; self.mode = "tool"; self.tool_buf = ""
                    self.fixes.append("unclosed_think_closed_by_tool_call")
                else:
                    k = _holdback(buf, (CLOSE_THINK, OPEN_TOOL))
                    if len(buf) - k: out.append(("reasoning", buf[:len(buf) - k]))
                    self.hold = buf[len(buf) - k:]
                    buf = ""
            else:  # tool: search the accumulated block so a closing tag split across chunks is still found
                self.tool_buf += buf
                i = self.tool_buf.find(CLOSE_TOOL)
                if i >= 0:
                    out.append(("toolcall", self.tool_buf[:i]))
                    buf = self.tool_buf[i + len(CLOSE_TOOL):]; self.tool_buf = ""; self.mode = "normal"
                else:
                    buf = ""
        return out

    def flush(self):
        out = []
        if self.mode == "normal":
            if self.hold: self._emit_content(out, self.hold)
        elif self.mode == "think":
            if self.hold: out.append(("reasoning", self.hold))
            self.fixes.append("unclosed_think_at_end")
        else:
            out.append(("toolcall_unclosed", self.tool_buf + self.hold))
        self.hold = ""; self.tool_buf = ""; self.mode = "normal"
        return out


# ----------------------------------------------------------------------------------------------------------------- tool-call collection
class ToolCallBook:
    """Collects native (delta/message) and leaked tool calls of one choice, emits them validated at the end."""

    def __init__(self, tools):
        self.tools = tools
        self.native = {}        # upstream index -> {"id","name","args"}
        self.parsed = []        # (name, args_json)
        self.fixes = []
        self.unclosed_text = ""

    def add_native_delta(self, tcs):
        for tc in tcs or []:
            e = self.native.setdefault(tc.get("index", 0), {"id": None, "name": "", "args": ""})
            if tc.get("id"): e["id"] = tc["id"]
            f = tc.get("function") or {}
            if f.get("name"):
                if e["name"] and f["name"] != e["name"] and not e["name"].endswith(f["name"]): e["name"] += f["name"]
                else: e["name"] = f["name"]
            a = f.get("arguments")
            if isinstance(a, (dict, list)): e["args"] = a
            elif a: e["args"] = (e["args"] if isinstance(e["args"], str) else "") + a

    def add_text_block(self, raw, unclosed=False):
        r = parse_tool_text(raw, self.tools)
        if r:
            self.parsed.append((r[0], r[1])); self.fixes.append("tool_call_text_to_tool_calls" + ("_unclosed" if unclosed else "")); self.fixes += r[2]
            return True
        return False

    def finalize(self):
        """-> list of OpenAI tool_call dicts with sequential index, unique non-empty ids and valid-JSON arguments."""
        calls, seen = [], set()
        for k in sorted(self.native):
            e = self.native[k]
            if not e["name"]: continue
            args, fx, ok = fix_arguments(e["args"])
            self.fixes += fx
            calls.append([e["id"], e["name"], args])
        for name, args in self.parsed:
            calls.append([None, name, args])
        out = []
        for i, (cid, name, args) in enumerate(calls):
            if not cid or cid in seen:
                self.fixes.append("tool_call_id_assigned" if not cid else "tool_call_id_deduped"); cid = new_call_id()
            seen.add(cid)
            out.append({"index": i, "id": cid, "type": "function", "function": {"name": name, "arguments": args}})
        return out


def _reasoning_delta(text):
    return {"reasoning_content": text, "reasoning": text}


# ----------------------------------------------------------------------------------------------------------------- stream
class StreamNormalizer:
    def __init__(self, tools=None):
        self.tools = tools
        self.state = {}         # choice index -> dict(parser, book, finished, saw_native_reasoning)
        self.fixes = []

    def _st(self, idx):
        return self.state.setdefault(idx, {"parser": ThinkToolParser(), "book": ToolCallBook(self.tools), "done": False, "emitted_any": False})

    @staticmethod
    def _shell(chunk, idx, delta, fr=None):
        o = {k: v for k, v in chunk.items() if k not in ("choices", "usage")}
        o["choices"] = [{"index": idx, "delta": delta, "finish_reason": fr}]
        return o

    def _segments(self, st, chunk, idx, segs):
        out = []
        for kind, text in segs:
            if kind == "content": out.append(self._shell(chunk, idx, {"content": text})); st["emitted_any"] = True
            elif kind == "reasoning": out.append(self._shell(chunk, idx, _reasoning_delta(text)))
            elif kind == "toolcall":
                if not st["book"].add_text_block(text):
                    self.fixes.append("tool_call_text_unparseable")
                    out.append(self._shell(chunk, idx, {"content": OPEN_TOOL + text + CLOSE_TOOL}))
            elif kind == "toolcall_unclosed":
                if not st["book"].add_text_block(text, unclosed=True):
                    self.fixes.append("tool_call_text_unparseable")
                    out.append(self._shell(chunk, idx, {"content": OPEN_TOOL + text}))
        return out

    def _finish(self, st, chunk, idx, fr):
        out = self._segments(st, chunk, idx, st["parser"].flush())
        calls = st["book"].finalize()
        for c in calls:
            out.append(self._shell(chunk, idx, {"tool_calls": [c]}))
        if calls and fr in (None, "stop", "length"):
            if fr != "length": self.fixes.append("finish_reason_tool_calls")
            fr = "tool_calls" if fr != "length" else fr
        out.append(self._shell(chunk, idx, {}, fr))
        st["done"] = True
        self.fixes += st["parser"].fixes + st["book"].fixes
        st["parser"].fixes, st["book"].fixes = [], []
        return out

    def feed(self, chunk):
        """chunk: parsed upstream chunk dict -> list of chunk dicts to emit (in order)."""
        choices = chunk.get("choices") or []
        if not choices:
            return [chunk]                                  # usage-only chunk etc.
        out = []
        for ch in choices:
            idx = ch.get("index", 0)
            st = self._st(idx)
            dl = ch.get("delta") or {}
            pre = {k: v for k, v in dl.items() if k not in ("content", "reasoning", "reasoning_content", "tool_calls")}
            if pre:                                         # role etc.
                out.append(self._shell(chunk, idx, pre))
            r = dl.get("reasoning_content") or dl.get("reasoning")
            if r:
                st["parser"].literal_think = True
                out.append(self._shell(chunk, idx, _reasoning_delta(r)))
                if not ("reasoning" in dl and "reasoning_content" in dl): self.fixes.append("reasoning_field_mirrored")
            if dl.get("tool_calls"):
                st["book"].add_native_delta(dl["tool_calls"])
            if dl.get("content"):
                out += self._segments(st, chunk, idx, st["parser"].feed(dl["content"]))
            if ch.get("finish_reason"):
                out += self._finish(st, chunk, idx, ch["finish_reason"])
        return out

    def end(self, template_chunk=None):
        """Upstream ended ([DONE] / EOF): flush every choice that never saw a finish_reason."""
        out = []
        for idx, st in self.state.items():
            if not st["done"] and template_chunk is not None:
                out += self._finish(st, template_chunk, idx, None)
        return out


# ----------------------------------------------------------------------------------------------------------------- non-stream
def normalize_response(obj, tools=None):
    """-> (obj, fixes).  Mutates a chat.completion dict."""
    fixes = []
    for ch in obj.get("choices") or []:
        m = ch.get("message")
        if not isinstance(m, dict): continue
        p, book = ThinkToolParser(), ToolCallBook(tools)
        reasoning = m.get("reasoning_content") or m.get("reasoning") or ""
        had = bool(reasoning)
        p.literal_think = had
        content = m.get("content")
        parts = []
        if isinstance(content, str) and content:
            for kind, text in p.feed(content) + p.flush():
                if kind == "content": parts.append(text)
                elif kind == "reasoning": reasoning += text
                elif kind in ("toolcall", "toolcall_unclosed"):
                    if not book.add_text_block(text, unclosed=(kind == "toolcall_unclosed")):
                        fixes.append("tool_call_text_unparseable"); parts.append(OPEN_TOOL + text + (CLOSE_TOOL if kind == "toolcall" else ""))
            new = "".join(parts)
        else:
            new = content
        if m.get("tool_calls"):
            book.add_native_delta([{"index": i, "id": tc.get("id"), "function": tc.get("function")} for i, tc in enumerate(m["tool_calls"])])
        calls = book.finalize()
        if isinstance(content, str) and content:
            m["content"] = new if (new or not calls) else None
        if calls:
            m["tool_calls"] = [{k: v for k, v in c.items() if k != "index"} for c in calls]
            if ch.get("finish_reason") in (None, "stop"):
                ch["finish_reason"] = "tool_calls"; fixes.append("finish_reason_tool_calls")
        if reasoning:
            if not (m.get("reasoning") and m.get("reasoning_content")) and had: fixes.append("reasoning_field_mirrored")
            m["reasoning_content"] = reasoning; m["reasoning"] = reasoning
        fixes += p.fixes + book.fixes
    return obj, fixes


# ----------------------------------------------------------------------------------------------------------------- request
OFF_EFFORTS = {"none", "off", "disabled", "minimal", "false"}

# per-backend facts (filled from measurements, see d1_report.md):  keep_effort = backend understands reasoning_effort natively
ENGINE_RULES = {
    "iq3s": {"keep_effort": True},
    "iq3s-max": {"keep_effort": True},
    "fast": {"keep_effort": False},
    "fast-mx": {"keep_effort": False},
    "q6": {"keep_effort": False},
    "cydonia": {"keep_effort": False},
    "generic": {"keep_effort": False},
}


def normalize_request(body, engine="generic"):
    """-> (body, fixes).  Mutates the request dict."""
    fixes = []
    rules = ENGINE_RULES.get(engine, ENGINE_RULES["generic"])
    ctk = body.get("chat_template_kwargs") if isinstance(body.get("chat_template_kwargs"), dict) else None
    want = None
    if "enable_thinking" in body:
        want = bool(body.pop("enable_thinking")); fixes.append("req_enable_thinking_moved")
    th = body.get("thinking")
    if isinstance(th, dict) and th.get("type") in ("disabled", "enabled"):
        if want is None: want = th["type"] == "enabled"
        body.pop("thinking"); fixes.append("req_thinking_mapped")
    eff = body.get("reasoning_effort")
    if eff is None and isinstance(body.get("reasoning"), dict):
        eff = body["reasoning"].get("effort")
        if eff is not None: body.pop("reasoning"); fixes.append("req_reasoning_obj_mapped")
    if eff is not None:
        e = str(eff).lower()
        if e in OFF_EFFORTS and want is None and not (ctk and "enable_thinking" in ctk):
            want = False; fixes.append("req_effort_off_to_enable_thinking")
        if not rules["keep_effort"]:
            body.pop("reasoning_effort", None); fixes.append("req_reasoning_effort_dropped")
        else:
            body["reasoning_effort"] = e
    if want is not None and not (ctk and "enable_thinking" in ctk):
        body["chat_template_kwargs"] = dict(ctk or {}, enable_thinking=want)
        fixes.append("req_chat_template_kwargs_enable_thinking")
    # tool_call_id pairing: fill missing ids on assistant tool_calls, give id-less tool messages the oldest unmatched id
    pending = []
    for msg in body.get("messages") or []:
        if not isinstance(msg, dict): continue
        if msg.get("role") == "assistant" and isinstance(msg.get("tool_calls"), list):
            for tc in msg["tool_calls"]:
                if isinstance(tc, dict):
                    if not tc.get("id"): tc["id"] = new_call_id(); fixes.append("req_tool_call_id_assigned")
                    pending.append(tc["id"])
        elif msg.get("role") == "tool":
            tid = msg.get("tool_call_id")
            if tid in pending: pending.remove(tid)
            elif not tid and pending: msg["tool_call_id"] = pending.pop(0); fixes.append("req_tool_call_id_paired")
    return body, sorted(set(fixes))
