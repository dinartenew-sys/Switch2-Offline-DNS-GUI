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


class BuildScriptTests(unittest.TestCase):
    """build_exe.bat must bundle every file the app needs and test the exe it built."""

    def setUp(self):
        self.script = (APP_FOLDER / "build_exe.bat").read_text(encoding="utf-8")

    def test_every_required_file_and_the_manifest_are_bundled(self):
        from switch2_resources import MANIFEST_NAME, REQUIRED_FILES

        for name in REQUIRED_FILES:
            with self.subTest(name=name):
                self.assertIn(f'--add-data "%~dp0{name};."', self.script)
        self.assertIn(rf'--add-data "%~dp0build\{MANIFEST_NAME};."', self.script)
        self.assertIn(rf"python switch2_resources.py build\{MANIFEST_NAME}", self.script)

    def test_the_built_exe_is_smoke_tested(self):
        self.assertIn(r'--smoke-test "%~dp0build\smoke.json"', self.script)
        self.assertIn(r"python tools\check_smoke.py build\smoke.json", self.script)


    def test_the_optional_folder_build_keeps_the_same_gates(self):
        self.assertIn('if /i "%~1"=="onedir"', self.script)
        self.assertIn(r'set "EXE=dist\%NAME%\%NAME%.exe"', self.script)
        self.assertIn("--%MODE% --windowed", self.script)
        self.assertIn('start "" /wait "%EXE%" --smoke-test', self.script)
        # The lock check and the gates run before PyInstaller in both modes.
        self.assertLess(self.script.index('>>"%EXE%"'), self.script.index("python -m unittest"))


    def test_openssl_and_the_unused_compressors_stay_out_of_the_exe(self):
        for module in ("_ssl", "ssl", "_hashlib", "_bz2", "bz2", "_lzma", "lzma", "_zstd", "compression.zstd"):
            self.assertIn(f"--exclude-module {module}", self.script)

    def test_the_exe_is_named_after_the_app_version(self):
        from switch2_build import APP_VERSION, EXE_NAME

        self.assertEqual(EXE_NAME, f"Switch2_Offline_Toolkit_v{APP_VERSION}")
        self.assertIn("from switch2_build import EXE_NAME", self.script)
        self.assertIn(r'set "EXE=dist\%NAME%.exe"', self.script)
        self.assertIn("--name %NAME% ^", self.script)


class SmokeResultTests(unittest.TestCase):
    def check(self, result):
        sys.path.insert(0, str(APP_FOLDER / "tools"))
        import check_smoke

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name, "smoke.json")
        if result is not None:
            path.write_text(__import__("json").dumps(result), encoding="utf-8")
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            return check_smoke.main(path)

    def test_a_good_packaged_result_passes(self):
        self.assertEqual(self.check({"frozen": True, "resources": "ok", "tk": "ok", "build": "abc (2026-11-11)"}), 0)

    def test_missing_result_source_run_or_bad_files_fail(self):
        good = {"frozen": True, "resources": "ok", "tk": "ok", "build": "abc (2026-11-11)"}
        for result in (None, {**good, "frozen": False}, {**good, "resources": ["switch2_lan.ps1 is missing."]},
                       {**good, "build": "dev"}, {**good, "tk": "no display"}):
            with self.subTest(result=result):
                self.assertEqual(self.check(result), 1)


if __name__ == "__main__":
    unittest.main()
