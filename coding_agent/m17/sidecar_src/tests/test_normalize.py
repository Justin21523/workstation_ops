"""Unit tests for normalize.py.  Fixtures in tests/fixtures/ are raw upstream bodies recorded from the real engines on :8080
(<engine>_<stream|plain>_<tools|notools>.<sse|json>).  Run: python3 -I -m unittest discover -s tests -v   (from the sidecar dir)"""
import glob, json, os, random, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import normalize as N

FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
TOOLS = [{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object", "properties": {"city": {"type": "string"}, "days": {"type": "integer"}}, "required": ["city"]}}}]


def sse_chunks(path):
    with open(path, "rb") as fh: data = fh.read().decode()
    for line in data.split("\n"):
        if line.startswith("data:") and "[DONE]" not in line:
            yield json.loads(line[5:])


def run_stream(chunks, tools=None):
    n = N.StreamNormalizer(tools); out = []; last = None
    for c in chunks:
        if c.get("choices"): last = c
        out += n.feed(c)
    out += n.end(last)
    return out, n.fixes


def collect(out):
    r = c = ""; calls = {}; fin = None
    for o in out:
        for ch in o.get("choices") or []:
            d = ch["delta"]; r += d.get("reasoning_content") or ""; c += d.get("content") or ""
            if d.get("reasoning_content") is not None: assert d.get("reasoning") == d["reasoning_content"]
            for tc in d.get("tool_calls") or []:
                e = calls.setdefault(tc["index"], {"id": None, "name": None, "args": ""})
                e["id"] = tc.get("id") or e["id"]; e["name"] = tc["function"].get("name") or e["name"]; e["args"] += tc["function"].get("arguments") or ""
            fin = ch.get("finish_reason") or fin
    return r, c, [calls[k] for k in sorted(calls)], fin


def mk(text, finish=None, **extra):
    d = {"content": text}; d.update(extra)
    return {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "m", "choices": [{"index": 0, "delta": d, "finish_reason": finish}]}


def stream_text(parts, tools=None):
    chunks = [mk(p) for p in parts] + [{"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "m", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]
    return collect(run_stream(chunks, tools)[0])


class Parser(unittest.TestCase):
    TEXT = "<think>\nreason A\n</think>\n\nHello <b>world</b> and 1 < 2.<tool_call>{\"name\": \"get_weather\", \"arguments\": {\"city\": \"Taipei\"}}</tool_call>"

    def test_any_split_gives_same_result(self):
        ref = stream_text([self.TEXT], TOOLS)
        self.assertEqual(ref[0], "\nreason A\n"); self.assertEqual(ref[1], "Hello <b>world</b> and 1 < 2.")
        self.assertEqual(ref[2][0]["name"], "get_weather"); self.assertEqual(json.loads(ref[2][0]["args"]), {"city": "Taipei"}); self.assertEqual(ref[3], "tool_calls")
        self.assertTrue(ref[2][0]["id"])
        self.assertEqual(stream_text(list(self.TEXT), TOOLS)[:2], ref[:2])          # char by char
        rnd = random.Random(7)
        for _ in range(200):
            cuts = sorted(rnd.sample(range(1, len(self.TEXT)), 6)); parts = [self.TEXT[a:b] for a, b in zip([0] + cuts, cuts + [len(self.TEXT)])]
            got = stream_text(parts, TOOLS)
            self.assertEqual(got[:2], ref[:2]); self.assertEqual(json.loads(got[2][0]["args"]), {"city": "Taipei"})

    def test_unclosed_think_is_reasoning_not_content(self):
        r, c, calls, fin = stream_text(["<think>\nstill thinking, never closes"])
        self.assertIn("still thinking", r); self.assertEqual(c, ""); self.assertEqual(calls, [])

    def test_unclosed_think_closed_by_tool_call(self):
        r, c, calls, fin = stream_text(["<think>\nneed weather", "<tool_call>{\"name\":\"get_weather\",\"arguments\":{\"city\":\"Rome\"}}</tool_call>"], TOOLS)
        self.assertIn("need weather", r); self.assertEqual(c, ""); self.assertEqual(calls[0]["name"], "get_weather"); self.assertEqual(fin, "tool_calls")

    def test_xml_tool_call_form_with_schema_coercion(self):
        t = "<tool_call>\n<function=get_weather>\n<parameter=city>\nParis\n</parameter>\n<parameter=days>\n3\n</parameter>\n</function>\n</tool_call>"
        r, c, calls, fin = stream_text([t], TOOLS)
        self.assertEqual(json.loads(calls[0]["args"]), {"city": "Paris", "days": 3})

    def test_plain_lt_is_not_swallowed(self):
        r, c, calls, fin = stream_text(["a <", "b and <thin", "g> done"])
        self.assertEqual(c, "a <b and <thing> done")

    def test_unparseable_tool_call_stays_visible(self):
        r, c, calls, fin = stream_text(["<tool_call>this is not json</tool_call>"])
        self.assertIn("this is not json", c); self.assertEqual(calls, [])

    def test_stray_close_think_dropped(self):
        r, c, calls, fin = stream_text(["answer</think>"]); self.assertEqual(c, "answer")


class LiteralThink(unittest.TestCase):
    def test_native_reasoning_makes_think_tag_literal(self):
        chunks = [mk(None, reasoning_content="thinking natively"), mk("<think> An HTML tag is </think> markup.", finish="stop")]
        r, c, calls, fin = collect(run_stream(chunks)[0])
        self.assertEqual(r, "thinking natively"); self.assertEqual(c, "<think> An HTML tag is </think> markup.")
        o = {"choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "<think> literal", "reasoning_content": "native"}}]}
        self.assertEqual(N.normalize_response(o)[0]["choices"][0]["message"]["content"], "<think> literal")

    def test_leaked_tool_call_still_parsed_after_native_reasoning(self):
        chunks = [mk(None, reasoning_content="r"), mk('<tool_call>{"name":"get_weather","arguments":{"city":"X"}}</tool_call>', finish="stop")]
        r, c, calls, fin = collect(run_stream(chunks, TOOLS)[0]); self.assertEqual((c, calls[0]["name"], fin), ("", "get_weather", "tool_calls"))


class Arguments(unittest.TestCase):
    def test_repairs(self):
        for bad in ['{"city": "Taipei",}', "```json\n{\"city\":\"Taipei\"}\n```", "{'city': 'Taipei'}", '{"city": "Taipei"', json.dumps(json.dumps({"city": "Taipei"}))]:
            s, fx, ok = N.fix_arguments(bad); self.assertTrue(ok, bad); self.assertEqual(json.loads(s), {"city": "Taipei"}); self.assertTrue(fx)
        self.assertEqual(N.fix_arguments("")[0], "{}"); self.assertEqual(N.fix_arguments({"a": 1})[0], '{"a": 1}')
        self.assertFalse(N.fix_arguments("nonsense ::")[2])

    def test_valid_is_untouched(self):
        s = '{"city":"Taipei"}'; self.assertEqual(N.fix_arguments(s), (s, [], True))

    def test_ids_assigned_and_unique(self):
        b = N.ToolCallBook(None)
        b.add_native_delta([{"index": 0, "id": "dup", "function": {"name": "a", "arguments": "{}"}}, {"index": 1, "id": "dup", "function": {"name": "b", "arguments": "{}"}}, {"index": 2, "function": {"name": "c", "arguments": "{}"}}])
        ids = [c["id"] for c in b.finalize()]; self.assertEqual(len(set(ids)), 3); self.assertTrue(all(ids))


class NonStream(unittest.TestCase):
    def test_content_leaks(self):
        o = {"choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "<think>why</think>\n\nanswer <tool_call>{\"name\":\"get_weather\",\"arguments\":\"{'city': 'X'}\"}</tool_call>"}}]}
        o, fx = N.normalize_response(o, TOOLS); m = o["choices"][0]["message"]
        self.assertEqual(m["content"], "answer "); self.assertEqual(m["reasoning"], "why"); self.assertEqual(m["reasoning_content"], "why")
        self.assertEqual(json.loads(m["tool_calls"][0]["function"]["arguments"]), {"city": "X"}); self.assertEqual(o["choices"][0]["finish_reason"], "tool_calls")

    def test_mirror_reasoning_field(self):
        o = {"choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "hi", "reasoning": "r"}}]}
        m = N.normalize_response(o)[0]["choices"][0]["message"]; self.assertEqual((m["reasoning"], m["reasoning_content"], m["content"]), ("r", "r", "hi"))


class Request(unittest.TestCase):
    def test_enable_thinking_and_effort(self):
        b, fx = N.normalize_request({"enable_thinking": False, "messages": []}, "fast")
        self.assertEqual(b["chat_template_kwargs"], {"enable_thinking": False}); self.assertNotIn("enable_thinking", b)
        b, fx = N.normalize_request({"reasoning_effort": "none", "messages": []}, "iq3s"); self.assertEqual(b["chat_template_kwargs"]["enable_thinking"], False); self.assertEqual(b["reasoning_effort"], "none")
        b, fx = N.normalize_request({"reasoning_effort": "high", "messages": []}, "q6"); self.assertNotIn("reasoning_effort", b); self.assertNotIn("chat_template_kwargs", b)
        b, fx = N.normalize_request({"enable_thinking": True, "chat_template_kwargs": {"enable_thinking": False}, "messages": []}, "q6"); self.assertEqual(b["chat_template_kwargs"]["enable_thinking"], False)

    def test_tool_id_pairing(self):
        b, fx = N.normalize_request({"messages": [{"role": "assistant", "tool_calls": [{"type": "function", "function": {"name": "a", "arguments": "{}"}}]}, {"role": "tool", "content": "x"}]})
        self.assertEqual(b["messages"][0]["tool_calls"][0]["id"], b["messages"][1]["tool_call_id"])


class Recorded(unittest.TestCase):
    """Replays every recorded raw upstream body through the normaliser: must be clean and must not lose information."""

    def test_all_recorded_fixtures(self):
        files = sorted(glob.glob(os.path.join(FX, "*.sse")) + glob.glob(os.path.join(FX, "*.json")))
        self.assertTrue(files)
        for f in files:
            name = os.path.basename(f); tools = TOOLS if "_tools" in name else None
            if f.endswith(".sse"):
                out, fx = run_stream(sse_chunks(f), tools); r, c, calls, fin = collect(out)
                raw_r = "".join((ch["delta"].get("reasoning_content") or ch["delta"].get("reasoning") or "") for o in sse_chunks(f) for ch in o.get("choices") or [])
            else:
                o, fx = N.normalize_response(json.load(open(f)), tools); m = o["choices"][0]["message"]
                r, c, calls, fin = m.get("reasoning_content") or "", m.get("content") or "", [{"id": t["id"], "name": t["function"]["name"], "args": t["function"]["arguments"]} for t in m.get("tool_calls") or []], o["choices"][0]["finish_reason"]
                raw = json.load(open(f))["choices"][0]["message"]; raw_r = raw.get("reasoning_content") or raw.get("reasoning") or ""
            with self.subTest(name):
                self.assertNotRegex(c, r"</?think>|</?tool_call>"); self.assertEqual(r, raw_r)
                if "_tools" in name:
                    self.assertEqual([x["name"] for x in calls], ["get_weather"]); self.assertTrue(calls[0]["id"]); self.assertIsInstance(json.loads(calls[0]["args"]), dict); self.assertEqual(fin, "tool_calls")
                else:
                    self.assertTrue(c.strip()); self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
