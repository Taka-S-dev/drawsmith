"""Run the tests: all of them, or with --quick only those that start no browser, JVM or matplotlib.

    python tools/run_tests.py           # everything (about a minute)
    python tools/run_tests.py --quick   # the fast part (about ten seconds), run before each commit

Skipped tests are listed by name: a test skipped because an engine is missing
did not check anything, and a green run with skips is not a full check.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"

# Modules whose tests start no browser, JVM or matplotlib (Graphviz and the
# shapes engine are fast). Everything else runs before a push.
QUICK = (
    "test_show",
    "test_install",
    "test_drawio",
    "test_shapes",
    "test_markdown",
    "test_core",
    "test_graphviz",
    "test_fit",
)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    quick = "--quick" in sys.argv[1:]
    sys.path.insert(0, str(TESTS))
    loader = unittest.TestLoader()
    if quick:
        suite = unittest.TestSuite(loader.discover(str(TESTS), pattern=f"{name}.py", top_level_dir=str(TESTS)) for name in QUICK)
    else:
        suite = loader.discover(str(TESTS), top_level_dir=str(TESTS))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    if result.skipped:
        print(f"\n飛ばしたテスト {len(result.skipped)} 件（確かめていない）:")
        for test, reason in result.skipped:
            print(f"  {test.id()}: {reason}")
    print(f"\n{'速いテストだけ' if quick else '全部のテスト'}: {result.testsRun} 件、失敗 {len(result.failures)}、エラー {len(result.errors)}、飛ばした {len(result.skipped)}")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
