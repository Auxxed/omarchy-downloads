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
  down: "\u{F0140}",
  turbo: "\u{F0463}",
  pause: "\u{F03E4}",
  play: "\u{F040A}",
  retry: "\u{F0450}",
  cancel: "\u{F0156}",
  key: "\u{F0306}",
  addon: "\u{F0431}"
}

var GROUPS = ["folder", "file", "image", "video", "audio", "pdf", "document", "archive", "program",
              "script", "package", "disk", "torrent", "text"]
var VERDICTS = ["safe", "look", "danger"]
var LEVELS = ["danger", "caution", "info"]
var _GROUP_SET = { folder: 1, file: 1, image: 1, video: 1, audio: 1, pdf: 1, document: 1, archive: 1,
                   program: 1, script: 1, package: 1, disk: 1, torrent: 1, text: 1 }
var _VERDICT_SET = { safe: 1, look: 1, danger: 1 }
var _LEVEL_SET = { danger: 1, caution: 1, info: 1 }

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
  if (ms === null || ms === undefined || ms === "" || typeof ms === "boolean"
      || now === null || now === undefined || now === "" || typeof now === "boolean") return ""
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
  if (!raw || typeof raw !== "object" || !_LEVEL_SET.hasOwnProperty(raw.level)) return null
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

var STAMP_RE = /^[0-9]{1,24}:[0-9]{1,24}:[0-9]{1,24}:[0-9]{1,24}:[0-9]{1,24}:[0-9]{1,12}$/
var _OPEN_ACTIONS = { open: 1, folder: 1, text: 1, sheet: 1 }

function validStamp(value) {
  return typeof value === "string" && STAMP_RE.test(value)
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
  var verdict = _VERDICT_SET.hasOwnProperty(raw.verdict) ? raw.verdict : "safe"
  return {
    name: name,
    path: path,
    id: typeof raw.id === "string" && /^[0-9]{1,24}:[0-9]{1,24}$/.test(raw.id) ? raw.id : path,
    stamp: validStamp(raw.stamp) ? raw.stamp : "",
    size: whole(raw.size),
    mtime: whole(raw.mtime, 1e14),
    arrived: whole(raw.arrived, 1e14),
    isDir: raw.isDir === true,
    isLink: raw.isLink === true,
    exec: raw.exec === true,
    settled: raw.settled !== false,
    kind: /^[a-z0-9]{1,16}$/.test(String(raw.kind)) ? String(raw.kind) : "unknown",
    group: _GROUP_SET.hasOwnProperty(raw.group) ? raw.group : "file",
    label: plain(raw.label, 80),
    summary: plain(raw.summary, 240),
    verdict: verdict,
    reasons: reasons,
    embedded: whole(raw.embedded),
    took: num(raw.took, 0, 90 * 86400, 0),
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

// A verification answer from `downloads.py verify` right before opening.
function cleanOpenVerify(msg) {
  if (!msg || typeof msg !== "object") {
    return { ok: false, action: "", path: "", stamp: "", changed: false, blocked: false, error: "Could not verify the file before opening" }
  }
  var action = typeof msg.action === "string" && _OPEN_ACTIONS.hasOwnProperty(msg.action) ? msg.action : ""
  var path = typeof msg.path === "string" && msg.path.charAt(0) === "/" && !/[\n\r\u0000]/.test(msg.path) && msg.path.length <= 4096 ? msg.path : ""
  var stamp = validStamp(msg.stamp) ? msg.stamp : ""
  var ok = msg.ok === true && (action === "open" || action === "folder" || action === "text") && path !== "" && stamp !== ""
  return {
    ok: ok,
    action: action,
    path: path,
    stamp: stamp,
    changed: msg.changed === true,
    blocked: msg.blocked === true,
    error: ok ? "" : (plain(msg.error, 200) || "Could not verify the file before opening")
  }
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

// Where the cursor goes when the list changes under it: it stays on the same
// file, so a key press never lands on a neighbour because something arrived.
// A file that left the list hands its place to the next one.
function keepCursor(rows, path, index) {
  if (index < 0) return -1
  for (var i = 0; i < rows.length; i++) if (rows[i].path === path) return i
  return Math.min(index, rows.length - 1)
}

// What the bar counts: new since you last looked, and no older than a day.
// A count that stays lit for weeks stops meaning anything.
function freshCount(files, seenAt, now) {
  var n = 0
  var cut = Number(now) - DAY
  for (var i = 0; files && i < files.length; i++) if (isNew(files[i], seenAt) && files[i].arrived > cut) n++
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

// A link short enough to read on one line: a long one keeps its start (the
// site and where the path begins) and its end. Download links are often a
// few hundred characters of token, which no tooltip or sheet can wrap.
function shortUrl(url, limit) {
  var s = String(url === undefined || url === null ? "" : url)
  var max = Math.max(16, limit || 96)
  if (s.length <= max) return s
  var tail = Math.floor(max / 4)
  return s.slice(0, max - tail - 1) + "…" + s.slice(s.length - tail)
}

// The long form for a tooltip: the link or the torrent's name.
function originTip(f) {
  if (!f || !f.origin) return ""
  if (f.origin.torrent) return "From qBittorrent: " + f.origin.torrent
  if (f.origin.url) return shortUrl(f.origin.url) + (f.origin.referrer ? "\nvia " + shortUrl(f.origin.referrer, 92) : "")
  if (f.origin.referrer) return "via " + shortUrl(f.origin.referrer, 92)
  return ""
}

// How long a download took, when the bridge saw it start: "took 6m 21s".
// Anything under a second is not worth a word.
function tookText(f) {
  return f && f.took >= 1 ? "took " + duration(f.took) : ""
}

// The long form, with the average: "Downloaded in 6m 21s · 187 MB/s on average".
function tookLine(f) {
  if (!f || !(f.took >= 1)) return ""
  return "Downloaded in " + duration(f.took) + (!f.isDir && f.size > 0 ? " · " + rate(f.size / f.took) + " on average" : "")
}

// The line under a file's name.
function detail(f, now) {
  if (!f) return ""
  var parts = []
  if (!f.isDir) parts.push(bytes(f.size))
  if (tookText(f)) parts.push(tookText(f))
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
  if (f.isLink || f.kind === "link") return "sheet"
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

// What the bar button shows. turbo is the Turbo picture, or null when
// Turbo is off.
function barState(scan, now, showCount, turbo) {
  var files = scan && scan.ok ? scan.files : []
  if (recentDanger(files, now)) return { glyph: GLYPH.shieldAlert, text: "", tone: "urgent" }
  if (turbo && turboFailed(turbo)) return { glyph: GLYPH.turbo, text: "", tone: "urgent" }
  if (turbo && turboActive(turbo) > 0) return { glyph: GLYPH.turbo, text: barRate(turbo.speed), tone: "accent" }
  var n = scan && scan.ok ? freshCount(files, scan.seenAt, now) : 0
  if (n > 0) return { glyph: GLYPH.tray, text: showCount ? String(n) : "", tone: "accent" }
  if (scan && scan.ok && scan.partials > 0) return { glyph: GLYPH.tray, text: "", tone: "fg" }
  return { glyph: GLYPH.tray, text: "", tone: "dim" }
}

function tooltip(scan, now, turbo) {
  if (!scan || !scan.ok) return "Downloads\n" + plain(scan && scan.error ? scan.error : "Starting", 120)
  var lines = ["Downloads · " + statusLine(scan, now).toLowerCase()]
  var running = turbo ? turbo.downloads.filter(function(d) { return d.status === "active" }) : []
  if (running.length > 0) {
    lines.push("Turbo · " + rate(turbo.speed))
    for (var t = 0; t < running.length && t < 3; t++) {
      var eta = etaText(running[t])
      lines.push(plain(running[t].name, 40) + " · " + percent(running[t]) + (eta ? " · " + eta : ""))
    }
  }
  if (turbo && turboFailed(turbo)) lines.push("Turbo · a download stopped; open to retry")
  var n = freshCount(scan.files, scan.seenAt, now)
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
    if (tookLine(f)) body += ". " + tookLine(f)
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
    var row = { name: files[i].name, verdict: files[i].verdict, size: files[i].size, age: age(files[i].mtime, now) }
    if (files[i].took >= 1) row.tookSeconds = Math.round(files[i].took)
    newest.push(row)
  }
  return {
    ok: !!(scan && scan.ok),
    folder: scan ? scan.dir : "",
    items: scan ? scan.total : 0,
    newCount: freshCount(files, seenAt, now),
    danger: countVerdict(files, "danger"),
    look: countVerdict(files, "look"),
    downloading: scan ? scan.partials : 0,
    old: scan ? scan.old : { count: 0, bytes: 0, days: 30 },
    newest: newest,
    error: scan && !scan.ok ? scan.error : ""
  }
}

// ------------------------------------------------------------------ turbo
//
// Big downloads over many connections, through aria2 (bridge/turbo.py
// watch). The browser add-on hands them over; the bridge tunes them.

var ADDON_URL = "https://addons.mozilla.org/firefox/addon/aria2-extension/"
var CHROME_ADDON_URL = "https://chromewebstore.google.com/detail/hnenidncmoeebipinjdfniagjnfjbapi"
// Chrome's add-on settings need this once: aria2 calls itself Firefox
// otherwise. The bridge brings the version up to date on every download.
var CHROME_UA_LINE = "user-agent: Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
var INSTALL_COMMAND = "sudo pacman -S aria2"
var TURBO_UNIT = "auxxed-turbo.service"
var TURBO_STATUSES = ["active", "waiting", "paused", "error"]
var TURBO_VERBS = ["pause", "resume", "cancel", "retry", "clear"]
var TUNE_PHASES = ["warm", "measure", "settled", "off"]
var GID = /^[0-9a-f]{16}$/
var MAX_TURBO = 40

function emptyTurbo() {
  return {
    ok: false, installed: false, configured: false, enabled: false, running: false, version: "", port: 0,
    speed: 0, addonSeen: false, hosts: 0, downloads: [], events: [], error: "", notice: ""
  }
}

function cleanTune(raw) {
  if (!raw || typeof raw !== "object" || TUNE_PHASES.indexOf(raw.phase) < 0) return null
  var tried = []
  for (var i = 0; raw.tried && i < raw.tried.length && tried.length < 8; i++) {
    var t = raw.tried[i]
    if (t && t.length === 2) tried.push([whole(t[0], 64), whole(t[1], 1e13)])
  }
  return {
    phase: raw.phase,
    level: whole(raw.level, 64),
    start: whole(raw.start, 64),
    learned: raw.learned === true,
    note: plain(raw.note, 120),
    tried: tried
  }
}

function cleanTurboRow(raw) {
  if (!raw || typeof raw !== "object" || !GID.test(String(raw.gid))) return null
  return {
    gid: String(raw.gid),
    name: plain(raw.name, 200) || "Starting",
    host: plain(raw.host, 80),
    status: TURBO_STATUSES.indexOf(raw.status) >= 0 ? raw.status : "waiting",
    total: whole(raw.total),
    done: whole(raw.done),
    speed: whole(raw.speed, 1e12),
    conns: whole(raw.conns, 64),
    level: whole(raw.level, 64),
    torrent: raw.torrent === true,
    error: plain(raw.error, 200),
    tune: cleanTune(raw.tune)
  }
}

// The watcher's line, checked again on this side of the process boundary.
function cleanTurbo(msg) {
  var out = emptyTurbo()
  if (!msg || typeof msg !== "object" || msg.type !== "turbo") return out
  out.ok = true
  out.installed = msg.installed === true
  out.configured = msg.configured === true
  out.enabled = msg.enabled === true
  out.running = msg.running === true
  out.version = /^[0-9.]{1,20}$/.test(String(msg.version)) ? String(msg.version) : ""
  out.port = whole(msg.port, 65535)
  out.speed = whole(msg.speed, 1e12)
  out.addonSeen = msg.addonSeen === true
  out.hosts = whole(msg.hosts, 1e6)
  out.error = plain(msg.error, 200)
  out.notice = plain(msg.notice, 200)
  var list = msg.downloads
  for (var i = 0; list && i < list.length && out.downloads.length < MAX_TURBO; i++) {
    var d = cleanTurboRow(list[i])
    if (d) out.downloads.push(d)
  }
  var events = msg.events
  for (var j = 0; events && j < events.length && out.events.length < 10; j++) {
    var e = events[j]
    if (e && typeof e === "object" && e.kind === "error")
      out.events.push({ kind: "error", name: plain(e.name, 200), message: plain(e.message, 200) })
  }
  return out
}

// Where Turbo stands: starting (no word yet), missing (no aria2), setup,
// stopped (set up, aria2 not answering) or ready.
function turboStage(t) {
  if (!t || !t.ok) return "starting"
  if (!t.installed) return "missing"
  if (!t.configured) return "setup"
  if (!t.running) return "stopped"
  return "ready"
}

function turboActive(t) {
  var n = 0
  for (var i = 0; t && i < t.downloads.length; i++) if (t.downloads[i].status === "active") n++
  return n
}

function turboFailed(t) {
  for (var i = 0; t && i < t.downloads.length; i++) if (t.downloads[i].status === "error") return true
  return false
}

function cleanVerb(verb) {
  return TURBO_VERBS.indexOf(verb) >= 0 ? verb : ""
}

function rate(n) {
  return bytes(n) + "/s"
}

// The short form for the bar: "640 KB/s", "8.4 MB/s", "54 MB/s", "1.2 GB/s".
function barRate(n) {
  var v = Number(n)
  if (!isFinite(v) || v <= 0) return ""
  if (v < 1e6) return Math.max(1, Math.round(v / 1e3)) + " KB/s"
  if (v < 1e7) return (v / 1e6).toFixed(1) + " MB/s"
  if (v < 999.5e6) return Math.round(v / 1e6) + " MB/s"
  return (v / 1e9).toFixed(1) + " GB/s"
}

// "45s", "4m 05s", "38m", "1h 12m".
function duration(seconds) {
  var s = Math.max(0, Math.round(Number(seconds) || 0))
  if (s < 60) return s + "s"
  var m = Math.floor(s / 60)
  if (m < 10) return m + "m " + (s % 60 < 10 ? "0" : "") + (s % 60) + "s"
  if (m < 60) return m + "m"
  var h = Math.floor(m / 60)
  return h + "h" + (m % 60 ? " " + (m % 60) + "m" : "")
}

function progress(d) {
  return d && d.total > 0 ? Math.min(1, d.done / d.total) : 0
}

function percent(d) {
  var p = progress(d) * 100
  return (p > 0 && p < 10 ? p.toFixed(1) : Math.floor(p)) + "%"
}

function etaText(d) {
  if (!d || d.status !== "active" || d.speed <= 0 || d.total <= 0 || d.done >= d.total) return ""
  return duration((d.total - d.done) / d.speed) + " left"
}

// The line under a Turbo download's name.
function turboDetail(d) {
  if (!d) return ""
  if (d.status === "error") return "Stopped" + (d.error ? ": " + d.error : "") + (d.host ? " · " + d.host : "")
  var parts = []
  parts.push(d.total > 0 ? bytes(d.done) + " of " + bytes(d.total) : bytes(d.done))
  if (d.status === "active") {
    var eta = etaText(d)
    if (eta) parts.push(eta)
    if (d.conns > 0) parts.push(d.conns + (d.conns === 1 ? " connection" : " connections"))
  } else parts.push(d.status === "paused" ? "Paused" : "Queued")
  if (d.host) parts.push(d.host)
  return parts.join(" · ")
}

// What the row shows on the right: its speed, or how far it got.
function turboRight(d) {
  if (!d) return ""
  if (d.status === "active") return rate(d.speed)
  if (d.status === "error") return "Failed"
  return percent(d)
}

// What the tuner is doing, in words.
function tuneText(d) {
  var t = d ? d.tune : null
  if (!t || d.status !== "active" && t.phase !== "settled") return ""
  if (t.phase === "off") return t.note && t.note !== "small" ? "Not tuned: " + t.note : ""
  var tried = []
  for (var i = 0; i < t.tried.length; i++) tried.push(t.tried[i][0] + " → " + rate(t.tried[i][1]))
  var trail = tried.length ? " · " + tried.join(", ") : ""
  if (t.phase === "settled")
    return "Settled on " + t.level + " connections" + (t.learned ? ", starting from what this site liked last time" : "") + trail
  if (t.note) return "Tuning waits: " + t.note
  return "Trying " + t.level + " connections" + trail
}

// The caps line beside TURBO.
function turboLine(t) {
  var stage = turboStage(t)
  if (stage === "starting") return "Starting"
  if (stage === "missing") return "Needs aria2"
  if (stage === "setup") return "Not set up"
  if (stage === "stopped") return "aria2 stopped"
  var n = turboActive(t)
  if (n > 0) return rate(t.speed) + (n > 1 ? " · " + n + " running" : "")
  var count = { error: 0, paused: 0, waiting: 0 }
  for (var i = 0; i < t.downloads.length; i++) count[t.downloads[i].status]++
  var parts = []
  if (count.error) parts.push(count.error + " failed")
  if (count.paused) parts.push(count.paused + " paused")
  if (count.waiting) parts.push(count.waiting + " queued")
  if (parts.length) return parts.join(" · ")
  return "Ready" + (t.hosts > 0 ? " · " + t.hosts + (t.hosts === 1 ? " site" : " sites") + " learned" : "")
}

// The card for a Turbo that cannot run yet: what is wrong and the way on.
function turboCard(t) {
  var stage = turboStage(t)
  if (stage === "missing") return {
    title: "Turbo needs aria2",
    body: "Turbo hands big downloads to aria2, which pulls one file over up to 16 connections and learns "
      + "the best count for each site. Install it in a terminal: " + INSTALL_COMMAND
  }
  if (stage === "setup") return {
    title: "Turbo is ready to set up",
    body: "This writes aria2's config with a private secret and starts it as a user service, "
      + TURBO_UNIT + ", listening on 127.0.0.1 only."
  }
  if (stage === "stopped") return {
    title: "aria2 is not running",
    body: (t.error && t.error !== "aria2 is not running" ? t.error + ". " : "")
      + "While it is down, the browser add-on cancels the downloads it cannot hand over. "
      + "Start it, or turn off Capture downloads in the add-on."
  }
  return null
}

// How to connect Firefox or Chrome, one step per line.
function addonSteps(port) {
  return [
    "Install Aria2 Integration, by baptistecdr, in Firefox or Chrome.",
    "In its settings add a server: host 127.0.0.1, port " + (whole(port, 65535) || 6800)
      + ", path /jsonrpc, and paste the secret.",
    "Chrome only: copy Chrome's User-Agent below and paste it into that server's RPC Parameters. "
      + "Turbo keeps its version current from then on.",
    "Turn on Capture downloads, pick that server under it, and add torrent to Exclude File Types "
      + "so torrents stay with qBittorrent. Every download comes here, small ones too.",
    "Let it access your data for all websites when it asks: that is how the download's cookies reach aria2.",
    "Ctrl+Shift+D in the browser turns capture on and off; right-clicking a link offers Downloads with Aria2."
  ]
}

// The notification for a Turbo download that stopped. The add-on already
// took it from the browser, so it would be lost without a word.
function turboNotice(e) {
  if (!e) return null
  return {
    headline: noticeText("Turbo download stopped: " + e.name, 120),
    body: noticeText((e.message ? e.message + ". " : "") + "Open Downloads to retry it.", 240),
    urgency: "critical",
    glyph: GLYPH.turbo
  }
}

// What `turbo` says over IPC.
function turboJson(t) {
  var rows = []
  for (var i = 0; t && i < t.downloads.length; i++) {
    var d = t.downloads[i]
    rows.push({
      name: d.name, host: d.host, status: d.status, total: d.total, done: d.done, speed: d.speed,
      connections: d.conns, tune: d.tune ? { phase: d.tune.phase, connections: d.tune.level, tried: d.tune.tried } : null,
      error: d.error
    })
  }
  return {
    stage: turboStage(t),
    running: !!(t && t.running),
    version: t ? t.version : "",
    speed: t ? t.speed : 0,
    sitesLearned: t ? t.hosts : 0,
    downloads: rows,
    error: t ? t.error : ""
  }
}
