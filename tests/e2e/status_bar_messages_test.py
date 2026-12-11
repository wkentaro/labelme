from __future__ import annotations

from pathlib import Path
from typing import Final

from PySide6 import QtGui
from PySide6.QtCore import QEvent
from PySide6.QtCore import QPointF
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from labelme._app import MainWindow
from labelme._widgets._canvas import _CanvasMode

from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import dismiss_active_modal
from .conftest import show_window_and_wait_for_imagedata


def test_shape_mode_actions_update_status_without_pointer_movement(
    *,
    raw_win: MainWindow,
    qtbot: QtBot,
    pause: bool,
) -> None:
    canvas = raw_win._canvas_widgets.canvas
    status_messages: list[str] = []
    canvas.status_updated.connect(status_messages.append)

    for create_mode, action in raw_win._actions.draw:
        status_messages.clear()
        action.trigger()

        assert canvas.mode == _CanvasMode.CREATE
        assert canvas.create_mode == create_mode
        assert len(status_messages) == 1
        assert raw_win._status_bar.message.text().startswith(f"{action.text()} • ")
        assert raw_win._status_bar.stats.text() == ""

        status_messages.clear()
        raw_win._actions.edit_mode.trigger()

        assert canvas.mode == _CanvasMode.EDIT
        assert status_messages == ["Editing shapes"]
        assert raw_win._status_bar.message.text() == "Editing shapes"
        assert raw_win._status_bar.stats.text() == ""

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def test_status_shows_rounded_pointer_coordinates_across_transition(
    *,
    raw_win: MainWindow,
    qtbot: QtBot,
    pause: bool,
) -> None:
    canvas = raw_win._canvas_widgets.canvas
    raw_win._actions.create_rectangle_mode.trigger()

    canvas.mouse_moved.emit(QPointF(422.3, 615.9))

    assert raw_win._status_bar.stats.text() == "x  422   y  616"

    raw_win._actions.edit_mode.trigger()

    assert raw_win._status_bar.stats.text() == "x  422   y  616"

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def test_pointer_coordinates_stay_put_as_other_status_changes(
    *,
    raw_win: MainWindow,
    qtbot: QtBot,
    pause: bool,
) -> None:
    raw_win.show()
    status_bar = raw_win._status_bar
    status_bar.stats.set_position(x=422, y=616)

    def stats_right_edge() -> int:
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        return status_bar.stats.geometry().right()

    edge = stats_right_edge()
    assert edge >= raw_win.statusBar().width() - 40  # at the right end
    for ai, save in [
        ("Loading SAM 2 Base+… · 12 s", ""),
        ("Segmenting on CPU…", "Saving…"),
        ("", "Unsaved changes"),
    ]:
        status_bar.ai.setText(ai)
        status_bar.save.setText(save)
        assert stats_right_edge() == edge

    close_or_pause(qtbot=qtbot, widget=raw_win, pause=pause)


def _wait_for_status_message_containing(
    *,
    qtbot: QtBot,
    win: MainWindow,
    substring: str,
) -> list[str]:
    STATUS_MESSAGE_TIMEOUT_MS: Final[int] = 5000

    captured: list[str] = []
    status_bar = win.statusBar()
    assert status_bar is not None

    def _check() -> None:
        msg = status_bar.currentMessage()
        if msg:
            captured.append(msg)
        assert any(substring in m for m in captured)

    qtbot.waitUntil(_check, timeout=STATUS_MESSAGE_TIMEOUT_MS)
    return captured


def test_status_bar_shows_loaded_message_after_opening(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    pause: bool,
) -> None:
    file_path = str(data_path / "raw" / "2011_000003.jpg")
    win = main_win(file_or_dir=file_path)
    win.show()
    captured = _wait_for_status_message_containing(
        qtbot=qtbot,
        win=win,
        substring="Loaded",
    )
    assert any("Loaded" in m and Path(file_path).name in m for m in captured)
    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_save_does_not_emit_transient_status_message(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    pause: bool,
) -> None:
    json_basename = "2011_000003.json"
    NO_TEMP_MESSAGE_TIMEOUT_MS: Final[int] = 3000
    win = main_win(
        file_or_dir=str(data_path / "annotated" / json_basename),
        output_dir=str(tmp_path),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    status_bar = win.statusBar()
    assert status_bar is not None

    def _no_temp_message() -> None:
        assert status_bar.currentMessage() == ""

    qtbot.waitUntil(_no_temp_message, timeout=NO_TEMP_MESSAGE_TIMEOUT_MS)

    label_path = str(tmp_path / json_basename)
    win.save_labels(label_path=label_path)

    assert status_bar.currentMessage() == ""

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_status_bar_shows_error_message_on_corrupt_file(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    tmp_path: Path,
    pause: bool,
) -> None:
    corrupt_json = tmp_path / "corrupt.json"
    corrupt_json.write_text('{"version": "5.0", "shapes": [')

    QTimer.singleShot(0, lambda: dismiss_active_modal(qtbot=qtbot))

    win = main_win(file_or_dir=str(corrupt_json))
    win.show()

    captured = _wait_for_status_message_containing(
        qtbot=qtbot,
        win=win,
        substring="Failed to load",
    )
    assert any("Failed to load" in m and str(corrupt_json) in m for m in captured)

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


def test_status_bar_shows_live_rgb_inside_image(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    tmp_path: Path,
    pause: bool,
) -> None:
    img = QtGui.QImage(10, 10, QtGui.QImage.Format.Format_RGB32)
    img.fill(QtGui.QColor(12, 34, 56))
    path = tmp_path / "solid.png"
    assert img.save(str(path))

    win = main_win(file_or_dir=str(path))
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    canvas = win._canvas_widgets.canvas
    canvas.mouse_moved.emit(QPointF(3.2, 4.8))
    assert win._status_bar.stats.text() == "x    3   y    5   RGB  12,  34,  56"

    # Outside image bounds: RGB is omitted, coordinates remain.
    canvas.mouse_moved.emit(QPointF(50.0, 60.0))
    assert win._status_bar.stats.text() == "x   50   y   60"

    close_or_pause(qtbot=qtbot, widget=win, pause=pause)
