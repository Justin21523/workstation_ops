#!/bin/bash
# M13-5 root actions: sandboxed OpenClaw. Safe to run again.
#   sudo bash /mnt/c/ai_projects/workstation_ops/m13/m13_5/root_m13_5.sh          install / update, start, check
#   sudo bash .../root_m13_5.sh check     only the checks
#   sudo bash .../root_m13_5.sh undo      stop and remove the service, restore the previous network guard
set -u -o pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
M=/mnt/c/ai_projects/workstation_ops/m13/m13_5
F=$M/files
EV=$M/evidence
WORK=/mnt/c/ai_projects/agent_work
APP=/mnt/c/ai_tools/agent/openclaw
SECRETS=/mnt/c/ai_tools/agent/secrets/openclaw.env
LIBEXEC=/usr/local/libexec
BAK=/var/backups/m13_5
say() { printf '%s %s\n' "$(date '+%F %T')" "$*"; }
fail() { say "FAIL: $*"; return 1; }
[ "$(id -u)" = 0 ] || { echo "請用: sudo bash $M/root_m13_5.sh"; exit 1; }
RUNLOG=$EV/root_run_$(date +%Y%m%d_%H%M%S).log
exec > >(tee -a "$RUNLOG") 2>&1

in_sandbox() {   # run a command as agent:openclaw in agent.slice inside the same sandbox as the service
    systemd-run --quiet --pipe --wait --collect --slice=agent.slice --uid=agent --gid=openclaw \
        -p SupplementaryGroups=agent -p UMask=0027 -p RuntimeMaxSec=180 -- "$LIBEXEC/openclaw-sandbox" --run "$@"
}

do_files() {
    say "== group, directories, program"
    getent passwd agent >/dev/null || { fail "user agent does not exist"; return 1; }
    getent group openclaw >/dev/null || groupadd --system openclaw || return 1
    install -d -o agent -g agent -m 755 "$APP" || return 1
    local part
    for part in app node; do
        if [ ! -d "$APP/$part" ]; then
            [ -d "$WORK/openclaw/$part" ] || { fail "program not found: $WORK/openclaw/$part"; return 1; }
            mv "$WORK/openclaw/$part" "$APP/$part" || return 1
            say "moved $part to $APP/$part"
        fi
        chmod go-w "$APP/$part"
    done
    chown -R agent:agent "$APP"
    [ -d /skills_trusted ] || install -d -o root -g root -m 755 /skills_trusted || return 1
    [ -d /work ] || install -d -o root -g root -m 755 /work || return 1
    install -d -o agent -g agent -m 2770 "$WORK/staging_skills" 2>/dev/null || true
    say "openclaw $(grep -m1 -oP '"version": "\K[^"]+' "$APP/app/node_modules/openclaw/package.json") / node $(cd / && runuser -u agent -- "$APP/node/bin/node" --version)"
}

do_secrets() {
    say "== secrets (nothing is printed)"
    install -d -o agent -g agent -m 700 "${SECRETS%/*}" || return 1
    /usr/bin/python3 -I - "$SECRETS" "$(cat "$EV/archive_path.txt")" <<'PY' || return 1
import json, os, pwd, re, secrets, subprocess, sys, urllib.request
target, archive = sys.argv[1:3]
have = dict(re.findall(r"^(\w+)=(.*)$", open(target).read(), re.M)) if os.path.exists(target) else {}
token = have.get("DISCORD_BOT_TOKEN")
if not token:
    raw = subprocess.run(["tar", "-I", "zstd", "-xOf", archive, ".openclaw/openclaw.json"], capture_output=True, check=True).stdout
    token = json.loads(raw)["channels"]["discord"]["token"]
if not re.fullmatch(r"[A-Za-z0-9._-]{50,120}", token):
    sys.exit("the bot token in the archive does not look like a Discord token")
request = urllib.request.Request("https://discord.com/api/v10/oauth2/applications/@me",
                                 headers={"Authorization": "Bot " + token, "User-Agent": "DiscordBot (local, 1.0)"})
try:
    app = json.load(urllib.request.urlopen(request, timeout=20))
except Exception as exc:
    sys.exit(f"Discord rejected the bot token: {type(exc).__name__} {getattr(exc, 'code', '')}")
if app.get("id") != "1501249926238048296":
    sys.exit("the token belongs to a different bot")
gateway = have.get("OPENCLAW_GATEWAY_TOKEN") or secrets.token_hex(32)
agent = pwd.getpwnam("agent")
fd = os.open(target + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
os.write(fd, f"DISCORD_BOT_TOKEN={token}\nOPENCLAW_GATEWAY_TOKEN={gateway}\n".encode())
os.fchown(fd, agent.pw_uid, agent.pw_gid)
os.close(fd)
os.replace(target + ".new", target)
print("secrets file ready (bot verified:", app.get("name"), ")")
PY
    stat -c '%U:%G %a %n' "$SECRETS"
}

do_network() {
    say "== network guard"
    local gid new=/etc/nftables.d/agent-guard.nft.new
    gid=$(getent group openclaw | cut -d: -f3)
    install -d -m 700 "$BAK" || return 1
    [ -f "$BAK/agent-guard.nft" ] || cp -p /etc/nftables.d/agent-guard.nft "$BAK/agent-guard.nft" || return 1
    [ -f "$BAK/agent-netguard.service" ] || cp -p /etc/systemd/system/agent-netguard.service "$BAK/agent-netguard.service" || return 1
    sed "s/@OPENCLAW_GID@/$gid/g" "$F/agent-guard.nft" > "$new" || return 1
    nft -c -f "$new" || { rm -f "$new"; fail "new rules do not load; nothing changed"; return 1; }
    install -o root -g root -m 755 "$F/agent-netguard-lan6" "$LIBEXEC/agent-netguard-lan6" || return 1
    install -o root -g root -m 644 "$new" /etc/nftables.d/agent-guard.nft && rm -f "$new"
    install -o root -g root -m 644 "$F/agent-netguard.service" /etc/systemd/system/agent-netguard.service || return 1
    systemctl daemon-reload
    if ! systemctl restart agent-netguard.service || ! nft list table inet agent_guard | grep -q "openclaw: nothing else local"; then
        say "new guard failed, restoring the previous one"
        cp "$BAK/agent-guard.nft" /etc/nftables.d/agent-guard.nft; cp "$BAK/agent-netguard.service" /etc/systemd/system/agent-netguard.service
        systemctl daemon-reload; systemctl restart agent-netguard.service
        return 1
    fi
    systemctl enable agent-netguard.service 2>/dev/null
    journalctl -u agent-netguard.service -n 3 --no-pager | grep -o "onlink6:.*" | tail -1
}

do_services() {
    say "== wrapper, services, sudo rules"
    install -d -m 755 "$LIBEXEC"
    install -o root -g root -m 755 "$F/openclaw-sandbox" "$LIBEXEC/openclaw-sandbox" || return 1
    install -o root -g root -m 755 "$F/openclaw-audit" "$LIBEXEC/openclaw-audit" || return 1
    install -o root -g root -m 755 "$F/openclaw-isolation-check" "$LIBEXEC/openclaw-isolation-check" || return 1
    install -o root -g root -m 644 "$F/openclaw-gateway.service" /etc/systemd/system/openclaw-gateway.service || return 1
    install -o root -g root -m 644 "$F/openclaw-audit.service" /etc/systemd/system/openclaw-audit.service || return 1
    visudo -cf "$F/sudoers-openclaw" >/dev/null || { fail "sudoers file invalid"; return 1; }
    install -o root -g root -m 440 "$F/sudoers-openclaw" /etc/sudoers.d/openclaw || return 1
    systemctl daemon-reload
    [ -f /var/lib/openclaw-audit/offsets.json ] || /usr/bin/python3 -I "$LIBEXEC/openclaw-audit" --skip || return 1
    systemctl enable openclaw-audit.service openclaw-gateway.service 2>/dev/null
    systemctl restart openclaw-audit.service openclaw-gateway.service || return 1
}

do_check() {
    say "== checks"
    local i rc=0
    for i in $(seq 1 90); do ss -ltn | grep -q '127.0.0.1:18789 ' && break; sleep 2; done
    say "gateway: $(systemctl is-active openclaw-gateway)  audit: $(systemctl is-active openclaw-audit)  enabled: $(systemctl is-enabled openclaw-gateway)"
    systemctl show openclaw-gateway -p User -p Group -p Slice -p Restart -p NRestarts
    echo "--- listeners on 18789 and by user agent"
    ss -ltnpe | grep -E ":18789 |uid:$(id -u agent) " | sed 's/users:.*pid=/pid=/' | tee "$EV/o1_listeners.txt"
    grep -q '127.0.0.1:18789 ' "$EV/o1_listeners.txt" || { fail "not listening on 127.0.0.1:18789"; rc=1; }
    if grep -qE '(0\.0\.0\.0|\*|\[::\]):18789' "$EV/o1_listeners.txt"; then fail "listening on all addresses"; rc=1; fi
    echo "--- gateway token"
    /usr/bin/python3 -I "$M/ws_probe.py" | tee "$EV/o1_ws_probe.log"
    grep -q '^both refused: True' "$EV/o1_ws_probe.log" || { fail "the gateway accepted a client without a valid token"; rc=1; }
    echo "--- isolation (inside the sandbox)"
    in_sandbox /usr/bin/python3 -I /usr/local/libexec/openclaw-isolation-check | tee "$EV/o2_isolation.txt"
    grep -q '^FAIL' "$EV/o2_isolation.txt" && { fail "isolation check has failures"; rc=1; }
    grep -q '^== ' "$EV/o2_isolation.txt" || { fail "isolation check did not finish"; rc=1; }
    nft list table inet agent_guard > "$EV/o2_nft.txt"
    echo "--- gateway log (last lines)"
    journalctl -u openclaw-gateway -n 25 --no-pager -o cat | sed -E 's/[A-Za-z0-9_-]{23,}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}/***/g' | tail -25 | cut -c1-200
    return $rc
}

do_harden() {
    say "== other sandboxes must not see the secrets (agent-exec)"
    install -d -m 700 "$BAK" || return 1
    [ -f "$BAK/agent-exec" ] || cp -p /usr/local/sbin/agent-exec "$BAK/agent-exec" || return 1
    bash -n "$F/agent-exec" || return 1
    install -o root -g root -m 755 "$F/agent-exec" /usr/local/sbin/agent-exec || return 1
    install -o justin -g justin -m 755 "$F/agent-exec" /mnt/c/ai_tools/agent/agent-exec
    local run=(systemd-run --quiet --pipe --wait --collect --uid=justin --gid=justin -- /home/justin/.local/bin/agent-run --level R --)
    "${run[@]}" /bin/true >/dev/null 2>&1 || { fail "agent-run does not work after the change"; return 1; }
    if "${run[@]}" /bin/cat "$SECRETS" >/dev/null 2>&1; then
        fail "an agent-run sandbox can still read the secrets"; return 1
    fi
    say "agent-run sandbox cannot read the secrets"
}

do_plugin() {
    say "== delivery plugin (loaded from the workspace; the CLI installer cannot run next to a live gateway)"
    install -d -o root -g root -m 755 "$LIBEXEC/openclaw-plugins/m13-delivery" || return 1
    install -o root -g root -m 644 "$F/m13-delivery/index.js" "$F/m13-delivery/package.json" "$F/m13-delivery/openclaw.plugin.json" "$LIBEXEC/openclaw-plugins/m13-delivery/" || return 1
    # root-owned files look like uid 65534 inside the sandbox and the plugin loader refuses them: copy as agent
    runuser -u agent -- /bin/bash -c "umask 027; mkdir -p '$WORK/openclaw/plugins'; rm -rf '$WORK/openclaw/plugins/m13-delivery'; cp -r '$F/m13-delivery' '$WORK/openclaw/plugins/'" || return 1
    in_sandbox /usr/bin/python3 - <<'PY' || return 1
import json, shutil
p = "/work/openclaw/state/openclaw.json"; shutil.copy2(p, p + ".bak.m13_5")
c = json.load(open(p)); pl = c.setdefault("plugins", {})
paths = pl.setdefault("load", {}).setdefault("paths", [])
if "/work/openclaw/plugins/m13-delivery" not in paths: paths.append("/work/openclaw/plugins/m13-delivery")
pl.setdefault("entries", {})["m13-delivery"] = {"enabled": True, "hooks": {"allowConversationAccess": True}}
json.dump(c, open(p, "w"), indent=2); print("plugin entry written")
PY
    sleep 5
    journalctl -u openclaw-gateway --since "-1 min" --no-pager -o cat | grep -E "Plugin replacement applied: m13-delivery" | tail -1 | cut -c1-120
}

do_harden() {
    say "== other sandboxes must not see the secrets (agent-exec)"
    install -d -m 700 "$BAK" || return 1
    [ -f "$BAK/agent-exec" ] || cp -p /usr/local/sbin/agent-exec "$BAK/agent-exec" || return 1
    bash -n "$F/agent-exec" || return 1
    install -o root -g root -m 755 "$F/agent-exec" /usr/local/sbin/agent-exec || return 1
    install -o justin -g justin -m 755 "$F/agent-exec" /mnt/c/ai_tools/agent/agent-exec
    local run=(systemd-run --quiet --pipe --wait --collect --uid=justin --gid=justin -- /home/justin/.local/bin/agent-run --level R --)
    "${run[@]}" /bin/true >/dev/null 2>&1 || { fail "agent-run does not work after the change"; return 1; }
    if "${run[@]}" /bin/cat "$SECRETS" >/dev/null 2>&1; then
        fail "an agent-run sandbox can still read the secrets"; return 1
    fi
    say "agent-run sandbox cannot read the secrets"
}

do_plugin() {
    say "== delivery plugin (the gateway is stopped while its configuration changes)"
    local src=$LIBEXEC/openclaw-plugins/m13-delivery i
    install -d -o root -g root -m 755 "$LIBEXEC/openclaw-plugins" "$src" || return 1
    install -o root -g root -m 644 "$F/m13-delivery/index.js" "$F/m13-delivery/package.json" "$F/m13-delivery/openclaw.plugin.json" "$src/" || return 1
    systemctl stop openclaw-gateway.service || return 1
    local ok=1
    for i in 1 2 3 4 5 6; do
        if in_sandbox /bin/bash -c 'cd /work/openclaw; o="node app/node_modules/openclaw/openclaw.mjs"
                $o plugins install /usr/local/libexec/openclaw-plugins/m13-delivery --force --accept-capabilities \
                && $o config set plugins.entries.m13-delivery "{\"enabled\":true,\"hooks\":{\"allowConversationAccess\":true}}" --strict-json \
                && $o config validate && $o plugins inspect m13-delivery --runtime' > "$EV/plugin_install.log" 2>&1; then ok=0; break; fi
        say "waiting for the stopped gateway to release its state ($i)"; sleep 15
    done
    systemctl start openclaw-gateway.service || return 1
    chown justin:justin "$EV/plugin_install.log"
    grep -E "Installed plugin|Config valid|before_agent_finalize|reply_payload_sending|rror" "$EV/plugin_install.log" | head -8
    [ $ok = 0 ] && grep -q before_agent_finalize "$EV/plugin_install.log" || { fail "plugin not installed, see $EV/plugin_install.log"; return 1; }
}

do_undo() {
    say "== undo"
    systemctl disable --now openclaw-gateway.service openclaw-audit.service 2>/dev/null
    rm -f /etc/systemd/system/openclaw-gateway.service /etc/systemd/system/openclaw-audit.service /etc/sudoers.d/openclaw \
          "$LIBEXEC/openclaw-sandbox" "$LIBEXEC/openclaw-audit" "$LIBEXEC/openclaw-isolation-check"
    if [ -f "$BAK/agent-guard.nft" ]; then
        cp "$BAK/agent-guard.nft" /etc/nftables.d/agent-guard.nft
        cp "$BAK/agent-netguard.service" /etc/systemd/system/agent-netguard.service
        rm -f "$LIBEXEC/agent-netguard-lan6"
    fi
    [ -f "$BAK/agent-exec" ] && install -o root -g root -m 755 "$BAK/agent-exec" /usr/local/sbin/agent-exec
    systemctl daemon-reload
    systemctl restart agent-netguard.service
    say "kept: $APP, $SECRETS, $WORK/openclaw, audit files, group openclaw"
    say "netguard: $(systemctl is-active agent-netguard.service)"
}

rc=0
case "${1:-install}" in
    install) do_files && do_secrets && do_network && do_harden && do_services && do_plugin && do_check || rc=1 ;;
    plugin)  do_plugin && do_check || rc=1 ;;
    harden)  do_harden || rc=1 ;;
    check)   do_check || rc=1 ;;
    undo)    do_undo || rc=1 ;;
    *)       echo "用法: $0 [install|check|undo]"; exit 2 ;;
esac
chown justin:justin "$RUNLOG" "$EV"/o1_*.txt "$EV"/o2_*.txt 2>/dev/null
printf '\n== 結果: %s\n記錄檔: %s\n' "$([ $rc = 0 ] && echo OK || echo FAIL)" "$RUNLOG"
exit $rc
