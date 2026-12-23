#!/usr/bin/python3 -I
"""Turbo bridge for the Downloads bar widget: big downloads over many
connections, through aria2. Standard library only.

    turbo.py setup --dir D
        Writes the aria2 config (a fresh RPC secret the first time, mode
        0600), its empty session file and the systemd user unit
        auxxed-turbo.service. Starts nothing: the panel runs systemctl.
        Safe to run again; the secret and port are kept.

    turbo.py secret
        The RPC secret, for the panel's Copy button.

    turbo.py status
        One look at aria2 and the downloads it holds.

    turbo.py watch
        Stays running. Asks aria2 every second or so and prints one JSON
        line whenever the picture changes. Tunes big downloads as they run.
        Reads commands on stdin, one per line:
            dir PATH        the download folder; aria2's default follows it
            pause GID       resume GID
            cancel GID      stop it and delete its unfinished file
            retry GID       start a failed download again where it stopped
            clear GID       forget a finished or failed one
            refresh
        Exits when stdin closes.

The tuner. A big HTTP download starts at the connection count learned for
its host, or 8. Every 15 seconds it measures, then tries one step more
(2, 4, 8, 12, 16) and keeps climbing only while a step is 15% faster. If
the first step up does not pay, it also tries one step down. It settles
on the fewest connections within 10% of the best rate, and remembers that
per host. It measures only while the download runs alone, so two
downloads never skew each other.

It only ever talks to aria2 on 127.0.0.1, with the secret, and only
deletes a file aria2 itself left unfinished (its .aria2 control file
beside it), directly inside the download folder.
"""

import http.client
import json
import os
import re
import secrets
import select
import stat
import sys
import time
import urllib.parse

# Nothing may be written into the plugin folder: the shell reloads the
# plugin whenever it changes.
sys.dont_write_bytecode = True

ARIA2C = "/usr/bin/aria2c"
FIREFOX_INI = "/usr/lib/firefox/application.ini"
# The version each one last ran as, written by the browser as it starts.
CHROME_VERSIONS = ("google-chrome/Last Version", "chromium/Last Version")
CHROME_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/%s.0.0.0 Safari/537.36"
CHROME_UA_RE = re.compile(re.escape(CHROME_UA).replace("%s", "([0-9]{2,4})"))
REFUSED = ("22", "24")  # aria2's codes for a refusing answer and a failed login
UNIT = "auxxed-turbo.service"
PORT = 6800
LEVELS = (2, 4, 8, 12, 16)  # aria2 allows at most 16 per server
START = 8
WARMUP_S = 4            # a change of connections settles this long
WINDOW_S = 15           # then the rate is measured over this long
PAYS = 1.15             # a step up has to be this much faster
CLOSE = 0.90            # fewer connections within this of the best win
TUNE_MIN_BYTES = 256 << 20
TUNE_MIN_LEFT_S = 60    # not worth a trial with less than this to go
HOSTS_MAX = 300
LIST_MAX = 40
STOPPED_MAX = 100       # aria2's own max-download-result
REPLY_CAP = 4 << 20
GID_RE = re.compile(r"[0-9a-f]{16}")
SECRET_RE = re.compile(r"[A-Za-z0-9_-]{24,128}")
CONTROLS = re.compile("[\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
KEYS = ["gid", "status", "totalLength", "completedLength", "downloadSpeed", "connections",
        "errorCode", "errorMessage", "files", "bittorrent"]
STATUSES = ("active", "waiting", "paused", "error", "complete", "removed")


def clean(value, limit):
    return CONTROLS.sub("", str(value))[:limit]


def as_int(value):
    if isinstance(value, bool):
        return 0
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 0
    return n if 0 <= n < 1 << 62 else 0


def emit(obj):
    try:
        sys.stdout.write(json.dumps(obj, separators=(",", ":"), ensure_ascii=True) + "\n")
        sys.stdout.flush()
        return True
    except (BrokenPipeError, OSError):
        return False


# --------------------------------------------------------------- files

def xdg(var, fallback):
    value = os.environ.get(var, "")
    return value if os.path.isabs(value) else os.path.join(os.path.expanduser("~"), fallback)


def state_dir():
    return os.path.join(xdg("XDG_STATE_HOME", ".local/state"), "auxxed.downloads", "turbo")


def conf_path():
    return os.path.join(state_dir(), "aria2.conf")


def session_path():
    return os.path.join(state_dir(), "session.txt")


def hosts_path():
    return os.path.join(state_dir(), "hosts.json")


def flags_path():
    return os.path.join(state_dir(), "state.json")


def tracks_path():
    return os.path.join(state_dir(), "tracks.json")


def unit_dir():
    return os.path.join(xdg("XDG_CONFIG_HOME", ".config"), "systemd", "user")


def write_file(path, text, mode):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(tmp, flags, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fchmod(fh.fileno(), mode)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.loads(fh.read(1 << 20))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_json(path, data):
    try:
        write_file(path, json.dumps(data, separators=(",", ":")), 0o600)
    except OSError:
        pass


def read_conf():
    """{secret, port, dir} from our aria2 config, or None."""
    try:
        with open(conf_path(), encoding="utf-8") as fh:
            text = fh.read(65536)
    except (OSError, UnicodeDecodeError):
        return None
    conf = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and not key.lstrip().startswith("#"):
            conf[key.strip()] = value.strip()
    secret, port = conf.get("rpc-secret", ""), conf.get("rpc-listen-port", "")
    if not SECRET_RE.fullmatch(secret) or not re.fullmatch(r"[0-9]{4,5}", port) or not 1024 <= int(port) <= 65535:
        return None
    return {"secret": secret, "port": int(port), "dir": conf.get("dir", "")}


def firefox_ua():
    """Firefox's own User-Agent: the add-on sends cookies and the referrer
    but not this, and some hosts turn away aria2's."""
    major = "140"
    try:
        with open(FIREFOX_INI, encoding="utf-8", errors="replace") as fh:
            for line in fh.read(65536).splitlines():
                m = re.fullmatch(r"Version=([0-9]{2,4})(?:\.[0-9a-z.]*)?", line.strip())
                if m:
                    major = m.group(1)
                    break
    except OSError:
        pass
    return "Mozilla/5.0 (X11; Linux x86_64; rv:%s.0) Gecko/20100101 Firefox/%s.0" % (major, major)


def current_chrome_ua(ua):
    """The User-Agent a Chrome download should carry instead of ua, or "" to
    leave it alone. In Chrome it is typed into the add-on's server settings
    once, so its version falls behind as Chrome updates."""
    m = CHROME_UA_RE.fullmatch(ua) if isinstance(ua, str) else None
    if not m:
        return ""
    majors = []
    for name in CHROME_VERSIONS:
        try:
            with open(os.path.join(xdg("XDG_CONFIG_HOME", ".config"), name), encoding="utf-8", errors="replace") as fh:
                v = re.fullmatch(r"([0-9]{2,4})(?:\.[0-9]+){3}", fh.read(64).strip())
        except OSError:
            continue
        if v:
            majors.append(v.group(1))
    return CHROME_UA % majors[0] if majors and m.group(1) not in majors else ""


def valid_folder(folder):
    return (isinstance(folder, str) and os.path.isabs(folder) and len(folder) <= 1000
            and not CONTROLS.search(folder) and os.path.isdir(folder))


def conf_text(folder, port, secret):
    session = session_path()
    lines = [
        "# Turbo downloads for the Downloads bar widget (auxxed.downloads).",
        "# Written by turbo.py setup: running it again rewrites this file and keeps",
        "# the secret and port.",
        "dir=" + folder,
        "enable-rpc=true",
        "rpc-listen-all=false",
        "rpc-listen-port=%d" % port,
        "rpc-secret=" + secret,
        "continue=true",
        "max-concurrent-downloads=3",
        "split=%d" % START,
        "max-connection-per-server=%d" % START,
        "min-split-size=8M",
        "file-allocation=falloc",
        "disk-cache=64M",
        "auto-file-renaming=true",
        "allow-overwrite=false",
        "max-tries=8",
        "retry-wait=5",
        "connect-timeout=20",
        "timeout=60",
        "user-agent=" + firefox_ua(),
        "input-file=" + session,
        "save-session=" + session,
        "save-session-interval=20",
        "keep-unfinished-download-result=true",
        "max-download-result=100",
        # Torrents belong to qBittorrent.
        "follow-torrent=false",
        "follow-metalink=false",
        "enable-dht=false",
        "enable-dht6=false",
        "bt-enable-lpd=false",
        "enable-peer-exchange=false",
        "seed-time=0",
        "console-log-level=warn",
        "summary-interval=0",
        "show-console-readout=false",
    ]
    return "\n".join(lines) + "\n"


def unit_text():
    arg = ("--conf-path=" + conf_path()).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return "\n".join([
        "[Unit]",
        "Description=Turbo downloads for the Downloads bar widget (aria2 on 127.0.0.1)",
        "",
        "[Service]",
        'ExecStart=%s "%s"' % (ARIA2C, arg),
        "Restart=on-failure",
        "RestartSec=3",
        "UMask=0077",
        "NoNewPrivileges=yes",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])


def cmd_setup(args):
    if len(args) != 2 or args[0] != "--dir":
        return {"ok": False, "error": "setup takes --dir FOLDER"}
    folder = os.path.realpath(os.path.expanduser(args[1]))
    if not valid_folder(folder):
        return {"ok": False, "error": "The download folder is not a folder"}
    old = read_conf()
    secret = old["secret"] if old else secrets.token_urlsafe(32)
    port = old["port"] if old else PORT
    try:
        write_file(conf_path(), conf_text(folder, port, secret), 0o600)
        if not os.path.exists(session_path()):
            write_file(session_path(), "", 0o600)
        write_file(os.path.join(unit_dir(), UNIT), unit_text(), 0o644)
    except OSError as exc:
        return {"ok": False, "error": clean("Could not write the setup: %s" % exc.strerror, 200)}
    return {"ok": True, "message": "Turbo is set up", "port": port, "unit": UNIT, "fresh": old is None}


def cmd_secret(args):
    conf = read_conf()
    if args or not conf:
        return {"ok": False, "error": "Turbo is not set up"}
    return {"ok": True, "secret": conf["secret"]}


# ----------------------------------------------------------------- aria2

class RpcError(Exception):
    pass


class Rpc:
    """aria2's JSON-RPC on 127.0.0.1, nowhere else."""

    def __init__(self, port, secret, timeout=4.0):
        self.port, self.token, self.timeout = port, "token:" + secret, timeout

    def post(self, payload):
        body = json.dumps(payload).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)
        try:
            conn.request("POST", "/jsonrpc", body=body, headers={"Content-Type": "application/json"})
            data = conn.getresponse().read(REPLY_CAP + 1)
        except (OSError, http.client.HTTPException) as exc:
            if isinstance(exc, ConnectionRefusedError):
                raise RpcError("aria2 is not running")
            raise RpcError(clean("aria2 did not answer: %s" % (getattr(exc, "strerror", None) or exc), 200))
        finally:
            conn.close()
        if len(data) > REPLY_CAP:
            raise RpcError("aria2 answered too much")
        try:
            msg = json.loads(data)
        except ValueError:
            raise RpcError("aria2 answered nonsense")
        if not isinstance(msg, dict):
            raise RpcError("aria2 answered nonsense")
        if "error" in msg:
            err = msg["error"]
            raise RpcError(clean(err.get("message", "aria2 refused") if isinstance(err, dict) else "aria2 refused", 200))
        return msg.get("result")

    def call(self, method, *params):
        return self.post({"jsonrpc": "2.0", "id": "turbo", "method": "aria2." + method,
                          "params": [self.token] + list(params)})

    def multi(self, calls):
        """Several calls in one request; a failed one comes back as RpcError."""
        result = self.post({"jsonrpc": "2.0", "id": "turbo", "method": "system.multicall", "params": [[
            {"methodName": "aria2." + m, "params": [self.token] + list(p)} for m, p in calls]]})
        out = []
        for i in range(len(calls)):
            r = result[i] if isinstance(result, list) and i < len(result) else None
            if isinstance(r, list) and r:
                out.append(r[0])
            else:
                msg = r.get("message") if isinstance(r, dict) else "no answer"
                out.append(RpcError(clean(msg, 200)))
        return out


def first_uri(item):
    for f in item.get("files") or []:
        for u in (f.get("uris") or []) if isinstance(f, dict) else []:
            if isinstance(u, dict) and isinstance(u.get("uri"), str):
                return u["uri"]
    return ""


def host_of(uri):
    try:
        host = urllib.parse.urlsplit(uri).hostname or ""
    except ValueError:
        return ""
    host = host.lower()
    return clean(host[4:] if host.startswith("www.") else host, 80)


def path_of(item):
    files = item.get("files") or []
    path = files[0].get("path") if files and isinstance(files[0], dict) else ""
    return path if isinstance(path, str) and os.path.isabs(path) and not CONTROLS.search(path) else ""


def name_of(item, uri, path):
    if path:
        return clean(os.path.basename(path), 200)
    bt = item.get("bittorrent")
    if isinstance(bt, dict) and isinstance(bt.get("info"), dict) and bt["info"].get("name"):
        return clean(bt["info"]["name"], 200)
    try:
        tail = urllib.parse.unquote(urllib.parse.urlsplit(uri).path.rsplit("/", 1)[-1])
    except ValueError:
        tail = ""
    return clean(tail, 200) or host_of(uri) or "Starting"


def header_list(value):
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return [v for v in value.split("\n") if v] if isinstance(value, str) else []


def row_of(item):
    uri = first_uri(item)
    path = path_of(item)
    status = item.get("status") if item.get("status") in STATUSES else "waiting"
    return {
        "gid": item.get("gid") if GID_RE.fullmatch(str(item.get("gid"))) else "",
        "name": name_of(item, uri, path),
        "host": host_of(uri),
        "status": status,
        "total": as_int(item.get("totalLength")),
        "done": as_int(item.get("completedLength")),
        "speed": as_int(item.get("downloadSpeed")),
        "conns": as_int(item.get("connections")),
        "torrent": isinstance(item.get("bittorrent"), dict),
        "http": uri.lower().startswith(("http://", "https://")),
        "error": clean(item.get("errorMessage") or "", 200) if status == "error" else "",
        "_path": path,
        "_uri": uri,
        "_code": str(item.get("errorCode") or ""),
    }


# ----------------------------------------------------------------- tuner

def step_up(level):
    for n in LEVELS:
        if n > level:
            return n
    return None


def step_down(level):
    for n in reversed(LEVELS):
        if n < level:
            return n
    return None


def snap(n):
    """The nearest level at or below n."""
    best = LEVELS[0]
    for level in LEVELS:
        if level <= n:
            best = level
    return best


def next_trial(trials, start):
    """The next connection count to try, or None when there is nothing
    left worth trying. trials maps a count to its measured rate."""
    if start not in trials:
        return start
    level = start
    while True:
        above = step_up(level)
        if above is None:
            break
        if above not in trials:
            down = step_down(level)
            if level == start or (down in trials and trials[level] >= trials[down] * PAYS):
                return above
            break
        if trials[above] < trials[level] * PAYS:
            break
        level = above
    first = step_up(start)
    climbed = first is not None and first in trials and trials[first] >= trials[start] * PAYS
    below = step_down(start)
    if not climbed and below is not None and below not in trials:
        return below
    return None


def pick(trials):
    """The fewest connections within CLOSE of the best rate."""
    best = max(trials.values())
    for level in sorted(trials):
        if trials[level] >= best * CLOSE:
            return level
    return max(trials, key=trials.get)


class Track:
    def __init__(self, host, level, start, learned, now):
        self.host, self.level, self.start, self.learned = host, level, start, learned
        self.trials = {}
        self.phase = "warm"
        self.since = now
        self.w_t = None
        self.w_b = 0
        self.note = ""

    def view(self):
        return {
            "phase": self.phase,
            "level": self.level,
            "start": self.start,
            "learned": self.learned,
            "note": self.note,
            "tried": [[n, int(self.trials[n])] for n in sorted(self.trials)],
        }

    def saved(self):
        """What a restarted watcher needs to carry on: the trials so far,
        and whether it already settled."""
        return {
            "host": self.host,
            "start": self.start,
            "learned": self.learned,
            "phase": self.phase if self.phase in ("settled", "off") else "run",
            "note": self.note if self.phase == "off" else "",
            "tried": [[n, int(self.trials[n])] for n in sorted(self.trials)],
        }

    def restore(self, saved):
        if not isinstance(saved, dict) or saved.get("host") != self.host:
            return False
        tried = saved.get("tried") if isinstance(saved.get("tried"), list) else []
        self.trials = {as_int(t[0]): float(as_int(t[1])) for t in tried
                       if isinstance(t, list) and len(t) == 2 and as_int(t[0]) in LEVELS}
        if as_int(saved.get("start")) in LEVELS:
            self.start = as_int(saved["start"])
        self.learned = saved.get("learned") is True
        if saved.get("phase") in ("settled", "off"):
            self.phase, self.note = saved["phase"], clean(saved.get("note") or "", 120)
        return True


class Tuner:
    def __init__(self, hosts, saved=None):
        self.hosts = hosts          # host -> {conns, rate, at, n}
        self.tracks = {}            # gid -> Track
        self.saved = saved or {}    # gid -> Track.saved(), from before a restart
        self.dirty = False          # hosts changed
        self.moved = False          # tracks changed

    def learned(self, host):
        rec = self.hosts.get(host)
        if isinstance(rec, dict) and as_int(rec.get("conns")) in LEVELS:
            return as_int(rec["conns"])
        return None

    def learn(self, host, level, rate, at=None):
        if not host:
            return
        old = self.hosts.get(host) if isinstance(self.hosts.get(host), dict) else {}
        at = time.time() if at is None else at
        self.hosts[host] = {"conns": level, "rate": int(rate), "at": int(at), "n": as_int(old.get("n")) + 1}
        if len(self.hosts) > HOSTS_MAX:
            for h in sorted(self.hosts, key=lambda k: as_int(self.hosts[k].get("at")))[:len(self.hosts) - HOSTS_MAX]:
                del self.hosts[h]
        self.dirty = True

    def tick(self, now, rows, levels):
        """[(gid, connections)] to apply. rows are this poll's downloads;
        levels maps gid to the connection count it runs with now."""
        actions = []
        present = set(r["gid"] for r in rows)
        for gid in list(self.tracks):
            if gid not in present:
                del self.tracks[gid]
                self.moved = True
        active = [r for r in rows if r["status"] == "active" and not r["torrent"]]
        solo = len(active) == 1
        for r in rows:
            gid = r["gid"]
            t = self.tracks.get(gid)
            if r["status"] != "active":
                if t:
                    t.w_t, t.since = None, now
                continue
            if t is None:
                level = levels.get(gid)
                if level is None:
                    continue    # its options are not in yet
                learned = self.learned(r["host"])
                t = Track(r["host"], level, learned or START, learned is not None, now)
                self.tracks[gid] = t
                self.moved = True
                if t.restore(self.saved.pop(gid, None)):
                    pass        # the shell restarted mid-download: carry on, at what aria2 runs now
                elif not r["http"] or r["torrent"]:
                    t.phase, t.note = "off", "not over HTTP"
                elif r["total"] < TUNE_MIN_BYTES:
                    t.phase, t.note = "off", "small"
                elif t.start != level:
                    t.level = t.start
                    actions.append((gid, t.start))
            if t.phase in ("off", "settled"):
                continue
            if not solo:
                t.w_t, t.since, t.note = None, now, "waiting to run alone"
                continue
            t.note = ""
            if now - t.since < WARMUP_S:
                continue
            if t.w_t is None or r["done"] < t.w_b:
                t.phase, t.w_t, t.w_b = "measure", now, r["done"]
                continue
            if now - t.w_t < WINDOW_S:
                continue
            rate = (r["done"] - t.w_b) / (now - t.w_t)
            t.trials[t.level] = rate
            self.moved = True
            left = (r["total"] - r["done"]) / max(rate, 1.0)
            nxt = next_trial(t.trials, t.start) if left > TUNE_MIN_LEFT_S else None
            if nxt is not None:
                t.level, t.since, t.w_t, t.phase = nxt, now, None, "warm"
                actions.append((gid, nxt))
                continue
            chosen = pick(t.trials)
            t.phase = "settled"
            if chosen != t.level:
                t.level = chosen
                actions.append((gid, chosen))
            self.learn(t.host, chosen, t.trials[chosen])
        return actions

    def state(self):
        return {gid: t.saved() for gid, t in self.tracks.items()}


# ----------------------------------------------------------------- watching

def set_origin(path, uri, referer):
    """The same xattrs Firefox leaves, so the panel shows where it came from."""
    try:
        if uri:
            os.setxattr(path, "user.xdg.origin.url", uri.encode()[:4000], follow_symlinks=False)
        if referer:
            os.setxattr(path, "user.xdg.referrer.url", referer.encode()[:4000], follow_symlinks=False)
        return True
    except (OSError, AttributeError):
        return False


def referer_of(options):
    for h in header_list(options.get("header")):
        name, sep, value = h.partition(":")
        if sep and name.strip().lower() == "referer" and value.strip():
            return value.strip()
    ref = options.get("referer")
    return ref if isinstance(ref, str) and ref.startswith(("http://", "https://")) else ""


class Watch:
    def __init__(self):
        self.folder = ""
        self.conf = None
        self.rpc = None
        self.synced = None
        hosts = load_json(hosts_path()).get("hosts")
        saved = load_json(tracks_path()).get("tracks")
        self.tuner = Tuner(hosts if isinstance(hosts, dict) else {},
                           {g: v for g, v in saved.items() if GID_RE.fullmatch(g)} if isinstance(saved, dict) else {})
        self.ua, self.ua_at = "", None   # None: not read yet (the clock counts from boot)
        flags = load_json(flags_path())
        self.addon_seen = flags.get("addonSeen") is True
        self.meta = {}              # gid -> {level, referer, tagged}
        self.partials = {}          # gid -> snapshot_partial() dict, or False if identity drifted
        self.known = None           # gids seen on the last poll
        self.errors = set()         # gids already reported as failed
        self.notice = ""
        self.problem = ""

    def connect(self):
        conf = read_conf()
        if conf != self.conf:
            self.conf, self.synced = conf, None
            self.rpc = Rpc(conf["port"], conf["secret"]) if conf else None
        return self.rpc

    def sync_globals(self):
        """aria2's default folder and User-Agent follow the panel's folder
        and the installed Firefox."""
        if self.ua_at is None or time.monotonic() - self.ua_at > 60:
            self.ua, self.ua_at = firefox_ua(), time.monotonic()
        want = (self.folder, self.ua)
        if self.synced == want:
            return
        opts = {"user-agent": want[1]}
        if valid_folder(self.folder):
            opts["dir"] = self.folder
        self.rpc.call("changeGlobalOption", opts)
        self.synced = want

    def options(self, gids):
        missing = [g for g in gids if g not in self.meta]
        if not missing:
            return
        answers = self.rpc.multi([("getOption", [g]) for g in missing])
        for gid, opts in zip(missing, answers):
            if isinstance(opts, dict):
                level = min(as_int(opts.get("split")) or START, as_int(opts.get("max-connection-per-server")) or START)
                self.meta[gid] = {"level": level, "referer": referer_of(opts), "tagged": False}

    def freshen(self, rows):
        """New downloads from Chrome get its current version in their
        User-Agent. A running one carries on from what it has; one already
        refused under the old version is started again. That happens once: the
        new one carries the current version. Returns the rows still there."""
        kept = []
        for r in rows:
            kept.append(r)
            refused = r["status"] == "error" and r["_code"] in REFUSED
            if r["gid"] in self.known or not r["http"] or not (refused or r["status"] in ("active", "waiting", "paused")):
                continue
            try:
                opts = self.rpc.call("getOption", r["gid"])
                ua = current_chrome_ua(opts.get("user-agent") if isinstance(opts, dict) else None)
                if not ua:
                    continue
                if not refused:
                    self.rpc.call("changeOption", r["gid"], {"user-agent": ua})
                elif self.retry(r["gid"], ua) == RETRIED:
                    kept.pop()
            except RpcError:
                pass    # it finished or failed meanwhile: the next look shows how
        return kept

    def poll(self, live=True):
        """One look. live also syncs aria2's defaults, keeps Chrome's version
        current, tags files with where they came from and runs the tuner;
        status only looks."""
        installed = os.access(ARIA2C, os.X_OK)
        rpc = self.connect()
        base = {
            "type": "turbo",
            "installed": installed,
            "configured": rpc is not None and os.path.isfile(os.path.join(unit_dir(), UNIT)),
            "enabled": os.path.exists(os.path.join(unit_dir(), "default.target.wants", UNIT)),
            "running": False,
            "version": "",
            "port": self.conf["port"] if self.conf else 0,
            "speed": 0,
            "addonSeen": self.addon_seen,
            "hosts": len(self.tuner.hosts),
            "downloads": [],
            "events": [],
            "error": "",
            "notice": self.notice,
        }
        self.notice = ""
        if rpc is None:
            return base
        try:
            if live:
                self.sync_globals()
            # Stopped ones from the newest (-1): aria2 keeps finished downloads
            # too, and counting from the oldest would hide a fresh failure.
            active, waiting, stopped, stat_, version = rpc.multi([
                ("tellActive", [KEYS]), ("tellWaiting", [0, LIST_MAX, KEYS]), ("tellStopped", [-1, STOPPED_MAX, KEYS]),
                ("getGlobalStat", []), ("getVersion", [])])
            for part in (active, waiting, stopped):
                if isinstance(part, RpcError):
                    raise part
            items = [i for part in (active, waiting, stopped) if isinstance(part, list) for i in part]
            rows = [row_of(i) for i in items if isinstance(i, dict)]
            rows = [r for r in rows if r["gid"]]
            if live and self.known is not None:
                rows = self.freshen(rows)
            self.options([r["gid"] for r in rows if r["status"] in ("active", "waiting", "paused")])
        except RpcError as exc:
            base["error"] = str(exc)
            self.synced = None
            return base
        base["running"] = True
        base["version"] = clean(version.get("version", ""), 20) if isinstance(version, dict) else ""
        base["speed"] = as_int(stat_.get("downloadSpeed")) if isinstance(stat_, dict) else 0

        gids = set(r["gid"] for r in rows)
        if self.known is not None and gids - self.known and not self.addon_seen:
            self.addon_seen = True
            save_json(flags_path(), {"addonSeen": True})
            base["addonSeen"] = True
        for r in rows:
            if r["status"] == "error" and r["gid"] not in self.errors:
                self.errors.add(r["gid"])
                if self.known is not None:
                    base["events"].append({"kind": "error", "name": r["name"], "message": r["error"]})
            m = self.meta.get(r["gid"])
            if live and m and not m["tagged"] and r["_path"] and r["status"] in ("active", "paused") \
                    and os.path.isfile(r["_path"]):
                set_origin(r["_path"], r["_uri"], m["referer"])
                m["tagged"] = True
            if r["status"] in ("active", "waiting", "paused", "error") and r["_path"] and valid_folder(self.folder):
                self._track_partial(r["gid"], r["_path"])
        self.known = gids
        self.errors &= gids
        for gid in list(self.meta):
            if gid not in gids:
                del self.meta[gid]
        for gid in list(self.partials):
            if gid not in gids:
                del self.partials[gid]

        if live:
            levels = {g: m["level"] for g, m in self.meta.items()}
            for gid, level in self.tuner.tick(time.monotonic(), rows, levels):
                try:
                    rpc.call("changeOption", gid, {"split": str(level), "max-connection-per-server": str(level)})
                    if gid in self.meta:
                        self.meta[gid]["level"] = level
                except RpcError as exc:
                    t = self.tuner.tracks.get(gid)
                    if t:
                        t.phase, t.note = "off", clean("aria2 refused: %s" % exc, 120)
            if self.tuner.dirty:
                save_json(hosts_path(), {"hosts": self.tuner.hosts})
                self.tuner.dirty = False
            if self.tuner.moved:
                save_json(tracks_path(), {"tracks": self.tuner.state()})
                self.tuner.moved = False

        for r in rows:
            if r["status"] in ("complete", "removed"):
                continue
            t = self.tuner.tracks.get(r["gid"])
            m = self.meta.get(r["gid"])
            out = {k: v for k, v in r.items() if not k.startswith("_")}
            out["level"] = m["level"] if m else 0
            out["tune"] = t.view() if t else None
            base["downloads"].append(out)
        return base

    def _track_partial(self, gid, path):
        snap = snapshot_partial(path, self.folder)
        if not snap:
            return
        prev = self.partials.get(gid)
        if prev is None:
            self.partials[gid] = snap
        elif prev is False:
            return
        elif (prev["file_id"] is None and snap["file_id"] is not None
              and prev["dir_id"] == snap["dir_id"] and prev["name"] == snap["name"]
              and prev["ctrl_id"] == snap["ctrl_id"]):
            self.partials[gid] = snap
        elif prev != snap:
            # The on-disk identity changed while downloading: never delete on cancel.
            self.partials[gid] = False

    # ------------------------------------------------------------ commands

    def command(self, line):
        if line.startswith("dir "):
            folder = line[4:]
            if valid_folder(folder) and folder != self.folder:
                self.folder, self.synced = folder, None
                self.partials.clear()
            return
        words = line.split()
        if len(words) != 2 or not GID_RE.fullmatch(words[1]) or self.connect() is None:
            return
        verb, gid = words
        try:
            if verb == "pause":
                self.rpc.call("pause", gid)
            elif verb == "resume":
                self.rpc.call("unpause", gid)
            elif verb == "clear":
                self.rpc.call("removeDownloadResult", gid)
            elif verb == "cancel":
                self.notice = self.cancel(gid)
            elif verb == "retry":
                self.notice = self.retry(gid)
        except RpcError as exc:
            self.notice = str(exc)

    def cancel(self, gid):
        st = self.rpc.call("tellStatus", gid, ["status", "files"])
        status = st.get("status") if isinstance(st, dict) else ""
        if status == "complete":
            return "It already finished"
        if status not in ("active", "waiting", "paused", "error", "removed"):
            return "Cancelled"
        path = path_of(st) if isinstance(st, dict) else ""
        snap = snapshot_partial(path, self.folder)
        tracked = self.partials.get(gid)
        expected = None
        if tracked is False:
            expected = None
        elif tracked is not None:
            if (snap is not None
                    and tracked["dir_id"] == snap["dir_id"]
                    and tracked["name"] == snap["name"]
                    and tracked["ctrl_id"] == snap["ctrl_id"]
                    and (tracked["file_id"] is None or tracked["file_id"] == snap["file_id"])):
                expected = snap
        elif status in ("active", "waiting", "paused", "error"):
            expected = snap

        if status in ("active", "waiting", "paused"):
            self.rpc.call("forceRemove", gid)
            confirmed = False
            deadline = time.monotonic() + CANCEL_WAIT_S
            while time.monotonic() < deadline:
                now = self.rpc.call("tellStatus", gid, ["status", "files"])
                now_status = now.get("status") if isinstance(now, dict) else ""
                if now_status == "complete":
                    return "It already finished"
                if now_status == "removed":
                    now_path = path_of(now)
                    if not now_path or now_path == path:
                        confirmed = True
                    break
                time.sleep(CANCEL_POLL_S)
            if not confirmed:
                return "Could not confirm cancellation; file kept"
        try:
            self.rpc.call("removeDownloadResult", gid)
        except RpcError:
            return "Could not confirm cancellation; file kept"
        self.partials.pop(gid, None)
        self.meta.pop(gid, None)
        if expected is not None and remove_partial(path, self.folder, expected=expected):
            return "Cancelled, and its unfinished file deleted"
        return "Cancelled"

    def retry(self, gid, ua=""):
        st = self.rpc.call("tellStatus", gid, ["status", "files"])
        if not isinstance(st, dict) or st.get("status") != "error":
            return "Only a failed download can be retried"
        # Its links come with its files: aria2's getUris refuses a stopped one.
        files = st.get("files")
        first = files[0] if isinstance(files, list) and files and isinstance(files[0], dict) else {}
        uris = []
        for u in first.get("uris") or []:
            uri = u.get("uri") if isinstance(u, dict) else None
            if isinstance(uri, str) and uri.lower().startswith(("http://", "https://", "ftp://")) and uri not in uris:
                uris.append(uri)
        if not uris:
            return "Nothing to retry: it has no link"
        opts = self.rpc.call("getOption", gid)
        keep = {}
        for key in ("out", "dir", "split", "max-connection-per-server", "referer", "user-agent", "min-split-size"):
            value = opts.get(key) if isinstance(opts, dict) else None
            if isinstance(value, str) and value:
                keep[key] = value
        ua = ua or current_chrome_ua(keep.get("user-agent"))
        if ua:
            keep["user-agent"] = ua
        headers = header_list(opts.get("header")) if isinstance(opts, dict) else []
        if headers:
            keep["header"] = headers
        # Name the unfinished file, so aria2 resumes it rather than picking a
        # new name (it may have numbered this one when it started).
        path = path_of(st)
        if path and os.path.isfile(path + ".aria2"):
            keep["dir"], keep["out"] = os.path.split(path)
        self.rpc.call("addUri", uris, keep)
        self.rpc.call("removeDownloadResult", gid)
        return RETRIED


RETRIED = "Started again where it stopped"
CANCEL_WAIT_S = 5.0
CANCEL_POLL_S = 0.1


def snapshot_partial(path, folder):
    """Capture the exact on-disk identity of an unfinished aria2 file and its
    .aria2 control file, directly inside folder without following symlinks."""
    if not path or not valid_folder(folder) or not os.path.isabs(path):
        return None
    folder_real = os.path.realpath(folder)
    parent, name = os.path.split(path)
    if not name or name in (".", "..") or "/" in name:
        return None
    if os.path.realpath(parent) != folder_real:
        return None
    control = name + ".aria2"
    dir_fd = None
    try:
        dir_fd = os.open(folder_real, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
        dir_st = os.fstat(dir_fd)
        ctrl_st = os.lstat(control, dir_fd=dir_fd)
        if not stat.S_ISREG(ctrl_st.st_mode):
            return None
        file_id = None
        try:
            file_st = os.lstat(name, dir_fd=dir_fd)
        except FileNotFoundError:
            file_st = None
        if file_st is not None:
            if not stat.S_ISREG(file_st.st_mode):
                return None
            file_id = (file_st.st_dev, file_st.st_ino)
        return {
            "dir_id": (dir_st.st_dev, dir_st.st_ino),
            "name": name,
            "path": path,
            "file_id": file_id,
            "ctrl_id": (ctrl_st.st_dev, ctrl_st.st_ino),
        }
    except OSError:
        return None
    finally:
        if dir_fd is not None:
            os.close(dir_fd)


def remove_partial(path, folder, expected=None):
    """Deletes an unfinished aria2 file and its control file, only directly
    inside the download folder, only while the control file is there, and only
    when their on-disk identities still match expected."""
    if not path or not valid_folder(folder) or not isinstance(expected, dict) or not os.path.isabs(path):
        return False
    folder_real = os.path.realpath(folder)
    parent, name = os.path.split(path)
    if not name or name in (".", "..") or "/" in name or name != expected.get("name"):
        return False
    if os.path.realpath(parent) != folder_real:
        return False
    control = name + ".aria2"
    dir_fd = None
    try:
        dir_fd = os.open(folder_real, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
        dir_st = os.fstat(dir_fd)
        if (dir_st.st_dev, dir_st.st_ino) != expected.get("dir_id"):
            return False
        ctrl_st = os.lstat(control, dir_fd=dir_fd)
        if not stat.S_ISREG(ctrl_st.st_mode) or (ctrl_st.st_dev, ctrl_st.st_ino) != expected.get("ctrl_id"):
            return False
        want_file = expected.get("file_id")
        if want_file is not None:
            file_st = os.lstat(name, dir_fd=dir_fd)
            if not stat.S_ISREG(file_st.st_mode) or (file_st.st_dev, file_st.st_ino) != want_file:
                return False
            os.unlink(name, dir_fd=dir_fd)
        os.unlink(control, dir_fd=dir_fd)
        return True
    except OSError:
        return False
    finally:
        if dir_fd is not None:
            os.close(dir_fd)


def cmd_status(args):
    if args:
        return {"ok": False, "error": "status takes no arguments"}
    w = Watch()
    return dict(w.poll(live=False), ok=True)


def cmd_watch(args):
    if args:
        return {"ok": False, "error": "watch takes no arguments"}
    w = Watch()
    buf, last, next_poll = b"", None, 0.0
    while True:
        wait = max(0.0, next_poll - time.monotonic())
        try:
            ready, _, _ = select.select([0], [], [], wait)
        except (OSError, ValueError):
            return None
        if ready:
            try:
                chunk = os.read(0, 4096)
            except OSError:
                chunk = b""
            if not chunk:
                break
            buf = (buf + chunk)[-8192:]
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                w.command(line.decode("utf-8", "replace").rstrip("\r"))
                next_poll = 0.0
            continue
        shot = w.poll()
        text = json.dumps(shot, sort_keys=True)
        if text != last or shot["events"]:
            last = text
            if not emit(shot):
                break
        busy = any(d["status"] == "active" for d in shot["downloads"])
        next_poll = time.monotonic() + (1.0 if busy else 2.0 if shot["running"] else 5.0)
    return None


COMMANDS = {"setup": cmd_setup, "secret": cmd_secret, "status": cmd_status, "watch": cmd_watch}


def main(argv):
    if not argv or argv[0] not in COMMANDS:
        emit({"ok": False, "error": "usage: turbo.py " + "|".join(COMMANDS)})
        return 2
    result = COMMANDS[argv[0]](argv[1:])
    if result is None:
        return 0
    emit(result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
