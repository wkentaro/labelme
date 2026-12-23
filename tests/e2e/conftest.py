from __future__ import annotations

import dataclasses
import hashlib
import json
import sys
from collections.abc import Callable
from collections.abc import Generator
from pathlib import Path
from typing import Final

import numpy as np
import osam
import PIL.Image
import pytest
from numpy.typing import NDArray
from PySide6 import QtCore
from PySide6 import QtGui
from PySide6 import QtWidgets
from PySide6.QtCore import QPoint
from PySide6.QtCore import QPointF
from PySide6.QtCore import QSettings
from PySide6.QtCore import QSize
from PySide6.QtCore import Qt
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

import labelme._app
from labelme.__main__ import main
from labelme._ai_models import AI_ASSIST_MODEL_OPTIONS
from labelme._ai_models import AI_TEXT_MODEL_OPTIONS
from labelme._app import MainWindow
from labelme._core import _document
from labelme._core._document import Document
from labelme._core._shape import Shape
from labelme._utils._image import img_qt_to_arr
from labelme._widgets._canvas import Canvas
from labelme._widgets._label_dialog import LabelDialog
from labelme._widgets._label_list_widget import _LOCKED_ROLE
from labelme._widgets._label_list_widget import format_shape_label

from ..conftest import set_model_blobs

_DEFAULT_WINDOW_SIZE: Final = QSize(800, 600)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:  # noqa: GR005 -- pluggy calls hooks positionally
    # The reference pixels are rendered on Linux, and Qt rendering can differ
    # across platforms. Gating on the marker here keeps one plain `just test`
    # correct on every OS, locally and in CI.
    if sys.platform == "linux":
        return
    skip = pytest.mark.skip(reason="reference pixels are rendered on Linux")
    for item in items:
        if item.get_closest_marker("pixel_snapshot") is not None:
            item.add_marker(skip)


@pytest.fixture()
def session_home(*, tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    return home


@pytest.fixture
def cached_ai_models(*, session_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Model-selection tests need valid local files, but never run real inference.
    monkeypatch.setenv("HOME", str(session_home))
    monkeypatch.setenv("USERPROFILE", str(session_home))
    names = {item.model_name for item in AI_ASSIST_MODEL_OPTIONS}
    names.update(name for name, _ in AI_TEXT_MODEL_OPTIONS)
    for name in names:
        content = name.encode()
        blob = osam.types.Blob(
            url="https://example.invalid/model",
            hash="sha256:" + hashlib.sha256(content).hexdigest(),
        )
        Path(blob.path).parent.mkdir(parents=True, exist_ok=True)
        Path(blob.path).write_bytes(content)
        set_model_blobs(monkeypatch=monkeypatch, name=name, blobs={"model": blob})


def image_to_widget_pos(*, canvas: Canvas, image_pos: QPointF) -> QPoint:
    widget_pos = canvas.transform_image_point_to_widget(point=image_pos)
    return QPoint(int(widget_pos.x()), int(widget_pos.y()))


@pytest.fixture(autouse=True)
def _isolated_qtsettings(
    *, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[None, None, None]:
    settings_file = tmp_path / "qtsettings.ini"
    settings: QSettings = QSettings(str(settings_file), QSettings.Format.IniFormat)
    monkeypatch.setattr(
        labelme._app.QtCore, "QSettings", lambda *_args, **_kwargs: settings
    )
    yield


@pytest.fixture(autouse=True)
def _isolate_translators(
    *, qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> Generator[None, None, None]:
    # Startup installs a translator per run and never removes it, and one application
    # instance is shared for the whole session. Qt falls back through every installed
    # translator, so a test selecting the untranslated source language, which
    # ships no catalog of its own, would otherwise keep rendering in whatever
    # language an earlier test installed.
    installed: list[QtCore.QTranslator] = []
    original = qapp.installTranslator

    def _record(translator: QtCore.QTranslator, /) -> bool:
        installed.append(translator)
        return original(translator)

    monkeypatch.setattr(qapp, "installTranslator", _record)
    yield
    for translator in installed:
        qapp.removeTranslator(translator)


@pytest.fixture(autouse=True)
def _stub_setup_loguru(*, monkeypatch: pytest.MonkeyPatch) -> None:
    # main() configures loguru with a file handler using enqueue=True, which
    # spawns a multiprocessing.Queue (semaphores → file descriptors). Calling
    # main() per test leaks FDs faster than GC reclaims them and exhausts the
    # worker's ulimit. Tests don't need file logging, so stub it out.
    monkeypatch.setattr("labelme.__main__._setup_loguru", lambda **_kwargs: None)


MainWinFactory = Callable[..., MainWindow]


class _QAppProxy:
    """Proxy that returns the existing QApplication from constructor calls
    and forwards static/class method access to the real QApplication class."""

    _app: QApplication

    def __init__(self, *, existing_app: QApplication) -> None:
        self._app = existing_app

    def __call__(self, _argv: list[str], /) -> QApplication:
        return self._app

    def __getattr__(self, name: str, /) -> object:
        return getattr(QApplication, name)


@pytest.fixture()
def main_win(
    *, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, session_home: Path
) -> Generator[MainWinFactory, None, None]:
    created: list[MainWindow] = []

    def create(
        *,
        file_or_dir: str | Path | None = None,
        config_file: str | Path | None = None,
        config_overrides: dict | None = None,
        output_dir: str | Path | None = None,
        size: QSize | None = _DEFAULT_WINDOW_SIZE,
    ) -> MainWindow:
        argv = ["labelme"]

        if config_file is not None:
            argv.extend(["--config", str(config_file)])
            if config_overrides:
                unhandled = set(config_overrides) - {"labels"}
                if unhandled:
                    raise ValueError(
                        f"Cannot pass {unhandled} with config_file via CLI"
                    )
                if "labels" in config_overrides:
                    argv.extend(["--labels", ",".join(config_overrides["labels"])])
        elif config_overrides:
            argv.extend(["--config", json.dumps(config_overrides)])

        if output_dir is not None:
            argv.extend(["--output", str(output_dir)])

        if file_or_dir is not None:
            argv.append(str(file_or_dir))

        monkeypatch.setattr(sys, "argv", argv)
        monkeypatch.setenv("HOME", str(session_home))
        # ntpath.expanduser ignores HOME, so without this the app would read and
        # write the real user profile on Windows.
        monkeypatch.setenv("USERPROFILE", str(session_home))

        app = QApplication.instance()
        assert isinstance(app, QApplication)

        monkeypatch.setattr(
            "labelme.__main__.QtWidgets.QApplication", _QAppProxy(existing_app=app)
        )
        monkeypatch.setattr(app, "exec", lambda: 0)

        existing = set(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))

        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 0

        for widget in app.topLevelWidgets():
            if not isinstance(widget, MainWindow) or widget in existing:
                continue
            created.append(widget)
            qtbot.addWidget(widget)
            if size is not None:
                widget.resize(size)
            return widget

        raise RuntimeError("main() did not create a MainWindow")

    yield create

    for win in created:
        try:
            mark_saved(win)
            assert win.close(), "a vetoed close leaves the window's workers running"
        except RuntimeError:
            pass


def hover_widget_pos(*, qtbot: QtBot, canvas: Canvas, pos: QPoint) -> None:
    # The offscreen Qt platform dedupes mouseMove events that match the
    # current cursor position, which suppresses hover-state refresh after a
    # click that landed on the same pixel. Nudging to (0, 0) first guarantees
    # the second move is treated as fresh.
    qtbot.mouseMove(canvas, pos=QPoint(0, 0))
    qtbot.mouseMove(canvas, pos=pos)


def click_canvas_fraction(
    *,
    qtbot: QtBot,
    canvas: Canvas,
    xy: tuple[float, float],
    modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> None:
    # Fractions are interpreted in image-pixel space so callers stay valid
    # regardless of window/canvas size or letterboxing.
    pixmap = canvas.pixmap
    assert pixmap is not None
    image_pos = QPointF(pixmap.width() * xy[0], pixmap.height() * xy[1])
    pos = image_to_widget_pos(canvas=canvas, image_pos=image_pos)
    qtbot.mouseMove(canvas, pos=pos)
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, modifier, pos=pos)


def drag_canvas(
    *,
    qtbot: QtBot,
    canvas: Canvas,
    button: Qt.MouseButton,
    start: QPoint,
    end: QPoint,
    modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> None:
    qtbot.mousePress(canvas, button, modifier, pos=start)
    move_held_mouse(canvas=canvas, button=button, pos=end, modifier=modifier)
    qtbot.mouseRelease(canvas, button, modifier, pos=end)


def move_held_mouse(
    *,
    canvas: Canvas,
    button: Qt.MouseButton,
    pos: QPoint,
    modifier: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier,
) -> None:
    # qtbot.mouseMove does not carry button state, so send a raw event
    QApplication.sendEvent(
        canvas,
        QtGui.QMouseEvent(
            QtGui.QMouseEvent.Type.MouseMove,
            QPointF(pos),
            QPointF(canvas.mapToGlobal(pos)),
            Qt.MouseButton.NoButton,
            button,
            modifier,
        ),
    )


def start_shape_drag(*, qtbot: QtBot, win: MainWindow) -> QPoint:
    canvas = win._canvas_widgets.canvas
    points = canvas.shapes[0].points
    start = image_to_widget_pos(canvas=canvas, image_pos=QPointF(*points.mean(axis=0)))
    end = start + QPoint(30, 20)
    qtbot.mousePress(canvas, Qt.MouseButton.LeftButton, pos=start)
    move_held_mouse(canvas=canvas, button=Qt.MouseButton.LeftButton, pos=end)
    assert not np.array_equal(canvas.shapes[0].points, points)
    return end


def schedule_on_dialog(
    *,
    label_dialog: LabelDialog,
    action: Callable[[], None],
) -> None:
    def _poll() -> None:
        if not label_dialog.isVisible():
            QTimer.singleShot(50, label_dialog, _poll)
            return
        action()

    QTimer.singleShot(0, label_dialog, _poll)


def submit_label_dialog(
    *,
    qtbot: QtBot,
    label_dialog: LabelDialog,
    label: str,
) -> None:
    def _action() -> None:
        label_dialog.edit.clear()
        qtbot.keyClicks(label_dialog.edit, label)
        qtbot.keyClick(label_dialog.edit, Qt.Key.Key_Enter)

    schedule_on_dialog(label_dialog=label_dialog, action=_action)


def draw_triangle(
    *,
    qtbot: QtBot,
    win: MainWindow,
    vertices: tuple[tuple[float, float], ...],
) -> None:
    canvas = win._canvas_widgets.canvas
    win._switch_canvas_mode(edit=False, create_mode="polygon")
    for xy in vertices:
        click_canvas_fraction(qtbot=qtbot, canvas=canvas, xy=xy)


def draw_and_commit_polygon(
    *,
    qtbot: QtBot,
    win: MainWindow,
    label: str,
    vertices: tuple[tuple[float, float], ...],
    timeout: int = 5_000,
) -> None:
    canvas = win._canvas_widgets.canvas
    num_before = len(canvas.shapes)

    draw_triangle(qtbot=qtbot, win=win, vertices=vertices)
    # submit_label_dialog must be scheduled before Return: Return closes the
    # polygon and opens the dialog, then the queued poller fills it in.
    # Reversing the order deadlocks the test.
    submit_label_dialog(qtbot=qtbot, label_dialog=win._label_dialog, label=label)
    qtbot.keyPress(canvas, Qt.Key.Key_Return)

    def shape_committed() -> None:
        assert len(canvas.shapes) == num_before + 1
        assert canvas.shapes[-1].label == label

    qtbot.waitUntil(shape_committed, timeout=timeout)


def select_shape(*, qtbot: QtBot, canvas: Canvas, shape_index: int = 0) -> None:
    points = canvas.shapes[shape_index].points
    centroid = QPointF(float(points[:, 0].mean()), float(points[:, 1].mean()))
    pos = image_to_widget_pos(canvas=canvas, image_pos=centroid)
    qtbot.mouseMove(canvas, pos=pos)
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=pos)
    assert len(canvas.selected_shapes) == 1


def open_document(win: MainWindow, /) -> Document:
    assert win._document is not None
    return win._document


def _shape_contents(*, shape: Shape) -> dict[str, object]:
    return {
        **dataclasses.asdict(shape),
        "points": shape.points.tolist(),
        "mask": None if shape.mask is None else shape.mask.tolist(),
    }


def assert_screen_shows_document(win: MainWindow, /) -> None:
    shapes = _document.annotation(document=open_document(win)).shapes
    canvas = win._canvas_widgets.canvas
    label_list = win._docks.label_list
    assert [_shape_contents(shape=s) for s in canvas.shapes] == [
        _shape_contents(shape=s) for s in shapes
    ]
    assert [
        (
            item.shape_id(),
            item.text(),
            item.data(_LOCKED_ROLE),
            item.checkState() == Qt.CheckState.Checked,
        )
        for item in label_list
    ] == [
        (s.id, format_shape_label(shape=s), s.locked, canvas._is_visible(shape=s))
        for s in shapes
    ]
    assert {item.shape_id() for item in label_list.selected_items()} == {
        s.id for s in canvas.selected_shapes
    }


def mark_saved(win: MainWindow, /) -> None:
    if win._document is not None:
        win._document = dataclasses.replace(
            win._document, saved=_document.revision(document=win._document)
        )
    win._sync_unsaved_changes()


def has_unsaved_changes(win: MainWindow, /) -> bool:
    unsaved = win.windowTitle().endswith("*")
    assert win._actions.save.isEnabled() == unsaved
    return unsaved


def current_shape(*, canvas: Canvas, shape: Shape) -> Shape:
    return next(s for s in canvas.shapes if s.id == shape.id)


def relabel_first_shape(win: MainWindow, /, *, label: str) -> None:
    first, *rest = win._canvas_widgets.canvas.shapes
    win._commit_shapes(shapes=[dataclasses.replace(first, label=label), *rest])


def answer_unsaved_changes_prompt(
    *, monkeypatch: pytest.MonkeyPatch, response: QtWidgets.QMessageBox.StandardButton
) -> list[str]:
    prompts: list[str] = []

    def answer(
        *args: object, **_kwargs: object
    ) -> QtWidgets.QMessageBox.StandardButton:
        prompts.append(str(args[2]))
        return response

    monkeypatch.setattr(QtWidgets.QMessageBox, "question", answer)
    return prompts


def nudge_shape_right(*, qtbot: QtBot, win: MainWindow, shape_index: int = 0) -> None:
    canvas = win._canvas_widgets.canvas
    select_shape(qtbot=qtbot, canvas=canvas, shape_index=shape_index)
    qtbot.keyClick(canvas, Qt.Key.Key_Right)


def show_window_and_wait_for_imagedata(*, qtbot: QtBot, win: MainWindow) -> None:
    win.show()

    def check_image_data() -> None:
        assert win._document is not None
        # A neighbor prefetch decodes straight from its file and holds it
        # open meanwhile, which blocks deleting it on Windows.
        assert all(f.done() for f in win._image_prefetcher._decoded.values())

    qtbot.waitUntil(check_image_data)


def save_12bit_ramp(*, path: Path) -> None:
    PIL.Image.fromarray(np.arange(4095, dtype=np.uint16).reshape(63, 65)).save(path)


def canvas_pixels(*, win: MainWindow) -> NDArray[np.uint8]:
    return img_qt_to_arr(
        img_qt=win._canvas_widgets.canvas.pixmap.toImage().convertToFormat(
            QtGui.QImage.Format.Format_RGBA8888
        )
    )


@pytest.fixture()
def annotated_win(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> MainWindow:
    win = main_win(
        file_or_dir=str(data_path / "annotated/2011_000003.json"),
        output_dir=str(tmp_path),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    return win


@pytest.fixture()
def raw_win(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
) -> MainWindow:
    win = main_win(
        file_or_dir=str(data_path / "raw/2011_000003.jpg"),
        output_dir=str(tmp_path),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    return win


@pytest.fixture()
def critical_messages(*, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    messages: list[str] = []

    def capture_critical(
        _parent: QtWidgets.QWidget, _title: str, text: str
    ) -> QtWidgets.QMessageBox.StandardButton:
        messages.append(text)
        return QtWidgets.QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QtWidgets.QMessageBox, "critical", capture_critical)
    return messages
