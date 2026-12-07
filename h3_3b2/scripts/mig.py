import sys, sqlite3, hashlib
from alembic import command
from alembic.config import Config
W = "/mnt/c/ai_projects/workstation_ops/h3_3b2"; db = sys.argv[1]
cfg = Config(f"{W}/overlay/alembic.ini"); cfg.set_main_option("script_location", f"{W}/overlay/migrations"); cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db}")
def schema():
    c = sqlite3.connect(db)
    rows = sorted((n, s or "") for n, s in c.execute("select name, sql from sqlite_master"))
    cols = {n: [r[1] for r in c.execute(f"pragma table_info('{n}')")] for n, s in rows if s.startswith("CREATE TABLE")}
    count = {n: c.execute(f"select count(*) from '{n}'").fetchone()[0] for n in cols}
    c.close(); return cols, count
a = schema(); command.upgrade(cfg, "h7i8j9k0l1m2"); b = schema(); command.downgrade(cfg, "g6h7i8j9k0l1"); c = schema()
print("new tables:", sorted(set(b[0]) - set(a[0])))
print("new columns:", {t: sorted(set(b[0][t]) - set(a[0][t])) for t in a[0] if set(b[0][t]) != set(a[0][t])})
print("downgrade restores columns+rowcounts:", a == c)
