// Property-based oracle tests for Downloads.js. Run: node --test tests/property_downloads.mjs
import test from "node:test"
import assert from "node:assert/strict"
import fs from "node:fs"
import path from "node:path"
import { fileURLToPath } from "node:url"

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const src = fs.readFileSync(path.join(__dirname, "..", "Downloads.js"), "utf8").replace(/^\.pragma library\s*/, "")
const exported = "return {" + [...src.matchAll(/^(?:function|var) (\w+)/gm)].map(m => m[1]).join(",") + "}"
const D = new Function(src + "\n" + exported)()

function mulberry32(seed) {
  let a = seed >>> 0
  return () => {
    a |= 0; a = (a + 0x6D2B79F5) | 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

test("openAction() never returns 'open' for any runnable/danger/exec/script file across 300 cases", () => {
  const rng = mulberry32(2026)
  const kinds = ["elf", "appimage", "pe", "macho", "lnk", "jar", "desktop", "deb", "rpm", "apk", "ole", "script", "text", "png", "pdf", "zip"]
  const groups = ["file", "image", "document", "archive", "program", "script", "package"]
  const exts = [".png", ".pdf", ".sh", ".exe", ".bin", ".msi", ".AppImage", ".desktop", ".py", ".txt"]
  const verdicts = ["safe", "look", "danger"]
  for (let i = 0; i < 300; i++) {
    const f = {
      name: "file" + i + exts[Math.floor(rng() * exts.length)],
      isDir: rng() < 0.08,
      exec: rng() < 0.2,
      kind: kinds[Math.floor(rng() * kinds.length)],
      group: groups[Math.floor(rng() * groups.length)],
      verdict: verdicts[Math.floor(rng() * verdicts.length)]
    }
    const act = D.openAction(f)
    if (!f.isDir) {
      const dangerous = f.verdict === "danger" || f.exec || f.group === "program" || f.group === "package"
        || f.group === "script" || f.kind === "script" || f.kind === "desktop"
        || (D.RUNNABLE_KINDS.includes(f.kind) && f.kind !== "ole")
        || D.RUNNABLE_EXT.test(f.name) || (f.kind === "ole" && /\.msi$/i.test(f.name))
      if (dangerous) assert.notStrictEqual(act, "open", JSON.stringify(f))
    }
  }
})

test("age() rejects null, empty string, booleans, and NaN", () => {
  for (const bad of [null, undefined, "", false, true, NaN]) {
    assert.strictEqual(D.age(bad, 100000), "", `age(${String(bad)}, now)`)
    assert.strictEqual(D.age(100000, bad), "", `age(ms, ${String(bad)})`)
  }
  assert.strictEqual(D.age(100000, 100000), "just now")
})

test("shortUrl() length cap & freshCount() 24h expiry (commit e24648d)", () => {
  const rng = mulberry32(42)
  for (let i = 0; i < 50; i++) {
    const len = 10 + Math.floor(rng() * 300)
    const lim = 16 + Math.floor(rng() * 100)
    const u = "https://example.com/" + "a".repeat(len)
    const s = D.shortUrl(u, lim)
    assert.ok(s.length <= lim, `len=${s.length} > lim=${lim}`)
  }
  const now = 1792500000000
  const files = [
    { settled: true, arrived: now - 1000 },
    { settled: true, arrived: now - D.DAY - 1 },
    { settled: false, arrived: now - 1000 },
  ]
  assert.strictEqual(D.freshCount(files, now - 2 * D.DAY, now), 1)
})

test("backoff() monotonic and bounded in [1000, 60000]", () => {
  let prev = 0
  for (let f = 0; f <= 20; f++) {
    const b = D.backoff(f)
    assert.ok(b >= 1000 && b <= 60000)
    assert.ok(b >= prev)
    prev = b
  }
})
