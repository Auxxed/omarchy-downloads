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

test("origin tooltip carries the full URL or the torrent", () => {
  assert.strictEqual(D.originTip(file({ origin: { url: "https://a.example/x.zip", referrer: "https://a.example/" } })),
    "https://a.example/x.zip\nvia https://a.example/")
  assert.strictEqual(D.originTip(file({ origin: { torrent: "Big Game" } })), "From qBittorrent: Big Game")
  assert.strictEqual(D.originTip(file()), "")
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
  // Danger is never opened, whatever it is.
  assert.strictEqual(D.openAction(file({ verdict: "danger" })), "sheet")
  assert.strictEqual(D.openAction(file({ name: "report.docx", kind: "office", group: "document" })), "open")
  assert.strictEqual(D.openLabel(file({ name: "x.sh", kind: "script", group: "script" })), "View as text")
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

console.log(passed + " tests passed")
