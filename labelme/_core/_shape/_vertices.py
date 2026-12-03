from __future__ import annotations

import dataclasses
from typing import Final

import numpy as np
import numpy.typing as npt
from loguru import logger

from ._model import MIN_LINESTRIP_POINT_COUNT
from ._model import MIN_POLYGON_POINT_COUNT
from ._model import POLYLINE_SHAPE_TYPES
from ._model import RECTANGLE_POINT_COUNT
from ._model import Shape

_RECTANGLE_CORNER_SOURCES: Final = np.array([(0, 0), (1, 0), (1, 1), (0, 1)])
_RECTANGLE_SAVED_CORNERS_FIRST: Final = np.array([0, 2, 1, 3], dtype=np.intp)


def can_add_point(*, shape: Shape) -> bool:
    return shape.shape_type in POLYLINE_SHAPE_TYPES


def can_remove_point(*, shape: Shape) -> bool:
    if not can_add_point(shape=shape):
        return False
    floor = {
        "polygon": MIN_POLYGON_POINT_COUNT,
        "linestrip": MIN_LINESTRIP_POINT_COUNT,
    }[shape.shape_type]
    return len(shape.points) > floor


def with_point_inserted(*, shape: Shape, i: int, point: npt.ArrayLike) -> Shape:
    if not can_add_point(shape=shape):
        logger.warning(
            "Cannot add point to: shape_type={!r}, len(points)={:d}",
            shape.shape_type,
            len(shape.points),
        )
        return shape
    inserted = np.asarray(point, dtype=np.float64).reshape(2)
    return dataclasses.replace(
        shape, points=np.insert(shape.points, i, inserted, axis=0)
    )


def with_point_removed(*, shape: Shape, i: int) -> Shape:
    if not can_remove_point(shape=shape):
        logger.warning(
            "Cannot remove point from: shape_type={!r}, len(points)={:d}",
            shape.shape_type,
            len(shape.points),
        )
        return shape
    return dataclasses.replace(shape, points=np.delete(shape.points, i, axis=0))


def is_full_rectangle(*, shape: Shape) -> bool:
    return (
        shape.shape_type == "rectangle" and len(shape.points) == RECTANGLE_POINT_COUNT
    )


def vertices(*, shape: Shape) -> npt.NDArray[np.float64]:
    if not is_full_rectangle(shape=shape):
        return shape.points
    x_sources, y_sources = _RECTANGLE_CORNER_SOURCES.T
    return np.column_stack([shape.points[x_sources, 0], shape.points[y_sources, 1]])


def vertex_pick_order(*, shape: Shape) -> npt.NDArray[np.intp]:
    if is_full_rectangle(shape=shape):
        return _RECTANGLE_SAVED_CORNERS_FIRST
    return np.arange(len(shape.points))


def with_vertex_moved(*, shape: Shape, i: int, pos: npt.ArrayLike) -> Shape:
    position = np.asarray(pos, dtype=np.float64).reshape(2)
    points = shape.points.copy()
    if is_full_rectangle(shape=shape):
        x_source, y_source = _RECTANGLE_CORNER_SOURCES[i]
        points[x_source, 0], points[y_source, 1] = position
    else:
        points[i] = position
    return dataclasses.replace(shape, points=points)
