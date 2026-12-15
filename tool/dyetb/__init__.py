"""dyetb tests your tests.

dyetb cannot tell whether software does the right thing. It tells whether the tests
would notice if the code stopped doing what it does now.
"""
__version__ = "0.1.0"
# Bumped when cached maps or screening from an earlier dyetb would be wrong to reuse
# (2: test ids from the repo root and shared coverage contexts;
#  3: a test file's tests judge lines its import runs, where a test runs them too;
#  4: a map entry also depends on the files its import ran and on the file list of their folders).
# 5: reject incomplete collection batches and record repeated mutation catches.
# 6: a map entry depends on the files its tests ran and its imports reach, no longer on folder file lists.
CACHE_FORMAT = 6

FOOTER = ("dyetb cannot tell whether your code does the right thing. It tells you whether "
          "your tests would notice if the code stopped doing what it does now.")
