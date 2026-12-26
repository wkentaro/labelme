from __future__ import annotations

from pathlib import Path
from typing import Final

from .._core import _yaml

DEFAULT_CONFIG: Final[dict] = _yaml.safe_load(
    stream=(Path(__file__).resolve().parent / "default_config.yaml").read_text(
        encoding="utf-8"
    )
)
