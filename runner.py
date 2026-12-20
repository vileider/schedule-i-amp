"""Private LAN lab runner. Only the S1DS game directory is mounted into Docker."""
import hashlib
import ipaddress
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import signal
import threading
import tomllib

# ifBars S1DS 1.1.7, Linux AMD64
IMAGE = "ghcr.io/ifbars/s1dedicatedservers@sha256:4451d586a14ea20d9f978ea5afea3c9f103e041c9f274e64120649df4902e5b2"
DOCKER = "/usr/bin/docker"
ROOT = Path(__file__).resolve().parent
GAME = ROOT / "game"
REQUIRED = ("Schedule I.exe", "UnityPlayer.dll", "GameAssembly.dll",
            "baselib.dll", "Schedule I_Data/globalgamemanagers")
# Forward stdin to Wine and mirror the current log in AMP. No user input in this script.
BOOT = r"""
set -eu
umask 002
export STEAMWORKS_REDIST_DIR=/home/steam/game/.steamworks
exec 3<&0
sed -e '/^    --steam-gs-anonymous$/a\    --stdio-console' \
    -e 's/^    --messaging-backend steam_networking_sockets$/    --messaging-backend fishnet_rpc/' \
    -e '/^wine /s/ \&$/ <\&3 \&/' /home/steam/run.sh >/tmp/amp-s1ds.sh
tail -n0 -F /home/steam/game/MelonLoader/Latest.log 2>/dev/null &
exec /bin/bash /tmp/amp-s1ds.sh
"""


def safe_path(folder):
    if folder.resolve() != folder:
        raise ValueError("No links permitted in runtime paths")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def copy_files(folder, dest, mods=False):
    safe_path(folder)
    if not folder.is_dir():
        raise ValueError("Missing private staging directory")
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        safe_path(path)
        if path.is_dir():
            continue
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("Unsupported staged file")
        if mods:
            if len(rel.parts) != 1 or not re.fullmatch(r"[A-Za-z0-9_.-]+\.dll", rel.name):
                raise ValueError("Only server mod DLLs accepted")
        elif rel.parts[0] not in (*REQUIRED[:4], "UnityCrashHandler64.exe", "Schedule I_Data"):
            raise ValueError("Only the original IL2CPP game files are accepted")
        target = dest / rel
        safe_path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if mods and target.exists() and digest(path) == digest(target):
            continue
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            with path.open("rb") as src:
                shutil.copyfileobj(src, tmp, 1024*1024)
        os.chmod(tmp.name, 0o660)
        os.replace(tmp.name, target)
        if mods:
            print("Installed", rel, digest(target))


def import_stage(key):
    if not re.fullmatch("[a-zA-Z0-9]{8,32}", key):
        raise ValueError("Invalid import ID")
    stage = Path("/var/tmp") / ("hyland-test." + key)
    safe_path(stage)
    if stage.stat().st_mode & 0o027 or not (stage / "READY").is_file():
        raise ValueError("Private import not ready or permissions too broad")
    if not (GAME / REQUIRED[0]).exists():
        if GAME.exists() and any(GAME.iterdir()):
            raise ValueError("Refusing to overwrite a partial game installation")
        print("Importing local IL2CPP game into this instance")
        with tempfile.TemporaryDirectory(dir=ROOT) as td:
            temp = Path(td) / "game"
            temp.mkdir(mode=0o770)
            copy_files(stage / "game", temp)
            verify_game(temp)
            os.replace(temp, GAME)
    if (stage / "mods").is_dir():
        copy_files(stage / "mods", GAME / "Mods", mods=True)


def verify_game(folder):
    for item in REQUIRED:
        path = folder / item
        safe_path(path)
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"Missing {item}. Upload the Windows IL2CPP install to game/ first.")


def configure(port, query):
    user = GAME / "UserData"
    settings = user / "server_config.toml"
    safe_path(settings)
    user.mkdir(mode=0o770, exist_ok=True)
    if not settings.exists():
        with settings.open("x", encoding="utf-8") as out:
            out.write(f"""[server]
serverName = 'Hyland Private'
maxPlayers = 8
serverPort = {port}

[publicListing]
publicListingEnabled = false

[authentication]
authProvider = 'SteamGameServer'
steamGameServerLogOnAnonymous = true
steamGameServerQueryPort = {query}

[messaging]
messagingBackend = 'FishNetRpc'
""")
    cfg = tomllib.loads(settings.read_text(encoding="utf-8-sig"))
    if cfg["server"]["serverPort"] != port or cfg["authentication"]["steamGameServerQueryPort"] != query:
        raise ValueError("Update serverPort and steamGameServerQueryPort in server_config.toml to match AMP")
    if cfg.get("publicListing", {}).get("publicListingEnabled", False):
        raise ValueError("This template is for private tests only")


def bindings(key, port, status, query, staging=Path("/var/tmp")):
    hosts = ["127.0.0.1"]
    if key:
        if not re.fullmatch("[a-zA-Z0-9]{8,32}", key):
            raise ValueError("Invalid import ID")
        path = staging / ("hyland-test." + key) / "lan-ip"
        safe_path(path)
        if path.is_file():
            ip = ipaddress.IPv4Address(path.read_text(encoding="ascii").strip())
            if not any(ip in ipaddress.ip_network(net) for net in ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12")):
                raise ValueError("LAN binding requires a private IPv4 host address")
            hosts.append(str(ip))
    print(f"S1DS 1.1.7 | IL2CPP | bind {', '.join(hosts)} | UDP {port}/{query}, TCP {status}", flush=True)
    return [v for host in hosts for mapping in
            (f"{port}:{port}/udp", f"{status}:{port}/tcp", f"{query}:{query}/udp")
            for v in ("-p", f"{host}:{mapping}")]


def supervise(args):
    """Keep ownership of the docker CLI and pass AMP stop requests to the game."""
    stop = GAME / "UserData" / "amp-shutdown.request"
    safe_path(stop)
    stop.unlink(missing_ok=True)
    child = subprocess.Popen(args, stdin=subprocess.PIPE)
    requested = threading.Event()

    def shutdown(*_):
        if not requested.is_set():
            requested.set()
            print("AMP requested S1DS shutdown", flush=True)
            with stop.open("x") as flag:
                flag.write("shutdown")
            try:
                child.stdin.write(b"shutdown\r\n")
                child.stdin.flush()
            except BrokenPipeError:
                pass

    def forward():
        for line in sys.stdin:
            if line.strip().lower() in ("stop", "shutdown"):
                shutdown()
            else:
                child.stdin.write(line.rstrip().encode("utf8") + b"\r\n")
                child.stdin.flush()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    threading.Thread(target=forward, daemon=True).start()
    code = child.wait()
    stop.unlink(missing_ok=True)
    raise SystemExit(code)


def run(port, status, query):
    if not all(1024 <= n <= 65535 for n in (port, status, query)) or port == query:
        raise ValueError("Invalid game, status or query ports")
    os.umask(0o007)
    safe_path(GAME)
    key = os.environ.get("S1_IMPORT", "").strip()
    if key:
        import_stage(key)
    verify_game(GAME)
    for folder in (GAME, GAME / "Mods", GAME / "UserData"):
        safe_path(folder)
        folder.mkdir(mode=0o770, exist_ok=True)
        if folder.stat().st_uid == os.getuid():
            folder.chmod(0o2770)
    configure(port, query)
    args = [DOCKER, "run", "--rm", "--init", "-i", "--pull=missing",
            "--name", "s1ds-" + hashlib.sha256(str(ROOT).encode()).hexdigest()[:12],
            "--security-opt=no-new-privileges", "--cap-drop=ALL",
            "--memory=9g", "--cpus=4", "--group-add", str(GAME.stat().st_gid),
            "--stop-timeout=60", "-e", "S1DS_RUNTIME=il2cpp",
            "-e", "WINEDEBUG=-fixme", *bindings(key, port, status, query),
            "--mount", f"type=bind,src={GAME},dst=/home/steam/game",
            "--entrypoint", "/bin/bash", IMAGE, "-c", BOOT]
    supervise(args)


if __name__ == "__main__":
    if sys.argv[1:] == ["update"]:
        subprocess.run([DOCKER, "pull", IMAGE], check=True)
        print("S1DS image ready. Supply a licensed game install before starting.")
    else:
        run(*map(int, sys.argv[1:]))
