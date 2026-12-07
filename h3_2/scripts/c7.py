def c7(ap):   # C4 + C6 combined: official-style compact prompt AND clip length 3.04 s (73 frames); reference audio kept (voice lock untouched)
    ap = c6(ap)
    ap["132"]["inputs"]["value"] = 2.6
    t = text_node(ap); v = t["inputs"]["value"]
    v = v.replace("[1.8s-5.17s]", "[1.8s-3.04s]")
    assert "5.17" not in v
    t["inputs"]["value"] = v
    return ap


COND["C7"] = c7


# ---- regression sets ---------------------------------------------------------------------------------------------
def _detail_ap(name):
    return json.load(open(f"{H}/evidence/detail_{name}.json"))["workflow_snapshot"]["api_prompt"]


def c10(ap):  # EP1 multi-line CONTINUE clip: 124 frames -> 107 frames (a=4.4 -> round(105.6)=106 -> padded to 107 = 17*6+5); output = frames - 22 ctx = 85 frames = 3.54 s (was 4.25 s); lines end at 3.10 s
    ap["132"]["inputs"]["value"] = 4.4
    t = text_node(ap); v = t["inputs"]["value"]
    assert "3.10s-4.25s" in v
    t["inputs"]["value"] = v.replace("3.10s-4.25s", "3.10s-3.54s")
    return ap


COND["C10"] = c10
SETS_BASE = {"ep6": lambda: _detail_ap("EP6c1#3"), "ep1": lambda: _detail_ap("EP1c4#1")}
EXPECTED = {"ep6": LINE, "ep1": "Really? Yeah. Promise?"}
