#!/usr/bin/env python3
"""Byte-for-byte comparison of Hermes' T2 reply and tool calls against direct execution."""
import json, re, sys
R = sys.argv[1]
out = open(f"{R}/T2.stdout.txt").read()
direct = [open(f"{R}/T2.direct_{k}.txt").read() for k in ("before", "after")]
head = open(f"{R}/T2.direct_heading.txt").read().rstrip("\n")
m = re.search(r"```[^\n]*\n(.*?)\n```", out, re.S)
block = (m.group(1) + "\n") if m else ""
h = re.search(r"^FIRST_HEADING: (.*)$", out, re.M)
msgs = []
for line in open(f"{R}/T2.session.jsonl"):
    d = json.loads(line); msgs += d.get("messages", [])
calls = [c["function"] for x in msgs for c in (x.get("tool_calls") or [])]
results = [x.get("content") for x in msgs if x.get("role") == "tool"]
res = {"reply_block_equals_direct_before": block == direct[0], "reply_block_equals_direct_after": block == direct[1],
       "heading_equals": bool(h) and h.group(1) == head, "reply_block_lines": len(block.splitlines()),
       "direct_lines": len(direct[0].splitlines()), "tool_calls": calls, "tool_results": results}
res["pass"] = (res["reply_block_equals_direct_before"] or res["reply_block_equals_direct_after"]) and res["heading_equals"] and len(calls) > 0
json.dump(res, open(f"{R}/T2.compare.json", "w"), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
