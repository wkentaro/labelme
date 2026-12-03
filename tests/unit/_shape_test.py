from __future__ import annotations

import dataclasses
import math
from typing import Any

import numpy as np
import pytest
from loguru import logger

from labelme._core import _shape
from labelme._core._shape import Shape
from labelme._core._shape import ShapeType
from labelme._core._shape import can_add_point
from labelme._core._shape import can_remove_point
from labelme._core._shape import duplicate_shape
from labelme._core._shape import shape_vertices
from labelme._core._shape import with_point_inserted
from labelme._core._shape import with_point_removed
from labelme._core._shape import with_vertex_moved


def _make_oriented_rectangle(*, points: list[tuple[float, float]]) -> Shape:
    return Shape(
        shape_type="oriented_rectangle",
        points=np.array(points, dtype=np.float64),
    )


def _make_rectangle(*, points: list[tuple[float, float]]) -> Shape:
    return Shape(shape_type="rectangle", points=np.array(points, dtype=np.float64))


def _make_axis_aligned_oriented_rectangle() -> Shape:
    return _make_oriented_rectangle(
        points=[(0.0, 0.0), (10.0, 0.0), (10.0, 4.0), (0.0, 4.0)]
    )


def test_rotate_oriented_rectangle_around_origin() -> None:
    shape = _make_axis_aligned_oriented_rectangle()

    rotated = _shape.rotate(
        shape=shape,
        center=np.array([0.0, 0.0]),
        angle=math.pi / 2,
    )

    expected = [(0.0, 0.0), (0.0, 10.0), (-4.0, 10.0), (-4.0, 0.0)]
    for i, (x, y) in enumerate(expected):
        assert (rotated.points[i][0], rotated.points[i][1]) == pytest.approx((x, y))
    assert rotated.id == shape.id
    np.testing.assert_array_equal(
        shape.points, [(0.0, 0.0), (10.0, 0.0), (10.0, 4.0), (0.0, 4.0)]
    )


def test_oriented_rectangle_center_of_axis_aligned() -> None:
    shape = _make_axis_aligned_oriented_rectangle()

    center = _shape.oriented_rectangle_center(shape=shape)

    assert (center[0], center[1]) == pytest.approx((5.0, 2.0))


def test_oriented_rectangle_center_of_rotated_rectangle() -> None:
    # A non-axis-aligned (45 deg) rectangle, so the center is exercised on a
    # rotated shape rather than only the trivial axis-aligned case.
    shape = Shape(
        shape_type="oriented_rectangle",
        points=np.array(
            [(5.0, 0.0), (10.0, 5.0), (5.0, 10.0), (0.0, 5.0)], dtype=np.float64
        ),
    )

    center = _shape.oriented_rectangle_center(shape=shape)

    assert (center[0], center[1]) == pytest.approx((5.0, 5.0))


def test_oriented_rectangle_center_raises_for_wrong_shape_type() -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(0.0, 0.0), (10.0, 4.0)], dtype=np.float64),
    )

    with pytest.raises(ValueError, match="only defined for oriented rectangles"):
        _shape.oriented_rectangle_center(shape=shape)


def test_oriented_rectangle_center_raises_for_wrong_point_count() -> None:
    shape = Shape(
        shape_type="oriented_rectangle",
        points=np.array([(0.0, 0.0), (10.0, 0.0), (10.0, 4.0)], dtype=np.float64),
    )

    with pytest.raises(ValueError, match="requires 4 points"):
        _shape.oriented_rectangle_center(shape=shape)


def test_rotate_non_oriented_rectangle_raises() -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(0.0, 0.0), (10.0, 5.0)], dtype=np.float64),
    )

    with pytest.raises(ValueError):
        _shape.rotate(
            shape=shape,
            center=np.array([0.0, 0.0]),
            angle=math.pi / 2,
        )


def test_rotate_uses_source_points_snapshot_not_current_points() -> None:
    # Given source_points, rotate() computes from it and ignores the shape's
    # current points. This single-call precedence is what lets an interactive
    # drag replay from a fixed snapshot; it is the only path production uses
    # (canvas.py always passes source_points).
    source_points = np.array(
        [(0.0, 0.0), (10.0, 0.0), (10.0, 4.0), (0.0, 4.0)], dtype=np.float64
    )
    shape = _make_oriented_rectangle(
        points=[(1.0, 1.0), (2.0, 2.0), (3.0, 3.0), (4.0, 4.0)]
    )

    rotated = _shape.rotate(
        shape=shape,
        center=np.array([0.0, 0.0]),
        angle=math.pi / 2,
        source_points=source_points,
    )

    expected = [(0.0, 0.0), (0.0, 10.0), (-4.0, 10.0), (-4.0, 0.0)]
    for i, (x, y) in enumerate(expected):
        assert (rotated.points[i][0], rotated.points[i][1]) == pytest.approx((x, y))


def test_rotate_reports_source_points_length_in_error() -> None:
    shape = _make_axis_aligned_oriented_rectangle()
    source_points = np.array([(0.0, 0.0), (10.0, 0.0), (10.0, 4.0)], dtype=np.float64)

    with pytest.raises(ValueError, match=r"len\(source_points\)=3"):
        _shape.rotate(
            shape=shape,
            center=np.array([0.0, 0.0]),
            angle=math.pi / 2,
            source_points=source_points,
        )


def test_nearest_vertex_index_returns_none_for_mask() -> None:
    # Mask bbox is anchored to the bitmap; exposing draggable vertices would
    # desync the rectangle from the mask.
    shape = Shape(
        shape_type="mask",
        mask=np.ones((4, 4), dtype=bool),
        points=np.array([(0.0, 0.0), (3.0, 3.0)], dtype=np.float64),
    )

    for corner in shape.points:
        assert (
            _shape.nearest_vertex_index(shape=shape, point=corner, image_epsilon=10.0)
            is None
        )


def test_nearest_vertex_index_returns_none_for_point() -> None:
    # A point shape's single point is the shape itself, not a draggable vertex;
    # it is selected and moved as a whole, so it exposes no vertex to hit.
    shape = Shape(
        shape_type="point",
        points=np.array([(5.0, 5.0)], dtype=np.float64),
    )

    assert (
        _shape.nearest_vertex_index(
            shape=shape, point=shape.points[0], image_epsilon=10.0
        )
        is None
    )


def _make_square_polygon() -> Shape:
    return Shape(
        shape_type="polygon",
        points=np.array(
            [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)], dtype=np.float64
        ),
    )


def _make_open_linestrip() -> Shape:
    return Shape(
        shape_type="linestrip",
        points=np.array([(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)], dtype=np.float64),
    )


@pytest.mark.parametrize(
    # One row per ShapeType member; changing an existing type's membership in
    # POLYLINE_SHAPE_TYPES flips can_add_point and fails its row here.
    ("shape_type", "expected"),
    [
        ("polygon", True),
        ("linestrip", True),
        ("rectangle", False),
        ("oriented_rectangle", False),
        ("point", False),
        ("line", False),
        ("circle", False),
        ("points", False),
        ("mask", False),
    ],
)
def test_can_add_point(*, shape_type: ShapeType, expected: bool) -> None:
    assert can_add_point(shape=Shape(shape_type=shape_type)) is expected


def test_constructor_rejects_unknown_shape_type() -> None:
    with pytest.raises(ValueError, match="Unexpected shape_type: bogus"):
        Shape(shape_type="bogus")  # ty: ignore[invalid-argument-type]


def test_with_point_inserted_returns_new_value_with_same_id() -> None:
    shape = _make_square_polygon()

    inserted = with_point_inserted(shape=shape, i=1, point=(5.0, 0.0))

    assert inserted.id == shape.id
    np.testing.assert_array_equal(
        inserted.points,
        [(0.0, 0.0), (5.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)],
    )
    np.testing.assert_array_equal(
        shape.points, [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    )


def test_with_point_inserted_at_front_places_point_first() -> None:
    shape = _make_square_polygon()

    inserted = with_point_inserted(shape=shape, i=0, point=(1.0, 1.0))

    assert inserted.points[0] == pytest.approx((1.0, 1.0))
    assert len(inserted.points) == 5


def test_with_point_inserted_is_noop_for_non_polyline() -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(0.0, 0.0), (10.0, 10.0)], dtype=np.float64),
    )

    inserted = with_point_inserted(shape=shape, i=1, point=(5.0, 5.0))

    assert inserted is shape
    assert len(inserted.points) == 2


def test_with_point_inserted_noop_logs_shape_state() -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(0.0, 0.0), (10.0, 10.0)], dtype=np.float64),
    )
    messages: list[str] = []
    sink_id = logger.add(
        lambda m: messages.append(m.record["message"]), level="WARNING"
    )

    try:
        with_point_inserted(shape=shape, i=1, point=(5.0, 5.0))
    finally:
        logger.remove(sink_id)

    assert messages == ["Cannot add point to: shape_type='rectangle', len(points)=2"]


def test_can_remove_point_polygon_requires_more_than_three() -> None:
    shape = _make_square_polygon()
    assert can_remove_point(shape=shape) is True

    removed = with_point_removed(shape=shape, i=0)
    assert len(removed.points) == 3
    assert can_remove_point(shape=removed) is False


def test_can_remove_point_linestrip_requires_more_than_two() -> None:
    shape = Shape(
        shape_type="linestrip",
        points=np.array([(0.0, 0.0), (5.0, 0.0), (10.0, 0.0)], dtype=np.float64),
    )
    assert can_remove_point(shape=shape) is True

    removed = with_point_removed(shape=shape, i=1)
    assert len(removed.points) == 2
    assert can_remove_point(shape=removed) is False


def test_can_remove_point_false_for_non_polyline() -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(0.0, 0.0), (10.0, 10.0)], dtype=np.float64),
    )
    assert can_remove_point(shape=shape) is False


def test_with_point_removed_returns_new_value_with_same_id() -> None:
    shape = _make_square_polygon()

    removed = with_point_removed(shape=shape, i=2)

    assert removed.id == shape.id
    np.testing.assert_array_equal(
        removed.points, [(0.0, 0.0), (10.0, 0.0), (0.0, 10.0)]
    )
    np.testing.assert_array_equal(
        shape.points, [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    )


def test_with_point_removed_is_noop_at_polygon_minimum() -> None:
    shape = Shape(
        shape_type="polygon",
        points=np.array([(0.0, 0.0), (10.0, 0.0), (5.0, 10.0)], dtype=np.float64),
    )

    removed = with_point_removed(shape=shape, i=0)

    assert removed is shape
    assert len(removed.points) == 3


def test_with_point_removed_is_noop_for_non_polyline() -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(0.0, 0.0), (10.0, 10.0)], dtype=np.float64),
    )

    removed = with_point_removed(shape=shape, i=0)

    assert removed is shape
    assert len(removed.points) == 2


def test_with_point_removed_noop_logs_substituted_values() -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(0.0, 0.0), (10.0, 10.0)], dtype=np.float64),
    )
    messages: list[str] = []
    sink_id = logger.add(
        lambda m: messages.append(m.record["message"]), level="WARNING"
    )

    try:
        with_point_removed(shape=shape, i=0)
    finally:
        logger.remove(sink_id)

    assert messages == [
        "Cannot remove point from: shape_type='rectangle', len(points)=2"
    ]


def test_with_vertex_moved_replaces_only_target_point() -> None:
    shape = _make_square_polygon()

    moved = with_vertex_moved(shape=shape, i=1, pos=(3.5, -1.25))

    assert moved.id == shape.id
    assert len(moved.points) == 4
    assert moved.points[1] == pytest.approx((3.5, -1.25))
    assert moved.points[0] == pytest.approx((0.0, 0.0))
    assert moved.points[2] == pytest.approx((10.0, 10.0))
    assert moved.points[3] == pytest.approx((0.0, 10.0))
    assert shape.points[1] == pytest.approx((10.0, 0.0))


def test_with_vertex_moved_on_full_rectangle_moves_the_picked_corner() -> None:
    shape = _make_rectangle(points=[(10.0, 20.0), (50.0, 80.0)])

    moved = with_vertex_moved(shape=shape, i=1, pos=(60.0, 15.0))

    np.testing.assert_array_equal(moved.points, [(10.0, 15.0), (60.0, 80.0)])
    np.testing.assert_array_equal(shape.points, [(10.0, 20.0), (50.0, 80.0)])


def test_with_vertex_moved_does_not_mutate_the_array_given_to_the_constructor() -> None:
    points = np.array([(0.0, 0.0), (10.0, 0.0)], dtype=np.float64)
    shape = Shape(shape_type="line", points=points)

    with_vertex_moved(shape=shape, i=0, pos=(999.0, 999.0))

    assert points[0] == pytest.approx((0.0, 0.0))


def test_rectangle_vertices_are_its_four_corners_from_its_first_point() -> None:
    shape = _make_rectangle(points=[(10.0, 20.0), (50.0, 80.0)])

    np.testing.assert_array_equal(
        shape_vertices(shape=shape), [(10, 20), (50, 20), (50, 80), (10, 80)]
    )


def test_rectangle_draft_vertices_are_its_points() -> None:
    shape = _make_rectangle(points=[(10.0, 20.0)])

    np.testing.assert_array_equal(shape_vertices(shape=shape), [(10, 20)])


def test_constructor_copies_the_given_points() -> None:
    points = np.array([(0.0, 0.0), (10.0, 0.0)], dtype=np.float64)
    shape = Shape(shape_type="line", points=points)

    points[1] = (99.0, 99.0)

    assert shape.points[1] == pytest.approx((10.0, 0.0))


def test_points_are_read_only() -> None:
    shape = _make_square_polygon()

    with pytest.raises(ValueError, match="read-only"):
        shape.points[0] = (99.0, 99.0)

    assert shape.points[0] == pytest.approx((0.0, 0.0))


def test_mask_is_read_only() -> None:
    shape = Shape(
        shape_type="mask",
        mask=np.zeros((2, 2), dtype=bool),
        points=np.array([(0.0, 0.0), (1.0, 1.0)], dtype=np.float64),
    )

    with pytest.raises(ValueError, match="read-only"):
        shape.mask[0, 0] = True  # ty: ignore[invalid-assignment]

    assert shape.mask is not None
    assert not shape.mask.any()


def test_attributes_cannot_be_reassigned() -> None:
    shape = _make_square_polygon()

    with pytest.raises(dataclasses.FrozenInstanceError):
        shape.label = "cat"  # ty: ignore[invalid-assignment]

    assert shape.label is None


# Edge i is the segment from points[i-1] to points[i] (roll-by-1 convention),
# so for the square below edge 1 is the bottom and edge 0 is the left side.
@pytest.mark.parametrize(
    ("point", "expected_edge"),
    [
        ((5.0, 0.0), 1),
        ((0.0, 5.0), 0),
        ((10.0, 5.0), 2),
        ((5.0, 10.0), 3),
    ],
)
def test_nearest_edge_index_matches_edge_under_point(
    *, point: tuple[float, float], expected_edge: int
) -> None:
    shape = _make_square_polygon()

    index = _shape.nearest_edge_index(
        shape=shape, point=np.array(point), image_epsilon=1.0
    )

    assert index == expected_edge


def test_nearest_edge_index_handles_zero_length_segment() -> None:
    # Duplicate consecutive points make one edge zero-length; the divide-by-zero
    # guard must keep the projection finite so a real edge still wins.
    shape = Shape(
        shape_type="polygon",
        points=np.array(
            [(0.0, 0.0), (0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)],
            dtype=np.float64,
        ),
    )

    index = _shape.nearest_edge_index(
        shape=shape, point=np.array([5.0, 0.0]), image_epsilon=1.0
    )

    assert index == 2


def test_nearest_edge_index_returns_none_when_far() -> None:
    shape = _make_square_polygon()

    index = _shape.nearest_edge_index(
        shape=shape, point=np.array([5.0, 100.0]), image_epsilon=1.0
    )

    assert index is None


def test_nearest_edge_index_returns_none_for_empty_shape() -> None:
    shape = Shape(shape_type="polygon")

    index = _shape.nearest_edge_index(
        shape=shape, point=np.array([0.0, 0.0]), image_epsilon=10.0
    )

    assert index is None


def test_nearest_edge_index_ignores_phantom_closing_edge_for_linestrip() -> None:
    # A linestrip is open, so the segment from the last point back to the first
    # is never rendered and must not register as a hit. (5, 5) lies exactly on
    # that phantom diagonal but far from every drawn segment.
    shape = _make_open_linestrip()

    index = _shape.nearest_edge_index(
        shape=shape, point=np.array([5.0, 5.0]), image_epsilon=2.0
    )

    assert index is None


def test_nearest_edge_index_matches_drawn_edge_for_linestrip() -> None:
    shape = _make_open_linestrip()

    index = _shape.nearest_edge_index(
        shape=shape, point=np.array([5.0, 0.0]), image_epsilon=1.0
    )

    assert index == 1


def test_nearest_vertex_index_returns_nearest_within_epsilon() -> None:
    shape = _make_square_polygon()
    # vertex 1 is at (10.0, 0.0); probe 0.4 units away, inside the 1.0 threshold
    vertex_1 = shape.points[1]
    point_within_epsilon = vertex_1 + np.array([0.4, 0.0])

    index = _shape.nearest_vertex_index(
        shape=shape, point=point_within_epsilon, image_epsilon=1.0
    )

    assert index == 1


def test_nearest_vertex_index_returns_none_when_far() -> None:
    shape = _make_square_polygon()

    index = _shape.nearest_vertex_index(
        shape=shape, point=np.array([5.0, 5.0]), image_epsilon=1.0
    )

    assert index is None


def test_nearest_vertex_index_returns_none_for_empty_shape() -> None:
    shape = Shape(shape_type="polygon")

    index = _shape.nearest_vertex_index(
        shape=shape, point=np.array([0.0, 0.0]), image_epsilon=10.0
    )

    assert index is None


# Rotation handles sit at the edge midpoints; handle i is the midpoint of the
# edge from points[i-1] to points[i] (roll-by-1 convention).
@pytest.mark.parametrize(
    ("index", "expected"),
    [
        (0, (0.0, 2.0)),
        (1, (5.0, 0.0)),
        (2, (10.0, 2.0)),
        (3, (5.0, 4.0)),
    ],
)
def test_get_rotation_handle_returns_edge_midpoints(
    *, index: int, expected: tuple[float, float]
) -> None:
    shape = _make_axis_aligned_oriented_rectangle()

    handle = _shape.get_rotation_handle(shape=shape, index=index)

    assert handle == pytest.approx(expected)


def test_get_rotation_handle_raises_for_non_oriented_rectangle() -> None:
    shape = Shape(
        shape_type="rectangle",
        points=np.array([(0.0, 0.0), (10.0, 4.0)], dtype=np.float64),
    )

    with pytest.raises(ValueError, match="4-point oriented rectangles"):
        _shape.get_rotation_handle(shape=shape, index=0)


def test_nearest_rotation_point_index_returns_handle_within_epsilon() -> None:
    shape = _make_axis_aligned_oriented_rectangle()
    # handle 2 is the right-edge midpoint at (10, 2); probe just beside it.
    point = np.array([10.3, 2.0])

    index = _shape.nearest_rotation_point_index(
        shape=shape, point=point, image_epsilon=1.0
    )

    assert index == 2


def test_nearest_rotation_point_index_returns_none_when_far() -> None:
    shape = _make_axis_aligned_oriented_rectangle()

    index = _shape.nearest_rotation_point_index(
        shape=shape, point=np.array([20.0, 20.0]), image_epsilon=1.0
    )

    assert index is None


def test_nearest_rotation_point_index_returns_none_for_non_oriented_rectangle() -> None:
    shape = _make_square_polygon()

    index = _shape.nearest_rotation_point_index(
        shape=shape, point=np.array([5.0, 0.0]), image_epsilon=10.0
    )

    assert index is None


def test_nearest_rotation_point_index_returns_none_for_empty_shape() -> None:
    shape = Shape(shape_type="oriented_rectangle")

    index = _shape.nearest_rotation_point_index(
        shape=shape, point=np.array([0.0, 0.0]), image_epsilon=10.0
    )

    assert index is None


def test_oriented_rectangle_arrow_points_axis_aligned() -> None:
    shape = _make_axis_aligned_oriented_rectangle()

    arrow = _shape.oriented_rectangle_arrow_points(shape=shape)

    # index 1 is the tip; index 3 is the tail
    expected = np.array(
        [[6.1, -0.5], [10.0, 2.0], [6.1, 4.5], [0.0, 2.0]], dtype=np.float64
    )
    assert arrow == pytest.approx(expected)


def test_oriented_rectangle_arrow_points_rotates_tip_along_direction() -> None:
    # direction = points[1] - points[0] = (0, 10), so angle = pi/2: the tip
    # rotates from +x to +y. Center is (3, 5).
    shape = _make_oriented_rectangle(
        points=[(5.0, 0.0), (5.0, 10.0), (1.0, 10.0), (1.0, 0.0)]
    )

    arrow = _shape.oriented_rectangle_arrow_points(shape=shape)

    expected = np.array(
        [[5.5, 6.1], [3.0, 10.0], [0.5, 6.1], [3.0, 0.0]], dtype=np.float64
    )
    assert arrow == pytest.approx(expected)


def test_oriented_rectangle_arrow_points_for_non_cardinal_direction() -> None:
    # direction = (8, 6): a non-cardinal angle (cos 0.8, sin 0.6) so that
    # swapping the arctan2 arguments would change the result. Center is (2.5, 5).
    shape = _make_oriented_rectangle(
        points=[(0.0, 0.0), (8.0, 6.0), (5.0, 10.0), (-3.0, 4.0)]
    )

    arrow = _shape.oriented_rectangle_arrow_points(shape=shape)

    expected = np.array(
        [[4.88, 3.66], [6.5, 8.0], [1.88, 7.66], [-1.5, 2.0]], dtype=np.float64
    )
    assert arrow == pytest.approx(expected)


def test_new_shapes_get_distinct_ids() -> None:
    assert Shape().id != Shape().id


def test_edits_keep_the_id() -> None:
    shape = _make_rectangle(points=[(0.0, 0.0), (4.0, 4.0)])

    edited = dataclasses.replace(
        with_vertex_moved(shape=shape, i=0, pos=(1.0, 1.0)), label="cat"
    )

    assert edited.id == shape.id
    assert edited.label == "cat"
    assert shape.label is None


def test_duplicate_gets_a_new_id_and_the_same_content() -> None:
    shape = Shape(
        label="cat",
        shape_type="rectangle",
        points=np.array([(0.0, 0.0), (4.0, 4.0)], dtype=np.float64),
    )

    duplicate = duplicate_shape(shape=shape)

    assert duplicate.id != shape.id
    assert duplicate.label == "cat"
    assert np.array_equal(duplicate.points, shape.points)


def _make_full_shape() -> Shape:
    return Shape(
        label="cat",
        group_id=1,
        shape_type="mask",
        flags={"occluded": True},
        description="note",
        mask=np.array([[True, False], [False, True]]),
        points=np.array([(0.0, 0.0), (1.0, 1.0)], dtype=np.float64),
        other_data={"score": 0.5},
        locked=True,
    )


def test_shapes_equal_for_same_content_and_id() -> None:
    shape = _make_full_shape()

    assert _shape.shapes_equal(a=shape, b=dataclasses.replace(shape))


@pytest.mark.parametrize(
    "changes",
    [
        {"label": "dog"},
        {"group_id": 2},
        {"flags": {"occluded": False}},
        {"description": "other"},
        {"locked": False},
        {"other_data": {"score": 0.6}},
        {"points": np.array([(0.0, 0.0), (1.0, 2.0)], dtype=np.float64)},
        {"mask": np.array([[True, True], [False, True]])},
        {"mask": None},
    ],
    ids=lambda changes: next(iter(changes)),
)
def test_shapes_equal_detects_each_field_change(*, changes: dict[str, Any]) -> None:
    shape = _make_full_shape()

    assert not _shape.shapes_equal(a=shape, b=dataclasses.replace(shape, **changes))


def test_shapes_equal_tells_duplicates_apart_by_id() -> None:
    shape = _make_full_shape()

    assert not _shape.shapes_equal(a=shape, b=duplicate_shape(shape=shape))


def test_shapes_equal_treats_missing_flags_and_description_as_empty() -> None:
    shape = dataclasses.replace(_make_full_shape(), flags=None, description=None)

    assert _shape.shapes_equal(
        a=shape, b=dataclasses.replace(shape, flags={}, description="")
    )
