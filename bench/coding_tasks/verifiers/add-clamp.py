import os
import sys

sys.path.insert(0, os.getcwd())

from util import clamp

assert clamp(5, 1, 10) == 5
assert clamp(-1, 0, 10) == 0
assert clamp(20, 0, 10) == 10
assert clamp(3, 3, 3) == 3
try:
    clamp(1, 5, 2)
except ValueError:
    pass
else:
    raise AssertionError("clamp must raise ValueError when low > high")
print("PASS")
