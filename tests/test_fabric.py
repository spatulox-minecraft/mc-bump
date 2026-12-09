"""Fabric specifics that decide whether the loader accepts the mod at all."""

from __future__ import annotations

import unittest

from lib.common import Failure
from lib.loaders.fabric import FabricLoader, normalize_minecraft_version
from tests.helpers import COMPILE_FAILURE_LOG, LOOM_FAILURE_LOG


class NormalizeTest(unittest.TestCase):
    """Fabric Loader compares its own rewrite of the id, not the id itself."""

    def test_releases_are_left_alone(self):
        self.assertEqual(normalize_minecraft_version("26.2"), "26.2")
        self.assertEqual(normalize_minecraft_version("1.21.11"), "1.21.11")

    def test_date_based_ids(self):
        self.assertEqual(normalize_minecraft_version("26.2-snapshot-3"), "26.2-alpha.3")
        self.assertEqual(normalize_minecraft_version("26.2-pre-2"), "26.2-pre.2")
        self.assertEqual(normalize_minecraft_version("26.2-rc-1"), "26.2-rc.1")
        self.assertEqual(normalize_minecraft_version("26.2.1-rc-1"), "26.2.1-rc.1")

    def test_legacy_ids(self):
        self.assertEqual(normalize_minecraft_version("1.21.11-pre1"), "1.21.11-beta.1")
        self.assertEqual(normalize_minecraft_version("1.21.11-rc2"), "1.21.11-rc.2")

    def test_a_weekly_snapshot_is_refused_rather_than_guessed(self):
        with self.assertRaises(Failure) as caught:
            normalize_minecraft_version("25w45a")
        self.assertIn("25w45a", str(caught.exception))


class RenderRangeTest(unittest.TestCase):
    def test_a_pinned_candidate_uses_the_normalized_form(self):
        """"=26.2-rc-1" is refused by the loader on the 26.2-rc-1 server."""
        self.assertEqual(FabricLoader().render_range("26.2-rc-1", "26.2-rc-1"), "=26.2-rc.1")

    def test_releases_render_as_before(self):
        loader = FabricLoader()
        self.assertEqual(loader.render_range("26.2", "26.2"), "=26.2")
        self.assertEqual(loader.render_range("26.1", "26.1.2"), ">=26.1 <=26.1.2")


class BuildtoolFailureTest(unittest.TestCase):
    """Only a build that failed inside fabric-loom earns the build plugin rung."""

    def setUp(self):
        self.loader = FabricLoader()

    def test_loom_throwing_on_26_4_is_recognised(self):
        self.assertEqual(
            self.loader.buildtool_failure(LOOM_FAILURE_LOG),
            'java.lang.NumberFormatException: For input string: "3-mojang"',
        )

    def test_a_compile_error_is_the_mod_s(self):
        self.assertIsNone(self.loader.buildtool_failure(COMPILE_FAILURE_LOG))

    def test_a_broken_build_script_is_not_loom_s(self):
        """Loom frames below do not matter: the root was thrown by the script."""
        log = (
            "* Exception is:\n"
            "org.gradle.api.ProjectConfigurationException: A problem occurred\n"
            "\tat net.fabricmc.loom.LoomGradlePlugin.apply(LoomGradlePlugin.java:1)\n"
            "Caused by: groovy.lang.MissingPropertyException: No such property: foo\n"
            "\tat build_8x2.run(/mod/build.gradle:12)\n"
            "\tat net.fabricmc.loom.Foo.bar(Foo.java:1)\n"
        )
        self.assertIsNone(self.loader.buildtool_failure(log))

    def test_an_unpublished_dependency_is_not_loom_s(self):
        log = (
            "* Exception is:\n"
            "Caused by: org.gradle.internal.resolve.ModuleVersionNotFoundException: "
            "Could not find net.fabricmc.fabric-api:fabric-api:0.999.0+26.4.\n"
            "\tat org.gradle.internal.resolve.result.DefaultBuildableModuleComponentMetaDataResolveResult.notFound(X.java:1)\n"
        )
        self.assertIsNone(self.loader.buildtool_failure(log))

    def test_an_empty_log_says_nothing(self):
        self.assertIsNone(self.loader.buildtool_failure(""))


if __name__ == "__main__":
    unittest.main()
