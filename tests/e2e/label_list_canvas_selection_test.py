from __future__ import annotations

from pathlib import Path
from typing import Final
from unittest.mock import Mock

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._core._document import document_revision
from labelme._core._shape import Shape
from labelme._core._shape import ShapeId
from labelme._widgets._canvas import Canvas

from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import click_canvas_fraction
from .conftest import draw_triangle
from .conftest import open_document
from .conftest import schedule_on_dialog
from .conftest import select_shape
from .conftest import show_window_and_wait_for_imagedata
from .conftest import submit_label_dialog


def _draw_polygon(
    *,
    qtbot: QtBot,
    win: MainWindow,
    canvas: Canvas,
    label: str,
) -> None:
    POLYGON_XY: Final = [
        (0.2, 0.2),
        (0.5, 0.2),
        (0.5, 0.5),
    ]
    win._switch_canvas_mode(edit=False, create_mode="polygon")

    for xy in POLYGON_XY:
        click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=xy)

    submit_label_dialog(qtbot=qtbot, label_dialog=win._label_dialog, label=label)
    click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=POLYGON_XY[0])

    def _assert_shape_created() -> None:
        assert any(s.label == label for s in canvas.shapes)

    qtbot.waitUntil(_assert_shape_created, timeout=3000)


def test_draw_shape_appears_in_label_list(
    *,
    qtbot: QtBot,
    raw_win: MainWindow,
    pause: bool,
) -> None:
    win = raw_win
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list

    count_before = len(label_list)
    label = "test_shape"
    _draw_polygon(qtbot=qtbot, win=win, canvas=canvas, label=label)

    assert len(label_list) == count_before + 1
    labels_by_id: dict[ShapeId | None, str | None] = {
        s.id: s.label for s in canvas.shapes
    }
    shape_labels = [labels_by_id.get(item.shape_id()) for item in label_list]
    assert label in shape_labels

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_click_label_list_entry_selects_canvas_shape(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list

    assert len(canvas.shapes) > 0
    assert len(label_list) == len(canvas.shapes)

    canvas.deselect_shape()
    qtbot.waitUntil(lambda: not canvas.selected_shapes)

    first_item = label_list[0]
    expected_id = first_item.shape_id()
    assert expected_id is not None

    label_list.select_item(item=first_item)
    qtbot.waitUntil(lambda: expected_id in [s.id for s in canvas.selected_shapes])

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_click_canvas_shape_selects_label_list_entry(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list

    assert len(canvas.shapes) > 0

    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)

    selected_canvas_shape = canvas.selected_shapes[0]
    selected_list_items = label_list.selected_items()

    assert len(selected_list_items) == 1
    assert selected_list_items[0].shape_id() == selected_canvas_shape.id

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_rename_via_label_dialog_updates_shape_and_list(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list

    assert len(canvas.shapes) > 0

    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)

    first_item = label_list[0]
    first_shape = canvas.shapes[0]
    assert first_item.shape_id() == first_shape.id
    assert first_shape.label is not None
    new_label = f"{first_shape.label}_renamed"

    submit_label_dialog(qtbot=qtbot, label_dialog=win._label_dialog, label=new_label)
    label_list.item_double_clicked.emit(first_item)

    def _assert_renamed() -> None:
        item = label_list[0]
        shape = next(s for s in canvas.shapes if s.id == item.shape_id())
        assert shape.label == new_label
        assert new_label in item.text()

    qtbot.waitUntil(_assert_renamed, timeout=3000)

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_delete_shape_removes_label_list_entry(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    pause: bool,
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list

    count_before = len(label_list)
    assert count_before > 0

    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)

    monkeypatch.setattr(win, "_confirm_deletion", lambda *_args, **_kwargs: True)
    win.delete_selected_shapes()
    qtbot.waitUntil(lambda: len(label_list) == count_before - 1)
    assert len(canvas.shapes) == count_before - 1

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.fixture()
def annotated_with_labels(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    request: pytest.FixtureRequest,
) -> MainWindow:
    config_overrides = getattr(request, "param", None)
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        config_overrides=config_overrides,
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    return win


def test_edit_label_cancel_keeps_labels(
    *,
    qtbot: QtBot,
    annotated_with_labels: MainWindow,
    pause: bool,
) -> None:
    win = annotated_with_labels
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    label_dialog = win._label_dialog
    original_labels = [s.label for s in canvas.shapes]

    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    schedule_on_dialog(
        label_dialog=label_dialog,
        action=lambda: qtbot.keyClick(label_dialog, Qt.Key.Key_Escape),
    )
    label_list.item_double_clicked.emit(label_list[0])
    qtbot.waitUntil(lambda: not label_dialog.isVisible(), timeout=3000)

    assert [s.label for s in canvas.shapes] == original_labels

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.parametrize(
    "annotated_with_labels",
    [{"validate_label": "exact", "labels": ["dog"]}],
    indirect=True,
)
def test_edit_label_invalid_label_keeps_labels_and_shows_error(
    *,
    qtbot: QtBot,
    annotated_with_labels: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    pause: bool,
) -> None:
    win = annotated_with_labels
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    label_dialog = win._label_dialog
    original_labels = [s.label for s in canvas.shapes]

    error_shown: list[bool] = []
    monkeypatch.setattr(
        QMessageBox,
        "critical",
        lambda *_args, **_kwargs: error_shown.append(True)
        or QMessageBox.StandardButton.Ok,
    )

    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)

    def submit_unknown_label() -> None:
        label_dialog.edit.clear()
        qtbot.keyClicks(label_dialog.edit, "tiger")
        qtbot.keyClick(label_dialog.edit, Qt.Key.Key_Enter)

    schedule_on_dialog(label_dialog=label_dialog, action=submit_unknown_label)
    label_list.item_double_clicked.emit(label_list[0])
    qtbot.waitUntil(lambda: not label_dialog.isVisible(), timeout=3000)

    assert [s.label for s in canvas.shapes] == original_labels
    assert error_shown

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_cancel_mixed_label_edit_keeps_next_shape_prefill_blank(
    *,
    qtbot: QtBot,
    annotated_with_labels: MainWindow,
    pause: bool,
) -> None:
    # Mismatched labels make `_edit_label` disable the text field while the
    # dialog is open. Pin the assumption so a fixture-data shuffle fails
    # loudly instead of silently dodging the disable branch.
    win = annotated_with_labels
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    label_dialog = win._label_dialog
    original_labels = [s.label for s in canvas.shapes]
    assert original_labels[0] != original_labels[3], (
        "Test fixture expects mismatched labels at indices 0 and 3"
    )

    label_list.clearSelection()
    label_list.select_item(item=label_list[0])
    label_list.select_item(item=label_list[3])

    edit_disabled_during_popup: list[bool] = []

    def capture_disabled_then_cancel() -> None:
        edit_disabled_during_popup.append(not label_dialog.edit.isEnabled())
        qtbot.keyClick(label_dialog, Qt.Key.Key_Escape)

    schedule_on_dialog(label_dialog=label_dialog, action=capture_disabled_then_cancel)
    label_list.item_double_clicked.emit(label_list[0])
    qtbot.waitUntil(lambda: not label_dialog.isVisible(), timeout=3000)

    next_prefill: list[str] = []

    def capture_prefill_then_cancel() -> None:
        next_prefill.append(label_dialog.edit.text())
        qtbot.keyClick(label_dialog, Qt.Key.Key_Escape)

    schedule_on_dialog(label_dialog=label_dialog, action=capture_prefill_then_cancel)
    draw_triangle(
        qtbot=qtbot,
        win=win,
        vertices=((0.2, 0.2), (0.5, 0.2), (0.5, 0.5)),
    )
    qtbot.keyPress(canvas, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: bool(next_prefill), timeout=3000)

    assert [s.label for s in canvas.shapes] == original_labels
    assert edit_disabled_during_popup == [True]
    assert next_prefill == [""]

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.parametrize(
    "annotated_with_labels",
    [{"validate_label": "exact", "labels": ["dog"]}],
    indirect=True,
)
def test_edit_label_multi_shape_mismatch_skips_label_validation(
    *,
    qtbot: QtBot,
    annotated_with_labels: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    pause: bool,
) -> None:
    # With the label locked there is nothing to validate; accepting the dialog
    # must apply the shared fields instead of rejecting the blank label.
    win = annotated_with_labels
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    label_dialog = win._label_dialog
    original_labels = [s.label for s in canvas.shapes]
    assert original_labels[0] != original_labels[3]

    error_shown: list[bool] = []
    monkeypatch.setattr(
        QMessageBox,
        "critical",
        lambda *_args, **_kwargs: error_shown.append(True)
        or QMessageBox.StandardButton.Ok,
    )

    label_list.clearSelection()
    label_list.select_item(item=label_list[0])
    label_list.select_item(item=label_list[3])

    def set_group_id_then_accept() -> None:
        qtbot.keyClicks(label_dialog.edit_group_id, "7")
        qtbot.keyClick(label_dialog.edit_group_id, Qt.Key.Key_Enter)

    schedule_on_dialog(label_dialog=label_dialog, action=set_group_id_then_accept)
    label_list.item_double_clicked.emit(label_list[0])
    qtbot.waitUntil(lambda: not label_dialog.isVisible(), timeout=3000)

    assert not error_shown
    assert [s.label for s in canvas.shapes] == original_labels
    assert canvas.shapes[0].group_id == 7
    assert canvas.shapes[3].group_id == 7

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_open_different_file_repopulates_label_list(
    *,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
    pause: bool,
) -> None:
    win = main_win(file_or_dir=str(data_path / "annotated"))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list

    shapes_first = len(canvas.shapes)
    assert shapes_first > 0
    assert len(label_list) == shapes_first

    image_path_before = open_document(win).image_path
    win._open_next_image()

    def _assert_next_image_loaded() -> None:
        assert open_document(win).image_path != image_path_before

    qtbot.waitUntil(_assert_next_image_loaded, timeout=5000)

    def _assert_label_list_repopulated() -> None:
        assert len(label_list) == len(canvas.shapes)

    qtbot.waitUntil(_assert_label_list_repopulated, timeout=3000)

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_edit_label_accepted_unchanged_changes_nothing(
    *, qtbot: QtBot, annotated_with_labels: MainWindow
) -> None:
    win = annotated_with_labels
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    label_dialog = win._label_dialog
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    revision = document_revision(document=open_document(win))

    schedule_on_dialog(
        label_dialog=label_dialog,
        action=lambda: qtbot.keyClick(label_dialog, Qt.Key.Key_Return),
    )
    label_list.item_double_clicked.emit(label_list[0])
    qtbot.waitUntil(lambda: not label_dialog.isVisible(), timeout=3000)

    assert document_revision(document=open_document(win)) == revision
    assert not win._actions.undo.isEnabled()


def test_edit_label_records_the_new_label_and_repaints(
    *,
    qtbot: QtBot,
    annotated_with_labels: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = annotated_with_labels
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    label_dialog = win._label_dialog
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)

    def rename() -> None:
        label_dialog.edit.setText("zebra")
        # Count only the repaint the edit itself asks for.
        monkeypatch.setattr(canvas, "update", update)
        qtbot.keyClick(label_dialog, Qt.Key.Key_Return)

    update = Mock()
    schedule_on_dialog(label_dialog=label_dialog, action=rename)
    label_list.item_double_clicked.emit(label_list[0])
    qtbot.waitUntil(lambda: not label_dialog.isVisible(), timeout=3000)

    assert canvas.shapes[0].label == "zebra"
    assert "zebra" in label_dialog.label_history
    update.assert_called()


@pytest.mark.parametrize("fit_selection", [False, True])
def test_deleting_from_a_selection_keeps_the_label_list_scroll(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    fit_selection: bool,
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    scroll_bar = label_list.verticalScrollBar()
    win._commit_shapes(
        shapes=[
            *canvas.shapes,
            *(
                Shape(
                    label=f"extra{i}",
                    shape_type="rectangle",
                    points=np.array([[i, 0], [i + 5, 5]], dtype=float),
                )
                for i in range(60)
            ),
        ]
    )
    deleted_id, kept_id = canvas.shapes[0].id, canvas.shapes[-1].id
    canvas.select_shapes(shapes=[canvas.shapes[-1]])
    win._actions.lock.trigger()
    win.set_fit_selection_mode(fit_selection)
    canvas.select_shapes(
        shapes=[s for s in canvas.shapes if s.id in (kept_id, deleted_id)]
    )
    qtbot.waitUntil(lambda: scroll_bar.maximum() > 1)
    scroll_bar.setValue(1)
    monkeypatch.setattr(win, "_confirm_deletion", lambda *_args, **_kwargs: True)

    win._actions.delete.trigger()

    assert [s.id for s in canvas.selected_shapes] == [kept_id]
    assert [item.text() for item in label_list.selected_items()] == ["extra59"]
    assert win._actions.copy.isEnabled()
    assert not win._actions.edit.isEnabled()
    assert scroll_bar.value() == 1


def test_clicking_a_canvas_shape_scrolls_the_label_list_to_its_row(
    *, qtbot: QtBot, annotated_win: MainWindow
) -> None:
    win = annotated_win
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    scroll_bar = label_list.verticalScrollBar()
    win._commit_shapes(
        shapes=[
            *canvas.shapes,
            *(
                Shape(
                    label=f"extra{i}",
                    shape_type="rectangle",
                    points=np.array([[0, 0], [20, 20]], dtype=float),
                )
                for i in range(60)
            ),
        ]
    )
    canvas.deselect_shape()
    qtbot.waitUntil(lambda: scroll_bar.maximum() > 1)
    scroll_bar.setValue(0)

    select_shape(qtbot=qtbot, canvas=canvas, shape_index=len(canvas.shapes) - 1)

    [item] = label_list.selected_items()
    assert item.text() == "extra59"
    row = label_list.visualRect(label_list._model.indexFromItem(item))
    assert label_list.viewport().rect().contains(row)
