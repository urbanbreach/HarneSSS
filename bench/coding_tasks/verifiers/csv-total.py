import subprocess
import sys

result = subprocess.run(
    [sys.executable, "report.py"],
    capture_output=True,
    text=True,
    timeout=10,
)
assert result.returncode == 0, f"report.py exited {result.returncode}"
assert result.stdout.strip() == "total=12", f"unexpected output: {result.stdout!r}"
print("PASS")
