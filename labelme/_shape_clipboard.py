from __future__ import annotations

from collections.abc import Collection
from collections.abc import Iterable

from PySide6 import QtCore

from ._core import _shape
from ._core._shape import Shape
from ._core._shape import ShapeId


class ShapeClipboard(QtCore.QObject):
    _buffer: tuple[tuple[Shape, bool], ...]

    availability_changed = QtCore.Signal(bool)

    def __init__(self, *, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._buffer = ()

    @property
    def has_shapes(self) -> bool:
        return bool(self._buffer)

    def store(self, *, shapes: Iterable[Shape], hidden: Collection[ShapeId]) -> None:
        snapshot = tuple((shape, shape.id in hidden) for shape in shapes)
        had_content = bool(self._buffer)
        self._buffer = snapshot
        if had_content != bool(snapshot):
            self.availability_changed.emit(bool(snapshot))

    def paste(self) -> list[tuple[Shape, bool]]:
        return [
            (_shape.duplicate(shape=shape), is_hidden)
            for shape, is_hidden in self._buffer
        ]
