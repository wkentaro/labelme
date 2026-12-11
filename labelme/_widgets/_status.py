from __future__ import annotations

from PySide6 import QtGui
from PySide6 import QtWidgets


def _format_position(*, x: int, y: int, rgb: tuple[int, int, int] | None) -> str:
    coords = f"x {x:>4}   y {y:>4}"
    if rgb is None:
        return coords
    r, g, b = rgb
    return f"{coords}   RGB {r:>3}, {g:>3}, {b:>3}"


class StatusStats(QtWidgets.QLabel):
    def __init__(self) -> None:
        super().__init__("")

        font = QtGui.QFont()
        font.setFamily("monospace")
        font.setStyleHint(QtGui.QFont.StyleHint.Monospace)
        self.setFont(font)
        # Reserved for 4-digit coordinates and RGB readout, so the text keeps its place.
        self.setMinimumWidth(
            self.fontMetrics().horizontalAdvance(
                _format_position(x=9999, y=9999, rgb=(255, 255, 255))
            )
        )

    def set_position(
        self, *, x: float, y: float, rgb: tuple[int, int, int] | None = None
    ) -> None:
        self.setText(_format_position(x=round(x), y=round(y), rgb=rgb))
