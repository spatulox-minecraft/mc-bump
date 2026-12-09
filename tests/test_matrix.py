"""The escalation ladder, with the matrix itself stubbed out.

Building and booting Minecraft is the matrix's job and needs Gradle. What is
tested here is the decision on top of it: which rung runs, in what order, and
when the ladder stops.
"""

from __future__ import annotations

import unittest
from unittest import mock

from lib import matrix
from lib.matrix import (
    BUILD_FAILED,
    BUILDTOOL_FAILED,
    ESCALATION_FILE,
    OK,
    SERVER_FAILED,
    MatrixResult,
    VersionOutcome,
)

from .helpers import COMPILE_FAILURE_LOG, LOOM_FAILURE_LOG, ModRepoTestCase

LOOM_ERROR = 'java.lang.NumberFormatException: For input string: "3-mojang"'


def results(*outcomes: str) -> MatrixResult:
    """One matrix run over 26.1 and 26.1.1, with these outcomes."""
    return MatrixResult(
        [
            VersionOutcome(version, outcome, detail=LOOM_ERROR if outcome == BUILDTOOL_FAILED else "")
            for version, outcome in zip(("26.1", "26.1.1"), outcomes)
        ]
    )


GREEN = results(OK, OK)
LOOM_RED = results(OK, BUILDTOOL_FAILED)
MOD_RED = results(OK, BUILD_FAILED)


class LadderTestCase(ModRepoTestCase):
    def setUp(self):
        super().setUp()
        self.calls: list[str] = []
        self.buildtool_status = "bumped-buildtool"
        self.wrapper_moves = True

    def ladder(self, *matrix_runs: MatrixResult):
        runs = iter(matrix_runs)

        def run_matrix(project, versions=None, *, status_file=matrix.STATUS_FILE):
            self.calls.append("matrix")
            return next(runs)

        def bump_buildtool(project, dry_run, log):
            self.calls.append("loom")
            if self.buildtool_status == "already-latest":
                return {
                    "status": "already-latest", "previous_loom_version": "1.18.2",
                    "loom_version": "1.18.2", "previous_gradle_version": "9.7.1",
                    "gradle_version": "9.7.1",
                }
            return {
                "status": "bumped-buildtool", "previous_loom_version": "1.18.2",
                "loom_version": "1.19.7", "previous_gradle_version": "9.7.1",
                "gradle_version": "9.8.0" if self.wrapper_moves else "9.7.1",
            }

        def bump_dependency(project, role, dry_run, log):
            self.calls.append(role)
            key = project.loader.gradle_keys[role]
            self.set_prop(key, self.prop(key) + ".next")
            return {"status": f"bumped-{role}"}

        with mock.patch.object(matrix, "run_matrix", run_matrix), \
                mock.patch.object(matrix, "bump_buildtool", bump_buildtool), \
                mock.patch.object(matrix, "bump_dependency", bump_dependency), \
                mock.patch("builtins.print"):
            return matrix.run_with_escalation(self.project)

    def escalation_file(self) -> str:
        return (self.root / ESCALATION_FILE).read_text(encoding="utf-8")


class BuildPluginRungTest(LadderTestCase):
    def test_a_loom_error_moves_loom_first_and_only_loom(self):
        """ExtendedTimePotion#9: the API and the loader had nothing to do with it."""
        result, escalations = self.ladder(LOOM_RED, GREEN)
        self.assertTrue(result.ok)
        self.assertEqual(self.calls, ["matrix", "loom", "matrix"])
        self.assertEqual(
            self.escalation_file(),
            "loom_version 1.18.2 1.19.7\ngradle-wrapper 9.7.1 9.8.0\n",
        )

    def test_a_wrapper_left_alone_is_not_reported(self):
        self.wrapper_moves = False
        self.ladder(LOOM_RED, GREEN)
        self.assertEqual(self.escalation_file(), "loom_version 1.18.2 1.19.7\n")

    def test_loom_still_failing_stops_the_ladder(self):
        result, _ = self.ladder(LOOM_RED, LOOM_RED)
        self.assertFalse(result.ok)
        self.assertEqual(self.calls, ["matrix", "loom", "matrix"])

    def test_nothing_newer_stops_the_ladder_without_running_it_again(self):
        self.buildtool_status = "already-latest"
        result, escalations = self.ladder(LOOM_RED)
        self.assertFalse(result.ok)
        self.assertEqual(self.calls, ["matrix", "loom"])
        self.assertEqual(escalations, [])
        self.assertEqual(self.escalation_file(), "")

    def test_past_loom_the_normal_ladder_takes_over(self):
        result, _ = self.ladder(LOOM_RED, MOD_RED, MOD_RED, GREEN)
        self.assertTrue(result.ok)
        self.assertEqual(self.calls, ["matrix", "loom", "matrix", "api", "matrix", "loader", "matrix"])
        self.assertEqual(
            [line.split()[0] for line in self.escalation_file().splitlines()],
            ["loom_version", "gradle-wrapper", "fabric_api_version", "loader_version"],
        )

    def test_one_loom_error_among_several_versions_is_enough(self):
        self.ladder(results(BUILDTOOL_FAILED, SERVER_FAILED), GREEN)
        self.assertEqual(self.calls, ["matrix", "loom", "matrix"])


class OtherFailuresTest(LadderTestCase):
    def test_a_mod_failure_never_touches_loom(self):
        self.ladder(MOD_RED, MOD_RED, MOD_RED)
        self.assertEqual(self.calls, ["matrix", "api", "matrix", "loader", "matrix"])

    def test_a_server_failure_never_touches_loom(self):
        self.ladder(results(OK, SERVER_FAILED), GREEN)
        self.assertEqual(self.calls, ["matrix", "api", "matrix"])

    def test_a_green_matrix_escalates_nothing(self):
        self.ladder(GREEN)
        self.assertEqual(self.calls, ["matrix"])


class BuildFailureTest(ModRepoTestCase):
    """How a failed build is classified, from its log."""

    def outcome(self, log_text: str | None) -> VersionOutcome:
        log = self.root / "build-26.1.1.log"
        if log_text is not None:
            log.write_text(log_text, encoding="utf-8")
        with mock.patch("builtins.print"):
            return matrix._build_failure(self.project, "26.1.1", log)

    def test_a_loom_failure(self):
        outcome = self.outcome(LOOM_FAILURE_LOG)
        self.assertEqual((outcome.outcome, outcome.detail), (BUILDTOOL_FAILED, LOOM_ERROR))

    def test_a_compile_failure(self):
        self.assertEqual(self.outcome(COMPILE_FAILURE_LOG).outcome, BUILD_FAILED)

    def test_no_log(self):
        self.assertEqual(self.outcome(None).outcome, BUILD_FAILED)

    def test_the_status_file_names_it(self):
        result = MatrixResult([VersionOutcome("26.1.1", BUILDTOOL_FAILED, detail=LOOM_ERROR)])
        self.assertEqual(result.as_status_file(), "26.1.1 buildtool\n")


if __name__ == "__main__":
    unittest.main()
