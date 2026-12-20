"""Run the Python test modules in parallel processes, one module per process.

The suite is many independent modules, most of them waiting on subprocesses (Ansible,
git, Docker), so a few workers per CPU finish it in a fraction of the sequential time.
Each module runs alone in a fresh interpreter (``python -m unittest <module>``), so no
module shares process state with another. The slowest known modules start first. A module
that exceeds its time limit fails the run and is named, instead of holding the whole job.

    python tool/ci/run_tests.py [--workers N] [--timeout SECONDS] [pattern ...]

Exit status 0 only when every module passed; the output of failed modules is printed in full.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
TESTS = ROOT / "tests"
# Measured as the slowest (2026-11-29); starting them first keeps the run short.
SLOW_FIRST = (
    "test_container_profiles", "test_deployment_workflows", "test_admin_auth", "test_deployment_build",
    "test_deployment_inputs_role", "test_deployment_completion", "test_deployment_split", "test_import_layout",
    "test_deployment_operator", "test_deployment_native", "test_pi_handover_state", "test_deployment_updater",
)


def modules(patterns: list[str]) -> list[str]:
    found = sorted({path.stem for pattern in (patterns or ["test_*.py"]) for path in TESTS.glob(pattern)})
    first = [name for name in SLOW_FIRST if name in found]
    return first + [name for name in found if name not in first]


def run_module(name: str, timeout: int) -> tuple[str, int, float, str]:
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(TESTS), os.environ.get("PYTHONPATH")]))}
    started = time.monotonic()
    try:
        result = subprocess.run([sys.executable, "-m", "unittest", name], cwd=ROOT, env=environment,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout)
        return name, result.returncode, time.monotonic() - started, result.stdout
    except subprocess.TimeoutExpired as error:
        output = error.stdout if isinstance(error.stdout, str) else (error.stdout or b"").decode(errors="replace")
        return name, -1, time.monotonic() - started, output + f"\n{name} did not finish within {timeout} s.\n"


def summary(output: str) -> str:
    lines = [line for line in output.strip().splitlines() if line.startswith(("Ran ", "OK", "FAILED"))]
    return " ".join(lines[-2:])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--workers", type=int, default=max(2, (os.cpu_count() or 2) * 2))
    parser.add_argument("--timeout", type=int, default=300, help="seconds per module (default 300)")
    parser.add_argument("patterns", nargs="*", help="file patterns under tests/ (default test_*.py)")
    args = parser.parse_args()
    names = modules(args.patterns)
    started = time.monotonic()
    failed: list[tuple[str, int, str]] = []
    totals = {"tests": 0, "skipped": 0}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(run_module, name, args.timeout) for name in names]
        for future in as_completed(futures):
            name, code, seconds, output = future.result()
            print(f"{'ok  ' if code == 0 else 'FAIL'} {seconds:6.1f}s {name}  {summary(output)}", flush=True)
            for line in output.splitlines():
                if line.startswith("Ran ") and line.split()[1].isdigit():
                    totals["tests"] += int(line.split()[1])
                if line.startswith(("OK (", "FAILED (")) and "skipped=" in line:
                    totals["skipped"] += int(line.split("skipped=")[1].split(")")[0].split(",")[0])
            if code != 0:
                failed.append((name, code, output))
    for name, code, output in sorted(failed):
        print(f"\n===== {name} (exit {code}) =====\n{output}", flush=True)
    print(f"\n{len(names) - len(failed)} of {len(names)} test modules passed ({totals['tests']} tests, "
          f"{totals['skipped']} skipped) in {time.monotonic() - started:.0f} s with {args.workers} workers.", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
