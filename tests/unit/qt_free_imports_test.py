from __future__ import annotations

import pkgutil
import subprocess
import sys
from typing import Final

import pytest

import labelme._core

_CORE_MODULES: Final = sorted(
    module.name
    for module in pkgutil.walk_packages(
        labelme._core.__path__, prefix=f"{labelme._core.__name__}."
    )
)


def test_core_modules_are_discovered() -> None:
    assert "labelme._core._shape._model" in _CORE_MODULES


@pytest.mark.parametrize("module", _CORE_MODULES)
def test_module_imports_without_qt(*, module: str) -> None:
    # A fresh interpreter: this process has usually imported PySide6 already.
    code = f"import sys, {module}; sys.exit('PySide6' in sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], check=False)
    assert result.returncode == 0
