"""Unit tests over every real ClipSpec (read-only export). Run: python3 -m unittest compiler_v3.tests.test_compiler"""
import copy
import json
import os
import re
import unittest

from compiler_v3 import compile_clip, legal_frames
from compiler_v3.roster import LUCA_ALBERTO as ROSTER

CLIPS = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures_specs.json")))
BANNED = ["Dramatic objective", "Director guidance", "Shot purpose", "scene continuity mode", "Execution timeline",
          "canonical", "Preserve the authorized", "Additional authored continuity", "authorized", "Continued physical lead-in"]
SECTIONS = ["subject_definitions:", "summary:", "retention_analysis:", "detailed_description:", "overall_soundscape:", "non_diegetic_music:"]


def build(clip):
    return compile_clip(clip["spec"], ROSTER, clip["mode"], clip["planned_frames"])


def name(clip):
    return f"EP{clip['episode']} {clip['episode_title'][:20]} c{clip['clip_index']}"


class AllRealClips(unittest.TestCase):
    def test_count(self):
        self.assertEqual(len(CLIPS), 32)

    def test_sections_in_order(self):
        for clip in CLIPS:
            p = build(clip)["prompt"]
            positions = [p.index("\n" + s) if i else p.index(s) for i, s in enumerate(SECTIONS)]
            self.assertEqual(positions, sorted(positions), name(clip))

    def test_no_planning_prose_time_windows_or_negation(self):
        for clip in CLIPS:
            p = build(clip)["prompt"]
            outside = re.sub(r"<d>.*?</d>", "", p)
            for word in BANNED:
                self.assertNotIn(word.lower(), outside.lower(), name(clip))
            for field in ("purpose", "story_intent"):
                if len(clip["spec"].get(field) or "") > 20:
                    self.assertNotIn(clip["spec"][field], p, name(clip))
            self.assertIsNone(re.search(r"\[\d+(\.\d+)?s\s*-|\d+\.\d+s-\d", p), name(clip))
            self.assertIsNone(re.search(r"\b(no|not|never|without|avoid|don't|nothing)\b", outside.replace("N/A", ""), re.I),
                              (name(clip), outside))

    def test_dialogue_verbatim_ordered_and_closed(self):
        for clip in CLIPS:
            turns = sorted(clip["spec"].get("dialogue_turns") or [], key=lambda t: t["order"])
            p = build(clip)["prompt"]
            spoken = re.findall(r"<d>\[\w+\] (.*?)</d>", p)
            self.assertEqual(len(spoken), len(turns), name(clip))
            for text, turn in zip(spoken, turns):
                self.assertTrue(text in (turn["text"].strip(), turn["text"].strip() + "."), (name(clip), text))
            for after in p.split("</d>")[1:]:
                self.assertRegex(after, r"^ <Subject \d> closes his lips", name(clip))

    def test_speaker_audio_reference_binding(self):
        index = {c.key: k for k, c in enumerate(ROSTER, 1)}
        for clip in CLIPS:
            out = build(clip)
            p = out["prompt"]
            turns = sorted(clip["spec"].get("dialogue_turns") or [], key=lambda t: t["order"])
            for turn, before in zip(turns, p.split("<d>")):
                k = index[turn["speaker_key"]]
                self.assertRegex(before[-260:], rf"<Subject {k}> \(S{k}\)[^<]*(<Subject \d>[^<]*)?<Audio {k}>", name(clip))
                self.assertIn(f"<Audio {k}> is the voice-timbre reference for <Subject {k}> (S{k}).", p, name(clip))
                self.assertEqual(out["ref_audios"][k - 1], turn["speaker_key"], name(clip))
            for k in range(1, len(out["ref_audios"]) + 1):
                self.assertRegex(p, rf"<Audio {k}>: reference - ", name(clip))
            self.assertNotRegex(p, r"fully_copy|partially_copy", name(clip))
            self.assertEqual(bool(turns), "<Audio" in p, name(clip))
            self.assertEqual("audio reference]" in p, bool(turns), name(clip))
            for j in range(1, len(out["ref_images"]) + 1):
                self.assertIn(f"<Picture {j}>", p, name(clip))
            self.assertNotRegex(p, r"(?m)^<Picture \d>", name(clip))

    def test_named_location_survives(self):
        for clip in CLIPS:
            if re.search(r"harbor setting", clip["spec"].get("continuity") or ""):
                self.assertIn("The setting is a harbor.", build(clip)["prompt"], name(clip))

    def test_frames_legal(self):
        for clip in CLIPS:
            out = build(clip)
            self.assertEqual((out["frames"] - 5) % 17, 0, name(clip))
            if clip["spec"].get("dialogue_turns"):
                self.assertTrue(73 <= out["frames"] <= 141, name(clip))
            else:
                self.assertEqual(out["frames"], clip["planned_frames"], name(clip))


class Rules(unittest.TestCase):
    def dialogue_clip(self):
        return copy.deepcopy(next(c for c in CLIPS if c["spec"].get("dialogue_turns") and c["mode"] == "START"))

    def test_legal_frames(self):
        self.assertEqual([legal_frames(x) for x in (1, 61, 73, 74, 124, 125, 141)], [5, 73, 73, 90, 124, 141, 141])

    def test_continue_adds_context_and_long_line_splits(self):
        clip = self.dialogue_clip()
        start = compile_clip(clip["spec"], ROSTER, "START")
        cont = compile_clip(clip["spec"], ROSTER, "CONTINUE")
        self.assertGreaterEqual(cont["output_frames"] / 24, cont["content_seconds"])
        self.assertGreaterEqual(start["output_frames"] / 24, start["content_seconds"])
        clip["spec"]["dialogue_turns"][0]["text"] = "word " * 30
        self.assertTrue(compile_clip(clip["spec"], ROSTER, "START")["split_required"])

    def test_numbering_follows_roster_not_speaking_order(self):
        clip = self.dialogue_clip()
        clip["spec"]["dialogue_turns"] = [{"order": 1, "speaker_key": "s2", "text": "Really?"}, {"order": 2, "speaker_key": "s1", "text": "Yeah."}]
        clip["spec"]["present_subject_keys"] = ["s1", "s2"]
        out = compile_clip(clip["spec"], ROSTER)
        self.assertEqual(out["ref_audios"], ["s1", "s2"])
        self.assertLess(out["prompt"].index("(S2)", out["prompt"].index("[Shot 1]")), out["prompt"].index("(S1)", out["prompt"].index("[Shot 1]")))

    def test_pure(self):
        clip = self.dialogue_clip()
        before = copy.deepcopy(clip["spec"])
        self.assertEqual(compile_clip(clip["spec"], ROSTER), compile_clip(clip["spec"], ROSTER))
        self.assertEqual(clip["spec"], before)


if __name__ == "__main__":
    unittest.main()
