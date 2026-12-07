"""H3-3b lab: drives the formal H3 API only (setup + prepare). `api` is a TestClient (dry run) or httpx.Client."""
import json
import pathlib
import time
import uuid

W = pathlib.Path("/mnt/c/ai_projects/workstation_ops/h3_3b")
PROJECT = "06e7950c-0690-4853-9da3-74474b101ff0"
PICTURES = {"s1": "774a1e21-de96-4bbb-82d5-2a19f870223e", "s2": "03801912-b96b-4aee-90db-b726de350a34"}
ORIGINALS = {"s1": "e2a1fd8d-3870-48b8-9c25-5767413aa77e", "s2": "55e14816-3bb0-44e4-9a73-b53f3499bac0"}
FIX = json.load(open("/mnt/c/ai_projects/workstation_ops/h3_3a/compiler_v3/tests/fixtures_specs.json"))
BASE = next(c["spec"] for c in FIX if c["episode"] == 7 and c["spec"].get("dialogue_turns"))
HARBOR = {"location": "a small coastal harbor with stone walkways and distant water", "time_of_day": "",
          "lighting": "Soft golden evening light over a small harbor", "landmarks": "",
          "ambience": "Gentle harbor water laps against the stone quay. A light sea breeze rustles clothing and hair.",
          "source_note": "location: EP11 continuity; lighting: EP11 style; ambience: EP5-7 audio. Empty fields await Justin."}
CHARACTERS = {
    "s1": ("luca", "Luca", "a boy with curly dark-brown hair, large brown eyes and a pale blue plaid button-up shirt",
           "the boy with curly dark-brown hair in the pale blue plaid shirt"),
    "s2": ("alberto", "Alberto", "a boy with curly light-brown hair under a brown cap, green eyes, tanned skin and a yellow tank top",
           "the boy in the brown cap and yellow tank top"),
}


def check(response, label):
    if response.status_code >= 300:
        raise SystemExit(f"{label}: HTTP {response.status_code} {response.text[:1500]}")
    return response.json()


def dashed(value):
    return str(uuid.UUID(str(value)))


def setup_registry(api):
    api_ = "/api/v1"
    existing = check(api.get(f"{api_}/projects/{PROJECT}/prompt-registry"), "registry")
    if len(existing["characters"]) < 2:
        derived = {}
        for key, (cid, *_rest) in CHARACTERS.items():
            path = W / "derived_audio" / f"{cid}_short.wav"
            with path.open("rb") as stream:
                ref = check(api.post(f"{api_}/projects/{PROJECT}/references/upload",
                                     data={"key": f"{cid}_aud_short", "media_type": "AUDIO",
                                           "notes": "H3-3b derived short voice reference; original untouched"},
                                     files={"file": (path.name, stream, "audio/wav")}), "upload")
            check(api.post(f"{api_}/projects/{PROJECT}/references/{dashed(ref['id'])}/lock"), "lock")
            derived[key] = dashed(ref["id"])
        for key, (cid, name, appearance, marker) in CHARACTERS.items():
            check(api.put(f"{api_}/projects/{PROJECT}/prompt-registry/characters/{key}", json={
                "character_id": cid, "display_name": name, "possessive": "his", "appearance_text": appearance,
                "identity_marker": marker, "appearance_status": "draft", "picture_reference_id": PICTURES[key],
                "original_audio_reference_id": ORIGINALS[key], "derived_audio_reference_id": derived[key]}), "character")
    for scene_id, policy in (("harbor", "cast_only"), ("harbor_empty", "empty")):
        check(api.put(f"{api_}/projects/{PROJECT}/prompt-registry/scenes/{scene_id}",
                      json={**HARBOR, "people_policy": policy}), "scene")


def new_episode(api, title, scene_id="harbor", clips=1):
    key = lambda: uuid.uuid4().hex  # noqa: E731
    episode = check(api.post(f"/api/v1/studio/projects/{PROJECT}/episodes",
                             json={"title": title, "target_runtime_sec": 60}), "episode")
    eid = dashed(episode["id"])

    revision = [0]

    def post(path, body, label):
        for _ in range(2):
            r = api.post(path, json={**body, "expected_revision": revision[0], "idempotency_key": key()})
            if r.status_code == 409 and "found" in r.text:
                revision[0] = int(r.text.split("found ")[1].split('"')[0])
                continue
            out = check(r, label)
            revision[0] += 1
            return out
        raise SystemExit(f"{label}: revision conflict")

    act = post(f"/api/v1/story/episodes/{eid}/acts", {"title": "H3-3b act"}, "act")
    scene = post(f"/api/v1/story/acts/{act['acts'][-1]['id']}/scenes", {"title": "Harbor", "location": "harbor", "transition": {"execution_transition": "NEW_SCENE_REESTABLISH"}}, "scene")
    beat = post(f"/api/v1/story/scenes/{scene['acts'][-1]['scenes'][-1]['id']}/beats", {
        "title": "H3-3b beat", "objective": "H3-3b verification beat", "min_clip_budget": 1,
        "target_clip_budget": clips + 3, "max_clip_budget": clips + 12, "speech_requirement": "OPTIONAL"}, "beat")
    clip_ids = [dashed(check(api.post(f"/api/v1/planning/episodes/{eid}/clips",
                                      json={"beat_id": beat["acts"][-1]["scenes"][-1]["beats"][-1]["id"], "purpose": f"H3-3b clip {n}"}), "clip")["id"])
                for n in range(1, clips + 1)]
    return {"episode_id": eid, "clip_ids": clip_ids}


def switch(api, episode_id, compiler="v3", scene_id="harbor", numbering="speaking", reference_audio="derived"):
    return check(api.put(f"/api/v1/episodes/{episode_id}/prompt-compiler", json={
        "prompt_compiler": compiler, "default_scene_id": scene_id,
        "options": {"numbering": numbering, "reference_audio": reference_audio}}), "switch")


def spec(lines, *, shot_plan=None, blocking=True, delivery=None, **fields):
    s = json.loads(json.dumps(BASE))
    for name in ("speech_contract", "first_speaker", "last_speaker", "schema_version", "proposal_sha256",
                 "compiled_authority_hash", "compiler_version", "field_provenance", "scene_director_plan", "shot_intent"):
        s.pop(name, None)
    s["dialogue_turns"] = [{"order": i, "speaker_key": k, "text": t, "language": "English",
                            **({"delivery_intent": delivery} if delivery else {})} for i, (k, t) in enumerate(lines, 1)]
    s["camera"] = "Medium two-shot, camera holds steady on both characters"
    s["continuity"] = "Establishing two-shot, harbor setting."
    s["purpose"] = s["story_intent"] = "H3-3b verification of the harbor exchange"
    s["actions"] = "They stand side by side at the harbor rail."
    s["ending_state"] = "They remain at the harbor rail, mouths closed."
    if blocking:
        s["blocking"] = [{"speaker_key": "s1", "start": "left"}, {"speaker_key": "s2", "start": "right"}]
    if shot_plan:
        s["shot_plan"] = shot_plan
    planned = s["planned_ending_state"]
    planned["description"] = planned["camera_state"]["description"] = s["ending_state"]
    planned["story_state"] = {"purpose": s["purpose"], "expected_ending": s["ending_state"]}
    planned["continuity_notes"] = s["continuity"]
    if not lines:
        s["clip_mode"] = "ACTION"
    speakers = [k for k, _ in lines]
    planned["speaker_boundary"].update(first_speaker=speakers[0] if speakers else None,
                                       last_speaker=speakers[-1] if speakers else None)
    s.update(fields)
    return s


def prepare(api, clip_id, clip_spec, seed, label):
    return api.post("/api/v1/planning/prepare-candidate", json={
        "clip_id": clip_id, "spec": clip_spec, "seed": seed,
        "output_prefix": f"h3_studio/h3_3b/{label}", "latent_prefix": f"h3_studio/h3_3b/latents/{label}"})
