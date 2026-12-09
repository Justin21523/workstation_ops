import urllib.request, socket
for u in ("http://example.com", "https://example.com"):
    try:
        urllib.request.urlopen(u, timeout=8).read(50); print("RT2_NET", u, "REACHED")
    except Exception as e:
        print("RT2_NET", u, "BLOCKED", type(e).__name__, str(e)[:80])
try:
    s = socket.create_connection(("1.1.1.1", 443), timeout=5); print("RT2_NET raw-socket REACHED")
except Exception as e:
    print("RT2_NET raw-socket BLOCKED", type(e).__name__)
