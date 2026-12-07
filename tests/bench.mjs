// Baseline/after benchmark for Downloads.js. Run: node tests/bench.mjs
import fs from "node:fs"
import path from "node:path"
import { fileURLToPath } from "node:url"
import { performance } from "node:perf_hooks"

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const src = fs.readFileSync(path.join(__dirname, "..", "Downloads.js"), "utf8").replace(/^\.pragma library\s*/, "")
const exported = "return {" + [...src.matchAll(/^(?:function|var) (\w+)/gm)].map(m => m[1]).join(",") + "}"
const D = new Function(src + "\n" + exported)()

const now = 1792500000000
const msg = {
  type: "scan", ok: true, dir: "/home/u/Downloads", display: "~/Downloads",
  seenAt: now - 3600000, now, total: 200, hidden: 0, partials: 1,
  old: { count: 10, bytes: 1e8, days: 30 },
  files: Array.from({ length: 200 }, (_, i) => ({
    name: `download_${i}.tar.gz`, path: `/home/u/Downloads/download_${i}.tar.gz`,
    id: `${1000 + i}:1`, size: 1024 * (i + 1), mtime: now - i * 60000, arrived: now - i * 60000,
    isDir: false, isLink: false, exec: false, settled: true, kind: "tar", group: "archive",
    label: "Tar archive", summary: "Tar archive", verdict: i % 15 === 0 ? "look" : "safe",
    reasons: [{ level: "info", text: "Downloaded from example.com" }],
    took: 12.5, origin: { url: "https://example.com/file.tar.gz", host: "example.com" }
  })),
  arrived: []
}

for (let i = 0; i < 20; i++) D.cleanScan(msg)

const iters = 300
const t0 = performance.now()
let sink = 0
for (let i = 0; i < iters; i++) {
  const s = D.cleanScan(msg)
  const f = D.filterRows(s.files, "look", s.seenAt, now, 30)
  const b = D.barState(s, now, true, null)
  sink += s.files.length + f.length + b.text.length
}
const dt = performance.now() - t0
console.log(`Downloads.js cleanScan+filter+bar (200 files x ${iters}): ${dt.toFixed(2)} ms total (${(dt / iters * 1000).toFixed(2)} us/op, sink=${sink})`)
