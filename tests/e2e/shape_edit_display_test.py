from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Final

import numpy as np
import pytest
from PySide6.QtCore import QMimeData
from PySide6.QtCore import QPoint
from PySide6.QtCore import QPointF
from PySide6.QtCore import Qt
from PySide6.QtGui import QDropEvent
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._core import _document
from labelme._core._shape import Shape

from .conftest import MainWinFactory
from .conftest import assert_screen_shows_document
from .conftest import click_canvas_fraction
from .conftest import drag_canvas
from .conftest import draw_and_commit_polygon
from .conftest import hover_widget_pos
from .conftest import image_to_widget_pos
from .conftest import move_held_mouse
from .conftest import nudge_shape_right
from .conftest import open_document
from .conftest import select_shape
from .conftest import show_window_and_wait_for_imagedata
from .conftest import submit_label_dialog

_LABELS: Final = [
    "amber_kite",
    "blue_block",
    "green_hexagon",
    "red_triangle",
    "purple_diamond",
]
_LEFT: Final = Qt.MouseButton.LeftButton


def _document_shapes(*, win: MainWindow) -> tuple[Shape, ...]:
    return _document.annotation(document=open_document(win)).shapes


def _click_row(
    *,
    qtbot: QtBot,
    win: MainWindow,
    row: int,
    modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> None:
    label_list = win._docks.label_list
    pos = label_list.visualRect(label_list.model().index(row, 0)).center()
    qtbot.mouseClick(label_list.viewport(), _LEFT, modifier, pos=pos)


def _selected_rows(*, win: MainWindow) -> list[int]:
    return sorted(index.row() for index in win._docks.label_list.selectedIndexes())


def _draw(*, qtbot: QtBot, win: MainWindow) -> None:
    draw_and_commit_polygon(
        qtbot=qtbot,
        win=win,
        label="cat",
        vertices=((0.7, 0.1), (0.9, 0.1), (0.9, 0.3)),
    )


def _move(*, qtbot: QtBot, win: MainWindow) -> None:
    qtbot.keyClick(win._canvas_widgets.canvas, Qt.Key.Key_Right)


def _edit_label(*, qtbot: QtBot, win: MainWindow) -> None:
    submit_label_dialog(qtbot=qtbot, label_dialog=win._label_dialog, label="cat")
    win._actions.edit.trigger()


def _delete(*, qtbot: QtBot, win: MainWindow) -> None:
    del qtbot
    win._actions.delete.trigger()


def _drop_below_last_row(*, qtbot: QtBot, win: MainWindow) -> None:
    del qtbot
    label_list = win._docks.label_list
    label_list.dropEvent(
        QDropEvent(
            QPointF(5, label_list.viewport().height() + 50),
            Qt.DropAction.MoveAction,
            QMimeData(),
            _LEFT,
            Qt.KeyboardModifier.NoModifier,
        )
    )


def _lock(*, qtbot: QtBot, win: MainWindow) -> None:
    del qtbot
    win._actions.lock.trigger()


def _paste(*, qtbot: QtBot, win: MainWindow) -> None:
    del qtbot
    win._actions.copy.trigger()
    win._actions.paste.trigger()


def _duplicate(*, qtbot: QtBot, win: MainWindow) -> None:
    del qtbot
    win._actions.duplicate.trigger()


def _convert(*, qtbot: QtBot, win: MainWindow) -> None:
    del qtbot
    win._actions.convert["rectangle"].trigger()


def _merge_with_a_duplicate(*, qtbot: QtBot, win: MainWindow) -> None:
    win._actions.duplicate.trigger()
    _click_row(
        qtbot=qtbot, win=win, row=0, modifier=Qt.KeyboardModifier.ControlModifier
    )
    win._actions.convert["mask"].trigger()
    win._actions.merge.trigger()


@pytest.mark.parametrize(
    ("edit", "labels", "selected_rows"),
    [
        pytest.param(_draw, [*_LABELS, "cat"], [], id="draw"),
        pytest.param(_move, _LABELS, [0], id="move"),
        pytest.param(_edit_label, ["cat", *_LABELS[1:]], [0], id="edit-label"),
        pytest.param(_delete, _LABELS[1:], [], id="delete"),
        pytest.param(
            _drop_below_last_row, [*_LABELS[1:], _LABELS[0]], [], id="reorder"
        ),
        pytest.param(_lock, _LABELS, [0], id="lock"),
        pytest.param(_paste, [*_LABELS, _LABELS[0]], [5], id="paste"),
        pytest.param(_duplicate, [*_LABELS, _LABELS[0]], [5], id="duplicate"),
        pytest.param(_convert, _LABELS, [0], id="convert"),
        pytest.param(
            _merge_with_a_duplicate, [*_LABELS[1:], _LABELS[0]], [4], id="merge"
        ),
    ],
)
def test_screen_shows_the_document_after_an_edit_and_its_undo(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    edit: Callable[..., None],
    labels: list[str],
    selected_rows: list[int],
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    win._docks.label_list[1].setCheckState(Qt.CheckState.Unchecked)
    hidden = canvas.shapes[1]
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)

    edit(qtbot=qtbot, win=win)

    assert win._actions.undo.isEnabled()
    assert [s.label for s in _document_shapes(win=win)] == labels
    assert_screen_shows_document(win)
    assert _selected_rows(win=win) == selected_rows
    assert [s.id for s in canvas.shapes if not canvas._is_visible(shape=s)] == [
        hidden.id
    ]

    while win._actions.undo.isEnabled():
        win._actions.undo.trigger()
        assert_screen_shows_document(win)
        assert _selected_rows(win=win) == []
        assert [s.id for s in canvas.shapes if not canvas._is_visible(shape=s)] == [
            hidden.id
        ]

    assert [s.label for s in _document_shapes(win=win)] == _LABELS


def _enabled_selection_actions(*, win: MainWindow) -> list[bool]:
    actions = win._actions
    return [
        action.isEnabled()
        for action in (
            actions.edit,
            actions.copy,
            actions.duplicate,
            actions.delete,
            actions.lock,
        )
    ]


@pytest.mark.parametrize("shape_index", [0, 1])
def test_undo_disables_the_selection_actions(
    *, qtbot: QtBot, annotated_win: MainWindow, shape_index: int
) -> None:
    win = annotated_win
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=shape_index)
    assert _enabled_selection_actions(win=win) == [True] * 5

    win._actions.undo.trigger()

    assert win._canvas_widgets.canvas.selected_shapes == []
    assert _enabled_selection_actions(win=win) == [False] * 5


@pytest.mark.parametrize("command", ["undo", "lock"])
def test_delete_selected_point_forgets_the_vertex_under_a_still_pointer(
    *, qtbot: QtBot, annotated_win: MainWindow, command: str
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    delete_point = next(
        action
        for action in canvas.shape_context_menu.actions()
        if action.text() == win.tr("Delete Selected Point")
    )
    vertex = image_to_widget_pos(
        canvas=canvas, image_pos=QPointF(*canvas.shapes[0].points[0])
    )
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=vertex)
    drag_canvas(
        qtbot=qtbot,
        canvas=canvas,
        button=_LEFT,
        start=vertex,
        end=vertex + QPoint(8, 6),
    )
    qtbot.keyClick(canvas, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    assert delete_point.isEnabled()

    getattr(win._actions, command).trigger()

    assert not delete_point.isEnabled()
    n_points = len(canvas.shapes[0].points)
    delete_point.trigger()
    assert len(_document_shapes(win=win)[0].points) == n_points
    assert_screen_shows_document(win)


def _draw_two_points(*, qtbot: QtBot, win: MainWindow) -> None:
    canvas = win._canvas_widgets.canvas
    win._actions.create_mode.trigger()
    for xy in ((0.7, 0.1), (0.9, 0.1)):
        click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=xy)
    assert canvas.is_drawing


def test_editing_a_label_mid_draw_keeps_the_unfinished_shape(
    *, qtbot: QtBot, annotated_win: MainWindow
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    _draw_two_points(qtbot=qtbot, win=win)

    _click_row(qtbot=qtbot, win=win, row=0)
    _edit_label(qtbot=qtbot, win=win)

    assert [s.label for s in _document_shapes(win=win)] == ["cat", *_LABELS[1:]]
    assert_screen_shows_document(win)
    assert canvas.is_drawing
    click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=(0.9, 0.3))
    submit_label_dialog(qtbot=qtbot, label_dialog=win._label_dialog, label="dog")
    qtbot.keyClick(canvas, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: len(_document_shapes(win=win)) == 6)
    assert len(_document_shapes(win=win)[-1].points) == 3
    assert_screen_shows_document(win)


def test_reordering_the_shape_list_mid_draw_discards_the_unfinished_shape(
    *, qtbot: QtBot, annotated_win: MainWindow
) -> None:
    win = annotated_win
    _draw_two_points(qtbot=qtbot, win=win)

    _click_row(qtbot=qtbot, win=win, row=0)
    _drop_below_last_row(qtbot=qtbot, win=win)

    assert not win._canvas_widgets.canvas.is_drawing
    assert [s.label for s in _document_shapes(win=win)] == [*_LABELS[1:], _LABELS[0]]
    assert_screen_shows_document(win)


@pytest.fixture()
def deletable_win(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> MainWindow:
    win = main_win(file_or_dir=data_path / "annotated/2011_000003.json")
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    monkeypatch.setattr(win, "_confirm_deletion", lambda **_kwargs: True)
    return win


def test_delete_file_empties_the_screen_and_the_selection(
    *, qtbot: QtBot, deletable_win: MainWindow
) -> None:
    win = deletable_win
    select_shape(qtbot=qtbot, canvas=win._canvas_widgets.canvas, shape_index=1)

    win._actions.delete_file.trigger()

    assert _document_shapes(win=win) == ()
    assert_screen_shows_document(win)
    assert _enabled_selection_actions(win=win) == [False] * 5


def test_delete_file_mid_draw_discards_the_unfinished_shape(
    *, qtbot: QtBot, deletable_win: MainWindow
) -> None:
    win = deletable_win
    _draw_two_points(qtbot=qtbot, win=win)

    win._actions.delete_file.trigger()

    assert not win._canvas_widgets.canvas.is_drawing
    assert _document_shapes(win=win) == ()
    assert_screen_shows_document(win)


@pytest.mark.parametrize("command", ["lock", "duplicate"])
def test_down_key_starts_from_the_first_row_after_a_command(
    *, qtbot: QtBot, annotated_win: MainWindow, command: str
) -> None:
    win = annotated_win
    label_list = win._docks.label_list
    label_list.setFocus()
    _click_row(qtbot=qtbot, win=win, row=2)

    getattr(win._actions, command).trigger()
    qtbot.keyClick(label_list, Qt.Key.Key_Down)

    assert _selected_rows(win=win) == [0]


def _start_drag(*, qtbot: QtBot, win: MainWindow) -> QPoint:
    canvas = win._canvas_widgets.canvas
    points = canvas.shapes[0].points
    start = image_to_widget_pos(canvas=canvas, image_pos=QPointF(*points.mean(axis=0)))
    end = start + QPoint(30, 20)
    qtbot.mousePress(canvas, _LEFT, pos=start)
    move_held_mouse(canvas=canvas, button=_LEFT, pos=end)
    assert not np.array_equal(canvas.shapes[0].points, points)
    return end


@pytest.mark.parametrize(
    ("command", "n_shapes"),
    [("paste", 6), ("duplicate", 6), ("lock", 5), ("delete", 4)],
)
def test_a_command_mid_drag_is_one_undo_step_with_the_drag(
    *, qtbot: QtBot, annotated_win: MainWindow, command: str, n_shapes: int
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    win._actions.copy.trigger()
    loaded = canvas.shapes[0]
    end = _start_drag(qtbot=qtbot, win=win)

    getattr(win._actions, command).trigger()
    qtbot.mouseRelease(canvas, _LEFT, pos=end)

    assert len(_document_shapes(win=win)) == n_shapes
    assert _document_shapes(win=win)[0].locked == (command == "lock")
    assert_screen_shows_document(win)

    win._actions.undo.trigger()

    assert not win._actions.undo.isEnabled()
    assert [s.label for s in _document_shapes(win=win)] == _LABELS
    np.testing.assert_array_equal(_document_shapes(win=win)[0].points, loaded.points)
    assert not _document_shapes(win=win)[0].locked
    assert_screen_shows_document(win)


def test_undo_mid_drag_discards_the_drag_and_undoes_the_previous_edit(
    *, qtbot: QtBot, annotated_win: MainWindow
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    loaded = [s.points.tolist() for s in canvas.shapes]
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=1)
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    end = _start_drag(qtbot=qtbot, win=win)

    win._actions.undo.trigger()
    qtbot.mouseRelease(canvas, _LEFT, pos=end)

    assert [s.points.tolist() for s in _document_shapes(win=win)] == loaded
    assert not win._actions.undo.isEnabled()
    assert_screen_shows_document(win)


def test_added_point_survives_a_row_click_and_a_nudge(
    *, qtbot: QtBot, annotated_win: MainWindow
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    points = canvas.shapes[0].points
    edge = image_to_widget_pos(
        canvas=canvas, image_pos=QPointF(*points[:2].mean(axis=0))
    )
    hover_widget_pos(qtbot=qtbot, canvas=canvas, pos=edge)
    win._actions.add_point_to_edge.trigger()

    _click_row(qtbot=qtbot, win=win, row=0)
    qtbot.keyClick(canvas, Qt.Key.Key_Right)

    assert len(_document_shapes(win=win)[0].points) == len(points) + 1
    assert_screen_shows_document(win)


def test_keep_previous_carries_a_shape_from_mid_drag(
    *, main_win: MainWinFactory, qtbot: QtBot, data_path: Path
) -> None:
    (data_path / "annotated/2011_000006.json").unlink()
    win = main_win(
        file_or_dir=data_path / "annotated",
        config_overrides={"keep_prev": True, "auto_save": True},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    end = _start_drag(qtbot=qtbot, win=win)
    dragged = [s.points.tolist() for s in canvas.shapes]

    win._actions.open_next_img.trigger()
    qtbot.mouseRelease(canvas, _LEFT, pos=end)

    assert open_document(win).image_path.endswith("2011_000006.jpg")
    assert [s.points.tolist() for s in _document_shapes(win=win)] == dragged
    assert_screen_shows_document(win)
