from __future__ import annotations

import functools
import json
import os
import shutil
import sys
import threading
import time
from collections.abc import Callable
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Final

import imgviz
import osam
import pytest
from osam import _registry
from PySide6 import QtWidgets
from PySide6.QtCore import QEvent
from PySide6.QtCore import Qt
from PySide6.QtCore import QTimer
from PySide6.QtCore import QUrl
from PySide6.QtGui import QColor
from PySide6.QtGui import QCursor
from PySide6.QtGui import QGuiApplication
from PySide6.QtGui import QImageReader
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import QColorDialog
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

import labelme.__main__
import labelme._core._image_codec

pytest_plugins = ("pytester",)


def pytest_addoption(parser: pytest.Parser) -> None:  # noqa: GR005 -- pluggy calls hooks positionally
    parser.addoption(
        "--pause",
        action="store_true",
        default=False,
        help="Pause after each GUI test until the window is closed manually.",
    )
    parser.addoption(
        "--headed",
        action="store_true",
        default=False,
        help="Run GUI tests with a visible window (skip QT_QPA_PLATFORM=offscreen).",
    )
    parser.addoption(
        "--update-snapshots",
        action="store_true",
        default=False,
        help=(
            "Regenerate snapshot files under tests/data/snapshots/ instead of "
            "comparing against them. Run once to seed or update snapshots, then "
            "commit the resulting files and re-run without this flag to verify."
        ),
    )


def pytest_configure(config: pytest.Config) -> None:  # noqa: GR005 -- pluggy calls hooks positionally
    if not config.getoption("--headed"):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        # A desktop theme such as gtk3 changes fonts and key handling, so
        # offscreen runs would differ from CI.
        os.environ.pop("QT_QPA_PLATFORMTHEME", None)


def _describe(*, widget: QWidget) -> str:
    texts = [widget.windowTitle(), widget.accessibleName()]
    if isinstance(widget, QtWidgets.QMessageBox):
        texts.append(widget.text())
    if isinstance(widget, QtWidgets.QProgressDialog):
        texts.append(widget.labelText())
    opener = widget.parentWidget()
    if isinstance(opener, QtWidgets.QAbstractButton):
        texts += [opener.text(), opener.accessibleName()]
    if isinstance(opener, QtWidgets.QComboBox):
        texts += [opener.accessibleName(), opener.currentText()]
    if isinstance(widget, QtWidgets.QMenu):
        texts += [widget.title(), *(action.text() for action in widget.actions())]
        texts += [label.text() for label in widget.findChildren(QtWidgets.QLabel)]
    return f"{type(widget).__name__}{tuple(filter(None, texts))[:4]!r}"


def _open_modals_and_popups() -> list[QWidget]:
    return [
        widget
        for widget in QApplication.topLevelWidgets()
        if widget.isVisible()
        and (widget.isModal() or widget.windowType() == Qt.WindowType.Popup)
    ]


def _end(*, widget: QWidget) -> None:
    if not widget.isVisible():
        return
    if isinstance(widget, QtWidgets.QDialog):
        widget.done(QtWidgets.QDialog.DialogCode.Rejected)
    else:
        widget.hide()


class UnansweredDialogError(Exception):
    pass


class _UnansweredDialogs:
    failures: list[str]
    _deadline_s: float
    _open_since: dict[QWidget, float]
    _ended: set[str]
    _watchdog: QTimer

    def __init__(self, *, deadline_s: float) -> None:
        self.failures = []
        self._deadline_s = deadline_s
        self._open_since = {}
        self._ended = set()
        self._watchdog = QTimer()
        self._watchdog.timeout.connect(self.end_overdue)

    def start(self, *, interval_ms: int) -> None:
        self._watchdog.start(interval_ms)

    def stop(self) -> None:
        self._watchdog.stop()
        self._watchdog.timeout.disconnect(self.end_overdue)

    def refuse(self, *, name: str, no_answer: object) -> Callable[..., object]:
        def refuse(*args: object, **kwargs: object) -> object:
            texts = tuple(
                arg for arg in (*args, *kwargs.values()) if isinstance(arg, str)
            )
            self.failures.append(
                f"{name}{texts!r} opened with no answer; patch it in the test"
            )
            return no_answer

        return refuse

    def refuse_reopened(
        self, *, exec_: Callable[[QtWidgets.QDialog], int]
    ) -> Callable[[QtWidgets.QDialog], int]:
        def exec_unless_ended(dialog: QtWidgets.QDialog) -> int:
            description = _describe(widget=dialog)
            if description in self._ended:
                raise UnansweredDialogError(
                    f"{description} opened again after it was ended with no answer"
                )
            return exec_(dialog)

        return exec_unless_ended

    def close_past_reopened(
        self, *, close: Callable[[QWidget], bool]
    ) -> Callable[[QWidget], bool]:
        def close_past_reopened(widget: QWidget) -> bool:
            try:
                return close(widget)
            except UnansweredDialogError:
                return not widget.isVisible()

        return close_past_reopened

    def _record(self, *, widget: QWidget, failure: str) -> None:
        description = _describe(widget=widget)
        if description not in self._ended:
            self._ended.add(description)
            self.failures.append(f"{description} {failure}")

    def end_overdue(self) -> None:
        now = time.monotonic()
        self._open_since = {
            widget: self._open_since.get(widget, now)
            for widget in _open_modals_and_popups()
        }
        for widget, since in self._open_since.items():
            if now - since >= self._deadline_s:
                failure = f"stayed open for {now - since:.1f} s with no answer"
            elif self.failures:
                failure = "opened after the test failed and was ended at once"
            else:
                continue
            self._record(widget=widget, failure=failure)
            QTimer.singleShot(0, widget, functools.partial(_end, widget=widget))

    def end_left_open(self) -> None:
        for widget in _open_modals_and_popups():
            self._record(widget=widget, failure="was left open at the end of the test")
            _end(widget=widget)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item: pytest.Item) -> Iterator[None]:  # noqa: GR005 -- pluggy calls hooks positionally
    unanswered = getattr(item, "funcargs", {}).get("_fail_on_unanswered_dialog")
    if not isinstance(unanswered, _UnansweredDialogs):
        return (yield)
    unanswered.end_left_open()
    try:
        return (yield)
    finally:
        unanswered.end_left_open()
        unanswered.stop()
        if unanswered.failures:
            pytest.fail("\n".join(dict.fromkeys(unanswered.failures)), pytrace=False)


@pytest.fixture(autouse=True)
def _fail_on_unanswered_dialog(
    *,
    qapp: QApplication,  # noqa: ARG001 -- a fixture cannot use usefixtures
    monkeypatch: pytest.MonkeyPatch,
) -> _UnansweredDialogs:
    unanswered = _UnansweredDialogs(deadline_s=10.0)
    no_file = ("", "")
    no_text = ("", False)
    no_answers = {
        QtWidgets.QMessageBox: {
            "about": None,
            "aboutQt": None,
            "critical": QtWidgets.QMessageBox.StandardButton.Cancel,
            "information": QtWidgets.QMessageBox.StandardButton.Cancel,
            "question": QtWidgets.QMessageBox.StandardButton.Cancel,
            "warning": QtWidgets.QMessageBox.StandardButton.Cancel,
        },
        QtWidgets.QFileDialog: {
            "getExistingDirectory": "",
            "getExistingDirectoryUrl": QUrl(),
            "getOpenFileName": no_file,
            "getOpenFileNames": ([], ""),
            "getOpenFileUrl": (QUrl(), ""),
            "getOpenFileUrls": ([], ""),
            "getSaveFileName": no_file,
            "getSaveFileUrl": (QUrl(), ""),
        },
        QtWidgets.QInputDialog: {
            "getDouble": (0.0, False),
            "getInt": (0, False),
            "getItem": no_text,
            "getMultiLineText": no_text,
            "getText": no_text,
        },
    }
    for cls, no_answer_by_name in no_answers.items():
        for name, no_answer in no_answer_by_name.items():
            monkeypatch.setattr(
                cls,
                name,
                unanswered.refuse(name=f"{cls.__name__}.{name}", no_answer=no_answer),
            )
    monkeypatch.setattr(
        QtWidgets.QDialog,
        "exec",
        unanswered.refuse_reopened(exec_=QtWidgets.QDialog.exec),
    )
    monkeypatch.setattr(
        QWidget, "close", unanswered.close_past_reopened(close=QWidget.close)
    )
    monkeypatch.setattr(labelme.__main__, "_handle_exception", sys.excepthook)
    unanswered.start(interval_ms=100)
    return unanswered


@pytest.fixture(autouse=True)
def _delete_closed_widgets() -> Iterator[None]:
    yield
    if QApplication.instance() is not None:
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture(autouse=True)
def _release_held_mouse_buttons() -> Iterator[None]:
    yield
    for button in QGuiApplication.mouseButtons():
        QTest.mouseRelease(QWidget(), button)


@pytest.fixture(autouse=True)
def _park_cursor_off_screen() -> None:
    if QGuiApplication.platformName() == "offscreen":
        QCursor.setPos(-1000, -1000)


@pytest.fixture()
def pause(*, request: pytest.FixtureRequest) -> bool:
    return request.config.getoption("--pause", default=False)


@pytest.fixture()
def use_widget_color_dialog(*, monkeypatch: pytest.MonkeyPatch) -> None:
    class WidgetColorDialog(QColorDialog):
        def __init__(self, *, parent: QWidget, currentColor: QColor) -> None:
            super().__init__(parent=parent, currentColor=currentColor)
            self.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog)

    monkeypatch.setattr(QtWidgets, "QColorDialog", WidgetColorDialog)


@pytest.fixture()
def update_snapshots(*, request: pytest.FixtureRequest) -> bool:
    return request.config.getoption("--update-snapshots")


@pytest.fixture()
def snapshot_dir() -> Path:
    # ``--update-snapshots`` must write back to the real repo tree, not a tmp copy.
    return Path(__file__).parent / "data" / "snapshots"


@pytest.fixture()
def set_allocation_limit(
    *,
    qapp: QApplication,  # noqa: ARG001 -- a fixture cannot use usefixtures
) -> Iterator[Callable[[int], None]]:
    original_limit = QImageReader.allocationLimit()
    yield QImageReader.setAllocationLimit
    QImageReader.setAllocationLimit(original_limit)


def assert_annotation_file_sanity(filename: str, /) -> None:
    label_path = Path(filename)
    assert label_path.exists()

    with open(label_path) as f:
        data = json.load(f)

    assert "imagePath" in data
    image_data = data.get("imageData", None)
    if image_data is None:
        img_file = label_path.parent / data["imagePath"]
        assert img_file.exists()
        img = imgviz.io.imread(img_file)
    else:
        img = labelme._core._image_codec.img_b64_to_arr(img_b64=image_data)

    height, width = img.shape[:2]
    assert height == data["imageHeight"]
    assert width == data["imageWidth"]

    assert "shapes" in data
    for shape in data["shapes"]:
        assert "label" in shape
        assert "points" in shape
        for x, y in shape["points"]:
            assert 0 <= x <= width
            assert 0 <= y <= height


def close_or_pause(
    *, qtbot: QtBot, widget: QWidget, pause: bool, timeout: int = 60_000
) -> None:
    if pause:
        qtbot.waitUntil(lambda: not widget.isVisible(), timeout=timeout)
    else:
        widget.close()


def _create_annotated_nested(*, data_path: Path) -> None:
    dst_dir: Path = data_path / "annotated_nested"
    dst_dir.mkdir()

    (dst_dir / "images").mkdir()
    for image_file in (data_path / "annotated").glob("*.jpg"):
        shutil.copy(image_file, dst_dir / "images" / image_file.name)

    (dst_dir / "annotations").mkdir()
    for json_file in (data_path / "annotated").glob("*.json"):
        dst_json_file = dst_dir / "annotations" / json_file.name
        shutil.copy(json_file, dst_json_file)
        with open(dst_json_file) as f:
            json_data = json.load(f)
        json_data["imagePath"] = str(Path("..") / "images" / json_data["imagePath"])
        with open(dst_json_file, "w") as f:
            json.dump(json_data, f, indent=2)


@pytest.fixture(scope="function")
def data_path(*, tmp_path: Path) -> Path:
    data_path: Path = tmp_path / "data"
    shutil.copytree(
        Path(__file__).parent / "data",
        data_path,
        # Snapshots are read from the source tree, never from the copy.
        ignore=shutil.ignore_patterns("snapshots", "*.py"),
    )

    _create_annotated_nested(data_path=data_path)

    return data_path


# The download worker is a spawned interpreter that re-imports osam before its
# first request, which can exceed pytest-qt's 5 s default on loaded CI runners.
DOWNLOAD_START_TIMEOUT_MS: Final = 30_000


@pytest.fixture
def download_server() -> Iterator[tuple[str, list[str], threading.Event]]:
    requests: list[str] = []
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.path)
            content = {"/bad": b"corrupt", "/large": b"x" * 2**20}.get(
                self.path, b"weights"
            )
            self.send_response(200)
            self.send_header(
                "Content-Length", str(2**33 if self.path == "/large" else len(content))
            )
            self.end_headers()
            if self.path == "/slow":
                release.wait(timeout=5)
            try:
                self.wfile.write(content)
                self.wfile.flush()
                if self.path == "/large":
                    release.wait(timeout=5)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, format: str, *args: object) -> None:  # noqa: ARG002 -- silence local HTTP logs
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", requests, release
    release.set()
    server.shutdown()
    server.server_close()
    thread.join()


def set_model_blobs(
    *, monkeypatch: pytest.MonkeyPatch, name: str, blobs: dict[str, osam.types.Blob]
) -> None:
    model_type = _registry.get_model_type_by_name(name=name)
    monkeypatch.setattr(model_type, "_blobs", blobs)
    # On every device, as SAM3 picks other files for each.
    monkeypatch.setattr(
        model_type, "_device_blobs", classmethod(lambda cls, **_: cls._blobs)
    )
