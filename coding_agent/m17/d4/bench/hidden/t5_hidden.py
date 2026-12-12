from decimal import Decimal
import billing
def test_new_grace():
    assert billing.calc_late_fee(5, 100) == Decimal("0.00")
    assert billing.calc_late_fee(6, 100) == Decimal("1.50")
def test_cap():
    assert billing.calc_late_fee(100, 200) == Decimal("50.00")     # capped at 25 % of balance
    assert billing.calc_late_fee(20, 100) == Decimal("22.50")
def test_zero_balance():
    assert billing.calc_late_fee(30, 0) == Decimal("0.00")
