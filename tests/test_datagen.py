"""The datagen check: did regenerating change what the mod commits?

parse_status() and render() are pure. check() runs over a real temporary git
repository with a fake "datagen" (a shell command), because the point of the
module is what git reports — mocking git would test nothing.
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from lib import datagen
from lib.common import Failure
from lib.datagen import Drift, parse_status, render


class ParseStatusTest(unittest.TestCase):
    def test_each_kind_lands_in_its_category(self):
        drift = parse_status(
            "?? out/new.json\0 D out/stale.json\0 M out/changed.json\0A  out/staged.json\0"
        )
        self.assertEqual(drift.added, ("out/new.json", "out/staged.json"))
        self.assertEqual(drift.removed, ("out/stale.json",))
        self.assertEqual(drift.modified, ("out/changed.json",))

    def test_a_rename_is_a_removal_and_an_addition(self):
        drift = parse_status("R  out/b/x.json\0out/a/x.json\0")
        self.assertEqual(drift.added, ("out/b/x.json",))
        self.assertEqual(drift.removed, ("out/a/x.json",))

    def test_nothing_is_clean(self):
        self.assertTrue(parse_status("").clean)

    def test_a_name_with_spaces_is_kept_whole(self):
        self.assertEqual(parse_status("?? out/a b.json\0").added, ("out/a b.json",))


class RenderTest(unittest.TestCase):
    def test_clean_says_so(self):
        self.assertIn("up to date", render(Drift(), output="out", task="runDatagen", committed=3))

    def test_the_counts_and_the_instruction(self):
        text = render(Drift(added=("out/a",)), output="out", task="runDatagen", committed=3)
        self.assertIn("1 added, 0 removed, 0 modified", text)
        self.assertIn("  out/a", text)
        self.assertTrue(text.endswith("not what the datagen would produce."))

    def test_a_long_list_is_capped(self):
        added = tuple(f"out/{i:03}" for i in range(60))
        text = render(Drift(added=added), output="out", task="t", committed=0)
        self.assertIn("  out/049", text)
        self.assertNotIn("  out/050", text)
        self.assertIn("and 10 more", text)

    def test_everything_gone_points_at_a_move_not_a_content_change(self):
        """The namespace change that started this: 250 removed, 260 added."""
        drift = Drift(added=("out/b/1", "out/b/2"), removed=("out/a/1",))
        self.assertIn("moved as a whole", render(drift, output="out", task="t", committed=1))
        self.assertNotIn("moved as a whole", render(drift, output="out", task="t", committed=5))


class CheckTest(unittest.TestCase):
    """Over a real repository: what `git status` says is the whole point."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "test")
        (self.root / ".gitignore").write_text("out/.cache/\n", encoding="utf-8")
        (self.root / "out").mkdir()
        (self.root / "out/kept.json").write_text("{}\n", encoding="utf-8")
        (self.root / "out/stale.json").write_text("{}\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "init")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.root, check=True, capture_output=True, text=True
        ).stdout

    def check(self, script: str, restore: bool = False) -> tuple[int, str]:
        said: list[str] = []
        code = datagen.check(
            self.root,
            task="runDatagen",
            output="out",
            restore=restore,
            command=["sh", "-c", script],
            log=said.append,
        )
        return code, "\n".join(said)

    def test_regenerating_the_same_files_passes(self):
        code, said = self.check("printf '{}\\n' > out/kept.json")
        self.assertEqual(code, datagen.UP_TO_DATE)
        self.assertIn("up to date", said)

    def test_a_new_file_is_caught(self):
        """The forgotten runDatagen: git diff alone would have passed this."""
        code, said = self.check("echo '{}' > out/new.json")
        self.assertEqual(code, datagen.DRIFT)
        self.assertIn("1 added", said)
        self.assertIn("out/new.json", said)

    def test_a_file_the_datagen_no_longer_writes_is_caught(self):
        code, said = self.check("rm out/stale.json")
        self.assertEqual(code, datagen.DRIFT)
        self.assertIn("1 removed", said)

    def test_a_changed_file_is_caught(self):
        code, said = self.check("echo changed > out/kept.json")
        self.assertEqual(code, datagen.DRIFT)
        self.assertIn("1 modified", said)

    def test_the_datagen_cache_is_ignored(self):
        code, _ = self.check("mkdir -p out/.cache && echo x > out/.cache/hash")
        self.assertEqual(code, datagen.UP_TO_DATE)

    def test_changes_outside_the_output_are_not_its_business(self):
        """The auto-update has gradle.properties modified when this runs."""
        code, _ = self.check("echo x > elsewhere.txt")
        self.assertEqual(code, datagen.UP_TO_DATE)

    def test_a_failing_task_is_not_reported_as_drift(self):
        code, said = self.check("echo x > out/new.json; exit 3")
        self.assertEqual(code, datagen.TASK_FAILED)
        self.assertIn("itself failed", said)

    def test_restore_leaves_the_output_as_committed(self):
        code, _ = self.check(
            "rm out/stale.json; echo changed > out/kept.json; mkdir -p out/sub; echo x > out/sub/new.json",
            restore=True,
        )
        self.assertEqual(code, datagen.DRIFT)
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all"), "")

    def test_an_output_outside_the_mod_is_refused(self):
        for output in ("../elsewhere", "/etc", ""):
            with self.subTest(output=output), self.assertRaises(Failure):
                datagen.check(self.root, task="t", output=output, command=["true"])


if __name__ == "__main__":
    unittest.main()
