import json, sqlite3, urllib.request
DB="file:/mnt/c/ai_projects/minimax-h3-comfyui/backend/var/dev-project/project.db?mode=ro"
c=sqlite3.connect(DB,uri=True)
rows=c.execute("select ca.id,e.episode_number,cl.clip_index,ca.candidate_number,ca.status,(ca.id=cl.canonical_candidate_id),ca.rendered_at from candidates ca join clips cl on cl.id=ca.clip_id join episodes e on e.id=cl.episode_id where ca.rendered_at is not null order by e.episode_number,cl.clip_index,ca.candidate_number").fetchall()
out=[]
for cid,ep,ci,cn,st,canon,ra in rows:
    u=f"http://127.0.0.1:8000/api/v1/review/candidates/{cid[:8]}-{cid[8:12]}-{cid[12:16]}-{cid[16:20]}-{cid[20:]}/detail"
    try: d=json.load(urllib.request.urlopen(u,timeout=30))
    except Exception as ex: continue
    turns=(d.get('clip_spec') or {}).get('dialogue_turns') or []
    art=((d.get('output_metadata') or {}).get('video_artifact') or {})
    out.append({"id":cid,"ep":ep,"clip":ci,"cand":cn,"status":st,"canonical":bool(canon),"turns":[{"speaker":t.get("speaker_key"),"text":t.get("text"),"language":t.get("language"),"intent":t.get("delivery_intent")} for t in turns],
                "video":(art.get('subfolder') or '')+'/'+(art.get('filename') or ''),"qc":(d.get('advanced_qc') or {}).get('status')})
json.dump(out,open('evidence/all_candidates.json','w'),ensure_ascii=False,indent=1)
print(len(out),'candidates;',sum(1 for o in out if o['turns']),'with dialogue')
for o in out:
    if o['turns'] and (o['canonical'] or o['status']=='APPROVED' or o['ep'] in (5,6,7)): print(o['ep'],o['clip'],o['cand'],o['status'],o['canonical'],o['qc'],'|',' / '.join(t['text'][:60] for t in o['turns']),'|',o['turns'][0]['language'])
