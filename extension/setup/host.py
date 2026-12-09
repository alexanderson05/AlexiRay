#!/usr/bin/env python3
# V2 Client - native messaging host (Python 3.8+, standard library only).
# Designed by Alex Project.
#
# Chrome starts this program through the Native Messaging API. It manages
# Xray-core and Sing-box (download / update / start / stop) and runs small
# network tests. Every request is a JSON message; the answer has "ok".

import json, os, sys, struct, socket, subprocess, time, re, platform, hashlib
import zipfile, tarfile, shutil, tempfile, signal, traceback
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HOST_VERSION = "2.0.0"
IS_WIN = os.name == "nt"

if os.environ.get("ALEXIRAY_HOME"):
    HOME = os.environ["ALEXIRAY_HOME"]
elif IS_WIN:
    HOME = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "AlexiRay")
else:
    HOME = os.path.join(os.path.expanduser("~"), ".alexiray")

CORE_DIR = os.path.join(HOME, "core")
RUN_DIR = os.path.join(HOME, "run")
os.makedirs(CORE_DIR, exist_ok=True)
os.makedirs(RUN_DIR, exist_ok=True)

XRAY_BIN = os.path.join(CORE_DIR, "xray.exe" if IS_WIN else "xray")
SINGBOX_BIN = os.path.join(CORE_DIR, "sing-box.exe" if IS_WIN else "sing-box")
CONF = os.path.join(RUN_DIR, "config.json")
PID_FILE = os.path.join(RUN_DIR, "core.pid")
LEGACY_PID_FILE = os.path.join(RUN_DIR, "xray.pid")
ACTIVE_CORE_FILE = os.path.join(RUN_DIR, "active_core")
CORE_LOG = os.path.join(RUN_DIR, "core.log")
HOST_LOG = os.path.join(RUN_DIR, "host.log")
NO_WINDOW = 0x08000000 if IS_WIN else 0
UA = "AlexiRay-Host/" + HOST_VERSION

_OUT = sys.stdout.buffer
sys.stdout = sys.stderr  # stray prints must never corrupt the message stream


def hlog(msg):
    try:
        if os.path.exists(HOST_LOG) and os.path.getsize(HOST_LOG) > 300000:
            os.replace(HOST_LOG, HOST_LOG + ".1")
        with open(HOST_LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass


def read_msg():
    raw = sys.stdin.buffer.read(4)
    if len(raw) < 4:
        return None
    n = struct.unpack("<I", raw)[0]
    data = sys.stdin.buffer.read(n)
    return json.loads(data.decode("utf-8"))


def send(obj):
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    _OUT.write(struct.pack("<I", len(data)) + data)
    _OUT.flush()


def ok(**kw):
    kw["ok"] = True
    return kw


def err(code, message):
    return {"ok": False, "code": code, "error": message}


def norm_core(name):
    c = str(name or "xray").strip().lower()
    return "sing-box" if c in ("sing-box", "singbox", "sb") else "xray"


def core_bin(core):
    return SINGBOX_BIN if norm_core(core) == "sing-box" else XRAY_BIN


# ------------------------------------------------------------------ core / process

def core_env():
    e = dict(os.environ)
    e["XRAY_LOCATION_ASSET"] = CORE_DIR
    return e


def run_quiet(cmd, timeout=15):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          timeout=timeout, creationflags=NO_WINDOW, env=core_env(), cwd=CORE_DIR)


def installed_version(core="xray"):
    core = norm_core(core)
    b = core_bin(core)
    if not os.path.isfile(b):
        return None
    try:
        out = run_quiet([b, "version"], 10).stdout.decode("utf-8", "replace")
    except Exception as e:
        hlog("%s version failed: %s" % (core, e))
        return None
    if core == "sing-box":
        m = re.search(r"sing-box\s+version\s+v?(\d+(?:\.\d+)+)", out, re.I)
    else:
        m = re.search(r"Xray\s+v?(\d+(?:\.\d+)+)", out, re.I)
    return m.group(1) if m else None


def read_pid():
    for path in (PID_FILE, LEGACY_PID_FILE):
        try:
            with open(path) as f:
                return int(f.read().strip())
        except Exception:
            pass
    return None


def read_active_core():
    try:
        with open(ACTIVE_CORE_FILE) as f:
            return norm_core(f.read().strip())
    except Exception:
        return "xray"


def pid_alive(pid):
    if not pid:
        return False
    if IS_WIN:
        try:
            r = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10,
                               creationflags=NO_WINDOW)
            out = r.stdout.lower()
            return b"xray" in out or b"sing-box" in out
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rsplit(")", 1)[-1].split()[0] != "Z"
    except Exception:
        return True


def stop_core():
    pid = read_pid()
    stopped = False
    if pid and pid_alive(pid):
        try:
            if IS_WIN:
                subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, timeout=10, creationflags=NO_WINDOW)
            else:
                os.kill(pid, signal.SIGTERM)
        except Exception as e:
            hlog("stop failed: %s" % e)
        for _ in range(40):
            if not pid_alive(pid):
                stopped = True
                break
            time.sleep(0.1)
        if not stopped and not IS_WIN:
            try:
                os.kill(pid, signal.SIGKILL)
                stopped = True
            except Exception:
                pass
    for path in (PID_FILE, LEGACY_PID_FILE, ACTIVE_CORE_FILE):
        try:
            os.remove(path)
        except OSError:
            pass
    return stopped


def port_open(port, timeout=0.3):
    try:
        s = socket.create_connection(("127.0.0.1", int(port)), timeout)
        s.close()
        return True
    except Exception:
        return False


def tail_file(path, max_bytes=6000):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            return f.read().decode("utf-8", "replace")
    except Exception:
        return ""


# ------------------------------------------------------------------ Xray config builder

def xray_stream_settings(s):
    net = (s.get("net") or "tcp").lower()
    sec = (s.get("security") or "none").lower()
    st = {"network": net}
    if sec == "tls":
        tls = {"serverName": s.get("sni") or s.get("host") or s["server"]}
        if s.get("alpn"):
            tls["alpn"] = [x.strip() for x in s["alpn"].split(",") if x.strip()]
        if s.get("fp"):
            tls["fingerprint"] = s["fp"]
        if s.get("allowInsecure"):
            tls["allowInsecure"] = True
        st["security"] = "tls"
        st["tlsSettings"] = tls
    elif sec == "reality":
        st["security"] = "reality"
        st["realitySettings"] = {
            "serverName": s.get("sni") or "", "fingerprint": s.get("fp") or "chrome",
            "publicKey": s.get("pbk") or "", "shortId": s.get("sid") or "",
            "spiderX": s.get("spx") or "",
        }
    host = s.get("host") or ""
    path = s.get("path") or "/"
    if net == "ws":
        st["wsSettings"] = {"path": path, "headers": {"Host": host} if host else {}}
    elif net == "grpc":
        st["grpcSettings"] = {"serviceName": s.get("serviceName") or "", "multiMode": s.get("mode") == "multi"}
    elif net in ("h2", "http"):
        st["network"] = "h2"
        st["httpSettings"] = {"path": path, "host": [h.strip() for h in host.split(",") if h.strip()]}
    elif net == "httpupgrade":
        st["httpupgradeSettings"] = {"path": path, "host": host}
    elif net in ("xhttp", "splithttp"):
        st["network"] = "xhttp"
        xs = {"path": path, "host": host}
        if s.get("mode"):
            xs["mode"] = s["mode"]
        if s.get("extra"):
            try:
                xs["extra"] = json.loads(s["extra"]) if isinstance(s["extra"], str) else s["extra"]
            except Exception:
                pass
        st["xhttpSettings"] = xs
    elif net == "tcp" and s.get("headerType") == "http":
        st["tcpSettings"] = {"header": {"type": "http", "request": {
            "path": [p.strip() for p in path.split(",") if p.strip()],
            "headers": {"Host": [h.strip() for h in host.split(",") if h.strip()]}}}}
    return st


def xray_outbound(s):
    p = s["protocol"]
    addr, port = s["server"], int(s["port"])
    if p == "vmess":
        settings = {"vnext": [{"address": addr, "port": port, "users": [{
            "id": s["uuid"], "alterId": int(s.get("aid") or 0), "security": s.get("cipher") or "auto"}]}]}
    elif p == "vless":
        user = {"id": s["uuid"], "encryption": s.get("encryption") or "none"}
        if s.get("flow"):
            user["flow"] = s["flow"]
        settings = {"vnext": [{"address": addr, "port": port, "users": [user]}]}
    elif p == "trojan":
        settings = {"servers": [{"address": addr, "port": port, "password": s["password"]}]}
    elif p == "ss":
        settings = {"servers": [{"address": addr, "port": port, "method": s["method"], "password": s["password"]}]}
    else:
        raise ValueError("Xray does not support protocol '%s'. Switch core to Sing-box in Settings." % p)
    ob = {"tag": "proxy", "protocol": "shadowsocks" if p == "ss" else p, "settings": settings}
    if p != "ss":
        ob["streamSettings"] = xray_stream_settings(s)
    return ob


def build_xray_config(s, port, mode, direct_domains):
    direct_ip = ["geoip:private"]
    direct_dom = []
    strategy = "AsIs"
    if mode == "bypass-ir":
        direct_ip.append("geoip:ir")
        direct_dom.append("domain:ir")
        strategy = "IPIfNonMatch"
    for d in direct_domains or []:
        d = str(d).strip().lstrip("*.").lower()
        if d:
            direct_dom.append("domain:" + d)
    rules = []
    if direct_dom:
        rules.append({"type": "field", "domain": direct_dom, "outboundTag": "direct"})
    rules.append({"type": "field", "ip": direct_ip, "outboundTag": "direct"})
    return {
        "log": {"loglevel": "warning"},
        "inbounds": [{
            "tag": "socks-in", "listen": "127.0.0.1", "port": int(port), "protocol": "socks",
            "settings": {"auth": "noauth", "udp": True, "ip": "127.0.0.1"},
            "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"], "routeOnly": True},
        }],
        "outbounds": [xray_outbound(s), {"tag": "direct", "protocol": "freedom"},
                      {"tag": "block", "protocol": "blackhole"}],
        "routing": {"domainStrategy": strategy, "rules": rules},
    }


# ------------------------------------------------------------------ Sing-box config builder (1.12+)

def sb_tls(s, force_tls=False):
    sec = (s.get("security") or "none").lower()
    if sec == "none" and not force_tls:
        return None
    tls = {
        "enabled": True,
        "server_name": s.get("sni") or s.get("host") or s["server"],
    }
    if s.get("alpn"):
        alpn = [x.strip() for x in s["alpn"].split(",") if x.strip()]
        if alpn:
            tls["alpn"] = alpn
    if s.get("allowInsecure"):
        tls["insecure"] = True
    fp = s.get("fp") or ("chrome" if sec == "reality" else "")
    if fp:
        tls["utls"] = {"enabled": True, "fingerprint": fp}
    if sec == "reality":
        tls["reality"] = {
            "enabled": True,
            "public_key": s.get("pbk") or "",
            "short_id": s.get("sid") or "",
        }
    return tls


def sb_transport(s):
    net = (s.get("net") or "tcp").lower()
    host = s.get("host") or ""
    path = s.get("path") or "/"
    if net == "ws":
        tr = {"type": "ws", "path": path}
        if host:
            tr["headers"] = {"Host": host}
        return tr
    if net == "grpc":
        return {"type": "grpc", "service_name": s.get("serviceName") or ""}
    if net in ("h2", "http"):
        tr = {"type": "http", "path": path}
        hosts = [h.strip() for h in host.split(",") if h.strip()]
        if hosts:
            tr["host"] = hosts
        return tr
    if net == "httpupgrade":
        tr = {"type": "httpupgrade", "path": path}
        if host:
            tr["host"] = host
        return tr
    if net in ("xhttp", "splithttp"):
        raise ValueError("Sing-box does not support XHTTP/SplitHTTP. Switch core to Xray in Settings.")
    return None


def sb_outbound(s):
    p = s["protocol"]
    addr, port = s["server"], int(s["port"])
    if p == "vless":
        ob = {"type": "vless", "tag": "proxy", "server": addr, "server_port": port, "uuid": s["uuid"]}
        if s.get("flow"):
            ob["flow"] = s["flow"]
        tls = sb_tls(s)
        if tls:
            ob["tls"] = tls
        tr = sb_transport(s)
        if tr:
            ob["transport"] = tr
        return ob
    if p == "vmess":
        ob = {
            "type": "vmess", "tag": "proxy", "server": addr, "server_port": port,
            "uuid": s["uuid"], "security": s.get("cipher") or "auto",
            "alter_id": int(s.get("aid") or 0),
        }
        tls = sb_tls(s)
        if tls:
            ob["tls"] = tls
        tr = sb_transport(s)
        if tr:
            ob["transport"] = tr
        return ob
    if p == "trojan":
        ob = {"type": "trojan", "tag": "proxy", "server": addr, "server_port": port, "password": s["password"]}
        tls = sb_tls(s, force_tls=(s.get("security") != "none"))
        if tls:
            ob["tls"] = tls
        tr = sb_transport(s)
        if tr:
            ob["transport"] = tr
        return ob
    if p == "ss":
        return {
            "type": "shadowsocks", "tag": "proxy", "server": addr, "server_port": port,
            "method": s["method"], "password": s["password"],
        }
    if p in ("hysteria2", "hy2"):
        ob = {"type": "hysteria2", "tag": "proxy", "server": addr, "server_port": port, "password": s.get("password") or ""}
        if s.get("obfs") and s.get("obfsPassword"):
            ob["obfs"] = {"type": s["obfs"], "password": s["obfsPassword"]}
        ob["tls"] = sb_tls(s, force_tls=True)
        return ob
    if p == "tuic":
        ob = {
            "type": "tuic", "tag": "proxy", "server": addr, "server_port": port,
            "uuid": s["uuid"], "password": s.get("password") or "",
            "congestion_control": s.get("congestionControl") or "bbr",
            "udp_relay_mode": s.get("udpRelayMode") or "native",
        }
        ob["tls"] = sb_tls(s, force_tls=True)
        return ob
    raise ValueError("Unsupported protocol: %s" % p)


def build_singbox_config(s, port, mode, direct_domains):
    direct_suffixes = []
    if mode == "bypass-ir":
        direct_suffixes.append(".ir")
    for d in direct_domains or []:
        d = str(d).strip().lstrip("*.").lower()
        if d:
            direct_suffixes.append(d if d.startswith(".") else "." + d)
    rules = [
        {"action": "sniff"},
        {"protocol": "dns", "action": "hijack-dns"},
        {"ip_is_private": True, "outbound": "direct"},
    ]
    if direct_suffixes:
        rules.append({"domain_suffix": direct_suffixes, "outbound": "direct"})
    return {
        "log": {"level": "warn", "timestamp": True},
        "dns": {
            "servers": [
                {"tag": "dns-remote", "type": "https", "server": "1.1.1.1", "detour": "proxy"},
                {"tag": "dns-local", "type": "local"},
            ],
            "final": "dns-remote",
        },
        "inbounds": [{
            "type": "socks",
            "tag": "socks-in",
            "listen": "127.0.0.1",
            "listen_port": int(port),
        }],
        "outbounds": [
            sb_outbound(s),
            {"type": "direct", "tag": "direct"},
        ],
        "route": {
            "rules": rules,
            "final": "proxy",
            "default_domain_resolver": "dns-local",
        },
    }


def do_start(msg):
    s = msg.get("server") or {}
    port = int(msg.get("socksPort") or 10808)
    core = norm_core(msg.get("core"))
    b = core_bin(core)
    if not os.path.isfile(b):
        return err("core_missing", "The %s core is not installed yet." % ("Sing-box" if core == "sing-box" else "Xray"))
    stop_core()
    if port_open(port):
        return err("port_busy", "Port %d is already in use by another program. Change the port in Settings." % port)
    try:
        if core == "sing-box":
            cfg = build_singbox_config(s, port, msg.get("mode") or "global", msg.get("directDomains") or [])
        else:
            cfg = build_xray_config(s, port, msg.get("mode") or "global", msg.get("directDomains") or [])
    except Exception as e:
        return err("config_build", "Could not build the config: %s" % e)
    with open(CONF, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    test_cmd = [b, "check", "-c", CONF] if core == "sing-box" else [b, "run", "-test", "-c", CONF]
    t = run_quiet(test_cmd, 25)
    if t.returncode != 0:
        return err("config_invalid", "%s rejected the config: %s" % (
            "Sing-box" if core == "sing-box" else "Xray",
            t.stdout.decode("utf-8", "replace")[-500:].strip()))
    logf = open(CORE_LOG, "ab")
    logf.write(("\n--- start %s (%s) ---\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), core)).encode())
    logf.flush()
    args = [b, "run", "-c", CONF]
    kw = dict(stdin=subprocess.DEVNULL, stdout=logf, stderr=subprocess.STDOUT, cwd=CORE_DIR, env=core_env())
    if IS_WIN:
        base = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        try:
            p = subprocess.Popen(args, creationflags=base | 0x01000000, **kw)  # + BREAKAWAY_FROM_JOB
        except OSError:
            p = subprocess.Popen(args, creationflags=base, **kw)
    else:
        p = subprocess.Popen(args, start_new_session=True, **kw)
    with open(PID_FILE, "w") as f:
        f.write(str(p.pid))
    with open(ACTIVE_CORE_FILE, "w") as f:
        f.write(core)
    deadline = time.time() + 6
    ready = False
    while time.time() < deadline and p.poll() is None:
        if port_open(port):
            ready = True
            break
        time.sleep(0.15)
    if p.poll() is not None:
        return err("core_exited", "%s stopped right after starting: %s" % (
            "Sing-box" if core == "sing-box" else "Xray",
            tail_file(CORE_LOG, 800).strip()[-500:]))
    if not ready:
        stop_core()
        return err("port_timeout", "%s did not open the local port in time." % ("Sing-box" if core == "sing-box" else "Xray"))
    hlog("%s started pid=%s port=%s" % (core, p.pid, port))
    return ok(pid=p.pid, port=port, core=core)


# ------------------------------------------------------------------ core download / update

def vt(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def xray_asset_name():
    m = platform.machine().lower()
    bits64 = struct.calcsize("P") == 8
    arm = m in ("arm64", "aarch64")
    if IS_WIN:
        if arm:
            return "Xray-windows-arm64-v8a.zip"
        return "Xray-windows-64.zip" if bits64 else "Xray-windows-32.zip"
    if sys.platform == "darwin":
        return "Xray-macos-arm64-v8a.zip" if arm else "Xray-macos-64.zip"
    if arm:
        return "Xray-linux-arm64-v8a.zip"
    return "Xray-linux-64.zip" if bits64 else "Xray-linux-32.zip"


def singbox_asset_name(ver):
    m = platform.machine().lower()
    bits64 = struct.calcsize("P") == 8
    arm = m in ("arm64", "aarch64")
    if IS_WIN:
        arch = "arm64" if arm else ("amd64" if bits64 else "386")
        return "sing-box-%s-windows-%s.zip" % (ver, arch)
    if sys.platform == "darwin":
        arch = "arm64" if arm else "amd64"
        return "sing-box-%s-darwin-%s.tar.gz" % (ver, arch)
    arch = "arm64" if arm else ("amd64" if bits64 else "386")
    return "sing-box-%s-linux-%s.tar.gz" % (ver, arch)


def http_open(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/vnd.github+json, */*"})
    return urllib.request.urlopen(req, timeout=timeout)


def latest_release(repo):
    try:
        with http_open("https://api.github.com/repos/%s/releases/latest" % repo, 20) as r:
            j = json.loads(r.read().decode("utf-8"))
        return j["tag_name"], {a["name"]: a["browser_download_url"] for a in j.get("assets", [])}
    except Exception as api_err:
        # Fallback: follow /releases/latest redirect to avoid GitHub API rate limits
        hlog("GitHub API failed for %s (%s), trying redirect fallback" % (repo, api_err))
        with http_open("https://github.com/%s/releases/latest" % repo, 20) as r:
            final_url = r.geturl()
        m = re.search(r"/releases/tag/([^/?#]+)", final_url)
        if not m:
            raise api_err
        return m.group(1), {}


def download(url, dest, progress, label):
    with http_open(url, 90) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done, last = 0, -10
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total:
                pct = int(done * 100 / total)
                if pct - last >= 4:
                    last = pct
                    progress("download", pct, "Downloading %s... %d%%" % (label, pct))


def verify_sha256(path, url):
    try:
        with http_open(url + ".dgst", 15) as r:
            txt = r.read().decode("utf-8", "replace")
    except Exception:
        return None
    m = re.search(r"SHA2-256\s*=\s*([0-9a-fA-F]{64})", txt)
    if not m:
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().lower() == m.group(1).lower()


def extract_archive(apath, wanted_names):
    wanted = {w.lower() for w in wanted_names}
    if apath.endswith(".zip"):
        with zipfile.ZipFile(apath) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                base = os.path.basename(info.filename)
                if base.lower() not in wanted:
                    continue
                target = os.path.join(CORE_DIR, base)
                with z.open(info) as src, open(target + ".new", "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.replace(target + ".new", target)
    else:
        with tarfile.open(apath, "r:gz") as t:
            for member in t.getmembers():
                if not member.isfile():
                    continue
                base = os.path.basename(member.name)
                if base.lower() not in wanted:
                    continue
                target = os.path.join(CORE_DIR, base)
                src = t.extractfile(member)
                if src is None:
                    continue
                with src, open(target + ".new", "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.replace(target + ".new", target)


def do_core_update(msg, progress):
    core = norm_core(msg.get("core"))
    label = "Sing-box" if core == "sing-box" else "Xray core"
    repo = "SagerNet/sing-box" if core == "sing-box" else "XTLS/Xray-core"
    force = bool(msg.get("force"))
    cur = installed_version(core)
    tag, assets, latest = None, {}, None
    try:
        tag, assets = latest_release(repo)
        latest = tag.lstrip("v")
    except Exception as e:
        hlog("%s release check failed: %s" % (core, e))
        if cur:
            return ok(updated=False, core=core, version=cur, latest=None,
                      warn="Could not check for updates (offline or GitHub unreachable).")
        return err("download_failed", "Could not reach GitHub for %s: %s" % (label, e))
    if cur and latest and not force and vt(cur) >= vt(latest):
        return ok(updated=False, core=core, version=cur, latest=latest)

    name = singbox_asset_name(latest) if core == "sing-box" else xray_asset_name()
    url = assets.get(name) or ("https://github.com/%s/releases/download/%s/%s" % (repo, tag, name))
    progress("download", 0, "Downloading %s..." % label)
    tmp = tempfile.mkdtemp(prefix="v2c_", dir=HOME)
    try:
        apath = os.path.join(tmp, name)
        download(url, apath, progress, label)
        good = verify_sha256(apath, url) if core == "xray" else None
        if good is False:
            return err("checksum", "Downloaded file failed the SHA-256 check. Try again.")
        progress("install", 100, "Installing %s..." % label)
        was_running = pid_alive(read_pid()) and read_active_core() == core
        if was_running:
            stop_core()
        wanted = {"sing-box", "sing-box.exe"} if core == "sing-box" else {"xray", "xray.exe", "geoip.dat", "geosite.dat"}
        extract_archive(apath, wanted)
        if not IS_WIN:
            os.chmod(core_bin(core), 0o755)
    except Exception as e:
        hlog("%s install failed: %s\n%s" % (core, e, traceback.format_exc()))
        return err("download_failed", "Could not download/install %s: %s" % (label, e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    new = installed_version(core)
    if not new:
        return err("core_broken", "%s was installed but does not run. Antivirus may have blocked it." % label)
    return ok(updated=True, core=core, version=new, latest=latest or new, wasRunning=was_running, verified=good)


# ------------------------------------------------------------------ tests

def tcp_ping(host, port, timeout):
    t = time.time()
    try:
        s = socket.create_connection((host, int(port)), timeout)
        s.close()
    except Exception:
        return None
    return max(1, int((time.time() - t) * 1000))


def do_tcping(msg):
    targets = msg.get("targets") or []
    timeout = float(msg.get("timeout") or 3)
    with ThreadPoolExecutor(max_workers=32) as ex:
        futs = {t["id"]: ex.submit(tcp_ping, t["host"], t["port"], timeout) for t in targets}
        return ok(results={k: f.result() for k, f in futs.items()})


# ------------------------------------------------------------------ dispatcher

def handle(msg, progress):
    a = msg.get("action")
    if a == "hello":
        return ok(hostVersion=HOST_VERSION, os=platform.system(), arch=platform.machine(),
                  python=platform.python_version(), home=HOME)
    if a == "core_status":
        core = norm_core(msg.get("core"))
        xv = installed_version("xray")
        sv = installed_version("sing-box")
        v = sv if core == "sing-box" else xv
        return ok(installed=bool(v), version=v, core=core,
                  xrayVersion=xv, singboxVersion=sv, running=pid_alive(read_pid()))
    if a == "core_update":
        return do_core_update(msg, progress)
    if a == "start":
        return do_start(msg)
    if a == "stop":
        return ok(stopped=stop_core())
    if a == "status":
        pid = read_pid()
        alive = pid_alive(pid)
        port = msg.get("socksPort")
        return ok(running=alive, pid=pid, core=read_active_core(),
                  portOpen=port_open(port) if (alive and port) else False)
    if a == "tcping":
        return do_tcping(msg)
    if a == "get_log":
        return ok(core=tail_file(CORE_LOG, 5000), host=tail_file(HOST_LOG, 3000))
    return err("unknown_action", "Unknown action: %s" % a)


def main():
    while True:
        try:
            msg = read_msg()
        except Exception as e:
            hlog("read error: %s" % e)
            break
        if msg is None:
            break

        def progress(stage, pct, text):
            send({"type": "progress", "stage": stage, "pct": pct, "msg": text})

        try:
            res = handle(msg, progress)
        except Exception as e:
            hlog("handler error: %s\n%s" % (e, traceback.format_exc()))
            res = err("host_error", str(e))
        res["type"] = "result"
        res["action"] = msg.get("action")
        send(res)


if __name__ == "__main__":
    main()
