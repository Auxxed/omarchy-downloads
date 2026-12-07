#!/usr/bin/python3 -I
"""Baseline/after benchmark for bridge/downloads.py."""

import sys
sys.dont_write_bytecode = True

import importlib.util
import pathlib
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("downloads_bridge", ROOT / "bridge" / "downloads.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)


def make_script(n_lines=4000):
    lines = ["#!/usr/bin/env bash", "set -euo pipefail"]
    for i in range(n_lines):
        r = i % 8
        if r == 0:
            lines.append(f'MSG_{i}="Installing component {i} into /opt/app/lib_{i}"')
        elif r == 1:
            lines.append(f"mkdir -p /opt/app/data_{i} # create directory")
        elif r == 2:
            lines.append(f"cp -r ./src/file_{i}.dat /opt/app/data_{i}/file_{i}.dat")
        elif r == 3:
            lines.append(f"echo 'Step {i} completed successfully'")
        elif r == 4:
            lines.append(f"export ITEM_{i}=value_{i}_abcdef123456")
        elif r == 5:
            lines.append(f"# comment line {i} explaining why step {i} exists")
        elif r == 6:
            lines.append(f"if [ -f /opt/app/data_{i}/ok ]; then true; fi")
        else:
            lines.append(f"VAR_{i}=$(printf '%s' 'hello_{i}')")
    lines.append("chmod +x /opt/app/run.sh")
    return ("\n".join(lines) + "\n").encode("utf-8")


def bench_scan_script():
    head = make_script(4000)
    rep = D.Report()
    D.scan_script(rep, head, len(head), "bash", True)

    iters = 10
    t0 = time.perf_counter()
    sink = 0
    for _ in range(iters):
        rep = D.Report()
        D.scan_script(rep, head, len(head), "bash", True)
        sink += len(rep.reasons) + rep.extra["lines"]
    dt = (time.perf_counter() - t0) * 1000
    print(f"scan_script(4000-line bash): {dt:.2f} ms total ({dt/iters:.2f} ms/op, sink={sink})")


def bench_entry_flags():
    # Flat 10,000-entry archive (triggers O(N^2) tops scan & uncompiled regexes)
    names = [f"file_{i:05d}.png" for i in range(10000)]
    rep = D.Report()
    D.entry_flags(rep, names, [], [], 10000 * 1024, False, "ZIP archive")

    iters = 5
    t0 = time.perf_counter()
    sink = 0
    for _ in range(iters):
        rep = D.Report()
        D.entry_flags(rep, names, [], [], 10000 * 1024, False, "ZIP archive")
        sink += rep.extra["entries"] + len(rep.extra["top"])
    dt = (time.perf_counter() - t0) * 1000
    print(f"entry_flags(10k flat ZIP entries): {dt:.2f} ms total ({dt/iters:.2f} ms/op, sink={sink})")


if __name__ == "__main__":
    bench_scan_script()
    bench_entry_flags()
