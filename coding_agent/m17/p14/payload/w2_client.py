"""w2_client (M17 P1-4): the ONLY way real_gate obtains an owner approval.  stdlib only.

Fail-closed by construction: every problem (no socket, wrong owner, wrong peer uid, malformed or late reply, timeout) is a Deny.
Trust anchor: the socket path /run/agent-guard/w2.sock lives in a directory only agw2 can write to, and after connecting we ask the kernel
(SO_PEERCRED) who is on the other end; only uid(agw2) is believed.  A fake socket made by the agent's own uid, or a forged Discord card, is never read."""
import json
import os
import pwd
import re
import socket
import stat
import struct
import time

SOCK = "/run/agent-guard/w2.sock"
SERVER_USER = "agw2"
NONCE_RE = re.compile(r"[0-9a-f]{32}")


class W2Error(Exception):
    pass


def _server_uid(user=SERVER_USER):
    return pwd.getpwnam(user).pw_uid


def _check_socket_file(path, uid):
    st = os.lstat(path)
    if not stat.S_ISSOCK(st.st_mode):
        raise W2Error("not a socket")
    if st.st_uid != uid:
        raise W2Error(f"socket owned by uid {st.st_uid}, not {uid}")
    ds = os.lstat(os.path.dirname(path))
    if ds.st_uid != uid or (ds.st_mode & 0o022):
        raise W2Error("socket directory is not private to the daemon")


def ask(action, target, detail, nonce, screenshot_path=None, timeout=240.0, sock_path=SOCK, server_uid=None):
    """Returns {"nonce","verdict","ts",...}.  verdict is "approve" only if the daemon (verified by SO_PEERCRED) said so for exactly this nonce
    within `timeout` seconds; in every other case the verdict is "deny" with a reason (never raises)."""
    def deny(reason):
        return {"nonce": nonce, "verdict": "deny", "ts": time.time(), "reason": reason}
    if not NONCE_RE.fullmatch(nonce or ""):
        return deny("bad nonce")
    s = None
    try:
        uid = _server_uid() if server_uid is None else server_uid
        _check_socket_file(sock_path, uid)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(5.0)
        s.connect(sock_path)
        pid, peer_uid, _gid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
        if peer_uid != uid:
            return deny(f"peer uid {peer_uid} is not the approval daemon")
        req = {"v": 1, "action": str(action)[:100], "target": str(target)[:300], "detail": str(detail)[:1400], "nonce": nonce}
        if screenshot_path:
            req["screenshot_path"] = str(screenshot_path)
        s.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode())
        end = time.monotonic() + timeout
        buf = b""
        while b"\n" not in buf:
            left = end - time.monotonic()
            if left <= 0:
                return deny("timeout waiting for the owner")
            s.settimeout(left)
            chunk = s.recv(65536)
            if not chunk:
                return deny("daemon closed the connection")
            buf += chunk
            if len(buf) > 65536:
                return deny("reply too large")
        rep = json.loads(buf.split(b"\n", 1)[0])
        if rep.get("nonce") != nonce:
            return deny("reply is for a different nonce")
        if rep.get("verdict") not in ("approve", "deny"):
            return deny("malformed verdict")
        ts = rep.get("ts")
        if not isinstance(ts, (int, float)) or abs(time.time() - ts) > timeout + 60:
            return deny("stale or malformed timestamp")
        return {"nonce": nonce, "verdict": rep["verdict"], "ts": ts, "reason": rep.get("reason", "")}
    except socket.timeout:
        return deny("timeout")
    except Exception as e:      # fail closed on anything at all
        return deny(f"{type(e).__name__}: {str(e)[:100]}")
    finally:
        if s is not None:
            try:
                s.close()
            except Exception:
                pass
