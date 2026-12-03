from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Final

import numpy as np
import pytest
from PySide6 import QtCore
from PySide6.QtCore import QPointF
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

import labelme._app
import labelme._core._save_request
from labelme._app import MainWindow
from labelme._widgets._shape_render import bounds as _shape_bounds

from ..conftest import assert_annotation_file_sanity
from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import draw_and_commit_polygon
from .conftest import has_unsaved_changes
from .conftest import mark_saved
from .conftest import nudge_shape_right
from .conftest import open_document
from .conftest import select_shape
from .conftest import show_window_and_wait_for_imagedata

_TEST_FILE_NAME: Final[str] = "annotated/2011_000003.json"
_RAW_FILE_NAME: Final[str] = "raw/2011_000003.jpg"
_VERTICES: Final[tuple[tuple[float, float], ...]] = (
    (0.2, 0.2),
    (0.6, 0.2),
    (0.6, 0.6),
)


@pytest.fixture()
def _auto_save_win(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> MainWindow:
    win = main_win(
        file_or_dir=str(data_path / _TEST_FILE_NAME),
        config_overrides=dict(auto_save=True),
        output_dir=str(tmp_path),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    return win


@pytest.fixture()
def _raw_auto_save_win(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> MainWindow:
    win = main_win(
        file_or_dir=str(data_path / _RAW_FILE_NAME),
        config_overrides=dict(auto_save=True),
        output_dir=str(tmp_path),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    return win


def test_auto_save_on_shape_move(
    *,
    qtbot: QtBot,
    _auto_save_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    annotation_file = tmp_path / Path(_TEST_FILE_NAME).name
    assert not annotation_file.exists()

    canvas = _auto_save_win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    original_center = QPointF(_shape_bounds(shape=canvas.selected_shapes[0]).center())

    qtbot.keyPress(canvas, Qt.Key.Key_Right)
    qtbot.keyRelease(canvas, Qt.Key.Key_Right)

    new_center = _shape_bounds(shape=canvas.selected_shapes[0]).center()
    assert abs((new_center.x() - original_center.x()) - 5.0) < 1.0

    qtbot.waitUntil(annotation_file.exists)
    qtbot.waitUntil(lambda: not _auto_save_win._save_writer.is_busy)
    assert_annotation_file_sanity(str(annotation_file))

    close_or_pause(qtbot=qtbot, widget=_auto_save_win, pause=pause)


def test_enabling_auto_save_on_dirty_annotation_clears_dirty_state(
    *,
    monkeypatch: pytest.MonkeyPatch,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> None:
    prompt_shown = False

    def record_prompt(*_args: object, **_kwargs: object) -> QMessageBox.StandardButton:
        nonlocal prompt_shown
        prompt_shown = True
        return QMessageBox.StandardButton.Discard

    monkeypatch.setattr(QMessageBox, "question", record_prompt)
    win = main_win(
        file_or_dir=str(data_path / _TEST_FILE_NAME),
        config_overrides=dict(auto_save=False),
        output_dir=str(tmp_path),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    annotation_file = tmp_path / Path(_TEST_FILE_NAME).name
    canvas = win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    qtbot.keyPress(canvas, Qt.Key.Key_Right)
    qtbot.keyRelease(canvas, Qt.Key.Key_Right)

    assert has_unsaved_changes(win)
    assert win._actions.save.isEnabled()
    assert win.windowTitle().endswith("*")
    assert not annotation_file.exists()

    win._actions.save_auto.setChecked(True)
    draw_and_commit_polygon(
        qtbot=qtbot,
        win=win,
        label="auto-saved",
        vertices=_VERTICES,
    )

    qtbot.waitUntil(annotation_file.exists)
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    with open(annotation_file) as f:
        saved_labels = [shape["label"] for shape in json.load(f)["shapes"]]
    assert "auto-saved" in saved_labels
    assert not has_unsaved_changes(win)
    assert not win._actions.save.isEnabled()
    assert not win.windowTitle().endswith("*")
    # The window is still in polygon create mode: a successful auto-save must
    # clear only the dirty indicators, not change the selected draw tool.
    assert dict(win._actions.draw)["polygon"].isChecked()

    win.close()
    qtbot.waitUntil(lambda: not win.isVisible(), timeout=3000)

    assert not prompt_shown


def test_auto_save_on_undo(
    *,
    qtbot: QtBot,
    _auto_save_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    annotation_file = tmp_path / Path(_TEST_FILE_NAME).name

    canvas = _auto_save_win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    original_shape = canvas.selected_shapes[0]
    original_center = QPointF(_shape_bounds(shape=original_shape).center())
    original_points = [(float(x), float(y)) for x, y in original_shape.points]

    qtbot.keyPress(canvas, Qt.Key.Key_Right)
    qtbot.keyRelease(canvas, Qt.Key.Key_Right)
    qtbot.waitUntil(annotation_file.exists)

    _auto_save_win.undo_shape_edit()
    qtbot.waitUntil(lambda: not _auto_save_win._save_writer.is_busy)

    restored_center = _shape_bounds(shape=canvas.shapes[0]).center()
    assert abs(restored_center.x() - original_center.x()) < 1.0

    with open(annotation_file) as f:
        saved_xs = [x for x, _ in json.load(f)["shapes"][0]["points"]]
    assert abs(min(saved_xs) - min(x for x, _ in original_points)) < 1.0

    assert_annotation_file_sanity(str(annotation_file))

    close_or_pause(qtbot=qtbot, widget=_auto_save_win, pause=pause)


def test_auto_save_on_undo_of_first_shape(
    *,
    qtbot: QtBot,
    _raw_auto_save_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    annotation_file = tmp_path / f"{Path(_RAW_FILE_NAME).stem}.json"
    canvas = _raw_auto_save_win._canvas_widgets.canvas

    draw_and_commit_polygon(
        qtbot=qtbot,
        win=_raw_auto_save_win,
        label="first",
        vertices=_VERTICES,
    )

    assert _raw_auto_save_win._actions.undo.isEnabled()
    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    with annotation_file.open() as f:
        assert len(json.load(f)["shapes"]) == 1

    _raw_auto_save_win._actions.undo.trigger()

    assert not canvas.shapes
    assert len(_raw_auto_save_win._docks.label_list) == 0
    assert not _raw_auto_save_win._actions.undo.isEnabled()
    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    with annotation_file.open() as f:
        assert json.load(f)["shapes"] == []

    close_or_pause(qtbot=qtbot, widget=_raw_auto_save_win, pause=pause)


def test_failed_auto_save_keeps_annotation_dirty_and_allows_manual_retry(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    _raw_auto_save_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    annotation_file = tmp_path / f"{Path(_RAW_FILE_NAME).stem}.json"
    assert not annotation_file.exists()
    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    assert not _raw_auto_save_win.windowTitle().endswith("*")

    errors_shown: list[tuple[str, str]] = []

    def _record_critical(
        _parent: object, title: str, message: str
    ) -> QMessageBox.StandardButton:
        errors_shown.append((title, message))
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "critical", _record_critical)

    original_write_annotation_file = labelme._core._save_request.write_annotation_file

    def _raise_permission_error(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only output directory")

    monkeypatch.setattr(
        labelme._core._save_request, "write_annotation_file", _raise_permission_error
    )

    draw_and_commit_polygon(
        qtbot=qtbot,
        win=_raw_auto_save_win,
        label="cat",
        vertices=_VERTICES,
    )

    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    assert errors_shown == []
    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    assert _raw_auto_save_win._status_bar.save.text() == "Save failed"
    assert "read-only output directory" in _raw_auto_save_win._status_bar.save.toolTip()
    assert _raw_auto_save_win._status_bar.retry.isVisible()
    _raw_auto_save_win._canvas_widgets.canvas.status_updated.emit("Move a vertex")
    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    assert _raw_auto_save_win._status_bar.save.text() == "Save failed"
    assert _raw_auto_save_win.windowTitle().endswith("*")
    assert _raw_auto_save_win._actions.save.isEnabled()
    assert _raw_auto_save_win._actions.save_auto.isChecked()

    canvas = _raw_auto_save_win._canvas_widgets.canvas
    _raw_auto_save_win._switch_canvas_mode(edit=True, create_mode=None)
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    qtbot.keyPress(canvas, Qt.Key.Key_Right)
    qtbot.keyRelease(canvas, Qt.Key.Key_Right)

    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    assert errors_shown == []

    close_prompts: list[bool] = []

    def _cancel_close(*_args: object, **_kwargs: object) -> QMessageBox.StandardButton:
        close_prompts.append(True)
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", _cancel_close)
    _raw_auto_save_win.close()

    assert close_prompts == [True]
    assert _raw_auto_save_win.isVisible()

    monkeypatch.setattr(
        labelme._core._save_request,
        "write_annotation_file",
        original_write_annotation_file,
    )
    monkeypatch.setattr(
        _raw_auto_save_win, "prompt_save_file_path", lambda: str(annotation_file)
    )
    _raw_auto_save_win._status_bar.retry.click()

    qtbot.waitUntil(annotation_file.exists, timeout=3000)
    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    assert_annotation_file_sanity(str(annotation_file))
    with open(annotation_file) as f:
        saved_shapes = json.load(f)["shapes"]
    assert len(saved_shapes) == 1
    assert saved_shapes[0]["label"] == "cat"
    assert saved_shapes[0]["points"] == canvas.shapes[0].points.tolist()
    assert not _raw_auto_save_win.windowTitle().endswith("*")
    assert not _raw_auto_save_win._actions.save.isEnabled()

    monkeypatch.setattr(
        labelme._core._save_request, "write_annotation_file", _raise_permission_error
    )
    qtbot.keyPress(canvas, Qt.Key.Key_Right)
    qtbot.keyRelease(canvas, Qt.Key.Key_Right)

    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    assert errors_shown == []

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Discard,
    )
    close_or_pause(qtbot=qtbot, widget=_raw_auto_save_win, pause=pause)


def test_failed_auto_save_stays_nonmodal_after_target_changes(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    _raw_auto_save_win: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    errors_shown: list[bool] = []

    def _record_critical(*_args: object, **_kwargs: object) -> int:
        errors_shown.append(True)
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "critical", _record_critical)

    def _raise_permission_error(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only output directory")

    monkeypatch.setattr(
        labelme._core._save_request, "write_annotation_file", _raise_permission_error
    )

    draw_and_commit_polygon(
        qtbot=qtbot,
        win=_raw_auto_save_win,
        label="cat",
        vertices=_VERTICES,
    )

    canvas = _raw_auto_save_win._canvas_widgets.canvas
    _raw_auto_save_win._switch_canvas_mode(edit=True, create_mode=None)
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    qtbot.keyPress(canvas, Qt.Key.Key_Right)
    qtbot.keyRelease(canvas, Qt.Key.Key_Right)
    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    assert errors_shown == []

    new_output_dir = tmp_path / "new-output"
    new_output_dir.mkdir()
    _raw_auto_save_win._opened_folder = dataclasses.replace(
        _raw_auto_save_win._opened_folder, output_dir=new_output_dir
    )

    qtbot.keyPress(canvas, Qt.Key.Key_Right)
    qtbot.keyRelease(canvas, Qt.Key.Key_Right)
    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    assert errors_shown == []

    qtbot.keyPress(canvas, Qt.Key.Key_Right)
    qtbot.keyRelease(canvas, Qt.Key.Key_Right)
    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    assert errors_shown == []

    image_path = open_document(_raw_auto_save_win).image_path
    assert image_path is not None
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Discard,
    )
    _raw_auto_save_win.close_file()
    _raw_auto_save_win._load_file(image_or_label_path=image_path)

    draw_and_commit_polygon(
        qtbot=qtbot,
        win=_raw_auto_save_win,
        label="cat",
        vertices=_VERTICES,
    )
    qtbot.waitUntil(lambda: not _raw_auto_save_win._save_writer.is_busy)
    assert errors_shown == []

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Discard,
    )

    close_or_pause(qtbot=qtbot, widget=_raw_auto_save_win, pause=pause)


def test_auto_save_checks_the_existing_file_off_the_gui_thread(
    *, _auto_save_win: MainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    win = _auto_save_win
    nudge_shape_right(qtbot=qtbot, win=win)
    qtbot.waitUntil(lambda: not has_unsaved_changes(win))
    original = labelme._core._save_request.annotation_file_belongs_to_image
    on_gui_thread: list[bool] = []

    def record(*, label_path: Path, image_path: str, cached: bool) -> bool:
        on_gui_thread.append(QtCore.QThread.currentThread() == win.thread())
        return original(label_path=label_path, image_path=image_path, cached=cached)

    # The check parses the whole Annotation File, embedded image included.
    monkeypatch.setattr(
        labelme._core._save_request, "annotation_file_belongs_to_image", record
    )

    qtbot.keyClick(win._canvas_widgets.canvas, Qt.Key.Key_Right)
    qtbot.waitUntil(lambda: not has_unsaved_changes(win))

    assert on_gui_thread == [False]


def test_auto_save_keeps_a_file_replaced_with_another_images_annotations(
    *, _auto_save_win: MainWindow, qtbot: QtBot
) -> None:
    win = _auto_save_win
    nudge_shape_right(qtbot=qtbot, win=win)
    qtbot.waitUntil(lambda: not has_unsaved_changes(win))
    assert win._document is not None
    label_path = Path(win.current_annotation_file_path())
    # Another program replaces the file with another Image's annotations.
    other_image = label_path.with_name("other.jpg")
    other_image.write_bytes(Path(open_document(win).image_path).read_bytes())
    data = json.loads(label_path.read_text())
    data["imagePath"] = other_image.name
    replaced = json.dumps(data)
    label_path.write_text(replaced)

    qtbot.keyClick(win._canvas_widgets.canvas, Qt.Key.Key_Right)
    qtbot.waitUntil(lambda: win._status_bar.save.text() == "Save failed")

    assert "another Image" in win._status_bar.save.toolTip()
    assert label_path.read_text() == replaced
    mark_saved(win)


def test_auto_save_keeps_an_edit_in_its_own_image_file_across_navigation(
    *, main_win: MainWinFactory, qtbot: QtBot, data_path: Path
) -> None:
    folder = data_path / "annotated"
    edited_file = folder / "2011_000003.json"
    next_file = folder / "2011_000006.json"
    next_file_text = next_file.read_text()
    win = main_win(file_or_dir=str(folder), config_overrides={"auto_save": True})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    assert open_document(win).image_path == str(folder / "2011_000003.jpg")
    canvas = win._canvas_widgets.canvas
    loaded_points = canvas.shapes[0].points.copy()

    nudge_shape_right(qtbot=qtbot, win=win)
    edited_points = canvas.shapes[0].points.copy()
    assert not np.allclose(edited_points, loaded_points)
    win._actions.open_next_img.trigger()
    qtbot.waitUntil(
        lambda: open_document(win).image_path == str(folder / "2011_000006.jpg")
    )
    win._actions.open_prev_img.trigger()
    qtbot.waitUntil(
        lambda: open_document(win).image_path == str(folder / "2011_000003.jpg")
    )

    saved_points = json.loads(edited_file.read_text())["shapes"][0]["points"]
    assert np.allclose(saved_points, edited_points)
    assert np.allclose(canvas.shapes[0].points, edited_points)
    assert next_file.read_text() == next_file_text
    assert not has_unsaved_changes(win)
