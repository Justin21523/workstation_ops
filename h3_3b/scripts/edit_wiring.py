import pathlib
R = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b/overlay/src/h3_studio")


def sub(path, old, new, count=1):
    p = R / path
    s = p.read_text()
    assert s.count(old) == count, (path, old[:70], s.count(old))
    p.write_text(s.replace(old, new))


# apply.py: stamp the revision used
sub("planning/h3_prompt_v3/apply.py",
    '''    return apply_v31(session, request, overrides=dict(revision.overrides_json or {}) if revision else None,
                     scene_override=revision.scene_id if revision else None)
''',
    '''    return apply_revision(session, request, revision) if revision else apply_v31(session, request)


def apply_revision(session: Session, request: Any, revision: ClipPromptRevision) -> Any:
    applied = apply_v31(session, request, overrides=dict(revision.overrides_json or {}), scene_override=revision.scene_id)
    quality = dict(applied.quality_gate_json)
    quality["v31_revision"] = {"id": str(revision.id), "revision": revision.revision}
    return replace(applied, quality_gate_json=quality)
''')

# injector request field
sub("workflows/injector.py", "    scene_transition_mode: SceneTransitionMode | None = None\n\n    @model_validator",
    "    scene_transition_mode: SceneTransitionMode | None = None\n    clip_frames: int | None = Field(default=None, ge=5)\n\n    @model_validator")

# candidate_generation: actual length drives injection, geometry and budgets
cg = "production/candidate_generation.py"
sub(cg, "    workflow = injector.build(\n        WorkflowInjectionRequest(\n",
    '    v31 = request.quality_gate_json.get("v31") or None\n    workflow = injector.build(\n        WorkflowInjectionRequest(\n            clip_frames=int(v31["frames"]) if v31 else None,\n')
sub(cg, '        runtime_geometry = {"status": "UNRESOLVED"}\n\n    dialogue_timing_budget',
    '''        runtime_geometry = {"status": "UNRESOLVED"}
    if v31 and runtime_geometry.get("output_frames"):
        # r5-v3.1 Clips have their own length: every budget below uses the injected frames, not the template's.
        fps = float(runtime_geometry["fps"])
        frames = int(v31["frames"])
        new_frames = frames - int(runtime_geometry.get("video_context_frames") or 0)
        runtime_geometry.update(requested_duration_sec=frames / fps, output_frames=frames,
                                effective_new_duration_sec=new_frames / fps)

    dialogue_timing_budget''')
sub(cg, "            timing = build_dialogue_timing_budget(\n                executable_spec, effective_new_footage_sec=float(effective_duration)\n            )\n",
    '''            timing = build_dialogue_timing_budget(
                executable_spec, effective_new_footage_sec=float(effective_duration)
            )
            if v31 and timing.status == "BLOCK":
                # the r5-v3.1 compiler owns this budget (it already sized the Clip from the words or asked for a split)
                timing = timing.model_copy(update={"status": "WARN", "split_required": False})
''')

# contract
c = "production/contract.py"
sub(c, '    bindings = clip_spec.get("bindings") or []\n    present_subjects',
    '    bindings = clip_spec.get("bindings") or []\n    if (quality.get("v31") or {}).get("empty_scene"):\n        bindings = []  # an empty scene connects no character references\n    present_subjects')
sub(c, '        if recompile_prompt_profile == _H3_TIMELINE_FIRST_HYBRID_REF2VA_V3:\n            checks.append(\n                _check(\n                    "H3_PROMPT_SEMANTIC_COVERAGE",',
    '''        if recompile_prompt_profile == _H3_PROMPT_V31:
            checks.extend(_evaluate_v31(clip_spec=clip_spec, quality=quality, prompt_hash=prompt_hash,
                                        runtime_workflow=runtime_workflow))
        elif recompile_prompt_profile == _H3_TIMELINE_FIRST_HYBRID_REF2VA_V3:
            checks.append(
                _check(
                    "H3_PROMPT_SEMANTIC_COVERAGE",''')
s = (R / c).read_text()
start = s.index("        # T2-H0A (2026-09-09): the audit used to trust a PERSISTED")
t = s.index("        try:\n            from h3_studio.planning.h3_execution_prompt import project_h3_execution_prompt\n", start)
end_marker = "\n    output_ok"
assert "    if strict_evidence:\n" in s
# guard the legacy recompile block so it only runs for pre-v3.1 profiles
lines = s[t:].split("\n")
block, rest = [], []
for i, line in enumerate(lines):
    if i and line.strip() and not line.startswith("        "):
        rest = lines[i:]
        break
    block.append(line)
body = "\n".join(("    " + l) if l.strip() else l for l in block).rstrip() + "\n\n"
s = s[:t] + '        if str(quality.get("prompt_profile") or "") != _H3_PROMPT_V31:  # r5-v3.1 was recompiled above\n' + body + "\n".join(rest)
s = s.replace("def _evaluate_v3_prompt_contract_audit(", '''_H3_PROMPT_V31 = "r5-v3.1"


def _evaluate_v31(
    *, clip_spec: Mapping[str, Any], quality: Mapping[str, Any], prompt_hash: str, runtime_workflow: Mapping[str, Any]
) -> list[ContractCheck]:
    """Version-aware SHADOW check: recompile r5-v3.1 from the server-frozen inputs and the current ClipSpec."""
    from h3_studio.planning.h3_prompt_v3.apply import recompile_sha

    try:
        server_sha, violations, compiled = recompile_sha(dict(clip_spec), dict(quality))
    except Exception as exc:  # fail closed
        reason = f"H3_PROMPT_CONTRACT_AUDIT_FAILED: SHADOW_ORIGIN (r5-v3.1 recompile failed: {exc})"
        return [_check("H3_PROMPT_CONTRACT_AUDIT", "BLOCK", reason, {"produced_via_real_compiler": False})]
    effective = str(runtime_workflow.get("comfyui_effective_prompt_sha256") or "")
    parity = server_sha == prompt_hash and effective in ("", prompt_hash)
    evidence = {"produced_via_real_compiler": True, "compiler_profile": _H3_PROMPT_V31,
                "server_recompiled_prompt_sha256": server_sha, "candidate_prompt_sha256": prompt_hash,
                "frames": compiled["frames"]}
    violations = violations + (["SPLIT_REQUIRED"] if compiled["split_required"] else [])
    return [
        _check("H3_PROMPT_SEMANTIC_COVERAGE", "BLOCK" if violations else "PASS",
               "H3_PROMPT_SEMANTIC_COVERAGE_FAILED" if violations else "r5-v3.1 ClipSpec authority and structure verified.",
               {"violations": violations, "prompt_profile": _H3_PROMPT_V31}),
        _check("H3_PROMPT_CONTRACT_AUDIT", "PASS" if parity else "BLOCK",
               "r5-v3.1 server recompile matches the submitted prompt." if parity
               else "H3_PROMPT_CONTRACT_AUDIT_FAILED: SHADOW_ORIGIN (server-recompiled prompt does not match)",
               evidence),
    ]


def _evaluate_v3_prompt_contract_audit(''', 1)
(R / c).write_text(s)

# retry
r = "production/candidate_retry.py"
sub(r, "        quality_gate_json=quality_gate_json_from_parent(parent),\n        scene_transition_mode=scene_transition_mode,\n    )\n\n    try:\n        prepared = prepare_candidate_generation(\n",
    '''        quality_gate_json=quality_gate_json_from_parent(parent),
        scene_transition_mode=scene_transition_mode,
    )

    # A recompiled prompt revision (r5-v3.1) replaces the parent's frozen prompt for later rerolls.
    from h3_studio.planning.h3_prompt_v3.apply import apply_revision, needs_rebase, stage

    revision = needs_rebase(session, parent)
    if revision is not None:
        try:
            generation_request = stage(session, apply_revision(session, generation_request, revision))
        except ValueError as exc:
            raise CandidateRerollError(str(exc)) from exc

    try:
        prepared = prepare_candidate_generation(
''')
sub(r, '    if not references:\n        raise CandidateRerollError("parent candidate has no reusable references")',
    '    if not references and not ((parent.qc_review_json or {}).get("v31") or {}).get("empty_scene"):\n        raise CandidateRerollError("parent candidate has no reusable references")')

# call sites
p = "api/routes/planning.py"
sub(p, "                try:\n                    staged = stage_reference_injections(\n                        session,\n                        generation_request.references,\n",
    '''                try:
                    generation_request = maybe_apply_v31(session, generation_request)
                except V31Error as exc:
                    raise PreparationStageError(
                        PreparationStage.H3_PROMPT_COMPILE, exc.code, str(exc), exc, retryable=False
                    ) from exc

                try:
                    staged = stage_reference_injections(
                        session,
                        generation_request.references,
''')
sub(p, "            try:\n                staged = stage_reference_injections(\n                    session,\n                    generation_request.references,\n",
    '''            generation_request = maybe_apply_v31(session, generation_request)
            try:
                staged = stage_reference_injections(
                    session,
                    generation_request.references,
''')
sub(p, "                executable_spec = compile_llm_proposal(\n                    llm_proposal, story_packet, authority_bindings=payload.spec.bindings,\n                )\n",
    '''                executable_spec = compile_llm_proposal(
                    llm_proposal, story_packet, authority_bindings=payload.spec.bindings,
                )
                v31_fields = {k: getattr(payload.spec, k) for k in ("scene_id", "blocking", "shot_plan") if getattr(payload.spec, k)}
                if v31_fields:
                    executable_spec = executable_spec.model_copy(update=v31_fields)
''')
sub(p, "    except (SpeakerBindingError, WorkflowSelectionError) as exc:\n        raise HTTPException(\n            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,\n            detail=str(exc),\n        ) from exc\n    except ClipQualityGateError",
    '''    except (SpeakerBindingError, WorkflowSelectionError, V31Error) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except ClipQualityGateError''')
sub(p, "from h3_studio.planning.candidate_adapter import build_candidate_generation_request\n",
    "from h3_studio.planning.candidate_adapter import build_candidate_generation_request\n"
    "from h3_studio.planning.h3_prompt_v3.apply import maybe_apply_v31\n"
    "from h3_studio.planning.h3_prompt_v3.compiler import V31Error\n")
for path, anchor in (("api/routes/overrides.py", "            prepared = prepare_candidate_generation(\n"),
                     ("api/routes/review_actions.py", "            from h3_studio.production.candidate_generation import prepare_candidate_generation\n")):
    if path.endswith("overrides.py"):
        sub(path, "                    },\n                )\n            prepared = prepare_candidate_generation(\n",
            "                    },\n                )\n                generation = maybe_apply_v31(session, generation)\n            prepared = prepare_candidate_generation(\n")
    else:
        sub(path, anchor, "            generation_request = maybe_apply_v31(session, generation_request)\n" + anchor)
    sub(path, "from h3_studio.planning.candidate_adapter import build_candidate_generation_request\n",
        "from h3_studio.planning.candidate_adapter import build_candidate_generation_request\n"
        "from h3_studio.planning.h3_prompt_v3.apply import maybe_apply_v31\n")
print("wiring ok")
