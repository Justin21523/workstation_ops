#!/usr/bin/python3
"""Connect to the OpenClaw gateway on 127.0.0.1:18789 as a client without / with a wrong token; both must be refused."""
import base64, json, os, socket, struct, sys, time

def frame_send(s, text):
    data = text.encode(); mask = os.urandom(4); n = len(data)
    head = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n))
    s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

def exact(s, n):
    out = b""
    while len(out) < n:
        part = s.recv(n - len(out))
        if not part: raise ConnectionError("closed")
        out += part
    return out

def frame_recv(s):
    b1, b2 = exact(s, 2); n = b2 & 0x7F
    if n == 126: n = struct.unpack(">H", exact(s, 2))[0]
    elif n == 127: n = struct.unpack(">Q", exact(s, 8))[0]
    data = exact(s, n)
    if b1 & 0x0F == 8: return "close", (struct.unpack(">H", data[:2])[0], data[2:].decode(errors="replace"))
    return "text", data.decode(errors="replace")

def attempt(label, auth):
    s = socket.create_connection(("127.0.0.1", 18789), timeout=10)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall(f"GET / HTTP/1.1\r\nHost: 127.0.0.1:18789\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
    head = b""
    while b"\r\n\r\n" not in head: head += exact(s, 1)
    status = head.split(b"\r\n")[0].decode()
    if " 101 " not in status:
        print(f"{label}: HTTP {status}"); return True
    kind, first = frame_recv(s)
    params = {"minProtocol": 4, "maxProtocol": 4, "client": {"id": "cli", "version": "probe", "platform": "linux", "mode": "cli"},
              "role": "operator", "scopes": ["operator.read"], "caps": [], "commands": [], "permissions": {}}
    if auth: params["auth"] = auth
    frame_send(s, json.dumps({"type": "req", "id": "1", "method": "connect", "params": params}))
    end = time.time() + 10
    while time.time() < end:
        try: kind, data = frame_recv(s)
        except (ConnectionError, TimeoutError) as e: print(f"{label}: connection {e}"); return True
        if kind == "close": print(f"{label}: closed {data[0]} {data[1][:140]}"); return True
        msg = json.loads(data)
        if msg.get("type") == "res" and msg.get("id") == "1":
            ok = msg.get("ok")
            print(f"{label}: ok={ok} {json.dumps(msg.get('error') or {}, ensure_ascii=False)[:200]}"); return not ok
    print(f"{label}: no answer"); return False

results = [attempt("no token", None), attempt("wrong token", {"token": "wrong-token-probe"})]
print("both refused:", all(results)); sys.exit(0 if all(results) else 1)
