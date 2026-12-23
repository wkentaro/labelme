from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from typing import Final

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow

from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import draw_and_commit_polygon
from .conftest import select_shape
from .conftest import show_window_and_wait_for_imagedata
from .conftest import start_shape_drag

_OUTPUT_JSON_NAME: Final = "2011_000003.json"
_VERTICES: Final = ((0.2, 0.2), (0.6, 0.2), (0.6, 0.6))
_draw_and_commit_polygon = partial(draw_and_commit_polygon, vertices=_VERTICES)


def _is_dirty(*, win: MainWindow) -> bool:
    return win.windowTitle().endswith("*")


def _intercept_question(
    *,
    monkeypatch: pytest.MonkeyPatch,
    response: QMessageBox.StandardButton,
) -> list[bool]:
    prompt_shown = [False]

    def _fake(*args: object, **_kwargs: object) -> QMessageBox.StandardButton:
        prompt_shown[0] = True
        assert args[2] == 'Save annotation changes to "2011_000003.jpg"?'
        return response

    monkeypatch.setattr(QMessageBox, "question", _fake)
    return prompt_shown


@pytest.fixture()
def _raw_win_no_autosave(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> MainWindow:
    win = main_win(
        file_or_dir=str(data_path / "raw/2011_000003.jpg"),
        config_overrides={"auto_save": False},
        output_dir=str(tmp_path),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    return win


@pytest.fixture()
def _dir_win_no_autosave(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> MainWindow:
    win = main_win(
        file_or_dir=str(data_path / "raw"),
        config_overrides={"auto_save": False},
        output_dir=str(tmp_path),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    return win


def test_close_with_unsaved_changes_cancel_keeps_window_open(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    _raw_win_no_autosave: MainWindow,
    pause: bool,
) -> None:
    _draw_and_commit_polygon(qtbot=qtbot, win=_raw_win_no_autosave, label="cat")

    assert _is_dirty(win=_raw_win_no_autosave)

    prompt_shown = _intercept_question(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Cancel
    )

    _raw_win_no_autosave.close()

    assert prompt_shown[0]
    assert _raw_win_no_autosave.isVisible()
    assert _is_dirty(win=_raw_win_no_autosave)

    close_or_pause(qtbot=qtbot, widget=_raw_win_no_autosave, pause=pause)


def test_close_choose_save_writes_json_and_closes(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    _raw_win_no_autosave: MainWindow,
    tmp_path: Path,
) -> None:
    _draw_and_commit_polygon(qtbot=qtbot, win=_raw_win_no_autosave, label="cat")

    expected_json = tmp_path / _OUTPUT_JSON_NAME
    assert not expected_json.exists()

    _intercept_question(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Save
    )
    monkeypatch.setattr(
        _raw_win_no_autosave,
        "prompt_save_file_path",
        lambda: str(expected_json),
    )

    _raw_win_no_autosave.close()
    qtbot.waitUntil(lambda: not _raw_win_no_autosave.isVisible(), timeout=3000)

    assert expected_json.exists()
    saved = json.loads(expected_json.read_text())
    assert [shape["label"] for shape in saved["shapes"]] == ["cat"]


def test_close_choose_save_but_cancel_save_dialog_keeps_window_open(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    _raw_win_no_autosave: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    _draw_and_commit_polygon(qtbot=qtbot, win=_raw_win_no_autosave, label="cat")

    expected_json = tmp_path / _OUTPUT_JSON_NAME
    assert _is_dirty(win=_raw_win_no_autosave)

    _intercept_question(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Save
    )
    monkeypatch.setattr(_raw_win_no_autosave, "prompt_save_file_path", lambda: "")

    _raw_win_no_autosave.close()

    assert _raw_win_no_autosave.isVisible()
    assert _is_dirty(win=_raw_win_no_autosave)
    assert not expected_json.exists()

    close_or_pause(qtbot=qtbot, widget=_raw_win_no_autosave, pause=pause)


def test_close_choose_save_but_write_fails_keeps_window_open(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    _raw_win_no_autosave: MainWindow,
    tmp_path: Path,
    pause: bool,
) -> None:
    _draw_and_commit_polygon(qtbot=qtbot, win=_raw_win_no_autosave, label="cat")

    assert _is_dirty(win=_raw_win_no_autosave)

    _intercept_question(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Save
    )
    monkeypatch.setattr(
        _raw_win_no_autosave,
        "prompt_save_file_path",
        lambda: str(tmp_path / _OUTPUT_JSON_NAME),
    )
    monkeypatch.setattr(
        _raw_win_no_autosave, "save_labels", lambda *_args, **_kwargs: False
    )

    _raw_win_no_autosave.close()

    assert _raw_win_no_autosave.isVisible()
    assert _is_dirty(win=_raw_win_no_autosave)

    close_or_pause(qtbot=qtbot, widget=_raw_win_no_autosave, pause=pause)


def test_close_choose_discard_no_json_window_closes(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    _raw_win_no_autosave: MainWindow,
    tmp_path: Path,
) -> None:
    _draw_and_commit_polygon(qtbot=qtbot, win=_raw_win_no_autosave, label="cat")

    expected_json = tmp_path / _OUTPUT_JSON_NAME
    assert not expected_json.exists()

    _intercept_question(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    _raw_win_no_autosave.close()
    qtbot.waitUntil(lambda: not _raw_win_no_autosave.isVisible(), timeout=3000)

    assert not expected_json.exists()


def test_navigate_with_unsaved_changes_shows_prompt(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    _dir_win_no_autosave: MainWindow,
    pause: bool,
) -> None:
    _draw_and_commit_polygon(qtbot=qtbot, win=_dir_win_no_autosave, label="cat")
    assert _is_dirty(win=_dir_win_no_autosave)

    file_list = _dir_win_no_autosave._docks.file_list
    row_before = file_list.currentRow()

    prompt_shown = _intercept_question(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    # Navigation moves the Image List selection first; that transition owns the
    # save prompt before it stages the requested session.
    _dir_win_no_autosave._open_next_image()

    qtbot.waitUntil(lambda: prompt_shown[0], timeout=3000)
    qtbot.waitUntil(lambda: not _is_dirty(win=_dir_win_no_autosave), timeout=3000)
    assert file_list.currentRow() == row_before + 1

    close_or_pause(qtbot=qtbot, widget=_dir_win_no_autosave, pause=pause)


def test_close_clean_window_no_prompt(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    _raw_win_no_autosave: MainWindow,
) -> None:
    assert not _is_dirty(win=_raw_win_no_autosave)

    prompt_shown = _intercept_question(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    _raw_win_no_autosave.close()
    qtbot.waitUntil(lambda: not _raw_win_no_autosave.isVisible(), timeout=3000)

    assert not prompt_shown[0]


def _leave_mid_drag(
    *, qtbot: QtBot, win: MainWindow, leave: str
) -> tuple[list[list[float]], QPoint]:
    canvas = win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    end = start_shape_drag(qtbot=qtbot, win=win)
    moved = canvas.shapes[0].points.tolist()
    if leave == "close":
        win.close()
    else:
        win._actions.open_next_img.trigger()
    return moved, end


@pytest.mark.parametrize("keep_prev", [False, True])
@pytest.mark.parametrize("leave", ["next-image", "close"])
@pytest.mark.parametrize("auto_save", [False, True])
def test_leaving_mid_drag_saves_the_move(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
    keep_prev: bool,
    leave: str,
    auto_save: bool,
) -> None:
    win = main_win(
        file_or_dir=data_path / "annotated",
        config_overrides={"auto_save": auto_save, "keep_prev": keep_prev},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    prompt_shown = _intercept_question(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Save
    )

    moved, _ = _leave_mid_drag(qtbot=qtbot, win=win, leave=leave)

    assert prompt_shown[0] is not auto_save
    saved = json.loads((data_path / "annotated" / _OUTPUT_JSON_NAME).read_text())
    assert saved["shapes"][0]["points"] == moved


def test_cancelling_the_close_mid_drag_keeps_the_move(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
) -> None:
    win = main_win(
        file_or_dir=data_path / "annotated", config_overrides={"auto_save": False}
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    loaded = canvas.shapes[0].points.tolist()
    _intercept_question(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Cancel
    )

    moved, end = _leave_mid_drag(qtbot=qtbot, win=win, leave="close")
    qtbot.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=end)

    assert win.isVisible()
    assert _is_dirty(win=win)
    assert canvas.shapes[0].points.tolist() == moved
    win._actions.undo.trigger()
    assert canvas.shapes[0].points.tolist() == loaded
    assert not _is_dirty(win=win)


@pytest.mark.parametrize("auto_save", [False, True])
def test_reopening_the_image_mid_drag_shows_the_saved_move(
    *,
    monkeypatch: pytest.MonkeyPatch,
    qtbot: QtBot,
    main_win: MainWinFactory,
    data_path: Path,
    auto_save: bool,
) -> None:
    path = data_path / "annotated" / _OUTPUT_JSON_NAME
    win = main_win(file_or_dir=path, config_overrides={"auto_save": auto_save})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    canvas = win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=0)
    start_shape_drag(qtbot=qtbot, win=win)
    moved = canvas.shapes[0].points.tolist()
    _intercept_question(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Save
    )

    assert win._load_file(image_or_label_path=str(path))

    assert canvas.shapes[0].points.tolist() == moved
    assert not _is_dirty(win=win)
