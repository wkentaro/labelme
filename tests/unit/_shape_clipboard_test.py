from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from labelme._core._shape import Shape
from labelme._core._shape import with_vertex_moved
from labelme._shape_clipboard import ShapeClipboard


def _make_polygon() -> Shape:
    return Shape(
        shape_type="polygon",
        points=np.array([(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)], dtype=np.float64),
    )


def test_paste_without_store_returns_empty() -> None:
    assert ShapeClipboard().paste() == []


def test_paste_returns_new_values_each_call() -> None:
    clipboard = ShapeClipboard()
    clipboard.store(shapes=[_make_polygon()], hidden=())

    ((first, _),) = clipboard.paste()
    ((second, _),) = clipboard.paste()

    assert first is not second
    assert first.id != second.id
    np.testing.assert_array_equal(first.points, second.points)


def test_stored_points_cannot_be_mutated_through_a_paste() -> None:
    clipboard = ShapeClipboard()
    clipboard.store(shapes=[_make_polygon()], hidden=())
    ((first, _),) = clipboard.paste()

    with pytest.raises(ValueError, match="read-only"):
        first.points[0] = (99.0, 99.0)

    ((second, _),) = clipboard.paste()
    assert second.points[0] == pytest.approx((0.0, 0.0))


def test_store_keeps_the_values_given_at_store_time() -> None:
    clipboard = ShapeClipboard()
    source = _make_polygon()
    clipboard.store(shapes=[source], hidden=())

    with_vertex_moved(shape=source, i=0, pos=(99.0, 99.0))
    dataclasses.replace(source, label="edited")

    ((pasted, _),) = clipboard.paste()
    assert pasted.points[0] == pytest.approx((0.0, 0.0))
    assert pasted.label is None


def test_store_preserves_all_shapes_in_order() -> None:
    first = dataclasses.replace(_make_polygon(), label="first")
    second = dataclasses.replace(_make_polygon(), label="second")
    clipboard = ShapeClipboard()

    clipboard.store(shapes=[first, second], hidden=())
    pasted = [shape for shape, _ in clipboard.paste()]

    assert [shape.label for shape in pasted] == ["first", "second"]
    assert pasted[0] is not first
    assert pasted[1] is not second


def test_each_paste_gets_new_shape_ids() -> None:
    source = _make_polygon()
    clipboard = ShapeClipboard()
    clipboard.store(shapes=[source], hidden=())

    ((first, _),) = clipboard.paste()
    ((second, _),) = clipboard.paste()

    assert len({source.id, first.id, second.id}) == 3  # noqa: PLR2004


def test_paste_reports_which_copies_start_hidden() -> None:
    shown = _make_polygon()
    hidden = _make_polygon()
    clipboard = ShapeClipboard()
    clipboard.store(shapes=[shown, hidden], hidden={hidden.id})

    pasted = clipboard.paste()

    assert [starts_hidden for _, starts_hidden in pasted] == [False, True]


@pytest.mark.parametrize(
    ("prior_count", "new_count", "expected_emissions"),
    [
        (0, 1, [True]),
        (1, 1, []),
        (1, 2, []),
        (1, 0, [False]),
        (0, 0, []),
    ],
    ids=[
        "empty_to_content",
        "content_to_content",
        "content_to_more_content",
        "content_to_empty",
        "empty_to_empty",
    ],
)
def test_availability_changed_emits_only_on_emptiness_transitions(
    *, prior_count: int, new_count: int, expected_emissions: list[bool]
) -> None:
    clipboard = ShapeClipboard()
    clipboard.store(shapes=[_make_polygon() for _ in range(prior_count)], hidden=())
    emissions: list[bool] = []
    clipboard.availability_changed.connect(emissions.append)

    clipboard.store(shapes=[_make_polygon() for _ in range(new_count)], hidden=())

    assert emissions == expected_emissions
