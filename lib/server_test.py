"""Boot a headless dedicated server with the mod, and check it actually worked.

Split in two on purpose:

    check_log()     pure, takes the log as a string — every assertion the mod
                    cares about, unit tested without booting anything
    run()           the process handling around it

"The server started" proves nothing about the mod: an empty registry and a
callback that never ran both produce a perfectly healthy server. The
tests.server.expect / expect-count lists are what turn "it booted" into "it
worked". tests.server.report is the odd one out: it asserts nothing, it copies
lines the mod wants a human to read into the pull request (extract_report()).
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .common import Failure
from .config import Project
from .gradle import read_property
from .patterns import Matcher, compile_pattern, strip_comments
from .versions import same_minecraft_version

BOOT_DONE = re.compile(r"Done \([0-9.]+s\)")
BOOTED_VERSION = re.compile(r"Starting minecraft server version (.+)$", re.MULTILINE)

# "[14:56:35] [Server thread/INFO] (my-mod) " on Fabric, "[14:56:35] [Server
# thread/INFO]: " in vanilla's own format. Noise once the line is in a pull
# request, where it would push the message itself off the screen.
LOG_PREFIX = re.compile(r"^\[[0-9:.]+\] \[[^\]]*\]:? (?:\([^)]*\) )?")

#: Seconds to wait, once "Done" is in the log, for the lines tests.server.expect
#: and expect-count look for. A mod logging from its server-started callback
#: writes them just AFTER "Done": reading the log the moment "Done" appears
#: raced them, and a fast boot (1.2s on a CI runner) failed a healthy mod.
EXPECT_GRACE = 30

#: Lines kept per report pattern: a pattern that matches every line of the log
#: must not turn the pull request into a copy of it.
REPORT_LINES_PER_PATTERN = 50

# flat world + watchdog disabled: fast startup, no false positive on a slow CI
# runner. The world name is wiped before each run.
SERVER_PROPERTIES = """\
online-mode=false
level-type=minecraft\\:flat
level-name={level_name}
max-tick-time=-1
view-distance=4
simulation-distance=4
sync-chunk-writes=false
spawn-protection=0
"""


@dataclass(frozen=True)
class ServerTest:
    project: Project
    log: Path
    expected_minecraft: str | None = None
    gradle_args: tuple[str, ...] = ()
    run_dir: str = "run"
    level_name: str = "ci-smoke-test"
    boot_timeout: int | None = None
    stop_timeout: int | None = None

    @property
    def server(self) -> dict:
        return self.project.raw["tests"]["server"]

    def resolved_boot_timeout(self) -> int:
        return self.boot_timeout or self.server["boot-timeout"]

    def resolved_stop_timeout(self) -> int:
        return self.stop_timeout or self.server["stop-timeout"]

    @property
    def report_path(self) -> Path:
        """server-test-26.4.log -> server-test-26.4.report.txt, next to the log."""
        return self.project.root / self.log.with_suffix(".report.txt")


# --------------------------------------------------------------------------
# The assertions — pure, and where the value of this file is
# --------------------------------------------------------------------------
def count_in_source(
    root: Path, source: str, matcher: Matcher, comment_style: str = "c"
) -> int:
    """Lines of `source` matching `matcher`, comments excluded.

    Counting from the source rather than storing a constant is what makes the
    expectation follow the code: adding a potion updates it on its own.

    Comments are stripped first, because a pattern spelled out in a docstring is
    a mention rather than a registration. mc-bump's own fixture hit this: naming
    the pattern in a Javadoc made the expected count read one too high.
    """
    path = root / source
    if not path.is_file():
        raise Failure(f"count-source '{source}' does not exist")
    text = path.read_text(encoding="utf-8", errors="replace")
    return matcher.count_lines(strip_comments(text, comment_style))


def check_log(test: ServerTest, log_text: str, log=print) -> None:
    """Everything the log must and must not say. Raises Failure on the first miss.

    `log` is injectable so the tests can stay silent: these assertions are the
    part worth unit testing, and they should not print a hundred lines doing it.
    """
    project = test.project
    loader = project.loader
    server = test.server

    # -- was the mod actually loaded?
    # The loader's own inventory line, not any mention of the id: a mod id appears
    # in classpath dumps and gradle warnings, so a bare search passes on a mod the
    # loader rejected.
    if not re.search(loader.mod_loaded_pattern(project.mod_id), log_text, re.MULTILINE):
        raise Failure(
            f"{project.mod_id} does not appear in the loader's list of loaded mods"
        )

    # -- did the version we asked for actually boot?
    # Without this guard a stale build cache, a concurrent edit of the file or an
    # ignored -Pminecraft_version would turn the test green on the wrong version.
    expected = test.expected_minecraft or read_property(
        project.paths.gradle_properties.read_text(encoding="utf-8"), "minecraft_version"
    )
    booted_match = BOOTED_VERSION.search(log_text)
    if not booted_match:
        raise Failure("cannot read the booted version from the log")
    booted = booted_match.group(1).strip()
    if not same_minecraft_version(booted, expected):
        raise Failure(
            f"the server booted Minecraft {booted} while {expected} was expected"
        )

    # -- fatal signatures
    # Targeted: Minecraft logs plenty of harmless WARNs. The loader's own
    # signatures are regexes it owns; tests.server.fatal-extra are globs the mod
    # writes, hence the two compilations.
    fatal = [
        compile_pattern(None, pattern, where="loader.fatal_patterns")
        for pattern in loader.fatal_patterns()
    ] + [
        compile_pattern(pattern, None, where=f"tests.server.fatal-extra[{index}]")
        for index, pattern in enumerate(server["fatal-extra"])
    ]
    hits = [
        line
        for line in log_text.splitlines()
        if any(matcher._match(line) for matcher in fatal)
    ]
    if hits:
        detail = "\n".join(f"  {line}" for line in hits[:10])
        raise Failure(f"fatal error detected in the log:\n{detail}")

    # -- did the mod do its job?
    for index, rule in enumerate(server["expect"]):
        matcher = compile_pattern(
            rule.get("pattern"), rule.get("regex"), where=f"tests.server.expect[{index}]"
        )
        if not matcher.search(log_text):
            message = rule["message"] or "expected pattern not found"
            raise Failure(f"{message}: '{matcher}' never appeared in the log")
        log(f"==> Found: '{matcher}'")

    for index, rule in enumerate(server["expect-count"]):
        where = f"tests.server.expect-count[{index}]"
        message = rule["message"] or "count check"

        in_log = compile_pattern(
            rule.get("pattern"), rule.get("regex"), where=where, need_capture=True
        )
        in_source = compile_pattern(
            rule.get("count-pattern"), rule.get("count-regex"), where=where
        )

        expected_count = count_in_source(
            project.root,
            rule["count-source"],
            in_source,
            rule.get("comment-style") or "c",
        )
        if expected_count == 0:
            raise Failure(
                f"{message}: '{in_source}' never appears in {rule['count-source']} "
                f"outside its comments, so there is nothing to expect. Either the "
                f"feature was removed, or the source was rewritten and mc-bump.yml "
                f"no longer knows how to count it."
            )

        found = in_log.search(log_text)
        if not found:
            raise Failure(f"{message}: the mod never reported '{in_log}'")

        actual = in_log.captured(found)
        log(f"==> Counted: {actual} (expected: {expected_count}) for '{in_log}'")
        if actual != str(expected_count):
            raise Failure(f"{message}: {actual} instead of {expected_count}")


def expectations_met(test: ServerTest, log_text: str) -> bool:
    """Is every line tests.server.expect and expect-count look for in the log yet?

    Presence only: whether the counts are right is check_log()'s business, once
    there is something to compare.
    """
    server = test.server
    for index, rule in enumerate(server["expect"]):
        matcher = compile_pattern(
            rule.get("pattern"), rule.get("regex"), where=f"tests.server.expect[{index}]"
        )
        if not matcher.search(log_text):
            return False
    for index, rule in enumerate(server["expect-count"]):
        matcher = compile_pattern(
            rule.get("pattern"),
            rule.get("regex"),
            where=f"tests.server.expect-count[{index}]",
            need_capture=True,
        )
        if not matcher.search(log_text):
            return False
    return True


def wait_for_expectations(
    test: ServerTest,
    read,
    alive,
    *,
    grace: float = EXPECT_GRACE,
    clock=time.monotonic,
    sleep=time.sleep,
    log=print,
):
    """The log, once it holds what the mod is expected to say, or once waiting is pointless.

    Stops early when the server died (nothing more is coming) and after `grace`
    seconds at most: check_log() then reports what is missing, as before. A mod
    whose lines were all logged before "Done" does not wait at all.
    """
    deadline = clock() + grace
    log_text = read()
    waited = False
    while not expectations_met(test, log_text) and alive() and clock() < deadline:
        if not waited:
            log(f"==> Waiting up to {grace:g}s for the lines the mod logs after startup...")
            waited = True
        sleep(0.5)
        log_text = read()
    return log_text


def extract_report(test: ServerTest, log_text: str) -> list[str]:
    """The log lines tests.server.report asks for, prefix stripped, never a Failure.

    Grouped by pattern, in the order the config lists them, each group in log
    order. A pattern that matches nothing says so: "0 missing potions" and "the
    mod never said anything" must not look the same in a pull request.
    """
    lines: list[str] = []
    seen: set[str] = set()
    log_lines = log_text.splitlines()
    for index, rule in enumerate(test.server["report"]):
        matcher = compile_pattern(
            rule.get("pattern"), rule.get("regex"), where=f"tests.server.report[{index}]"
        )
        found = [line for line in log_lines if matcher._match(line)]
        if not found:
            lines.append(f"(not reported: {matcher})")
            continue
        for line in found[:REPORT_LINES_PER_PATTERN]:
            message = LOG_PREFIX.sub("", line).rstrip()
            if message not in seen:
                seen.add(message)
                lines.append(message)
        if len(found) > REPORT_LINES_PER_PATTERN:
            lines.append(
                f"(… {len(found) - REPORT_LINES_PER_PATTERN} more lines matching {matcher})"
            )
    return lines


def write_report(test: ServerTest) -> None:
    """Write extract_report() next to the log. Nothing at all when nothing is asked.

    Called whatever the outcome: a server that failed its expectations may still
    have printed what the reader needs, and a report that disappears exactly when
    something went wrong is the one nobody trusts.
    """
    if not test.server["report"]:
        return
    log_path = test.project.root / test.log
    log_text = (
        log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    )
    try:
        lines = extract_report(test, log_text)
    except Failure as error:
        # In a `finally`: raising here would replace the test's own verdict with
        # a config typo. Said in the report instead, where it will be read.
        lines = [f"(report error: {error})"]
    test.report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------
# The process handling
# --------------------------------------------------------------------------
def prepare_run_dir(test: ServerTest) -> Path:
    run_dir = test.project.root / test.run_dir
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "eula.txt").write_text("eula=true\n", encoding="utf-8")

    # The world is wiped rather than reused: a save written by a newer Minecraft
    # refuses to load on an older one, which would break the version matrix the
    # moment it tests an older version after a newer one.
    world = run_dir / test.level_name
    if world.is_dir():
        import shutil

        shutil.rmtree(world)

    (run_dir / "server.properties").write_text(
        SERVER_PROPERTIES.format(level_name=test.level_name), encoding="utf-8"
    )
    return run_dir


def _process_tree(pid: int) -> list[int]:
    """`pid` and every descendant, parents first, read BEFORE anything is signalled.

    Gradle forks its build JVM through setsid(), so the server ends up in a
    session and a process group of its own — neither of which leads back to us.
    The only link left is the parent chain, and killing the launcher erases that
    too by orphaning its children. Hence a snapshot up front.
    """
    try:
        listing = subprocess.run(
            ["ps", "-eo", "pid=,ppid="],
            capture_output=True,
            text=True,
            timeout=15,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return [pid]  # no ps: the direct child is still worth killing

    children: dict[int, list[int]] = {}
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) != 2:
            continue
        try:
            child, parent = int(fields[0]), int(fields[1])
        except ValueError:
            continue
        children.setdefault(parent, []).append(child)

    tree: list[int] = []
    queue = [pid]
    while queue:
        current = queue.pop(0)
        if current in tree:  # ps is a snapshot of a moving target, not a proof
            continue
        tree.append(current)
        queue.extend(children.get(current, ()))
    return tree


def _living(pids: list[int]) -> list[int]:
    alive = []
    for pid in pids:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            continue
        except PermissionError:
            pass  # it exists, we simply do not own it
        alive.append(pid)
    return alive


def _signal(pids: list[int], sig: int) -> None:
    for pid in pids:
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass


def _wait_for_exit(pids: list[int], timeout: int) -> list[int]:
    """The survivors after `timeout` seconds, empty when they all went away."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pids = _living(pids)
        if not pids:
            return []
        time.sleep(0.2)
    return _living(pids)


def _terminate(process: subprocess.Popen) -> None:
    """Kill the launcher AND everything it started, then wait until they are gone.

    Signalling our own process group was not enough: gradle detaches its build
    JVM (see _process_tree), so the Minecraft server survived every kill and kept
    writing to run/. The next boot in the same workspace then wiped the world
    while a dying server was still saving into it, and booted on the debris:

        Unable to read or access the world gen settings file!
        Failed to load datapacks, can't proceed with server load
        java.lang.IllegalStateException: Overworld settings missing

    Waiting for every pid to disappear is therefore half the fix, not politeness:
    the caller wipes the world directory next, and a shutdown still in flight
    would write into it afterwards.
    """
    if process.poll() is not None:
        return
    tree = _process_tree(process.pid)

    _signal(tree, signal.SIGTERM)
    try:
        process.wait(timeout=15)  # reap our own child, so it stops looking alive
    except subprocess.TimeoutExpired:
        pass

    stubborn = _wait_for_exit(tree, 15)
    if not stubborn:
        return

    _signal(stubborn, signal.SIGKILL)
    if process.poll() is None:
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass
    remaining = _wait_for_exit(stubborn, 15)
    if remaining:
        # Not a Failure: the test's own verdict matters more than the cleanup.
        # But it must be said, because the next boot is the one that will suffer.
        print(
            f"==> Warning: {len(remaining)} process(es) survived SIGKILL "
            f"({', '.join(str(pid) for pid in remaining)}); "
            f"the next run may find a world they are still writing to"
        )


def run(test: ServerTest) -> None:
    """Boot, assert, stop. Raises Failure with the log tail on any problem."""
    project = test.project
    log_path = project.root / test.log
    prepare_run_dir(test)
    log_path.unlink(missing_ok=True)
    # A report from the previous run would be read as this one's.
    test.report_path.unlink(missing_ok=True)

    command = [
        "./gradlew",
        project.loader.server_task(),
        *test.gradle_args,
        "--no-daemon",
        "--console=plain",
        "--stacktrace",
    ]
    boot_timeout = test.resolved_boot_timeout()
    print(f"==> Starting the server (timeout {boot_timeout}s): {' '.join(command)}")

    def fail(reason: str) -> Failure:
        tail = ""
        if log_path.is_file():
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            tail = "\n".join(lines[-200:])
        return Failure(f"{reason}\n--- last 200 lines of {test.log} ---\n{tail}")

    # A pipe rather than the shell's named FIFO: stdin is simply held open by the
    # parent, so there is nothing to create, nothing to clean up, and none of the
    # "opening a FIFO write-only blocks until a reader shows up" dance.
    # start_new_session so the whole tree can be signalled at once.
    with open(log_path, "wb") as log_file:
        process = subprocess.Popen(
            command,
            cwd=project.root,
            stdin=subprocess.PIPE,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

        try:
            started = False
            deadline = time.monotonic() + boot_timeout
            while time.monotonic() < deadline:
                if log_path.is_file() and BOOT_DONE.search(
                    log_path.read_text(encoding="utf-8", errors="replace")
                ):
                    started = True
                    break
                if process.poll() is not None:
                    break  # died before printing "Done"
                time.sleep(2)

            if not started:
                if process.poll() is None:
                    raise fail(f'the server did not reach "Done" within {boot_timeout}s')
                raise fail("the server stopped before it finished starting")

            print("==> Server started.")
            try:
                log_text = wait_for_expectations(
                    test,
                    read=lambda: log_path.read_text(encoding="utf-8", errors="replace"),
                    alive=lambda: process.poll() is None,
                )
                check_log(test, log_text)
            except Failure as error:
                raise fail(str(error)) from None

            # -- clean shutdown
            print("==> Sending the stop command...")
            try:
                process.stdin.write(b"stop\n")
                process.stdin.flush()
            except (BrokenPipeError, OSError):
                pass

            try:
                process.wait(timeout=test.resolved_stop_timeout())
                print("==> Server stopped cleanly.")
            except subprocess.TimeoutExpired:
                # The build tool does not always forward stdin to the server. The
                # server started without crashing, which is the point of this
                # test: kill it and move on.
                print(
                    f'==> The server did not answer "stop" within '
                    f"{test.resolved_stop_timeout()}s, forcing shutdown."
                )
        finally:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
            _terminate(process)
            # After the server is gone: lines logged on shutdown are in the file.
            write_report(test)

    print(f"\n=== OK: the server started with {project.mod_id} and no fatal error ===")
    done = BOOT_DONE.search(log_path.read_text(encoding="utf-8", errors="replace"))
    if done:
        print(done.group(0))
