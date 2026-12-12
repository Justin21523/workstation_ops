from decimal import Decimal
from shop.cart import Cart
from shop.discounts import percent_off
from shop.report import summary
def test_percent_off():
    assert percent_off(Decimal("200.00"), 25) == Decimal("150.00")
def test_accumulate_three_adds():
    c = Cart(); c.add("x", 1.10, 1); c.add("x", 1.10, 1); c.add("x", 1.10, 2)
    assert c.items["x"][1] == 4 and c.subtotal() == Decimal("4.40")
def test_tax_once_rounding():
    c = Cart(); c.add("a", 0.33, 1); c.add("b", 0.33, 1); c.add("c", 0.33, 1)
    assert c.total() == Decimal("1.04")      # 0.99 * 1.05 = 1.0395 -> 1.04 (per-line tax would give 1.02)
def test_discount_and_multi():
    c = Cart(); c.add("a", 19.99, 2); c.add("b", 5.00, 1); c.discount_pct = 15
    assert c.total() == Decimal("40.14")     # 44.98 -> 38.233 -> 38.23 ; *1.05 = 40.1415
def test_summary():
    c = Cart(); c.add("a", 5, 2); c.discount_pct = 0
    assert summary(c) == "items=2 subtotal=10.00 total=10.50"
