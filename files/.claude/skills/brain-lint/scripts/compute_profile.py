#!/usr/bin/env python3
"""Measure this machine once and derive the brain's compute budgets (Pangea plan item 30).

Long jobs (the full test suite, mutation runs) used limits tuned to one slow Mac. This
script measures the machine (cores, memory, a fixed pure-Python workload timed against
the reference Mac) and writes `.brain/runtime.nosync/compute/profile.json`, which
`test_run.py`, `mutate.py` and the mutation-tester read. The reference Mac's values are
the floor: a slower machine keeps them; a faster one spends its headroom on coverage
(more parallel runs, more mutants), so the wall time of a job stays about the same.

The profile is machine-local (runtime.nosync, never committed). It is measured again by
itself when the machine changes (a new Mac, a second computer, a migrated brain) or when
it is older than MAX_AGE_DAYS; `show` then says `remeasured: true`.

Usage:
  compute_profile.py show [--root R]      print the profile, measuring it first if needed
  compute_profile.py measure [--root R]   measure now and write the profile
Read-only outside its own runtime file; standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

REL = Path(".brain/runtime.nosync/compute/profile.json")
VERSION = 1
MAX_AGE_DAYS = 90
# The reference machine: the FLOOR budgets below were tuned on it.
REF_BENCH_S = 0.30  # best run of the workload on the reference Mac (4 cores, 8 GB, idle), 2026-11-25
FLOOR = {"suite_jobs": 4, "mutation_jobs": 4, "mutation_max": 80, "mutation_budget_s": 600}
CAP = {"suite_jobs": 16, "mutation_jobs": 12, "mutation_max": 400}
MEM_PER_JOB_GB = 1.5


def memory_gb() -> float | None:
    try:  # sysconf works inside the macOS sandbox, where sysctl is refused
        return round(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**30, 1)
    except (AttributeError, OSError, ValueError):
        pass
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5)
            return round(int(out.stdout.strip()) / 2**30, 1)
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return round(int(line.split()[1]) / 2**20, 1)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def machine_id(cores: int, mem: float | None) -> str:
    # No host name: on macOS it follows the network, and a new network is not a new machine.
    raw = f"{platform.machine()}|{platform.processor()}|{platform.system()}|{cores}|{mem}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def workload() -> int:
    """A fixed single-thread workload: dict, string and arithmetic work like the tests do."""
    acc, d = 0, {}
    for i in range(300_000):
        k = f"k{i % 5000}"
        d[k] = d.get(k, 0) + i
        acc = (acc * 31 + len(k) + (i ^ (i >> 3))) % 1_000_003
    return acc + len(d)


def bench_seconds(repeat: int = 3) -> float:
    best = None
    for _ in range(repeat):
        t0 = time.perf_counter()
        workload()
        dt_s = time.perf_counter() - t0
        best = dt_s if best is None else min(best, dt_s)
    return round(best, 4)


def derive(cores: int, mem: float | None, speed: float) -> dict:
    """Budgets from the measures: mutants and wall budget never below FLOOR; parallel runs
    never above the cores (or the memory) and CAP. Whole test files (no -k) only when a
    single run is at least twice the reference's speed: more parallel runs do not make
    one slow test file faster."""
    usable = max(1, cores)
    if mem:
        usable = min(usable, max(1, int(mem // MEM_PER_JOB_GB)))
    suite_jobs = min(CAP["suite_jobs"], usable)
    mut_jobs = min(CAP["mutation_jobs"], usable)
    # Throughput relative to the reference (4 parallel runs at speed 1.0) buys more mutants
    # in the same wall time.
    factor = max(1.0, speed * mut_jobs / FLOOR["mutation_jobs"])
    mut_max = min(CAP["mutation_max"], int(FLOOR["mutation_max"] * factor))
    return {"suite_jobs": suite_jobs, "mutation_jobs": mut_jobs, "mutation_max": mut_max,
            "mutation_budget_s": FLOOR["mutation_budget_s"],
            "mutation_needs_k": speed < 2.0}


def measure() -> dict:
    cores = os.cpu_count() or 1
    mem = memory_gb()
    b = bench_seconds()
    speed = round(max(0.1, REF_BENCH_S / b), 2) if b > 0 else 1.0
    return {"version": VERSION, "measured_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "machine": machine_id(cores, mem), "cores": cores, "memory_gb": mem,
            "bench_s": b, "ref_bench_s": REF_BENCH_S, "speed": speed, **derive(cores, mem, speed)}


def stale(p: dict) -> str | None:
    if not isinstance(p, dict) or p.get("version") != VERSION:
        return "no profile"
    cores = os.cpu_count() or 1
    if p.get("machine") != machine_id(cores, memory_gb()):
        return "machine changed"
    try:
        age = dt.datetime.now().astimezone() - dt.datetime.fromisoformat(p["measured_at"])
    except (KeyError, TypeError, ValueError):
        return "no date"
    return "older than %d days" % MAX_AGE_DAYS if age.days > MAX_AGE_DAYS else None


def write(root: Path, prof: dict) -> None:
    path = root / REL
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(prof, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load(root: Path, write_ok: bool = True) -> tuple[dict, str | None]:
    """The current profile, measured again when stale; (profile, why it was remeasured or None)."""
    try:
        prof = json.loads((root / REL).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        prof = None
    why = stale(prof)
    if why:
        prof = measure()
        if write_ok:
            try:
                write(root, prof)
            except OSError:
                pass
    return prof, why


def budgets(root: Path, write_ok: bool = True) -> dict:
    """For callers (test_run, mutate): the derived numbers, FLOOR on any failure.
    write_ok=False measures without saving (mutate.py never writes the repository)."""
    try:
        prof, _ = load(root, write_ok)
        out = {k: prof[k] for k in FLOOR}
        if not all(type(v) is int and v > 0 for v in out.values()):
            raise ValueError("budgets must be positive integers")  # e.g. a hand-edited profile
        return out | {"mutation_needs_k": prof.get("mutation_needs_k") is not False}
    except Exception:  # a broken profile never breaks a test run
        return dict(FLOOR) | {"mutation_needs_k": True}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["show", "measure"])
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[4]))
    a = ap.parse_args(argv)
    root = Path(a.root)
    if a.cmd == "measure":
        prof, why = measure(), "asked"
        write(root, prof)
    else:
        prof, why = load(root)
    print(json.dumps({"ok": True, "remeasured": bool(why), "why": why, "profile": prof}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
