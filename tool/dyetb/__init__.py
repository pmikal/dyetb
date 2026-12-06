"""dyetb tests your tests.

dyetb cannot tell whether software does the right thing. It tells whether the tests
would notice if the code stopped doing what it does now.
"""
__version__ = "0.1.0"
# Bumped when cached maps or screening from an earlier dyetb would be wrong to reuse
# (2: test ids from the repo root and shared coverage contexts, D-074 items 2 and 3;
#  3: a test file's tests judge lines its import runs, where a test runs them too, D-075 item 1).
CACHE_FORMAT = 3

FOOTER = ("dyetb cannot tell whether your code does the right thing. It tells you whether "
          "your tests would notice if the code stopped doing what it does now.")
