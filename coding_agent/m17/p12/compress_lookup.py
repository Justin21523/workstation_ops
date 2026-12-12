#!/usr/bin/env python3
"""compress_lookup.py -- P1-3 step 3: look RTK / Sleev / Headroom up on GitHub, npm and PyPI (public unauthenticated APIs, generic queries only).
Writes evidence/compress/lookup.json.  Anything not found is recorded as "not found" -- nothing is guessed."""
import json, time, urllib.request, urllib.error, urllib.parse
H = {"User-Agent": "p12-research/1.0"}
def get(u):
    try: return json.load(urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=20))
    except urllib.error.HTTPError as e: return {"_http": e.code}
    except Exception as e: return {"_err": type(e).__name__}
out = {"checked_at": time.strftime("%F %T"), "v2_doc_claims": {"RTK": "v1.2.1", "Headroom": "v0.46.0", "Sleev": "(no version given)"}}
def gh_repo(full):
    r = get("https://api.github.com/repos/" + full)
    if "_http" in r or "_err" in r: return "not found (%s)" % (r.get("_http") or r.get("_err"))
    rel = get(f"https://api.github.com/repos/{full}/releases?per_page=100")
    stable = [(x["tag_name"], x["published_at"][:10]) for x in rel if not x["prerelease"]] if isinstance(rel, list) else []
    pre = [(x["tag_name"], x["published_at"][:10]) for x in rel if x["prerelease"]][:2] if isinstance(rel, list) else []
    return {"url": r["html_url"], "license": (r["license"] or {}).get("spdx_id"), "stars": r["stargazers_count"], "pushed_at": r["pushed_at"], "archived": r["archived"],
            "open_issues": r["open_issues_count"], "description": r["description"], "latest_stable_releases": stable[:4], "latest_prereleases": pre}
out["github"] = {"rtk-ai/rtk": gh_repo("rtk-ai/rtk"), "headroomlabs-ai/headroom": gh_repo("headroomlabs-ai/headroom"), "sleev-labs/sleev (repo named by the npm package)": gh_repo("sleev-labs/sleev")}
for q in ("sleev",):
    s = get("https://api.github.com/search/repositories?q=" + q + "+in:name")
    out["github"]["search:" + q] = {"total": s.get("total_count"), "top": [(i["full_name"], i["stargazers_count"], (i["description"] or "")[:60]) for i in s.get("items", [])[:4]]}
def npm(n):
    d = get("https://registry.npmjs.org/" + urllib.parse.quote(n, safe="@"))
    if "_http" in d or "_err" in d or "error" in d: return "not found"
    v = d["versions"][d["dist-tags"]["latest"]]
    return {"latest": d["dist-tags"]["latest"], "published": d["time"][d["dist-tags"]["latest"]][:10], "license": v.get("license"), "description": (d.get("description") or "")[:120],
            "repository": (d.get("repository") or {}).get("url"), "bin": v.get("bin"), "maintainers": [m["name"] for m in d.get("maintainers", [])]}
out["npm"] = {n: npm(n) for n in ("rtk", "sleev", "headroom", "headroom-ai", "@rtk-ai/rtk")}
def pypi(n):
    d = get(f"https://pypi.org/pypi/{n}/json")
    if "_http" in d or "_err" in d: return "not found"
    i = d["info"]; return {"version": i["version"], "summary": (i.get("summary") or "")[:100], "license": (i.get("license") or i.get("license_expression") or "")[:40].replace("\n", " "), "home": i.get("home_page") or i.get("project_urls")}
out["pypi"] = {n: pypi(n) for n in ("rtk", "sleev", "headroom", "headroom-ai", "rtk-cli")}
json.dump(out, open("evidence/compress/lookup.json", "w"), ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1)[:6000])
