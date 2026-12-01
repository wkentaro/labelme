from __future__ import annotations

from collections.abc import Iterable

from PySide6 import QtCore

from ._core._shape import Shape


class ShapeClipboard(QtCore.QObject):
    _buffer: tuple[Shape, ...]

    availability_changed = QtCore.Signal(bool)

    def __init__(self, *, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._buffer = ()

    def store(self, *, shapes: Iterable[Shape]) -> None:
        snapshot = tuple(shape.copy() for shape in shapes)
        had_content = bool(self._buffer)
        self._buffer = snapshot
        if had_content != bool(snapshot):
            self.availability_changed.emit(bool(snapshot))

    def paste(self) -> list[Shape]:
        return [shape.duplicate() for shape in self._buffer]
