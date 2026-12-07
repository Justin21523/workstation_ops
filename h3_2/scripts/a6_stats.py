import json, urllib.request, collections
A = json.load(open('/mnt/c/ai_projects/workstation_ops/h3_0/evidence/all_candidates.json'))
fmt = lambda c: f"{c[:8]}-{c[8:12]}-{c[12:16]}-{c[16:20]}-{c[20:]}"
rows = []
for o in A:
    if not o['turns']: continue
    try: d = json.load(urllib.request.urlopen(f"http://127.0.0.1:8000/api/v1/review/candidates/{fmt(o['id'])}/detail", timeout=60))
    except Exception: continue
    geo = (d.get('execution_snapshot') or {}).get('runtime_geometry') or {}
    text = " ".join(t['text'] for t in o['turns'])
    rows.append({"ep": o['ep'], "clip": o['clip'], "cand": o['cand'], "qc": o['qc'], "status": o['status'], "canonical": o['canonical'],
                 "profile": geo.get('profile_key'), "video_ctx": geo.get('video_context_frames'), "audio_ctx": geo.get('audio_context_frames'),
                 "frames": geo.get('output_frames'), "dur": round((geo.get('effective_new_duration_sec') or 0), 2), "chars": len(text), "words": len(text.split()),
                 "nturns": len(o['turns']), "intent": (o['turns'][0].get('intent')), "retry": d.get('retry_action')})
json.dump(rows, open('evidence/A6_rows.json', 'w'), indent=1)
def grp(key, label):
    g = collections.defaultdict(lambda: [0, 0, 0, 0])
    for r in rows:
        k = key(r); g[k][0] += 1; g[k][1] += r['qc'] == 'FAIL'; g[k][2] += r['qc'] in ('PASS', 'PASS_WITH_WARNING'); g[k][3] += r['qc'] not in ('FAIL', 'PASS', 'PASS_WITH_WARNING')
    print(f"## {label}"); [print(f"  {k}: n={v[0]} FAIL={v[1]} PASS(+warn)={v[2]} other={v[3]}") for k, v in sorted(g.items(), key=lambda x: str(x[0]))]
print(len(rows), 'candidates with dialogue')
grp(lambda r: r['profile'], 'workflow profile (START/CONTINUE)')
grp(lambda r: 'audio_ctx>0' if (r['audio_ctx'] or 0) > 0 else 'no audio ctx', 'audio context')
grp(lambda r: f"{r['dur']}s", 'clip duration')
grp(lambda r: '<=20 chars' if r['chars'] <= 20 else '21-40' if r['chars'] <= 40 else '>40', 'dialogue chars')
grp(lambda r: f"turns={r['nturns']}", 'number of turns')
grp(lambda r: f"EP{r['ep']}", 'episode')
grp(lambda r: str(r['intent']), 'delivery intent (first turn)')
