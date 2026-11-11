"""Check the result the built exe wrote with --smoke-test (used by build_exe.bat)."""

import json
import sys
from pathlib import Path


def main(path):
    try:
        result = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"Smoke test: no readable result ({exc}). The exe may not have started.")
        return 1
    problems = []
    if not result.get("frozen"):
        problems.append("the result did not come from the packaged exe")
    if result.get("resources") != "ok":
        problems.append(f"bundled files: {result.get('resources')}")
    if result.get("tk") != "ok":
        problems.append(f"Tk: {result.get('tk')}")
    if result.get("build") in (None, "", "dev"):
        problems.append("the build stamp is missing")
    if problems:
        print("Smoke test failed: " + "; ".join(problems) + ".")
        return 1
    print(f"Smoke test passed: build {result['build']} started, found its bundled files and closed cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
