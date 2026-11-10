"""Which build of the app this is: the commit and date build_exe.bat stamps into the exe."""

from pathlib import Path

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
