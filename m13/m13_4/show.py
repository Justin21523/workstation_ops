import json,sys
for s in json.load(open(sys.argv[1])):
    print('SESSION',s['session'],s['message_count'])
    lim=int(sys.argv[2]) if len(sys.argv)>2 else 220
    for i,m in enumerate(s['messages']):
        if m['role']=='user': print(f'\n[{i}] ##### USER', m['content'][:500])
        elif m.get('tool_calls'):
            tc=m['tool_calls']; tc=json.loads(tc) if isinstance(tc,str) else tc
            if m['content']: print(f'[{i}] (interim)',m['content'][:300])
            for c in tc: print(f'[{i}] CALL',c['function']['name'],c['function']['arguments'][:lim])
        elif m['role']=='tool': print(f'[{i}]   ->',(m['content'] or '')[:lim].replace('\n',' '))
        elif m['role']=='assistant': print(f'[{i}] REPLY:\n'+m['content'])
