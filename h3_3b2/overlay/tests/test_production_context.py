import hashlib

import pytest

from h3_studio.integrations.llm.protocol import (
    LLMGenerationRequest,
    LLMGenerationResponse,
    LLMProvider,
)
from h3_studio.planning.prompt_master import PromptMaster, PromptMasterResult
from h3_studio.planning.quality_gate import (
    validate_clip_quality,
)
from h3_studio.planning.schemas import ClipSpec, StoryPacket
from h3_studio.planning.service import PlanningService, PlanningServiceError
from h3_studio.production.speaker_binding import DialogueTurn, SpeakerBinding


# Mock LLM Provider for Testing Bounded Repair
class MockLlmProvider(LLMProvider):
    def __init__(self, responses: list[str]):
        self.responses = responses
        self.attempts = 0
        self.last_request = None

    async def generate(self, request: LLMGenerationRequest) -> LLMGenerationResponse:
        self.last_request = request
        if self.attempts < len(self.responses):
            resp = LLMGenerationResponse(content=self.responses[self.attempts], model="mock-model")
            self.attempts += 1
            return resp
        raise RuntimeError("No mock response left")

    async def close(self) -> None:
        pass


@pytest.fixture
def generic_packet() -> StoryPacket:
    return StoryPacket(
        episode_title="Test Episode A",
        act_title="Act 1",
        scene_title="Scene 1",
        beat_title="Beat 1",
        goal="Generic goal",
        conflict="Generic conflict",
        entry_state={"description": "A"},
        required_change="B",
        exit_state={"description": "C"},
        valid_speakers=("char_a", "char_b"),
        creative_director_context={
            "characters": {
                "char_a": {
                    "core_desire": "Freedom",
                    "speech_style": "Poetic",
                    "secrets": ("Secret A",),
                },
                "char_b": {
                    "core_desire": "Power",
                    "speech_style": "Abrupt",
                    "secrets": ("Secret B",),
                },
            },
            "relationships": (
                {
                    "character_a": "char_a",
                    "character_b": "char_b",
                    "relationship_state": "Tense conflict",
                },
            ),
            "world": {"physical_rules": "Always rain"},
            "directing": {"visual_grammar": "Cinematic close-up"},
            "audio": {"silence_usage": "Absolute quiet during speaker handoff"},
        },
        creative_context_provenance={},
        story_memory={
            "clip_index": 1,
            "character_knowledge": {"char_a": {"unknown": ["Secret B"]}},
        },
        episode_bible={"premise": "Test premise"},
        production_constraints={},
        reference_preset_summary="Generic Preset",
        progress={"remaining_clip_budget": 5},
        canonical_history=[],
    )


@pytest.fixture
def valid_spec() -> ClipSpec:
    return ClipSpec(
        purpose="Advance story",
        story_intent="Char A meets Char B",
        style="Cinematic",
        continuity="Continuing from harbor",
        camera="Close-up",
        actions="Char A sits on the left side, Char B sits on the right.",
        audio="Wind blowing",
        ending_state="Both characters seated",
        bindings=(
            SpeakerBinding(
                speaker_key="char_a",
                character_label="Character A",
                subject_index=1,
                picture_slot_indexes=(1,),
                audio_slot_index=1,
            ),
            SpeakerBinding(
                speaker_key="char_b",
                character_label="Character B",
                subject_index=2,
                picture_slot_indexes=(2,),
                audio_slot_index=2,
            ),
        ),
        dialogue_turns=(
            DialogueTurn(order=1, speaker_key="char_a", text="Hello there.", language="English"),
            DialogueTurn(
                order=2, speaker_key="char_b", text="What do you want?", language="English"
            ),
        ),
        first_speaker="char_a",
        last_speaker="char_b",
    )


# ----------------------------------------------------------------------
# 1. PromptMaster Result & Deterministic Join
# ----------------------------------------------------------------------
def test_prompt_master_structured_result(valid_spec):
    pm = PromptMaster()
    res = pm.format_to_result(
        valid_spec, speaker_audio_tags={"char_a": "<Audio 1>", "char_b": "<Audio 2>"}
    )

    assert isinstance(res, PromptMasterResult)
    assert len(res.blocks) == 14

    # 驗證 key, title 與 content
    for block in res.blocks:
        assert block.key is not None
        assert block.title is not None
        assert block.content is not None

    # 證明: render_prompt(blocks) == final_prompt
    reconstructed_lines = []
    for b in res.blocks:
        reconstructed_lines.append(f"{b.title}:\n\n{b.content}")
    reconstructed_prompt = "\n\n\n".join(reconstructed_lines).strip()

    assert reconstructed_prompt == res.final_prompt

    # 證明 prompt hash 一致性
    expected_hash = hashlib.sha256(reconstructed_prompt.encode("utf-8")).hexdigest()
    assert res.prompt_sha256 == expected_hash


# ----------------------------------------------------------------------
# 2. Multi-layer Validator Stage Checks (PASS vs WARNING vs BLOCKING)
# ----------------------------------------------------------------------
def test_validator_stages_pass_and_warnings(valid_spec, generic_packet):
    # 情況 A: 完全合格的 ClipSpec -> 8個 stages 均為 PASS
    report = validate_clip_quality(valid_spec, generic_packet)
    assert report.passed is True
    assert report.stages["SCHEMA"].status == "PASS"
    assert report.stages["STORY_SEMANTIC"].status == "PASS"
    assert report.stages["CHARACTER_KNOWLEDGE"].status == "PASS"
    assert report.stages["SPEAKER_BINDING"].status == "PASS"
    assert report.stages["CONTINUITY"].status == "PASS"
    assert report.stages["PROMPT_CONTRACT"].status == "PASS"
    assert report.stages["WORKFLOW_READINESS"].status == "PASS"

    # 情況 B: TIMING_DENSITY 警告不應該阻斷 (WARNING must not block READY_TO_RENDER)
    # 我們可以透過增加超長對話觸發警告
    long_text = "Word " * 60  # 300字
    warning_spec = valid_spec.model_copy(
        update={"dialogue_turns": (DialogueTurn(order=1, speaker_key="char_a", text=long_text),)}
    )

    report_w = validate_clip_quality(warning_spec, generic_packet)
    assert report_w.stages["TIMING_DENSITY"].status == "WARNING"
    # READY_TO_RENDER 語意: 雖有 WARNING，但沒有 BLOCKING -> passed=True
    assert report_w.passed is True


def test_validator_stages_blocking(valid_spec, generic_packet):
    # 情況 C: 發言人超界違反角色限制 -> BLOCKING
    invalid_spec = valid_spec.model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="unauthorized_speaker", text="Hey"),
            )
        }
    )
    report_b = validate_clip_quality(invalid_spec, generic_packet)
    assert report_b.stages["STORY_SEMANTIC"].status == "BLOCKING"
    assert report_b.passed is False

    # 情況 D: 角色知道其不該知道的秘密 -> CHARACTER_KNOWLEDGE BLOCKING
    secret_leak_spec = valid_spec.model_copy(
        update={
            "dialogue_turns": (
                DialogueTurn(order=1, speaker_key="char_a", text="I know your Secret B!"),
            )
        }
    )
    report_sec = validate_clip_quality(secret_leak_spec, generic_packet)
    assert report_sec.stages["CHARACTER_KNOWLEDGE"].status == "BLOCKING"
    assert report_sec.passed is False


# ----------------------------------------------------------------------
# 3. Bounded Repair Closed-loop Loop
# ----------------------------------------------------------------------
@pytest.mark.asyncio
async def test_bounded_repair_succeeds(generic_packet):
    # 第一輪 LLM 傳回一個有 BLOCKING 錯誤的 ClipSpec (例如 speaker_key="char_c" 犯規)
    bad_spec_json = """{
        "purpose": "Advance", "story_intent": "Int", "style": "St", "continuity": "Con",
        "camera": "Cam", "actions": "Act", "audio": "Aud", "ending_state": "End",
        "bindings": [],
        "dialogue_turns": [{"order": 1, "speaker_key": "char_c", "text": "Wrong speaker"}]
    }"""

    # 第二輪 LLM 傳回修正後的 ClipSpec
    good_spec_json = """{
        "purpose": "Advance", "story_intent": "Int", "style": "St", "continuity": "Con",
        "camera": "Cam", "actions": "Act", "audio": "Aud", "ending_state": "End",
        "bindings": [
            {"speaker_key": "char_a", "character_label": "Character A", "subject_index": 1, "picture_slot_indexes": [1], "audio_slot_index": 1}
        ],
        "dialogue_turns": [{"order": 1, "speaker_key": "char_a", "text": "Correct speaker"}],
        "first_speaker": "char_a",
        "last_speaker": "char_a"
    }"""

    provider = MockLlmProvider([bad_spec_json, good_spec_json])
    service = PlanningService(provider, max_repairs=1)

    spec = await service.plan(generic_packet)
    assert isinstance(spec, ClipSpec)
    assert spec.dialogue_turns[0].speaker_key == "char_a"

    repair_history = getattr(spec, "_repair_history", [])
    assert len(repair_history) == 2
    assert repair_history[0]["status"] == "FAIL"
    assert repair_history[1]["status"] == "PASS"


@pytest.mark.asyncio
async def test_bounded_repair_fails_closed(generic_packet):
    # 連續兩次傳回錯誤的 ClipSpec
    bad_spec_json = """{
        "purpose": "Advance", "story_intent": "Int", "style": "St", "continuity": "Con",
        "camera": "Cam", "actions": "Act", "audio": "Aud", "ending_state": "End",
        "bindings": [],
        "dialogue_turns": [{"order": 1, "speaker_key": "char_c", "text": "Wrong speaker"}]
    }"""

    provider = MockLlmProvider([bad_spec_json, bad_spec_json])
    service = PlanningService(provider, max_repairs=1)

    with pytest.raises(PlanningServiceError) as excinfo:
        await service.plan(generic_packet)
    assert "REPLAN_REQUIRED" in str(excinfo.value)


# ----------------------------------------------------------------------
# 4. Creative Context Serialization to LLM Provider
# ----------------------------------------------------------------------
@pytest.mark.asyncio
async def test_creative_context_reaches_provider(generic_packet):
    spec_json = """{
        "purpose": "Advance", "story_intent": "Int", "style": "St", "continuity": "Con",
        "camera": "Cam", "actions": "Act", "audio": "Aud", "ending_state": "End",
        "bindings": [
            {"speaker_key": "char_a", "character_label": "Character A", "subject_index": 1, "picture_slot_indexes": [1], "audio_slot_index": 1}
        ],
        "dialogue_turns": [{"order": 1, "speaker_key": "char_a", "text": "General"}],
        "first_speaker": "char_a",
        "last_speaker": "char_a"
    }"""
    provider = MockLlmProvider([spec_json])
    service = PlanningService(provider)

    await service.plan(generic_packet)

    # 驗證 provider request 內有完整且合規 of StoryPacket 序列化資料
    last_req = provider.last_request
    assert last_req is not None
    user_msg = next(m.content for m in last_req.messages if m.role == "user")

    # 檢查確實傳遞了 advisory creative director context 中的欄位與 values
    assert "Poetic" in user_msg  # char_a speech_style
    assert "Always rain" in user_msg  # world setting
    assert "Tense conflict" in user_msg  # relationships
