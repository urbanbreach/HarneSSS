"""Six deterministic offline coding tasks with fixtures and verifiers.

Each task starts from a fresh copy of ``fixtures/<id>`` in an isolated
workspace.  A task passes when the agent exits 0 and the hidden verifier in
``verifiers/<id>.py`` succeeds against the workspace.  ``mock_actions`` is the
scripted tool-call sequence used by ``bench/mock_coding_provider.py``; prompts
carry a stable ``[task:<id>]`` marker so the mock provider can select the
script without inspecting host state.
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
VERIFIERS = HERE / "verifiers"

CALC_FIXED = """def average(values):
    if not values:
        return None
    return sum(values) / len(values)
"""

UTIL_FIXED = """def clamp(value, low, high):
    if low > high:
        raise ValueError("low must not exceed high")
    if value < low:
        return low
    if value > high:
        return high
    return value
"""

SETTINGS_FIXED = """{
  "name": "worker",
  "timeout": 30,
  "retries": 3,
  "endpoint": "http://127.0.0.1:8080"
}
"""

REPORT_FIXED = """import csv

with open("sales.csv", newline="") as handle:
    rows = list(csv.DictReader(handle))

print("total=" + str(sum(int(row["amount"]) for row in rows)))
"""

STATS_FIXED = """def median(values):
    if not values:
        raise ValueError("median() arg is an empty sequence")
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 0:
        return (ordered[middle - 1] + ordered[middle]) / 2.0
    return float(ordered[middle])
"""

HELPERS_FIXED = """def format_name(first, last):
    return f"{first} {last}"
"""

APP_FIXED = """from helpers import format_name


def greeting(first, last):
    return "Hello, " + format_name(first, last) + "!"


if __name__ == "__main__":
    print(greeting("Ada", "Lovelace"))
"""

TASKS = [
    {
        "id": "fix-average",
        "title": "Fix average() bug",
        "prompt": (
            "[task:fix-average]\n"
            "The function average() in calc.py returns wrong results. Fix calc.py "
            "so average(values) returns the arithmetic mean as a float and returns "
            "None for an empty list. Keep the public function name and signature."
        ),
        "fixture": "fix-average",
        "verifier": "fix-average.py",
        "mock_actions": [
            {"tool": "bwrite", "arguments": {"path": "calc.py", "content": CALC_FIXED}},
        ],
    },
    {
        "id": "add-clamp",
        "title": "Implement clamp()",
        "prompt": (
            "[task:add-clamp]\n"
            "Implement clamp(value, low, high) in util.py so values below low return "
            "low, values above high return high, and in-range values are unchanged. "
            "Raise ValueError when low > high."
        ),
        "fixture": "add-clamp",
        "verifier": "add-clamp.py",
        "mock_actions": [
            {"tool": "bwrite", "arguments": {"path": "util.py", "content": UTIL_FIXED}},
        ],
    },
    {
        "id": "fix-settings",
        "title": "Repair JSON settings",
        "prompt": (
            "[task:fix-settings]\n"
            "Fix settings.json so it is valid JSON with integer timeout 30 and "
            "integer retries 3, keeping name and endpoint unchanged."
        ),
        "fixture": "fix-settings",
        "verifier": "fix-settings.py",
        "mock_actions": [
            {"tool": "bwrite", "arguments": {"path": "settings.json", "content": SETTINGS_FIXED}},
        ],
    },
    {
        "id": "csv-total",
        "title": "Fix CSV total report",
        "prompt": (
            "[task:csv-total]\n"
            "Fix report.py so it reads sales.csv from the current directory and "
            "prints total=<sum> where <sum> is the integer sum of the amount column."
        ),
        "fixture": "csv-total",
        "verifier": "csv-total.py",
        "mock_actions": [
            {"tool": "bwrite", "arguments": {"path": "report.py", "content": REPORT_FIXED}},
        ],
    },
    {
        "id": "stats-median",
        "title": "Fix median() for even lengths",
        "prompt": (
            "[task:stats-median]\n"
            "Fix median(values) in stats.py to return the arithmetic middle value "
            "for odd lengths and the average of the two middle values for even "
            "lengths. Raise ValueError for an empty list."
        ),
        "fixture": "stats-median",
        "verifier": "stats-median.py",
        "mock_actions": [
            {"tool": "bwrite", "arguments": {"path": "stats.py", "content": STATS_FIXED}},
        ],
    },
    {
        "id": "fix-imports",
        "title": "Fix helper module and import",
        "prompt": (
            "[task:fix-imports]\n"
            "Fix helpers.py and app.py so format_name(first, last) returns "
            "\"First Last\" and app.py imports it correctly. greeting(\"Ada\", "
            "\"Lovelace\") must return \"Hello, Ada Lovelace!\" and running app.py "
            "must print that line."
        ),
        "fixture": "fix-imports",
        "verifier": "fix-imports.py",
        "mock_actions": [
            {"tool": "bwrite", "arguments": {"path": "helpers.py", "content": HELPERS_FIXED}},
            {"tool": "bwrite", "arguments": {"path": "app.py", "content": APP_FIXED}},
        ],
    },
]

TASK_BY_ID = {task["id"]: task for task in TASKS}


def fixture_dir(task):
    """Return the fixture directory for a task mapping."""
    return FIXTURES / task["fixture"]


def verifier_path(task):
    """Return the hidden verifier script path for a task mapping."""
    return VERIFIERS / task["verifier"]
