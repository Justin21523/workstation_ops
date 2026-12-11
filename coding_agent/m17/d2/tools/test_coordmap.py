import math, random, unittest, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coordmap import *

class T(unittest.TestCase):
    def test_roundtrip_all_scales(self):
        r = random.Random(1)
        for sc in (1.0, 1.25, 1.5, 1.7, 2.0, 2.5):
            lw, lh = round(3840 / sc), round(2160 / sc)
            for (iw, ih) in ((lw, lh), (3840, 2160), (1000, 563), (777, 333)):
                sp = Space(0, 0, lw, lh, iw, ih)
                for _ in range(500):
                    px, py = r.uniform(0, iw - 1), r.uniform(0, ih - 1)
                    lx, ly = image_to_logical(px, py, sp); bx, by = logical_to_image(lx, ly, sp)
                    self.assertAlmostEqual(px, bx, 6); self.assertAlmostEqual(py, by, 6)

    def test_identity_when_image_is_logical(self):
        sp = Space(0, 0, 2259, 1271, 2259, 1271)
        self.assertEqual(image_to_logical(100, 200, sp), (100, 200))

    def test_physical_image_maps_back_within_half_logical_px(self):
        sp = Space(0, 0, 2259, 1271, 3840, 2160)          # physical-size image of the 1.7x desktop
        for lx, ly in ((0, 0), (1129, 635), (2258, 1270), (17.3, 99.9)):
            px, py = logical_to_image(lx, ly, sp)
            bx, by = image_to_logical(round(px), round(py), sp)
            self.assertLessEqual(abs(bx - lx), 0.5 / 1.7 + 1e-9); self.assertLessEqual(abs(by - ly), 0.5 / 1.7 + 1e-9)

    def test_region_origin_and_multimonitor(self):
        sp = Space(100, 50, 800, 400, 400, 200)
        self.assertEqual(image_to_logical(0, 0, sp), (100, 50)); self.assertEqual(image_to_logical(400, 200, sp), (900, 450))
        outs = [Output("A", 0, 0, 2259, 1271, 1.7), Output("B", 2259, 0, 1920, 1080, 1.0)]
        o, px, py = logical_to_physical(2259 + 10, 20, outs); self.assertEqual((o.name, px, py), ("B", 10.0, 20.0))
        o, px, py = logical_to_physical(100, 100, outs); self.assertEqual((o.name, round(px, 6), round(py, 6)), ("A", 170.0, 170.0))
        self.assertEqual(physical_to_logical(outs[0], 170, 170), (100.0, 100.0))
        with self.assertRaises(ValueError): logical_to_physical(-5, 0, outs)

    def test_int_click_rounding(self):
        self.assertEqual(to_int_click(100.5, 7.5), (100, 7)); self.assertEqual(to_int_click(100.51, 7.49), (101, 7)); self.assertEqual(to_int_click(-0.5, 0), (-1, 0))

    def test_parse(self):
        t = "Coordinate space: logical; origin (100, 50); size 800x400; backend screenshot2; image 400x200 downscaled: pixel ..."
        self.assertEqual(parse_space_line(t, 400, 200), Space(100, 50, 800, 400, 400, 200)); self.assertIsNone(parse_space_line("nothing", 1, 1))

if __name__ == "__main__": unittest.main()
