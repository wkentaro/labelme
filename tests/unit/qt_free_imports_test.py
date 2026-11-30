from __future__ import annotations

import subprocess
import sys

import pytest


@pytest.mark.parametrize(
    "module",
    [
        "labelme._core._shape",
        "labelme._core._automation",
        "labelme._core._label_file",
        "labelme._core._label_path",
        "labelme._core._label_flags",
        "labelme._core._save_request",
        "labelme._core._image_codec",
        "labelme._core._shape_color",
        "labelme._core._yaml",
    ],
)
def test_module_imports_without_qt(*, module: str) -> None:
    # A fresh interpreter: this process has usually imported PySide6 already.
    code = f"import sys, {module}; sys.exit('PySide6' in sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], check=False)
    assert result.returncode == 0
