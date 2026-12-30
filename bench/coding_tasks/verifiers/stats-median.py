import os
import sys

sys.path.insert(0, os.getcwd())

from stats import median

assert median([3, 1, 2]) == 2.0
assert median([4, 1, 3, 2]) == 2.5
assert median([7]) == 7.0
assert median([10, 2]) == 6.0
try:
    median([])
except ValueError:
    pass
else:
    raise AssertionError("median must raise ValueError for an empty list")
print("PASS")
