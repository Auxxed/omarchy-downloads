.pragma library

// Decisions and wording for the Downloads panel, kept out of the QML so
// node can test them (tests/test_downloads.js).

var MAX_ROWS = 200
var MAX_REASONS = 12
var DAY = 86400000

// Material Design glyphs from the Nerd Font, checked against the font.
var GLYPH = {
  tray: "\u{F0120}",
  shieldAlert: "\u{F0ECC}",
  shieldCheck: "\u{F0CC8}",
  shieldLook: "\u{F0ECD}",
  folder: "\u{F024B}",
  file: "\u{F0214}",
  image: "\u{F021F}",
  video: "\u{F022B}",
  audio: "\u{F0223}",
  pdf: "\u{F0226}",
  document: "\u{F0219}",
  archive: "\u{F05C4}",
  program: "\u{F08C6}",
  script: "\u{F022E}",
  package: "\u{F03D7}",
  disk: "\u{F05EE}",
  torrent: "\u{F0347}",
  text: "\u{F021A}",
  link: "\u{F0339}",
  open: "\u{F03CC}",
  reveal: "\u{F0770}",
  copy: "\u{F018F}",
  copyFile: "\u{F1265}",
  move: "\u{F0252}",
  trash: "\u{F01B4}",
  alert: "\u{F0028}",
  up: "\u{F0143}",
  down: "\u{F0140}"
}

var GROUPS = ["folder", "file", "image", "video", "audio", "pdf", "document", "archive", "program",
              "script", "package", "disk", "torrent", "text"]
var VERDICTS = ["safe", "look", "danger"]
var LEVELS = ["danger", "caution", "info"]

var FILTERS = [
  { value: "all", label: "All" },
  { value: "new", label: "New", tooltip: "Arrived since you last opened this" },
  { value: "look", label: "Look first", tooltip: "Look first or Danger" },
  { value: "old", label: "Old", tooltip: "Older than the cleanup age" }
]

// Text for sinks that are not pinned to plain text (bar tooltip,
// notifications, CAPS lines): no markup characters, controls or bidi marks.
function plain(value, limit, keepLines) {
  var s = String(value === undefined || value === null ? "" : value)
  s = s.replace(/[<>&\u0000-\u0009\u000b-\u001f\u007f-\u009f\u061C\u200B-\u200F\u202A-\u202E\u2060-\u2069\uFEFF]/g, "")
  if (!keepLines) s = s.replace(/\n/g, " ")
  return s.slice(0, limit || 200)
}

// A script line for a PlainText sink: shown as written (& < > kept), only
// controls and bidi marks removed, capped.
function lineText(value) {
  var s = String(value === undefined || value === null ? "" : value)
  return s.replace(/[\u0000-\u0008\u000a-\u001f\u007f-\u009f\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]/g, "").slice(0, 200)
}

// One line for a notification: plain, capped, and never read as an option.
function noticeText(value, limit) {
  return plain(value, limit || 200).replace(/^[\s-]+/, "")
}

function num(value, low, high, fallback) {
  if (typeof value !== "number" || !isFinite(value)) return fallback
  return value >= low && value <= high ? value : fallback
}

function whole(value, high) {
  return Math.floor(num(value, 0, high || 1e18, 0))
}

// ---------------------------------------------------------------- numbers

function bytes(n) {
  var v = Number(n)
  if (!isFinite(v) || v < 0) return "0 B"
  var units = ["B", "KB", "MB", "GB", "TB", "PB"]
  var i = 0
  while (v >= 1000 && i < units.length - 1) { v /= 1000; i++ }
  if (i > 0 && v >= 999.95 && i < units.length - 1) { v /= 1000; i++ }
  return (i === 0 || v >= 100 ? Math.round(v) : v.toFixed(1)) + " " + units[i]
}

// How long ago: "just now", "12m", "1h 12m", "3d 4h", "45d".
function age(ms, now) {
  var s = Math.floor((Number(now) - Number(ms)) / 1000)
  if (!isFinite(s)) return ""
  if (s < 60) return "just now"
  var m = Math.floor(s / 60)
  if (m < 60) return m + "m"
  var h = Math.floor(m / 60)
  if (h < 24) return h + "h" + (m % 60 ? " " + (m % 60) + "m" : "")
  var d = Math.floor(h / 24)
  if (d < 7) return d + "d" + (h % 24 ? " " + (h % 24) + "h" : "")
  return d + "d"
}

// ------------------------------------------------------------- the report

function cleanReason(raw, detail) {
  if (!raw || typeof raw !== "object" || LEVELS.indexOf(raw.level) < 0) return null
  var out = { level: raw.level, text: plain(raw.text, 240) }
  if (out.text === "") return null
  if (detail) {
    out.lines = []
    var lines = raw.lines
    for (var i = 0; lines && i < lines.length && out.lines.length < 8; i++) {
      var l = lines[i]
      if (!l || typeof l !== "object") continue
      out.lines.push({ n: whole(l.n, 1e9), text: lineText(l.text) })
    }
    out.more = whole(raw.more, 1e9)
  }
  return out
}

function cleanOrigin(raw) {
  var o = raw && typeof raw === "object" ? raw : {}
  return {
    url: plain(o.url, 300),
    host: plain(o.host, 80),
    referrer: plain(o.referrer, 300),
    referrerHost: plain(o.referrerHost, 80),
    torrent: plain(o.torrent, 200)
  }
}

function cleanFile(raw, detail) {
  if (!raw || typeof raw !== "object") return null
  var name = plain(raw.name, 300)
  var path = typeof raw.path === "string" ? raw.path : ""
  if (name === "" || path.charAt(0) !== "/" || /[\n\r\u0000]/.test(path) || path.length > 4096) return null
  var reasons = []
  var list = raw.reasons
  for (var i = 0; list && i < list.length && reasons.length < MAX_REASONS; i++) {
    var r = cleanReason(list[i], detail)
    if (r) reasons.push(r)
  }
  var verdict = VERDICTS.indexOf(raw.verdict) >= 0 ? raw.verdict : "safe"
  return {
    name: name,
    path: path,
    id: typeof raw.id === "string" && /^[0-9]{1,24}:[0-9]{1,24}$/.test(raw.id) ? raw.id : path,
    size: whole(raw.size),
    mtime: whole(raw.mtime, 1e14),
    arrived: whole(raw.arrived, 1e14),
    isDir: raw.isDir === true,
    isLink: raw.isLink === true,
    exec: raw.exec === true,
    settled: raw.settled !== false,
    kind: /^[a-z0-9]{1,16}$/.test(String(raw.kind)) ? String(raw.kind) : "unknown",
    group: GROUPS.indexOf(raw.group) >= 0 ? raw.group : "file",
    label: plain(raw.label, 80),
    summary: plain(raw.summary, 240),
    verdict: verdict,
    reasons: reasons,
    embedded: whole(raw.embedded),
    origin: cleanOrigin(raw.origin)
  }
}

function emptyScan() {
  return {
    ok: false, error: "", dir: "", display: "", files: [], total: 0, hidden: 0, partials: 0,
    old: { count: 0, bytes: 0, days: 30 }, seenAt: 0, now: 0, arrived: []
  }
}

// The daemon's report, checked again on this side of the process boundary.
function cleanScan(msg) {
  var out = emptyScan()
  if (!msg || typeof msg !== "object" || msg.type !== "scan") {
    out.error = "The watcher stopped unexpectedly"
    return out
  }
  out.seenAt = whole(msg.seenAt, 1e14)
  out.now = whole(msg.now, 1e14)
  if (msg.ok !== true) {
    out.error = plain(msg.error, 200) || "The download folder could not be read"
    return out
  }
  out.ok = true
  out.dir = typeof msg.dir === "string" && msg.dir.charAt(0) === "/" ? plain(msg.dir, 1000) : ""
  out.display = plain(msg.display, 200) || out.dir
  var list = msg.files
  for (var i = 0; list && i < list.length && out.files.length < MAX_ROWS; i++) {
    var f = cleanFile(list[i], false)
    if (f) out.files.push(f)
  }
  out.files = sortFiles(out.files)
  out.total = whole(msg.total, 1e7)
  out.hidden = whole(msg.hidden, 1e7)
  out.partials = whole(msg.partials, 1e7)
  var o = msg.old && typeof msg.old === "object" ? msg.old : {}
  out.old = { count: whole(o.count, 1e7), bytes: whole(o.bytes), days: Math.max(1, whole(o.days, 3650)) || 30 }
  var arrived = msg.arrived
  for (var j = 0; arrived && j < arrived.length && out.arrived.length < 20; j++) {
    var a = cleanFile(arrived[j], false)
    if (a) out.arrived.push(a)
  }
  return out
}

// A detail answer from `downloads.py check`.
function cleanCheck(msg) {
  if (!msg || typeof msg !== "object") return { ok: false, error: "The check stopped unexpectedly" }
  if (msg.ok !== true) return { ok: false, error: plain(msg.error, 200) || "The check failed", path: plain(msg.path, 300) }
  var f = cleanFile(msg, true)
  if (!f) return { ok: false, error: "The check answered nonsense" }
  f.ok = true
  f.lines = whole(msg.lines, 1e9)
  return f
}

// ---------------------------------------------------------------- the list

// Newest first; the same moment sorts by name so the list never shuffles.
function sortFiles(files) {
  return (files || []).slice(0).sort(function(a, b) {
    if (b.mtime !== a.mtime) return b.mtime - a.mtime
    return a.name < b.name ? -1 : (a.name > b.name ? 1 : 0)
  })
}

function isNew(f, seenAt) {
  return !!f && f.settled && f.arrived > seenAt
}

function isOld(f, now, days) {
  return !!f && f.mtime > 0 && f.mtime < Number(now) - Math.max(1, days || 30) * DAY
}

function cleanFilter(value) {
  for (var i = 0; i < FILTERS.length; i++) if (FILTERS[i].value === value) return value
  return "all"
}

function filterRows(files, filter, seenAt, now, days) {
  var out = []
  for (var i = 0; files && i < files.length; i++) {
    var f = files[i]
    if (filter === "new" && !isNew(f, seenAt)) continue
    if (filter === "look" && f.verdict === "safe") continue
    if (filter === "old" && !isOld(f, now, days)) continue
    out.push(f)
  }
  return out
}

function newCount(files, seenAt) {
  var n = 0
  for (var i = 0; files && i < files.length; i++) if (isNew(files[i], seenAt)) n++
  return n
}

function countVerdict(files, verdict) {
  var n = 0
  for (var i = 0; files && i < files.length; i++) if (files[i].verdict === verdict) n++
  return n
}

// A Danger file that arrived in the last day is worth the urgent colour.
function recentDanger(files, now) {
  for (var i = 0; files && i < files.length; i++) {
    var f = files[i]
    if (f.verdict === "danger" && Math.max(f.arrived, f.mtime) > Number(now) - DAY) return f
  }
  return null
}

function totalBytes(files) {
  var n = 0
  for (var i = 0; files && i < files.length; i++) n += files[i].size
  return n
}

// ------------------------------------------------------------------ verdicts

var CHIPS = {
  safe: { label: "Safe-looking", tone: "dim", glyph: GLYPH.shieldCheck },
  look: { label: "Look first", tone: "accent", glyph: GLYPH.shieldLook },
  danger: { label: "Danger", tone: "urgent", glyph: GLYPH.shieldAlert }
}

function chip(verdict) {
  return CHIPS[verdict] || CHIPS.safe
}

var GROUP_GLYPH = {
  folder: GLYPH.folder, image: GLYPH.image, video: GLYPH.video, audio: GLYPH.audio, pdf: GLYPH.pdf,
  document: GLYPH.document, archive: GLYPH.archive, program: GLYPH.program, script: GLYPH.script,
  package: GLYPH.package, disk: GLYPH.disk, torrent: GLYPH.torrent, text: GLYPH.text, file: GLYPH.file
}

function iconFor(f) {
  if (!f) return GLYPH.file
  if (f.isLink) return GLYPH.link
  if (f.isDir) return GLYPH.folder
  return GROUP_GLYPH[f.group] || GLYPH.file
}

// Where it came from, short: the site's host, or qBittorrent.
function originText(f) {
  if (!f || !f.origin) return ""
  if (f.origin.torrent) return "torrent"
  return f.origin.host || f.origin.referrerHost || ""
}

// The long form for a tooltip: the full URL or the torrent's name.
function originTip(f) {
  if (!f || !f.origin) return ""
  if (f.origin.torrent) return "From qBittorrent: " + f.origin.torrent
  if (f.origin.url) return f.origin.url + (f.origin.referrer ? "\nvia " + f.origin.referrer : "")
  if (f.origin.referrer) return "via " + f.origin.referrer
  return ""
}

// The line under a file's name.
function detail(f, now) {
  if (!f) return ""
  var parts = []
  if (!f.isDir) parts.push(bytes(f.size))
  parts.push(age(f.mtime, now))
  var o = originText(f)
  if (o) parts.push(o)
  return parts.join(" · ")
}

// What "open" means for a file. Nothing runnable is ever handed to
// xdg-open: scripts open as text, programs show the safety sheet.
var RUNNABLE_KINDS = ["elf", "appimage", "pe", "macho", "lnk", "jar", "desktop", "deb", "rpm", "apk", "ole"]
var RUNNABLE_EXT = /\.(exe|msi|bat|cmd|com|scr|ps1|vbs|vbe|wsf|hta|lnk|jar|appimage|run|bin|desktop|sh|bash|zsh|py|pl|rb|deb|rpm|apk|flatpakref)$/i

function openAction(f) {
  if (!f) return "none"
  if (f.isDir) return "folder"
  if (f.verdict === "danger") return "sheet"
  if (f.group === "script" || f.kind === "script" || f.kind === "desktop") return "text"
  if (f.group === "program" || f.group === "package" || RUNNABLE_KINDS.indexOf(f.kind) >= 0 && f.kind !== "ole") return "sheet"
  if (RUNNABLE_EXT.test(f.name)) return f.kind === "text" ? "text" : "sheet"
  if (f.exec) return "sheet"
  if (f.kind === "ole" && /\.msi$/i.test(f.name)) return "sheet"
  return "open"
}

function openLabel(f) {
  var a = openAction(f)
  if (a === "folder") return "Open folder"
  if (a === "text") return "View as text"
  if (a === "sheet") return "Won't open"
  return "Open"
}

// Folders a file can go to: the setting first, then the XDG folder for its
// type. Paths stay in ~ form; the bridge expands and checks them.
function moveTargets(f, moveTo) {
  var out = []
  var first = String(moveTo || "").trim()
  if (/^(~|\/)/.test(first) && !/[\n\r\u0000]/.test(first) && first.length <= 1000) out.push(first.replace(/\/+$/, "") || "/")
  if (f) {
    var byGroup = { image: "~/Pictures", video: "~/Videos", audio: "~/Music", pdf: "~/Documents", document: "~/Documents" }
    var extra = byGroup[f.group]
    if (extra && out.indexOf(extra) < 0) out.push(extra)
  }
  return out
}

function shortFolder(path) {
  var s = String(path || "")
  var cut = s.lastIndexOf("/")
  return cut >= 0 && cut < s.length - 1 ? s.slice(cut + 1) : s
}

// A file URI for text/uri-list: each segment percent-encoded, so a newline
// in a name can never split one entry into two.
function fileUrl(path) {
  var parts = String(path || "").split("/")
  for (var i = 0; i < parts.length; i++) parts[i] = encodeURIComponent(parts[i])
  return "file://" + parts.join("/")
}

// ------------------------------------------------------------------ wording

function statusLine(scan, now) {
  if (!scan || !scan.ok) return scan && scan.error ? scan.error : "Starting"
  var files = scan.files
  if (scan.total === 0) return scan.partials > 0 ? scan.partials + " downloading" : "Empty"
  var parts = [scan.total + (scan.total === 1 ? " item" : " items")]
  var danger = countVerdict(files, "danger")
  var look = countVerdict(files, "look")
  if (danger > 0) parts.push(danger + " danger")
  if (look > 0) parts.push(look + " to look at")
  if (scan.partials > 0) parts.push(scan.partials + " downloading")
  return parts.join(" · ")
}

// What the bar button shows.
function barState(scan, now, showCount) {
  var files = scan && scan.ok ? scan.files : []
  if (recentDanger(files, now)) return { glyph: GLYPH.shieldAlert, text: "", tone: "urgent" }
  var n = scan && scan.ok ? newCount(files, scan.seenAt) : 0
  if (n > 0) return { glyph: GLYPH.tray, text: showCount ? String(n) : "", tone: "accent" }
  if (scan && scan.ok && scan.partials > 0) return { glyph: GLYPH.tray, text: "", tone: "fg" }
  return { glyph: GLYPH.tray, text: "", tone: "dim" }
}

function tooltip(scan, now) {
  if (!scan || !scan.ok) return "Downloads\n" + plain(scan && scan.error ? scan.error : "Starting", 120)
  var lines = ["Downloads · " + statusLine(scan, now).toLowerCase()]
  var n = newCount(scan.files, scan.seenAt)
  if (n > 0) lines[0] += " · " + n + " new"
  for (var i = 0; i < scan.files.length && i < 3; i++) {
    var f = scan.files[i]
    var tag = f.verdict === "safe" ? "" : " · " + chip(f.verdict).label
    lines.push(plain(f.name, 48) + " · " + (f.isDir ? "" : bytes(f.size) + " · ") + age(f.mtime, now) + tag)
  }
  if (scan.files.length === 0) lines.push(scan.display + " is empty")
  return plain(lines.join("\n"), 600, true)
}

function oldLine(old) {
  if (!old || old.count === 0) return ""
  return old.count + (old.count === 1 ? " file" : " files") + " older than " + old.days + " days · " + bytes(old.bytes)
}

// The notification for what just landed.
function arrivalNotice(rows) {
  if (!rows || rows.length === 0) return null
  var danger = null, look = null
  for (var i = 0; i < rows.length; i++) {
    if (rows[i].verdict === "danger" && !danger) danger = rows[i]
    if (rows[i].verdict === "look" && !look) look = rows[i]
  }
  var urgency = danger ? "critical" : "normal"
  var glyph = danger ? GLYPH.shieldAlert : GLYPH.tray
  if (rows.length === 1) {
    var f = rows[0]
    var body = f.verdict === "safe" ? f.label : chip(f.verdict).label + ": " + f.summary
    return {
      headline: noticeText("Downloaded: " + f.name + (f.isDir ? "" : " · " + bytes(f.size)), 120),
      body: noticeText(body, 240),
      urgency: urgency,
      glyph: glyph
    }
  }
  var names = []
  for (var j = 0; j < rows.length && j < 3; j++) names.push(rows[j].name)
  var flagged = danger || look
  return {
    headline: noticeText(rows.length + " downloads · " + bytes(totalBytes(rows)), 120),
    body: noticeText(names.join(", ") + (rows.length > 3 ? ", and more" : "")
      + (flagged ? ". " + chip(flagged.verdict).label + ": " + flagged.name : ""), 240),
    urgency: urgency,
    glyph: glyph
  }
}

// A path from IPC `check`: trimmed, absolute, one line, bounded. The bridge
// still resolves symlinks and refuses anything outside the folder.
function cleanCheckArg(value) {
  var s = String(value === undefined || value === null ? "" : value).replace(/^\s+|\s+$/g, "")
  if (s === "" || s.length > 4096 || s.charAt(0) !== "/") return ""
  if (/[\u0000-\u001f\u007f]/.test(s)) return ""
  return s
}

// How long to wait before restarting a watcher that died: 1, 2, 4 ... 60 s.
function backoff(failures) {
  var n = whole(failures, 100)
  return Math.min(60000, 1000 * Math.pow(2, Math.max(0, n - 1)))
}

// What `status` says over IPC.
function statusJson(scan, now, seenAt) {
  var files = scan && scan.ok ? scan.files : []
  var newest = []
  for (var i = 0; i < files.length && i < 5; i++) {
    newest.push({ name: files[i].name, verdict: files[i].verdict, size: files[i].size, age: age(files[i].mtime, now) })
  }
  return {
    ok: !!(scan && scan.ok),
    folder: scan ? scan.dir : "",
    items: scan ? scan.total : 0,
    newCount: newCount(files, seenAt),
    danger: countVerdict(files, "danger"),
    look: countVerdict(files, "look"),
    downloading: scan ? scan.partials : 0,
    old: scan ? scan.old : { count: 0, bytes: 0, days: 30 },
    newest: newest,
    error: scan && !scan.ok ? scan.error : ""
  }
}
