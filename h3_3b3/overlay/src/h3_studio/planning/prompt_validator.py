from __future__ import annotations

import re


class PromptFormatError(ValueError):
    """Raised when a prompt is not the complete Prompt Master document."""


# Keep this list deliberately explicit: ComfyUI receives only this canonical
# document, never free-form LLM text.
REQUIRED_BLOCKS = (
    "GLOBAL REFERENCE DEFINITIONS:",
    "SUBJECT DEFINITIONS:",
    "ABSOLUTE SUBJECT-SPEAKER-AUDIO-BODY-MOUTH BINDING:",
    "VOICE IDENTITY LOCK:",
    "VISUAL IDENTITY AND PHYSICAL SPEAKER LOCK:",
    "SPEAKER HANDOFF PROTOCOL:",
    "STYLE:",
    "CONTINUITY:",
    "STORY INTENT:",
    "CAMERA:",
    "ACTION / DIALOGUE TIMELINE:",
    "AUDIO:",
    "IMPORTANT CONSTRAINTS:",
    "ENDING STATE:",
)


def validate_complete_prompt(prompt: str) -> str:
    """Validate the exact ordered Prompt Master envelope sent to ComfyUI."""
    value = prompt.strip()
    if not value:
        raise PromptFormatError("prompt must not be blank")
    positions: list[int] = []
    for heading in REQUIRED_BLOCKS:
        position = value.find(heading)
        if position < 0:
            raise PromptFormatError(f"prompt is missing required block: {heading}")
        positions.append(position)
    if positions != sorted(positions) or len(set(positions)) != len(positions):
        raise PromptFormatError("Prompt Master blocks are out of order or duplicated")
    if "<d>[" in value and not re.search(r"<d>\[[^\]]+\] .+</d>", value, re.DOTALL):
        raise PromptFormatError("dialogue markup is incomplete")
    if (
        "SPEAKER HANDOFF PROTOCOL:" in value
        and "SILENT BRIDGE — no active speaker" not in value
        and "Inactive listener lips remain CLOSED." not in value
    ):
        raise PromptFormatError("listener mouth lock is incomplete")
    return value
