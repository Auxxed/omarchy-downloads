// Tests for Downloads.js. Run: node tests/test_downloads.js
const fs = require("fs")
const path = require("path")
const assert = require("assert")

const src = fs.readFileSync(path.join(__dirname, "..", "Downloads.js"), "utf8").replace(/^\.pragma library\s*/, "")
const exported = "return {" + [...src.matchAll(/^(?:function|var) (\w+)/gm)].map(m => m[1]).join(",") + "}"
const D = new Function(src + "\n" + exported)()

let passed = 0
function test(name, fn) {
  try {
    fn()
    passed++
  } catch (e) {
    console.error("FAIL " + name)
    throw e
  }
}

const NOW = 1792550000000
const MIN = 60000
const HOUR = 60 * MIN
const DAY = 24 * HOUR

function file(over) {
  return Object.assign({
    name: "photo.jpg", path: "/home/u/Downloads/photo.jpg", id: "12:34", size: 1200000,
    mtime: NOW - 5 * MIN, arrived: NOW - 5 * MIN, isDir: false, isLink: false, exec: false, settled: true,
    kind: "jpeg", group: "image", label: "JPEG image", summary: "JPEG image", verdict: "safe",
    reasons: [], embedded: 0, origin: { url: "", host: "", referrer: "", referrerHost: "", torrent: "" }
  }, over || {})
}

function scan(files, over) {
  return Object.assign({
    ok: true, error: "", dir: "/home/u/Downloads", display: "~/Downloads", files: files, total: files.length,
    hidden: 0, partials: 0, old: { count: 0, bytes: 0, days: 30 }, seenAt: NOW - HOUR, now: NOW, arrived: []
  }, over || {})
}

// ------------------------------------------------------------------ chips

test("each verdict maps to its chip and tone", () => {
  assert.deepStrictEqual([D.chip("safe").label, D.chip("safe").tone], ["Safe-looking", "dim"])
  assert.deepStrictEqual([D.chip("look").label, D.chip("look").tone], ["Look first", "accent"])
  assert.deepStrictEqual([D.chip("danger").label, D.chip("danger").tone], ["Danger", "urgent"])
  assert.strictEqual(D.chip("bogus").label, "Safe-looking")
})

test("an unknown verdict from the bridge is cleaned to safe, never trusted", () => {
  const f = D.cleanFile({ name: "a", path: "/d/a", verdict: "<b>ok</b>" })
  assert.strictEqual(f.verdict, "safe")
})

// -------------------------------------------------------------- formatting

test("bytes in decimal units", () => {
  assert.strictEqual(D.bytes(0), "0 B")
  assert.strictEqual(D.bytes(999), "999 B")
  assert.strictEqual(D.bytes(1200000), "1.2 MB")
  assert.strictEqual(D.bytes(74336410364), "74.3 GB")
  assert.strictEqual(D.bytes(999960), "1.0 MB")
  assert.strictEqual(D.bytes(-5), "0 B")
  assert.strictEqual(D.bytes(NaN), "0 B")
})

test("ages read like 1h 12m", () => {
  assert.strictEqual(D.age(NOW - 20000, NOW), "just now")
  assert.strictEqual(D.age(NOW - 12 * MIN, NOW), "12m")
  assert.strictEqual(D.age(NOW - 72 * MIN, NOW), "1h 12m")
  assert.strictEqual(D.age(NOW - 2 * HOUR, NOW), "2h")
  assert.strictEqual(D.age(NOW - (3 * DAY + 4 * HOUR), NOW), "3d 4h")
  assert.strictEqual(D.age(NOW - 45 * DAY, NOW), "45d")
  assert.strictEqual(D.age(NOW + 5000, NOW), "just now")
})

test("the detail line has size, age and origin", () => {
  assert.strictEqual(D.detail(file({ origin: { host: "github.com" } }), NOW), "1.2 MB · 5m · github.com")
  assert.strictEqual(D.detail(file({ origin: { torrent: "Big Game" } }), NOW), "1.2 MB · 5m · torrent")
  assert.strictEqual(D.detail(file({ isDir: true }), NOW), "5m")
})

test("a timed download says how long it took and how fast", () => {
  const f = file({ size: 71302138257, took: 381.4, origin: { host: "tunnel5.dlproxy.uk" } })
  assert.strictEqual(D.detail(f, NOW), "71.3 GB · took 6m 21s · 5m · tunnel5.dlproxy.uk")
  assert.strictEqual(D.tookLine(f), "Downloaded in 6m 21s · 187 MB/s on average")
  assert.strictEqual(D.tookLine(file({ isDir: true, size: 0, took: 9658 })), "Downloaded in 2h 40m")
  // Untimed or instant: nothing said.
  for (const t of [undefined, 0, 0.4, NaN]) {
    assert.strictEqual(D.tookText(file({ took: t })), "")
    assert.strictEqual(D.tookLine(file({ took: t })), "")
  }
  assert.strictEqual(D.cleanFile(Object.assign(file(), { took: 12.5 })).took, 12.5)
  for (const bad of [-1, "12", 1e12, Infinity, null])
    assert.strictEqual(D.cleanFile(Object.assign(file(), { took: bad })).took, 0, String(bad))
})

test("origin tooltip carries the full URL or the torrent", () => {
  assert.strictEqual(D.originTip(file({ origin: { url: "https://a.example/x.zip", referrer: "https://a.example/" } })),
    "https://a.example/x.zip\nvia https://a.example/")
  assert.strictEqual(D.originTip(file({ origin: { torrent: "Big Game" } })), "From qBittorrent: Big Game")
  assert.strictEqual(D.originTip(file()), "")
})

test("a long link is shortened in the middle, so a tooltip never runs off the screen", () => {
  const url = "https://tunnel5.example.uk/download/ag1." + "eyJhcyI6NzkyMiwiYyI6".repeat(14) + "-LXU2"
  const short = D.shortUrl(url)
  assert.strictEqual(short.length, 96)
  assert.ok(short.startsWith("https://tunnel5.example.uk/download/ag1.eyJ"))
  assert.ok(short.endsWith("-LXU2"))
  assert.strictEqual(D.shortUrl("https://a.example/x.zip"), "https://a.example/x.zip")
  assert.strictEqual(D.shortUrl(undefined), "")
  const tip = D.originTip(file({ origin: { url: url, referrer: url } }))
  assert.strictEqual(tip.split("\n").length, 2)
  assert.ok(tip.split("\n").every(line => line.length <= 96), tip)
})

// ----------------------------------------------------------------- sorting

test("newest first, ties by name, and it never mutates the input", () => {
  const a = file({ name: "a", mtime: 1 }), b = file({ name: "b", mtime: 3 }), c = file({ name: "c", mtime: 3 })
  const input = [a, c, b]
  assert.deepStrictEqual(D.sortFiles(input).map(f => f.name), ["b", "c", "a"])
  assert.deepStrictEqual(input.map(f => f.name), ["a", "c", "b"])
})

test("cleanScan sorts, caps and drops bad rows", () => {
  const rows = [
    { name: "old", path: "/d/old", mtime: 1 },
    { name: "new", path: "/d/new", mtime: 2 },
    { name: "bad path", path: "relative" },
    { name: "newline", path: "/d/a\nb" },
    null
  ]
  const s = D.cleanScan({ type: "scan", ok: true, dir: "/d", display: "/d", files: rows, total: 2, seenAt: 5, now: 6 })
  assert.deepStrictEqual(s.files.map(f => f.name), ["new", "old"])
  assert.strictEqual(s.ok, true)
  const many = []
  for (let i = 0; i < 500; i++) many.push({ name: "f" + i, path: "/d/f" + i, mtime: i })
  assert.strictEqual(D.cleanScan({ type: "scan", ok: true, files: many }).files.length, D.MAX_ROWS)
})

test("cleanScan without a scan is an error state, not a crash", () => {
  assert.strictEqual(D.cleanScan(null).ok, false)
  assert.strictEqual(D.cleanScan({ type: "nope" }).ok, false)
  const s = D.cleanScan({ type: "scan", ok: false, error: "No download folder", seenAt: 9 })
  assert.deepStrictEqual([s.ok, s.error, s.seenAt], [false, "No download folder", 9])
})

// ----------------------------------------------------------------- filters

test("filters: new since the last open, look first, old", () => {
  const files = [
    file({ name: "new", arrived: NOW - MIN }),
    file({ name: "unsettled", arrived: NOW, settled: false }),
    file({ name: "flagged", verdict: "look", arrived: NOW - 2 * HOUR }),
    file({ name: "bad", verdict: "danger", arrived: NOW - 2 * HOUR }),
    file({ name: "ancient", mtime: NOW - 40 * DAY, arrived: NOW - 40 * DAY })
  ]
  const seen = NOW - HOUR
  assert.deepStrictEqual(D.filterRows(files, "new", seen, NOW, 30).map(f => f.name), ["new"])
  assert.deepStrictEqual(D.filterRows(files, "look", seen, NOW, 30).map(f => f.name), ["flagged", "bad"])
  assert.deepStrictEqual(D.filterRows(files, "old", seen, NOW, 30).map(f => f.name), ["ancient"])
  assert.deepStrictEqual(D.filterRows(files, "old", seen, NOW, 50).map(f => f.name), [])
  assert.strictEqual(D.filterRows(files, "all", seen, NOW, 30).length, 5)
  assert.strictEqual(D.newCount(files, seen), 1)
  assert.strictEqual(D.cleanFilter("look"), "look")
  assert.strictEqual(D.cleanFilter("evil"), "all")
})

// --------------------------------------------------------------------- bar

test("bar: dim at rest, accent with a count for new, urgent for a fresh danger", () => {
  const rest = D.barState(scan([file({ arrived: NOW - 2 * HOUR })]), NOW, true)
  assert.deepStrictEqual([rest.tone, rest.text], ["dim", ""])
  const fresh = D.barState(scan([file({ arrived: NOW - MIN }), file({ arrived: NOW - 2 * MIN })]), NOW, true)
  assert.deepStrictEqual([fresh.tone, fresh.text, fresh.glyph], ["accent", "2", D.GLYPH.tray])
  assert.strictEqual(D.barState(scan([file({ arrived: NOW - MIN })]), NOW, false).text, "")
  const danger = D.barState(scan([file({ verdict: "danger", arrived: NOW - 2 * HOUR })]), NOW, true)
  assert.deepStrictEqual([danger.tone, danger.glyph], ["urgent", D.GLYPH.shieldAlert])
  const stale = D.barState(scan([file({ verdict: "danger", mtime: NOW - 3 * DAY, arrived: NOW - 3 * DAY })]), NOW, true)
  assert.strictEqual(stale.tone, "dim")
  assert.strictEqual(D.barState(D.emptyScan(), NOW, true).tone, "dim")
})

test("the bar's count lets go after a day, even if the panel was never opened", () => {
  const weeksAgo = NOW - 17 * DAY
  const files = [file({ arrived: NOW - 2 * DAY }), file({ name: "b", arrived: NOW - 3 * DAY }), file({ name: "c", arrived: NOW - HOUR })]
  assert.strictEqual(D.newCount(files, weeksAgo), 3)
  assert.strictEqual(D.freshCount(files, weeksAgo, NOW), 1)
  assert.strictEqual(D.barState(scan(files, { seenAt: weeksAgo }), NOW, true).text, "1")
  const old = D.barState(scan(files.slice(0, 2), { seenAt: weeksAgo }), NOW, true)
  assert.deepStrictEqual([old.tone, old.text], ["dim", ""])
  assert.ok(!/new/.test(D.tooltip(scan(files.slice(0, 2), { seenAt: weeksAgo }), NOW)))
  assert.strictEqual(D.statusJson(scan(files, { seenAt: weeksAgo }), NOW, weeksAgo).newCount, 1)
  // The panel's New filter still lists everything since the last open.
  assert.strictEqual(D.filterRows(files, "new", weeksAgo, NOW, 30).length, 3)
})

test("tooltip lists the newest three with their verdicts, plain", () => {
  const files = [
    file({ name: "Call of Duty <b>.sh", verdict: "look", size: 74336410364, mtime: NOW - 23 * MIN }),
    file({ name: "b.jpg", mtime: NOW - HOUR }),
    file({ name: "c.jpg", mtime: NOW - 2 * HOUR }),
    file({ name: "d.jpg", mtime: NOW - 3 * HOUR })
  ]
  const tip = D.tooltip(scan(files), NOW)
  const lines = tip.split("\n")
  assert.strictEqual(lines.length, 4)
  assert.strictEqual(lines[1], "Call of Duty b.sh · 74.3 GB · 23m · Look first")
  assert.ok(!/[<>&]/.test(tip))
})

test("status line counts what matters", () => {
  const files = [file({ verdict: "danger" }), file({ verdict: "look" }), file()]
  assert.strictEqual(D.statusLine(scan(files, { partials: 1 }), NOW), "3 items · 1 danger · 1 to look at · 1 downloading")
  assert.strictEqual(D.statusLine(scan([]), NOW), "Empty")
  assert.strictEqual(D.statusLine(scan([], { partials: 2 }), NOW), "2 downloading")
  assert.strictEqual(D.statusLine(D.cleanScan(null), NOW), "The watcher stopped unexpectedly")
})

// ------------------------------------------------------------------- opening

test("nothing runnable is opened with xdg-open", () => {
  assert.strictEqual(D.openAction(file()), "open")
  assert.strictEqual(D.openAction(file({ isDir: true })), "folder")
  assert.strictEqual(D.openAction(file({ name: "x.sh", kind: "script", group: "script" })), "text")
  assert.strictEqual(D.openAction(file({ name: "x.desktop", kind: "desktop", group: "script" })), "text")
  assert.strictEqual(D.openAction(file({ name: "tool", kind: "elf", group: "program" })), "sheet")
  assert.strictEqual(D.openAction(file({ name: "a.AppImage", kind: "appimage", group: "program" })), "sheet")
  assert.strictEqual(D.openAction(file({ name: "setup.exe", kind: "pe", group: "program" })), "sheet")
  assert.strictEqual(D.openAction(file({ name: "pkg.deb", kind: "deb", group: "package" })), "sheet")
  assert.strictEqual(D.openAction(file({ name: "x.msi", kind: "ole", group: "document" })), "sheet")
  // A runnable name with unknown bytes is not opened either.
  assert.strictEqual(D.openAction(file({ name: "weird.exe", kind: "unknown", group: "file" })), "sheet")
  assert.strictEqual(D.openAction(file({ name: "script.sh", kind: "text", group: "text" })), "text")
  // The executable bit alone keeps it closed.
  assert.strictEqual(D.openAction(file({ exec: true })), "sheet")
  // Symlinks are never opened directly.
  assert.strictEqual(D.openAction(file({ isLink: true, exec: false })), "sheet")
  assert.strictEqual(D.openAction(file({ kind: "link", exec: false })), "sheet")
  // Danger is never opened, whatever it is.
  assert.strictEqual(D.openAction(file({ verdict: "danger" })), "sheet")
  assert.strictEqual(D.openAction(file({ name: "report.docx", kind: "office", group: "document" })), "open")
  assert.strictEqual(D.openLabel(file({ name: "x.sh", kind: "script", group: "script" })), "View as text")
})

test("file identity stamps and bridge open verification are validated", () => {
  const goodStamp = "2049:12345:1024:1700000000000000000:1700000000000000000:33188"
  assert.strictEqual(D.validStamp(goodStamp), true)
  assert.strictEqual(D.validStamp("bad"), false)
  assert.strictEqual(D.validStamp("1:2:3"), false)
  const cleaned = D.cleanFile({ name: "a.jpg", path: "/d/a.jpg", stamp: goodStamp })
  assert.strictEqual(cleaned.stamp, goodStamp)
  assert.strictEqual(D.cleanFile({ name: "a.jpg", path: "/d/a.jpg", stamp: "nope" }).stamp, "")

  const ok = D.cleanOpenVerify({ ok: true, action: "open", path: "/d/a.jpg", stamp: goodStamp })
  assert.deepStrictEqual(ok, { ok: true, action: "open", path: "/d/a.jpg", stamp: goodStamp, changed: false, blocked: false, error: "" })
  // "sheet" or missing stamp/path can never pass as ok.
  assert.strictEqual(D.cleanOpenVerify({ ok: true, action: "sheet", path: "/d/a.jpg", stamp: goodStamp }).ok, false)
  assert.strictEqual(D.cleanOpenVerify({ ok: true, action: "open", path: "/d/a.jpg", stamp: "" }).ok, false)
  assert.strictEqual(D.cleanOpenVerify({ ok: true, action: "open", path: "relative", stamp: goodStamp }).ok, false)
  const changed = D.cleanOpenVerify({ ok: false, changed: true, error: "Changed <b>now</b>" })
  assert.strictEqual(changed.ok, false)
  assert.strictEqual(changed.changed, true)
  assert.strictEqual(changed.error, "Changed bnow/b")
})

test("move targets: the setting first, then the folder for the type", () => {
  assert.deepStrictEqual(D.moveTargets(file(), "~/Work"), ["~/Work", "~/Pictures"])
  assert.deepStrictEqual(D.moveTargets(file({ group: "video" }), "~/Videos/"), ["~/Videos"])
  assert.deepStrictEqual(D.moveTargets(file({ group: "archive" }), "relative"), [])
  assert.deepStrictEqual(D.moveTargets(file({ group: "pdf" }), "/mnt/x\n"), ["/mnt/x", "~/Documents"])
  assert.strictEqual(D.shortFolder("~/Work"), "Work")
})

test("file URIs survive spaces, percent and newlines in names", () => {
  assert.strictEqual(D.fileUrl("/home/u/Downloads/a b%.txt"), "file:///home/u/Downloads/a%20b%25.txt")
  assert.ok(!/[\r\n]/.test(D.fileUrl("/d/evil\nfile:///etc/passwd")))
})

// ------------------------------------------------------------------- notices

test("arrival notice: one file, with its verdict, never an option", () => {
  const n = D.arrivalNotice([file({ name: "--help.sh", verdict: "danger", summary: "Downloads code and runs it straight away", size: 2000 })])
  assert.strictEqual(n.headline, "Downloaded: --help.sh · 2.0 KB")
  assert.strictEqual(n.body, "Danger: Downloads code and runs it straight away")
  assert.strictEqual(n.urgency, "critical")
  const safe = D.arrivalNotice([file({ name: "-rf", label: "JPEG image" })])
  assert.ok(!safe.headline.startsWith("-"))
  assert.strictEqual(safe.body, "JPEG image")
  assert.strictEqual(safe.urgency, "normal")
  const timed = D.arrivalNotice([file({ name: "Game.zip", label: "ZIP archive", size: 7.5e9, took: 60 })])
  assert.strictEqual(timed.body, "ZIP archive. Downloaded in 1m 00s · 125 MB/s on average")
  assert.strictEqual(D.arrivalNotice([]), null)
})

test("arrival notice for several names the flagged one", () => {
  const n = D.arrivalNotice([file({ name: "a.jpg" }), file({ name: "b.sh", verdict: "look" }), file({ name: "c" }), file({ name: "d" })])
  assert.strictEqual(n.headline, "4 downloads · 4.8 MB")
  assert.strictEqual(n.body, "a.jpg, b.sh, c, and more. Look first: b.sh")
})

test("noticeText strips markup, controls and leading dashes", () => {
  assert.strictEqual(D.noticeText("--hint=x <b>\u202E"), "hint=x b")
})

// ---------------------------------------------------------------------- IPC

test("check paths from IPC are validated before anything runs", () => {
  assert.strictEqual(D.cleanCheckArg(" /home/u/Downloads/a.sh "), "/home/u/Downloads/a.sh")
  for (const bad of ["", "-rf", "a.sh", "../../etc/passwd", "$(id)", ";id", "/a\nb", "/a\u0000b", "x".repeat(5000), null, undefined])
    assert.strictEqual(D.cleanCheckArg(bad), "", String(bad).slice(0, 20))
  // Traversal is the bridge's job (it resolves symlinks); the argument just
  // has to be one absolute line.
  assert.strictEqual(D.cleanCheckArg("/home/u/Downloads/../../etc/passwd"), "/home/u/Downloads/../../etc/passwd")
})

test("status JSON", () => {
  const s = D.statusJson(scan([file({ verdict: "look", arrived: NOW - MIN }), file({ name: "b", arrived: NOW - 2 * HOUR })], { partials: 1 }), NOW, NOW - HOUR)
  assert.deepStrictEqual([s.ok, s.items, s.newCount, s.look, s.danger, s.downloading], [true, 2, 1, 1, 0, 1])
  assert.deepStrictEqual(s.newest[0], { name: "photo.jpg", verdict: "look", size: 1200000, age: "5m" })
  const t = D.statusJson(scan([file({ took: 381.4 })]), NOW, NOW)
  assert.strictEqual(t.newest[0].tookSeconds, 381)
  assert.strictEqual(D.statusJson(D.cleanScan(null), NOW, 0).ok, false)
})

test("watcher restarts back off and cap at a minute", () => {
  assert.deepStrictEqual([1, 2, 3, 4, 7, 50].map(D.backoff), [1000, 2000, 4000, 8000, 60000, 60000])
  assert.strictEqual(D.backoff(0), 1000)
})

test("detail reasons keep their lines, capped", () => {
  const lines = []
  for (let i = 1; i <= 20; i++) lines.push({ n: i, text: "line " + i })
  const c = D.cleanCheck({ ok: true, name: "a.sh", path: "/d/a.sh", verdict: "look", lines: 20,
    reasons: [{ level: "caution", text: "Runs text as code (eval)", lines: lines, more: 3 }, { level: "loud", text: "x" }] })
  assert.strictEqual(c.ok, true)
  assert.strictEqual(c.reasons.length, 1)
  assert.strictEqual(c.reasons[0].lines.length, 8)
  assert.strictEqual(c.reasons[0].more, 3)
  assert.deepStrictEqual(D.cleanCheck({ ok: false, error: "Only files in ~/Downloads are checked" }),
    { ok: false, error: "Only files in ~/Downloads are checked", path: "" })
})

test("script lines keep their operators but lose controls", () => {
  const c = D.cleanCheck({ ok: true, name: "a.sh", path: "/d/a.sh", verdict: "look",
    reasons: [{ level: "info", text: "Stops other programs", lines: [{ n: 566, text: "killall x && y & disown 2>&1 <in \u202e\u0007" }] }] })
  assert.strictEqual(c.reasons[0].lines[0].text, "killall x && y & disown 2>&1 <in ")
})

test("old line", () => {
  assert.strictEqual(D.oldLine({ count: 12, bytes: 4.3e9, days: 30 }), "12 files older than 30 days · 4.3 GB")
  assert.strictEqual(D.oldLine({ count: 0, bytes: 0, days: 30 }), "")
})

test("icons by type", () => {
  assert.strictEqual(D.iconFor(file()), D.GLYPH.image)
  assert.strictEqual(D.iconFor(file({ isDir: true })), D.GLYPH.folder)
  assert.strictEqual(D.iconFor(file({ isLink: true })), D.GLYPH.link)
  assert.strictEqual(D.iconFor(file({ group: "program" })), D.GLYPH.program)
  assert.strictEqual(D.iconFor(file({ group: "nonsense" })), D.GLYPH.file)
})

// ------------------------------------------------------------------ turbo

const GID = "2089b05ecca3d829"

function trow(over) {
  return Object.assign({
    gid: GID, name: "game.rar", host: "files.example.net", status: "active", total: 70e9, done: 14e9,
    speed: 52e6, conns: 12, level: 12, torrent: false, error: "", tune: null
  }, over || {})
}

function turbo(rows, over) {
  return D.cleanTurbo(Object.assign({
    type: "turbo", installed: true, configured: true, enabled: true, running: true, version: "1.37.0", port: 6800,
    speed: 52e6, addonSeen: true, hosts: 2, downloads: rows || [], events: [], error: "", notice: ""
  }, over || {}))
}

test("turbo lines are checked again", () => {
  const t = turbo([trow(), trow({ gid: "nope" }), trow({ gid: "d270c8a0b4e7f6a1", status: "frozen", name: "a\u202eb<i>" }),
    trow({ gid: "00000000000000aa", tune: { phase: "measure", level: 99, start: 8, learned: 1, note: "x", tried: [[8, 3e7], [1]] } })],
    { version: "1.37; rm", port: 99999999, events: [{ kind: "error", name: "x.iso", message: "reset" }, { kind: "boom" }] })
  assert.strictEqual(t.ok, true)
  assert.strictEqual(t.downloads.length, 3)
  assert.strictEqual(t.downloads[1].status, "waiting")
  assert.strictEqual(t.downloads[1].name, "abi")
  assert.strictEqual(t.downloads[2].tune.level, 0)
  assert.strictEqual(t.downloads[2].tune.learned, false)
  assert.deepStrictEqual(t.downloads[2].tune.tried, [[8, 3e7]])
  assert.strictEqual(t.version, "")
  assert.strictEqual(t.port, 0)
  assert.deepStrictEqual(t.events, [{ kind: "error", name: "x.iso", message: "reset" }])
  assert.strictEqual(D.cleanTurbo({ type: "scan" }).ok, false)
  assert.strictEqual(D.cleanTurbo(null).ok, false)
})

test("turbo stages", () => {
  assert.strictEqual(D.turboStage(D.emptyTurbo()), "starting")
  assert.strictEqual(D.turboStage(turbo([], { installed: false })), "missing")
  assert.strictEqual(D.turboStage(turbo([], { configured: false })), "setup")
  assert.strictEqual(D.turboStage(turbo([], { running: false })), "stopped")
  assert.strictEqual(D.turboStage(turbo([])), "ready")
  assert.strictEqual(D.turboCard(turbo([])), null)
  assert.ok(D.turboCard(turbo([], { installed: false })).body.indexOf("sudo pacman -S aria2") >= 0)
  assert.ok(D.turboCard(turbo([], { running: false, error: "aria2 is not running" })).body.indexOf("aria2 is not running.") < 0)
  assert.ok(D.turboCard(turbo([], { running: false, error: "Unauthorized" })).body.indexOf("Unauthorized. ") === 0)
})

test("rates and durations", () => {
  assert.strictEqual(D.rate(52e6), "52.0 MB/s")
  assert.strictEqual(D.barRate(0), "")
  assert.strictEqual(D.barRate(640e3), "640 KB/s")
  assert.strictEqual(D.barRate(8.44e6), "8.4 MB/s")
  assert.strictEqual(D.barRate(54.4e6), "54 MB/s")
  assert.strictEqual(D.barRate(999.7e6), "1.0 GB/s")
  assert.strictEqual(D.barRate(1.24e9), "1.2 GB/s")
  assert.strictEqual(D.duration(45), "45s")
  assert.strictEqual(D.duration(245), "4m 05s")
  assert.strictEqual(D.duration(38 * 60 + 12), "38m")
  assert.strictEqual(D.duration(72 * 60), "1h 12m")
  assert.strictEqual(D.duration(120 * 60), "2h")
})

test("turbo row wording", () => {
  const d = D.cleanTurboRow(trow())
  assert.strictEqual(D.percent(d), "20%")
  assert.strictEqual(D.percent(D.cleanTurboRow(trow({ done: 3.5e9 }))), "5.0%")
  assert.strictEqual(D.etaText(d), "17m left")
  assert.strictEqual(D.turboDetail(d), "14.0 GB of 70.0 GB · 17m left · 12 connections · files.example.net")
  assert.strictEqual(D.turboRight(d), "52.0 MB/s")
  const paused = D.cleanTurboRow(trow({ status: "paused", speed: 0 }))
  assert.strictEqual(D.turboDetail(paused), "14.0 GB of 70.0 GB · Paused · files.example.net")
  assert.strictEqual(D.turboRight(paused), "20%")
  assert.strictEqual(D.etaText(paused), "")
  const failed = D.cleanTurboRow(trow({ status: "error", error: "Connection reset" }))
  assert.strictEqual(D.turboDetail(failed), "Stopped: Connection reset · files.example.net")
  assert.strictEqual(D.turboRight(failed), "Failed")
})

test("what the tuner is doing", () => {
  const at = (tune, over) => D.tuneText(D.cleanTurboRow(trow(Object.assign({ tune: tune }, over || {}))))
  assert.strictEqual(at(null), "")
  assert.strictEqual(at({ phase: "warm", level: 8, start: 8, learned: false, note: "", tried: [] }), "Trying 8 connections")
  assert.strictEqual(at({ phase: "measure", level: 12, start: 8, learned: false, note: "", tried: [[8, 31e6]] }),
    "Trying 12 connections · 8 → 31.0 MB/s")
  assert.strictEqual(at({ phase: "settled", level: 12, start: 8, learned: false, note: "", tried: [[8, 31e6], [12, 40e6], [16, 44e6]] }),
    "Settled on 12 connections · 8 → 31.0 MB/s, 12 → 40.0 MB/s, 16 → 44.0 MB/s")
  assert.ok(at({ phase: "settled", level: 12, start: 12, learned: true, note: "", tried: [] }).indexOf("last time") > 0)
  assert.strictEqual(at({ phase: "warm", level: 8, start: 8, learned: false, note: "waiting to run alone", tried: [] }),
    "Tuning waits: waiting to run alone")
  assert.strictEqual(at({ phase: "off", level: 8, start: 8, learned: false, note: "small", tried: [] }), "")
  assert.strictEqual(at({ phase: "off", level: 8, start: 8, learned: false, note: "not over HTTP", tried: [] }), "Not tuned: not over HTTP")
  assert.strictEqual(at({ phase: "measure", level: 8, start: 8, learned: false, note: "", tried: [] }, { status: "paused" }), "")
})

test("turbo line", () => {
  assert.strictEqual(D.turboLine(D.emptyTurbo()), "Starting")
  assert.strictEqual(D.turboLine(turbo([], { installed: false })), "Needs aria2")
  assert.strictEqual(D.turboLine(turbo([], { running: false })), "aria2 stopped")
  assert.strictEqual(D.turboLine(turbo([])), "Ready · 2 sites learned")
  assert.strictEqual(D.turboLine(turbo([], { hosts: 0 })), "Ready")
  assert.strictEqual(D.turboLine(turbo([trow(), trow({ gid: "d270c8a0b4e7f6a1" })])), "52.0 MB/s · 2 running")
  assert.strictEqual(D.turboLine(turbo([trow({ status: "error" }), trow({ gid: "d270c8a0b4e7f6a1", status: "paused" })])),
    "1 failed · 1 paused")
})

test("the bar shows turbo speed, failures loud, danger first", () => {
  const files = scan([file({ arrived: NOW - 2 * HOUR })])
  const fast = D.barState(files, NOW, true, turbo([trow()]))
  assert.strictEqual(fast.glyph, D.GLYPH.turbo)
  assert.strictEqual(fast.text, "52 MB/s")
  assert.strictEqual(fast.tone, "accent")
  assert.strictEqual(D.barState(files, NOW, true, turbo([trow({ status: "error" })])).tone, "urgent")
  assert.strictEqual(D.barState(files, NOW, true, turbo([trow({ status: "paused" })])).glyph, D.GLYPH.tray)
  assert.strictEqual(D.barState(files, NOW, true, null).tone, "dim")
  const danger = scan([file({ verdict: "danger", arrived: NOW - HOUR })])
  assert.strictEqual(D.barState(danger, NOW, true, turbo([trow()])).glyph, D.GLYPH.shieldAlert)
})

test("tooltip lists running turbo downloads", () => {
  const tip = D.tooltip(scan([file()]), NOW, turbo([trow()]))
  assert.ok(tip.indexOf("Turbo · 52.0 MB/s") >= 0)
  assert.ok(tip.indexOf("game.rar · 20% · 17m left") >= 0)
  assert.ok(D.tooltip(scan([file()]), NOW, turbo([trow({ status: "error" })])).indexOf("open to retry") >= 0)
  assert.strictEqual(D.tooltip(scan([file()]), NOW).indexOf("Turbo"), -1)
})

test("turbo failure notice and IPC", () => {
  const n = D.turboNotice({ kind: "error", name: "--exec game.rar", message: "Connection reset" })
  assert.strictEqual(n.headline, "Turbo download stopped: --exec game.rar")
  assert.strictEqual(n.body, "Connection reset. Open Downloads to retry it.")
  assert.strictEqual(n.urgency, "critical")
  assert.strictEqual(D.turboNotice({ name: "-g x", message: "" }).headline.indexOf("Turbo"), 0)
  const j = D.turboJson(turbo([trow({ tune: { phase: "settled", level: 12, start: 8, learned: false, note: "", tried: [[8, 1], [12, 2]] } })]))
  assert.strictEqual(j.stage, "ready")
  assert.strictEqual(j.sitesLearned, 2)
  assert.deepStrictEqual(j.downloads[0].tune, { phase: "settled", connections: 12, tried: [[8, 1], [12, 2]] })
  assert.strictEqual(JSON.stringify(j).indexOf("gid"), -1)
})

test("turbo verbs and add-on steps", () => {
  assert.strictEqual(D.cleanVerb("pause"), "pause")
  assert.strictEqual(D.cleanVerb("rm"), "")
  assert.ok(D.addonSteps(6811)[1].indexOf("port 6811") > 0)
  assert.ok(D.addonSteps(0)[1].indexOf("port 6800") > 0)
  // Firefox's add-on has no minimum file size, so no step may ask for one.
  assert.ok(D.addonSteps(0).join(" ").indexOf("minimum") < 0)
  assert.ok(/^https:\/\/addons\.mozilla\.org\//.test(D.ADDON_URL))
  assert.ok(/^https:\/\/chromewebstore\.google\.com\//.test(D.CHROME_ADDON_URL))
  assert.ok(/^user-agent: Mozilla\/5\.0 .* Chrome\/\d+\.0\.0\.0 Safari\/537\.36$/.test(D.CHROME_UA_LINE))
})

test("the cursor stays on its file when the list moves under it", () => {
  const rows = (...names) => names.map((n) => ({ path: "/d/" + n }))
  assert.strictEqual(D.keepCursor(rows("new", "a", "b"), "/d/b", 1), 2)
  assert.strictEqual(D.keepCursor(rows("a", "c"), "/d/b", 1), 1)
  assert.strictEqual(D.keepCursor(rows("a"), "/d/b", 1), 0)
  assert.strictEqual(D.keepCursor([], "/d/b", 1), -1)
  assert.strictEqual(D.keepCursor(rows("a"), "", -1), -1)
})

console.log(passed + " tests passed")
