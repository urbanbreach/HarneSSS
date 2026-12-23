#!/usr/bin/env python3
"""Actual-TUI content-turn microbenchmark; not a gate or reference comparison.
Turn added latency is paired fixture-minus-empty wall time for the same position/repetition.
Stall added latency is paired 2 s-deadline-stall minus 0.1 s-delay cancellation time.
Samples are (startup resolves, first seconds/resolves/fetches, follow-up seconds/resolves/fetches)."""

import argparse
import importlib.util
import json
import math
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ("empty", "selected-4k", "selected-64k", "nested-agents")
POSITIONS = ("first", "follow-up")


def load_scaffolding(binary):
    path = ROOT / "tests/content_runtime_integration.py"
    spec = importlib.util.spec_from_file_location("content_tui_scaffolding", path)
    module = importlib.util.module_from_spec(spec)
    sys.argv = [str(path), str(binary)]; spec.loader.exec_module(module)
    return module


def stats(values):
    return {"median": statistics.median(values), "p95": sorted(values)[math.ceil(.95 * len(values)) - 1], "samples": values}


def measure_turn(m, fixture, repetition):
    case = m.Case(f"benchmark {fixture} {repetition}")
    if fixture.startswith("selected"):
        case.install("bulk", b"x" * (4096 if fixture == "selected-4k" else 65536), kind="skill")
        case.manager("content", "select", "bulk")
    elif fixture == "nested-agents":
        (case.workspace / "AGENTS.md").write_bytes(b"ROOT-AGENTS\n")
        (case.workspace / "sub").mkdir()
        (case.workspace / "sub/AGENTS.md").write_bytes(b"NESTED-AGENTS\n")
        case.manager("content", "trust", "add", case.workspace)
    runtime, log, control = m.install_manager_proxy(case, "benchmark proxy")
    tui = m.ready_tui(runtime, case, fake=False, session="bench")
    try:
        startup = len(m.manager_calls(log, "resolve"))
        m.require(startup == 1, startup)
        turns = []
        for text in ("first", "second"):
            before = [len(m.manager_calls(log, kind)) for kind in ("resolve", "fetch")]
            started = time.monotonic()
            m.complete_tui_turn(tui, text)
            after = [len(m.manager_calls(log, kind)) for kind in ("resolve", "fetch")]
            turns.append((time.monotonic() - started, after[0] - before[0], after[1] - before[1]))
            m.require(turns[-1][1:] == (1, 0), turns[-1])
        return (startup, *turns[0], *turns[1])
    finally:
        tui.close()


def measure_stall(m, repetition, delay):
    case = m.Case(f"benchmark stall {repetition} {delay}")
    runtime, log, control = m.install_manager_proxy(case, "benchmark stall proxy")
    m.proxy_mode(control, resolve_at=2, stall=True, delay=delay)
    tui = m.ready_tui(runtime, case, fake=False)
    try:
        requests, startup = len(m.REQUESTS), len(m.manager_calls(log, "resolve"))
        mark = m.submit_tui(tui, "cancel")
        deadline = time.monotonic() + 1
        while len(m.manager_calls(log, "resolve")) < 2 and time.monotonic() < deadline: time.sleep(.01)
        m.require(startup == 1 and len(m.manager_calls(log, "resolve")) == 2, "stall did not start")
        started = time.monotonic()
        tui.send(b"\x03"); tui.wait(b"cancelled", after=mark, timeout=4)
        elapsed = time.monotonic() - started
        m.require(len(m.REQUESTS) == requests, "cancelled turn reached the provider")
        return elapsed, startup, len(m.manager_calls(log, "resolve")) - startup, len(m.manager_calls(log, "fetch"))
    finally:
        tui.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=ROOT / "harness")
    parser.add_argument("--iterations", type=int, default=5)
    parser.add_argument("--output", type=Path, default=Path("/tmp/harnes-content-tui-benchmark.json"))
    args = parser.parse_args()
    if args.iterations < 2: parser.error("--iterations must be at least 2")
    command = [sys.executable, __file__, *sys.argv[1:]]
    m = load_scaffolding(args.binary.resolve())
    try:
        samples = {(fixture, repetition): measure_turn(m, fixture, repetition)
                   for repetition in range(args.iterations) for fixture in FIXTURES}
        summary = {}; baselines = [measure_stall(m, repetition, .1) for repetition in range(args.iterations)]; stalls = [measure_stall(m, repetition, 10) for repetition in range(args.iterations)]
        for fixture in FIXTURES:
            for index, position in enumerate(POSITIONS):
                offset = 1 + index * 3
                selected = [samples[(fixture, repetition)] for repetition in range(args.iterations)]
                empty = [samples[("empty", repetition)][offset] for repetition in range(args.iterations)]
                seconds = [sample[offset] for sample in selected]
                summary[f"{fixture}:{position}"] = {
                    "seconds": stats(seconds), "added_seconds": stats([a - b for a, b in zip(seconds, empty)]),
                    "startup_resolve_calls": sorted({sample[0] for sample in selected}),
                    "resolve_calls": sorted({sample[offset + 1] for sample in selected}),
                    "fetch_calls": sorted({sample[offset + 2] for sample in selected})}
        summary["stalled-cancellation"] = {
            "seconds": stats([row[0] for row in stalls]),
            "added_seconds": stats([row[0] - base[0] for row, base in zip(stalls, baselines)]),
            "startup_resolve_calls": sorted({row[1] for row in stalls}),
            "resolve_calls": sorted({row[2] for row in stalls}), "fetch_calls": sorted({row[3] for row in stalls})}
        report = {"measurement_label": "single-host wall clock; no external reference comparison or gate",
                  "added_definition": "turns: paired fixture-empty; stalls: paired 10 s-delay/2 s-deadline minus 0.1 s-delay; negatives retained",
                  "binary": str(args.binary.resolve()), "iterations": args.iterations, "command": command,
                  "samples": {f"{fixture}:{repetition}": sample for (fixture, repetition), sample in samples.items()},
                  "stalled_samples": stalls, "stalled_baseline_samples": baselines, "summary": summary}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps({"output": str(args.output), "summary": summary}, indent=2))
    finally:
        m.cleanup()


if __name__ == "__main__":
    main()
