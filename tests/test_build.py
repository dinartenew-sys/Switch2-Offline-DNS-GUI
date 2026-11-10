"""Offline tests for the build stamp that build_exe.bat bundles into the exe.
Nothing here runs the build itself.

Run from the app folder:  python -m unittest discover -s tests
"""
import sys
import tempfile
import unittest
from pathlib import Path

APP_FOLDER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_FOLDER))

from switch2_build import BUILD_ID_FILE, build_id  # noqa: E402


class BuildIdTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.stamp = Path(folder.name) / "build_id.txt"

    def test_no_stamp_means_running_from_source(self):
        self.assertEqual(build_id(self.stamp), "dev")

    def test_stamp_is_reported_without_its_line_ending(self):
        self.stamp.write_text("3178db8 (2026-11-10)\n", encoding="utf-8")
        self.assertEqual(build_id(self.stamp), "3178db8 (2026-11-10)")

    def test_empty_stamp_means_running_from_source(self):
        self.stamp.write_text("", encoding="utf-8")
        self.assertEqual(build_id(self.stamp), "dev")

    def test_build_script_bundles_the_stamp_next_to_the_app_modules(self):
        # ";." puts the file at the root of the bundle, which is where the
        # frozen switch2_build module's __file__ points.
        script = (APP_FOLDER / "build_exe.bat").read_text(encoding="utf-8")
        self.assertIn(f'--add-data "%~dp0build\\{BUILD_ID_FILE.name};."', script)


if __name__ == "__main__":
    unittest.main()
