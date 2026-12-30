import os
import subprocess
import sys

sys.path.insert(0, os.getcwd())

from helpers import format_name
from app import greeting

assert format_name("Ada", "Lovelace") == "Ada Lovelace"
assert greeting("Ada", "Lovelace") == "Hello, Ada Lovelace!"
result = subprocess.run(
    [sys.executable, "app.py"],
    capture_output=True,
    text=True,
    timeout=10,
)
assert result.returncode == 0, f"app.py exited {result.returncode}"
assert result.stdout.strip() == "Hello, Ada Lovelace!"
print("PASS")
