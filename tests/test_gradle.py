"""The Gradle wrapper, as far as choosing a build plugin is concerned."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from lib.common import Failure
from lib.gradle import (
    ModPaths,
    gradle_version_key,
    RootCause,
    read_wrapper_gradle_version,
    root_cause,
    with_wrapper_gradle_version,
    wrapper_for,
)
from tests.helpers import COMPILE_FAILURE_LOG, LOOM_FAILURE_LOG

WRAPPER = """\
distributionBase=GRADLE_USER_HOME
distributionPath=wrapper/dists
distributionUrl=https\\://services.gradle.org/distributions/gradle-{version}-{kind}.zip
networkTimeout=10000
"""


class WrapperVersionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = ModPaths.under(Path(tmp.name), metadata="fabric.mod.json")

    def write(self, text: str) -> None:
        self.paths.gradle_wrapper.parent.mkdir(parents=True, exist_ok=True)
        self.paths.gradle_wrapper.write_text(text, encoding="utf-8")

    def test_bin_and_all_distributions(self):
        for kind in ("bin", "all"):
            with self.subTest(kind=kind):
                self.write(WRAPPER.format(version="9.5.1", kind=kind))
                self.assertEqual(read_wrapper_gradle_version(self.paths), "9.5.1")

    def test_a_release_candidate_keeps_its_suffix(self):
        self.write(WRAPPER.format(version="9.7.0-rc-1", kind="bin"))
        self.assertEqual(read_wrapper_gradle_version(self.paths), "9.7.0-rc-1")

    def test_no_wrapper_means_no_constraint(self):
        self.assertIsNone(read_wrapper_gradle_version(self.paths))

    def test_an_unreadable_url_means_no_constraint(self):
        self.write("distributionUrl=https\\://example.invalid/custom.zip\n")
        self.assertIsNone(read_wrapper_gradle_version(self.paths))


class WrapperRewriteTest(WrapperVersionTest):
    def test_only_the_version_moves(self):
        text = WRAPPER.format(version="9.3.0", kind="all")
        rewritten = with_wrapper_gradle_version(text, "9.5.1")
        self.assertIn("gradle-9.5.1-all.zip", rewritten)
        self.assertEqual(rewritten.replace("9.5.1", "9.3.0"), text)

    def test_a_pinned_checksum_is_replaced_by_the_published_one(self):
        text = WRAPPER.format(version="9.3.0", kind="bin") + "distributionSha256Sum=" + "a" * 64 + "\n"
        asked = []
        rewritten = with_wrapper_gradle_version(
            text, "9.5.1", lambda name: asked.append(name) or "b" * 64
        )
        self.assertEqual(asked, ["gradle-9.5.1-bin.zip"])
        self.assertIn("distributionSha256Sum=" + "b" * 64, rewritten)

    def test_no_checksum_means_no_lookup(self):
        with_wrapper_gradle_version(
            WRAPPER.format(version="9.3.0", kind="bin"), "9.5.1", lambda _n: self.fail("looked up")
        )

    def test_an_unreadable_url_is_refused(self):
        with self.assertRaises(Failure):
            with_wrapper_gradle_version("distributionUrl=https\\://example.invalid/x.zip\n", "9.5.1")

    def test_the_version_already_there_is_no_change(self):
        self.write(WRAPPER.format(version="9.5.1", kind="bin"))
        self.assertIsNone(wrapper_for(self.paths, "9.5.1", lambda _n: self.fail("looked up")))

    def test_the_new_wrapper_is_returned_not_written(self):
        text = WRAPPER.format(version="9.3.0", kind="bin")
        self.write(text)
        self.assertIn("gradle-9.5.1-bin.zip", wrapper_for(self.paths, "9.5.1"))
        self.assertEqual(self.paths.gradle_wrapper.read_text(encoding="utf-8"), text)

    def test_an_unreachable_checksum_writes_nothing(self):
        """Read before the update's first write: a failure leaves the mod as it was."""
        text = WRAPPER.format(version="9.3.0", kind="bin") + "distributionSha256Sum=" + "a" * 64 + "\n"
        self.write(text)

        def unreachable(_name):
            raise Failure("cannot reach services.gradle.org")

        with self.assertRaises(Failure):
            wrapper_for(self.paths, "9.5.1", unreachable)
        self.assertEqual(self.paths.gradle_wrapper.read_text(encoding="utf-8"), text)


class GradleVersionKeyTest(unittest.TestCase):
    def test_missing_components_are_zeros(self):
        self.assertEqual(gradle_version_key("9.7"), gradle_version_key("9.7.0"))

    def test_numeric_not_lexical(self):
        self.assertGreater(gradle_version_key("9.10.0"), gradle_version_key("9.9.0"))

    def test_a_release_candidate_sorts_just_below_its_release(self):
        self.assertLess(gradle_version_key("9.7.0-rc-1"), gradle_version_key("9.7.0"))
        self.assertGreater(gradle_version_key("9.7.0-rc-1"), gradle_version_key("9.6.9"))


class RootCauseTest(unittest.TestCase):
    """Which exception a failed build is really about, and whose code threw it."""

    def test_the_innermost_cause_and_its_first_frame_outside_the_jdk(self):
        cause = root_cause(LOOM_FAILURE_LOG)
        self.assertEqual(
            cause.exception, 'java.lang.NumberFormatException: For input string: "3-mojang"'
        )
        self.assertTrue(
            cause.frame.startswith(
                "net.fabricmc.loom.configuration.providers.minecraft.library.LibraryContext."
            ),
            cause.frame,
        )

    def test_a_trace_without_jdk_frames_reads_the_same(self):
        """The trace as it reached the pull request of ExtendedTimePotion#9."""
        log = "\n".join(
            line for line in LOOM_FAILURE_LOG.splitlines() if "java.base/" not in line
        )
        self.assertTrue(root_cause(log).frame.startswith("net.fabricmc.loom."))

    def test_a_compile_error_ends_in_gradle(self):
        cause = root_cause(COMPILE_FAILURE_LOG)
        self.assertIn("CompilationFailedException", cause.exception)
        self.assertTrue(cause.frame.startswith("org.gradle."))

    def test_without_a_caused_by_the_exception_itself_is_the_root(self):
        log = (
            "* Exception is:\n"
            "java.lang.IllegalStateException: boom\n"
            "\tat net.fabricmc.loom.Foo.bar(Foo.java:1)\n"
        )
        self.assertEqual(
            root_cause(log),
            RootCause("java.lang.IllegalStateException: boom", "net.fabricmc.loom.Foo.bar(Foo.java:1)"),
        )

    def test_only_the_last_failure_section_counts(self):
        """A stack trace logged earlier, by a plugin warning say, is not the failure."""
        earlier = (
            "* Exception is:\n"
            "Caused by: java.lang.RuntimeException: logged and recovered\n"
            "\tat net.fabricmc.loom.Foo.bar(Foo.java:1)\n\n"
        )
        self.assertTrue(root_cause(earlier + COMPILE_FAILURE_LOG).frame.startswith("org.gradle."))

    def test_without_the_failure_section_the_last_caused_by_is_used(self):
        """No --stacktrace, or a log cut short: the best available answer."""
        log = LOOM_FAILURE_LOG.replace("* Exception is:", "")
        self.assertTrue(root_cause(log).frame.startswith("net.fabricmc.loom."))

    def test_a_cause_with_only_shared_frames_has_no_frame(self):
        log = "* Exception is:\nCaused by: java.io.IOException: gone\n\t... 12 more\n"
        self.assertEqual(root_cause(log), RootCause("java.io.IOException: gone", None))

    def test_a_suppressed_cause_is_not_the_root(self):
        log = (
            "* Exception is:\n"
            "Caused by: java.lang.IllegalStateException: real\n"
            "\tat org.gradle.Foo.bar(Foo.java:1)\n"
            "\tSuppressed: java.lang.RuntimeException: side\n"
            "\t\tCaused by: java.lang.Error: nested\n"
            "\t\t\tat net.fabricmc.loom.Foo.bar(Foo.java:1)\n"
        )
        self.assertEqual(root_cause(log).exception, "java.lang.IllegalStateException: real")

    def test_no_trace_at_all(self):
        self.assertIsNone(root_cause("BUILD FAILED in 1s\n"))
        self.assertIsNone(root_cause(""))



if __name__ == "__main__":
    unittest.main()
