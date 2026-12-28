"""Deploy the cross-venue L2 recorder to the HP (user openclaw) from the Dell. Idempotent.
Read-only by construction: Kalshi READ key only (asserted), no order code, no order heartbeat."""
import base64
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CC = Path.home() / "OneDrive/Desktop/Claude Code"
sys.path.insert(0, str(CC / "Misc/hp-linux-laptop/settings-reference/scripts"))
import ocsudo  # noqa: E402

APP = "/srv/polymarket/xvenue-recorder"
DM = "/srv/polymarket/PolyMarket_Bot/_DataMetricPulls"
DATA = DM + "/l2_history/xvenue"
UNITS = "/home/openclaw/.config/systemd/user"
ENV = "/home/openclaw/.xvenue.env"
KEYDIR = "/home/openclaw/.kalshi"
PEM = KEYDIR + "/xvenue-readonly.pem"
PY = APP + "/venv/bin/python"
LOGS = "/srv/polymarket/logs"
FOLDER_ID = "pm-xvenue-l2"
DELL_PATH = CC / "Personal/PolyMarket_Bot/_DataMetricPulls/l2_history/xvenue"
READ_KEY_ID = "30aa072b-a071-4ccd-a827-2b19e2b37c02"
FILES = ["xv_common.py", "xv_discover.py", "xv_recorder.py", "xv_ops.py", "match_v2.py", "xv_watch.py", "xv_gaps.py",
         "xv_copybot.py", "xv_autofix.py",
         "xv_copypaper.py", "xv_copyreport.py", "random_arm_wallets.json", "xv_chainwatch.py"]
PKGS = "pyarrow duckdb websockets cryptography orjson numpy scipy scikit-learn google-auth google-api-python-client certifi"
INSTANCES = ["kalshi", "poly0", "poly1", "poly2", "poly3"]
DAEMONS = ["xvenue-gaps.service", "xvenue-copybot.service", "xvenue-copypaper.service", "xvenue-chainwatch.service"]
RETAIN_GB = os.environ.get("XV_RETAIN_GB", "60")
DRIVE_ID = "0AKNFhtsCTTZMUk9PVA"
DRIVE_SA = "/home/openclaw/.config/xvenue/drive-sa.json"
CLAUDE_TOKEN = "/home/openclaw/.config/xvenue/claude-oauth-token"
POLY_ENV = "/home/openclaw/.polymarket.env"
JAXON_BOT_ID = "B0B7071EAAG"

ENVS = (f"EnvironmentFile=/home/openclaw/.polymarket.env\nEnvironmentFile={ENV}\n"
        f"Environment=XV_APP={APP} XV_DATA={DATA} PYTHONUNBUFFERED=1\nWorkingDirectory={APP}/code\nUMask=0027\n")


def oneshot(desc, cmd, mem, log, timeout):
    return f"""[Unit]
Description={desc}
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
{ENVS}ExecStart={PY} {APP}/code/{cmd}
Nice=10
MemoryMax={mem}
OOMPolicy=continue
TimeoutStartSec={timeout}
StandardOutput=append:{LOGS}/{log}.log
StandardError=append:{LOGS}/{log}.log
"""


def timer(desc, cal):
    return f"""[Unit]
Description={desc}

[Timer]
OnCalendar={cal}
Persistent=true
AccuracySec=30s

[Install]
WantedBy=timers.target
"""


RECORDER = f"""[Unit]
Description=Cross-venue L2 recorder %i (Kalshi + Polymarket public books and trades, read-only)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
{ENVS}ExecStart={PY} {APP}/code/xv_recorder.py %i
Restart=always
RestartSec=20
Nice=5
MemoryMax=1G
OOMPolicy=continue
TimeoutStopSec=90
StandardOutput=append:{LOGS}/xvenue-recorder-%i.log
StandardError=append:{LOGS}/xvenue-recorder-%i.log

[Install]
WantedBy=default.target
"""



def daemon(desc, cmd, log):
    return f"""[Unit]
Description={desc}
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
{ENVS}ExecStart={PY} {APP}/code/{cmd}
Restart=always
RestartSec=30
Nice=5
MemoryMax=512M
OOMPolicy=continue
StandardOutput=append:{LOGS}/{log}.log
StandardError=append:{LOGS}/{log}.log

[Install]
WantedBy=default.target
"""


UNIT_FILES = {
    "xvenue-recorder@.service": RECORDER,
    "xvenue-gaps.service": daemon("Cross-venue Tier 1 price-gap scanner (read-only pings, no orders)", "xv_gaps.py",
                                  "xvenue-gaps"),
    "xvenue-copybot.service": daemon("Copybot wallet fill + book recorder (read-only)", "xv_copybot.py", "xvenue-copybot"),
    "xvenue-copypaper.service": daemon("Copybot forward paper test (simulation only, no orders, no keys)", "xv_copypaper.py",
                                       "xvenue-copypaper"),
    "xvenue-chainwatch.service": daemon("Copybot chain fill listener (read-only public node, no keys)", "xv_chainwatch.py",
                                        "xvenue-chainwatch"),
    "xvenue-autofix.service": oneshot("xvenue guarded auto-fix agent (restarts + diagnosis, no code edits)",
                                      "xv_autofix.py", "2G", "xvenue-autofix", "45min"),
    "xvenue-autofix-drill.service": oneshot("xvenue auto-fix guard canary drill", "xv_autofix.py --drill", "2G",
                                            "xvenue-autofix", "30min"),
    "xvenue-autofix-auth.service": oneshot("xvenue auto-fix Claude login check (pings only on failure)",
                                           "xv_autofix.py --authcheck", "1G", "xvenue-autofix", "10min"),
    "xvenue-autofix-auth.timer": timer("xvenue auto-fix Claude login check daily 13:15 UTC", "*-*-* 13:15:00 UTC"),
    "xvenue-discover-hourly.service": oneshot("Cross-venue recorder discovery (pairs, universe, metadata)",
                                              "xv_discover.py", "4G", "xvenue-discover", "50min"),
    "xvenue-discover-hourly.timer": timer("Cross-venue recorder discovery hourly", "*-*-* *:02:00"),
    "xvenue-merge-hourly.service": oneshot("Cross-venue recorder merge + dedupe + retention", "xv_ops.py merge",
                                           "3G", "xvenue-merge", "55min"),
    "xvenue-merge-hourly.timer": timer("Cross-venue recorder merge hourly", "*-*-* *:08:00"),
    "xvenue-check-5min.service": oneshot("Cross-venue recorder outcome check (zero rows, stale, backlog)",
                                         "xv_ops.py check", "512M", "xvenue-check", "5min"),
    "xvenue-check-5min.timer": timer("Cross-venue recorder outcome check every 5 minutes", "*:0/5"),
    "xvenue-offload.service": oneshot("Cross-venue recorder Drive offload (md5 verify, day manifest)", "xv_ops.py offload",
                                      "1G", "xvenue-offload", "5h"),
    "xvenue-offload.timer": timer("Cross-venue recorder Drive offload 09:40/15:40/21:40 UTC", "*-*-* 09/6:40:00 UTC"),
}


def env_value(path, key):
    for line in open(path, encoding="utf-8", errors="ignore"):
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit(f"{key} missing in {path}")


def put(path, data, mode):
    b64 = base64.b64encode(data.encode()).decode()
    return f"printf %s '{b64}' | base64 -d > '{path}.tmp' && chmod {mode} '{path}.tmp' && mv '{path}.tmp' '{path}'\n"


def run(script, as_openclaw=True):
    rc, out = ocsudo.run(script, as_openclaw=as_openclaw)
    print(out.strip())
    if rc:
        raise SystemExit(f"remote step failed rc={rc}")


def dell_api(path, payload=None):
    cfg = open(os.path.expandvars(r"%LOCALAPPDATA%\Syncthing\config.xml"), encoding="utf-8").read()
    key = re.search(r"<apikey>([^<]+)</apikey>", cfg).group(1)
    req = urllib.request.Request(f"http://127.0.0.1:8384{path}", headers={"X-API-Key": key, "Content-Type": "application/json"},
                                 data=json.dumps(payload).encode() if payload is not None else None,
                                 method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(req, timeout=20) as r:
        body = r.read()
        return json.loads(body) if body else None


def read_key():
    shared = os.path.expanduser("~/.credentials/shared.env")
    kid, kpath = env_value(shared, "KALSHI_API_KEY_ID"), os.path.expanduser(env_value(shared, "KALSHI_PRIVATE_KEY_PATH"))
    if kid != READ_KEY_ID or kid == env_value(shared, "KALSHI_TRADE_API_KEY_ID"):
        raise SystemExit("KALSHI_API_KEY_ID is not the read-only key: refusing to deploy")
    if Path(kpath).resolve() == Path(os.path.expanduser(env_value(shared, "KALSHI_TRADE_PRIVATE_KEY_PATH"))).resolve():
        raise SystemExit("KALSHI_PRIVATE_KEY_PATH is the trade key: refusing to deploy")
    env = (f"KALSHI_API_KEY_ID={kid}\nKALSHI_PRIVATE_KEY_PATH={PEM}\nXV_RETAIN_GB={RETAIN_GB}\nXV_DRIVE_ID={DRIVE_ID}\nXV_DRIVE_SA={DRIVE_SA}\n"
           + "".join(f"{k}={env_value(shared, k)}\n" for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")))
    return env, Path(kpath).read_text(encoding="utf-8")


def sandbox_deps():
    rc, out = ocsudo.run_root("command -v socat >/dev/null && command -v bwrap >/dev/null && echo 'sandbox deps ok' || "
                              "DEBIAN_FRONTEND=noninteractive apt-get install -y -q socat bubblewrap")
    print(out.strip())
    if rc:
        raise SystemExit(f"sandbox deps step failed rc={rc}")


def hp(env, pem, restart):
    files = "".join(put(f"{APP}/code/{f}", (HERE / f).read_text(encoding="utf-8"), "640") for f in FILES)
    units = "".join(put(f"{UNITS}/{n}", body, "644") for n, body in UNIT_FILES.items())
    inst = " ".join([f"xvenue-recorder@{i}.service" for i in INSTANCES] + DAEMONS)
    timers = ("xvenue-discover-hourly.timer xvenue-merge-hourly.timer xvenue-check-5min.timer xvenue-offload.timer "
              "xvenue-autofix-auth.timer")
    kick = (f"systemctl --user start xvenue-discover-hourly.service\ntail -3 {LOGS}/xvenue-discover.log\n"
            f"systemctl --user restart {inst}\n") if restart else ""
    run(f"""set -e
mkdir -p {APP}/code {APP}/state {APP}/stage {APP}/work {DATA}/.stfolder {UNITS} {LOGS}
install -d -m 700 {KEYDIR}
[ -s {DRIVE_SA} ] || {{ echo "Drive SA key missing at {DRIVE_SA}"; exit 1; }}
{files}{units}{put(PEM, pem, '600')}{put(ENV, env, '600')}{put(DATA + '/.stignore', '*.tmp' + chr(10) + '.*.corrupt' + chr(10), '640')}{put(DATA + '/.gitignore', '*' + chr(10), '640')}
[ -x {PY} ] || python3 -m venv {APP}/venv
{PY} -m pip install -q --disable-pip-version-check {PKGS}
{PY} -c "import pyarrow, duckdb, websockets, cryptography, orjson, sklearn, googleapiclient, google.oauth2; print('venv ok', pyarrow.__version__, duckdb.__version__, websockets.__version__)"
setfacl -m u:udt123:x /srv/polymarket /srv/polymarket/PolyMarket_Bot {DM} {DM}/l2_history
setfacl -R -m u:udt123:rX {DATA}
setfacl -R -d -m u:udt123:rX {DATA}
export XDG_RUNTIME_DIR=/run/user/$(id -u)
systemctl --user daemon-reload
{kick}systemctl --user enable {inst} {timers}
systemctl --user start {inst} {timers}
sleep 20
systemctl --user is-active {inst} {timers}
""")


def syncthing():
    dell_id = dell_api("/rest/system/status")["myID"]
    run(f"""python3 - <<'EOF'
import json, re, urllib.request
key = re.search(r"<apikey>([^<]+)</apikey>", open("/home/udt123/.local/state/syncthing/config.xml").read()).group(1)
def api(path, payload=None, method="GET"):
    req = urllib.request.Request("http://127.0.0.1:8384" + path, method=method, headers={{"X-API-Key": key, "Content-Type": "application/json"}},
                                 data=json.dumps(payload).encode() if payload is not None else None)
    with urllib.request.urlopen(req, timeout=20) as r:
        b = r.read(); return json.loads(b) if b else None
me = api("/rest/system/status")["myID"]
if "{FOLDER_ID}" in [f["id"] for f in api("/rest/config/folders")]:
    print("hp folder exists")
else:
    api("/rest/config/folders", {{"id": "{FOLDER_ID}", "label": "Cross-venue L2 (Kalshi + Polymarket)", "path": "{DATA}",
        "type": "sendonly", "devices": [{{"deviceID": me}}, {{"deviceID": "{dell_id}"}}], "rescanIntervalS": 3600,
        "fsWatcherEnabled": True}}, "POST")
    print("hp folder added")
api("/rest/db/scan?folder={FOLDER_ID}", method="POST")
EOF
""", as_openclaw=False)
    folders = dell_api("/rest/config/folders")
    if FOLDER_ID in [f["id"] for f in folders]:
        print("dell folder exists")
        return
    for f in folders:
        p = Path(f["path"]).resolve()
        if p == DELL_PATH or p in DELL_PATH.parents or DELL_PATH in p.parents:
            raise SystemExit(f"Dell Syncthing folder {f['id']} overlaps {DELL_PATH}")
    hp_id = [d["deviceID"] for d in next(f for f in folders if f["id"] == "pm-recordings")["devices"] if d["deviceID"] != dell_id][0]
    DELL_PATH.mkdir(parents=True, exist_ok=True)
    dell_api("/rest/config/folders", {"id": FOLDER_ID, "label": "Cross-venue L2 (Kalshi + Polymarket)", "path": str(DELL_PATH),
                                      "type": "receiveonly", "devices": [{"deviceID": dell_id}, {"deviceID": hp_id}],
                                      "rescanIntervalS": 3600, "fsWatcherEnabled": True})
    print("dell folder added", DELL_PATH)


def claude_token():
    import subprocess
    input("Copy the whole sk-ant-oat token (both lines), then press Enter here: ")
    ps = ["powershell", "-NoProfile", "-Command"]
    clip = subprocess.run(ps + ["Get-Clipboard -Raw"], capture_output=True, text=True).stdout
    subprocess.run(ps + ["Set-Clipboard -Value ' '"])
    tok = re.sub(r"\s+", "", clip or "")
    if not re.fullmatch(r"sk-ant-oat[\w-]{20,}", tok):
        raise SystemExit("clipboard does not hold a claude setup-token value; nothing written")
    print(f"token read from clipboard ({len(tok)} chars), clipboard cleared")
    run("mkdir -p /home/openclaw/.config/xvenue && chmod 700 /home/openclaw/.config/xvenue\n" + put(CLAUDE_TOKEN, tok + "\n", "600")
        + f"export XDG_RUNTIME_DIR=/run/user/$(id -u)\nsystemctl --user start xvenue-autofix-drill.service\ncat {APP}/state/drill.json\n")


def slack_api(tok, method, payload):
    req = urllib.request.Request(f"https://slack.com/api/{method}", data=json.dumps(payload).encode(),
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def slack_token():
    import getpass
    tok = getpass.getpass("Paste the PolyBot 'Bot User OAuth Token' (xoxb-..., hidden): ").strip()
    if not re.fullmatch(r"xoxb-[\w-]{20,}", tok):
        raise SystemExit("not a Slack bot token; nothing written")
    me = slack_api(tok, "auth.test", {})
    if not me.get("ok") or not me.get("bot_id") or me["bot_id"] == JAXON_BOT_ID:
        raise SystemExit(f"token rejected ({me.get('error') or 'not a bot, or the jaXon marketing bot'}); nothing written")
    print(f"token ok: bot {me.get('user')} in {me.get('team')}")
    shared = os.path.expanduser("~/.credentials/shared.env")
    s = open(shared, encoding="utf-8", newline="").read()
    nl, line = "\r\n" if "\r\n" in s else "\n", f"POLYMARKET_SLACK_BOT_TOKEN={tok}"
    s, n = re.subn(r"(?m)^POLYMARKET_SLACK_BOT_TOKEN=[^\r\n]*", lambda _: line, s)
    if not n:
        s += ("" if s.endswith("\n") or not s else nl) + line + nl
    with open(shared + ".tmp", "w", encoding="utf-8", newline="") as f:
        f.write(s)
    os.replace(shared + ".tmp", shared)
    print("shared.env: POLYMARKET_SLACK_BOT_TOKEN set")
    b64 = base64.b64encode(f"SLACK_BOT_TOKEN={tok}\n".encode()).decode()
    run(f"set -e\numask 077\n{{ grep -v '^SLACK_BOT_TOKEN=' {POLY_ENV}; printf %s '{b64}' | base64 -d; }} > {POLY_ENV}.tmp\n"
        f"chmod 600 {POLY_ENV}.tmp && mv {POLY_ENV}.tmp {POLY_ENV}\n"
        f"export XDG_RUNTIME_DIR=/run/user/$(id -u)\nsystemctl --user restart {' '.join(DAEMONS)}\n"
        f"set -a; . {POLY_ENV}; set +a; cd {APP}/code\n"
        f"{PY} -c 'from xv_common import slack; print(\"test DM delivered=\" + str(slack(\":white_check_mark: PolyBot connected. All Polymarket and Kalshi alerts from the HP Laptop now come from this bot.\")).lower())'\n")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if "--claude-token" in sys.argv:
        return claude_token()
    if "--slack-token" in sys.argv:
        return slack_token()
    env, pem = read_key()
    if "--sync-only" not in sys.argv:
        sandbox_deps()
        hp(env, pem, "--no-restart" not in sys.argv)
    syncthing()


if __name__ == "__main__":
    main()
