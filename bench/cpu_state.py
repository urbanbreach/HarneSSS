#!/usr/bin/env python3
"""Small, dependency-free CPU and worker-configuration disclosure snapshot."""
import argparse
import glob
import json
import os
from pathlib import Path
import re
import resource
import statistics
import subprocess
import tempfile

WALK_MAX_WORKERS = 32


def _text(path):
    try:
        return Path(path).read_text().strip()
    except (OSError, UnicodeError):
        return None


def _loadavg():
    fields = _text("/proc/loadavg")
    values = {"1m": None, "5m": None, "15m": None}
    if fields is not None:
        try:
            parts = fields.split()
            for key, value in zip(("1m", "5m", "15m"), parts):
                values[key] = float(value)
        except (ValueError, IndexError):
            pass
    return values


def _cpu_state():
    try:
        names = glob.glob("/sys/devices/system/cpu/cpu[0-9]*")
    except OSError:
        names = []
    cores = sorted((Path(name) for name in names if Path(name).name[3:].isdigit()),
                   key=lambda path: int(path.name[3:]))
    governors = {}
    frequencies = {}
    for core in cores:
        governors[core.name] = _text(core / "cpufreq" / "scaling_governor")
        value = _text(core / "cpufreq" / "scaling_cur_freq")
        try:
            frequencies[core.name] = int(value) if value is not None else None
        except ValueError:
            frequencies[core.name] = None
    present_governors = sorted({value for value in governors.values() if value is not None})
    present_frequencies = [value for value in frequencies.values() if value is not None]
    return {
        "scaling_governor": (present_governors[0] if len(present_governors) == 1
                             else present_governors or None),
        "scaling_governor_per_core": governors,
        "scaling_cur_freq": {
            "min": min(present_frequencies) if present_frequencies else None,
            "median": statistics.median(present_frequencies) if present_frequencies else None,
            "max": max(present_frequencies) if present_frequencies else None,
            "per_core": frequencies,
        },
    }


def _rg_threads():
    try:
        with tempfile.TemporaryDirectory(prefix="harness-cpu-state-") as temporary:
            root = Path(temporary)
            (root / "trivial.txt").write_text("cpu-state-needle\n")
            for name in ("home", "config", "state", "cache"):
                (root / name).mkdir()
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(root / "home"),
                "XDG_CONFIG_HOME": str(root / "config"),
                "XDG_STATE_HOME": str(root / "state"),
                "XDG_CACHE_HOME": str(root / "cache"),
                "TMPDIR": str(root),
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
            }
            completed = subprocess.run(
                ["/usr/bin/rg", "--debug", "--no-config", "cpu-state-needle", "."],
                cwd=root, env=env, capture_output=True, timeout=10,
            )
            if completed.returncode != 0:
                return None
            output = (completed.stdout + completed.stderr).decode("utf-8", "replace")
            match = re.search(r"\busing\s+(\d+)\s+thread\(s\)", output)
            return int(match.group(1)) if match else None
    except Exception:
        # This is disclosure, not a benchmark dependency: any probe failure is null.
        return None


def snapshot(file_count=None):
    """Return the same keys on every host; unavailable measurements are null.

    file_count is the fixture's file count and is recorded as an input to the
    native worker calculation; it is not a claim about the actual worker count.
    """
    cpu_count = os.cpu_count()
    try:
        nofile_soft = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    except (OSError, ValueError):
        nofile_soft = None
    state = {
        "loadavg": _loadavg(),
        "cpu_count": cpu_count,
        "nofile_soft": nofile_soft,
        "rg_threads": _rg_threads(),
        "native_worker_count_inputs": {
            "cpu_count": cpu_count,
            "walk_MAX_WORKERS": WALK_MAX_WORKERS,
            "nofile_soft": nofile_soft,
            "file_count": file_count,
        },
    }
    state.update(_cpu_state())
    return state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file-count", type=int, default=None)
    args = parser.parse_args()
    print(json.dumps(snapshot(file_count=args.file_count), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
