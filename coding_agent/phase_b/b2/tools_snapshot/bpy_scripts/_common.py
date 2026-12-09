import json, sys
def params():
    return json.load(open(sys.argv[sys.argv.index("--") + 1]))
def emit(tag, obj):
    print(tag + " " + json.dumps(obj, ensure_ascii=False, default=str), flush=True)
