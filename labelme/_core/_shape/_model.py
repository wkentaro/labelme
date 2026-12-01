from __future__ import annotations

import dataclasses
import itertools
import typing
from typing import Any
from typing import Final
from typing import Literal
from typing import NewType
from typing import TypeAlias

import numpy as np
import numpy.typing as npt
from loguru import logger

ShapeType: TypeAlias = Literal[
    "polygon",
    "rectangle",
    "oriented_rectangle",
    "point",
    "line",
    "circle",
    "linestrip",
    "points",
    "mask",
]

# Shape types whose points form an open-or-closed polyline that a user can
# extend or shrink one vertex at a time.
POLYLINE_SHAPE_TYPES: Final[tuple[ShapeType, ...]] = ("polygon", "linestrip")

# Point counts each shape type's finished geometry is defined by. A shape
# still being drawn holds fewer points than these until it is finalized.
CIRCLE_POINT_COUNT: Final = 2
LINE_POINT_COUNT: Final = 2
RECTANGLE_POINT_COUNT: Final = 2
ORIENTED_RECTANGLE_POINT_COUNT: Final = 4
MIN_LINESTRIP_POINT_COUNT: Final = 2
MIN_POLYGON_POINT_COUNT: Final = 3

_RECTANGLE_CORNER_SOURCES: Final = np.array([(0, 0), (1, 0), (1, 1), (0, 1)])
_RECTANGLE_SAVED_CORNERS_FIRST: Final = np.array([0, 2, 1, 3], dtype=np.intp)

ShapeId = NewType("ShapeId", int)

_SHAPE_IDS: Final = itertools.count()


def _new_shape_id() -> ShapeId:
    return ShapeId(next(_SHAPE_IDS))


def _read_only[T: np.generic](*, array: npt.NDArray[T]) -> npt.NDArray[T]:
    if array.flags["W"]:
        if array.base is not None:
            array = array.copy()
        array.setflags(write=False)
    return array


@dataclasses.dataclass(frozen=True, eq=False)
class Shape:
    label: str | None = None
    group_id: int | None = None
    shape_type: ShapeType = "polygon"
    flags: dict[str, bool] | None = None
    description: str | None = None
    mask: npt.NDArray[np.bool_] | None = None
    points: npt.NDArray[np.float64] = dataclasses.field(
        default_factory=lambda: np.empty((0, 2), dtype=np.float64)
    )
    other_data: dict[str, Any] = dataclasses.field(default_factory=dict)
    locked: bool = False
    id: ShapeId = dataclasses.field(default_factory=_new_shape_id)

    def __post_init__(self) -> None:
        if self.shape_type not in typing.get_args(ShapeType):
            raise ValueError(f"Unexpected shape_type: {self.shape_type}")
        points = np.asarray(self.points, dtype=np.float64).reshape(-1, 2)
        object.__setattr__(self, "points", _read_only(array=points))
        if self.mask is not None:
            object.__setattr__(self, "mask", _read_only(array=self.mask))

    def can_add_point(self) -> bool:
        return self.shape_type in POLYLINE_SHAPE_TYPES

    def can_remove_point(self) -> bool:
        if not self.can_add_point():
            return False
        floor = {
            "polygon": MIN_POLYGON_POINT_COUNT,
            "linestrip": MIN_LINESTRIP_POINT_COUNT,
        }[self.shape_type]
        return len(self.points) > floor

    def with_point_inserted(self, *, i: int, point: npt.ArrayLike) -> Shape:
        if not self.can_add_point():
            logger.warning(
                "Cannot add point to: shape_type={!r}, len(points)={:d}",
                self.shape_type,
                len(self.points),
            )
            return self
        return dataclasses.replace(
            self,
            points=np.insert(
                self.points, i, np.asarray(point, dtype=np.float64).reshape(2), axis=0
            ),
        )

    def with_point_removed(self, *, i: int) -> Shape:
        if not self.can_remove_point():
            logger.warning(
                "Cannot remove point from: shape_type={!r}, len(points)={:d}",
                self.shape_type,
                len(self.points),
            )
            return self
        return dataclasses.replace(self, points=np.delete(self.points, i, axis=0))

    def vertices(self) -> npt.NDArray[np.float64]:
        if not self.is_full_rectangle():
            return self.points
        x_sources, y_sources = _RECTANGLE_CORNER_SOURCES.T
        return np.column_stack([self.points[x_sources, 0], self.points[y_sources, 1]])

    def vertex_pick_order(self) -> npt.NDArray[np.intp]:
        if self.is_full_rectangle():
            return _RECTANGLE_SAVED_CORNERS_FIRST
        return np.arange(len(self.points))

    def is_full_rectangle(self) -> bool:
        return (
            self.shape_type == "rectangle" and len(self.points) == RECTANGLE_POINT_COUNT
        )

    def with_vertex_moved(self, *, i: int, pos: npt.ArrayLike) -> Shape:
        position = np.asarray(pos, dtype=np.float64).reshape(2)
        points = self.points.copy()
        if self.is_full_rectangle():
            x_source, y_source = _RECTANGLE_CORNER_SOURCES[i]
            points[x_source, 0], points[y_source, 1] = position
        else:
            points[i] = position
        return dataclasses.replace(self, points=points)

    def duplicate(self) -> Shape:
        return dataclasses.replace(self, id=_new_shape_id())


def shapes_equal(*, a: Shape, b: Shape) -> bool:
    if a is b:
        return True
    if (
        a.id,
        a.label,
        a.group_id,
        a.shape_type,
        a.flags or {},
        a.description or "",
        a.locked,
        a.other_data,
    ) != (
        b.id,
        b.label,
        b.group_id,
        b.shape_type,
        b.flags or {},
        b.description or "",
        b.locked,
        b.other_data,
    ):
        return False
    return geometries_equal(a=a, b=b)


def geometries_equal(*, a: Shape, b: Shape) -> bool:
    if a is b:
        return True
    if a.shape_type != b.shape_type or not np.array_equal(a.points, b.points):
        return False
    if a.mask is None or b.mask is None:
        return a.mask is b.mask
    return np.array_equal(a.mask, b.mask)
