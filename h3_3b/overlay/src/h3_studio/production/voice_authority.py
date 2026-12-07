"""Evidence checks for the immutable voice/reference injection chain."""

from __future__ import annotations

from collections.abc import Iterable
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any

from h3_studio.domain.enums import ReferenceSlotKind
from h3_studio.workflows.injector import ReferenceInjection

if TYPE_CHECKING:
    from h3_studio.planning.schemas import ClipSpec


def build_voice_authority_evidence(
    reference_snapshot: list[dict[str, Any]],
    api_prompt: dict[str, dict[str, Any]],
    active_speaker_keys: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Compare staged audio references with semantic LoadAudio inputs."""

    active = set(active_speaker_keys or ())
    expected = [
        item
        for item in reference_snapshot
        if item.get("slot_kind") == "AUDIO"
        and item.get("is_primary_voice") is True
        and (active_speaker_keys is None or item.get("speaker_key") in active)
    ]
    expected.sort(key=lambda item: int(item.get("slot_index", 0)))
    loaders = [
        (node_id, node)
        for node_id, node in api_prompt.items()
        if isinstance(node, dict) and node.get("class_type") == "LoadAudio"
    ]
    loaders.sort(key=lambda item: int(item[0]) if str(item[0]).isdigit() else 0)
    bindings: list[dict[str, Any]] = []
    valid = True
    for index, reference in enumerate(expected):
        staging = reference.get("staging") or {}
        expected_path = staging.get("staged_input_path") or reference.get("input_path")
        node_id = loaders[index][0] if index < len(loaders) else None
        node = loaders[index][1] if index < len(loaders) else None
        actual_path = (node.get("inputs") or {}).get("audio") if isinstance(node, dict) else None
        source_checksum = reference.get("checksum")
        staged_checksum = staging.get("destination_checksum")
        path_checksum = None
        if isinstance(expected_path, str) and Path(expected_path).is_file():
            path_checksum = sha256(Path(expected_path).read_bytes()).hexdigest()
        item_valid = bool(
            expected_path
            and actual_path == expected_path
            and source_checksum
            and staged_checksum == source_checksum
            and (path_checksum is None or path_checksum == source_checksum)
        )
        valid = valid and item_valid
        bindings.append(
            {
                "slot_index": reference.get("slot_index"),
                "speaker_key": reference.get("speaker_key"),
                "subject_key": reference.get("subject_key"),
                "entity_key": reference.get("entity_key"),
                "reference_id": reference.get("reference_id"),
                "reference_version": reference.get("reference_version"),
                "audio_slot": reference.get("slot_index"),
                "source_checksum": source_checksum,
                "staged_checksum": staged_checksum,
                "expected_staged_path": expected_path,
                "actual_api_path": actual_path,
                "api_node": node_id,
                "valid": item_valid,
            }
        )
    return {
        "schema_version": "r4s-v1",
        "valid": valid,
        "required_primary_voice_references": len(expected),
        "bindings": bindings,
    }


def build_active_speech_bindings(
    spec: ClipSpec,
    references: tuple[ReferenceInjection, ...],
    api_prompt: dict[str, dict[str, Any]],
    *,
    staged_references: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Prove every active turn's Subject/Entity/Voice/API chain.

    Character voice authority remains available in the reference snapshot, but
    only speakers that occur in ``spec.dialogue_turns`` become active speech
    bindings.  This distinction makes silent clips unambiguous.
    """
    errors: list[str] = []
    audio_refs = [item for item in references if item.slot_kind is ReferenceSlotKind.AUDIO]
    by_speaker: dict[str, list[ReferenceInjection]] = {}
    by_slot: dict[int, ReferenceInjection] = {}
    for ref in audio_refs:
        if ref.slot_index in by_slot:
            errors.append(f"DIALOGUE_SPEAKER_UNRESOLVED: duplicate audio slot {ref.slot_index}")
        by_slot[ref.slot_index] = ref
        if ref.speaker_key:
            by_speaker.setdefault(ref.speaker_key, []).append(ref)
    loaders = [
        (str(node_id), node)
        for node_id, node in api_prompt.items()
        if isinstance(node, dict) and node.get("class_type") == "LoadAudio"
    ]
    loaders.sort(key=lambda item: int(item[0]) if item[0].isdigit() else 0)
    # LF2-R4T-F13 real-production finding (Clip 7, live Luca episode): slot
    # indexes are scoped per reference kind, not globally unique -- PICTURE
    # slot 1 and AUDIO slot 1 are different physical references that happen
    # to share the same numeric slot_index. Keying this lookup by bare
    # slot_index let a staged PICTURE record silently overwrite the staged
    # AUDIO record at the same slot number (dict last-write-wins), so every
    # active dialogue turn's expected_path/checksum resolved to the wrong
    # (picture) reference -- VOICE_AUTHORITY_PARITY_FAILED fired on every
    # turn for every Clip with 2+ simultaneous active speakers.
    staged_by_slot = {
        int(item["slot_index"]): item
        for item in (staged_references or [])
        if isinstance(item, dict)
        and item.get("slot_index") is not None
        and item.get("slot_kind") == ReferenceSlotKind.AUDIO.value
    }
    bindings: list[dict[str, Any]] = []
    for turn in sorted(spec.dialogue_turns, key=lambda item: item.order):
        matches = by_speaker.get(turn.speaker_key, [])
        if len(matches) != 1:
            errors.append(
                f"DIALOGUE_SPEAKER_UNRESOLVED: turn {turn.order} requires exactly one voice reference for {turn.speaker_key}"
            )
            continue
        ref = matches[0]
        binding_errors_before = len(errors)
        staged = staged_by_slot.get(ref.slot_index, {})
        expected_path = staged.get("staged_input_path") or ref.input_path
        staged_checksum = staged.get("destination_checksum") or ref.checksum
        api_matches = [
            (node_id, node)
            for node_id, node in loaders
            if (node.get("inputs") or {}).get("audio") == expected_path
        ]
        api_present = len(api_matches) == 1
        if not api_present:
            errors.append(
                f"VOICE_AUTHORITY_PARITY_FAILED: turn {turn.order} API audio path does not resolve uniquely"
            )
        if ref.checksum and staged_checksum and ref.checksum != staged_checksum:
            errors.append(f"VOICE_AUTHORITY_PARITY_FAILED: checksum mismatch for {turn.speaker_key}")
        bindings.append(
            {
                "turn_index": turn.order,
                "speaker_key": turn.speaker_key,
                "subject_id": ref.subject_id,
                "entity_id": ref.entity_id,
                "reference_id": ref.reference_id,
                "reference_version": ref.reference_version,
                "reference_checksum": ref.checksum,
                "voice_authority_slot": ref.slot_index,
                "active_speech_audio_slot": ref.slot_index,
                "staged_path": expected_path,
                "staged_checksum": staged_checksum,
                "api_path": expected_path if api_present else None,
                "api_node": api_matches[0][0] if api_present else None,
                "dialogue_sha256": sha256(turn.text.encode("utf-8")).hexdigest(),
                "valid": len(errors) == binding_errors_before,
            }
        )
    return {
        "schema_version": "r4t-f7-voice-v1",
        "valid": not errors,
        "active_speakers": list(dict.fromkeys(turn.speaker_key for turn in spec.dialogue_turns)),
        "active_speech_bindings": bindings,
        "voice_authority_slots": [
            {"speaker_key": ref.speaker_key, "slot_index": ref.slot_index, "reference_id": ref.reference_id, "reference_version": ref.reference_version, "checksum": ref.checksum}
            for ref in audio_refs
        ],
        "errors": list(dict.fromkeys(errors)),
    }


def materialize_picture_authority(
    spec: ClipSpec,
    references: tuple[ReferenceInjection, ...],
) -> ClipSpec:
    """Bind every visual Subject to the locked preset, never to LLM guesses."""
    pictures = [item for item in references if item.slot_kind is ReferenceSlotKind.PICTURE]
    present = set(spec.present_subject_keys)
    updated = []
    for binding in spec.bindings:
        # A bound character who is not actually present/visible in this Clip
        # (present_subject_keys defaults to the full roster, so this is a
        # no-op until that field is deliberately narrowed) must not be forced
        # to resolve a picture reference, and must not have one injected.
        if present and binding.speaker_key not in present:
            updated.append(binding)
            continue
        labels = {
            str(binding.speaker_key).casefold(),
            str(binding.character_label).casefold(),
            str(binding.subject_key or "").casefold(),
            str(binding.entity_key or "").casefold(),
        }
        matches = [
            item
            for item in pictures
            if (
                (item.subject_key and item.subject_key.casefold() in labels)
                or (item.entity_key and item.entity_key.casefold() in labels)
                or (item.subject_id and item.subject_id == binding.subject_id)
                or (item.entity_id and item.entity_id == binding.entity_id)
            )
        ]
        if binding.picture_slot_indexes:
            missing = [
                slot
                for slot in binding.picture_slot_indexes
                if not any(item.slot_index == slot for item in pictures)
            ]
            if missing:
                raise ValueError(
                    f"ACTIVE_SUBJECT_WITHOUT_PICTURE_AUTHORITY: {binding.speaker_key} "
                    f"references missing Picture slot(s) {missing}"
                )
            updated.append(binding)
            continue
        if len(matches) != 1:
            raise ValueError(
                "ACTIVE_SUBJECT_WITHOUT_PICTURE_AUTHORITY: "
                f"could not deterministically resolve {binding.speaker_key}"
            )
        updated.append(
            binding.model_copy(update={"picture_slot_indexes": (matches[0].slot_index,)})
        )
    return spec.model_copy(update={"bindings": tuple(updated)})


def build_reference_authority_evidence(
    spec: ClipSpec,
    references: tuple[ReferenceInjection, ...],
    api_prompt: dict[str, dict[str, Any]],
    prompt: str,
) -> dict[str, Any]:
    """Prove semantic equality across snapshot, PromptMaster and API loaders."""
    errors: list[str] = []
    pictures = [item for item in references if item.slot_kind is ReferenceSlotKind.PICTURE]
    audios = [item for item in references if item.slot_kind is ReferenceSlotKind.AUDIO]
    image_paths = {
        str((node.get("inputs") or {}).get("image"))
        for node in api_prompt.values()
        if isinstance(node, dict) and node.get("class_type") == "LoadImage"
    }
    audio_paths = {
        str((node.get("inputs") or {}).get("audio"))
        for node in api_prompt.values()
        if isinstance(node, dict) and node.get("class_type") == "LoadAudio"
    }
    picture_bindings: list[dict[str, Any]] = []
    present_subjects = set(spec.present_subject_keys)
    for binding in spec.bindings:
        # A bound-but-absent character (present_subject_keys narrower than
        # the full roster) has no injected Picture reference by design (see
        # speaker_binding.py's presence filtering) and no <Subject N> tag in
        # the prompt (see h3_execution_prompt.py:_present_bindings) -- there
        # is nothing to prove parity for.
        if present_subjects and binding.speaker_key not in present_subjects:
            continue
        for slot in binding.picture_slot_indexes:
            ref = next((item for item in pictures if item.slot_index == slot), None)
            expected = ref.input_path if ref else None
            valid = bool(ref and expected in image_paths and f"<Picture {slot}>" in prompt)
            if ref and ref.checksum and ref.input_path:
                path = Path(ref.input_path)
                if path.is_file() and sha256(path.read_bytes()).hexdigest() != ref.checksum:
                    valid = False
                    errors.append(f"PICTURE_CHECKSUM_MISMATCH: slot {slot}")
            if not valid:
                errors.append(
                    "REFERENCE_AUTHORITY_PARITY: Picture mapping is not present in "
                    f"snapshot/prompt/injector for Subject {binding.subject_index}"
                )
            picture_bindings.append({
                "picture_slot": slot,
                "subject_key": binding.subject_key or binding.speaker_key,
                "subject_id": binding.subject_id,
                "entity_key": binding.entity_key or binding.character_label,
                "entity": binding.character_label,
                "path": expected,
                "api_present": expected in image_paths if expected else False,
                "prompt_present": f"<Picture {slot}>" in prompt,
                "valid": valid,
            })
    audio_bindings: list[dict[str, Any]] = []
    for ref in audios:
        if not ref.is_primary_voice:
            continue
        expected = ref.input_path
        actual = expected in audio_paths
        if ref.checksum and Path(expected).is_file():
            actual = actual and sha256(Path(expected).read_bytes()).hexdigest() == ref.checksum
        active_speakers = {
            turn.speaker_key for turn in spec.dialogue_turns
        }
        if ref.speaker_key and ref.speaker_key in active_speakers:
            prompt_present = "<Audio" in prompt
            valid = actual and prompt_present
            if not valid:
                errors.append(f"REFERENCE_AUTHORITY_PARITY: Audio {ref.slot_index} mismatch")
            audio_bindings.append({
                "audio_slot": ref.slot_index,
                "speaker_key": ref.speaker_key,
                "path": expected,
                "api_present": actual,
                "valid": valid,
            })
    return {
        "schema_version": "r4t-f4-v1",
        "valid": not errors,
        "errors": list(dict.fromkeys(errors)),
        "picture_bindings": picture_bindings,
        "audio_bindings": audio_bindings,
    }
