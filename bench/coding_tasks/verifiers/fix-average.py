import os
import sys

sys.path.insert(0, os.getcwd())

from calc import average

assert average([1, 2, 3]) == 2.0
assert average([2, 4]) == 3.0
assert average([5]) == 5.0
assert average([]) is None
print("PASS")
