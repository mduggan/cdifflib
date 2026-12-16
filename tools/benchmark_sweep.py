#!/usr/bin/env python
"""Benchmark difflib implementations across stream types and sizes.

Runs tests/cdifflib_tests.py for each implementation, stream type and size,
choosing the iteration count so each measurement takes about --target
seconds, and writes the results as JSON for tools/plot_benchmark.py.

Implementations timed:
  * difflib (always)
  * cydifflib, if it is importable (pip install cydifflib)
  * an older cdifflib build, if --baseline-path is given
  * the current cdifflib build: whatever `import cdifflib` finds, or the
    build in --current-path

Example, comparing against a 1.2.9 build unpacked in /tmp/cdifflib-1.2.9:
  python tools/benchmark_sweep.py --baseline-path /tmp/cdifflib-1.2.9 \\
      --baseline-label "cdifflib 1.2.9"

The full sweep takes a while (pure-Python difflib needs about a minute per
run on 100,000 realistic lines).
"""

import argparse
import datetime
import json
import os
import platform
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH = os.path.join(ROOT, "tests", "cdifflib_tests.py")

# (mode, autojunk) for each stream type; see the README's Performance section.
STREAMS = [("uniform", False), ("realistic", False), ("realistic", True)]

RESULT_RE = re.compile(
    r"Diff from ([\w.]+) is (\d+)\s+"
    r"\(best ([\d.]+)ms, median ([\d.]+)ms over (\d+) runs\)"
)


def env_with_path(path):
    env = dict(os.environ)
    if path:
        env["PYTHONPATH"] = os.pathsep.join(
            p for p in (path, env.get("PYTHONPATH")) if p
        )
    return env


def can_import(python, module, path=None):
    return (
        subprocess.run(
            [python, "-P", "-c", "import " + module],
            env=env_with_path(path),
            capture_output=True,
        ).returncode
        == 0
    )


def cdifflib_version(python, path):
    out = subprocess.run(
        [python, "-P", "-c", "import cdifflib; print(cdifflib.__version__)"],
        env=env_with_path(path),
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.strip()


def machine_name():
    if sys.platform == "darwin":
        try:
            return subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            pass
    return platform.processor() or platform.machine()


def run_bench(python, impl, mode, autojunk, lines, niter):
    args = [
        python,
        BENCH,
        "-m",
        mode,
        "-l",
        str(lines),
        "-d",
        str(max(1, lines // 100)),
        "-n",
        str(niter),
    ]
    if autojunk:
        args.append("-j")
    args += impl["args"]
    out = subprocess.run(
        args,
        cwd=ROOT,
        env=env_with_path(impl["path"]),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    for name, diffs, best, median, n in RESULT_RE.findall(out):
        if name == impl["class"]:
            return {
                "best": float(best),
                "median": float(median),
                "n": int(n),
                "diffs": int(diffs),
            }
    raise RuntimeError("no result for %s in:\n%s" % (impl["class"], out))


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--target",
        type=float,
        default=3.0,
        help="seconds to spend on each measurement (default %(default)s)",
    )
    parser.add_argument(
        "--min-runs",
        type=int,
        default=3,
        help="minimum runs per measurement (default %(default)s)",
    )
    parser.add_argument(
        "--sizes",
        default="1000,10000,100000",
        help="comma-separated line counts (default %(default)s)",
    )
    parser.add_argument(
        "--out",
        default=os.path.join(ROOT, "docs", "benchmark.json"),
        help="output JSON (default docs/benchmark.json)",
    )
    parser.add_argument(
        "--python", default=sys.executable, help="interpreter to benchmark with"
    )
    parser.add_argument(
        "--current-path", help="directory holding the cdifflib build to test"
    )
    parser.add_argument(
        "--current-label", help="label for it (default: cdifflib <version>)"
    )
    parser.add_argument(
        "--baseline-path", help="directory holding an older cdifflib build"
    )
    parser.add_argument("--baseline-label", help="label for the older build")
    parser.add_argument(
        "--no-cydifflib", action="store_true", help="skip cydifflib even if present"
    )
    opts = parser.parse_args()

    py = opts.python
    impls = [
        {
            "role": "difflib",
            "label": "difflib",
            "path": opts.current_path,
            "class": "difflib.SequenceMatcher",
            "args": ["-c"],
        }
    ]
    if not opts.no_cydifflib and can_import(py, "cydifflib"):
        version = subprocess.run(
            [py, "-c", "import importlib.metadata as m; print(m.version('cydifflib'))"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        impls.append(
            {
                "role": "other",
                "label": ("cydifflib " + version).strip(),
                "path": opts.current_path,
                "class": "cydifflib._initialize.SequenceMatcher",
                "args": ["-o", "cydifflib.SequenceMatcher"],
            }
        )
    if opts.baseline_path:
        impls.append(
            {
                "role": "baseline",
                "label": opts.baseline_label
                or "cdifflib " + cdifflib_version(py, opts.baseline_path),
                "path": opts.baseline_path,
                "class": "cdifflib.CSequenceMatcher",
                "args": [],
            }
        )
    impls.append(
        {
            "role": "current",
            "label": opts.current_label
            or "cdifflib " + cdifflib_version(py, opts.current_path),
            "path": opts.current_path,
            "class": "cdifflib.CSequenceMatcher",
            "args": [],
        }
    )

    labels = [i["label"] for i in impls]
    if len(set(labels)) != len(labels):
        parser.error(
            "implementation labels must differ (got %s); use --current-label "
            "or --baseline-label" % ", ".join(labels)
        )

    python_version = subprocess.run(
        [py, "-c", "import platform; print(platform.python_version())"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    sizes = [int(s) for s in opts.sizes.split(",")]
    rows = []
    for mode, autojunk in STREAMS:
        for lines in sizes:
            row = {"mode": mode, "autojunk": autojunk, "lines": lines, "results": {}}
            for impl in impls:
                estimate = run_bench(py, impl, mode, autojunk, lines, 1)["best"]
                niter = max(
                    opts.min_runs, int(opts.target / max(estimate / 1000, 1e-6))
                )
                res = run_bench(py, impl, mode, autojunk, lines, niter)
                row["results"][impl["label"]] = res
                print(
                    "%-9s %-8s %7d  %-16s best %10.3f ms  (%d runs)"
                    % (
                        mode,
                        "autojunk" if autojunk else "",
                        lines,
                        impl["label"],
                        res["best"],
                        res["n"],
                    ),
                    flush=True,
                )
            diffs = {r["diffs"] for r in row["results"].values()}
            if len(diffs) != 1:
                sys.exit("implementations disagree on %s/%d: %s" % (mode, lines, diffs))
            rows.append(row)

    data = {
        "meta": {
            "machine": machine_name(),
            "python": python_version,
            "date": datetime.date.today().isoformat(),
            "target_seconds": opts.target,
            "min_runs": opts.min_runs,
        },
        "implementations": [{"role": i["role"], "label": i["label"]} for i in impls],
        "rows": rows,
    }
    os.makedirs(os.path.dirname(os.path.abspath(opts.out)), exist_ok=True)
    with open(opts.out, "w") as f:
        json.dump(data, f, indent=1)
        f.write("\n")
    print("wrote", opts.out)


if __name__ == "__main__":
    main()
