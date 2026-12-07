"""P12.14.2: the schema sent to llama.cpp must be (a) derived from the Studio model, (b) free of grammar-exploding repetitions."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from h3_studio.planning.creative_dialogue_director import CreativeDialogueProposal, build_wire_schema, compile_director_proposal
from h3_studio.production.adaptive_speech_timing import AdaptiveSpeechDurationModel

ROOT = Path(__file__).resolve().parents[2]
CYD = Path(__file__).resolve().parent / "fixtures"
CONVERTER = Path("/mnt/c/ai_tools/llama.cpp-vulkan-r9700-b9235/examples/json_schema_to_grammar.py")
LLAMA_MAX_REPETITION = 2000                     # src/llama-grammar.cpp MAX_REPETITION_THRESHOLD


def test_shipped_schema_files_are_exactly_what_the_current_studio_model_produces():
    full = CreativeDialogueProposal.model_json_schema()
    assert json.loads((CYD / "director_proposal_schema.json").read_text()) == full
    assert (CYD / "director_wire_schema.json").read_text() == json.dumps(build_wire_schema(full), indent=1, sort_keys=True)
    assert subprocess.run([sys.executable, str(ROOT / "backend/scripts/p12_14_2_export_wire_schema.py"), "--check", str(CYD / "director_wire_schema.json")]).returncode == 0


def test_the_original_failure_is_reproduced_by_the_full_schema_and_gone_in_the_wire_schema():
    full = json.dumps(CreativeDialogueProposal.model_json_schema())
    assert '"maxLength": 2000' in full                           # DirectorTurn.text -> char{1,2000} -> llama.cpp refuses the whole grammar
    wire = json.dumps(build_wire_schema(CreativeDialogueProposal.model_json_schema()))
    assert "maxLength" not in wire and "maxItems" not in wire and "$ref" not in wire


@pytest.mark.skipif(not CONVERTER.exists(), reason="llama.cpp converter not available")
def test_generated_gbnf_has_no_repetition_at_or_above_llama_cpp_limit():
    def repetitions(schema_path: Path) -> list[int]:
        out = subprocess.run([sys.executable, str(CONVERTER), str(schema_path)], capture_output=True, text=True, check=True).stdout
        nums = [int(x) for m in re.findall(r"\{(\d+)(?:,(\d*))?\}", out) for x in m if x]
        return nums

    assert max(repetitions(CYD / "director_proposal_schema.json")) >= LLAMA_MAX_REPETITION         # full schema: this is what broke the real run
    assert max(repetitions(CYD / "director_wire_schema.json"), default=0) < 100                      # wire schema: nothing near the limit


def test_wire_schema_accepts_every_field_the_studio_model_can_emit_and_enumerates_delivery():
    full = CreativeDialogueProposal.model_json_schema()
    wire = build_wire_schema(full)
    t_full = full["$defs"]["DirectorTurn"]["properties"]
    t_wire = wire["properties"]["turns"]["items"]["properties"]
    assert set(t_full) == set(t_wire)
    assert wire["properties"]["turns"]["items"]["required"] == full["$defs"]["DirectorTurn"]["required"]
    assert "HESITANT" in t_wire["delivery"]["enum"] and t_wire["utterance_state"]["enum"] == ["COMPLETE", "INTERRUPTED", "TRAILING_OFF"]


def test_a_proposal_shaped_exactly_like_the_wire_schema_compiles_in_the_real_allocator():
    sample = {"participants": ["luca", "alberto"], "turns": [{"speaker_key": "luca", "text": "Where were you?", "delivery": "FAST", "utterance_state": "COMPLETE"},
                                                               {"speaker_key": "alberto", "text": "Out. Fishing.", "delivery": "HESITANT"}]}
    res = compile_director_proposal(CreativeDialogueProposal.model_validate(sample), continuation_id="wire", duration_model=AdaptiveSpeechDurationModel())
    assert res.ok, res.errors
