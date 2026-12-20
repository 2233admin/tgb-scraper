"""One-command product verification for cn-corpus-kit.

Runs the full test suite with an isolated temp dir (never pollutes the
repo), checks the generated source catalog is in sync, and prints a
quality report. Exit code is nonzero if anything fails.

End-to-end coverage (list -> parse -> parquet -> prepare on captured
fixtures) lives in the test suite itself, e.g. test_news_body.py and
test_prepare_pipeline.py; this script orchestrates and reports.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent


def run(cmd, cwd=ROOT):
    print(f"$ {' '.join(str(c) for c in cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    print(proc.stdout, end="")
    if proc.stderr.strip():
        print(proc.stderr, end="")
    return proc


def main() -> int:
    print(f"python {sys.version.split()[0]}  root {ROOT}")
    scratch = Path(tempfile.mkdtemp(prefix="tgb-product-check-"))
    print(f"basetemp {scratch}  (nothing is written into the repo)")

    before = run(["git", "status", "--porcelain=v1", "--untracked-files=no"])
    if before.returncode != 0:
        print("PRODUCT CHECK FAILED: cannot read pre-run tree state")
        return 1

    pytest = run([sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider",
                  "-q", "--basetemp", str(scratch), str(ROOT)])
    if pytest.returncode != 0:
        print("PRODUCT CHECK FAILED: test suite is red")
        return 1

    gen = run([sys.executable, "-B", "newsroom/gen_sources.py", "--check"])
    if gen.returncode != 0:
        print("PRODUCT CHECK FAILED: sources catalog out of sync (run gen_sources.py)")
        return 1

    after = run(["git", "status", "--porcelain=v1", "--untracked-files=no"])
    if after.returncode != 0 or after.stdout != before.stdout:
        print("PRODUCT CHECK FAILED: the run dirtied tracked files")
        return 1

    print("PRODUCT CHECK OK: suite green, catalog in sync, tree unchanged")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
