from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from pathlib import Path
from typing import Final

import pytest
from PySide6 import QtWidgets
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow

from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import show_window_and_wait_for_imagedata


def _get_shape_list_labels(*, win: MainWindow) -> list[str]:
    return [item.text() for item in win._docks.label_list]


def _exec_clicking_role(
    *,
    role: QtWidgets.QMessageBox.ButtonRole,
) -> Callable[[QtWidgets.QMessageBox], int]:
    def _exec(msg_box: QtWidgets.QMessageBox) -> int:
        for button in msg_box.buttons():
            if msg_box.buttonRole(button) == role:
                button.click()
                return 0
        raise AssertionError(f"no button with role {role}")

    return _exec


def test_confirm_deletion_defaults_to_cancel(
    *,
    main_win: MainWinFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win()

    default_role: list[QtWidgets.QMessageBox.ButtonRole] = []

    def _capture_default(msg_box: QtWidgets.QMessageBox) -> int:
        default_role.append(msg_box.buttonRole(msg_box.defaultButton()))
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", _capture_default)

    win._confirm_deletion(message="delete?")

    assert default_role == [QtWidgets.QMessageBox.ButtonRole.RejectRole]


def test_confirm_deletion_shows_message_as_plain_text(
    *,
    main_win: MainWinFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win()

    shown: list[tuple[str, Qt.TextFormat]] = []

    def _capture(msg_box: QtWidgets.QMessageBox) -> int:
        shown.append((msg_box.text(), msg_box.textFormat()))
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", _capture)

    win._confirm_deletion(message='Delete "report<b>final.json"?')

    assert shown == [('Delete "report<b>final.json"?', Qt.TextFormat.PlainText)]


def test_confirm_deletion_returns_true_when_delete_clicked(
    *,
    main_win: MainWinFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win()

    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "exec",
        _exec_clicking_role(role=QtWidgets.QMessageBox.ButtonRole.DestructiveRole),
    )

    assert win._confirm_deletion(message="delete?") is True


def test_confirm_deletion_returns_false_when_cancel_clicked(
    *,
    main_win: MainWinFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win()

    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "exec",
        _exec_clicking_role(role=QtWidgets.QMessageBox.ButtonRole.RejectRole),
    )

    assert win._confirm_deletion(message="delete?") is False


@pytest.mark.parametrize("delete_count", [1, 2, 5])
def test_delete_shapes_without_confirmation_and_undo(
    *,
    qtbot: QtBot,
    main_win: MainWinFactory,
    monkeypatch: pytest.MonkeyPatch,
    data_path: Path,
    tmp_path: Path,
    pause: bool,
    delete_count: int,
) -> None:
    ANNOTATED_FILE_NAME: Final[str] = "annotated/2011_000003.json"
    SHAPE_TIMEOUT_MS: Final[int] = 5_000

    win = main_win(
        file_or_dir=str(data_path / ANNOTATED_FILE_NAME),
        config_overrides=dict(auto_save=True, language="en_US"),
        output_dir=str(tmp_path),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    canvas = win._canvas_widgets.canvas
    win._commit_shapes(
        shapes=[
            dataclasses.replace(
                canvas.shapes[0],
                group_id=7,
                description="Restore this annotation",
                flags={"reviewed": True},
            ),
            *canvas.shapes[1:],
        ]
    )
    annotation_file = tmp_path / Path(ANNOTATED_FILE_NAME).name
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    with open(annotation_file) as f:
        saved_shapes = json.load(f)["shapes"]
    labels = [shape.label for shape in canvas.shapes]
    rows = _get_shape_list_labels(win=win)
    assert labels
    shape_count = len(labels)

    shown_messages: list[str] = []

    def _capture_dialog(msg_box: QtWidgets.QMessageBox) -> int:
        shown_messages.append(msg_box.text())
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", _capture_dialog)

    canvas.select_shapes(shapes=canvas.shapes[:delete_count])
    win._actions.delete.trigger()
    assert shown_messages == []
    qtbot.waitUntil(
        lambda: len(canvas.shapes) == shape_count - delete_count,
        timeout=SHAPE_TIMEOUT_MS,
    )

    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    with open(annotation_file) as f:
        assert json.load(f)["shapes"] == saved_shapes[delete_count:]

    assert win._actions.undo.isEnabled()
    win._actions.undo.trigger()
    qtbot.waitUntil(lambda: len(canvas.shapes) == shape_count, timeout=SHAPE_TIMEOUT_MS)

    assert [shape.label for shape in canvas.shapes] == labels
    assert _get_shape_list_labels(win=win) == rows
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    with open(annotation_file) as f:
        assert json.load(f)["shapes"] == saved_shapes

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)
