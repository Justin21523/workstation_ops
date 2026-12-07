import sys,json,collections,re
sys.path.insert(0,"/mnt/c/ai_tools/rag/ai-inbox")
import lancedb
from common import LANCE_DIR,TABLE
t=lancedb.connect(LANCE_DIR).open_table(TABLE)
rows=t.search().where("domain='h3_experience'").select(["chunk_id","truth_scope","tags","caption_or_text","file_path"]).limit(5000).to_arrow().to_pylist()
out={"h3_experience_rows":len(rows),"table_rows":t.count_rows()}
out["scope_x_test_asset"]={f"{k[0]}|test_asset={k[1]}":v for k,v in collections.Counter((r["truth_scope"],"test_asset" in (r["tags"] or [])) for r in rows).items()}
can=[r for r in rows if r["truth_scope"]=="canonical"]
out["canonical_chunks"]=len(can); out["canonical_with_test_asset_tag"]=sum("test_asset" in (r["tags"] or []) for r in can)
out["canonical_bad_text"]=sum(bool(re.search(r"（REJECTED）|truth_scope 依據：(測試|episode 已封存|dry)",r["caption_or_text"])) for r in can)
out["canonical_file_names"]=sorted({r["file_path"].rsplit("/",1)[1] for r in can})[:30]
out["derived_not_rejected_header"]=sum(1 for r in rows if r["truth_scope"]=="derived" for h in re.findall(r"^## .*$",r["caption_or_text"],re.M) if "（REJECTED）" not in h)
out["test_files_not_test_asset"]=sum(1 for r in rows if "observed_test" in r["file_path"] and "test_asset" not in (r["tags"] or []))
json.dump(out,open("/mnt/c/ai_projects/workstation_ops/m14/m14_5/evidence/h3_scope_stats.json","w"),ensure_ascii=False,indent=1); print(json.dumps(out,ensure_ascii=False,indent=1))
