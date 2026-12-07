p = "/mnt/c/ai_projects/workstation_ops/h3_3b4/overlay/src/h3_studio/api/routes/planning.py"
s = open(p).read()


def sub(old, new, after=None):
    global s
    start = s.index(after) if after else 0
    head, tail = s[:start], s[start:]
    assert old in tail, old[:60]
    if not after:
        assert tail.count(old) == 1, (old[:60], tail.count(old))
    s = head + tail.replace(old, new, 1)


MANUAL = "segment_role, segment_context = join_plan(session, segment)"
sub("                    dialogue_arc_plan=payload.dialogue_arc_plan,\n                    packet=story_packet,\n",
    "                    dialogue_arc_plan=payload.dialogue_arc_plan,\n                    packet=story_packet,\n"
    "                    **({\"scene_transition_mode\": transition_mode} if segment_role == \"START\" else {}),\n", after=MANUAL)
# planner route: a stored START segment must select and pass the START mode as well
sub('''                        if joined_role == "SPEAKER_FIX":
                            selection''', '''                        if joined_role == "START":
                            selection = resolve_candidate_workflow(
                                episode.project, episode, clip_index=clip.clip_index, profiles=profiles, session=session,
                                scene_transition_mode=SceneTransitionMode.NEW_SCENE_REESTABLISH)
                            profile = selection.profile
                        if joined_role == "SPEAKER_FIX":
                            selection''')
sub("scene_transition_mode=planned.story_packet.scene_transition_authority,\n                        )",
    "scene_transition_mode=(SceneTransitionMode.NEW_SCENE_REESTABLISH if joined_role == \"START\"\n"
    "                                                   else planned.story_packet.scene_transition_authority),\n                        )")
open(p, "w").write(s)
