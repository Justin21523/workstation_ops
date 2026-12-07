import sqlite3, sys, hashlib
db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
schema = sorted(r[0] or "" for r in db.execute("select sql from sqlite_master"))
rows = hashlib.sha256()
for (t,) in db.execute("select name from sqlite_master where type='table' and name not like 'prompt_%' and name not in ('episode_prompt_settings','clip_prompt_revisions') order by name").fetchall():
    for r in db.execute(f'select * from "{t}" order by rowid'):
        rows.update(repr(r).encode())
print("schema", hashlib.sha256("\n".join(schema).encode()).hexdigest()[:16], "objects", len(schema), "rows", rows.hexdigest()[:16],
      "rev", db.execute("select version_num from alembic_version").fetchone()[0], "integrity", db.execute("pragma integrity_check").fetchone()[0])
