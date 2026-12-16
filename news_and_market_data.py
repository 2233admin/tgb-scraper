"""Source checkout entry. Installed packages use the caller's workspace instead."""

from pathlib import Path
from nmd_runtime.cli import main as _main
from nmd_runtime import pipeline_cli


from operator_setup import configure


def main(argv=None):
    return _main(argv, workspace=Path(__file__).resolve().parent, configure=configure, pipeline_cli=pipeline_cli)


if __name__ == "__main__":
    raise SystemExit(main())
