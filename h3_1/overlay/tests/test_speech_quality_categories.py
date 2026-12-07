from h3_studio.production.quality_contracts import speech_adherence_result


def test_exact_asr_line_is_dialogue_match() -> None:
    result = speech_adherence_result(expected="I found the key.", observed="I found the key.")
    assert result["status"] == "PASS"
    assert result["failure_class"] == "DIALOGUE_MATCH"
    assert result["sequence_order_valid"] is True


def test_extra_asr_words_are_blocked_and_classified() -> None:
    result = speech_adherence_result(
        expected="I found the key.", observed="I found the key yesterday in the harbor."
    )
    assert result["status"] == "BLOCKING"
    assert result["failure_class"] == "DIALOGUE_EXTRA"
    assert "yesterday" in result["unexpected_words"]


def test_missing_tail_is_classified_as_truncation() -> None:
    result = speech_adherence_result(expected="I found the key and brought it home.", observed="I found the key")
    assert result["status"] == "BLOCKING"
    assert result["failure_class"] == "DIALOGUE_TRUNCATED"


def test_unrelated_asr_is_classified_as_gibberish_or_unrelated() -> None:
    result = speech_adherence_result(expected="I found the key.", observed="bonjour bateau demain")
    assert result["status"] == "BLOCKING"
    assert result["failure_class"] == "GIBBERISH_OR_UNRELATED_SPEECH"


def test_real_p2_trailing_speech_91002_and_91102_are_blocked() -> None:
    expected = "First part of Zara's long navigation log."

    # Clean observation must pass
    clean_result = speech_adherence_result(expected=expected, observed="First part of Zara's long navigation log.")
    assert clean_result["status"] == "PASS"
    assert clean_result["failure_class"] == "DIALOGUE_MATCH"
    assert clean_result["trailing_speech_detected"] is False
    assert clean_result["trailing_words"] == []

    # 91002 failure: trailing extra words
    obs_91002 = "First part of Zara's long navigation log. This is finishes the finish years of Bill K. Mistart."
    res_91002 = speech_adherence_result(expected=expected, observed=obs_91002)
    assert res_91002["status"] == "BLOCKING"
    assert res_91002["failure_class"] == "DIALOGUE_EXTRA"
    assert res_91002["trailing_speech_detected"] is True
    assert "finishes" in res_91002["trailing_words"]
    assert "finish" in res_91002["trailing_words"]

    # 91102 failure: trailing extra words
    obs_91102 = "First part of Zara's long navigation log. To finish is the yield rate stanger."
    res_91102 = speech_adherence_result(expected=expected, observed=obs_91102)
    assert res_91102["status"] == "BLOCKING"
    assert res_91102["failure_class"] == "DIALOGUE_EXTRA"
    assert res_91102["trailing_speech_detected"] is True
    assert "finish" in res_91102["trailing_words"]
    assert "stanger" in res_91102["trailing_words"]
