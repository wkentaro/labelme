from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from labelme._core._shape import MergeBlocker
from labelme._core._shape import Shape
from labelme._core._shape import can_merge_shapes
from labelme._core._shape import merge_blocker
from labelme._core._shape import merge_masks


def _full_mask(*, xmin: float, ymin: float, size: int, label: str) -> Shape:
    return Shape(
        label=label,
        shape_type="mask",
        mask=np.ones((size, size), dtype=bool),
        points=np.array([[xmin, ymin], [xmin + size - 1, ymin + size - 1]]),
    )


def test_merge_overlapping_masks_ors_pixels() -> None:
    a = _full_mask(xmin=0, ymin=0, size=3, label="cat")
    b = _full_mask(xmin=2, ymin=2, size=3, label="cat")

    merged = merge_masks(shapes=[a, b])

    expected = np.zeros((5, 5), dtype=bool)
    expected[0:3, 0:3] = True
    expected[2:5, 2:5] = True
    assert merged.shape_type == "mask"
    assert merged.points.tolist() == [[0, 0], [4, 4]]
    np.testing.assert_array_equal(merged.mask, expected)


def test_merge_disjoint_masks_keeps_both_lands() -> None:
    a = _full_mask(xmin=0, ymin=0, size=2, label="cat")
    b = _full_mask(xmin=5, ymin=5, size=2, label="cat")

    merged = merge_masks(shapes=[a, b])

    expected = np.zeros((7, 7), dtype=bool)
    expected[0:2, 0:2] = True
    expected[5:7, 5:7] = True
    assert merged.points.tolist() == [[0, 0], [6, 6]]
    np.testing.assert_array_equal(merged.mask, expected)


def test_merge_nested_masks_keeps_outer_bbox() -> None:
    inner = _full_mask(xmin=12, ymin=12, size=2, label="cat")
    outer = _full_mask(xmin=10, ymin=10, size=6, label="cat")

    merged = merge_masks(shapes=[inner, outer])

    assert merged.points.tolist() == [[10, 10], [15, 15]]
    np.testing.assert_array_equal(merged.mask, np.ones((6, 6), dtype=bool))


def test_merge_rounds_non_integer_bbox_like_ai_assist() -> None:
    a = _full_mask(xmin=0.5, ymin=1.5, size=2, label="cat")
    b = _full_mask(xmin=2.5, ymin=0.5, size=2, label="cat")

    merged = merge_masks(shapes=[a, b])

    assert merged.points.tolist() == [[1, 1], [4, 3]]
    expected = np.zeros((3, 4), dtype=bool)
    expected[1:3, 0:2] = True
    expected[0:2, 2:4] = True
    np.testing.assert_array_equal(merged.mask, expected)


def test_merge_places_a_mask_at_its_first_point() -> None:
    swapped = Shape(
        label="cat",
        shape_type="mask",
        mask=np.ones((1, 1), dtype=bool),
        points=np.array([[12.5, 20], [9.5, 20]]),
    )
    far = _full_mask(xmin=0, ymin=20, size=1, label="cat")

    merged = merge_masks(shapes=[swapped, far])

    assert merged.points.tolist() == [[0, 20], [13, 20]]
    assert merged.mask is not None
    assert np.flatnonzero(merged.mask[0]).tolist() == [0, 13]


def test_merge_takes_identity_from_first_shape() -> None:
    a = dataclasses.replace(
        _full_mask(xmin=0, ymin=0, size=2, label="cat"),
        group_id=7,
        flags={"occluded": True},
        description="first",
        other_data={"extra": 1},
    )
    b = dataclasses.replace(
        _full_mask(xmin=1, ymin=1, size=2, label="cat"),
        group_id=9,
        flags={"occluded": False},
        description="second",
        other_data={"extra": 2},
    )

    merged = merge_masks(shapes=[a, b])

    assert merged.label == "cat"
    assert merged.group_id == 7
    assert merged.flags == {"occluded": True}
    assert merged.description == "first"
    assert merged.other_data == {"extra": 1}
    assert merged.flags is not a.flags
    assert merged is not a
    assert merged.id not in {a.id, b.id}


@pytest.mark.parametrize(
    "shapes",
    [
        [],
        [_full_mask(xmin=0, ymin=0, size=2, label="cat")],
        [
            _full_mask(xmin=0, ymin=0, size=2, label="cat"),
            _full_mask(xmin=0, ymin=0, size=2, label="dog"),
        ],
        [
            _full_mask(xmin=0, ymin=0, size=2, label="cat"),
            Shape(
                label="cat",
                shape_type="rectangle",
                points=np.array([[0.0, 0.0], [2.0, 2.0]]),
            ),
        ],
    ],
    ids=["empty", "single", "mixed-labels", "non-mask"],
)
def test_can_merge_shapes_rejects(*, shapes: list[Shape]) -> None:
    assert not can_merge_shapes(shapes=shapes)
    with pytest.raises(ValueError, match="Mask Shapes"):
        merge_masks(shapes=shapes)


def _locked_rectangle(*, label: str) -> Shape:
    return Shape(
        label=label,
        shape_type="rectangle",
        points=np.array([[0.0, 0.0], [2.0, 2.0]]),
        locked=True,
    )


def _locked_mask(*, label: str) -> Shape:
    return dataclasses.replace(
        _full_mask(xmin=0, ymin=0, size=2, label=label), locked=True
    )


@pytest.mark.parametrize(
    ("shapes", "blocker"),
    [
        ([], "too_few"),
        ([_locked_rectangle(label="cat")], "too_few"),
        (
            [
                _full_mask(xmin=0, ymin=0, size=2, label="cat"),
                _locked_rectangle(label="dog"),
            ],
            "not_masks",
        ),
        (
            [
                _full_mask(xmin=0, ymin=0, size=2, label="cat"),
                _locked_mask(label="dog"),
            ],
            "locked",
        ),
        (
            [
                _full_mask(xmin=0, ymin=0, size=2, label="cat"),
                _full_mask(xmin=3, ymin=3, size=2, label="dog"),
            ],
            "mixed_labels",
        ),
        (
            [
                _full_mask(xmin=0, ymin=0, size=2, label="cat"),
                _full_mask(xmin=3, ymin=3, size=2, label="cat"),
            ],
            None,
        ),
    ],
    ids=["empty", "single", "non-mask", "locked", "mixed-labels", "mergeable"],
)
def test_merge_blocker_names_first_failing_condition(
    *, shapes: list[Shape], blocker: MergeBlocker | None
) -> None:
    assert merge_blocker(shapes=shapes) == blocker
