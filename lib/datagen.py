"""Regenerate the data a mod commits, and say whether it still matches.

A mod that commits its `runDatagen` output ships those files, and nothing ever
regenerates them: the jar is built from what is in git. Two failures follow, and
both build, boot and pass every other test:

- the datagen was not run after a change (a potion added, its recipes missing);
- the datagen changed under the mod (a loader API update moving every file to
  another namespace), unnoticed until the next manual run commits the damage.

So: run the task, then ask git what moved under the output directory.

`git status --porcelain --untracked-files=all`, not `git diff --exit-code`: a
file the datagen creates is untracked, and `git diff` never sees it — which is
precisely the "forgot to run it" case. `status` sees additions, deletions (the
datagen removes stale files) and modifications, and honours .gitignore, so the
datagen's own `.cache/` bookkeeping stays out of it.

Split like server_test.py: parse_status() and render() are pure and unit
tested; check() is the process handling around them.
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Sequence

from .common import Failure

#: Paths listed per category: 250 moved recipes must not bury the summary.
PATHS_PER_CATEGORY = 50

UP_TO_DATE = 0
DRIFT = 1
TASK_FAILED = 2


@dataclass(frozen=True)
class Drift:
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    modified: tuple[str, ...] = ()

    @property
    def clean(self) -> bool:
        return not (self.added or self.removed or self.modified)


def parse_status(raw: str) -> Drift:
    """`git status --porcelain=v1 -z` output, sorted into what moved.

    -z rather than lines: no quoting of unusual file names, and a rename carries
    its source as a separate field instead of an ` -> ` inside the line.
    """
    added: list[str] = []
    removed: list[str] = []
    modified: list[str] = []

    fields = raw.split("\0")
    index = 0
    while index < len(fields):
        entry = fields[index]
        index += 1
        if len(entry) < 4:
            continue  # the empty field after the final NUL
        code, path = entry[:2], entry[3:]
        if "R" in code or "C" in code:
            source = fields[index] if index < len(fields) else ""
            index += 1
            if "R" in code and source:
                removed.append(source)
            added.append(path)
        elif code == "??" or "A" in code:
            added.append(path)
        elif "D" in code:
            removed.append(path)
        else:
            modified.append(path)

    return Drift(tuple(sorted(added)), tuple(sorted(removed)), tuple(sorted(modified)))


def render(drift: Drift, *, output: str, task: str, committed: int) -> str:
    """What the reader of a failure needs, written to land in the log's tail.

    `committed` is how many files the output held in git before the run: when
    every one of them went away, the output moved as a whole, and saying so
    saves reading 250 identical lines to work it out.
    """
    if drift.clean:
        return f"==> {output} is up to date with ./gradlew {task}"

    lines = [
        f"==> ./gradlew {task} changes {output}: "
        f"{len(drift.added)} added, {len(drift.removed)} removed, "
        f"{len(drift.modified)} modified"
    ]
    for label, paths in (
        ("added", drift.added),
        ("removed", drift.removed),
        ("modified", drift.modified),
    ):
        if not paths:
            continue
        lines.append(f"{label}:")
        lines.extend(f"  {path}" for path in paths[:PATHS_PER_CATEGORY])
        if len(paths) > PATHS_PER_CATEGORY:
            lines.append(f"  … and {len(paths) - PATHS_PER_CATEGORY} more")

    if committed and len(drift.removed) == committed:
        lines.append(
            "Every committed file is gone: the output moved as a whole. A namespace "
            "or mod id the datagen now writes under is the usual cause, not a "
            "content change. Check it before committing the regenerated files."
        )
    lines.append(
        f"Run ./gradlew {task}, review, and commit {output} — the jar ships what "
        f"is committed, not what the datagen would produce."
    )
    return "\n".join(lines)


def _relative_output(output: str) -> str:
    path = PurePosixPath(output)
    if not output or path.is_absolute() or ".." in path.parts:
        raise Failure(
            f"tests.datagen.output: '{output}' must be a relative path inside the mod"
        )
    return str(path)


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise Failure(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def check(
    root: Path,
    *,
    task: str,
    output: str,
    restore: bool = False,
    command: Sequence[str] | None = None,
    log=print,
) -> int:
    """Run the datagen, compare, optionally put the output back. Returns an exit code.

    `restore` is for the auto-update, which commits with `git add -u`: without
    it, the files the datagen deleted would ride along in the update commit.

    `command` replaces `./gradlew <task>`, for the tests.
    """
    output = _relative_output(output)
    committed = len([line for line in _git(root, "ls-files", "--", output).splitlines() if line])

    argv = list(command) if command else ["./gradlew", task, "--stacktrace", "--console=plain"]
    log(f"==> Regenerating: {' '.join(argv)}")
    # The task writes straight to our stdout: flush first, or this line lands
    # after the whole build in the CI log.
    sys.stdout.flush()
    try:
        try:
            ran = subprocess.run(argv, cwd=root, check=False)
        except OSError as error:
            log(f"==> The datagen task could not start: {error}")
            return TASK_FAILED
        if ran.returncode != 0:
            log(
                f"==> ./gradlew {task} itself failed (exit {ran.returncode}): "
                f"nothing to compare. See the build output above."
            )
            return TASK_FAILED

        drift = parse_status(
            _git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", output)
        )
        log(render(drift, output=output, task=task, committed=committed))
        return UP_TO_DATE if drift.clean else DRIFT
    finally:
        if restore:
            # Raising here is wanted: an output left half regenerated is what
            # the auto-update would then commit.
            if committed:
                _git(root, "checkout", "--", output)
            _git(root, "clean", "-fdq", "--", output)
