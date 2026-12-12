#!/usr/bin/env python3
"""make_demo.py PROJECT_DIR FIXTURE_DIR -- builds the P1-3 acceptance project (a tiny shop cart with two real problems) plus the two media
inputs a user would upload: a UI error screenshot and a ~15 s narrated screen recording (synthetic espeak-ng voice, 3 scenes)."""
import os, subprocess, sys, textwrap
from PIL import Image, ImageDraw, ImageFont
proj, fx = sys.argv[1], sys.argv[2]
os.makedirs(proj + "/shop", exist_ok=True); os.makedirs(proj + "/tests", exist_ok=True); os.makedirs(fx, exist_ok=True)
open(proj + "/shop/__init__.py", "w").write("")
open(proj + "/shop/cart.py", "w").write(textwrap.dedent('''\
    """Tiny cart helpers used by the checkout page."""


    def subtotal(items):
        """items: list of (unit_price, quantity)."""
        return round(sum(p * q for p, q in items), 2)


    def apply_discount(amount, percent):
        return amount * (1 - percent / 100.0)


    def cart_total(items, discount_percent=0):
        """Discounted subtotal (shipping not included)."""
        total = apply_discount(subtotal(items), discount_percent)
        if discount_percent:
            total = apply_discount(total, discount_percent)      # coupon handling
        return round(total, 2)
'''))
open(proj + "/tests/test_cart.py", "w").write(textwrap.dedent('''\
    from shop.cart import cart_total, subtotal

    ITEMS = [(19.99, 2), (19.99, 1)]          # subtotal 59.97


    def test_subtotal():
        assert subtotal(ITEMS) == 59.97


    def test_discount_applied_once():
        assert cart_total(ITEMS, 10) == 53.97


    def test_no_discount():
        assert cart_total(ITEMS) == 59.97
'''))
open(proj + "/tests/test_shipping.py", "w").write(textwrap.dedent('''\
    from shop.cart import checkout_total, shipping_fee

    ITEMS = [(19.99, 2), (19.99, 1)]


    def test_free_shipping_at_or_above_50_after_discount():
        assert shipping_fee(50.00) == 0.0
        assert checkout_total(ITEMS, 10) == 53.97          # 53.97 >= 50 -> free shipping


    def test_flat_fee_below_50():
        assert shipping_fee(49.99) == 5.99
        assert checkout_total([(10.0, 2)]) == 25.99        # 20.00 + 5.99
'''))
open(proj + "/README.md", "w").write("# cartdemo\n\nTiny cart helpers. Run tests: `python3 -m pytest -q`.\n")
F = [f for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",) if os.path.exists(f)][0]
M = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
f = lambda n, p=F: ImageFont.truetype(p, n)

def cart_ui(path, error=True):
    im = Image.new("RGB", (1280, 720), "#f3f4f6"); d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 1280, 64], fill="#1f3a5f"); d.text((28, 16), "ShopDemo  >  Checkout", font=f(28), fill="white")
    d.rectangle([60, 110, 820, 470], fill="white", outline="#cbd5e1", width=2)
    d.text((90, 130), "Your cart", font=f(26), fill="#111")
    for i, (n, q, p) in enumerate([("USB-C cable", 2, "39.98"), ("Phone stand", 1, "19.99")]):
        y = 190 + i * 60; d.text((90, y), f"{n}  x{q}", font=f(22), fill="#222"); d.text((680, y), p, font=f(22), fill="#222")
    d.line([90, 330, 790, 330], fill="#e5e7eb", width=2)
    d.text((90, 345), "Subtotal", font=f(22), fill="#222"); d.text((680, 345), "59.97", font=f(22), fill="#222")
    d.text((90, 385), "Coupon SAVE10 (10%)", font=f(22), fill="#222"); d.text((680, 385), "applied", font=f(22), fill="#222")
    d.text((90, 425), "Total", font=f(26), fill="#111"); d.text((660, 425), "48.58", font=f(26), fill="#b00020")
    if error:
        d.rectangle([60, 500, 1220, 640], fill="#fee2e2", outline="#dc2626", width=4)
        d.text((90, 518), "ERROR: Total does not match", font=f(34), fill="#b91c1c")
        d.text((90, 572), "Expected 53.97 but got 48.58  (discount applied twice)", font=f(26), fill="#7f1d1d")
    d.rectangle([880, 110, 1220, 300], fill="white", outline="#cbd5e1", width=2); d.text((905, 130), "Shipping", font=f(24), fill="#111")
    d.text((905, 180), "TODO: not implemented", font=f(20), fill="#6b7280")
    im.save(path)

def term(path):
    im = Image.new("RGB", (1280, 720), "#0d1117"); d = ImageDraw.Draw(im)
    lines = ["$ python3 -m pytest -q", "", "FAILED tests/test_cart.py::test_discount_applied_once", "  assert cart_total(ITEMS, 10) == 53.97", "  assert 48.58 == 53.97",
             "ERROR  tests/test_shipping.py - ImportError: cannot import name 'checkout_total'", "", "1 failed, 2 passed, 1 error"]
    for i, l in enumerate(lines): d.text((40, 60 + i * 44), l, font=f(30, M), fill="#f85149" if ("FAILED" in l or "ERROR" in l or "failed" in l) else "#c9d1d9")
    im.save(path)

def slide(path):
    im = Image.new("RGB", (1280, 720), "#10243d"); d = ImageDraw.Draw(im)
    d.text((70, 80), "Requirement: shipping", font=f(48), fill="white")
    for i, l in enumerate(["Free shipping when the discounted subtotal is", "at least 50.00.", "", "Otherwise a flat fee of 5.99.", "", "Add: shipping_fee(amount), checkout_total(items, discount)"]):
        d.text((70, 190 + i * 62), l, font=f(34), fill="#dbeafe")
    im.save(path)

cart_ui(fx + "/cart_error_screenshot.png"); cart_ui(fx + "/_s1.png"); term(fx + "/_s2.png"); slide(fx + "/_s3.png")
narr = ("On the checkout page the total is wrong. With coupon SAVE ten, the discount is applied twice, so the total is forty eight fifty eight instead of fifty three ninety seven. "
        "Please fix it. Also add shipping: free when the discounted subtotal is at least fifty dollars, otherwise five ninety nine.")
py = os.path.expanduser("~/miniconda3/envs/ai_env/bin/python")
subprocess.run([py, os.path.join(os.path.dirname(os.path.abspath(__file__)), "synth_espeak.py"), narr, fx + "/_narr.wav"], check=True, env={**os.environ, "ESPEAK_WPM": "175"})
dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", fx + "/_narr.wav"], capture_output=True, text=True).stdout)
t1, t2 = dur * 0.40, dur * 0.25; t3 = dur - t1 - t2 + 0.5
cmd = ["ffmpeg", "-y", "-v", "error"]
for i, t in enumerate((t1, t2, t3), 1): cmd += ["-loop", "1", "-t", f"{t:.2f}", "-i", f"{fx}/_s{i}.png"]
cmd += ["-i", fx + "/_narr.wav", "-filter_complex", "[0][1][2]concat=n=3:v=1:a=0,format=yuv420p,fps=10[v]", "-map", "[v]", "-map", "3:a", "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-shortest", fx + "/screen_recording_with_voice.mp4"]
subprocess.run(cmd, check=True)
for n in ("_s1.png", "_s2.png", "_s3.png", "_narr.wav"): os.remove(f"{fx}/{n}")
print("narration seconds %.1f" % dur)
