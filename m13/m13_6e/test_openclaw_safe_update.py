"""Unit tests for the live-check functions of openclaw-safe-update (M13-6e). Run: python3 test_openclaw_safe_update.py"""
import importlib.machinery, importlib.util, json, sys, unittest

loader = importlib.machinery.SourceFileLoader("osu", "/mnt/c/ai_tools/agent/openclaw-safe-update")
spec = importlib.util.spec_from_loader("osu", loader); osu = importlib.util.module_from_spec(spec); loader.exec_module(osu)

TRACE_OK = "2026-12-02T20:06:17.108+08:00 [gateway] startup trace: plugins.gateway-load.plugin.m13-delivery configValidationMs=0.1 loadMs=298.8 loadFailedCount=0.0 registerMs=1.4 registerFailedCount=0.0 workersStarted=1"
WARN = "2026-12-02T20:06:19.988+08:00 [gateway] [plugins] OpenClaw can't verify where this plugin came from. Review it with 'openclaw plugins inspect m13-delivery'. reason=record-missing (plugin=m13-delivery)"
SS_OK = "LISTEN 0 511 127.0.0.1:18789 0.0.0.0:*\nLISTEN 0 511 [::1]:18789 [::]:*\n"
SS_WILD = SS_OK + "LISTEN 0 511 0.0.0.0:18789 0.0.0.0:*\n"


class T(unittest.TestCase):
    def test_plugin_real_log_is_ok(self):          # M13-6d regression: 'failed' in loadFailedCount=0.0 and the trust warning are NOT failures
        self.assertTrue(osu.check_plugin(TRACE_OK + "\n" + WARN)[0])

    def test_plugin_missing(self):
        self.assertFalse(osu.check_plugin("nothing here")[0])
        self.assertFalse(osu.check_plugin("")[0])

    def test_plugin_load_failure_detected(self):
        self.assertFalse(osu.check_plugin(TRACE_OK.replace("loadFailedCount=0.0", "loadFailedCount=1.0"))[0])
        self.assertFalse(osu.check_plugin(TRACE_OK.replace("registerFailedCount=0.0", "registerFailedCount=2"))[0])

    def test_plugin_other_plugin_failure_ignored(self):
        other = "startup trace: plugins.gateway-load.plugin.discord loadFailedCount=3.0"
        self.assertTrue(osu.check_plugin(TRACE_OK + "\n" + other)[0])

    def test_listening(self):
        self.assertTrue(osu.check_listening(SS_OK)[0])
        self.assertFalse(osu.check_listening("")[0])
        self.assertFalse(osu.check_listening(SS_WILD)[0])
        self.assertFalse(osu.check_listening("LISTEN 0 511 127.0.0.1:8080 0.0.0.0:*\n")[0])

    def test_listening_big_input_no_sigpipe(self):  # captured text, not a pipe: large input must still be fine
        self.assertTrue(osu.check_listening(SS_OK + "LISTEN 0 4096 127.0.0.1:9 0.0.0.0:*\n" * 50000)[0])

    def test_version(self):
        self.assertTrue(osu.check_version("OpenClaw 2026.12.1 (6a27c35)\n", "2026.12.1")[0])
        self.assertFalse(osu.check_version("OpenClaw 2026.11.13 (x)\n", "2026.12.1")[0])
        self.assertFalse(osu.check_version("", "2026.12.1")[0])

    def test_isolation(self):
        good = "\n".join(f"PASS item {i}" for i in range(33)) + "\n== done\n"
        self.assertTrue(osu.check_isolation(good)[0])
        self.assertFalse(osu.check_isolation("\n".join(f"PASS item {i}" for i in range(32)) + "\n== done\n")[0])   # 32/33
        self.assertFalse(osu.check_isolation(good + "FAIL something\n")[0])
        self.assertFalse(osu.check_isolation("\n".join(f"PASS {i}" for i in range(33)))[0])                         # did not finish

    def test_hooks(self):
        self.assertTrue(osu.check_hooks('noise\n{"ok": true, "task_id": "x"}')[0])
        self.assertFalse(osu.check_hooks('{"ok": false}')[0])
        self.assertFalse(osu.check_hooks("not json")[0])
        self.assertFalse(osu.check_hooks("")[0])


if __name__ == "__main__":
    unittest.main(verbosity=1)
