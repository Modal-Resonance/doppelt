from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def invoke_subprocess(args: list[str], timeout: float = 30) -> tuple[int, str, str]:
    """Run the installed `doppelt` console-script entry point as a real subprocess.

    Resolves the binary next to the current interpreter rather than relying on PATH, so it works
    regardless of how pytest itself was invoked.
    """
    binary = Path(sys.executable).parent / "doppelt"
    result = subprocess.run(
        [str(binary), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return result.returncode, result.stdout, result.stderr
