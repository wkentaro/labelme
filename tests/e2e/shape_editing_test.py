from __future__ import annotations

import base64
import dataclasses
import json
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QMimeData
from PySide6.QtCore import QPoint
from PySide6.QtCore import QPointF
from PySide6.QtCore import Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._core import _image_codec
from labelme._core._annotation_file import read_annotation_file
from labelme._widgets._canvas import Canvas

from ..conftest import assert_annotation_file_sanity
from ..conftest import close_or_pause
from ..mask_utils import shapes_to_label
from .conftest import MainWinFactory
from .conftest import answer_unsaved_changes_prompt
from .conftest import draw_and_commit_polygon
from .conftest import has_unsaved_changes
from .conftest import image_to_widget_pos
from .conftest import move_held_mouse
from .conftest import select_shape
from .conftest import show_window_and_wait_for_imagedata


def _open_and_select_shape(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    config_overrides: dict[str, bool] | None,
    output_dir: str | None,
) -> tuple[MainWindow, Canvas]:
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        config_overrides=config_overrides,
        output_dir=output_dir,
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    canvas = win._canvas_widgets.canvas
    assert len(canvas.shapes) == 5

    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    return win, canvas


def _delete_selected_shape(
    *,
    win: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(win, "_confirm_deletion", lambda *_args, **_kwargs: True)
    win.delete_selected_shapes()


def test_select_shape(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    pause: bool,
) -> None:
    win, canvas = _open_and_select_shape(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        config_overrides=None,
        output_dir=None,
    )

    assert canvas.selected_shapes[0].label == "amber_kite"

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_copy_paste_shape(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    pause: bool,
) -> None:
    win, canvas = _open_and_select_shape(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        config_overrides=dict(auto_save=True),
        output_dir=str(tmp_path),
    )

    original_label = canvas.selected_shapes[0].label
    num_shapes_before = len(canvas.shapes)

    win._actions.copy.trigger()
    win._actions.paste.trigger()

    assert len(canvas.shapes) == num_shapes_before + 1
    assert canvas.shapes[-1].label == original_label

    win._save_annotation_file(save_as=False)
    assert_annotation_file_sanity(str(tmp_path / "2011_000003.json"))

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_duplicate_shape(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    pause: bool,
) -> None:
    win, canvas = _open_and_select_shape(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        config_overrides=dict(auto_save=True),
        output_dir=str(tmp_path),
    )

    num_shapes_before = len(canvas.shapes)

    win._actions.duplicate.trigger()

    assert len(canvas.shapes) == num_shapes_before + 1

    win._save_annotation_file(save_as=False)
    assert_annotation_file_sanity(str(tmp_path / "2011_000003.json"))

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_shape_ids_survive_edits_and_undo_and_stay_out_of_the_file(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    pause: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )
    source = data_path / "annotated/2011_000003.json"
    win, canvas = _open_and_select_shape(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        config_overrides=dict(auto_save=False),
        output_dir=str(tmp_path),
    )
    loaded_ids = [s.id for s in canvas.shapes]
    assert len(set(loaded_ids)) == len(loaded_ids)

    points_before = canvas.shapes[0].points.copy()
    qtbot.keyClick(canvas, Qt.Key.Key_Right)
    assert not np.array_equal(canvas.shapes[0].points, points_before)
    assert [s.id for s in canvas.shapes] == loaded_ids

    win.undo_shape_edit()
    assert np.array_equal(canvas.shapes[0].points, points_before)
    assert [s.id for s in canvas.shapes] == loaded_ids

    canvas.select_shapes(shapes=canvas.shapes[:1])
    win._actions.duplicate.trigger()
    win._actions.copy.trigger()
    win._actions.paste.trigger()
    *kept, duplicated, pasted = (s.id for s in canvas.shapes)
    assert kept == loaded_ids
    assert len({*loaded_ids, duplicated, pasted}) == len(loaded_ids) + 2

    win.undo_shape_edit()
    assert [s.id for s in canvas.shapes] == [*loaded_ids, duplicated]
    win.undo_shape_edit()
    assert [s.id for s in canvas.shapes] == loaded_ids

    win._save_annotation_file(save_as=False)
    saved = json.loads((tmp_path / "2011_000003.json").read_text())
    shape_keys = set(json.loads(source.read_text())["shapes"][0])
    assert all(set(shape) == shape_keys for shape in saved["shapes"])

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_drawn_shapes_get_distinct_ids(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    num_loaded = len(canvas.shapes)

    for vertices in (
        ((0.6, 0.6), (0.8, 0.6), (0.8, 0.8)),
        ((0.1, 0.1), (0.3, 0.1), (0.3, 0.3)),
    ):
        draw_and_commit_polygon(
            qtbot=qtbot, win=annotated_win, label="cat", vertices=vertices
        )

    ids = [s.id for s in canvas.shapes]
    assert len(ids) == num_loaded + 2
    assert len(set(ids)) == len(ids)

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)


@pytest.mark.parametrize("coordinate_offset", [0, 1.5])
def test_merge_mask_shapes(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    pause: bool,
    coordinate_offset: float,
) -> None:
    def mask_shape_dict(*, xmin: int, ymin: int, size: int) -> dict[str, object]:
        return {
            "label": "cat",
            "points": [
                [xmin + coordinate_offset, ymin + coordinate_offset],
                [
                    xmin + size - 1 + coordinate_offset,
                    ymin + size - 1 + coordinate_offset,
                ],
            ],
            "group_id": None,
            "description": "",
            "shape_type": "mask",
            "flags": {},
            "mask": _image_codec.img_arr_to_b64(
                img_arr=np.ones((size, size), dtype=np.uint8)
            ),
        }

    raw_image_path = data_path / "raw/2011_000003.jpg"
    fixture_json = tmp_path / "masks.json"
    fixture_json.write_text(
        json.dumps(
            {
                "version": "6.0.0",
                "flags": {},
                "shapes": [
                    mask_shape_dict(xmin=100, ymin=100, size=40),
                    mask_shape_dict(xmin=120, ymin=120, size=40),
                ],
                "imagePath": raw_image_path.name,
                "imageData": base64.b64encode(raw_image_path.read_bytes()).decode(),
                "imageHeight": 338,
                "imageWidth": 500,
            }
        )
    )
    win = main_win(
        file_or_dir=str(fixture_json),
        config_overrides=dict(auto_save=True, with_image_data=True),
        output_dir=str(tmp_path),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    assert len(canvas.shapes) == 2
    ids_before = [s.id for s in canvas.shapes]

    canvas.select_shapes(shapes=list(canvas.shapes))
    assert win._actions.merge.isEnabled()

    win._actions.merge.trigger()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)

    assert len(canvas.shapes) == 1
    merged = canvas.shapes[0]
    assert merged.shape_type == "mask"
    assert merged.label == "cat"
    expected = np.zeros((60, 60), dtype=bool)
    expected[0:40, 0:40] = True
    expected[20:60, 20:60] = True
    np.testing.assert_array_equal(merged.mask, expected)
    saved = read_annotation_file(
        filename=str(tmp_path / raw_image_path.with_suffix(".json").name)
    )
    exported, _ = shapes_to_label(
        img_shape=(338, 500),
        shapes=[dataclasses.asdict(s) for s in saved.shapes],
        label_name_to_value={"cat": 1},
    )
    origin = round(100 + coordinate_offset)
    expected_export = np.zeros((338, 500), dtype=np.int32)
    expected_export[origin : origin + 60, origin : origin + 60] = expected
    np.testing.assert_array_equal(exported, expected_export)
    assert merged.points.tolist() == [[origin, origin], [origin + 59, origin + 59]]
    assert canvas.selected_shapes == [merged]
    assert not win._actions.merge.isEnabled()

    win.undo_shape_edit()
    assert len(canvas.shapes) == 2
    assert [s.points[0].tolist() for s in canvas.shapes] == [
        [100 + coordinate_offset, 100 + coordinate_offset],
        [120 + coordinate_offset, 120 + coordinate_offset],
    ]
    assert [s.id for s in canvas.shapes] == ids_before

    win._save_annotation_file(save_as=False)
    assert_annotation_file_sanity(str(tmp_path / "masks.json"))

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_disabled_merge_action_says_why(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    pause: bool,
) -> None:
    win, canvas = _open_and_select_shape(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        config_overrides=None,
        output_dir=None,
    )
    merge = win._actions.merge
    assert canvas.shape_context_menu.toolTipsVisible()
    assert win._menus.edit.toolTipsVisible()

    assert not merge.isEnabled()
    assert merge.toolTip() == "Select at least two mask shapes to merge"

    canvas.select_shapes(shapes=canvas.shapes[:2])
    assert not merge.isEnabled()
    assert merge.toolTip() == "Only mask shapes can be merged"

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_delete_shape(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    pause: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win, canvas = _open_and_select_shape(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        config_overrides=dict(auto_save=True),
        output_dir=str(tmp_path),
    )

    _delete_selected_shape(win=win, monkeypatch=monkeypatch)

    assert len(canvas.shapes) == 4

    win._save_annotation_file(save_as=False)
    assert_annotation_file_sanity(str(tmp_path / "2011_000003.json"))

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_delete_undo_shape(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pause: bool,
) -> None:
    win, canvas = _open_and_select_shape(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        config_overrides=dict(auto_save=True),
        output_dir=str(tmp_path),
    )
    ids_before = [s.id for s in canvas.shapes]

    _delete_selected_shape(win=win, monkeypatch=monkeypatch)
    assert [s.id for s in canvas.shapes] == ids_before[1:]

    win.undo_shape_edit()
    assert [s.id for s in canvas.shapes] == ids_before
    assert canvas.shapes[0].label == "amber_kite"

    win._save_annotation_file(save_as=False)
    assert_annotation_file_sanity(str(tmp_path / "2011_000003.json"))

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_dragging_a_shape_back_to_where_it_was_changes_nothing(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win, canvas = _open_and_select_shape(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        config_overrides=dict(auto_save=False),
        output_dir=None,
    )
    monkeypatch.setattr(win, "_can_continue", lambda: True)
    loaded_points = canvas.shapes[0].points.copy()
    start = image_to_widget_pos(
        canvas=canvas, image_pos=QPointF(*loaded_points.mean(axis=0))
    )
    left = Qt.MouseButton.LeftButton

    qtbot.mousePress(canvas, left, pos=start)
    move_held_mouse(canvas=canvas, button=left, pos=start + QPoint(30, 20))
    assert not np.array_equal(canvas.shapes[0].points, loaded_points)
    move_held_mouse(canvas=canvas, button=left, pos=start)
    qtbot.mouseRelease(canvas, left, pos=start)

    assert np.array_equal(canvas.shapes[0].points, loaded_points)
    assert not has_unsaved_changes(win)
    assert not win._actions.undo.isEnabled()


def test_deleting_a_hidden_selection_changes_nothing(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win, canvas = _open_and_select_shape(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        config_overrides=dict(auto_save=False),
        output_dir=None,
    )
    monkeypatch.setattr(win, "_can_continue", lambda: True)
    qtbot.keyClick(canvas, Qt.Key.Key_T)
    assert not canvas._is_visible(shape=canvas.shapes[0])
    assert win._actions.delete.isEnabled()

    qtbot.keyClick(canvas, Qt.Key.Key_Delete)

    assert len(canvas.shapes) == 5
    assert not has_unsaved_changes(win)


def test_reorder_label_list_is_one_undo_step(
    *,
    qtbot: QtBot,
    annotated_win: MainWindow,
    pause: bool,
) -> None:
    canvas = annotated_win._canvas_widgets.canvas
    label_list = annotated_win._docks.label_list
    shapes_before = list(canvas.shapes)
    labels_before = [s.label for s in canvas.shapes]
    ids_before = [s.id for s in canvas.shapes]
    assert not annotated_win._actions.undo.isEnabled()

    # A synthetic drop below the last row stands in for a real drag, which
    # needs a window-system pointer that offscreen Qt does not provide.
    label_list.select_item(item=label_list[0])
    mime = QMimeData()
    label_list.dropEvent(
        QDropEvent(
            QPointF(5, label_list.viewport().height() + 50),
            Qt.DropAction.MoveAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )

    assert [s.label for s in canvas.shapes] == labels_before[1:] + labels_before[:1]
    assert [item.shape_id() for item in label_list] == [s.id for s in canvas.shapes]
    # The reorder must keep the shape objects, not swap in copies.
    assert all(
        a is b
        for a, b in zip(
            canvas.shapes, shapes_before[1:] + shapes_before[:1], strict=True
        )
    )
    assert annotated_win._actions.undo.isEnabled()

    annotated_win._actions.undo.trigger()
    assert [s.label for s in canvas.shapes] == labels_before
    assert [s.id for s in canvas.shapes] == ids_before
    assert [item.shape_id() for item in label_list] == [s.id for s in canvas.shapes]
    assert not annotated_win._actions.undo.isEnabled()

    close_or_pause(qtbot=qtbot, widget=annotated_win, pause=pause)
