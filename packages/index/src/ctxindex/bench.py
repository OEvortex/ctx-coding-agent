"""Benchmark: how fast, how much RAM, how many tokens a skeleton costs.

    uv run --project .lab/ctxindex python -m ctxindex.bench packages --json out.json

Sections: cold start (fresh process, import + grammar load), throughput over a corpus,
memory (peak RSS and tracemalloc), and the token economics of index-then-window versus
reading whole files.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import resource
import statistics
import subprocess
import sys
import time
import tracemalloc
from pathlib import Path

from .cli import iter_files
from .skeleton import estimate_tokens, index_source

WINDOW = 25


def _rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / 1024 if sys.platform != "darwin" else peak / (1024 * 1024)


def _median(values: list[float]) -> float:
    return statistics.median(values) if values else 0.0


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]


def cold_start() -> dict:
    """Fresh interpreter: import cost, then the first parse with a cold grammar cache."""
    code = (
        "import time, resource;"
        "t0 = time.perf_counter();"
        "import ctxindex;"
        "t1 = time.perf_counter();"
        "r1 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024;"
        "from ctxindex.skeleton import index_source;"
        "index_source('class A:\\n    def f(self):\\n        return 1\\n', 'x.py');"
        "t2 = time.perf_counter();"
        "r2 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024;"
        "index_source('class B:\\n    def g(self):\\n        return 2\\n', 'y.py');"
        "t3 = time.perf_counter();"
        "print(f'{(t1-t0)*1000:.1f} {(t2-t1)*1000:.1f} {(t3-t2)*1000:.1f} {r1:.1f} {r2:.1f}')"
    )
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent.parent))
    runs = []
    for _ in range(3):
        out = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True
        ).stdout.split()
        runs.append([float(value) for value in out])
    return {
        "import_ms": round(_median([run[0] for run in runs]), 1),
        "first_parse_ms": round(_median([run[1] for run in runs]), 1),
        "second_parse_ms": round(_median([run[2] for run in runs]), 1),
        "grammar_load_ms": round(_median([max(0.0, run[1] - run[2]) for run in runs]), 1),
        "rss_after_import_mb": round(_median([run[3] for run in runs]), 1),
        "rss_after_grammar_mb": round(_median([run[4] for run in runs]), 1),
    }


def throughput(files: list[Path], engine: str = "auto") -> dict:
    texts = [(path, path.read_text(encoding="utf-8", errors="replace")) for path in files]
    total_bytes = sum(len(text.encode()) for _, text in texts)

    for path, text in texts[:20]:
        index_source(text, str(path), engine=engine)  # warm every grammar the corpus uses

    rss_before = _rss_mb()
    per_file: list[float] = []
    items = 0
    skeleton_tokens = 0
    started = time.perf_counter()
    for path, text in texts:
        begin = time.perf_counter()
        skeleton = index_source(text, str(path), engine=engine)
        per_file.append((time.perf_counter() - begin) * 1000)
        items += skeleton.count()
        skeleton_tokens += estimate_tokens(skeleton.render())
    elapsed = time.perf_counter() - started
    rss_after = _rss_mb()

    # tracemalloc traces every allocation, so it measures peak memory on its own pass
    tracemalloc.start()
    for path, text in texts[: min(50, len(texts))]:
        index_source(text, str(path), engine=engine).render()
    _, peak_alloc = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return {
        "files": len(texts),
        "mb": round(total_bytes / 1_000_000, 2),
        "total_ms": round(elapsed * 1000, 1),
        "files_per_s": round(len(texts) / elapsed, 1),
        "mb_per_s": round(total_bytes / 1_000_000 / elapsed, 2),
        "median_ms": round(_median(per_file), 2),
        "p95_ms": round(_p95(per_file), 2),
        "max_ms": round(max(per_file), 2) if per_file else 0.0,
        "items": items,
        "rss_before_mb": round(rss_before, 1),
        "rss_peak_mb": round(rss_after, 1),
        "tracemalloc_peak_mb": round(peak_alloc / 1_000_000, 2),
        "skeleton_tokens": skeleton_tokens,
    }


def token_economics(files: list[Path], sample: int = 60) -> dict:
    """Per task: read the whole file, or read its skeleton and one item's 25-line window."""
    texts = [(path, path.read_text(encoding="utf-8", errors="replace")) for path in files]
    texts = [pair for pair in texts if pair[1].count("\n") >= 40]
    random.Random(7).shuffle(texts)
    picked = texts[:sample]

    full_total = 0
    combo_total = 0
    skeleton_total = 0
    window_total = 0
    ratios = []
    rows = []
    for path, text in picked:
        lines = text.splitlines()
        skeleton = index_source(text, str(path))
        rendered = skeleton.render()
        full = estimate_tokens(text)
        skel = estimate_tokens(rendered)
        leaves = [item for item in skeleton.items for _ in item.walk()]
        target = max(leaves, key=lambda item: item.lines) if leaves else None
        if target is None:
            continue
        start = max(1, target.start)
        end = min(len(lines), start + WINDOW - 1)
        window = estimate_tokens("\n".join(lines[start - 1 : end]))
        full_total += full
        skeleton_total += skel
        window_total += window
        combo_total += skel + window
        ratios.append(full / max(skel + window, 1))
        rows.append(
            {
                "path": str(path),
                "lines": len(lines),
                "full_tokens": full,
                "skeleton_tokens": skel,
                "window_tokens": window,
                "saved_pct": round(100 * (1 - (skel + window) / full), 1),
            }
        )

    saved_pct = 100 * (1 - combo_total / full_total) if full_total else 0
    return {
        "files": len(rows),
        "window_lines": WINDOW,
        "full_tokens": full_total,
        "skeleton_tokens": skeleton_total,
        "window_tokens": window_total,
        "combo_tokens": combo_total,
        "per_task_full": round(full_total / max(len(rows), 1)),
        "per_task_combo": round(combo_total / max(len(rows), 1)),
        "saved_pct": round(saved_pct, 1),
        "median_ratio": round(_median(ratios), 2),
        "worst_saved_pct": round(min((float(row["saved_pct"]) for row in rows), default=0.0), 1),
        "best_saved_pct": round(max((float(row["saved_pct"]) for row in rows), default=0.0), 1),
    }


def end_to_end(repo_root: Path, target: Path) -> dict:
    """What a shell-out costs: one fresh process that prints every skeleton."""
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent.parent))
    started = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", "ctxindex.cli", str(target), "--metrics"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(repo_root),
    )
    elapsed = time.perf_counter() - started
    return {
        "exit_code": proc.returncode,
        "wall_ms": round(elapsed * 1000, 1),
        "output_bytes": len(proc.stdout.encode()),
    }


def single_file_cold(files: list[Path]) -> dict:
    """The cost an agent pays for one call: fresh process, one file, skeleton printed."""
    biggest = max(files, key=lambda path: path.stat().st_size)
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent.parent))
    timings = []
    for _ in range(3):
        started = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, "-m", "ctxindex.cli", str(biggest)],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        timings.append((time.perf_counter() - started) * 1000)
    return {
        "file": str(biggest),
        "lines": biggest.read_text(encoding="utf-8", errors="replace").count("\n") + 1,
        "wall_ms": round(_median(timings), 1),
        "output_bytes": len(proc.stdout.encode()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ctxindex.bench")
    parser.add_argument("target", nargs="?", default="packages", help="directory to index")
    parser.add_argument("--json", dest="json_out", default=None, help="write results as JSON")
    parser.add_argument("--sample", type=int, default=60, help="files in the token simulation")
    parser.add_argument(
        "--ext", default=None, help="comma separated extensions to keep, like .py,.rs"
    )
    parser.add_argument("--engine", choices=("auto", "ast", "tree-sitter"), default="auto")
    args = parser.parse_args(argv)

    target = Path(args.target)
    files = iter_files([str(target)])
    if args.ext:
        wanted = {ext if ext.startswith(".") else "." + ext for ext in args.ext.split(",")}
        files = [path for path in files if path.suffix in wanted]
    if not files:
        print(f"bench: no indexable files under {target}", file=sys.stderr)
        return 1

    cold = cold_start()
    single = single_file_cold(files)
    speed = throughput(files, args.engine)
    tokens = token_economics(files, sample=args.sample)
    shell = end_to_end(Path.cwd(), target)

    print(f"corpus: {target} · {speed['files']} files · {speed['mb']} MB\n")
    print("cold start (fresh process)")
    print(f"  import ctxindex              {cold['import_ms']:>7.1f} ms")
    print(f"  first parse (grammar load)   {cold['first_parse_ms']:>7.1f} ms")
    print(f"  second parse (warm)          {cold['second_parse_ms']:>7.1f} ms")
    print(f"  grammar load share           {cold['grammar_load_ms']:>7.1f} ms")
    imports = f"{cold['rss_after_import_mb']:>7.1f} / {cold['rss_after_grammar_mb']:.1f} MB"
    print(f"  RSS after import / grammar   {imports}\n")

    print("throughput (warm, one process)")
    print(f"  total                        {speed['total_ms']:>7.1f} ms")
    print(f"  files/s                      {speed['files_per_s']:>7.1f}")
    print(f"  MB/s                         {speed['mb_per_s']:>7.2f}")
    print(
        f"  per file median / p95 / max  "
        f"{speed['median_ms']:>7.2f} / {speed['p95_ms']:.2f} / {speed['max_ms']:.2f} ms"
    )
    print(f"  items found                  {speed['items']:>7}\n")

    print("memory")
    print(f"  RSS before corpus            {speed['rss_before_mb']:>7.1f} MB")
    print(f"  RSS peak (whole run)         {speed['rss_peak_mb']:>7.1f} MB")
    print(f"  tracemalloc peak (indexing)  {speed['tracemalloc_peak_mb']:>7.2f} MB\n")

    window = tokens["window_lines"]
    print(f"tokens ({tokens['files']} files, skeleton + {window}-line window vs whole file)")
    print(f"  read whole files             {tokens['full_tokens']:>8} tokens")
    print(f"  index only                   {tokens['skeleton_tokens']:>8} tokens")
    print(f"  index + one window           {tokens['combo_tokens']:>8} tokens")
    spread = f"median {tokens['median_ratio']}x, worst {tokens['worst_saved_pct']}%"
    print(f"  saved                        {tokens['saved_pct']:>7.1f}%  ({spread})")
    per_task = f"{tokens['per_task_full']} → {tokens['per_task_combo']} tokens"
    print(f"  per task                     {per_task}\n")

    print("one call, fresh process (biggest file)")
    print(f"  {single['file']}")
    call = f"{single['output_bytes']} B skeleton in {single['wall_ms']} ms"
    print(f"  {single['lines']} lines → {call}\n")

    print("shell-out (fresh process, --metrics over corpus)")
    print(f"  wall                         {shell['wall_ms']:>7.1f} ms")
    print(f"  stdout                       {shell['output_bytes']:>7} B")

    if args.json_out:
        payload = {
            "cold": cold,
            "single": single,
            "throughput": speed,
            "tokens": tokens,
            "shell": shell,
        }
        Path(args.json_out).write_text(json.dumps(payload, indent=2))
        print(f"\nwrote {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
