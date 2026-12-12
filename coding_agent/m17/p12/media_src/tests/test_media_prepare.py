import json, os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["MEDIA_LLM_MODELS"] = "http://127.0.0.1:1/none"       # engine unreachable -> vision False -> OCR path is exercised
import media_prepare as MP


def ff(*a):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *a], check=True)


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_outside_project_refused(self):
        other = tempfile.mkdtemp(); p = os.path.join(other, "a.png"); ff("-f", "lavfi", "-i", "color=c=red:s=64x64", "-frames:v", "1", p)
        with self.assertRaises(MP.MediaError): MP.prepare(p, self.d)
        link = os.path.join(self.d, "link.png"); os.symlink(p, link)          # symlink escape
        with self.assertRaises(MP.MediaError): MP.prepare(link, self.d)

    def test_unsupported_and_missing(self):
        open(os.path.join(self.d, "x.exe"), "w").write("x")
        with self.assertRaises(MP.MediaError): MP.prepare("x.exe", self.d)
        with self.assertRaises(MP.MediaError): MP.prepare("nope.png", self.d)

    def test_image_thumbnail_cap_and_gitignore(self):
        ff("-f", "lavfi", "-i", "color=c=blue:s=3000x2000", "-frames:v", "1", os.path.join(self.d, "big.png"))
        m = MP.prepare("big.png", self.d)
        out = [o for o in m["outputs"] if o["type"] == "image"][0]["path"]
        info = MP.probe(out); st = info["streams"][0]
        self.assertEqual(max(st["width"], st["height"]), MP.MAX_THUMB)
        self.assertEqual(open(os.path.join(self.d, ".media", ".gitignore")).read(), "*\n")
        self.assertTrue(m["outputs"][-1]["type"] == "ocr_text")               # no vision -> OCR

    def test_video_frames_capped_at_12_and_cache(self):
        # 40 hard cuts -> far more than 12 scene changes
        v = os.path.join(self.d, "cuts.mp4")
        ff("-f", "lavfi", "-i", "testsrc2=s=320x240:r=10:d=20", "-vf", "hue=h=t*2000:s=3", "-pix_fmt", "yuv420p", v)
        m = MP.prepare("cuts.mp4", self.d, max_frames=12)
        fr = [o for o in m["outputs"] if o["type"] == "keyframe"]
        self.assertLessEqual(len(fr), 12); self.assertGreaterEqual(len(fr), 3)
        self.assertEqual(m["video"]["has_audio"], False); self.assertIn("no audio track", m["notes"])
        m2 = MP.prepare("cuts.mp4", self.d, max_frames=12); self.assertTrue(m2.get("cached"))
        m3 = MP.prepare("cuts.mp4", self.d, max_frames=5); self.assertFalse(m3.get("cached")); self.assertLessEqual(len([o for o in m3["outputs"] if o["type"] == "keyframe"]), 5)

    def test_static_video_gets_uniform_frames(self):
        v = os.path.join(self.d, "still.mp4"); ff("-f", "lavfi", "-i", "color=c=gray:s=320x240:r=10:d=10", "-pix_fmt", "yuv420p", v)
        m = MP.prepare("still.mp4", self.d)
        self.assertGreaterEqual(len([o for o in m["outputs"] if o["type"] == "keyframe"]), 2); self.assertIn("uniform", m["video"]["frame_selection"])

    def test_pdf_page_images_capped_at_10(self):
        from PIL import Image
        ims = [Image.new("RGB", (400, 300), (i * 20, 100, 100)) for i in range(12)]
        ims[0].save(os.path.join(self.d, "s.pdf"), save_all=True, append_images=ims[1:])
        m = MP.prepare("s.pdf", self.d)
        self.assertEqual(m["pdf"]["pages"], 12); self.assertEqual(len([o for o in m["outputs"] if o["type"] == "page_image"]), 10); self.assertEqual(len(m["pages"]), 12)


if __name__ == "__main__": unittest.main()
