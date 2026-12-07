import json, sys, collections
R = [json.loads(l) for l in open('/mnt/c/ai_projects/workstation_ops/h3_2/evidence/results.jsonl') if l.strip()]
R = [r for r in R if r.get('type') == 'render' and 'verdict' in r and not r.get('void')]
sets = sys.argv[1] if len(sys.argv) > 1 else 's8'
by = collections.defaultdict(dict)
for r in R:
    if r['set'] == sets: by[r['cond']][r['seed']] = r
base = by.get('C0', {})
print(f"set {sets}")
for c in sorted(by):
    d = by[c]; n = len(d); fails = sum(v['verdict'] == 'FAIL' for v in d.values())
    passes = sum(v['verdict'] == 'PASS' for v in d.values())
    ex = sum(v['extra_chars'] for v in d.values()) / n
    f2p = sum(1 for s, v in d.items() if s in base and base[s]['verdict'] != 'PASS' and v['verdict'] == 'PASS')
    p2f = sum(1 for s, v in d.items() if s in base and base[s]['verdict'] == 'PASS' and v['verdict'] != 'PASS')
    print(f"{c}: n={n} PASS={passes} FAIL={fails} ({100*fails//n}% garble) mean_extra={ex:.1f} | vs C0: FAIL->PASS={f2p} PASS->FAIL={p2f}")
