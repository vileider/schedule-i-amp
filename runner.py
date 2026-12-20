"""Private LAN lab runner. Only the S1DS game directory is mounted into Docker."""
import hashlib
import json
import zipfile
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
if test -r /sys/fs/cgroup/memory.max; then
    echo "Container memory limit in bytes: $(cat /sys/fs/cgroup/memory.max)"
fi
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


LOADER_SHA = "5b2b2f3d1cd42b59ec886c5bdc2663edae87a0097a4f4a8f58c0965a99dda416"


def managed_addons(stage):
    """Refresh only the optional pack. Preserve saves and unrelated mods."""
    manifest = stage / "addons.json"
    ledger = ROOT / "installed-addons.json"
    safe_path(manifest)
    safe_path(ledger)
    if not manifest.is_file():
        if ledger.is_file():
            raise ValueError("Missing addon list. Use an empty list to uninstall.")
        return []
    raw = manifest.read_bytes()
    spec = json.loads(raw)
    files = spec["files"]
    old = json.loads(ledger.read_bytes())["files"] if ledger.exists() else {}
    if not isinstance(files, dict) or len(files) > 128:
        raise ValueError("Invalid addon list")
    changes = []
    for name in sorted(set(files) | set(old)):
        if not re.fullmatch(r"(Mods|UserLibs|Plugins)/[a-zA-Z0-9_][a-zA-Z0-9_.-]*\.dll", name):
            raise ValueError("Invalid addon path")
        if name.lower().startswith("mods/dedicatedservermod"):
            raise ValueError("Reserved mod name")
        target = GAME / name
        safe_path(target)
        src = None
        if name in files:
            sha = files[name]
            if not re.fullmatch("[a-f0-9]{64}", sha):
                raise ValueError("Invalid digest")
            src = stage / "objects" / sha
            safe_path(src)
            if not src.is_file() or digest(src) != sha:
                raise ValueError("Bad object for " + name)
        if target.exists():
            if not target.is_file() or digest(target) != old.get(name):
                raise ValueError("Unmanaged or locally edited file " + name)
            if old[name] == files.get(name):
                continue
        elif src is None:
            continue
        changes.append((target, src))
    mount = []
    if spec.get("loader"):
        archive = stage / "objects" / LOADER_SHA
        safe_path(archive)
        if spec["loader"] != LOADER_SHA or not archive.is_file() or digest(archive) != LOADER_SHA:
            raise ValueError("Unsupported loader build")
        directory = ROOT / ("loader-" + LOADER_SHA)
        safe_path(directory)
        if not directory.exists():
            with tempfile.TemporaryDirectory(dir=ROOT) as td:
                folder = Path(td) / "ml"
                with zipfile.ZipFile(archive) as z:
                    z.extractall(folder)
                os.replace(folder, directory)
        mount = ["--mount", f"type=bind,src={directory},dst=/home/steam/bootstrap/ml,readonly"]
    if ledger.exists() and ledger.read_bytes() == raw and not changes:
        return mount
    backup = Path(tempfile.mkdtemp(dir=ROOT, prefix="before-addons-"))
    user = GAME / "UserData"
    safe_path(user)
    if user.is_dir():
        shutil.copytree(user, backup / "UserData", symlinks=True)
    if ledger.exists():
        shutil.copyfile(ledger, backup / ledger.name)
    print("Save backup:", backup.name, flush=True)
    done = []
    try:
        for dest, src in changes:
            dest.parent.mkdir(exist_ok=True, mode=0o770)
            copy = backup / dest.relative_to(GAME)
            if dest.exists():
                copy.parent.mkdir(exist_ok=True)
                os.replace(dest, copy)
            done.append((dest, copy))
            if src:
                shutil.copyfile(src, dest)
                os.chmod(dest, 0o660)
                if digest(dest) != src.name:
                    raise ValueError("Addon changed during copy")
            print("Added" if src else "Retired", dest.name, flush=True)
        temp = backup / "incoming.json"
        temp.write_bytes(raw)
        os.replace(temp, ledger)
    except BaseException:
        for dest, copy in reversed(done):
            dest.unlink(missing_ok=True)
            if copy.exists():
                os.replace(copy, dest)
        raise
    return mount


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
    return managed_addons(stage)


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
    if code == 0:
        stop.unlink(missing_ok=True)
    raise SystemExit(code)


def container_name():
    return "s1ds-" + hashlib.sha256(str(ROOT).encode()).hexdigest()[:12]


def recover_shutdown():
    """AMP abort may kill docker run before the game quits. Only reap our stopped job."""
    marker = GAME / "UserData" / "amp-shutdown.request"
    safe_path(marker)
    name = container_name()
    ids = subprocess.check_output(
        [DOCKER, "ps", "-aq", "--no-trunc", "--filter", f"name=^/{name}$"],
        text=True).split()
    if not ids:
        return
    if len(ids) != 1 or not marker.is_file() or marker.read_bytes() != b"shutdown":
        raise ValueError("Instance already exists without an AMP shutdown request")
    ident = ids[0]
    info, = json.loads(subprocess.check_output([DOCKER, "container", "inspect", ident]))
    if (info["Name"] != "/" + name or info["Config"]["Image"] != IMAGE or
            not any(m["Type"] == "bind" and m["Source"] == str(GAME)
                    and m["Destination"] == "/home/steam/game" for m in info["Mounts"])):
        raise ValueError("Unexpected container ownership")
    print("Completing interrupted shutdown for", name, flush=True)
    subprocess.run([DOCKER, "stop", "--time", "15", ident], check=True, timeout=45)


def memory_gib(key, staging=Path("/var/tmp")):
    if not key:
        return 9
    if not re.fullmatch("[a-zA-Z0-9]{8,32}", key):
        raise ValueError("Invalid import ID")
    cfg = staging / ("hyland-test." + key) / "memory-gib"
    safe_path(cfg)
    if not cfg.exists():
        return 9
    if not cfg.is_file() or cfg.stat().st_size > 8:
        raise ValueError("Invalid memory setting")
    value = cfg.read_text(encoding="ascii").strip()
    if not re.fullmatch("[4-9]|1[0-2]", value):
        raise ValueError("Expected memory limit in GiB (4 through 12)")
    return int(value)


def run(port, status, query):
    if not all(1024 <= n <= 65535 for n in (port, status, query)) or port == query:
        raise ValueError("Invalid game, status or query ports")
    os.umask(0o007)
    safe_path(GAME)
    recover_shutdown()
    key = os.environ.get("S1_IMPORT", "").strip()
    mounts = import_stage(key) if key else []
    verify_game(GAME)
    for folder in (GAME, GAME / "Mods", GAME / "UserData"):
        safe_path(folder)
        folder.mkdir(mode=0o770, exist_ok=True)
        if folder.stat().st_uid == os.getuid():
            folder.chmod(0o2770)
    configure(port, query)
    args = [DOCKER, "run", "--rm", "--init", "-i", "--pull=missing",
            "--name", container_name(),
            "--security-opt=no-new-privileges", "--cap-drop=ALL",
            f"--memory={memory_gib(key)}g", "--cpus=4", "--group-add", str(GAME.stat().st_gid),
            "--stop-timeout=60", "-e", "S1DS_RUNTIME=il2cpp",
            "-e", "WINEDEBUG=-fixme", *bindings(key, port, status, query),
            "--mount", f"type=bind,src={GAME},dst=/home/steam/game",
            *mounts, "--entrypoint", "/bin/bash", IMAGE, "-c", BOOT]
    supervise(args)


if __name__ == "__main__":
    if sys.argv[1:] == ["update"]:
        subprocess.run([DOCKER, "pull", IMAGE], check=True)
        print("S1DS image ready. Supply a licensed game install before starting.")
    else:
        run(*map(int, sys.argv[1:]))
