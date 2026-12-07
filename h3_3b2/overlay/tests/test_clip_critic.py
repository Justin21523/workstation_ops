from __future__ import annotations

import pytest
from pydantic import ValidationError

from h3_studio.planning.critic import ClipCritique


def test_clip_critique_is_data_only_and_strict() -> None:
    critique = ClipCritique.model_validate(
        {
            "overall_risk": "MEDIUM",
            "issues": [
                {
                    "severity": "WARNING",
                    "field_path": "dialogue_turns",
                    "reason": "Dialogue is dense.",
                    "repair_suggestion": "Shorten one line.",
                }
            ],
        }
    )
    assert critique.issues[0].field_path == "dialogue_turns"


def test_clip_critique_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        ClipCritique.model_validate({"overall_risk": "LOW", "execute": "rm -rf"})
