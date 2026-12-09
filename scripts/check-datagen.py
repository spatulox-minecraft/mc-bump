#!/usr/bin/env python3
"""Regenerate the mod's committed datagen output and fail if it changed.

Usable locally, from the mod repository:

    python3 /path/to/mc-bump/scripts/check-datagen.py

Exit codes:

    0  the committed output matches what the datagen produces
    1  it does not: files added, removed or modified (listed at the end)
    2  the datagen task itself failed, or the config is wrong: nothing compared

Environment variables:

    MOD_ROOT  the mod repository  (walked up from the cwd)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import config as config_module  # noqa: E402
from lib import datagen  # noqa: E402
from lib.common import Failure  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--root", help="mod repository (default: walk up from the cwd)")
    parser.add_argument(
        "--restore",
        action="store_true",
        help="put the output back as committed afterwards (the auto-update needs "
        "it: it commits with `git add -u`)",
    )
    args = parser.parse_args()

    project = config_module.load(Path(args.root) if args.root else None)
    return datagen.check(
        project.root,
        task=config_module.datagen_task(project),
        output=project.raw["tests"]["datagen"]["output"],
        restore=args.restore,
    )


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Failure as error:
        print(f"\n=== FAILED: {error} ===", file=sys.stderr)
        sys.exit(datagen.TASK_FAILED)
    except KeyboardInterrupt:
        sys.exit(130)
