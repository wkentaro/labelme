from __future__ import annotations

import base64
import json
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QMimeData
from PySide6.QtCore import QPoint
from PySide6.QtCore import QPointF
from PySide6.QtCore import Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QDialog
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._core import _image_codec
from labelme._core._shape import Shape
from labelme._widgets import ConversionDetailDialog

from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import answer_unsaved_changes_prompt
from .conftest import has_unsaved_changes
from .conftest import image_to_widget_pos
from .conftest import move_held_mouse
from .conftest import nudge_shape_right
from .conftest import select_shape
from .conftest import show_window_and_wait_for_imagedata


def test_toggle_all_shapes(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    label_list = annotated_win._docks.label_list

    assert len(canvas.shapes) == 5
    for shape in canvas.shapes:
        assert canvas._is_visible(shape=shape)

    annotated_win.toggle_shape_visibility(value=False)

    for item in label_list:
        assert item.checkState() == Qt.CheckState.Unchecked
    for shape in canvas.shapes:
        assert not canvas._is_visible(shape=shape)

    annotated_win.toggle_shape_visibility(value=True)

    for item in label_list:
        assert item.checkState() == Qt.CheckState.Checked
    for shape in canvas.shapes:
        assert canvas._is_visible(shape=shape)

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_toggle_all_shapes_flips_a_selected_group_once(
    *, annotated_win: MainWindow
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    label_list = annotated_win._docks.label_list
    for i in (0, 1):
        label_list.select_item(item=label_list[i])
    repainted_rows: list[int] = []
    label_list._model.dataChanged.connect(
        lambda top_left, *_: repainted_rows.append(top_left.row())
    )

    annotated_win.toggle_shape_visibility(value=None)

    assert not any(canvas._is_visible(shape=shape) for shape in canvas.shapes)
    assert all(item.checkState() == Qt.CheckState.Unchecked for item in label_list)
    # The view repaints a checkbox only when the model reports the change.
    assert sorted(repainted_rows) == list(range(len(label_list)))


def test_toggle_individual_shape(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    label_list = annotated_win._docks.label_list

    assert len(canvas.shapes) == 5

    first_item = label_list[0]
    first_shape = next(s for s in canvas.shapes if s.id == first_item.shape_id())
    assert canvas._is_visible(shape=first_shape)

    first_item.setCheckState(Qt.CheckState.Unchecked)
    assert not canvas._is_visible(shape=first_shape)

    first_item.setCheckState(Qt.CheckState.Checked)
    assert canvas._is_visible(shape=first_shape)

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_visibility_preserved_when_undoing_unrelated_edit(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    label_list = annotated_win._docks.label_list

    assert len(canvas.shapes) == 5

    hidden_index = 1
    label_list[hidden_index].setCheckState(Qt.CheckState.Unchecked)
    assert not canvas._is_visible(shape=canvas.shapes[hidden_index])

    nudge_shape_right(qtbot=qtbot, win=annotated_win, shape_index=0)

    annotated_win.undo_shape_edit()

    assert len(canvas.shapes) == 5
    for i, shape in enumerate(canvas.shapes):
        expected_visible = i != hidden_index
        assert canvas._is_visible(shape=shape) is expected_visible
        expected_state = (
            Qt.CheckState.Checked if expected_visible else Qt.CheckState.Unchecked
        )
        assert label_list[i].checkState() == expected_state

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_hiding_a_shape_is_not_an_undo_step(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    label_list = annotated_win._docks.label_list

    assert len(canvas.shapes) == 5
    hidden_index = 1

    label_list[hidden_index].setCheckState(Qt.CheckState.Unchecked)
    assert not canvas._is_visible(shape=canvas.shapes[hidden_index])
    assert not annotated_win._actions.undo.isEnabled()

    annotated_win.undo_shape_edit()

    assert len(canvas.shapes) == 5
    assert not canvas._is_visible(shape=canvas.shapes[hidden_index])
    assert label_list[hidden_index].checkState() == Qt.CheckState.Unchecked

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_hiding_a_shape_leaves_the_image_clean(
    *,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        config_overrides={"auto_save": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    win._docks.label_list[1].setCheckState(Qt.CheckState.Unchecked)

    canvas = win._canvas_widgets.canvas
    assert not canvas._is_visible(shape=canvas.shapes[1])
    assert not has_unsaved_changes(win)


def test_undo_after_an_edit_and_a_hide_undoes_the_edit(
    *,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        config_overrides={"auto_save": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    loaded_points = canvas.shapes[0].points.copy()
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=0)
    label_list[1].setCheckState(Qt.CheckState.Unchecked)
    assert not canvas._is_visible(shape=canvas.shapes[1])

    win._actions.undo.trigger()

    assert label_list[1].checkState() == Qt.CheckState.Unchecked
    assert not canvas._is_visible(shape=canvas.shapes[1])
    assert np.array_equal(canvas.shapes[0].points, loaded_points)
    assert not has_unsaved_changes(win)


def _visibility(*, win: MainWindow) -> list[bool]:
    canvas = win._canvas_widgets.canvas
    return [canvas._is_visible(shape=shape) for shape in canvas.shapes]


def test_undo_keeps_a_shape_hidden_after_its_own_edit(
    *,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        config_overrides={"auto_save": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=0)
    win._docks.label_list[0].setCheckState(Qt.CheckState.Unchecked)
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=1)
    hidden = _visibility(win=win)
    assert hidden[:2] == [False, True]

    win._actions.undo.trigger()
    win._actions.undo.trigger()

    assert _visibility(win=win) == hidden
    assert win._docks.label_list[0].checkState() == Qt.CheckState.Unchecked


def test_undo_keeps_each_duplicate_its_own_visibility(
    *,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        config_overrides={"auto_save": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )
    canvas = win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    win._actions.duplicate.trigger()
    copy_index = len(canvas.shapes) - 1
    win._docks.label_list[copy_index].setCheckState(Qt.CheckState.Unchecked)
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=1)
    hidden = _visibility(win=win)
    assert hidden[0] is True
    assert hidden[copy_index] is False

    win._actions.undo.trigger()

    assert _visibility(win=win) == hidden


def test_undo_after_a_reorder_keeps_the_hidden_shape_hidden(
    *, annotated_win: MainWindow
) -> None:
    label_list = annotated_win._docks.label_list
    label_list[1].setCheckState(Qt.CheckState.Unchecked)
    hidden = _visibility(win=annotated_win)
    label_list.select_item(item=label_list[0])
    label_list.dropEvent(
        QDropEvent(
            QPointF(5, label_list.viewport().height() + 50),
            Qt.DropAction.MoveAction,
            QMimeData(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    assert _visibility(win=annotated_win) == hidden[1:] + hidden[:1]

    annotated_win._actions.undo.trigger()

    assert _visibility(win=annotated_win) == hidden
    assert label_list[1].checkState() == Qt.CheckState.Unchecked


def _mask_shape(*, xmin: int, ymin: int, size: int) -> dict[str, object]:
    return {
        "label": "cat",
        "points": [[xmin, ymin], [xmin + size - 1, ymin + size - 1]],
        "group_id": None,
        "description": "",
        "shape_type": "mask",
        "flags": {},
        "mask": _image_codec.img_arr_to_b64(
            img_arr=np.ones((size, size), dtype=np.uint8)
        ),
    }


def _open_masks(
    *,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> MainWindow:
    raw_image_path = data_path / "raw/2011_000003.jpg"
    annotation_path = tmp_path / "masks.json"
    annotation_path.write_text(
        json.dumps(
            {
                "version": "6.0.0",
                "flags": {},
                "shapes": [
                    _mask_shape(xmin=100, ymin=100, size=40),
                    _mask_shape(xmin=120, ymin=120, size=40),
                    _mask_shape(xmin=300, ymin=200, size=40),
                ],
                "imagePath": raw_image_path.name,
                "imageData": base64.b64encode(raw_image_path.read_bytes()).decode(),
                "imageHeight": 338,
                "imageWidth": 500,
            }
        )
    )
    win = main_win(
        file_or_dir=str(annotation_path), config_overrides={"auto_save": False}
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )
    return win


def test_undo_after_a_merge_keeps_an_unrelated_shape_hidden(
    *,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = _open_masks(
        qtbot=qtbot,
        main_win=main_win,
        data_path=data_path,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
    canvas = win._canvas_widgets.canvas
    win._docks.label_list[2].setCheckState(Qt.CheckState.Unchecked)
    canvas.select_shapes(shapes=canvas.shapes[:2])
    win._actions.merge.trigger()
    assert len(canvas.shapes) == 2

    win._actions.undo.trigger()

    assert _visibility(win=win) == [True, True, False]
    assert win._docks.label_list[2].checkState() == Qt.CheckState.Unchecked


def test_undo_after_merging_hidden_shapes_keeps_them_hidden(
    *,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = _open_masks(
        qtbot=qtbot,
        main_win=main_win,
        data_path=data_path,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    for i in (0, 1):
        label_list.select_item(item=label_list[i])
    label_list[0].setCheckState(Qt.CheckState.Unchecked)
    assert _visibility(win=win) == [False, False, True]
    canvas.select_shapes(shapes=canvas.shapes[:2])
    win._actions.merge.trigger()
    assert _visibility(win=win) == [True, True]

    win._actions.undo.trigger()

    assert _visibility(win=win) == [False, False, True]
    assert [item.checkState() for item in label_list] == [
        Qt.CheckState.Unchecked,
        Qt.CheckState.Unchecked,
        Qt.CheckState.Checked,
    ]


def test_undo_after_deleting_one_of_two_identical_shapes_keeps_the_other_hidden(
    *,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        config_overrides={"auto_save": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )
    canvas = win._canvas_widgets.canvas
    last = len(canvas.shapes) - 1
    canvas.select_shapes(shapes=[canvas.shapes[last]])
    win._actions.duplicate.trigger()
    copy_index = last + 1
    assert np.array_equal(canvas.shapes[copy_index].points, canvas.shapes[last].points)
    win._docks.label_list[copy_index].setCheckState(Qt.CheckState.Unchecked)
    hidden = _visibility(win=win)
    canvas.select_shapes(shapes=[canvas.shapes[last]])
    win._actions.delete.trigger()
    assert len(canvas.shapes) == last + 1

    win._actions.undo.trigger()

    assert _visibility(win=win) == hidden
    assert win._docks.label_list[copy_index].checkState() == Qt.CheckState.Unchecked


def test_undo_after_swapping_two_identical_shapes_undoes_the_swap(
    *,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        config_overrides={"auto_save": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    last = len(canvas.shapes) - 1
    canvas.select_shapes(shapes=[canvas.shapes[last]])
    win._actions.duplicate.trigger()
    copy_index = last + 1
    label_list[copy_index].setCheckState(Qt.CheckState.Unchecked)
    hidden = _visibility(win=win)
    label_list.clearSelection()
    label_list.select_item(item=label_list[last])
    label_list.dropEvent(
        QDropEvent(
            QPointF(5, label_list.viewport().height() + 50),
            Qt.DropAction.MoveAction,
            QMimeData(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    assert _visibility(win=win)[last:] == [False, True]

    win._actions.undo.trigger()

    assert len(canvas.shapes) == copy_index + 1
    assert _visibility(win=win) == hidden
    assert label_list[copy_index].checkState() == Qt.CheckState.Unchecked


def test_undo_after_hiding_mid_drag_undoes_only_the_drag(
    *,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        config_overrides={"auto_save": False},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    monkeypatch.setattr(win, "_can_continue", lambda: True)
    canvas = win._canvas_widgets.canvas
    loaded_points = canvas.shapes[0].points.copy()
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    start = image_to_widget_pos(
        canvas=canvas, image_pos=QPointF(*loaded_points.mean(axis=0))
    )
    end = start + QPoint(30, 20)

    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    move_held_mouse(canvas=canvas, button=Qt.MouseButton.LeftButton, pos=end)
    assert not np.array_equal(canvas.shapes[0].points, loaded_points)
    qtbot.keyClick(canvas, Qt.Key.Key_T)
    assert not canvas._is_visible(shape=canvas.shapes[0])
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)

    win._actions.undo.trigger()

    assert not any(canvas._is_visible(shape=shape) for shape in canvas.shapes[1:])
    assert np.array_equal(canvas.shapes[0].points, loaded_points)
    assert not has_unsaved_changes(win)
    assert not win._actions.undo.isEnabled()


def test_multi_select_toggle_propagates(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    label_list = annotated_win._docks.label_list

    assert len(canvas.shapes) == 5
    selected_indices = (0, 1, 3)

    label_list.clearSelection()
    for i in selected_indices:
        label_list.select_item(item=label_list[i])
    assert {item for item in label_list.selected_items()} == {
        label_list[i] for i in selected_indices
    }

    label_list[selected_indices[1]].setCheckState(Qt.CheckState.Unchecked)

    for i in range(len(canvas.shapes)):
        if i in selected_indices:
            assert not canvas._is_visible(shape=canvas.shapes[i])
            assert label_list[i].checkState() == Qt.CheckState.Unchecked
        else:
            assert canvas._is_visible(shape=canvas.shapes[i])
            assert label_list[i].checkState() == Qt.CheckState.Checked

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_multi_select_preserves_selection_after_checkbox_click(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    label_list = annotated_win._docks.label_list

    assert len(canvas.shapes) == 5
    selected_indices = (0, 1, 3)

    label_list.clearSelection()
    for i in selected_indices:
        label_list.select_item(item=label_list[i])

    target_index = label_list._model.indexFromItem(label_list[selected_indices[1]])
    rect = label_list.visualRect(target_index)
    checkbox_pos = QPoint(rect.left() + 5, rect.center().y())
    qtbot.mouseClick(label_list.viewport(), Qt.MouseButton.LeftButton, pos=checkbox_pos)

    assert {item for item in label_list.selected_items()} == {
        label_list[i] for i in selected_indices
    }
    for i in selected_indices:
        assert label_list[i].checkState() == Qt.CheckState.Unchecked
        assert not canvas._is_visible(shape=canvas.shapes[i])

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_multi_select_collapses_on_row_body_click(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    label_list = annotated_win._docks.label_list

    selected_indices = (0, 1, 3)
    clicked_index = 2

    label_list.clearSelection()
    for i in selected_indices:
        label_list.select_item(item=label_list[i])

    target_index = label_list._model.indexFromItem(label_list[clicked_index])
    rect = label_list.visualRect(target_index)
    row_body_pos = QPoint(rect.center().x(), rect.center().y())
    qtbot.mouseClick(label_list.viewport(), Qt.MouseButton.LeftButton, pos=row_body_pos)

    assert {item for item in label_list.selected_items()} == {label_list[clicked_index]}

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def test_select_all_skips_hidden_shape(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    label_list = annotated_win._docks.label_list
    hidden_index = 1
    label_list[hidden_index].setCheckState(Qt.CheckState.Unchecked)
    assert not canvas._is_visible(shape=canvas.shapes[hidden_index])
    annotated_win._actions.edit_mode.trigger()

    qtbot.keyClick(canvas, Qt.Key.Key_A, modifier=Qt.KeyboardModifier.ControlModifier)

    assert len(canvas.selected_shapes) == len(canvas.shapes) - 1
    assert all(canvas._is_visible(shape=shape) for shape in canvas.selected_shapes)


def test_recoloring_a_mixed_selection_keeps_each_visibility(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    label_list = annotated_win._docks.label_list
    label_list[1].setCheckState(Qt.CheckState.Unchecked)
    label_list.clearSelection()
    label_list.select_item(item=label_list[0])
    label_list.select_item(item=label_list[1])

    # Settings calls this when the shape colors change.
    annotated_win._shape_color_preview = {
        "mode": "uniform",
        "uniform": {"color": [1, 2, 3]},
    }
    annotated_win._refresh_shape_colors()

    assert [canvas._is_visible(shape=shape) for shape in canvas.shapes[:2]] == [
        True,
        False,
    ]

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


def _select_hidden_shape(*, win: MainWindow, index: int) -> None:
    label_list = win._docks.label_list
    label_list[index].setCheckState(Qt.CheckState.Unchecked)
    label_list.clearSelection()
    label_list.select_item(item=label_list[index])
    canvas = win._canvas_widgets.canvas
    assert canvas.selected_shapes == [canvas.shapes[index]]
    assert not canvas._is_visible(shape=canvas.shapes[index])


def test_duplicating_a_hidden_shape_keeps_the_copy_hidden(
    *, annotated_win: MainWindow
) -> None:
    _select_hidden_shape(win=annotated_win, index=1)

    annotated_win._actions.duplicate.trigger()

    label_list = annotated_win._docks.label_list
    assert _visibility(win=annotated_win)[-1] is False
    assert label_list[len(label_list) - 1].checkState() == Qt.CheckState.Unchecked


def test_pasting_a_hidden_shape_keeps_the_copy_hidden(
    *, annotated_win: MainWindow
) -> None:
    _select_hidden_shape(win=annotated_win, index=1)

    annotated_win._actions.copy.trigger()
    annotated_win._actions.paste.trigger()

    label_list = annotated_win._docks.label_list
    assert _visibility(win=annotated_win)[-1] is False
    assert label_list[len(label_list) - 1].checkState() == Qt.CheckState.Unchecked


def test_converting_a_hidden_mask_keeps_each_polygon_hidden(
    *, annotated_win: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    pixels = np.zeros((40, 80), dtype=bool)
    pixels[5:35, 5:30] = True
    pixels[5:35, 50:75] = True
    mask = Shape(
        label="cells",
        shape_type="mask",
        points=np.array([[100.0, 100.0], [179.0, 139.0]]),
        mask=pixels,
    )
    annotated_win._commit_shapes(shapes=[*canvas.shapes, mask])
    _select_hidden_shape(win=annotated_win, index=len(canvas.shapes) - 1)
    monkeypatch.setattr(
        ConversionDetailDialog, "exec", lambda _dialog: QDialog.DialogCode.Accepted
    )

    annotated_win._actions.convert["polygon"].trigger()

    label_list = annotated_win._docks.label_list
    assert [s.shape_type for s in canvas.shapes[-2:]] == ["polygon", "polygon"]
    assert _visibility(win=annotated_win)[-2:] == [False, False]
    assert [item.checkState() for item in label_list][-2:] == [
        Qt.CheckState.Unchecked
    ] * 2


def test_duplicating_a_shape_shown_again_keeps_it_shown(
    *, annotated_win: MainWindow
) -> None:
    _select_hidden_shape(win=annotated_win, index=1)
    annotated_win._docks.label_list[1].setCheckState(Qt.CheckState.Checked)

    annotated_win._actions.duplicate.trigger()

    visibility = _visibility(win=annotated_win)
    assert (visibility[1], visibility[-1]) == (True, True)
    assert annotated_win._docks.label_list[1].checkState() == Qt.CheckState.Checked
