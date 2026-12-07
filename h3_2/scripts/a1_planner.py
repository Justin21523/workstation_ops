"""H3-2 A1 (read-only): rebuild the exact Planner request (system + user messages + JSON schema) from the story_packet stored with a candidate,
using the production functions; optionally send it once to the live LLM (8080) for an example raw response. No DB access beyond the HTTP detail API."""
import json, sys, urllib.request
from h3_studio.planning.context_cache import split_planner_payload
from h3_studio.planning.schema_builder import build_llm_clip_schema
from h3_studio.planning.service import _authored_line_ids
from h3_studio.planning.system_prompts import CLIP_SPEC_SYSTEM_PROMPT
from h3_studio.planning.schemas import StoryPacket
from h3_studio.story.packet import build_planner_input_payload, stable_planner_json
fmt = lambda c: f"{c[:8]}-{c[8:12]}-{c[12:16]}-{c[16:20]}-{c[20:]}"
out = {}
for label, cid in (("EP7_clip1_#79", "9bedd4e63c7744e8a8e14a353862340f"), ("EP1_clip2_#4", None)):
    S = {s["label"]: s["id"] for s in json.load(open("/mnt/c/ai_projects/workstation_ops/h3_0/evidence/samples.json"))}
    cid = cid or S["EP1c2#4"]
    d = json.load(urllib.request.urlopen(f"http://127.0.0.1:8000/api/v1/review/candidates/{fmt(cid)}/detail"))
    packet = StoryPacket.model_validate(d["quality_gate"]["story_packet"])
    bp = packet.beat_execution_plan or {}
    schema = build_llm_clip_schema(tuple(str(i) for i in (bp.get("allowed_event_ids_this_clip") or ())), tuple(packet.valid_speakers), fixed_dialogue_mode=None, authored_line_ids=_authored_line_ids(packet))
    payload = build_planner_input_payload(packet, creative_direction="")
    parts = split_planner_payload(payload, profile_key="qwen3.6-35b-a3b")
    out[label] = {"system": CLIP_SPEC_SYSTEM_PROMPT, "user_stable_prefix": parts.stable_prefix, "user_dynamic_suffix": parts.dynamic_suffix, "json_schema": schema,
                  "params": {"temperature": 0.25, "top_p": 0.9, "top_k": 20, "min_p": 0.05, "repeat_penalty": 1.05, "max_tokens": 1536},
                  "stored_clip_spec_dialogue_turns": d["clip_spec"]["dialogue_turns"], "stored_clip_spec_speech_contract": d["clip_spec"].get("speech_contract"),
                  "stored_clip_spec_core": {k: d["clip_spec"].get(k) for k in ("purpose", "actions", "ending_state", "silent_head_seconds", "silent_tail_seconds", "clip_mode")},
                  "stored_authored_dialogue_lines": packet.authored_dialogue_lines, "compiler_version": d["clip_spec"].get("compiler_version"),
                  "field_provenance": d["clip_spec"].get("field_provenance")}
    print(label, "system chars", len(CLIP_SPEC_SYSTEM_PROMPT), "prefix", len(parts.stable_prefix), "suffix", len(parts.dynamic_suffix), "schema keys", list(schema.get("properties", {}))[:20])
json.dump(out, open("/mnt/c/ai_projects/workstation_ops/h3_2/evidence/A1_planner_requests.json", "w"), ensure_ascii=False, indent=1)
