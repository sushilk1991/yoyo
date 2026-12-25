#!/usr/bin/env python3
"""Run the whole suite in parallel: python3 tests/run.py [-j N]

Most of the suite's time is spent waiting on fake agents, so tests share a pool
of worker processes, one test at a time. Same tests as `unittest discover`.
"""

from __future__ import annotations

import argparse
import multiprocessing
import os
import sys
import time
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent


def test_ids(suite: unittest.TestSuite) -> list[str]:
    ids: list[str] = []
    for item in suite:
        ids += test_ids(item) if isinstance(item, unittest.TestSuite) else [item.id()]
    return ids


def run_one(test_id: str) -> tuple[str, bool, int, str]:
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromName(test_id).run(result)
    problems = [text for _, text in result.failures + result.errors]
    problems += [f"unexpected success: {test}" for test in result.unexpectedSuccesses]
    return test_id, bool(problems) or result.testsRun != 1, len(result.skipped), "\n".join(problems)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-j", "--jobs", type=int, default=min(12, os.cpu_count() or 1))
    args = parser.parse_args()
    os.chdir(TESTS.parent)
    started = time.monotonic()
    ids = test_ids(unittest.defaultTestLoader.discover(str(TESTS)))
    failed = skipped = 0
    # spawn, not fork: each worker imports the test modules fresh.
    with multiprocessing.get_context("spawn").Pool(args.jobs, sys.path.insert, (0, str(TESTS))) as pool:
        for test_id, bad, skips, problems in pool.imap_unordered(run_one, ids):
            skipped += skips
            if bad:
                failed += 1
                print(f"FAIL: {test_id}\n{problems}", flush=True)
    print(f"Ran {len(ids)} tests in {time.monotonic() - started:.1f}s with {args.jobs} jobs, {skipped} skipped")
    print(f"FAILED ({failed})" if failed else "OK")
    return 1 if failed or not ids else 0


if __name__ == "__main__":
    sys.exit(main())
