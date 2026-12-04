#!/usr/bin/env python3
"""Run I00's top-level e2e discovery unchanged on the joint tree.

The joint tree adds the e2e/parallel_d package, whose tests import relative to their own directory;
D's suite runs unchanged in the D11 job, so this discovery skips that package and keeps I00's set.
"""
import sys
import unittest

SKIPPED = ("parallel_d.", "unittest.loader._FailedTest.parallel_d.")


def tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from tests(item)
        else:
            yield item


def main():
    found = unittest.TestLoader().discover("e2e", pattern="test_*.py")
    kept = unittest.TestSuite(t for t in tests(found) if not t.id().startswith(SKIPPED))
    result = unittest.TextTestRunner(verbosity=1).run(kept)
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
