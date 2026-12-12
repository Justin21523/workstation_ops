import asyncio, os, sys, tempfile, threading, time, unittest, json, socket
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["W2_AUDIT_DIR"] = tempfile.mkdtemp()
import w2d, w2_client

JUSTIN = w2d.JUSTIN_ID


class FakeFront:
    def __init__(self): self.cards, self.final, self.core = [], [], None
    async def post_card(self, p): self.cards.append(p.nonce); return 4242
    def expected_message(self, p): return 4242
    async def finalize(self, p, verdict, text): self.final.append((p.nonce, verdict, text))


def nonce(i=0): return ("%032x" % (0xabc000 + i))


class T(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.d = tempfile.mkdtemp(); self.sock = os.path.join(self.d, "w2.sock"); os.chmod(self.d, 0o750)
        self.front = FakeFront(); self.core = w2d.W2Core(self.front, ttl=2); self.front.core = self.core
        self.srv = await w2d.serve_socket(self.core, self.sock, group=__import__("grp").getgrgid(os.getgid()).gr_name)

    async def asyncTearDown(self): self.srv.close(); await self.srv.wait_closed()

    def ask(self, n, **kw):
        kw.setdefault("server_uid", os.getuid()); return asyncio.get_running_loop().run_in_executor(None, lambda: w2_client.ask("click", "Pay now", "checkout page", n, sock_path=self.sock, timeout=kw.pop("timeout", 5), **kw))

    async def test_owner_approve_then_replay_refused(self):
        n = nonce(1); t = asyncio.ensure_future(self.ask(n)); await asyncio.sleep(0.3)
        self.assertEqual(self.front.cards, [n])
        self.assertEqual(await self.core.click(n, JUSTIN, "approve", 4242, w2d.CHANNEL_ID), "ok")
        r = await t; self.assertEqual(r["verdict"], "approve"); self.assertEqual(r["nonce"], n)
        r2 = await self.ask(n); self.assertEqual(r2["verdict"], "deny"); self.assertIn("replay", r2["reason"])
        self.assertEqual(self.front.final[0][1:], ("approve", "Approved by owner"))

    async def test_other_user_click_ignored_then_owner_deny(self):
        n = nonce(2); t = asyncio.ensure_future(self.ask(n)); await asyncio.sleep(0.3)
        self.assertEqual(await self.core.click(n, JUSTIN + 1, "approve", 4242, w2d.CHANNEL_ID), "ignored")
        self.assertFalse(t.done())
        self.assertEqual(await self.core.click(n, JUSTIN, "approve", 999, w2d.CHANNEL_ID), "ignored")      # right user, wrong message
        self.assertEqual(await self.core.click(n, JUSTIN, "deny", 4242, w2d.CHANNEL_ID), "ok")
        self.assertEqual((await t)["verdict"], "deny")

    async def test_timeout_is_deny(self):
        r = await self.ask(nonce(3), timeout=10); self.assertEqual(r["verdict"], "deny"); self.assertIn("timed out", r["reason"])
        self.assertEqual(self.front.final[-1][1], "deny")

    async def test_client_wait_timeout_is_deny_and_card_survives(self):
        n = nonce(4); r = await self.ask(n, timeout=0.5); self.assertEqual(r["verdict"], "deny"); self.assertTrue(r["reason"].startswith("timeout"))
        t = asyncio.ensure_future(self.ask(n)); await asyncio.sleep(0.2)
        self.assertEqual(self.front.cards, [n])                           # same card, no second one
        await self.core.click(n, JUSTIN, "approve", 4242, w2d.CHANNEL_ID); self.assertEqual((await t)["verdict"], "approve")

    async def test_nonce_reuse_for_other_action(self):
        n = nonce(5); asyncio.ensure_future(self.ask(n)); await asyncio.sleep(0.2)
        r = await asyncio.get_running_loop().run_in_executor(None, lambda: w2_client.ask("type", "other", "x", n, sock_path=self.sock, server_uid=os.getuid(), timeout=3))
        self.assertEqual(r["verdict"], "deny"); self.assertIn("different action", r["reason"])

    async def test_click_unknown_nonce(self):
        self.assertEqual(await self.core.click(nonce(99), JUSTIN, "approve", 4242, w2d.CHANNEL_ID), "unknown")

    async def test_wrong_server_uid_is_deny(self):          # an agent-made fake socket belongs to the wrong uid
        r = await self.ask(nonce(6), server_uid=os.getuid() + 1); self.assertEqual(r["verdict"], "deny"); self.assertIn("owned by uid", r["reason"])
        self.assertEqual(self.front.cards, [])

    async def test_no_socket_and_bad_nonce(self):
        r = w2_client.ask("a", "b", "c", nonce(7), sock_path=self.sock + ".nope", server_uid=os.getuid()); self.assertEqual(r["verdict"], "deny")
        r = w2_client.ask("a", "b", "c", "not-a-nonce"); self.assertEqual(r["verdict"], "deny")

    async def test_fake_daemon_replying_approve_with_wrong_peer_dir(self):
        # a socket in a world-writable directory is refused even if it is ours
        d = tempfile.mkdtemp(); os.chmod(d, 0o777); p = os.path.join(d, "w2.sock"); s = socket.socket(socket.AF_UNIX); s.bind(p); s.listen(1)
        r = w2_client.ask("a", "b", "c", nonce(8), sock_path=p, server_uid=os.getuid()); s.close()
        self.assertEqual(r["verdict"], "deny"); self.assertIn("not private", r["reason"])

    async def test_audit_written(self):
        await self.core.click(nonce(98), JUSTIN, 'approve')
        files = os.listdir(os.environ["W2_AUDIT_DIR"]); self.assertTrue(any(f.startswith("w2_") and f.endswith(".jsonl") for f in files))

if __name__ == "__main__": unittest.main()
