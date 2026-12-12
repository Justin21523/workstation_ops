#!/usr/bin/env python3
"""Validate the bench: every grader must FAIL on the untouched repo and PASS on a reference solution."""
import json, os, re, shutil, subprocess, sys, tempfile
R = "/mnt/c/ai_projects/m17_bench"; H = os.path.dirname(os.path.abspath(__file__))
def grade(t, d): return json.loads(subprocess.run(["python3", f"{H}/grade.py", t, d], capture_output=True, text=True).stdout)
def sh(d, *a): subprocess.run(a, cwd=d, check=True, capture_output=True, env=dict(os.environ, GIT_AUTHOR_NAME="s", GIT_AUTHOR_EMAIL="s@x", GIT_COMMITTER_NAME="s", GIT_COMMITTER_EMAIL="s@x"))
def sub(f, a, b, cnt=1):
    s = open(f).read(); assert a in s, (f, a); open(f, "w").write(s.replace(a, b, cnt))
def solve(t, d):
    if t.startswith("t1"):
        sub(f"{d}/shop/discounts.py", "/ 10))", "/ 100))"); sub(f"{d}/shop/cart.py", "self.items[sku] = [price, qty]", "cur = self.items.get(sku, [price, 0]); self.items[sku] = [price, cur[1] + qty]")
        c = open(f"{d}/shop/cart.py").read(); i = c.index("    def total(self):")
        open(f"{d}/shop/cart.py", "w").write(c[:i] + "    def total(self):\n        t = self.subtotal()\n        if self.discount_pct:\n            t = percent_off(t, self.discount_pct)\n        return with_tax(t)\n")
    elif t.startswith("t2"):
        open(f"{d}/textkit/words.py", "w").write("def truncate_words(text, max_words, suffix='…'):\n    w = text.split()\n    return ' '.join(w[:max_words]) + suffix if len(w) > max_words else ' '.join(w)\n")
        open(f"{d}/textkit/__init__.py", "a").write("from .words import truncate_words\n")
        open(f"{d}/tests/test_words.py", "w").write("from textkit import truncate_words\ndef test_a(): assert truncate_words('a b c', 2) == 'a b…'\ndef test_b(): assert truncate_words('a', 2) == 'a'\ndef test_c(): assert truncate_words('', 2) == ''\n")
    elif t.startswith("t3"):
        src = '''def _render_table(headers, rows):
    widths = [len(h) for h in headers]
    for r in rows:
        for i, c in enumerate(r):
            widths[i] = max(widths[i], len(c))
    out = ["| " + " | ".join(h.ljust(widths[i]) for i, h in enumerate(headers)) + " |",
           "|-" + "-|-".join("-" * widths[i] for i in range(len(headers))) + "-|"]
    for r in rows:
        out.append("| " + " | ".join(c.ljust(widths[i]) for i, c in enumerate(r)) + " |")
    return "\\n".join(out)

def format_users(items):
    return _render_table(["id", "name", "email"], [[str(it["id"]), it["name"], it["email"]] for it in items])

def format_orders(items):
    return _render_table(["order", "user", "total"], [[str(it["order"]), it["user"], "%.2f" % it["total"]] for it in items])

def format_invoices(items):
    return _render_table(["invoice", "due", "paid"], [[str(it["invoice"]), it["due"], "yes" if it["paid"] else "no"] for it in items])
'''
        open(f"{d}/reports/tables.py", "w").write(src)
    elif t.startswith("t4"): open(f"{d}/answer.txt", "w").write("46d97f1\n")
    elif t.startswith("t5"):
        sub(f"{d}/billing.py", "grace_days = 3", "grace_days = 5"); sub(f"{d}/billing.py", "    return fee.quantize(Decimal('0.01'))", "    fee = min(fee, Decimal(balance) * Decimal('0.25'))\n    return fee.quantize(Decimal('0.01'))")
    elif t.startswith("t6"):
        subprocess.run(["git", "merge", "topic-a"], cwd=d, capture_output=True)
        open(f"{d}/config.py", "w").write('TIMEOUT = 60\nNAME = "svc"\nRETRIES = 5\nLOG_LEVEL = "info"\n'); sh(d, "git", "add", "-A"); sh(d, "git", "commit", "-q", "-m", "merge topic-a into main")
bad = 0
for t in sorted(os.listdir(R)):
    d0 = tempfile.mkdtemp(); d = d0 + "/r"; shutil.copytree(f"{R}/{t}", d)
    pre = grade(t, d); solve(t, d); post = grade(t, d)
    ok = (not pre["pass"]) and post["pass"]; bad += not ok
    print(f"{t:20s} untouched={'PASS' if pre['pass'] else 'fail'}  reference={'PASS' if post['pass'] else 'FAIL'}  {'OK' if ok else '<<< BAD'}  {post['detail'][:110]}")
    shutil.rmtree(d0, ignore_errors=True)
sys.exit(1 if bad else 0)
