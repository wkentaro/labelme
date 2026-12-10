from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("module", "args"),
    [
        ("tools.benchmark_undo", ["--shapes", "1", "--vertices", "4"]),
        (
            "tools.benchmark_mask_paint",
            ["--masks", "1", "--size", "4", "--image", "32"],
        ),
    ],
)
def test_benchmark_leaves_no_temporary_settings(
    *, module: str, args: list[str], tmp_path: Path
) -> None:
    # Qt can flush pending settings at interpreter shutdown, after main returns.
    subprocess.run(
        [sys.executable, "-m", module, *args, "--samples", "1"],
        env={
            **os.environ,
            "QT_QPA_PLATFORM": "offscreen",
            "TMPDIR": str(tmp_path),
            "TEMP": str(tmp_path),
            "TMP": str(tmp_path),
        },
        check=True,
        timeout=60,
    )
    assert not list(tmp_path.glob("*/settings.ini"))
