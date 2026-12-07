"""LF2-R4T-F13: proposal-level (pre-compile) dialogue-leak detection.

``dialogue_turns[].text`` is the only authoritative location for spoken
text. The LLM may describe *that* a character speaks ("Character A answers
quickly") but must never narrate the *exact words* as prose in
purpose/story_intent/actions/audio/ending_state/subtext/emotional_goal --
whether by duplicating an already-authored dialogue line, or by inventing
new narrated speech the compiler never sees as a real dialogue turn.

This check used to only exist inside the H3 execution-prompt compiler
(``h3_execution_prompt.validate_silent_h3_execution_prompt``), which fires
after a full LLM round-trip and, on SILENT clips, has zero retry budget
(``PROMPT_COMPILER_INVARIANT_FAILED`` is deterministic and always fails
identically twice). Running the same detection here, on the raw
``LLMClipProposal``, lets a leak get caught and repaired within the normal
bounded-repair loop -- one targeted repair call, not a wasted full replan.

Short-dialogue false-positive guard (LF2-R4T-F13 section G): a bare name or
short word ("Alberto!", "Yes!") appearing elsewhere in prose must never
count as a leak on its own. Only three signals count as real evidence:
(1) the free-text field contains a quote-mark-delimited span matching an
authored dialogue line, (2) a speech-verb sits within a short window of a
quote mark (the pattern already proven live on the real Luca episode), or
(3) for a *long* dialogue line, high-overlap near-exact multi-word text
appears in the free-text field even without quote marks.
"""

from __future__ import annotations

import re
from typing import Any

# Moved here from h3_execution_prompt.py so both the pre-compile proposal
# check and the post-compile SILENT-prompt guard share one definition.
#
# LF2-R4T-F13 real-production finding (Clip 10, live Luca episode): a bare
# ASCII apostrophe is also the possessive/contraction character ("Luca's",
# "don't"), so "...respond to Luca's school story..." matched the speech
# verb "respond" + the apostrophe in "Luca's" and was wrongly flagged as
# narrated quoted speech -- a false positive that forced an unnecessary
# replan on completely ordinary prose. A genuine quote-opening character is
# never immediately preceded by a word character (a possessive/contraction
# apostrophe always is), so the trailing (?<!\w) rules out that case while
# still matching a real narrated quote like "warmth: 'You're here!'".
NARRATED_SPEECH_RE = re.compile(
    r"\b(?:speaks?|says?|said|responds?|replies?|reply|exclaims?|shouts?|"
    r"calls?\s+out|whispers?|answers?|murmurs?|mutters?)\b[^.!?]{0,60}"
    "(?<!\\w)['\u2018\u201c]",
    re.IGNORECASE,
)

# A live-run finding (LF2-R4T-F13 production acceptance, real Clip 7):
# NARRATED_SPEECH_RE requires a quote mark, so it never catches "Luca speaks
# first, fast and breathless. Alberto tries to interrupt with a greeting." --
# there is no quoted text, but the audio field is still narrating an active
# spoken exchange in prose. That is only detectable as wrong when
# dialogue_turns is empty: a structurally SILENT Clip whose audio field
# describes a named character actively speaking/interrupting/talking is
# self-contradictory (the Clip claims no speech happens, but its own audio
# field narrates a dialogue exchange). Requires a capitalized name-like
# token near the verb (not just a bare speech verb anywhere) specifically to
# avoid flagging legitimate background ambience ("gulls call out", "distant
# market chatter") -- those describe environmental sound, not a named
# character's speech. Scoped to the "audio" field and the empty-
# dialogue_turns case to avoid flagging a Clip that has real dialogue.
_AUDIO_UNQUOTED_SPEECH_EXCHANGE_RE = re.compile(
    r"\b[A-Z][a-z]+\b[^.!?]{0,25}\b(?:speaks?|talks?|interrupts?|responds?|"
    r"replies?|reply|exclaims?|shouts?|whispers?|answers?)\b",
)

_FREEFORM_DIALOGUE_FIELDS = (
    "purpose",
    "story_intent",
    "actions",
    "audio",
    "ending_state",
    "subtext",
    "emotional_goal",
)

# Below this many words, a bare substring match is not trustworthy evidence
# on its own (a character's name, or a short exclamation, can legitimately
# recur in ordinary prose) -- require quote-delimited or speech-verb-adjacent
# evidence instead. See test_short_dialogue_name_is_not_a_false_positive.
_SHORT_LINE_WORD_THRESHOLD = 4
_QUOTE_PAIRS = ('"', "'", "\u2018\u2019", "\u201c\u201d")


def _quoted_spans(text: str) -> list[str]:
    spans: list[str] = []
    for quote in _QUOTE_PAIRS:
        open_char, close_char = (quote[0], quote[1]) if len(quote) == 2 else (quote, quote)
        pattern = re.compile(re.escape(open_char) + r"([^" + re.escape(open_char + close_char) + r"]{2,240})" + re.escape(close_char))
        spans.extend(match.group(1).strip() for match in pattern.finditer(text))
    return spans


def find_dialogue_leaks(
    *,
    proposal_fields: dict[str, Any],
    dialogue_turns: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Return a list of ``{field, offending_text, dialogue_turn_order}``
    leaks found in the free-text fields of a proposal payload.

    ``dialogue_turns`` is the proposal's own authored turns (each a dict
    with at least ``order``/``text``) -- exact/near-exact duplication of one
    of these lines in a free-text field is always a leak. The narrated
    speech-verb+quote pattern is checked independently, regardless of
    whether it matches an authored line, since it is evidence of invented
    (not just duplicated) narrated speech.
    """
    findings: list[dict[str, str]] = []
    turns_by_order = {
        int(turn["order"]): str(turn.get("text", "")) for turn in dialogue_turns if turn.get("text")
    }
    for field in _FREEFORM_DIALOGUE_FIELDS:
        value = proposal_fields.get(field)
        if not isinstance(value, str) or not value.strip():
            continue
        quoted = _quoted_spans(value)
        for order, line in turns_by_order.items():
            word_count = len(line.split())
            duplicated = False
            if word_count >= _SHORT_LINE_WORD_THRESHOLD:
                normalized_line = " ".join(line.casefold().split())
                normalized_value = " ".join(value.casefold().split())
                if normalized_line in normalized_value:
                    duplicated = True
            if not duplicated:
                normalized_line = " ".join(line.casefold().split())
                for span in quoted:
                    if " ".join(span.casefold().split()) == normalized_line:
                        duplicated = True
                        break
            if duplicated:
                findings.append(
                    {
                        "field": field,
                        "offending_text": line,
                        "dialogue_turn_order": str(order),
                    }
                )
        if NARRATED_SPEECH_RE.search(value):
            findings.append(
                {
                    "field": field,
                    "offending_text": NARRATED_SPEECH_RE.search(value).group(0),  # type: ignore[union-attr]
                    "dialogue_turn_order": "",
                }
            )
        if field == "audio" and not turns_by_order:
            match = _AUDIO_UNQUOTED_SPEECH_EXCHANGE_RE.search(value)
            if match:
                findings.append(
                    {
                        "field": field,
                        "offending_text": match.group(0),
                        "dialogue_turn_order": "",
                    }
                )
    return findings
