from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Final

import numpy as np
import PIL.Image
import pytest
from PySide6 import QtGui
from PySide6.QtCore import QPoint
from PySide6.QtCore import QPointF
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._core import _image_codec
from labelme._core._shape import Shape
from labelme._widgets import _canvas_interaction
from labelme._widgets._canvas import Canvas
from labelme._widgets._canvas import _CanvasMode
from labelme._widgets._label_dialog import LabelDialog
from labelme._widgets._shape_render import bounds as _shape_bounds

from ..conftest import assert_annotation_file_sanity
from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import click_canvas_fraction
from .conftest import current_shape
from .conftest import drag_canvas
from .conftest import has_unsaved_changes
from .conftest import hover_widget_pos
from .conftest import image_to_widget_pos
from .conftest import mark_saved
from .conftest import schedule_on_dialog
from .conftest import select_shape
from .conftest import show_window_and_wait_for_imagedata
from .conftest import submit_label_dialog

_SHAPE_INDEX: Final[int] = 0


def _hover_and_drag(
    *,
    qtbot: QtBot,
    canvas: Canvas,
    start_image_pos: QPointF,
    end_image_pos: QPointF,
) -> None:
    start = image_to_widget_pos(canvas=canvas, image_pos=start_image_pos)
    end = image_to_widget_pos(canvas=canvas, image_pos=end_image_pos)
    qtbot.mouseMove(canvas, pos=start)
    drag_canvas(
        qtbot=qtbot,
        canvas=canvas,
        button=Qt.MouseButton.LeftButton,
        start=start,
        end=end,
    )


def _cancel_label(
    *,
    qtbot: QtBot,
    label_dialog: LabelDialog,
) -> None:
    schedule_on_dialog(
        label_dialog=label_dialog,
        action=lambda: qtbot.keyClick(label_dialog, Qt.Key.Key_Escape),
    )


def _wait_for_shape(*, qtbot: QtBot, canvas: Canvas, label: str) -> Shape:
    result: list[Shape] = []

    def created() -> None:
        for s in canvas.shapes:
            if s.label == label:
                result.append(s)
                return
        raise AssertionError

    qtbot.waitUntil(created)
    return result[0]


def _click_to_remove_point(
    *,
    qtbot: QtBot,
    canvas: Canvas,
    vertex: QPointF,
) -> None:
    vtx_widget = image_to_widget_pos(canvas=canvas, image_pos=vertex)
    qtbot.mouseMove(canvas, pos=vtx_widget)
    qtbot.mouseClick(
        canvas,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier,
        pos=vtx_widget,
    )


def _save_and_check(
    *,
    win: MainWindow,
    tmp_path: Path,
) -> None:
    TEST_FILE_NAME: Final[str] = "annotated/2011_000003.json"

    label_path = str(tmp_path / Path(TEST_FILE_NAME).name)
    win.save_labels(label_path=label_path)
    assert_annotation_file_sanity(label_path)


def test_move_shape_by_drag(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    shape = canvas.shapes[_SHAPE_INDEX]
    original_points = [QPointF(float(p[0]), float(p[1])) for p in shape.points]

    center = _shape_bounds(shape=shape).center()
    offset = QPointF(15, 10)
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=_SHAPE_INDEX)
    _hover_and_drag(
        qtbot=qtbot,
        canvas=canvas,
        start_image_pos=center,
        end_image_pos=center + offset,
    )

    for orig, moved in zip(
        original_points, current_shape(canvas=canvas, shape=shape).points
    ):
        assert float(moved[0]) != orig.x() or float(moved[1]) != orig.y()

    _save_and_check(win=annotated_win, tmp_path=tmp_path)
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_move_vertex_by_drag(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    shape = canvas.shapes[_SHAPE_INDEX]
    vertex_pos = QPointF(float(shape.points[0][0]), float(shape.points[0][1]))
    target_pos = vertex_pos + QPointF(10, 10)

    _hover_and_drag(
        qtbot=qtbot,
        canvas=canvas,
        start_image_pos=vertex_pos,
        end_image_pos=target_pos,
    )

    moved = current_shape(canvas=canvas, shape=shape)
    assert (
        float(moved.points[0][0]) != vertex_pos.x()
        or float(moved.points[0][1]) != vertex_pos.y()
    )

    _save_and_check(win=annotated_win, tmp_path=tmp_path)
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


@pytest.mark.parametrize(
    ("key", "expected_dx", "expected_dy"),
    [
        pytest.param(Qt.Key.Key_Up, 0, -5.0, id="up"),
        pytest.param(Qt.Key.Key_Down, 0, 5.0, id="down"),
        pytest.param(Qt.Key.Key_Left, -5.0, 0, id="left"),
        pytest.param(Qt.Key.Key_Right, 5.0, 0, id="right"),
    ],
)
def test_move_shape_by_arrow_key(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
    key: int,
    expected_dx: float,
    expected_dy: float,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=_SHAPE_INDEX)
    shape = canvas.selected_shapes[0]
    original_center = QPointF(_shape_bounds(shape=shape).center())

    qtbot.keyPress(canvas, key)
    qtbot.keyRelease(canvas, key)

    new_center = _shape_bounds(shape=current_shape(canvas=canvas, shape=shape)).center()
    assert abs((new_center.x() - original_center.x()) - expected_dx) < 1.0
    assert abs((new_center.y() - original_center.y()) - expected_dy) < 1.0

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_select_all_shapes_from_canvas(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    assert len(canvas.shapes) > 1
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=_SHAPE_INDEX)
    assert len(canvas.selected_shapes) == 1

    qtbot.keyClick(canvas, Qt.Key.Key_A, modifier=Qt.KeyboardModifier.ControlModifier)

    assert set(map(id, canvas.selected_shapes)) == set(map(id, canvas.shapes))
    assert len(annotated_win._docks.label_list.selected_items()) == len(canvas.shapes)

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_add_point_on_edge(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    annotated_win._switch_canvas_mode(edit=False, create_mode="polygon")

    # Large polygon so edge midpoints are far from vertices at any canvas scale
    label = "big_rect"
    corners = [(0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)]
    for xy in corners:
        click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=xy)

    submit_label_dialog(
        qtbot=qtbot, label_dialog=annotated_win._label_dialog, label=label
    )
    click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=corners[0])

    def _shape_labeled() -> None:
        assert any(s.label == label for s in canvas.shapes)

    qtbot.waitUntil(_shape_labeled)

    shape = next(s for s in canvas.shapes if s.label == label)
    num_points_before = len(shape.points)

    annotated_win._switch_canvas_mode(edit=True, create_mode=None)

    p0, p1 = shape.points[0], shape.points[1]
    edge_mid = QPointF(
        (float(p0[0]) + float(p1[0])) / 2, (float(p0[1]) + float(p1[1])) / 2
    )
    mid_widget = image_to_widget_pos(canvas=canvas, image_pos=edge_mid)
    qtbot.mouseMove(canvas, pos=mid_widget)
    qtbot.mouseClick(
        canvas,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.AltModifier,
        pos=mid_widget,
    )

    inserted = current_shape(canvas=canvas, shape=shape)
    assert len(inserted.points) == num_points_before + 1

    _save_and_check(win=annotated_win, tmp_path=tmp_path)
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


@pytest.mark.parametrize("via_action", [False, True], ids=["alt-click", "action"])
def test_linestrip_only_adds_points_on_drawn_edges(
    *, qtbot: QtBot, raw_win: MainWindow, pause: bool, via_action: bool
) -> None:
    canvas = raw_win._canvas_widgets.canvas
    raw_win._switch_canvas_mode(edit=False, create_mode="linestrip")
    click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=(0.2, 0.2))
    click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=(0.8, 0.2))
    submit_label_dialog(
        qtbot=qtbot, label_dialog=raw_win._label_dialog, label="open_path"
    )
    click_canvas_fraction(
        qtbot=qtbot,
        canvas=canvas,
        xy=(0.8, 0.8),
        modifier=Qt.KeyboardModifier.ControlModifier,
    )
    shape = _wait_for_shape(qtbot=qtbot, canvas=canvas, label="open_path")
    assert shape.shape_type == "linestrip"
    assert len(shape.points) == 3
    original = shape.points.copy()
    raw_win._switch_canvas_mode(edit=True, create_mode=None)

    # The first-to-last diagonal is not drawn. It must not offer insertion,
    # even though the same segment would be a valid closing edge on a polygon.
    diagonal = (original[0] + original[-1]) / 2
    diagonal_pos = image_to_widget_pos(canvas=canvas, image_pos=QPointF(*diagonal))
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=diagonal_pos)
    assert canvas._hover.edge is None
    assert not raw_win._actions.add_point_to_edge.isEnabled()
    qtbot.mouseClick(
        canvas,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.AltModifier,
        pos=diagonal_pos,
    )
    untouched = current_shape(canvas=canvas, shape=shape)
    np.testing.assert_array_equal(untouched.points, original)

    # A real segment must still support both insertion entry points. Visiting
    # it also checks that the negative assertion is not a disabled edit mode.
    midpoint = (original[0] + original[1]) / 2
    edge_pos = image_to_widget_pos(canvas=canvas, image_pos=QPointF(*midpoint))
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=edge_pos)
    assert canvas._hover.edge == 1
    assert raw_win._actions.add_point_to_edge.isEnabled()
    if via_action:
        raw_win._actions.add_point_to_edge.trigger()
    else:
        qtbot.mouseClick(
            canvas,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.AltModifier,
            pos=edge_pos,
        )
    inserted = current_shape(canvas=canvas, shape=shape)
    assert len(inserted.points) == 4
    np.testing.assert_array_equal(inserted.points[[0, 2, 3]], original)
    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def _record_context_menus(
    *, canvas: Canvas, monkeypatch: pytest.MonkeyPatch
) -> list[str]:
    opened: list[str] = []
    for name in ("shape", "canvas"):
        menu = getattr(canvas, f"{name}_context_menu")
        monkeypatch.setattr(menu, "exec", lambda *_a, name=name: opened.append(name))
    return opened


def test_right_click_just_outside_polygon_can_insert_edge_point(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    shape = Shape(
        label="polygon",
        shape_type="polygon",
        points=np.array([(30, 60), (170, 60), (170, 120), (30, 120)], dtype=np.float64),
    )
    annotated_win._commit_shapes(shapes=[shape])
    edge = image_to_widget_pos(canvas=canvas, image_pos=QPointF(100, 60))
    outside = edge - QPoint(0, 2)
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=outside)
    assert canvas.transform_widget_point_to_image(point=QPointF(outside)).y() < 60

    action = annotated_win._actions.add_point_to_edge
    opened = _record_context_menus(canvas=canvas, monkeypatch=monkeypatch)
    qtbot.mouseClick(canvas, Qt.MouseButton.RightButton, pos=outside)

    assert opened == ["shape"]
    assert canvas.selected_shapes == [shape]
    assert action in canvas.shape_context_menu.actions()
    assert action.isEnabled()
    action.trigger()

    assert len(current_shape(canvas=canvas, shape=shape).points) == 5
    _save_and_check(win=annotated_win, tmp_path=tmp_path)
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_remove_point_from_shape(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    shape = canvas.shapes[_SHAPE_INDEX]
    original_num_points = len(shape.points)

    _click_to_remove_point(
        qtbot=qtbot,
        canvas=canvas,
        vertex=QPointF(float(shape.points[0][0]), float(shape.points[0][1])),
    )

    removed = current_shape(canvas=canvas, shape=shape)
    assert len(removed.points) == original_num_points - 1

    _save_and_check(win=annotated_win, tmp_path=tmp_path)
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


@pytest.mark.parametrize("remove_index", [1, 4])
def test_remove_point_does_not_drag_adjacent(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    tmp_path: Path,
    pause: bool,
    remove_index: int,
) -> None:
    # Regression for #968: deleting a vertex (alt+shift press) must not start any
    # drag on the held button. Two manifestations: index 1 leaves the deleted
    # vertex's index aliasing the adjacent point (it would drag to the cursor);
    # index 4 sits where the old position stays inside the polygon, so the press
    # would otherwise select the shape and drag the whole thing.
    canvas = annotated_win._canvas_widgets.canvas
    shape = canvas.shapes[_SHAPE_INDEX]
    original = [QPointF(float(p[0]), float(p[1])) for p in shape.points]
    vtx_widget = image_to_widget_pos(canvas=canvas, image_pos=original[remove_index])

    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=vtx_widget)
    # The alt+shift press deletes the vertex; the held-button drag to `far` must
    # leave every remaining point put rather than dragging anything to the cursor.
    drag_canvas(
        qtbot=qtbot,
        canvas=canvas,
        button=Qt.MouseButton.LeftButton,
        start=vtx_widget,
        end=vtx_widget + QPoint(40, 40),
        modifier=Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier,
    )

    expected = original[:remove_index] + original[remove_index + 1 :]
    remaining = current_shape(canvas=canvas, shape=shape).points
    assert len(remaining) == len(expected)
    for point, want in zip(remaining, expected):
        assert float(point[0]) == want.x()
        assert float(point[1]) == want.y()

    _save_and_check(win=annotated_win, tmp_path=tmp_path)
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_mode_actions_check_only_active_mode(
    *,
    annotated_win: MainWindow,
    qtbot: QtBot,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    polygon = dict(annotated_win._actions.draw)["polygon"]
    mode_actions = [
        *[action for _, action in annotated_win._actions.draw],
        annotated_win._actions.edit_mode,
    ]

    assert annotated_win._actions.edit_mode.isChecked()

    polygon.trigger()
    assert canvas.mode == _CanvasMode.CREATE
    assert [a for a in mode_actions if a.isChecked()] == [polygon]
    assert all(a.isEnabled() for a in mode_actions)

    click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=(0.3, 0.3))
    assert canvas.is_drawing
    assert not annotated_win._actions.edit_mode.isEnabled()

    # Re-clicking the active tool keeps it selected and the partial shape alive.
    polygon.trigger()
    assert polygon.isChecked()
    assert canvas.is_drawing

    qtbot.keyClick(canvas, Qt.Key.Key_Escape)
    assert not canvas.is_drawing
    annotated_win._actions.edit_mode.trigger()
    assert canvas.mode == _CanvasMode.EDIT
    assert [a for a in mode_actions if a.isChecked()] == [
        annotated_win._actions.edit_mode
    ]

    annotated_win._actions.edit_mode.trigger()
    assert annotated_win._actions.edit_mode.isChecked()

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_cancel_drawing_with_escape(
    *,
    qtbot: QtBot,
    raw_win: MainWindow,
    pause: bool,
) -> None:
    canvas = raw_win._canvas_widgets.canvas
    assert not raw_win._actions.undo.isEnabled()

    raw_win._switch_canvas_mode(edit=False, create_mode="polygon")

    for xy in [(0.3, 0.3), (0.6, 0.3)]:
        click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=xy)

    assert canvas._current is not None

    qtbot.keyPress(canvas, Qt.Key.Key_Escape)

    assert canvas._current is None
    assert not raw_win._actions.undo.isEnabled()
    assert not has_unsaved_changes(raw_win)

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def test_undo_last_point_while_drawing(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    num_shapes_before = len(canvas.shapes)
    annotated_win._switch_canvas_mode(edit=False, create_mode="polygon")

    for xy in [(0.3, 0.3), (0.6, 0.3), (0.6, 0.6)]:
        click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=xy)

    assert canvas._current is not None
    assert len(canvas._current.points) == 3

    canvas.undo_last_point()

    assert canvas._current is not None
    assert len(canvas._current.points) == 2

    for xy in [(0.6, 0.6), (0.3, 0.6)]:
        click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=xy)

    assert len(canvas._current.points) == 4

    label = "undo_polygon"
    submit_label_dialog(
        qtbot=qtbot, label_dialog=annotated_win._label_dialog, label=label
    )

    click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=(0.3, 0.3))

    def _shape_labeled() -> None:
        assert any(s.label == label for s in canvas.shapes)

    qtbot.waitUntil(_shape_labeled)

    assert len(canvas.shapes) == num_shapes_before + 1
    assert canvas.shapes[-1].label == label

    _save_and_check(win=annotated_win, tmp_path=tmp_path)
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_finalize_polygon_with_enter(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    num_shapes_before = len(canvas.shapes)
    annotated_win._switch_canvas_mode(edit=False, create_mode="polygon")

    for xy in [(0.3, 0.3), (0.6, 0.3), (0.6, 0.6)]:
        click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=xy)

    assert canvas._current is not None

    label = "enter_shape"
    submit_label_dialog(
        qtbot=qtbot, label_dialog=annotated_win._label_dialog, label=label
    )

    qtbot.keyPress(canvas, Qt.Key.Key_Return)

    assert len(canvas.shapes) == num_shapes_before + 1
    assert canvas.shapes[-1].label == label

    _save_and_check(win=annotated_win, tmp_path=tmp_path)
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_undo_shape_creation(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    num_shapes_before = len(canvas.shapes)
    annotated_win._switch_canvas_mode(edit=False, create_mode="polygon")

    for xy in [(0.3, 0.3), (0.6, 0.3), (0.6, 0.6)]:
        click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=xy)

    assert canvas._current is not None

    label = "undo_target"
    submit_label_dialog(
        qtbot=qtbot, label_dialog=annotated_win._label_dialog, label=label
    )

    qtbot.keyPress(canvas, Qt.Key.Key_Return)

    assert len(canvas.shapes) == num_shapes_before + 1
    assert canvas.shapes[-1].label == label

    annotated_win.undo_shape_edit()

    assert len(canvas.shapes) == num_shapes_before

    _save_and_check(win=annotated_win, tmp_path=tmp_path)
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


@pytest.mark.parametrize(
    (
        "create_mode",
        "setup_click",
        "finalize_click",
        "finalize_modifier",
        "select_offset",
    ),
    [
        pytest.param(
            "rectangle",
            (0.2, 0.2),
            (0.8, 0.8),
            Qt.KeyboardModifier.NoModifier,
            (0.0, 0.0),
            id="rectangle",
        ),
        pytest.param(
            "circle",
            (0.5, 0.5),
            (0.75, 0.5),
            Qt.KeyboardModifier.NoModifier,
            (0.0, -20.0),
            id="circle",
        ),
        pytest.param(
            "line",
            (0.2, 0.5),
            (0.8, 0.5),
            Qt.KeyboardModifier.NoModifier,
            (0.0, 0.0),
            id="line",
        ),
        pytest.param(
            "linestrip",
            (0.2, 0.5),
            (0.8, 0.5),
            Qt.KeyboardModifier.ControlModifier,
            (0.0, 0.0),
            id="two-point-linestrip",
        ),
    ],
)
def test_select_nonpolygon_shape(
    *,
    qtbot: QtBot,
    raw_win: MainWindow,
    tmp_path: Path,
    pause: bool,
    create_mode: str,
    setup_click: tuple[float, float],
    finalize_click: tuple[float, float],
    finalize_modifier: Qt.KeyboardModifier,
    select_offset: tuple[float, float],
) -> None:
    canvas = raw_win._canvas_widgets.canvas
    raw_win._switch_canvas_mode(edit=False, create_mode=create_mode)

    click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=setup_click)

    label = f"test_{create_mode}"
    submit_label_dialog(qtbot=qtbot, label_dialog=raw_win._label_dialog, label=label)
    click_canvas_fraction(
        qtbot=qtbot, canvas=canvas, xy=finalize_click, modifier=finalize_modifier
    )

    shape = _wait_for_shape(qtbot=qtbot, canvas=canvas, label=label)
    assert shape.shape_type == create_mode

    raw_win._switch_canvas_mode(edit=True, create_mode=None)

    click_pos = _shape_bounds(shape=shape).center() + QPointF(*select_offset)
    click_widget = image_to_widget_pos(canvas=canvas, image_pos=click_pos)
    qtbot.mouseMove(canvas, pos=click_widget)
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=click_widget)

    assert shape in canvas.selected_shapes

    _save_and_check(win=raw_win, tmp_path=tmp_path)
    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def test_cancel_label_reopens_shape(
    *,
    qtbot: QtBot,
    raw_win: MainWindow,
    pause: bool,
) -> None:
    canvas = raw_win._canvas_widgets.canvas
    num_shapes_before = len(canvas.shapes)
    raw_win._switch_canvas_mode(edit=False, create_mode="polygon")

    for xy in [(0.3, 0.3), (0.6, 0.3), (0.6, 0.6)]:
        click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=xy)

    assert canvas._current is not None

    _cancel_label(qtbot=qtbot, label_dialog=raw_win._label_dialog)
    click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=(0.3, 0.3))

    def shape_reopened() -> None:
        assert len(canvas.shapes) == num_shapes_before
        assert canvas._current is not None

    qtbot.waitUntil(shape_reopened)

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


@pytest.mark.parametrize(
    (
        "create_mode",
        "setup_clicks",
        "finalize_click",
        "finalize_modifier",
        "expected_points",
    ),
    [
        pytest.param(
            "polygon",
            [(0.2, 0.2), (0.8, 0.2), (0.5, 0.8)],
            (0.2, 0.2),
            Qt.KeyboardModifier.NoModifier,
            3,
            id="triangle",
        ),
        pytest.param(
            "linestrip",
            [(0.3, 0.3)],
            (0.7, 0.7),
            Qt.KeyboardModifier.ControlModifier,
            2,
            id="two-point-linestrip",
        ),
    ],
)
def test_remove_point_blocked_at_minimum(
    *,
    qtbot: QtBot,
    raw_win: MainWindow,
    tmp_path: Path,
    pause: bool,
    create_mode: str,
    setup_clicks: list[tuple[float, float]],
    finalize_click: tuple[float, float],
    finalize_modifier: Qt.KeyboardModifier,
    expected_points: int,
) -> None:
    canvas = raw_win._canvas_widgets.canvas
    raw_win._switch_canvas_mode(edit=False, create_mode=create_mode)

    for xy in setup_clicks:
        click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=xy)

    label = f"min_{create_mode}"
    submit_label_dialog(qtbot=qtbot, label_dialog=raw_win._label_dialog, label=label)
    click_canvas_fraction(
        qtbot=qtbot, canvas=canvas, xy=finalize_click, modifier=finalize_modifier
    )

    shape = _wait_for_shape(qtbot=qtbot, canvas=canvas, label=label)
    assert len(shape.points) == expected_points

    raw_win._switch_canvas_mode(edit=True, create_mode=None)

    _click_to_remove_point(
        qtbot=qtbot,
        canvas=canvas,
        vertex=QPointF(float(shape.points[0][0]), float(shape.points[0][1])),
    )

    assert len(shape.points) == expected_points

    _save_and_check(win=raw_win, tmp_path=tmp_path)
    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def _click_to_select(*, qtbot: QtBot, canvas: Canvas, image_pos: QPointF) -> None:
    pos = image_to_widget_pos(canvas=canvas, image_pos=image_pos)
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=pos)
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=pos)


def test_select_point_shape_by_click(
    *,
    qtbot: QtBot,
    raw_win: MainWindow,
    pause: bool,
) -> None:
    canvas = raw_win._canvas_widgets.canvas
    raw_win._switch_canvas_mode(edit=False, create_mode="point")

    submit_label_dialog(qtbot=qtbot, label_dialog=raw_win._label_dialog, label="pt")
    click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=(0.5, 0.5))

    shape = _wait_for_shape(qtbot=qtbot, canvas=canvas, label="pt")
    assert shape.shape_type == "point"

    raw_win._switch_canvas_mode(edit=True, create_mode=None)

    _click_to_select(
        qtbot=qtbot,
        canvas=canvas,
        image_pos=QPointF(float(shape.points[0][0]), float(shape.points[0][1])),
    )

    assert shape in canvas.selected_shapes

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def test_right_click_on_shape_opens_shape_context_menu(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    opened = _record_context_menus(canvas=canvas, monkeypatch=monkeypatch)

    shape = canvas.shapes[_SHAPE_INDEX]
    bounds_center = _shape_bounds(shape=shape).center()
    pos = image_to_widget_pos(canvas=canvas, image_pos=bounds_center)
    qtbot.mouseMove(canvas, pos=pos)
    qtbot.mouseClick(canvas, Qt.MouseButton.RightButton, pos=pos)

    assert opened == ["shape"]
    assert canvas.selected_shapes == [shape]

    shape_actions = canvas.shape_context_menu.actions()
    assert annotated_win._actions.edit in shape_actions
    assert annotated_win._actions.duplicate in shape_actions
    assert annotated_win._actions.copy in shape_actions
    assert annotated_win._actions.delete in shape_actions
    assert annotated_win._actions.add_point_to_edge in shape_actions

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_right_click_on_multi_selection_keeps_selection(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    opened = _record_context_menus(canvas=canvas, monkeypatch=monkeypatch)

    two_shapes = list(canvas.shapes[:2])
    canvas.select_shapes(shapes=two_shapes)
    assert len(canvas.selected_shapes) == 2

    bounds_center = _shape_bounds(shape=two_shapes[0]).center()
    pos = image_to_widget_pos(canvas=canvas, image_pos=bounds_center)
    qtbot.mouseClick(canvas, Qt.MouseButton.RightButton, pos=pos)

    assert opened == ["shape"]
    assert canvas.selected_shapes == two_shapes

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def _hover_then_zoom_off_every_shape(
    *, qtbot: QtBot, win: MainWindow, image_pos: QPointF
) -> QPoint:
    # The image shrinks under the still pointer, which ends up off every shape
    # while the hover from before the zoom stays.
    canvas = win._canvas_widgets.canvas
    pos = image_to_widget_pos(canvas=canvas, image_pos=image_pos)
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=pos)
    for _ in range(3):
        win._actions.zoom_out.trigger()
    image_pos = canvas.transform_widget_point_to_image(point=QPointF(pos))
    assert (
        _canvas_interaction.find_shape_at(
            shapes=canvas.shapes,
            point=np.array([image_pos.x(), image_pos.y()]),
            scale=canvas.scale,
            point_size=canvas._point_size,
            epsilon=canvas._epsilon,
        )
        is None
    )
    return pos


def test_right_click_ignores_an_edge_hover_left_stale_by_a_zoom(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    opened = _record_context_menus(canvas=canvas, monkeypatch=monkeypatch)
    shape = canvas.shapes[_SHAPE_INDEX]
    pos = _hover_then_zoom_off_every_shape(
        qtbot=qtbot,
        win=annotated_win,
        image_pos=QPointF(*((shape.points[0] + shape.points[1]) / 2)),
    )
    assert canvas._hover.edge is not None
    qtbot.mouseClick(canvas, Qt.MouseButton.RightButton, pos=pos)

    assert opened == ["canvas"]
    assert canvas._prev_move_point == canvas.transform_widget_point_to_image(
        point=QPointF(pos)
    )


def test_left_click_ignores_an_edge_hover_left_stale_by_a_zoom(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    shape = canvas.shapes[_SHAPE_INDEX]
    pos = _hover_then_zoom_off_every_shape(
        qtbot=qtbot,
        win=annotated_win,
        image_pos=QPointF(*((shape.points[0] + shape.points[1]) / 2)),
    )
    assert canvas._hover.edge is not None

    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=pos)

    assert canvas.selected_shapes == []


def test_ctrl_right_click_adds_the_shape_to_the_selection(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    opened = _record_context_menus(canvas=canvas, monkeypatch=monkeypatch)
    first, second = canvas.shapes[:2]
    canvas.select_shapes(shapes=[first])

    pos = image_to_widget_pos(
        canvas=canvas, image_pos=_shape_bounds(shape=second).center()
    )
    qtbot.mouseClick(
        canvas,
        Qt.MouseButton.RightButton,
        Qt.KeyboardModifier.ControlModifier,
        pos=pos,
    )

    assert opened == ["shape"]
    assert canvas.selected_shapes == [first, second]


def test_right_click_on_empty_canvas_opens_canvas_context_menu_keeping_selection(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    opened = _record_context_menus(canvas=canvas, monkeypatch=monkeypatch)

    selected_shape = canvas.shapes[_SHAPE_INDEX]
    canvas.select_shapes(shapes=[selected_shape])
    assert canvas.selected_shapes == [selected_shape]

    empty_pos = QPoint(5, 5)
    qtbot.mouseClick(canvas, Qt.MouseButton.RightButton, pos=empty_pos)

    assert opened == ["canvas"]
    assert canvas.selected_shapes == [selected_shape]

    canvas_actions = canvas.canvas_context_menu.actions()
    assert annotated_win._actions.edit_mode in canvas_actions
    assert annotated_win._actions.undo in canvas_actions
    assert annotated_win._actions.undo_last_point in canvas_actions
    assert annotated_win._actions.paste in canvas_actions
    for _, draw_action in annotated_win._actions.draw:
        assert draw_action in canvas_actions

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_right_click_held_through_an_arrow_key_nudge_opens_shape_context_menu(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    opened = _record_context_menus(canvas=canvas, monkeypatch=monkeypatch)
    shape = canvas.shapes[_SHAPE_INDEX]
    pos = image_to_widget_pos(
        canvas=canvas, image_pos=_shape_bounds(shape=shape).center()
    )
    qtbot.mouseMove(canvas, pos=pos)

    qtbot.mousePress(canvas, Qt.MouseButton.RightButton, pos=pos)
    qtbot.keyClick(canvas, Qt.Key.Key_Right)
    qtbot.mouseRelease(canvas, Qt.MouseButton.RightButton, pos=pos)

    assert opened == ["shape"]


def test_right_click_held_through_undo_and_select_all_opens_shape_context_menu(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    opened = _record_context_menus(canvas=canvas, monkeypatch=monkeypatch)
    shape = canvas.shapes[_SHAPE_INDEX]
    points_before = shape.points.copy()
    canvas.select_shapes(shapes=[shape])
    qtbot.keyClick(canvas, Qt.Key.Key_Right)
    pos = image_to_widget_pos(
        canvas=canvas,
        image_pos=_shape_bounds(
            shape=current_shape(canvas=canvas, shape=shape)
        ).center(),
    )
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=pos)

    qtbot.mousePress(canvas, Qt.MouseButton.RightButton, pos=pos)
    annotated_win._actions.undo.trigger()
    qtbot.keyClick(
        annotated_win._docks.label_list,
        Qt.Key.Key_A,
        Qt.KeyboardModifier.ControlModifier,
    )
    qtbot.mouseRelease(canvas, Qt.MouseButton.RightButton, pos=pos)

    np.testing.assert_array_equal(
        current_shape(canvas=canvas, shape=shape).points, points_before
    )
    assert len(canvas.selected_shapes) == len(canvas.shapes)
    assert opened == ["shape"]


def test_right_click_held_through_a_conversion_opens_shape_context_menu(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    opened = _record_context_menus(canvas=canvas, monkeypatch=monkeypatch)
    shape = canvas.shapes[_SHAPE_INDEX]
    assert shape.shape_type == "polygon"
    pos = image_to_widget_pos(
        canvas=canvas, image_pos=_shape_bounds(shape=shape).center()
    )
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=pos)

    qtbot.mousePress(canvas, Qt.MouseButton.RightButton, pos=pos)
    annotated_win._actions.convert["rectangle"].trigger()
    qtbot.mouseRelease(canvas, Qt.MouseButton.RightButton, pos=pos)

    assert canvas.shapes[_SHAPE_INDEX].shape_type == "rectangle"
    assert canvas.selected_shapes == [canvas.shapes[_SHAPE_INDEX]]
    assert opened == ["shape"]


def test_delete_point_after_an_arrow_key_nudge_keeps_the_nudge(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    shape = canvas.shapes[_SHAPE_INDEX]
    points_before = shape.points.copy()
    canvas.select_shapes(shapes=[shape])
    hover_widget_pos(
        qtbot=qtbot,
        canvas=canvas,
        pos=image_to_widget_pos(canvas=canvas, image_pos=QPointF(*points_before[1])),
    )
    assert canvas._hover.vertex == 1

    qtbot.keyClick(canvas, Qt.Key.Key_Right)
    nudged_points = current_shape(canvas=canvas, shape=shape).points.copy()
    delete_point = next(
        action
        for action in canvas.shape_context_menu.actions()
        if action.text() == annotated_win.tr("Delete Selected Point")
    )
    delete_point.trigger()

    assert not np.array_equal(nudged_points, points_before)
    np.testing.assert_array_equal(
        current_shape(canvas=canvas, shape=shape).points,
        np.delete(nudged_points, 1, axis=0),
    )


def test_click_held_through_an_arrow_key_nudge_deselects_the_clicked_shape(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    clicked, other = canvas.shapes[:2]
    points_before = clicked.points.copy()
    canvas.select_shapes(shapes=[clicked, other])
    pos = image_to_widget_pos(
        canvas=canvas, image_pos=_shape_bounds(shape=clicked).center()
    )
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=pos)

    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.keyClick(canvas, Qt.Key.Key_Right)
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=pos)

    assert not np.array_equal(
        current_shape(canvas=canvas, shape=clicked).points, points_before
    )
    assert canvas.selected_shapes == [current_shape(canvas=canvas, shape=other)]


def test_an_edit_shares_unchanged_shapes_with_the_previous_history_entry(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    moved = canvas.shapes[_SHAPE_INDEX]
    canvas.select_shapes(shapes=[moved])

    qtbot.keyClick(canvas, Qt.Key.Key_Right)

    assert annotated_win._document is not None
    (_, before), (_, after) = annotated_win._document.history.entries[-2:]
    unchanged = [
        (a, b)
        for a, b in zip(before.shapes, after.shapes, strict=True)
        if a.id != moved.id
    ]
    assert len(unchanged) == len(canvas.shapes) - 1
    assert all(b is a for a, b in unchanged)


def test_locking_shares_unchanged_shapes_with_the_previous_history_entry(
    *,
    annotated_win: MainWindow,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    locked = canvas.shapes[_SHAPE_INDEX]
    canvas.select_shapes(shapes=[locked])

    annotated_win._actions.lock.trigger()

    assert annotated_win._document is not None
    (_, before), (_, after) = annotated_win._document.history.entries[-2:]
    unchanged = [
        (a, b)
        for a, b in zip(before.shapes, after.shapes, strict=True)
        if a.id != locked.id
    ]
    assert len(unchanged) == len(canvas.shapes) - 1
    assert all(b is a for a, b in unchanged)


def test_double_click_on_shape_edits_label(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    label_dialog = annotated_win._label_dialog
    shape = canvas.shapes[_SHAPE_INDEX]
    new_label = "edited_by_double_click"
    assert shape.label != new_label

    submit_label_dialog(qtbot=qtbot, label_dialog=label_dialog, label=new_label)

    bounds_center = _shape_bounds(shape=shape).center()
    pos = image_to_widget_pos(canvas=canvas, image_pos=bounds_center)
    qtbot.mouseMove(canvas, pos=pos)
    qtbot.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.waitUntil(lambda: not label_dialog.isVisible(), timeout=3000)

    edited = canvas.shapes[_SHAPE_INDEX]
    assert edited.id == shape.id
    assert edited.label == new_label
    assert canvas.selected_shapes == [edited]
    item = annotated_win._docks.label_list.find_item(shape_id=shape.id)
    assert item is not None
    assert item.text() == new_label
    assert has_unsaved_changes(annotated_win)

    mark_saved(annotated_win)
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_select_mask_shape_by_click(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    pause: bool,
) -> None:
    # Mask cells are indexed pixel-for-pixel from points[0]; clicking inside
    # the True region must land on a True cell to exercise the mask branch
    # of `_shape.is_hit_by_point`.
    mask_arr = np.zeros((40, 40), dtype=np.uint8)
    mask_arr[10:30, 10:30] = 1
    mask_b64 = _image_codec.img_arr_to_b64(img_arr=mask_arr)

    raw_image_path = data_path / "raw/2011_000003.jpg"
    img_b64 = base64.b64encode(raw_image_path.read_bytes()).decode("utf-8")
    with PIL.Image.open(raw_image_path) as image:
        image_width, image_height = image.size

    fixture_json = tmp_path / "mask_fixture.json"
    fixture_json.write_text(
        json.dumps(
            {
                "version": "6.0.0",
                "flags": {},
                "shapes": [
                    {
                        "label": "mask_shape",
                        "points": [[100.0, 100.0], [139.0, 139.0]],
                        "group_id": None,
                        "description": "",
                        "shape_type": "mask",
                        "flags": {},
                        "mask": mask_b64,
                    }
                ],
                "imagePath": raw_image_path.name,
                "imageData": img_b64,
                "imageHeight": image_height,
                "imageWidth": image_width,
            }
        )
    )

    win = main_win(
        file_or_dir=str(fixture_json),
        config_overrides={"with_image_data": True},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas

    qtbot.waitUntil(lambda: any(s.label == "mask_shape" for s in canvas.shapes))
    shape = next(s for s in canvas.shapes if s.label == "mask_shape")

    # True region in image coords: rows/cols 110..129 (mask[10:30,10:30] +
    # origin (100,100)). Click well inside that block.
    _click_to_select(qtbot=qtbot, canvas=canvas, image_pos=QPointF(120.0, 120.0))

    assert shape in canvas.selected_shapes

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_square_creation_resize_save_and_reopen(
    *,
    qtbot: QtBot,
    raw_win: MainWindow,
    main_win: MainWinFactory,
    tmp_path: Path,
    pause: bool,
) -> None:
    canvas = raw_win._canvas_widgets.canvas
    raw_win._switch_canvas_mode(edit=False, create_mode="rectangle")
    canvas.scale = 2.0
    canvas._view_offset = QPointF(7, -3)
    start = image_to_widget_pos(canvas=canvas, image_pos=QPointF(40, 40))
    end = image_to_widget_pos(canvas=canvas, image_pos=QPointF(100, 80))
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=start)
    canvas.mouseMoveEvent(
        QtGui.QMouseEvent(
            QtGui.QMouseEvent.Type.MouseMove,
            QPointF(end),
            QPointF(canvas.mapToGlobal(end)),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.ShiftModifier,
        )
    )
    submit_label_dialog(qtbot=qtbot, label_dialog=raw_win._label_dialog, label="square")
    qtbot.mouseClick(
        canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, pos=end
    )
    np.testing.assert_allclose(canvas.shapes[0].points, [(40, 40), (80, 80)])
    raw_win._switch_canvas_mode(edit=True, create_mode=None)
    start = image_to_widget_pos(canvas=canvas, image_pos=QPointF(80, 80))
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=start)
    drag_canvas(
        qtbot=qtbot,
        canvas=canvas,
        button=Qt.MouseButton.LeftButton,
        start=start,
        end=image_to_widget_pos(canvas=canvas, image_pos=QPointF(120, 100)),
        modifier=Qt.KeyboardModifier.ShiftModifier,
    )
    np.testing.assert_allclose(canvas.shapes[0].points, [(40, 40), (100, 100)])
    assert raw_win._actions.undo.isEnabled()
    raw_win._actions.undo.trigger()
    np.testing.assert_allclose(canvas.shapes[0].points, [(40, 40), (80, 80)])
    label_path = tmp_path / "square.json"
    assert raw_win.save_labels(label_path=str(label_path))
    saved = json.loads(label_path.read_text())
    assert saved["shapes"][0]["points"] == [[40, 40], [80, 80]]
    assert saved["shapes"][0]["label"] == "square"
    reopened = main_win(file_or_dir=label_path)
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=reopened)
    restored = reopened._canvas_widgets.canvas.shapes[0]
    np.testing.assert_allclose(restored.points, [(40, 40), (80, 80)])
    assert restored.label == "square"
    mark_saved(raw_win)
    raw_win.close()
    close_or_pause(qtbot=qtbot, widget=reopened, pause=pause)


def _drag_rectangle_corner_and_save(
    *,
    qtbot: QtBot,
    win: MainWindow,
    tmp_path: Path,
    corner: tuple[float, float],
    target: tuple[float, float],
    modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> list[list[float]]:
    canvas = win._canvas_widgets.canvas
    canvas.scale = 2.0
    (rectangle,) = (s for s in canvas.shapes if s.shape_type == "rectangle")
    np.testing.assert_array_equal(rectangle.points, [(245, 45), (355, 135)])
    start = image_to_widget_pos(canvas=canvas, image_pos=QPointF(*corner))
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=start)
    drag_canvas(
        qtbot=qtbot,
        canvas=canvas,
        button=Qt.MouseButton.LeftButton,
        start=start,
        end=image_to_widget_pos(canvas=canvas, image_pos=QPointF(*target)),
        modifier=modifier,
    )
    label_path = tmp_path / "saved.json"
    assert win.save_labels(label_path=str(label_path))
    (saved,) = (
        s
        for s in json.loads(label_path.read_text())["shapes"]
        if s["shape_type"] == "rectangle"
    )
    return saved["points"]


@pytest.mark.parametrize(
    ("corner", "target", "expected"),
    [
        pytest.param((245, 45), (260, 65), [[260, 65], [355, 135]], id="top-left"),
        pytest.param((355, 45), (370, 65), [[245, 65], [370, 135]], id="top-right"),
        pytest.param(
            (355, 135), (370, 155), [[245, 45], [370, 155]], id="bottom-right"
        ),
        pytest.param((245, 135), (260, 155), [[260, 45], [355, 155]], id="bottom-left"),
    ],
)
def test_drag_any_rectangle_corner_pins_the_opposite_corner(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    tmp_path: Path,
    pause: bool,
    corner: tuple[float, float],
    target: tuple[float, float],
    expected: list[list[float]],
) -> None:
    saved = _drag_rectangle_corner_and_save(
        qtbot=qtbot,
        win=annotated_win,
        tmp_path=tmp_path,
        corner=corner,
        target=target,
    )

    assert saved == expected
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_shift_drag_rectangle_corner_snaps_to_square_on_the_opposite_corner(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    saved = _drag_rectangle_corner_and_save(
        qtbot=qtbot,
        win=annotated_win,
        tmp_path=tmp_path,
        corner=(355, 45),
        target=(405, 15),
        modifier=Qt.KeyboardModifier.ShiftModifier,
    )

    assert saved == [[245, 15], [365, 135]]
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_drag_rectangle_corner_past_the_image_edge_stops_at_the_edge(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    saved = _drag_rectangle_corner_and_save(
        qtbot=qtbot,
        win=annotated_win,
        tmp_path=tmp_path,
        corner=(355, 45),
        target=(645, 25),
    )

    assert saved == [[245, 35], [500, 135]]
    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_press_ignores_a_vertex_hover_left_stale_by_a_zoom(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    shape = canvas.shapes[_SHAPE_INDEX]
    points_before = [(float(p[0]), float(p[1])) for p in shape.points]
    pos = _hover_then_zoom_off_every_shape(
        qtbot=qtbot, win=annotated_win, image_pos=QPointF(*points_before[0])
    )
    assert canvas._hover.vertex is not None
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=pos)
    qtbot.mouseMove(canvas, pos=pos + QPoint(30, 30))
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=pos + QPoint(30, 30))

    assert [(float(p[0]), float(p[1])) for p in shape.points] == points_before
    assert canvas.selected_shapes == []
