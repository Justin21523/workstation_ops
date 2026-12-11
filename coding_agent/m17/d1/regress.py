#!/usr/bin/env python3
"""M17 D1 regression harness: one engine x {stream, non-stream} x {tools, no tools} against one base URL.

usage: regress.py --base http://127.0.0.1:8080 --engine iq3s --label before [--out result.json] [--save-raw DIR]
Per cell it checks: http200, tool_name, args_json_schema, tool_call_id_closure (2nd turn with role=tool accepted and
answered), no_residue (<think>/<tool_call> absent from content), reasoning_nonempty.  Cells that do not apply to a case
(e.g. tool checks on a no-tool request) are None.  stdlib only.  Prompts/replies are NOT written anywhere except with --save-raw
(used once on :8080 to record unit-test fixtures)."""
import argparse, json, os, re, sys, time, urllib.request, urllib.error

TOOL = {"type": "function", "function": {"name": "get_weather", "description": "Get the current weather for a city.",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}, "unit": {"type": "string", "enum": ["c", "f"]}},
                       "required": ["city"]}}}
RESIDUE = re.compile(r"</?think>|</?tool_call>", re.I)


def post(base, body, timeout=420):
    req = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(body).encode(), headers={"content-type": "application/json"})
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        return r.status, r
    except urllib.error.HTTPError as e:
        return e.code, e


def read_all(base, body):
    t0 = time.time()
    status, r = post(base, body)
    raw = r.read()
    return status, raw, time.time() - t0


def parse(status, raw, stream):
    """-> dict(content, reasoning, reasoning_fields, tool_calls[list of {id,name,args}], finish)"""
    out = {"content": "", "reasoning": "", "fields": set(), "tool_calls": {}, "finish": None, "parse_error": None}
    try:
        if not stream:
            j = json.loads(raw)
            ch = j["choices"][0]; m = ch["message"]
            out["content"] = m.get("content") or ""
            for k in ("reasoning", "reasoning_content"):
                if m.get(k): out["fields"].add(k)
            out["reasoning"] = m.get("reasoning_content") or m.get("reasoning") or ""
            for i, tc in enumerate(m.get("tool_calls") or []):
                f = tc.get("function", {}); out["tool_calls"][i] = {"id": tc.get("id"), "name": f.get("name"), "args": f.get("arguments")}
            out["finish"] = ch.get("finish_reason"); out["_both"] = ("reasoning" in m and "reasoning_content" in m)
        else:
            both_seen = set()
            for line in raw.decode("utf-8", "replace").split("\n"):
                if not line.startswith("data:"): continue
                d = line[5:].strip()
                if d == "[DONE]": continue
                j = json.loads(d)
                for ch in j.get("choices", []):
                    dl = ch.get("delta") or {}
                    out["content"] += dl.get("content") or ""
                    r1, r2 = dl.get("reasoning_content"), dl.get("reasoning")
                    if r1: out["fields"].add("reasoning_content")
                    if r2: out["fields"].add("reasoning")
                    out["reasoning"] += r1 or r2 or ""
                    for tc in dl.get("tool_calls") or []:
                        e = out["tool_calls"].setdefault(tc.get("index", 0), {"id": None, "name": None, "args": ""})
                        if tc.get("id"): e["id"] = tc["id"]
                        f = tc.get("function") or {}
                        if f.get("name"): e["name"] = (e["name"] or "") + f["name"] if e["name"] and e["name"] != f["name"] else f["name"]
                        if f.get("arguments") is not None: e["args"] += f["arguments"]
                    if ch.get("finish_reason"): out["finish"] = ch["finish_reason"]
    except Exception as ex:  # noqa
        out["parse_error"] = repr(ex)
    return out


def check_args(args_s):
    """-> (valid_json, schema_ok, why)"""
    try:
        a = json.loads(args_s)
    except Exception as ex:
        return False, False, f"invalid JSON: {ex}"
    if not isinstance(a, dict): return True, False, "arguments is not an object"
    if not isinstance(a.get("city"), str) or not a["city"].strip(): return True, False, "city missing/not string"
    if "unit" in a and a["unit"] not in ("c", "f"): return True, False, "unit not in enum"
    if set(a) - {"city", "unit"}: return True, False, "extra keys " + ",".join(sorted(set(a) - {"city", "unit"}))
    return True, True, ""


def run_cell(base, stream, tools, save_raw, tag):
    msgs = [{"role": "user", "content": ("What's the weather in Taipei right now? Use the get_weather tool." if tools
                                           else "What is 17 times 23? Think it through, then answer in one sentence.")}]
    body = {"model": "qwen-local", "messages": msgs, "max_tokens": 3000, "stream": stream, "temperature": 0.2}
    if tools: body["tools"] = [TOOL]
    status, raw, secs = read_all(base, body)
    if save_raw:
        os.makedirs(save_raw, exist_ok=True)
        open(os.path.join(save_raw, f"{tag}.{'sse' if stream else 'json'}"), "wb").write(raw)
    c = {"stream": stream, "tools": tools, "secs": round(secs, 1), "http": status, "checks": {}, "notes": []}
    ck = c["checks"]
    ck["http200"] = status == 200
    if status != 200:
        c["notes"].append(raw[:200].decode("utf-8", "replace")); return c
    p = parse(status, raw, stream)
    if p["parse_error"]: c["notes"].append("parse_error " + p["parse_error"])
    ck["no_residue"] = not RESIDUE.search(p["content"])
    if not ck["no_residue"]: c["notes"].append("residue in content: " + RESIDUE.search(p["content"]).group(0))
    ck["reasoning_nonempty"] = bool(p["reasoning"].strip())
    c["reasoning_fields"] = sorted(p["fields"])
    ck["both_reasoning_fields"] = {"reasoning", "reasoning_content"} <= p["fields"] if p["fields"] else False
    c["finish"] = p["finish"]; c["content_len"] = len(p["content"]); c["reasoning_len"] = len(p["reasoning"])
    tcs = [p["tool_calls"][k] for k in sorted(p["tool_calls"])]
    if tools:
        ck["tool_name"] = len(tcs) == 1 and tcs[0]["name"] == "get_weather"
        if not ck["tool_name"]: c["notes"].append(f"tool_calls={[(t['name']) for t in tcs]}")
        if tcs:
            ok_json, ok_schema, why = check_args(tcs[0]["args"] or "")
            ck["args_json"] = ok_json; ck["args_schema"] = ok_schema
            if why: c["notes"].append(why)
            tid = tcs[0]["id"]
            # id closure: id present and a 2nd turn using it is accepted and produces an answer
            if tid:
                m2 = msgs + [{"role": "assistant", "content": None, "tool_calls": [{"id": tid, "type": "function", "function": {"name": tcs[0]["name"], "arguments": tcs[0]["args"] or "{}"}}]},
                             {"role": "tool", "tool_call_id": tid, "content": json.dumps({"city": "Taipei", "temp_c": 24, "sky": "cloudy"})}]
                b2 = {"model": "qwen-local", "messages": m2, "tools": [TOOL], "max_tokens": 3000, "stream": False, "temperature": 0.2}
                s2, raw2, _ = read_all(base, b2)
                ok2 = s2 == 200
                if ok2:
                    try:
                        mm = json.loads(raw2)["choices"][0]["message"]; txt = mm.get("content") or ""
                        ok2 = bool(txt.strip()) and not RESIDUE.search(txt) and "24" in txt
                        if not ok2: c["notes"].append("turn2 content empty/residue/no '24'")
                    except Exception as ex:
                        ok2 = False; c["notes"].append("turn2 parse " + repr(ex))
                else: c["notes"].append(f"turn2 http {s2}")
                ck["tool_call_id_closure"] = ok2
            else:
                ck["tool_call_id_closure"] = False; c["notes"].append("tool_call without id")
        else:
            ck["args_json"] = ck["args_schema"] = ck["tool_call_id_closure"] = False
    else:
        ck["no_tool_calls_leaked"] = len(tcs) == 0
        ck["content_nonempty"] = bool(p["content"].strip())
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True); ap.add_argument("--engine", required=True); ap.add_argument("--label", required=True)
    ap.add_argument("--out"); ap.add_argument("--save-raw")
    ap.add_argument("--repeat", type=int, default=1)
    A = ap.parse_args()
    res = {"engine": A.engine, "label": A.label, "base": A.base, "ts": time.strftime("%F %T"), "cells": []}
    for rep in range(A.repeat):
        for stream in (True, False):
            for tools in (True, False):
                tag = f"{A.engine}_{'stream' if stream else 'plain'}_{'tools' if tools else 'notools'}"
                print(f"[{A.label}] {tag} ...", flush=True)
                c = run_cell(A.base, stream, tools, A.save_raw if rep == 0 else None, tag)
                c["tag"] = tag; c["rep"] = rep
                bad = [k for k, v in c["checks"].items() if v is False and k != "both_reasoning_fields"]
                print(f"   http={c['http']} {c['secs']}s fields={c.get('reasoning_fields')} fail={bad} {c['notes'][:2]}", flush=True)
                res["cells"].append(c)
    if A.out: json.dump(res, open(A.out, "w"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
