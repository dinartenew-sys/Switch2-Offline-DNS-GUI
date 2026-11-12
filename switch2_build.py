"""Which build of the app this is: its version, and the commit and date build_exe.bat
stamps into the exe."""

from pathlib import Path

# The one place the version is set: the window title and the exe's file name
# (Switch2_Offline_Toolkit_v<APP_VERSION>.exe, from build_exe.bat) both read it.
APP_VERSION = "5.1"
EXE_NAME = f"Switch2_Offline_Toolkit_v{APP_VERSION}"

# build_exe.bat bundles the stamp next to the app's modules; a copy run from source has none.
BUILD_ID_FILE = Path(__file__).with_name("build_id.txt")


def build_id(stamp: Path = BUILD_ID_FILE) -> str:
    """The short commit and build date, e.g. "3178db8 (2026-11-10)", or "dev" when running from source.

    A + after the commit ("3178db8+") means uncommitted changes went into the build.
    """
    try:
        return stamp.read_text(encoding="utf-8").strip() or "dev"
    except OSError:
        return "dev"
