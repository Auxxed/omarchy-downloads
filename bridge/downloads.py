#!/usr/bin/python3 -I
"""Downloads bridge for the bar widget. Standard library only.

    downloads.py [--dir D] [--old-days N] watch
        Stays running. Prints one JSON line whenever the folder's listing
        changes: the newest 200 entries with size, age, origin, a safety
        verdict and, for downloads it saw start, how long they took. Reads
        commands on stdin, one per line:
            rescan          look again now
            seen MS         the panel was opened at MS (epoch milliseconds)
        Exits when stdin closes.

    downloads.py [--dir D] check PATH
        The full safety verdict for one file or folder inside the download
        folder, with the matching script lines. Paths outside the folder are
        refused after symlinks are resolved.

    downloads.py [--dir D] move PATH DEST
        Move one entry of the download folder into the folder DEST. Never
        replaces anything already there.

    downloads.py [--dir D] verify PATH STAMP ACTION
        Verify an entry directly inside the download folder still matches
        STAMP without following symlinks, re-classify it fresh from the open
        descriptor, and confirm ACTION ("open", "folder", or "text") is safe.

The safety check is static and read-only: it reads at most the first 2 MiB
and the last 64 KiB of a file, lists archives without unpacking them, and
never runs, opens or imports anything it looks at. It is a quick look at the
bytes, not an antivirus.
"""

import errno
import json
import math
import os
import re
import select
import stat
import sys
import tarfile
import time
import urllib.parse
import zipfile
import zlib

# Nothing may be written into the plugin folder: the shell reloads the
# plugin whenever it changes.
sys.dont_write_bytecode = True

ANALYZER = 6            # bump when the rules change: cached verdicts go stale
HEAD_CAP = 2 << 20      # bytes read from the start of a file
TAIL_CAP = 64 << 10     # and from its end
TAR_CAP = 64 << 20      # compressed bytes a tar listing may read
TAR_MEMBERS = 2000
ZIP_MEMBERS = 20000
DIR_WALK = 400          # entries a folder check looks at
LIST_MAX = 200          # rows sent to the panel
SCAN_MAX = 5000         # directory entries read per scan
FINDINGS_MAX = 40       # matched lines in a detail sheet
LINE_MAX = 160          # characters per matched line
SETTLE_S = 4            # a file untouched this long is finished
FULL_EVERY = 30         # seconds between scans when nothing changes
CACHE_MAX = 600
TOOK_MAX = 2000         # finished downloads whose time is remembered
PENDING_MAX = 200       # downloads being timed at once

PARTIAL_RE = re.compile(r"\.(crdownload|part|partial|download|opdownload|!qb|tmp)$", re.I)
CONTROLS = re.compile("[\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
BIDI = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
MS_RE = re.compile(r"[0-9]{1,15}")
STAMP_RE = re.compile(r"[0-9]{1,24}:[0-9]{1,24}:[0-9]{1,24}:[0-9]{1,24}:[0-9]{1,24}:[0-9]{1,12}")
OPEN_RUNNABLE_KINDS = frozenset(("elf", "appimage", "pe", "macho", "lnk", "jar", "desktop", "deb", "rpm", "apk", "ole"))
OPEN_RUNNABLE_EXT = re.compile(
    r"\.(exe|msi|bat|cmd|com|scr|ps1|vbs|vbe|wsf|hta|lnk|jar|appimage|run|bin|desktop|sh|bash|zsh|py|pl|rb|deb|rpm|apk|flatpakref)$",
    re.I,
)
# Suffixes a browser or aria2 puts beside (or on) the name it will finish as.
PAIRED = (".part", ".crdownload", ".download", ".aria2")
# Firefox names the part file first.XXXXXXXX.rest.part, so
# "Clive.Barker's.rar" downloads as "Clive.yrl6ecud.Barker's.rar.part".
FIREFOX_PART = re.compile(r"([^.]+)\.[a-z0-9]{8}((?:\..+)?)", re.I)

# ------------------------------------------------------------- extensions

EXT = {}
for _cat, _names in {
    "image": "png jpg jpeg gif webp bmp svg avif heic heif ico tif tiff jxl",
    "video": "mp4 mkv mov avi webm m4v mpg mpeg wmv flv 3gp",
    "audio": "mp3 wav flac ogg oga opus m4a aac wma",
    "document": "pdf doc docx docm odt rtf xls xlsx xlsm ods csv ppt pptx pptm odp epub",
    "text": "txt md log json xml yaml yml toml ini conf cfg srt nfo html htm",
    "archive": "zip tar gz tgz bz2 tbz tbz2 xz txz zst tzst 7z rar",
    "disk": "iso img",
    "package": "deb rpm apk flatpakref pkg.tar.zst",
    "program": "exe msi bat cmd com scr ps1 vbs vbe wsf hta lnk jar appimage run bin elf desktop",
    "script": "sh bash zsh fish py pl rb js mjs php",
    "torrent": "torrent",
}.items():
    for _n in _names.split():
        EXT[_n] = _cat

# Names that run when opened. A name that ends in one of these after a
# document or media extension ("invoice.pdf.sh") is dressed up.
RUNNABLE_EXT = set("exe msi bat cmd com scr ps1 vbs vbe wsf hta lnk jar appimage run bin desktop sh bash zsh py pl rb".split())
DRESS_EXT = set(n for n, c in EXT.items() if c in ("image", "video", "audio", "document", "text"))
# Inside an archive or a folder only the name is known, and a .bin there is
# nearly always data (game tables, firmware, caches), not a program. One
# with the executable bit set, or with a program's first bytes, still counts.
MEMBER_RUNNABLE_EXT = RUNNABLE_EXT - {"bin"}

# What each extension's bytes should look like; only checked when the real
# type is known.
EXPECT = {
    "png": "png", "jpg": "jpeg", "jpeg": "jpeg", "gif": "gif", "webp": "webp", "bmp": "bmp",
    "tif": "tiff", "tiff": "tiff", "ico": "ico",
    "mp4": "mp4", "m4v": "mp4", "mov": "mp4", "3gp": "mp4", "m4a": "mp4",
    "mkv": "mkv", "webm": "mkv", "avi": "avi", "wav": "wav", "flac": "flac", "ogg": "ogg",
    "oga": "ogg", "opus": "ogg", "mp3": "mp3",
    "pdf": "pdf", "zip": "zip", "docx": "zip", "xlsx": "zip", "pptx": "zip", "docm": "zip",
    "xlsm": "zip", "pptm": "zip", "odt": "zip", "ods": "zip", "odp": "zip", "epub": "zip",
    "jar": "zip", "apk": "zip", "doc": "ole", "xls": "ole", "ppt": "ole", "msi": "ole",
    "gz": "gzip", "tgz": "gzip", "xz": "xz", "txz": "xz", "bz2": "bzip2", "tbz2": "bzip2",
    "zst": "zstd", "tzst": "zstd", "7z": "7z", "rar": "rar", "tar": "tar", "iso": "iso",
    "deb": "deb", "rpm": "rpm", "exe": "pe", "appimage": "appimage", "torrent": "torrent",
}

KIND_LABEL = {
    "elf": "Linux program", "appimage": "AppImage", "pe": "Windows program", "macho": "macOS program",
    "script": "Script", "desktop": "Desktop launcher", "lnk": "Windows shortcut",
    "zip": "ZIP archive", "tar": "Tar archive", "gzip": "Gzip file", "xz": "XZ file", "bzip2": "Bzip2 file",
    "zstd": "Zstandard file", "7z": "7-Zip archive", "rar": "RAR archive",
    "pdf": "PDF", "ole": "Office document", "office": "Office document",
    "png": "PNG image", "jpeg": "JPEG image", "gif": "GIF image", "webp": "WebP image", "bmp": "BMP image",
    "tiff": "TIFF image", "ico": "Icon", "svg": "SVG image",
    "mp4": "Video", "mkv": "Video", "avi": "Video", "wav": "Audio", "flac": "Audio", "ogg": "Audio",
    "mp3": "Audio", "iso": "Disk image", "deb": "Debian package", "rpm": "RPM package",
    "torrent": "Torrent file", "html": "Web page", "text": "Text", "jar": "Java program",
    "apk": "Android app", "sqlite": "SQLite database", "dir": "Folder", "link": "Link", "empty": "Empty file",
    "unknown": "File",
}

# The icon group each real type belongs to (Downloads.js picks the glyph).
KIND_GROUP = {
    "elf": "program", "appimage": "program", "pe": "program", "macho": "program", "jar": "program",
    "script": "script", "desktop": "script", "lnk": "program",
    "zip": "archive", "tar": "archive", "gzip": "archive", "xz": "archive", "bzip2": "archive",
    "zstd": "archive", "7z": "archive", "rar": "archive",
    "pdf": "pdf", "ole": "document", "office": "document",
    "png": "image", "jpeg": "image", "gif": "image", "webp": "image", "bmp": "image", "tiff": "image",
    "ico": "image", "svg": "image", "mp4": "video", "mkv": "video", "avi": "video",
    "wav": "audio", "flac": "audio", "ogg": "audio", "mp3": "audio", "iso": "disk",
    "deb": "package", "rpm": "package", "apk": "package", "torrent": "torrent", "html": "text",
    "text": "text", "sqlite": "file", "dir": "folder", "link": "file", "empty": "file", "unknown": "file",
}

ELF_ARCH = {3: "x86", 40: "ARM", 62: "x86-64", 183: "ARM64", 243: "RISC-V", 8: "MIPS", 20: "PowerPC", 21: "PowerPC64"}

# --------------------------------------------------------------- helpers


def clean(value, limit):
    """value as display text: no controls, bidi marks or markup."""
    if not isinstance(value, str):
        return ""
    return CONTROLS.sub("", value).replace("<", "").replace(">", "").strip()[:limit]


def line_text(raw):
    s = CONTROLS.sub(" ", raw.replace("\t", "  ")).strip()
    return s if len(s) <= LINE_MAX else s[:LINE_MAX - 1] + "…"


def human(n):
    v = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if v < 1000 or unit == "TB":
            return ("%d %s" % (v, unit)) if unit == "B" or v >= 100 else ("%.1f %s" % (v, unit))
        v /= 1000
    return "%d B" % n


def ext_of(name):
    low = name.lower()
    if low.endswith(".pkg.tar.zst"):
        return "pkg.tar.zst"
    if low.endswith((".tar.gz", ".tar.xz", ".tar.bz2", ".tar.zst")):
        return low.rsplit(".", 1)[1]
    dot = low.rfind(".")
    return low[dot + 1:] if 0 < dot < len(low) - 1 else ""


def is_partial(name):
    return bool(PARTIAL_RE.search(name))


def home():
    return os.path.expanduser("~")


def xdg(var, fallback):
    value = os.environ.get(var, "")
    return value if value.startswith("/") else os.path.join(home(), fallback)


def xdg_download_dir():
    """XDG_DOWNLOAD_DIR from ~/.config/user-dirs.dirs, or ~/Downloads."""
    path = os.path.join(xdg("XDG_CONFIG_HOME", ".config"), "user-dirs.dirs")
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read(65536)
    except OSError:
        text = ""
    m = re.search(r'^\s*XDG_DOWNLOAD_DIR\s*=\s*"([^"\n]*)"', text, re.M)
    if m:
        value = m.group(1)
        if value.startswith("$HOME"):
            value = home() + value[5:]
        if value.startswith("/") and value.rstrip("/") != home():
            return value
    return os.path.join(home(), "Downloads")


def resolve_dir(setting):
    """The download folder: the setting, or the XDG one. Absolute, existing,
    symlinks resolved. None when it is not a usable folder."""
    raw = (setting or "").strip()
    if raw.startswith("~/") or raw == "~":
        raw = home() + raw[1:]
    if raw == "":
        raw = xdg_download_dir()
    if not raw.startswith("/") or "\n" in raw or "\0" in raw:
        return None
    real = os.path.realpath(raw)
    return real if os.path.isdir(real) else None


def inside(path, folder):
    """path (already resolved) lies inside folder, and is not folder."""
    try:
        return path != folder and os.path.commonpath([path, folder]) == folder
    except ValueError:
        return False


def display_path(path):
    h = home()
    return "~" + path[len(h):] if path == h or path.startswith(h + "/") else path


def read_span_fd(fd, size):
    """The head of an open regular file (up to HEAD_CAP) and, for a larger
    file, its tail."""
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        return b"", b""
    os.lseek(fd, 0, os.SEEK_SET)
    head = os.read(fd, HEAD_CAP)
    while len(head) < min(size, HEAD_CAP):
        more = os.read(fd, HEAD_CAP - len(head))
        if not more:
            break
        head += more
    tail = b""
    if size > HEAD_CAP:
        os.lseek(fd, max(HEAD_CAP, size - TAIL_CAP), os.SEEK_SET)
        tail = os.read(fd, TAIL_CAP)
    return head, tail


def read_span(path, size):
    """The head of the file (up to HEAD_CAP) and, for a larger file, its
    tail. Opened without following a symlink at the last component."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(path, flags)
    try:
        return read_span_fd(fd, size)
    finally:
        os.close(fd)


# ---------------------------------------------------------------- origin


def url_host(url):
    if not url:
        return ""
    if url.startswith("blob:"):
        url = url[5:]
    if url.startswith("data:"):
        return "data: link"
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return ""
    host = host.lower()
    if host.startswith("www."):
        host = host[4:]
    return clean(host, 80)


def url_display(url):
    """The URL for a tooltip, with any user:password@ taken out."""
    try:
        parts = urllib.parse.urlsplit(url)
        if parts.username or parts.password:
            netloc = parts.hostname or ""
            if parts.port:
                netloc += ":%d" % parts.port
            url = urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    except ValueError:
        pass
    return clean(url, 300)


def xattr(path, name, fd=None):
    try:
        if fd is not None:
            raw = os.getxattr(fd, name)
        else:
            raw = os.getxattr(path, name, follow_symlinks=False)
    except (OSError, AttributeError):
        return ""
    return raw[:4096].decode("utf-8", "replace").strip("\0 \n")


def origin_of(path, fd=None):
    url = xattr(path, "user.xdg.origin.url", fd=fd)
    ref = xattr(path, "user.xdg.referrer.url", fd=fd)
    out = {}
    if url:
        out["url"] = url_display(url)
        out["host"] = url_host(url)
    if ref:
        out["referrer"] = url_display(ref)
        out["referrerHost"] = url_host(ref)
    return out


# --- qBittorrent's own records, read only, so its downloads are known


def bdecode(data, limit_depth=8):
    """A bounded bencode decoder: returns the value, or None."""
    def item(i, depth):
        if depth > limit_depth or i >= len(data):
            raise ValueError
        c = data[i:i + 1]
        if c == b"i":
            j = data.index(b"e", i)
            return int(data[i + 1:j]), j + 1
        if c == b"l":
            out, i = [], i + 1
            while data[i:i + 1] != b"e":
                v, i = item(i, depth + 1)
                out.append(v)
            return out, i + 1
        if c == b"d":
            out, i = {}, i + 1
            while data[i:i + 1] != b"e":
                k, i = item(i, depth + 1)
                v, i = item(i, depth + 1)
                if isinstance(k, bytes):
                    out[k] = v
            return out, i + 1
        if c.isdigit():
            j = data.index(b":", i)
            n = int(data[i:j])
            if n < 0 or j + 1 + n > len(data):
                raise ValueError
            return data[j + 1:j + 1 + n], j + 1 + n
        raise ValueError
    try:
        value, _ = item(0, 0)
        return value
    except (ValueError, IndexError, RecursionError):
        return None


def qbt_torrents(folder):
    """{top-level name: {"title", "complete"}} for qBittorrent torrents saved
    into folder, from its resume files. Read-only; empty without qBittorrent."""
    backup = os.path.join(xdg("XDG_DATA_HOME", ".local/share"), "qBittorrent", "BT_backup")
    out = {}
    try:
        names = sorted(n for n in os.listdir(backup) if n.endswith(".fastresume"))[:300]
    except OSError:
        return out
    for n in names:
        try:
            with open(os.path.join(backup, n), "rb") as fh:
                data = fh.read(1 << 20)
        except OSError:
            continue
        d = bdecode(data)
        if not isinstance(d, dict):
            continue
        save = d.get(b"qBt-savePath") or d.get(b"save_path") or b""
        name = d.get(b"name") or b""
        if not isinstance(save, bytes) or not isinstance(name, bytes) or not name:
            continue
        try:
            save_path = os.path.realpath(save.decode("utf-8"))
            top = name.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if save_path != folder or "/" in top:
            continue
        title = d.get(b"qBt-name")
        pieces = d.get(b"pieces")
        complete = not (isinstance(pieces, bytes) and b"\x00" in pieces)
        out[top] = {
            "title": clean(title.decode("utf-8", "replace"), 200) if isinstance(title, bytes) and title else clean(top, 200),
            "complete": complete,
        }
    return out


def torrent_mtime():
    backup = os.path.join(xdg("XDG_DATA_HOME", ".local/share"), "qBittorrent", "BT_backup")
    try:
        return os.stat(backup).st_mtime_ns
    except OSError:
        return 0


# -------------------------------------------------------------- sniffing


def sniff(head, name):
    """The real type from the first bytes."""
    if not head:
        return "empty"
    h = head
    if h.startswith(b"\x7fELF"):
        return "appimage" if h[8:10] == b"AI" else "elf"
    if h.startswith(b"MZ"):
        return "pe"
    if h[:4] in (b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe"):
        return "macho"
    if h.startswith(b"#!"):
        return "script"
    if h.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return "zip"
    if h.startswith(b"\x1f\x8b"):
        return "gzip"
    if h.startswith(b"\xfd7zXZ\x00"):
        return "xz"
    if h.startswith(b"BZh") and h[3:4].isdigit():
        return "bzip2"
    if h.startswith(b"\x28\xb5\x2f\xfd"):
        return "zstd"
    if h.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if h.startswith(b"Rar!\x1a\x07"):
        return "rar"
    if len(h) > 262 and h[257:262] == b"ustar":
        return "tar"
    if b"%PDF-" in h[:1024]:
        return "pdf"
    if h.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "ole"
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if h.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if h.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if h.startswith(b"RIFF") and h[8:12] == b"WEBP":
        return "webp"
    if h.startswith(b"RIFF") and h[8:12] == b"WAVE":
        return "wav"
    if h.startswith(b"RIFF") and h[8:12] == b"AVI ":
        return "avi"
    if h.startswith(b"BM") and len(h) > 14 and h[6:10] == b"\x00\x00\x00\x00":
        return "bmp"
    if h.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff"
    if h.startswith(b"\x00\x00\x01\x00") and name.lower().endswith(".ico"):
        return "ico"
    if h[4:8] == b"ftyp":
        return "mp4"
    if h.startswith(b"\x1a\x45\xdf\xa3"):
        return "mkv"
    if h.startswith(b"OggS"):
        return "ogg"
    if h.startswith(b"fLaC"):
        return "flac"
    if h.startswith(b"ID3") or (len(h) > 1 and h[0] == 0xFF and (h[1] & 0xE0) == 0xE0 and name.lower().endswith(".mp3")):
        return "mp3"
    if len(h) > 0x8006 and h[0x8001:0x8006] == b"CD001":
        return "iso"
    if h.startswith(b"!<arch>\ndebian-binary"):
        return "deb"
    if h.startswith(b"\xed\xab\xee\xdb"):
        return "rpm"
    if h.startswith(b"L\x00\x00\x00\x01\x14\x02\x00"):
        return "lnk"
    if h.startswith(b"SQLite format 3\x00"):
        return "sqlite"
    if h.startswith(b"d8:announce") or h.startswith(b"d13:announce-list") or h.startswith(b"d4:info"):
        return "torrent"
    sample = h[:8192]
    if b"\x00" in sample:
        return "unknown"
    try:
        text = sample.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.start < len(sample) - 4:
            return "unknown"
        text = sample[:exc.start].decode("utf-8", "replace")
    low = text.lstrip("\ufeff \r\n\t").lower()
    if low.startswith("[desktop entry]") or "\n[desktop entry]" in low[:2048]:
        return "desktop"
    if low.startswith("<svg") or ("<svg" in low[:1024] and low.startswith("<?xml")):
        return "svg"
    if low.startswith(("<!doctype html", "<html")):
        return "html"
    return "text"


# ------------------------------------------------------------ the verdict


class Report:
    def __init__(self):
        self.reasons = []      # {"level", "text", "lines": [{"n", "text"}]}
        self.kind = "unknown"
        self.label = ""
        self.extra = {}

    def add(self, level, text, lines=None, rank=50):
        for r in self.reasons:
            if r["text"] == text:
                if lines:
                    r["lines"].extend(lines)
                return
        self.reasons.append({"level": level, "text": text, "lines": list(lines or []), "rank": rank})

    def verdict(self):
        levels = [r["level"] for r in self.reasons]
        if "danger" in levels:
            return "danger"
        if "caution" in levels:
            return "look"
        return "safe"

    def result(self, detail):
        order = {"danger": 0, "caution": 1, "info": 2}
        reasons = sorted(self.reasons, key=lambda r: (order[r["level"]], r["rank"]))
        verdict = self.verdict()
        top = next((r["text"] for r in reasons if r["level"] != "info"), "")
        summary = top if top else (self.label or KIND_LABEL.get(self.kind, "File"))
        out = {
            "verdict": verdict,
            "kind": self.kind,
            "group": KIND_GROUP.get(self.kind, "file"),
            "label": self.label or KIND_LABEL.get(self.kind, "File"),
            "summary": summary,
            "reasons": [],
        }
        budget = FINDINGS_MAX
        for r in reasons[:12]:
            entry = {"level": r["level"], "text": r["text"]}
            if detail:
                lines = r["lines"][:min(8, budget)]
                budget -= len(lines)
                entry["lines"] = lines
                entry["more"] = max(0, len(r["lines"]) - len(lines))
            out["reasons"].append(entry)
        out.update(self.extra)
        return out


# Red flags in scripts: (level, what it means, pattern).
SCRIPT_RULES = [
    ("danger", "Downloads code and runs it straight away",
     r"\b(curl|wget|fetch)\b[^|\n;]*\|\s*(sudo\s+)?(env\s+)?(ba|z|da|k|fi)?sh\b"
     r"|\b(curl|wget)\b[^|\n;]*\|\s*(sudo\s+)?python[0-9.]*\b"
     r"|\b(ba|z)?sh\s+(-c\s+)?[\"']?\$?[<(]\(?\s*(curl|wget)\b"
     r"|\bsource\s+<\(\s*(curl|wget)\b|\beval\s+[\"']?\$\(\s*(curl|wget)\b"),
    ("danger", "Decodes hidden code and runs it",
     r"base64\s+(-d|--decode|-D)[^\n]*\|\s*(sudo\s+)?(ba|z)?sh\b"
     r"|\beval\b[^\n]*base64\s+(-d|--decode)|exec\s*\(\s*(base64\.)?b64decode|exec\s*\(\s*zlib\.decompress"),
    ("danger", "Opens a remote shell to another computer",
     r"/dev/(tcp|udp)/|\bn(c|cat)\b[^\n]*\s-[a-z]*e\s|\bbash\s+-i\s*>&|\bsocat\b[^\n]*exec:"
     r"|mkfifo[^\n]*\bnc\b|pty\.spawn\(\s*[\"']/bin/(ba)?sh"),
    ("danger", "Deletes your home folder or the whole system",
     r"\brm\s+(-[a-zA-Z]*\s+)*(--no-preserve-root\s+)?(-[a-zA-Z]*\s+)*[\"']?(/|/\*|~|~/|~/\*|\$HOME|\$\{HOME\}|\$HOME/\*)[\"']?(\s|;|&|$)"),
    ("danger", "Adds an SSH key, so someone else can log in",
     r"(>>?|\btee\b(\s+-a)?)\s*[\"']?[^\s\"']*authorized_keys"),
    ("danger", "Hooks into every program through /etc/ld.so.preload", r"/etc/ld\.so\.preload"),
    ("danger", "Mines cryptocurrency", r"\bxmrig\b|stratum\+(tcp|ssl)://|\bminerd\b|\bcpuminer\b|cryptonight"),
    ("danger", "Writes straight onto a disk", r"\bdd\b[^\n]*\bof=/dev/(sd|nvme|vd|hd|mmcblk)|\bmkfs(\.\w+)?\s+/dev/"),
    ("caution", "Asks for root (sudo)", r"(^|[\s;&|(`])(sudo|pkexec|doas)\s|(^|[\s;&|])su\s+-c\b"),
    ("caution", "Runs text as code (eval)", r"(^|[\s;&|(`])eval\s"),
    ("caution", "Makes files runnable", r"\bchmod\s+(-[a-zA-Z]+\s+)*([ugoa]*\+[rwX]*x|[0-7]?[1357][0-7][0-7]\b)"),
    ("caution", "Downloads more from the internet",
     r"\b(curl|wget|aria2c)\s|(?i:\binvoke-webrequest\b)|urllib\.request|requests\.get\("),
    ("caution", "Sets itself to run again later",
     r"\bcrontab\b|/etc/cron|systemctl\s+(--user\s+)?(enable|daemon-reload)|\.config/systemd/|/etc/systemd/"
     r"|\.config/autostart|/etc/rc\.local|/etc/profile\.d|/etc/xdg/autostart"),
    ("caution", "Changes your shell's startup files",
     r"(>>?|\btee\b(\s+-a)?|sed\s+-i[^\n]*)\s*[\"']?[^\s\"']*\.(bashrc|bash_profile|profile|zshrc|zprofile|zshenv|config/fish/config\.fish)\b"),
    ("caution", "Preloads a library into programs (LD_PRELOAD)", r"\bLD_PRELOAD\b"),
    ("caution", "Decodes base64 data", r"\bbase64\s+(-d|--decode|-D)\b|\bb64decode\(|\batob\("),
    ("caution", "Makes network connections with netcat", r"(^|[\s;&|])(nc|ncat|netcat|socat)\s"),
    ("caution", "Changes system files under /etc", r"(>>?|\btee\b(\s+-a)?|sed\s+-i[^\n]*|\bcp\b[^\n]*|\bmv\b[^\n]*)\s+[\"']?/etc/"),
    ("caution", "Turns off a firewall or security setting",
     r"\bufw\s+disable|\biptables\s+-F|\bsetenforce\s+0|\bsystemctl\s+(stop|disable)\s+(firewalld|apparmor|ufw)"),
    ("caution", "Covers its tracks (shell history)", r"\bhistory\s+-c\b|unset\s+HISTFILE|HISTFILE=/dev/null"),
    ("caution", "Talks to a bare IP address", r"\b(https?|ftp)://[0-9]{1,3}(\.[0-9]{1,3}){3}\b"),
    ("info", "Adds a launcher to the app menu or desktop", r"(\.local/share|XDG_DATA_HOME\}?)/applications\b|(>|\btee\b)[^\n]*\.desktop\b"),
    ("info", "Marks a launcher as trusted", r"metadata::trusted"),
    ("info", "Stops other programs", r"\b(pkill|killall)\s"),
]
# Rules about commands, matched on the code only: text inside quotes,
# comments and here-documents is left out, so a message that says "run it
# with sudo" is not a sudo.
CODE_ONLY = {"Asks for root (sudo)", "Runs text as code (eval)", "Makes files runnable",
             "Downloads more from the internet", "Makes network connections with netcat",
             "Stops other programs", "Covers its tracks (shell history)",
             "Deletes your home folder or the whole system"}
# What matters most comes first in the list and the summary.
RANKS = {"Unpacks programs from inside itself and runs them": 5, "Asks for root (sudo)": 20,
         "Downloads more from the internet": 25, "Sets itself to run again later": 22,
         "Runs text as code (eval)": 40, "Makes files runnable": 45}
# Necessary literal substrings per rule so 200 KiB scripts skip non-matching
# regexes via C fastsearch before running any regex engine.
_RULE_HINTS = {
    "Downloads code and runs it straight away": ("curl", "wget", "fetch"),
    "Decodes hidden code and runs it": ("base64", "b64decode", "zlib.decompress"),
    "Opens a remote shell to another computer": ("/dev/tcp/", "/dev/udp/", "nc", "bash", "socat", "mkfifo", "pty.spawn"),
    "Deletes your home folder or the whole system": ("rm",),
    "Adds an SSH key, so someone else can log in": ("authorized_keys",),
    "Hooks into every program through /etc/ld.so.preload": ("/etc/ld.so.preload",),
    "Mines cryptocurrency": ("xmrig", "stratum+", "minerd", "cpuminer", "cryptonight"),
    "Writes straight onto a disk": ("/dev/",),
    "Asks for root (sudo)": ("sudo", "pkexec", "doas", "su"),
    "Runs text as code (eval)": ("eval",),
    "Makes files runnable": ("chmod",),
    "Downloads more from the internet": ("curl", "wget", "aria2c", "request"),
    "Sets itself to run again later": ("crontab", "/etc/cron", "systemctl", "systemd/", "autostart", "/etc/rc.local", "/etc/profile.d"),
    "Changes your shell's startup files": (".bashrc", ".bash_profile", ".profile", ".zshrc", ".zprofile", ".zshenv", "config.fish"),
    "Preloads a library into programs (LD_PRELOAD)": ("LD_PRELOAD",),
    "Decodes base64 data": ("base64", "b64decode(", "atob("),
    "Makes network connections with netcat": ("nc", "netcat", "socat"),
    "Changes system files under /etc": ("/etc/",),
    "Turns off a firewall or security setting": ("ufw", "iptables", "setenforce", "systemctl"),
    "Covers its tracks (shell history)": ("history", "HISTFILE"),
    "Talks to a bare IP address": ("://",),
    "Adds a launcher to the app menu or desktop": ("/applications", ".desktop"),
    "Marks a launcher as trusted": ("metadata::trusted",),
    "Stops other programs": ("pkill", "killall"),
}
SCRIPT_RES = [(lv, text, re.compile(rx), re.compile(rx, re.M), text in CODE_ONLY,
               _RULE_HINTS.get(text), text == "Downloads more from the internet")
              for lv, text, rx in SCRIPT_RULES]
COVERED_BY = {
    "Downloads more from the internet": ("Downloads code and runs it straight away",),
    "Decodes base64 data": ("Decodes hidden code and runs it",),
    "Makes network connections with netcat": ("Opens a remote shell to another computer",),
    "Asks for root (sudo)": ("Downloads code and runs it straight away",),
}
HEREDOC_RE = re.compile(r"(?<![<])<<-?\s*[\"']?([A-Za-z_][A-Za-z0-9_]*)[\"']?")
_CODE_TOK = re.compile(r"['\"\\#$()]")
_DQ_TOK = re.compile(r"[\"\\$]")
_TRAV_RE = re.compile(r"(^|[/\\])\.\.([/\\]|$)")
_WIN_DRV_RE = re.compile(r"^[A-Za-z]:[/\\]")
_LINK_ESC_RE = re.compile(r"(^|/)\.\.(/|$)")
_PAD_SPACE_RE = re.compile(r"\s{4,}\.[A-Za-z0-9]{1,8}$")
_PDF_STREAM_RE = re.compile(rb"stream\r?\n")


def code_view(lines):
    """Each shell line with quoted text, comments and here-document bodies
    blanked out. Quotes may span lines; $(...) inside double quotes is code."""
    out = []
    stack = [["code", 0]]
    heredoc = None
    code_search = _CODE_TOK.search
    dq_search = _DQ_TOK.search
    heredoc_search = HEREDOC_RE.search
    for raw in lines:
        if heredoc is not None:
            out.append("")
            if raw.strip() == heredoc:
                heredoc = None
            continue
        if len(stack) == 1 and code_search(raw) is None:
            out.append(raw)
            if "<<" in raw:
                m = heredoc_search(raw)
                if m:
                    heredoc = m.group(1)
            continue
        buf = []
        i, n = 0, len(raw)
        while i < n:
            top = stack[-1]
            mode = top[0]
            if mode == "sq":
                j = raw.find("'", i)
                if j < 0:
                    buf.append(" " * (n - i))
                    break
                buf.append(" " * (j - i + 1))
                stack.pop()
                i = j + 1
                continue
            if mode == "dq":
                m = dq_search(raw, i)
                if m is None:
                    buf.append(" " * (n - i))
                    break
                j = m.start()
                if j > i:
                    buf.append(" " * (j - i))
                c = raw[j]
                if c == "\\":
                    buf.append("  ")
                    i = j + 2
                elif c == '"':
                    stack.pop()
                    buf.append(" ")
                    i = j + 1
                elif raw.startswith("$(", j):
                    stack.append(["code", 0])
                    buf.append("$(")
                    i = j + 2
                else:
                    buf.append(" ")
                    i = j + 1
                continue
            # code
            m = code_search(raw, i)
            if m is None:
                buf.append(raw[i:])
                break
            j = m.start()
            if j > i:
                buf.append(raw[i:j])
            c = raw[j]
            if c == "\\":
                buf.append(raw[j:j + 2])
                i = j + 2
            elif c == "'":
                stack.append(["sq", 0])
                buf.append(" ")
                i = j + 1
            elif c == '"':
                stack.append(["dq", 0])
                buf.append(" ")
                i = j + 1
            elif c == "#":
                if (j == 0 or raw[j - 1] in " \t;&|(") and len(stack) == 1:
                    break
                buf.append("#")
                i = j + 1
            elif c == "$":
                if raw.startswith("$(", j):
                    stack.append(["code", 0])
                    buf.append("$(")
                    i = j + 2
                else:
                    buf.append("$")
                    i = j + 1
            elif c == "(":
                top[1] += 1
                buf.append("(")
                i = j + 1
            else:  # ")"
                if top[1] > 0:
                    top[1] -= 1
                elif len(stack) > 1:
                    stack.pop()
                buf.append(")")
                i = j + 1
        if len(stack) > 64:
            stack = [["code", 0]]
        code = "".join(buf)
        out.append(code)
        if len(stack) == 1 and "<<" in code:
            m = heredoc_search(code)
            if m:
                heredoc = m.group(1)
    return out
URL_RE = re.compile(r"\b(?:https?|ftp)://[^\s\"'<>)\]}]+", re.I)
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "is.gd", "cutt.ly", "rb.gy", "ow.ly", "shorturl.at", "tiny.cc", "v.gd"}
FLAVOURS = [
    (b"Makeself", "Makeself installer"),
    (b"YAD Simple Installer", "YAD Simple Installer"),
    (b"MojoSetup", "MojoSetup installer"),
    (b"__ARCHIVE__", "Self-extracting script"),
    (b"__PAYLOAD__", "Self-extracting script"),
]


def text_region(head):
    """Where a script's text ends: the line before the first NUL byte."""
    nul = head.find(b"\x00")
    if nul < 0:
        return len(head)
    return head.rfind(b"\n", 0, nul) + 1


def scan_script(rep, head, size, interpreter, as_shell):
    end = text_region(head)
    body = head[:end]
    text = body.decode("utf-8", "replace")
    lines = text.split("\n")
    rep.extra["lines"] = len(lines) - (1 if lines and lines[-1] == "" else 0)
    code = code_view(lines) if as_shell else lines
    code_text = "\n".join(code) if as_shell else text
    code_low = None
    active = []
    for lv, what, rx, rx_m, co, hints, ci_hint in SCRIPT_RES:
        hay = code_text if co else text
        if hints is not None:
            if ci_hint:
                if code_low is None:
                    code_low = hay.lower()
                if not any(h in code_low for h in hints):
                    continue
            elif not any(h in hay for h in hints):
                continue
        if rx_m.search(hay):
            active.append((lv, what, rx, co, hints, ci_hint))
    check_long = len(text) > 8000
    if active or check_long:
        for n, raw in enumerate(lines, 1):
            if n > 1 and raw.lstrip().startswith("#"):
                continue
            if active:
                cline = code[n - 1]
                hits = []
                for level, what, rx, code_only, hints, ci_hint in active:
                    target = cline if code_only else raw
                    if hints is not None:
                        hay_line = target.lower() if ci_hint else target
                        if not any(h in hay_line for h in hints):
                            continue
                    if rx.search(target):
                        hits.append((level, what))
                if hits:
                    named = {what for _level, what in hits}
                    for level, what in hits:
                        # A line already rated for the worse thing it does isn't listed
                        # again for the milder part of it.
                        if any(worse in named for worse in COVERED_BY.get(what, ())):
                            continue
                        rep.add(level, what, [{"n": n, "text": line_text(raw)}], RANKS.get(what, 50))
            if check_long and len(raw) > 8000:
                rep.add("caution", "Very long lines that hide what they do", [{"n": n, "text": line_text(raw)}])

    # The payload after the text: a self-extracting installer.
    embedded = 0
    if end < len(head):
        embedded = size - end
    elif size > len(head):
        # Text all the way through the first 2 MiB: anything beyond is unseen.
        rep.add("info", "Only the first %s were read" % human(HEAD_CAP))
    if embedded > 64 << 10:
        flavour = next((label for marker, label in FLAVOURS if marker in body), "Self-extracting installer")
        rep.label = flavour
        first = sniff(head[end:end + 64], "")
        inner = {"elf": "a Linux program", "gzip": "gzip data", "xz": "xz data", "zstd": "zstd data",
                 "bzip2": "bzip2 data", "tar": "a tar archive", "zip": "a zip archive"}.get(first, "")
        rep.add("caution", "%s packed inside, starting with %s; this check can't see into it"
                % (human(embedded), inner or "unknown data"), rank=10)
        rep.extra["embedded"] = embedded
        runnable = [r for r in rep.reasons if r["text"] == "Makes files runnable"]
        if runnable:
            rep.add("caution", "Unpacks programs from inside itself and runs them", runnable[0]["lines"][:3], rank=5)
    hosts, seen_hosts = [], set()
    if "://" in text:
        for m in URL_RE.finditer(text):
            host = url_host(m.group(0))
            if host and host not in seen_hosts:
                seen_hosts.add(host)
                hosts.append(host)
    if hosts:
        named = [h + (" (short link)" if h in SHORTENERS else "") for h in hosts[:6]]
        rep.add("info", "Mentions %s: %s%s" % ("1 web address" if len(hosts) == 1 else "%d web addresses" % len(hosts),
                                               ", ".join(named), ", …" if len(hosts) > 6 else ""))
    if interpreter:
        rep.extra["interpreter"] = interpreter


def interpreter_of(head):
    first = head.split(b"\n", 1)[0][2:].decode("utf-8", "replace").strip()
    parts = first.split()
    if not parts:
        return ""
    prog = parts[0].rsplit("/", 1)[-1]
    if prog == "env":
        rest = [p for p in parts[1:] if not p.startswith("-")]
        prog = rest[0].rsplit("/", 1)[-1] if rest else "env"
    return clean(prog, 24)


def elf_info(head):
    if len(head) < 20:
        return ""
    bits = {1: "32-bit", 2: "64-bit"}.get(head[4], "")
    little = head[5] == 1
    machine = int.from_bytes(head[18:20], "little" if little else "big")
    return ELF_ARCH.get(machine, bits or "unknown arch")


def pe_flavour(head):
    for marker, label in ((b"Nullsoft", "NSIS installer"), (b"Inno Setup", "Inno Setup installer"),
                          (b"InstallShield", "InstallShield installer"), (b"WixBundle", "WiX installer")):
        if marker in head:
            return label
    return ""


# --- archives


def entry_flags(rep, names, exec_names, links, total, encrypted, what):
    bad, dressed, tops, seen_tops = [], [], [], set()
    trav_search = _TRAV_RE.search
    drv_match = _WIN_DRV_RE.match
    for n in names:
        if len(bad) < 8 and (n.startswith(("/", "\\")) or (".." in n and trav_search(n))
                             or (len(n) >= 3 and n[1] == ":" and drv_match(n))):
            bad.append(n)
        if len(dressed) < 8:
            base = n.rsplit("/", 1)[-1]
            if base.count(".") >= 2 and dressed_up(base):
                dressed.append(n)
        if len(tops) < 8:
            top = n.lstrip("./").split("/", 1)[0]
            if top and top not in seen_tops:
                seen_tops.add(top)
                tops.append(top)
    if bad:
        rep.add("danger", "Would write outside the folder it's unpacked into",
                [{"n": 0, "text": line_text(n)} for n in bad])
    if dressed:
        rep.add("danger", "Hides a program behind a document name inside",
                [{"n": 0, "text": line_text(n)} for n in dressed])
    escaping = [(n, t) for n, t in links if t.startswith("/") or (".." in t and _LINK_ESC_RE.search(t))]
    if escaping:
        rep.add("danger", "Has links that point outside the archive",
                [{"n": 0, "text": line_text(n + " -> " + t)} for n, t in escaping[:8]])
    if exec_names:
        rep.add("caution", "%d program%s inside: %s" % (len(exec_names), "" if len(exec_names) == 1 else "s",
                                                     ", ".join(n.rsplit("/", 1)[-1] for n in exec_names[:3])
                                                     + (", …" if len(exec_names) > 3 else "")),
                [{"n": 0, "text": line_text(n)} for n in exec_names[:8]])
    if encrypted:
        rep.add("caution", "Password-protected, so its contents can't be checked")
    rep.extra["entries"] = len(names)
    rep.extra["top"] = [clean(t, 120) for t in tops]
    rep.label = "%s · %d %s" % (what, len(names), "entry" if len(names) == 1 else "entries")
    if total:
        rep.extra["unpacked"] = total


def runnable_name(name):
    """A name inside an archive or folder that runs when opened."""
    return ext_of(name) in MEMBER_RUNNABLE_EXT


def dressed_up(name):
    """invoice.pdf.sh, photo.jpg.exe: a runnable extension after a document one."""
    parts = name.lower().split(".")
    return len(parts) >= 3 and parts[-1] in RUNNABLE_EXT and parts[-2].strip() in DRESS_EXT


def _open_dup_reader(fd):
    dup_fd = os.dup(fd)
    try:
        os.lseek(dup_fd, 0, os.SEEK_SET)
        return os.fdopen(dup_fd, "rb")
    except BaseException:
        os.close(dup_fd)
        raise


def check_zip(rep, path, size, fd=None):
    fh = None
    try:
        if fd is not None:
            fh = _open_dup_reader(fd)
            zf_ctx = zipfile.ZipFile(fh)
        else:
            zf_ctx = zipfile.ZipFile(path)
        with zf_ctx as zf:
            infos = zf.infolist()[:ZIP_MEMBERS]
            names = [i.filename for i in infos]
            exec_names, links, total, encrypted = [], [], 0, False
            for i in infos:
                total += i.file_size
                mode = (i.external_attr >> 16) & 0xFFFF
                if i.flag_bits & 1:
                    encrypted = True
                if stat.S_ISLNK(mode) and i.file_size < 1024:
                    try:
                        links.append((i.filename, zf.read(i).decode("utf-8", "replace")))
                    except (RuntimeError, zipfile.BadZipFile, NotImplementedError, OSError, zlib.error):
                        pass
                elif not i.is_dir() and (runnable_name(i.filename) or (i.create_system == 3 and mode & 0o111)):
                    exec_names.append(i.filename)
            lower = [n.lower() for n in names]
            macro = any(n.endswith("vbaproject.bin") for n in lower)
            office = any(n.startswith(("word/", "xl/", "ppt/")) for n in lower) or "[content_types].xml" in lower
            if office:
                rep.kind = "office"
                rep.label = "Office document"
                if macro:
                    rep.add("caution", "Has macros, which can run code when enabled",
                            [{"n": 0, "text": n} for n in names if n.lower().endswith("vbaproject.bin")][:4])
                external = remote_template(zf, lower, names)
                if external:
                    rep.add("caution", "Loads a template from the internet when opened",
                            [{"n": 0, "text": line_text(external)}])
                return
            if "meta-inf/manifest.mf" in lower:
                rep.kind = "jar"
            if "androidmanifest.xml" in lower:
                rep.kind = "apk"
            entry_flags(rep, names, exec_names, links, total, encrypted, "ZIP archive")
            if rep.kind == "jar":
                rep.label = "Java program"
                rep.add("caution", "Java program: runs as you when opened with Java")
            if size and total > 20 * size and total > (2 << 30):
                rep.add("caution", "Unpacks to %s from %s" % (human(total), human(size)))
    except (zipfile.BadZipFile, OSError, ValueError, EOFError, NotImplementedError):
        rep.add("info", "The archive could not be read")
    finally:
        if fh is not None:
            fh.close()


def remote_template(zf, lower, names):
    for idx, n in enumerate(lower):
        if n.endswith("settings.xml.rels"):
            try:
                with zf.open(names[idx]) as fh:
                    data = fh.read(65536).decode("utf-8", "replace")
            except (RuntimeError, zipfile.BadZipFile, OSError, zlib.error, NotImplementedError):
                return ""
            m = re.search(r'Target="(https?://[^"]+)"[^>]*TargetMode="External"', data)
            return m.group(1) if m else ""
    return ""


class Capped:
    """A read-only file view that stops after cap bytes."""

    def __init__(self, fh, cap):
        self.fh, self.left, self.hit = fh, cap, False

    def read(self, n=-1):
        if self.left <= 0:
            self.hit = True
            return b""
        n = self.left if n is None or n < 0 else min(n, self.left)
        data = self.fh.read(n)
        self.left -= len(data)
        return data


def check_tar(rep, path, kind, fd=None):
    names, exec_names, links, total, cut = [], [], [], 0, False
    try:
        fh_ctx = _open_dup_reader(fd) if fd is not None else open(path, "rb")
        with fh_ctx as fh:
            capped = Capped(fh, TAR_CAP)
            with tarfile.open(fileobj=capped, mode="r|*") as tf:
                for m in tf:
                    names.append(m.name)
                    total += m.size
                    if m.issym() or m.islnk():
                        links.append((m.name, m.linkname))
                    elif m.isfile() and (m.mode & 0o111 or runnable_name(m.name)):
                        exec_names.append(m.name)
                    elif m.ischr() or m.isblk():
                        rep.add("caution", "Contains device files")
                    if len(names) >= TAR_MEMBERS:
                        cut = True
                        break
            cut = cut or capped.hit
    except (tarfile.TarError, OSError, EOFError, ValueError, zlib.error) as exc:
        if not names:
            if kind == "tar":
                rep.add("info", "The archive could not be read")
            else:
                rep.label = KIND_LABEL.get(kind, "Compressed file")
            return False
        cut = True
        del exc
    entry_flags(rep, names, exec_names, links, total, False, "Tar archive")
    if cut:
        rep.add("info", "Only the first %d entries were checked" % len(names))
    rep.kind = "tar"
    return True


# --- documents

PDF_FLAGS = [
    (re.compile(rb"/JavaScript|/JS\b"), "caution", "Has JavaScript that runs when opened"),
    (re.compile(rb"/Launch\b"), "caution", "Can ask to launch a program"),
    (re.compile(rb"/EmbeddedFile"), "info", "Has files attached inside"),
    (re.compile(rb"/OpenAction|/AA\b"), "info", "Does something as soon as it opens"),
    (re.compile(rb"/SubmitForm|/URI\s*\("), "info", "Has links or forms that reach the internet"),
]


def check_pdf(rep, head, tail):
    blobs = [head, tail]
    # Names can hide in compressed object streams: inflate a few.
    budget = 16 << 20
    for m in _PDF_STREAM_RE.finditer(head):
        if budget <= 0 or len(blobs) > 200:
            break
        start = m.end()
        try:
            d = zlib.decompressobj()
            out = d.decompress(head[start:start + (1 << 20)], 1 << 20)
        except zlib.error:
            continue
        budget -= len(out)
        if out:
            blobs.append(out)
    for rx, level, text in PDF_FLAGS:
        if any(rx.search(b) for b in blobs):
            rep.add(level, text)


def check_ole(rep, head, ext):
    vba = "_VBA_PROJECT".encode("utf-16-le")
    macros = "Macros".encode("utf-16-le")
    if vba in head or macros in head or b"VBA" in head and "vbaproject".encode("utf-16-le") in head.lower():
        rep.add("caution", "Has macros, which can run code when enabled")
    if ext == "msi":
        rep.label = "Windows installer (MSI)"
        rep.add("caution", "Windows installer: runs only through Wine or Proton")


# --- folders


def check_dir(rep, path):
    count, programs, outside, seen = 0, [], [], 0
    for root, dirs, files in os.walk(path):
        depth = root[len(path):].count("/")
        if depth >= 3:
            dirs[:] = []
        dirs.sort()
        for f in sorted(files):
            seen += 1
            if seen > DIR_WALK:
                break
            count += 1
            full = os.path.join(root, f)
            rel = full[len(path) + 1:]
            try:
                st = os.lstat(full)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                target = os.path.realpath(full)
                if not inside(target, path):
                    outside.append(rel)
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            magic = b""
            if st.st_mode & 0o111 or runnable_name(f):
                programs.append(rel)
                continue
            try:
                with open(full, "rb") as fh:
                    magic = fh.read(4)
            except OSError:
                pass
            if magic in (b"\x7fELF",) or magic[:2] == b"MZ" and ext_of(f) in ("dll", "exe", ""):
                programs.append(rel)
        if seen > DIR_WALK:
            break
    rep.kind = "dir"
    rep.label = "Folder · %d%s file%s" % (count, "+" if seen > DIR_WALK else "", "" if count == 1 else "s")
    dressed = [p for p in programs if dressed_up(p.rsplit("/", 1)[-1])]
    if dressed:
        rep.add("danger", "Hides a program behind a document name inside", [{"n": 0, "text": line_text(p)} for p in dressed[:8]])
    if programs:
        rep.add("caution", "%d program%s inside: %s" % (len(programs), "" if len(programs) == 1 else "s",
                                                     ", ".join(p.rsplit("/", 1)[-1] for p in programs[:3])
                                                     + (", …" if len(programs) > 3 else "")),
                [{"n": 0, "text": line_text(p)} for p in programs[:8]])
    if outside:
        rep.add("caution", "Has links that point outside the folder", [{"n": 0, "text": line_text(p)} for p in outside[:8]])
    if seen > DIR_WALK:
        rep.add("info", "Only the first %d files were checked" % DIR_WALK)


# --- the whole check


def analyze(path, st, origin=None, detail=False, fd=None):
    """The safety verdict for one entry. Never runs or opens it beyond
    reading bytes."""
    rep = Report()
    name = os.path.basename(path)
    ext = ext_of(name)
    origin = origin or {}

    if BIDI.search(name):
        rep.add("danger", "Its name uses hidden characters to fake the extension")
    if _PAD_SPACE_RE.search(name):
        rep.add("danger", "Its name pads spaces to push the real extension out of view")
    if dressed_up(name):
        rep.add("danger", "Its name hides a program behind “.%s”" % name.lower().split(".")[-2].strip())

    if stat.S_ISLNK(st.st_mode):
        rep.kind = "link"
        try:
            target = os.readlink(path)
        except OSError:
            target = ""
        rep.label = "Link"
        rep.add("info", "Points to " + (clean(target, 200) or "nowhere"))
        return rep.result(detail)
    if stat.S_ISDIR(st.st_mode):
        check_dir(rep, path)
        return rep.result(detail)
    if not stat.S_ISREG(st.st_mode):
        rep.kind = "unknown"
        rep.label = "Special file"
        return rep.result(detail)

    try:
        head, tail = read_span_fd(fd, st.st_size) if fd is not None else read_span(path, st.st_size)
    except OSError:
        rep.add("info", "Could not be read")
        return rep.result(detail)

    kind = sniff(head, name)
    rep.kind = kind
    expected = EXPECT.get(ext)
    claimed = EXT.get(ext, "")

    runs = kind in ("elf", "appimage", "pe", "macho", "script", "desktop", "lnk")
    if runs and kind in ("script", "desktop") and ext in ("txt", "md", "log", "nfo"):
        rep.add("caution", "Says it's text, but it's a %s" % KIND_LABEL[kind].lower())
    elif runs and claimed in ("image", "video", "audio", "document", "text", "archive", "torrent"):
        rep.add("danger", "Says it's .%s, but it's really a %s" % (ext, KIND_LABEL[kind].lower()))
    elif expected and kind not in ("unknown", "text", "empty") and expected != kind and not (
            expected == "zip" and kind in ("office", "jar", "apk")):
        if KIND_GROUP.get(kind) in ("archive", "program", "package") and claimed in ("image", "video", "audio", "document"):
            rep.add("caution", "Says it's .%s, but it's really a %s" % (ext, KIND_LABEL.get(kind, kind).lower()))
        else:
            rep.add("info", "Really a %s, not .%s" % (KIND_LABEL.get(kind, kind).lower(), ext))

    host = origin.get("host", "")
    where = (" from " + host) if host else ""
    if host:
        rep.add("info", "Downloaded from " + host, rank=90)
    if origin.get("torrent"):
        rep.add("info", "From a torrent in qBittorrent: " + clean(origin["torrent"], 120), rank=90)
    if kind == "elf":
        arch = elf_info(head)
        rep.label = "Linux program (%s)" % arch
        rep.add("caution", "Unknown native program%s: it runs as you, with your files" % where)
    elif kind == "appimage":
        rep.label = "AppImage (%s)" % elf_info(head)
        rep.add("caution", "AppImage%s: it runs as you, with your files" % where)
    elif kind == "pe":
        flavour = pe_flavour(head)
        rep.label = flavour or "Windows program"
        rep.add("caution", "Windows program%s: runs only through Wine or Proton" % where)
    elif kind == "macho":
        rep.add("info", "A macOS program; it can't run here")
    elif kind == "script":
        interp = interpreter_of(head)
        rep.label = {"sh": "Shell script", "bash": "Bash script", "zsh": "Zsh script", "dash": "Shell script",
                     "python": "Python script", "python3": "Python script", "perl": "Perl script",
                     "node": "Node script", "ruby": "Ruby script"}.get(interp, "Script")
        scan_script(rep, head, st.st_size, interp, interp in ("sh", "bash", "zsh", "dash", "ksh", "ash", "env"))
    elif kind == "text" and ext in ("sh", "bash", "zsh", "py", "pl", "rb", "ps1", "bat", "cmd", "vbs", "js"):
        rep.kind = "script"
        rep.label = {"py": "Python script", "ps1": "PowerShell script", "bat": "Windows batch file",
                     "cmd": "Windows batch file", "vbs": "VBScript", "js": "JavaScript"}.get(ext, "Shell script")
        scan_script(rep, head, st.st_size, "", ext in ("sh", "bash", "zsh"))
        if ext in ("ps1", "bat", "cmd", "vbs"):
            rep.add("caution", "Windows script: harmless here, but not on Windows")
    elif kind == "desktop":
        text = head[:65536].decode("utf-8", "replace")
        m = re.search(r"^\s*Exec\s*=\s*(.*)$", text, re.M)
        lines = []
        if m:
            n = text[:m.start()].count("\n") + 1
            lines = [{"n": n, "text": line_text(m.group(0))}]
        rep.add("caution", "A launcher: opening it runs its Exec line", lines)
        scan_script(rep, head, st.st_size, "", False)
        rep.label = "Desktop launcher"
    elif kind == "lnk":
        rep.add("caution", "Windows shortcut, a common way to hide a command")
    elif kind == "zip":
        check_zip(rep, path, st.st_size, fd=fd)
    elif kind in ("tar", "gzip", "xz", "bzip2", "zstd"):
        if not check_tar(rep, path, kind, fd=fd) and kind != "tar":
            rep.label = KIND_LABEL.get(kind)
    elif kind in ("7z", "rar"):
        rep.add("info", "Contents not listed: no %s reader here" % ("7-Zip" if kind == "7z" else "RAR"))
    elif kind == "pdf":
        check_pdf(rep, head, tail)
    elif kind == "ole":
        check_ole(rep, head, ext)
    elif kind == "deb" or kind == "rpm":
        rep.add("caution", "A package: installing it runs its scripts as root")
    elif kind == "iso":
        rep.add("info", "A disk image: it runs nothing until you boot or mount it")

    if st.st_mode & 0o111 and kind not in ("dir",):
        rep.add("caution", "Marked as runnable (the executable bit is set)", rank=60)
    if ext in ("docm", "xlsm", "pptm") and not any("macros" in r["text"] for r in rep.reasons):
        rep.add("caution", "A macro-enabled Office file")
    if kind == "empty":
        rep.label = "Empty file"
    return rep.result(detail)


# ----------------------------------------------------------------- listing


def cache_path():
    return os.path.join(xdg("XDG_CACHE_HOME", ".cache"), "auxxed.downloads", "verdicts.json")


def state_path():
    return os.path.join(xdg("XDG_STATE_HOME", ".local/state"), "auxxed.downloads", "state.json")


def load_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.loads(fh.read(4 << 20))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_json(path, data):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(tmp, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, separators=(",", ":"))
            fh.flush()
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def cache_key(st):
    return "%d:%d:%d:%d:%d" % (ANALYZER, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def running_names(names, torrents):
    """The names still downloading: what each partial file will finish as
    (Firefox's empty placeholder already has that name), aria2 files with
    their control file beside them, and qBittorrent's unfinished torrents."""
    out = set()
    for name in names:
        for suffix in PAIRED:
            if len(name) > len(suffix) and name.endswith(suffix):
                base = name[:-len(suffix)]
                if suffix == ".part" and base not in names:
                    m = FIREFOX_PART.fullmatch(base)
                    if m:
                        base = m.group(1) + m.group(2)
                out.add(base)
                break
    for name, t in torrents.items():
        if not t["complete"]:
            out.add(name)
    return out


def entry_id(st):
    return "%d:%d" % (st.st_ino, st.st_dev)


def file_stamp(st):
    """Strong on-disk identity of an entry: device, inode, size, mtime, ctime,
    and mode. Changes on replacement, edit, chmod, or xattr update."""
    return "%d:%d:%d:%d:%d:%d" % (
        st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode
    )


def open_action_of(name, st, result):
    """Server-side mirror of Downloads.js openAction(): never returns 'open'
    for symlinks, special files, danger verdicts, scripts, programs, packages,
    runnable extensions, or files with the executable bit set."""
    if stat.S_ISLNK(st.st_mode):
        return "sheet"
    if stat.S_ISDIR(st.st_mode):
        return "folder"
    if not stat.S_ISREG(st.st_mode):
        return "sheet"
    verdict = result.get("verdict", "safe")
    kind = result.get("kind", "unknown")
    group = result.get("group", "file")
    if verdict == "danger":
        return "sheet"
    if group == "script" or kind in ("script", "desktop"):
        return "text"
    if group in ("program", "package") or (kind in OPEN_RUNNABLE_KINDS and kind != "ole"):
        return "sheet"
    if OPEN_RUNNABLE_EXT.search(name):
        return "text" if kind == "text" else "sheet"
    if st.st_mode & 0o111:
        return "sheet"
    if kind == "ole" and name.lower().endswith(".msi"):
        return "sheet"
    return "open"


class Clock:
    """When each download started, and how long the finished ones took.

    A download is timed from the moment its partial file shows up (Firefox's
    empty placeholder carries that moment as its mtime) to the last write of
    the finished file. One that was already running when watching began has
    no known start and is never given a time."""

    def __init__(self, saved=None):
        saved = saved if isinstance(saved, dict) else {}
        pending, took = saved.get("pending"), saved.get("took")
        def _fin(x):
            return not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x)
        self.pending = {k: float(v) for k, v in (pending or {}).items()
                        if isinstance(k, str) and _fin(v)} if isinstance(pending, dict) else {}
        self.took = {k: [float(v[0]), int(v[1])] for k, v in (took or {}).items()
                     if isinstance(k, str) and isinstance(v, list) and len(v) == 2
                     and _fin(v[0]) and _fin(v[1])} if isinstance(took, dict) else {}
        self.unknown = set()
        self.first = True
        self.dirty = False

    def saved(self):
        return {"pending": self.pending, "took": self.took}

    def restart(self):
        """A new folder: nothing in it was seen starting."""
        self.pending, self.unknown, self.first, self.dirty = {}, set(), True, True

    def tick(self, running, entries, now):
        """running: names still downloading. entries: name -> stat for
        everything in the folder."""
        for name in running:
            if name in self.pending or name in self.unknown:
                continue
            st = entries.get(name)
            if st is not None and stat.S_ISREG(st.st_mode) and st.st_size == 0:
                self.pending[name] = min(now, st.st_mtime)
            elif self.first:
                self.unknown.add(name)
                continue
            else:
                self.pending[name] = now
            self.dirty = True
        self.unknown &= running
        for name in [n for n in self.pending if n not in running]:
            start = self.pending.pop(name)
            self.dirty = True
            st = entries.get(name)
            if st is None:
                continue        # cancelled
            end = now if stat.S_ISDIR(st.st_mode) else st.st_mtime
            if 0 <= end - start <= 90 * 86400:
                self.took[entry_id(st)] = [round(end - start, 1), int(st.st_mtime_ns // 1000000)]
        if len(self.pending) > PENDING_MAX:
            for name in sorted(self.pending, key=self.pending.get)[:len(self.pending) - PENDING_MAX]:
                del self.pending[name]
        present = {entry_id(st) for st in entries.values()}
        gone = [k for k in self.took if k not in present]
        for k in gone:
            del self.took[k]
        if len(self.took) > TOOK_MAX:
            for k in sorted(self.took, key=lambda k: self.took[k][1])[:len(self.took) - TOOK_MAX]:
                del self.took[k]
        self.dirty = self.dirty or bool(gone)
        self.first = False

    def took_of(self, st):
        """Seconds the download took, or None. The mtime must still match,
        so a reused inode never inherits another file's time."""
        t = self.took.get(entry_id(st))
        return t[0] if t and t[1] == int(st.st_mtime_ns // 1000000) else None


def scan(folder, old_days, cache, torrents, keys=None, clock=None):
    """The folder's newest entries, each with its verdict. cache maps
    cache_key to a verdict and is updated in place, and so does clock, which
    times the downloads."""
    rows, partials, names = [], 0, set()
    now = time.time()
    old_cut = now - old_days * 86400
    old_count = old_bytes = 0
    total = 0
    try:
        with os.scandir(folder) as it:
            for i, entry in enumerate(it):
                if i >= SCAN_MAX:
                    break
                if entry.name.startswith("."):
                    continue
                names.add(entry.name)
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                rows.append((entry.name, st))
    except OSError as exc:
        return {"ok": False, "error": clean(str(exc), 200)}

    running = running_names(names, torrents)
    if clock is not None:
        clock.tick(running, dict(rows), now)
    files = []
    for name, st in rows:
        # aria2's control file: never a download of its own.
        if name.endswith(".aria2"):
            continue
        if is_partial(name):
            partials += 1
            continue
        # Firefox keeps an empty placeholder beside its part file until it is
        # done; aria2 writes NAME itself and keeps NAME.aria2 beside it.
        if name in running and not torrents.get(name):
            partials += 1
            continue
        t = torrents.get(name)
        if t and not t["complete"]:
            partials += 1
            continue
        total += 1
        size = st.st_size if not stat.S_ISDIR(st.st_mode) else 0
        if st.st_mtime < old_cut:
            old_count += 1
            old_bytes += size
        files.append((name, st, t))

    files.sort(key=lambda f: (-f[1].st_mtime_ns, f[0]))
    hidden = max(0, len(files) - LIST_MAX)
    out = []
    for name, st, t in files[:LIST_MAX]:
        path = os.path.join(folder, name)
        origin = origin_of(path)
        if t:
            origin["torrent"] = t["title"]
        key = cache_key(st)
        if keys is not None:
            keys.add(key)
        verdict = cache.get(key)
        tag = origin.get("host", "") + "|" + origin.get("torrent", "")
        if not isinstance(verdict, dict) or verdict.get("_origin") != tag:
            settled = now - st.st_mtime > SETTLE_S
            verdict = analyze(path, st, origin)
            verdict["_origin"] = tag
            if settled:
                cache[key] = verdict
        is_dir = stat.S_ISDIR(st.st_mode)
        row = {
            "name": clean_name(name),
            "path": path if valid_text(path) else "",
            "size": 0 if is_dir else st.st_size,
            "mtime": int(st.st_mtime_ns // 1000000),
            "isDir": is_dir,
            "isLink": stat.S_ISLNK(st.st_mode),
            "exec": bool(st.st_mode & 0o111) and not is_dir,
            "settled": now - st.st_mtime > SETTLE_S,
            "arrived": int(max(st.st_mtime_ns, st.st_ctime_ns) // 1000000),
            "id": entry_id(st),
            "stamp": file_stamp(st),
            "origin": origin,
        }
        took = clock.took_of(st) if clock is not None else None
        if took is not None:
            row["took"] = took
        for k in ("verdict", "kind", "group", "label", "summary", "reasons", "embedded", "entries"):
            if k in verdict:
                row[k] = verdict[k]
        out.append(row)
    return {
        "ok": True,
        "dir": folder,
        "display": display_path(folder),
        "files": out,
        "total": total,
        "hidden": hidden,
        "partials": partials,
        "old": {"count": old_count, "bytes": old_bytes, "days": old_days},
    }


def valid_text(s):
    return "\n" not in s and "\r" not in s and "\0" not in s


def clean_name(name):
    """The name as shown: controls and bidi marks made visible as spaces."""
    return CONTROLS.sub("�", name)[:300]


def trim_cache(cache, rows_keys):
    if len(cache) <= CACHE_MAX:
        return
    for k in list(cache):
        if k not in rows_keys:
            del cache[k]
        if len(cache) <= CACHE_MAX:
            break


def dir_signature(folder):
    try:
        st = os.stat(folder)
        return (st.st_mtime_ns, st.st_ino, torrent_mtime())
    except OSError:
        return None


def emit(obj):
    try:
        sys.stdout.write(json.dumps(obj, separators=(",", ":"), ensure_ascii=True) + "\n")
        sys.stdout.flush()
        return True
    except (BrokenPipeError, OSError):
        return False


ANNOUNCED_MAX = 300


def arrivals(files, watermark, announced, now_ms):
    """(rows to announce, new watermark, new announced list). A row is news
    once it has settled, did not come from qBittorrent (which announces its
    own) and arrived after the watermark."""
    fresh = []
    known = set(announced)
    announced = list(announced)
    for f in files:
        if not f.get("settled") or f.get("origin", {}).get("torrent") or f["arrived"] <= watermark:
            continue
        if f["id"] in known:
            continue
        known.add(f["id"])
        announced.append(f["id"])
        fresh.append({k: f.get(k) for k in ("name", "path", "size", "isDir", "verdict", "summary", "label", "id", "took")
                      if k in f})
    # Everything settled and older than a minute has been considered.
    watermark = max(watermark, now_ms - 60000)
    return fresh, watermark, announced[-ANNOUNCED_MAX:]


def cmd_watch(setting, old_days, args):
    if args:
        return {"ok": False, "error": "watch takes no arguments"}
    cache = load_json(cache_path()).get("v")
    cache = cache if isinstance(cache, dict) else {}
    state = load_json(state_path())
    seen_at = state.get("seenAt") if isinstance(state.get("seenAt"), int) else int(time.time() * 1000)
    # Arrivals are announced once: anything newer than the watermark that is
    # not in the announced list. Both survive a restart, so a shell reload
    # neither repeats old news nor drops what landed meanwhile.
    watermark = state.get("watermark") if isinstance(state.get("watermark"), int) else int(time.time() * 1000)
    announced = [a for a in state.get("announced", []) if isinstance(a, str)][-ANNOUNCED_MAX:]
    clock = Clock(state.get("clock"))

    def save_state():
        save_json(state_path(), {"seenAt": seen_at, "watermark": watermark, "announced": announced,
                                 "clock": clock.saved()})
        clock.dirty = False

    last_sig, last_body, next_full, force = None, None, 0.0, True
    cache_dirty_at, cache_size, keys = 0.0, len(cache), set()
    buf = b""
    folder = resolve_dir(setting)
    while True:
        try:
            ready, _, _ = select.select([0], [], [], 1.0)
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
                words = line.decode("utf-8", "replace").split()
                if words == ["rescan"]:
                    force = True
                elif len(words) == 2 and words[0] == "seen" and MS_RE.fullmatch(words[1]):
                    seen_at = int(words[1])
                    save_state()
                    force = True
        now = time.time()
        if folder is None or force and resolve_dir(setting) != folder:
            was, folder = folder, resolve_dir(setting)
            if was is not None and folder != was:
                clock.restart()
        if folder is None:
            body = {"type": "scan", "ok": False, "error": "No download folder", "seenAt": seen_at}
            text = json.dumps(body, sort_keys=True)
            if text != last_body:
                last_body = text
                if not emit(dict(body, now=int(now * 1000))):
                    break
            force = False
            continue
        sig = dir_signature(folder)
        if not force and sig == last_sig and now < next_full:
            continue
        torrents = qbt_torrents(folder)
        keys = set()
        result = scan(folder, old_days, cache, torrents, keys, clock)
        last_sig, force = sig, False
        unsettled = result.get("ok") and any(not f["settled"] for f in result["files"])
        next_full = now + (1 if unsettled else FULL_EVERY)
        body = dict(result, type="scan", seenAt=seen_at)
        if result.get("ok"):
            fresh, watermark, announced = arrivals(result["files"], watermark, announced, int(now * 1000))
            if fresh:
                body["arrived"] = fresh
                save_state()
        if clock.dirty:
            save_state()
        text = json.dumps(body, sort_keys=True)
        if text != last_body:
            last_body = text
            if not emit(dict(body, now=int(now * 1000))):
                break
        if len(cache) != cache_size:
            cache_size = len(cache)
            cache_dirty_at = cache_dirty_at or now
        if cache_dirty_at and now - cache_dirty_at > 5:
            trim_cache(cache, keys)
            save_json(cache_path(), {"v": cache})
            cache_dirty_at = 0.0
    if cache_dirty_at:
        save_json(cache_path(), {"v": cache})
    return None


def checked_path(setting, raw):
    """(folder, resolved path) for a path inside the download folder, or an
    error message."""
    folder = resolve_dir(setting)
    if folder is None:
        return None, "No download folder"
    if not isinstance(raw, str) or not raw.startswith("/") or not valid_text(raw):
        return None, "Give an absolute path"
    real = os.path.realpath(raw)
    if not inside(real, folder):
        return None, "Only files in %s are checked" % display_path(folder)
    if not os.path.lexists(real):
        return None, "No such file"
    return (folder, real), ""


def cmd_check(setting, _old_days, args):
    if len(args) != 1:
        return {"ok": False, "error": "check takes one path"}
    found, error = checked_path(setting, args[0])
    if not found:
        return {"ok": False, "error": error, "path": clean(args[0], 300)}
    folder, real = found
    try:
        st = os.lstat(real)
    except OSError:
        return {"ok": False, "error": "No such file"}
    origin = origin_of(real)
    if os.path.dirname(real) == folder:
        t = qbt_torrents(folder).get(os.path.basename(real))
        if t:
            origin["torrent"] = t["title"]
    result = analyze(real, st, origin, detail=True)
    result.update({
        "ok": True,
        "path": real,
        "name": clean_name(os.path.basename(real)),
        "size": st.st_size if not stat.S_ISDIR(st.st_mode) else 0,
        "mtime": int(st.st_mtime_ns // 1000000),
        "id": entry_id(st),
        "stamp": file_stamp(st),
        "origin": origin,
        "static": True,
    })
    return result


def _copy_fd_data(in_fd, out_fd):
    while True:
        chunk = os.read(in_fd, 65536)
        if not chunk:
            break
        view = memoryview(chunk)
        while view:
            written = os.write(out_fd, view)
            if written <= 0:
                raise OSError(errno.EIO, "Short write")
            view = view[written:]


def _copy_meta_fd(in_fd, out_fd, st):
    try:
        os.fchmod(out_fd, stat.S_IMODE(st.st_mode))
    except OSError:
        pass
    for attr in ("user.xdg.origin.url", "user.xdg.referrer.url"):
        try:
            val = os.getxattr(in_fd, attr)
            os.setxattr(out_fd, attr, val)
        except (OSError, AttributeError):
            pass
    try:
        os.utime(out_fd, ns=(st.st_atime_ns, st.st_mtime_ns))
    except OSError:
        pass


def _copy_file_excl(src_fd, src_name, dst_fd, dst_name):
    """Copy a regular file from src_fd/src_name to dst_fd/dst_name without
    ever overwriting an existing target."""
    cloexec = getattr(os, "O_CLOEXEC", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    in_fd = os.open(src_name, os.O_RDONLY | nofollow | cloexec, dir_fd=src_fd)
    try:
        st = os.fstat(in_fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(errno.EOPNOTSUPP, "Not a regular file")
        tmp_name, tmp_fd = None, None
        for _ in range(16):
            cand = ".move.%d.%s.tmp" % (os.getpid(), os.urandom(6).hex())
            try:
                tmp_fd = os.open(cand, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow | cloexec, 0o600, dir_fd=dst_fd)
                tmp_name = cand
                break
            except FileExistsError:
                continue
        if tmp_fd is None:
            raise OSError(errno.EEXIST, "Could not allocate temporary file")
        try:
            try:
                _copy_fd_data(in_fd, tmp_fd)
                _copy_meta_fd(in_fd, tmp_fd, st)
            finally:
                os.close(tmp_fd)
            try:
                os.link(tmp_name, dst_name, src_dir_fd=dst_fd, dst_dir_fd=dst_fd, follow_symlinks=False)
                os.unlink(tmp_name, dir_fd=dst_fd)
                tmp_name = None
                return
            except OSError as link_exc:
                if link_exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOTSUP, errno.EMLINK):
                    raise
            # Destination filesystem does not support hard links: write directly
            # with O_CREAT|O_EXCL so an existing entry is still never overwritten.
            os.unlink(tmp_name, dir_fd=dst_fd)
            tmp_name = None
            os.lseek(in_fd, 0, os.SEEK_SET)
            out_fd = os.open(
                dst_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow | cloexec,
                0o600, dir_fd=dst_fd,
            )
            created_direct = True
            try:
                _copy_fd_data(in_fd, out_fd)
                _copy_meta_fd(in_fd, out_fd, st)
                created_direct = False
            finally:
                os.close(out_fd)
                if created_direct:
                    try:
                        os.unlink(dst_name, dir_fd=dst_fd)
                    except OSError:
                        pass
        finally:
            if tmp_name is not None:
                try:
                    os.unlink(tmp_name, dir_fd=dst_fd)
                except OSError:
                    pass
    finally:
        os.close(in_fd)


def _rmtree_fd(parent_fd, name):
    """Remove directory parent_fd/name recursively without following symlinks."""
    cloexec = getattr(os, "O_CLOEXEC", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    sub_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | nofollow | cloexec, dir_fd=parent_fd)
    try:
        try:
            mode = stat.S_IMODE(os.fstat(sub_fd).st_mode)
            if (mode & 0o700) != 0o700:
                os.fchmod(sub_fd, mode | 0o700)
        except OSError:
            pass
        for child in os.listdir(sub_fd):
            st = os.lstat(child, dir_fd=sub_fd)
            if stat.S_ISDIR(st.st_mode):
                _rmtree_fd(sub_fd, child)
            else:
                os.unlink(child, dir_fd=sub_fd)
    finally:
        os.close(sub_fd)
    os.rmdir(name, dir_fd=parent_fd)


def _copy_tree_excl(src_dir_fd, dst_dir_fd):
    """Copy directory contents from src_dir_fd into a newly created dst_dir_fd
    without following symlinks or overwriting anything."""
    cloexec = getattr(os, "O_CLOEXEC", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    for child in os.listdir(src_dir_fd):
        cst = os.lstat(child, dir_fd=src_dir_fd)
        if stat.S_ISDIR(cst.st_mode):
            os.mkdir(child, 0o700, dir_fd=dst_dir_fd)
            s_sub = os.open(child, os.O_RDONLY | os.O_DIRECTORY | nofollow | cloexec, dir_fd=src_dir_fd)
            d_sub = os.open(child, os.O_RDONLY | os.O_DIRECTORY | nofollow | cloexec, dir_fd=dst_dir_fd)
            try:
                _copy_tree_excl(s_sub, d_sub)
                try:
                    os.fchmod(d_sub, stat.S_IMODE(cst.st_mode))
                except OSError:
                    pass
                try:
                    os.utime(d_sub, ns=(cst.st_atime_ns, cst.st_mtime_ns))
                except OSError:
                    pass
            finally:
                os.close(s_sub)
                os.close(d_sub)
        elif stat.S_ISLNK(cst.st_mode):
            os.symlink(os.readlink(child, dir_fd=src_dir_fd), child, dir_fd=dst_dir_fd)
        elif stat.S_ISREG(cst.st_mode):
            _copy_file_excl(src_dir_fd, child, dst_dir_fd, child)
        else:
            raise OSError(errno.EOPNOTSUPP, "Special file cannot be moved across filesystems")


def _move_dir_no_replace(src_fd, name, dst_fd, src_st):
    """Move directory src_fd/name to dst_fd/name atomically without replacing
    any existing file, symlink, or directory (even an empty one)."""
    cloexec = getattr(os, "O_CLOEXEC", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    os.mkdir(name, 0o700, dir_fd=dst_fd)
    src_sub = dst_sub = None
    try:
        src_sub = os.open(name, os.O_RDONLY | os.O_DIRECTORY | nofollow | cloexec, dir_fd=src_fd)
        dst_sub = os.open(name, os.O_RDONLY | os.O_DIRECTORY | nofollow | cloexec, dir_fd=dst_fd)
        same_fs = os.fstat(src_sub).st_dev == os.fstat(dst_sub).st_dev
        cross_fs = not same_fs
        if same_fs:
            moved = []
            try:
                for child in os.listdir(src_sub):
                    cst = os.lstat(child, dir_fd=src_sub)
                    if stat.S_ISDIR(cst.st_mode):
                        os.rename(child, child, src_dir_fd=src_sub, dst_dir_fd=dst_sub)
                        moved.append((child, True))
                    else:
                        os.link(child, child, src_dir_fd=src_sub, dst_dir_fd=dst_sub, follow_symlinks=False)
                        try:
                            os.unlink(child, dir_fd=src_sub)
                        except OSError:
                            try:
                                os.unlink(child, dir_fd=dst_sub)
                            except OSError:
                                pass
                            raise
                        moved.append((child, False))
            except OSError as exc:
                for child, is_dir in reversed(moved):
                    try:
                        if is_dir:
                            os.rename(child, child, src_dir_fd=dst_sub, dst_dir_fd=src_sub)
                        else:
                            os.link(child, child, src_dir_fd=dst_sub, dst_dir_fd=src_sub, follow_symlinks=False)
                            os.unlink(child, dir_fd=dst_sub)
                    except OSError:
                        pass
                if exc.errno == errno.EXDEV:
                    cross_fs = True
                else:
                    raise
        if cross_fs:
            _copy_tree_excl(src_sub, dst_sub)
        try:
            os.fchmod(dst_sub, stat.S_IMODE(src_st.st_mode))
        except OSError:
            pass
        try:
            os.utime(dst_sub, ns=(src_st.st_atime_ns, src_st.st_mtime_ns))
        except OSError:
            pass
    except BaseException:
        if src_sub is not None:
            os.close(src_sub)
            src_sub = None
        if dst_sub is not None:
            os.close(dst_sub)
            dst_sub = None
        try:
            _rmtree_fd(dst_fd, name)
        except OSError:
            pass
        raise
    else:
        os.close(src_sub)
        os.close(dst_sub)
        if cross_fs:
            _rmtree_fd(src_fd, name)
        else:
            os.rmdir(name, dir_fd=src_fd)


def move_no_replace(folder, name, dest):
    """Move folder/name into dest/name without ever overwriting an existing
    destination entry (neither same-filesystem nor cross-filesystem)."""
    cloexec = getattr(os, "O_CLOEXEC", 0)
    src_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | cloexec)
    dst_fd = None
    try:
        dst_fd = os.open(dest, os.O_RDONLY | os.O_DIRECTORY | cloexec)
        src_dir_st, dst_dir_st = os.fstat(src_fd), os.fstat(dst_fd)
        if (src_dir_st.st_dev, src_dir_st.st_ino) == (dst_dir_st.st_dev, dst_dir_st.st_ino):
            raise OSError(errno.EINVAL, "It is already there")
        st = os.lstat(name, dir_fd=src_fd)
        if stat.S_ISDIR(st.st_mode):
            _move_dir_no_replace(src_fd, name, dst_fd, st)
            return
        try:
            os.link(name, name, src_dir_fd=src_fd, dst_dir_fd=dst_fd, follow_symlinks=False)
        except OSError as exc:
            if exc.errno not in (errno.EXDEV, errno.EPERM, errno.EOPNOTSUPP, errno.ENOTSUP, errno.EMLINK):
                raise
            if stat.S_ISLNK(st.st_mode):
                os.symlink(os.readlink(name, dir_fd=src_fd), name, dir_fd=dst_fd)
            elif stat.S_ISREG(st.st_mode):
                _copy_file_excl(src_fd, name, dst_fd, name)
            else:
                raise
            os.unlink(name, dir_fd=src_fd)
            return
        try:
            os.unlink(name, dir_fd=src_fd)
        except OSError:
            try:
                os.unlink(name, dir_fd=dst_fd)
            except OSError:
                pass
            raise
    finally:
        os.close(src_fd)
        if dst_fd is not None:
            os.close(dst_fd)


def cmd_move(setting, _old_days, args):
    if len(args) != 2:
        return {"ok": False, "error": "move takes a path and a folder"}
    found, error = checked_path(setting, args[0])
    if not found:
        return {"ok": False, "error": error}
    folder, real = found
    if os.path.dirname(real) != folder:
        return {"ok": False, "error": "Only entries directly in %s are moved" % display_path(folder)}
    dest = args[1]
    if dest.startswith("~/") or dest == "~":
        dest = home() + dest[1:]
    if not dest.startswith("/") or not valid_text(dest):
        return {"ok": False, "error": "The destination must be an absolute folder"}
    dest = os.path.realpath(dest)
    if not os.path.isdir(dest):
        return {"ok": False, "error": "%s is not a folder" % display_path(dest)}
    if dest == folder or inside(dest, real):
        return {"ok": False, "error": "It is already there"}
    name = os.path.basename(real)
    target = os.path.join(dest, name)
    try:
        move_no_replace(folder, name, dest)
    except FileExistsError:
        return {"ok": False, "error": "%s already has a %s" % (display_path(dest), clean_name(name))}
    except OSError as exc:
        return {"ok": False, "error": clean(exc.strerror or "Could not move it", 200)}
    return {"ok": True, "path": target, "message": "Moved to " + display_path(dest)}


def cmd_verify(setting, _old_days, args):
    if len(args) != 3:
        return {"ok": False, "error": "verify takes path, stamp, and action"}
    raw_path, expected_stamp, expected_action = args
    if expected_action not in ("open", "folder", "text"):
        return {"ok": False, "blocked": True, "error": "Unsupported open action"}
    if not isinstance(expected_stamp, str) or not STAMP_RE.fullmatch(expected_stamp):
        return {"ok": False, "changed": True, "error": "Missing file identity; check it again"}
    folder = resolve_dir(setting)
    if folder is None:
        return {"ok": False, "error": "No download folder"}
    if not isinstance(raw_path, str) or not raw_path.startswith("/") or not valid_text(raw_path):
        return {"ok": False, "error": "Give an absolute path"}
    parent, name = os.path.split(raw_path)
    if not name or name in (".", "..") or "/" in name or os.path.realpath(parent) != folder:
        return {"ok": False, "error": "Only entries directly in %s can be opened" % display_path(folder)}
    cloexec = getattr(os, "O_CLOEXEC", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    nonblock = getattr(os, "O_NONBLOCK", 0)
    dir_fd = fd = None
    try:
        dir_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | cloexec)
        try:
            lst = os.lstat(name, dir_fd=dir_fd)
        except FileNotFoundError:
            return {"ok": False, "changed": True, "error": "No such file"}
        if stat.S_ISLNK(lst.st_mode):
            return {"ok": False, "blocked": True, "action": "sheet", "error": "Not opened: it is a link"}
        if stat.S_ISDIR(lst.st_mode):
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | nofollow | cloexec, dir_fd=dir_fd)
        elif stat.S_ISREG(lst.st_mode):
            fd = os.open(name, os.O_RDONLY | nofollow | nonblock | cloexec, dir_fd=dir_fd)
        else:
            return {"ok": False, "blocked": True, "action": "sheet", "error": "Not opened: it is a special file"}
        st = os.fstat(fd)
        actual_stamp = file_stamp(st)
        if actual_stamp != expected_stamp:
            return {"ok": False, "changed": True, "stamp": actual_stamp,
                    "error": "Not opened: the file changed since it was listed"}
        real = os.path.join(folder, name)
        origin = origin_of(real, fd=fd)
        t = qbt_torrents(folder).get(name)
        if t:
            origin["torrent"] = t["title"]
        result = analyze(real, st, origin, detail=False, fd=fd if stat.S_ISREG(st.st_mode) else None)
        st_after = os.fstat(fd)
        lst_after = os.lstat(name, dir_fd=dir_fd)
        if (file_stamp(st_after) != expected_stamp
                or file_stamp(lst_after) != expected_stamp
                or (lst_after.st_dev, lst_after.st_ino) != (st_after.st_dev, st_after.st_ino)):
            return {"ok": False, "changed": True, "stamp": file_stamp(lst_after),
                    "error": "Not opened: the file changed since it was listed"}
        how = open_action_of(name, st_after, result)
        verdict = result.get("verdict", "safe")
        if how == "sheet":
            msg = "Not opened: it looks dangerous" if verdict == "danger" else "Not opened: it would run as a program"
            return {"ok": False, "blocked": True, "action": "sheet", "verdict": verdict, "error": msg}
        if how != expected_action:
            return {"ok": False, "changed": True, "action": how, "verdict": verdict,
                    "error": "Not opened: the file changed since it was listed"}
        return {"ok": True, "action": how, "path": real, "stamp": expected_stamp, "verdict": verdict}
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return {"ok": False, "blocked": True, "action": "sheet", "error": "Not opened: it is a link"}
        return {"ok": False, "error": clean(exc.strerror or "Could not verify the file", 200)}
    finally:
        if fd is not None:
            os.close(fd)
        if dir_fd is not None:
            os.close(dir_fd)


COMMANDS = {"watch": cmd_watch, "check": cmd_check, "move": cmd_move, "verify": cmd_verify}


def main(argv):
    setting, old_days = "", 30
    while argv and argv[0].startswith("--"):
        if len(argv) < 2:
            break
        if argv[0] == "--dir":
            setting = argv[1]
        elif argv[0] == "--old-days" and re.fullmatch(r"[0-9]{1,4}", argv[1]) and 1 <= int(argv[1]) <= 3650:
            old_days = int(argv[1])
        else:
            break
        argv = argv[2:]
    if not argv or argv[0] not in COMMANDS:
        emit({"ok": False, "error": "usage: downloads.py [--dir D] [--old-days N] " + "|".join(COMMANDS)})
        return 2
    result = COMMANDS[argv[0]](setting, old_days, argv[1:])
    if result is None:
        return 0
    emit(result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
