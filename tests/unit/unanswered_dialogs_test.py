from __future__ import annotations

import contextlib
import sys
import time
from collections.abc import Callable
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest
from PySide6 import QtGui
from PySide6 import QtWidgets
from PySide6.QtCore import SIGNAL
from PySide6.QtCore import QEventLoop
from PySide6.QtCore import QPoint
from PySide6.QtCore import QTimer
from pytestqt.qtbot import QtBot

from .. import conftest
from ..conftest import UnansweredDialogError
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
    unanswered.start(interval_ms=10)
    try:
        yield unanswered
    finally:
        unanswered.stop()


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


@pytest.mark.usefixtures("qapp")
def test_stopped_watchdog_leaves_no_slot_to_disconnect_in_garbage_collection() -> None:
    TIMEOUT: Final = SIGNAL("timeout()")

    with _watch(deadline_s=1.0) as unanswered:
        assert unanswered._watchdog.receivers(TIMEOUT) == 1

    assert unanswered._watchdog.receivers(TIMEOUT) == 0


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


def test_modal_opened_as_an_overdue_modal_ends_is_ended_too(
    *, parent: QtWidgets.QWidget
) -> None:
    first = QtWidgets.QDialog(parent)
    first.setWindowTitle("First")
    second = QtWidgets.QDialog(parent)
    second.setWindowTitle("Second")
    first.finished.connect(second.exec)
    QTimer.singleShot(3000, second, second.reject)
    with _watch(deadline_s=0.0) as unanswered:
        first.exec()

    assert [failure.partition(" ")[0] for failure in unanswered.failures] == [
        "QDialog('First',)",
        "QDialog('Second',)",
    ]


def test_dialog_reopened_after_it_was_ended_raises(
    *, parent: QtWidgets.QWidget, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = QtWidgets.QProgressDialog("Saving…", "", 0, 0, parent)
    stop_reopening_at = time.monotonic() + 3.0
    with _watch(deadline_s=0.0) as unanswered:
        monkeypatch.setattr(
            QtWidgets.QDialog,
            "exec",
            unanswered.refuse_reopened(exec_=QtWidgets.QDialog.exec),
        )
        with pytest.raises(
            UnansweredDialogError,
            match=r"QProgressDialog\('Saving…',\) opened again",
        ):
            while time.monotonic() < stop_reopening_at:
                dialog.exec()

    assert [failure.partition(" ")[0] for failure in unanswered.failures] == [
        "QProgressDialog('Saving…',)"
    ]


def test_close_ends_despite_a_reopened_dialog_in_close_event(
    *, parent: QtWidgets.QWidget, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = QtWidgets.QProgressDialog("Saving…", "", 0, 0, parent)
    dialog.open()
    unanswered = _UnansweredDialogs(deadline_s=10.0)
    unanswered.end_left_open()
    monkeypatch.setattr(
        QtWidgets.QDialog,
        "exec",
        unanswered.refuse_reopened(exec_=QtWidgets.QDialog.exec),
    )
    monkeypatch.setattr(
        QtWidgets.QWidget,
        "close",
        unanswered.close_past_reopened(close=QtWidgets.QWidget.close),
    )

    class SavingWindow(QtWidgets.QWidget):
        def closeEvent(self, _event: QtGui.QCloseEvent, /) -> None:
            dialog.exec()

    window = SavingWindow(parent)
    window.show()

    assert window.close()


def test_modal_opened_in_fixture_teardown_fails_its_own_test(
    *, pytester: pytest.Pytester
) -> None:
    pytester.makeconftest(Path(conftest.__file__).read_text())
    pytester.makepyfile(
        """
        import pytest
        from PySide6 import QtWidgets

        @pytest.fixture
        def opens_dialog_in_teardown(qapp):
            yield
            dialog = QtWidgets.QDialog()
            dialog.setWindowTitle("Opened In Teardown")
            qapp.opened_in_teardown = dialog
            dialog.open()

        def test_opener(opens_dialog_in_teardown):
            pass

        def test_next():
            pass
        """
    )

    result = pytester.runpytest_inprocess("-p", "no:cacheprovider", "-rE")

    result.assert_outcomes(passed=2, errors=1)
    result.stdout.fnmatch_lines(
        [
            "*ERROR at teardown of test_opener*",
            "QDialog('Opened In Teardown',) was left open at the end of the test",
        ]
    )


def test_uncaught_slot_error_under_labelme_hook_fails_its_test(
    *, pytester: pytest.Pytester
) -> None:
    pytester.makeconftest(Path(conftest.__file__).read_text())
    pytester.makepyfile(
        """
        import sys

        from PySide6 import QtGui
        from PySide6 import QtWidgets

        import labelme.__main__

        def test_raising_slot():
            sys.excepthook = labelme.__main__._handle_exception
            action = QtGui.QAction()
            action.triggered.connect(
                lambda: open(QtWidgets.QFileDialog.getOpenFileName(None, "Open")[0])
            )
            action.trigger()

        def test_next():
            pass
        """
    )

    result = pytester.runpytest_subprocess("-p", "no:cacheprovider", timeout=60)

    result.assert_outcomes(passed=1, failed=1, errors=1)
    result.stdout.fnmatch_lines(
        [
            "*ERROR at teardown of test_raising_slot*",
            "QFileDialog.getOpenFileName('Open',) opened with no answer*",
            "*FAILURES*",
            "FileNotFoundError: ?Errno 2? No such file or directory: ''",
        ]
    )


def test_combo_popup_left_open_is_named_by_its_combo_box(
    *, parent: QtWidgets.QWidget
) -> None:
    combo = QtWidgets.QComboBox(parent)
    combo.setAccessibleName("Shape Color Mode")
    combo.addItems(["Auto", "Manual"])
    combo.showPopup()
    unanswered = _UnansweredDialogs(deadline_s=10.0)

    unanswered.end_left_open()

    assert unanswered.failures == [
        "QFrame('Shape Color Mode', 'Auto') was left open at the end of the test"
    ]
