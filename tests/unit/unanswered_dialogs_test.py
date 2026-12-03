from __future__ import annotations

import contextlib
import sys
from collections.abc import Callable
from collections.abc import Iterator

import pytest
from PySide6 import QtGui
from PySide6 import QtWidgets
from PySide6.QtCore import QEventLoop
from PySide6.QtCore import QPoint
from PySide6.QtCore import QTimer
from pytestqt.qtbot import QtBot

from ..conftest import _UnansweredDialogs


@pytest.fixture
def parent(*, qtbot: QtBot) -> QtWidgets.QWidget:
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    return parent


@pytest.fixture
def uncaught(*, monkeypatch: pytest.MonkeyPatch) -> list[BaseException]:
    errors: list[BaseException] = []
    monkeypatch.setattr(
        sys, "excepthook", lambda _type, error, _tb: errors.append(error)
    )
    return errors


@contextlib.contextmanager
def _watch(*, deadline_s: float) -> Iterator[_UnansweredDialogs]:
    unanswered = _UnansweredDialogs(deadline_s=deadline_s)
    watchdog = QTimer(interval=10)
    watchdog.timeout.connect(unanswered.end_overdue)
    watchdog.start()
    try:
        yield unanswered
    finally:
        watchdog.stop()


def _menu(*, parent: QtWidgets.QWidget) -> QtWidgets.QMenu:
    menu = QtWidgets.QMenu(parent)
    menu.addAction("Edit Label")
    return menu


def _exec_menu(*, parent: QtWidgets.QWidget) -> None:
    _menu(parent=parent).exec(QPoint(0, 0))  # ty: ignore[invalid-argument-type]


def _open_instant_popup(*, parent: QtWidgets.QWidget) -> None:
    button = QtWidgets.QToolButton(parent)
    button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
    button.setMenu(_menu(parent=button))
    button.showMenu()


def _open_panel_popup(*, parent: QtWidgets.QWidget) -> None:
    button = QtWidgets.QToolButton(parent)
    button.setAccessibleName("Edit Label")
    button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
    menu = QtWidgets.QMenu(button)
    panel = QtWidgets.QWidgetAction(menu)
    panel.setDefaultWidget(QtWidgets.QLabel("Score"))
    menu.addAction(panel)
    button.setMenu(menu)
    button.showMenu()


def _exec_message_box_without_escape(*, parent: QtWidgets.QWidget) -> None:
    box = QtWidgets.QMessageBox(parent)
    box.setText("Edit Label")
    box.addButton("Keep", QtWidgets.QMessageBox.ButtonRole.ActionRole)
    box.addButton("Replace", QtWidgets.QMessageBox.ButtonRole.ActionRole)
    box.exec()


def _wait_on_opened_dialog(*, parent: QtWidgets.QWidget) -> None:
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("Edit Label")
    loop = QEventLoop()
    dialog.finished.connect(lambda: loop.exit(1))
    QTimer.singleShot(3000, loop, loop.quit)
    dialog.open()
    assert loop.exec() == 1


@pytest.mark.parametrize(
    "open_unanswered",
    [
        _exec_menu,
        _open_instant_popup,
        _open_panel_popup,
        _exec_message_box_without_escape,
        _wait_on_opened_dialog,
    ],
)
def test_overdue_dialog_is_ended_and_named(
    *, parent: QtWidgets.QWidget, open_unanswered: Callable[..., None]
) -> None:
    with _watch(deadline_s=0.0) as unanswered:
        open_unanswered(parent=parent)

    assert len(unanswered.failures) == 1
    assert "'Edit Label'" in unanswered.failures[0]
    assert "with no answer" in unanswered.failures[0]


def test_outer_modal_is_ended_while_inner_modals_come_and_go(
    *, parent: QtWidgets.QWidget
) -> None:
    outer = QtWidgets.QDialog(parent)
    outer.setWindowTitle("Outer")

    def open_inner() -> None:
        if not outer.isVisible():
            return
        inner = QtWidgets.QDialog(outer)
        QTimer.singleShot(50, inner, inner.accept)
        QTimer.singleShot(60, outer, open_inner)
        inner.exec()

    QTimer.singleShot(0, outer, open_inner)
    QTimer.singleShot(3000, outer, outer.reject)
    with _watch(deadline_s=0.3) as unanswered:
        outer.exec()

    assert unanswered.failures[0].startswith("QDialog('Outer',) stayed open")


def test_modal_left_open_fails_the_test(*, parent: QtWidgets.QWidget) -> None:
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("Edit Label")
    dialog.open()
    unanswered = _UnansweredDialogs(deadline_s=10.0)

    unanswered.end_left_open()

    assert unanswered.failures == [
        "QDialog('Edit Label',) was left open at the end of the test"
    ]
    assert not dialog.isVisible()


def test_static_dialog_answers_from_a_qt_slot_without_raising(
    *, uncaught: list[BaseException]
) -> None:
    unanswered = _UnansweredDialogs(deadline_s=10.0)
    about = QtGui.QAction()
    about.triggered.connect(
        lambda: unanswered.refuse(name="QMessageBox.about", no_answer=None)(
            None, "About Labelme", "Image Polygonal Annotation"
        )
    )

    about.trigger()

    assert uncaught == []
    assert unanswered.failures == [
        "QMessageBox.about('About Labelme', 'Image Polygonal Annotation') opened "
        "with no answer; patch it in the test"
    ]


def test_static_dialog_in_close_event_keeps_the_window_open(
    *, parent: QtWidgets.QWidget, uncaught: list[BaseException]
) -> None:
    unanswered = _UnansweredDialogs(deadline_s=10.0)
    question = unanswered.refuse(
        name="QMessageBox.question",
        no_answer=QtWidgets.QMessageBox.StandardButton.Cancel,
    )

    class UnsavedWindow(QtWidgets.QWidget):
        def closeEvent(self, event: QtGui.QCloseEvent, /) -> None:
            if question(self, "Unsaved Changes", "Save annotation changes?") != (
                QtWidgets.QMessageBox.StandardButton.Discard
            ):
                event.ignore()

    window = UnsavedWindow(parent)

    assert not window.close()
    assert uncaught == []
    assert unanswered.failures == [
        "QMessageBox.question('Unsaved Changes', 'Save annotation changes?') "
        "opened with no answer; patch it in the test"
    ]


def test_static_dialog_is_named_by_keyword_arguments() -> None:
    unanswered = _UnansweredDialogs(deadline_s=10.0)
    refuse = unanswered.refuse(name="QFileDialog.getSaveFileName", no_answer=("", ""))

    assert refuse(None, caption="Save Annotation File") == ("", "")
    assert unanswered.failures == [
        "QFileDialog.getSaveFileName('Save Annotation File',) opened with no "
        "answer; patch it in the test"
    ]
