import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import tracebuf as TB

H = [("User-Agent", "opencode/1.18.34 foo")]
def req(n_extra=0, results=()):
    m = [{"role": "system", "content": "sys"}, {"role": "user", "content": "fix the bug"}]
    if n_extra:
        m.append({"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {"name": "read", "arguments": "{}"}}]})
        for tid, txt in results: m.append({"role": "tool", "tool_call_id": tid, "content": txt})
    return {"messages": m}

class T(unittest.TestCase):
    def test_session_grouping_and_results(self):
        s = TB.TraceStore(tempfile.mkdtemp())
        h = s.begin(H, req(), "iq3s", True)
        h.reasoning("think "); h.tool_delta(0, "c1", "read", '{"path":"a.py"}')
        h.feed_chunk({"choices": [{"delta": {}, "finish_reason": "tool_calls"}], "timings": {"predicted_n": 10, "predicted_per_second": 50.0, "prompt_n": 5}})
        h.end(200, 500)
        h2 = s.begin(H, req(1, [("c1", "Error: ENOENT no such file")]), "iq3s", True)
        h2.text("done"); h2.end(200, 100)
        self.assertEqual(len(s.sessions), 1)
        sess = next(iter(s.sessions.values()))
        self.assertEqual(sess.cli, "opencode 1.18.34"); self.assertEqual(len(sess.turns), 2)
        c = sess.turns[0].calls[0]
        self.assertEqual(c["name"], "read"); self.assertTrue(c["result"]["err"]); self.assertEqual(sess.turns[0].tps, 50.0)
        self.assertEqual(sess.summary()["errors"], 1)

    def test_new_run_same_prompt_is_new_session(self):
        s = TB.TraceStore(tempfile.mkdtemp())
        s.begin(H, req(1, [("c1", "ok")]), "x", True).end(200, 1)
        s.begin(H, req(), "x", True).end(200, 1)       # fewer messages -> fresh run
        self.assertEqual(len(s.sessions), 2)

    def test_result_truncated_2kb(self):
        s = TB.TraceStore(tempfile.mkdtemp())
        h = s.begin(H, req(), "x", False); h.tool_delta(0, "c1", "bash", "{}"); h.end(200, 1)
        s.begin(H, req(1, [("c1", "x" * 10000)]), "x", False).end(200, 1)
        r = next(iter(s.sessions.values())).turns[0].calls[0]["result"]
        self.assertLess(len(r["text"]), 2100); self.assertEqual(r["len"], 10000)

    def test_ring_limits(self):
        s = TB.TraceStore(tempfile.mkdtemp())
        for i in range(60):
            m = {"messages": [{"role": "user", "content": f"task {i}"}]}
            s.begin(H, m, "x", True).end(200, 1)
        self.assertEqual(len(s.sessions), TB.MAX_SESSIONS)
        TB.MAX_BYTES, old = 5000, TB.MAX_BYTES
        try:
            for i in range(30):
                h = s.begin(H, {"messages": [{"role": "user", "content": f"big {i}"}]}, "x", True)
                h.text("y" * 1000); h.end(200, 1)
            self.assertLessEqual(s.total, 5000 * 2)
        finally: TB.MAX_BYTES = old

    def test_disk_only_while_recording(self):
        d = tempfile.mkdtemp(); s = TB.TraceStore(d)
        h = s.begin(H, req(), "x", True); h.text("a"); h.end(200, 1)
        self.assertEqual(os.listdir(d), [])
        r = s.record(True, "t1"); self.assertTrue(r["recording"])
        h = s.begin(H, req(1, [("c1", "ok")]), "x", True); h.text("b"); h.end(200, 1)
        out = s.record(False)
        self.assertEqual(len(out["files"]), 1)
        lines = [json.loads(l) for l in open(out["files"][0])]
        self.assertEqual(lines[0]["t"], "session_header"); self.assertTrue(any(l["t"] == "content" for l in lines))
        n = len(os.listdir(out["dir"]))
        h = s.begin(H, req(2, [("c1", "ok")]), "x", True); h.text("c"); h.end(200, 1)
        self.assertEqual(len(os.listdir(out["dir"])), n)
        self.assertEqual(sum(1 for _ in open(out["files"][0])), len(lines))   # nothing appended after stop

    def test_detect_cli(self):
        d = TB.detect_cli
        self.assertEqual(d("opencode/latest/2.5.1/cli", {}), "opencode 2.5.1")
        self.assertEqual(d("pi/1.5.2 (linux; node/v24.18.0; x64)", {}), "pi 1.5.2")
        self.assertEqual(d("pi/1.9.1 (linux)", {}), "pi 1.9.1")
        self.assertEqual(d("omp/19.4.9", {}), "omp-local 19.4.9")
        self.assertEqual(d("OpenAI/Python 2.54.0", {}), "hermes-local 2.54.0")
        self.assertTrue(d("claude-cli/2.1.0 (external, cli)", {}).startswith("claude-local"))
        self.assertTrue(d("curl/8", {}).startswith("unknown"))

    def test_anthropic_tap(self):
        s = TB.TraceStore(tempfile.mkdtemp())
        h = s.begin([("User-Agent", "claude-cli/2.0")], {"messages": [{"role": "user", "content": "hi"}]}, "x", True, api="messages")
        tap = TB.AnthropicTap(h)
        ev = [{"type": "content_block_start", "index": 0, "content_block": {"type": "thinking"}},
              {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "hmm"}},
              {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "tu1", "name": "Bash"}},
              {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{\"cmd\":\"ls\"}"}},
              {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 7}}]
        body = b"".join(b"event: x\ndata: " + json.dumps(e).encode() + b"\n\n" for e in ev)
        raw = b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ntransfer-encoding: chunked\r\n\r\n" + f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n"
        for i in range(0, len(raw), 17): tap.feed(raw[i:i + 17])      # arbitrary split points
        tap.finish(); h.end(tap.status, 5)
        t = next(iter(s.sessions.values())).turns[0]
        self.assertEqual(t.reasoning, "hmm"); self.assertEqual(t.calls[0]["name"], "Bash"); self.assertEqual(t.calls[0]["arguments"], '{"cmd":"ls"}')
        self.assertEqual(t.usage["completion"], 7)

    def test_agent_lane_headers(self):
        s = TB.TraceStore(tempfile.mkdtemp())
        h1 = s.begin([("User-Agent", "pi/1.5.2"), ("X-Agent-Role", "orchestrator"), ("X-Agent-Id", "orch-1"), ("X-Agent-Task", "godot3d")], req(), "iq3s", True)
        h1.text("plan"); h1.end(200, 10)
        h2 = s.begin([("User-Agent", "pi/1.5.2"), ("X-Agent-Role", "subagent"), ("X-Parent-Session", "orch-1"), ("X-Agent-Id", "sub-1"), ("X-Agent-Task", "godot3d/player")], req(), "fast", True)
        h2.text("code"); h2.end(200, 10)
        self.assertEqual(len(s.sessions), 2)
        s1, s2 = list(s.sessions.values())
        self.assertEqual(s1.summary()["role"], "orchestrator")
        self.assertEqual(s2.summary()["role"], "subagent")
        self.assertEqual(s2.summary()["parent"], "orch-1")
        self.assertEqual(s2.summary()["agent_id"], "sub-1")
        self.assertEqual(s2.summary()["task"], "godot3d/player")

    def test_error_detection_no_false_positives_and_line_counts(self):
        s = TB.TraceStore(tempfile.mkdtemp())
        # 1. Harmless bash BASH_FUNC noise + pytest 0 failed must NOT mark FAILED
        h = s.begin(H, req(), "iq3s", True)
        h.tool_delta(0, "c1", "bash", '{"command":"pytest"}')
        h.end(200, 10)
        long_ok = "bash: error importing function definition for `gpu_status'\n" + "\n".join(f"line {i}" for i in range(25)) + "\n25 passed, 0 failed in 0.05s"
        m2 = req(1, [("c1", long_ok)])["messages"]
        h2 = s.begin(H, {"messages": m2}, "iq3s", True)
        h2.tool_delta(0, "c2", "bash", '{"command":"false"}')
        h2.end(200, 10)
        m3 = m2 + [
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c2", "function": {"name": "bash", "arguments": '{"command":"false"}'}}]},
            {"role": "tool", "tool_call_id": "c2", "content": "Command exited with code 1\nTraceback (most recent call last):\n  File x"},
        ]
        h3 = s.begin(H, {"messages": m3}, "iq3s", True)
        h3.text("done"); h3.end(200, 5)
        sess = next(iter(s.sessions.values()))
        r1 = sess.turns[0].calls[0]["result"]
        r2 = sess.turns[1].calls[0]["result"]
        self.assertFalse(r1["err"])
        self.assertEqual(r1["lines"], 27)
        self.assertTrue(r2["err"])
        self.assertEqual(sess.summary()["errors"], 1)

    def test_trace_ui_diff_and_collapse_present(self):
        ui = open(os.path.join(os.path.dirname(__file__), "..", "trace_ui.html"), encoding="utf-8").read()
        for tok in ("Array.isArray(obj.edits)", "Raw JSON", "Expand all ", "lines.length>15", "computeLineOps"):
            self.assertIn(tok, ui)

if __name__ == "__main__": unittest.main()
