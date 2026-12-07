#!/bin/bash
# 0b: re-measure A2 (from-scratch ingest of both sources) with ONE lease per scan --apply
M=/mnt/c/ai_projects/workstation_ops/m14/m14_3b; E=$M/evidence; DB=/mnt/c/ai_tools/rag/ai-inbox/state/state.sqlite
sqlite3 -readonly $DB "select chunk_id from chunks order by 1" > $E/0b_chunk_ids_before.txt
B=$(sqlite3 -readonly $DB "select batch_id from move_history where undone=0 and src like '%/agent_work/inbox/%' and dst like '%/library/%' and exists(select 1 from files where path=dst) group by batch_id order by max(id) desc limit 1")
echo "undo inbox batch $B"; ai-inbox undo --batch $B 2>&1 | grep -E "UNDO"
/mnt/c/ai_tools/rag/venv/bin/python - <<'PY'
import sys; sys.path.insert(0,"/mnt/c/ai_tools/rag/ai-inbox")
from common import *; import ai_inbox as ib
db=open_state()
for r in db.execute("select path from files").fetchall(): ib.drop_file(db, r["path"])
print("remaining files rows", db.execute("select count(*) from files").fetchone()[0])
PY
bash $M/vram_sampler.sh $E/0b_vram.csv & SP=$!
echo "start $(date +%s.%N)" > $E/0b_log.txt
ai-inbox scan --apply > $E/0b_apply.txt 2>&1; echo "rc=$? end $(date +%s.%N)" >> $E/0b_log.txt
kill $SP
sqlite3 -readonly $DB "select chunk_id from chunks order by 1" > $E/0b_chunk_ids_after.txt
diff -q $E/0b_chunk_ids_before.txt $E/0b_chunk_ids_after.txt && echo "chunk_id set identical" >> $E/0b_log.txt
