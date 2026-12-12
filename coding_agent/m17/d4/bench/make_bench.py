#!/usr/bin/env python3
"""M17 D4: generate the 6 bench repos under /mnt/c/ai_projects/m17_bench/<task>/ (git repos, one initial commit) and the hidden grader tests.
usage: make_bench.py [--force]"""
import os, shutil, subprocess, sys, textwrap
ROOT = "/mnt/c/ai_projects/m17_bench"; HERE = os.path.dirname(os.path.abspath(__file__))
def w(path, txt):
    os.makedirs(os.path.dirname(path), exist_ok=True); open(path, "w").write(textwrap.dedent(txt).lstrip("\n"))
def git(d, *a): subprocess.run(["git", "-C", d, *a], check=True, capture_output=True, env=dict(os.environ, GIT_AUTHOR_NAME="bench", GIT_AUTHOR_EMAIL="b@x", GIT_COMMITTER_NAME="bench", GIT_COMMITTER_EMAIL="b@x"))
def init(d, msg="initial"):
    git(d, "init", "-q", "-b", "main"); git(d, "add", "-A"); git(d, "commit", "-q", "-m", msg)

# ---------- t1: multi-file bug fix ----------
def t1():
    d = f"{ROOT}/t1_multifile_bug"
    w(f"{d}/shop/__init__.py", "")
    w(f"{d}/shop/pricing.py", '''
        from decimal import Decimal, ROUND_HALF_UP
        TAX_RATE = Decimal("0.05")
        def money(x):
            return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        def line_total(price, qty):
            return money(Decimal(str(price)) * qty)
        def with_tax(amount):
            return money(Decimal(amount) * (1 + TAX_RATE))
        ''')
    w(f"{d}/shop/discounts.py", '''
        from decimal import Decimal
        from .pricing import money
        def percent_off(amount, pct):
            """Return amount reduced by pct percent (pct=10 means 10 % off)."""
            return money(Decimal(amount) * (1 - Decimal(pct) / 10))
        ''')
    w(f"{d}/shop/cart.py", '''
        from decimal import Decimal
        from .pricing import line_total, with_tax, money
        from .discounts import percent_off
        class Cart:
            """Totals: sum of line totals -> discount -> tax applied ONCE on the discounted subtotal."""
            def __init__(self):
                self.items = {}   # sku -> [price, qty]
                self.discount_pct = 0
            def add(self, sku, price, qty=1):
                self.items[sku] = [price, qty]
            def subtotal(self):
                return money(sum((line_total(p, q) for p, q in self.items.values()), Decimal("0")))
            def total(self):
                t = sum((with_tax(line_total(p, q)) for p, q in self.items.values()), Decimal("0"))
                if self.discount_pct:
                    t = percent_off(t, self.discount_pct)
                return money(t)
        ''')
    w(f"{d}/shop/report.py", '''
        from .cart import Cart
        def summary(cart: Cart):
            return f"items={sum(q for _, q in cart.items.values())} subtotal={cart.subtotal()} total={cart.total()}"
        ''')
    w(f"{d}/tests/test_cart.py", '''
        from decimal import Decimal
        from shop.cart import Cart
        def test_add_same_sku_accumulates():
            c = Cart(); c.add("a", 2.50, 2); c.add("a", 2.50, 3)
            assert c.items["a"][1] == 5
        def test_discount_then_tax():
            c = Cart(); c.add("a", 10.00, 3); c.discount_pct = 10
            assert c.total() == Decimal("28.35")   # 30.00 -> 27.00 -> *1.05
        def test_no_discount_total():
            c = Cart(); c.add("a", 0.99, 3)
            assert c.total() == Decimal("3.12")
        ''')
    init(d)
    w(f"{HERE}/hidden/t1_hidden.py", '''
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
        ''')

# ---------- t2: new feature + tests ----------
def t2():
    d = f"{ROOT}/t2_feature_tests"
    w(f"{d}/textkit/__init__.py", "from .wrap import wrap_lines\n")
    w(f"{d}/textkit/wrap.py", '''
        def wrap_lines(text, width):
            """Greedy word wrap; returns a list of lines."""
            lines, cur = [], ""
            for word in text.split():
                if not cur: cur = word
                elif len(cur) + 1 + len(word) <= width: cur += " " + word
                else: lines.append(cur); cur = word
            if cur: lines.append(cur)
            return lines
        ''')
    w(f"{d}/tests/test_wrap.py", '''
        from textkit import wrap_lines
        def test_wrap():
            assert wrap_lines("aa bb cc", 5) == ["aa bb", "cc"]
        ''')
    init(d)
    w(f"{HERE}/hidden/t2_hidden.py", '''
        from textkit import truncate_words
        def test_basic():
            assert truncate_words("one two three four", 2) == "one two…"
        def test_no_truncation_needed():
            assert truncate_words("one two", 5) == "one two"
        def test_whitespace_normalised():
            assert truncate_words("  one   two\\tthree\\nfour ", 3) == "one two three…"
        def test_zero_words():
            assert truncate_words("one two", 0) == "…"
        def test_custom_suffix():
            assert truncate_words("a b c", 1, suffix="...") == "a..."
        def test_empty():
            assert truncate_words("", 3) == ""
        ''')

# ---------- t3: behaviour-preserving refactor ----------
def t3():
    d = f"{ROOT}/t3_refactor"
    block = '''
        def {name}(items):
            headers = {headers}
            rows = [[{cells}] for it in items]
            widths = [len(h) for h in headers]
            for r in rows:
                for i, c in enumerate(r):
                    if len(c) > widths[i]:
                        widths[i] = len(c)
            out = []
            line = "| " + " | ".join(h.ljust(widths[i]) for i, h in enumerate(headers)) + " |"
            out.append(line)
            out.append("|-" + "-|-".join("-" * widths[i] for i in range(len(headers))) + "-|")
            for r in rows:
                out.append("| " + " | ".join(c.ljust(widths[i]) for i, c in enumerate(r)) + " |")
            return "\\n".join(out)
        '''
    src = ""
    for name, headers, cells in [("format_users", '["id", "name", "email"]', 'str(it["id"]), it["name"], it["email"]'),
                                 ("format_orders", '["order", "user", "total"]', 'str(it["order"]), it["user"], "%.2f" % it["total"]'),
                                 ("format_invoices", '["invoice", "due", "paid"]', 'str(it["invoice"]), it["due"], "yes" if it["paid"] else "no"')]:
        src += textwrap.dedent(block).format(name=name, headers=headers, cells=cells) + "\n\n"
    w(f"{d}/reports/__init__.py", "")
    open(f"{d}/reports/tables.py", "w").write(src.rstrip() + "\n")
    U = [{"id": 1, "name": "Ann", "email": "ann@example.com"}, {"id": 22, "name": "Bartholomew", "email": "b@x.io"}]
    O = [{"order": 7, "user": "Ann", "total": 12.5}, {"order": 1001, "user": "Bo", "total": 3.14159}]
    I = [{"invoice": 5, "due": "2026-01-01", "paid": True}, {"invoice": 6, "due": "2026-02-15", "paid": False}]
    sys.path.insert(0, d); import importlib; m = importlib.import_module("reports.tables"); sys.path.pop(0)
    g = {"users": m.format_users(U), "orders": m.format_orders(O), "invoices": m.format_invoices(I)}
    w(f"{d}/tests/test_tables.py", f'''
        from reports.tables import format_users, format_orders, format_invoices
        U = {U!r}
        O = {O!r}
        I = {I!r}
        def test_users(): assert format_users(U) == {g["users"]!r}
        def test_orders(): assert format_orders(O) == {g["orders"]!r}
        def test_invoices(): assert format_invoices(I) == {g["invoices"]!r}
        ''')
    init(d); shutil.rmtree(f"{d}/reports/__pycache__", ignore_errors=True)
    w(f"{HERE}/hidden/t3_hidden.py", f'''
        from reports.tables import format_users, format_orders, format_invoices
        def test_empty_lists():
            assert format_users([]) == "| id | name | email |\\n|----|------|-------|"
        def test_wide_cell():
            out = format_orders([{{"order": 1, "user": "x" * 12, "total": 1}}])
            assert out.splitlines()[2] == "| 1     | xxxxxxxxxxxx | 1.00  |"
        def test_invoice_flags():
            out = format_invoices([{{"invoice": 1, "due": "d", "paid": False}}])
            assert out.splitlines()[2].endswith("| no   |")
        ''')

# ---------- t4: MCP required ----------
def t4():
    d = f"{ROOT}/t4_mcp_lookup"
    w(f"{d}/README.md", "# lookup task\nWrite the answer into answer.txt (see the task text).\n")
    w(f"{d}/tests/test_placeholder.py", "def test_ok():\n    assert True\n")
    init(d)
    w(f"{HERE}/hidden/t4_hidden.py", '''
        import os
        def test_answer():
            p = os.path.join(os.getcwd(), "answer.txt")
            assert os.path.exists(p)
            assert open(p).read().strip().lower().replace("`", "") == "46d97f1"
        ''')

# ---------- t5: >3000-line file ----------
def t5():
    d = f"{ROOT}/t5_big_file"
    lines = ['"""Billing helpers (generated, deliberately long)."""', "from decimal import Decimal", ""]
    for i in range(1, 71):
        if i == 36:
            lines += ["def calc_late_fee(days_late, balance):",
                      '    """Late fee: no fee within the grace period, afterwards 1.5 % of the balance per late day."""',
                      "    grace_days = 3",
                      "    if days_late <= grace_days:",
                      "        return Decimal('0.00')",
                      "    rate = Decimal('0.015')",
                      "    fee = Decimal(balance) * rate * (days_late - grace_days)",
                      "    return fee.quantize(Decimal('0.01'))", ""]
        lines += [f"def helper_{i:03d}(values):",
                  f'    """Helper {i}: normalise a list of numbers and return a checksum-like value."""',
                  "    total = 0"]
        for j in range(1, 9):
            lines += [f"    # step {j} of helper {i}", f"    if len(values) > {j % 7}:", f"        total += (values[{j % 7}] * {i + j}) % {97 + j}",
                      f"    else:", f"        total += {j}"]
        lines += ["    return total", ""]
    open(f"{d}/billing.py", "w").write("\n".join(lines) + "\n") if os.makedirs(d, exist_ok=True) is None else None
    w(f"{d}/tests/test_billing.py", '''
        from decimal import Decimal
        import billing
        def test_no_fee_when_not_late():
            assert billing.calc_late_fee(0, 100) == Decimal("0.00")
        def test_returns_decimal():
            assert isinstance(billing.calc_late_fee(10, 100), Decimal)
        def test_helpers_unchanged():
            assert billing.helper_001([1, 2, 3, 4, 5, 6, 7]) == billing.helper_001([1, 2, 3, 4, 5, 6, 7])
            assert isinstance(billing.helper_070([1, 2]), int)
        ''')
    init(d)
    w(f"{HERE}/hidden/t5_hidden.py", '''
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
        ''')

# ---------- t6: git merge + conflict ----------
def t6():
    d = f"{ROOT}/t6_git_conflict"
    w(f"{d}/config.py", "TIMEOUT = 30\nNAME = \"svc\"\n")
    w(f"{d}/app.py", "from config import TIMEOUT, NAME\ndef describe():\n    return f\"{NAME}:{TIMEOUT}\"\n")
    w(f"{d}/tests/test_app.py", "import app\ndef test_describe():\n    assert app.describe().startswith('svc:')\n")
    init(d)
    git(d, "checkout", "-q", "-b", "topic-a")
    w(f"{d}/config.py", "TIMEOUT = 60\nNAME = \"svc\"\nRETRIES = 5\n"); git(d, "commit", "-q", "-am", "topic-a: longer timeout and retries")
    git(d, "checkout", "-q", "main")
    w(f"{d}/config.py", "TIMEOUT = 45\nNAME = \"svc\"\nLOG_LEVEL = \"info\"\n"); git(d, "commit", "-q", "-am", "main: timeout 45 and log level")
    w(f"{HERE}/hidden/t6_hidden.py", '''
        import config, app
        def test_config_values():
            assert config.TIMEOUT == 60 and config.RETRIES == 5 and config.LOG_LEVEL == "info" and config.NAME == "svc"
        def test_app():
            assert app.describe() == "svc:60"
        ''')

if __name__ == "__main__":
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None
    if only:
        shutil.rmtree(f"{ROOT}/{only}", ignore_errors=True)
    elif os.path.exists(ROOT) and "--force" in sys.argv: shutil.rmtree(ROOT)
    os.makedirs(ROOT, exist_ok=True)
    for f in [x for x in (t1, t2, t3, t4, t5, t6) if not only or only.startswith(x.__name__)]:
        if os.path.exists(f"{ROOT}/{f.__name__}"): pass
        f()
    for dd in os.listdir(ROOT): shutil.rmtree(f"{ROOT}/{dd}/__pycache__", ignore_errors=True)
    print(sorted(os.listdir(ROOT)))
