from __future__ import annotations

from collections.abc import Callable

import pytest
from PySide6 import QtWidgets
from PySide6.QtCore import QPoint
from PySide6.QtCore import QTimer
from pytestqt.qtbot import QtBot

from ..conftest import _UnansweredDialogs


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


def _exec_message_box_without_escape(*, parent: QtWidgets.QWidget) -> None:
    box = QtWidgets.QMessageBox(parent)
    box.setWindowTitle("Edit Label")
    box.addButton("Keep", QtWidgets.QMessageBox.ButtonRole.ActionRole)
    box.addButton("Replace", QtWidgets.QMessageBox.ButtonRole.ActionRole)
    box.exec()


@pytest.mark.parametrize(
    "open_unanswered",
    [_exec_menu, _open_instant_popup, _exec_message_box_without_escape],
)
def test_overdue_dialog_is_ended_and_named(
    *, qtbot: QtBot, open_unanswered: Callable[..., None]
) -> None:
    parent = QtWidgets.QWidget()
    qtbot.addWidget(parent)
    unanswered = _UnansweredDialogs(deadline_s=0.0)
    watchdog = QTimer(interval=10)
    watchdog.timeout.connect(unanswered.end_overdue)
    watchdog.start()

    open_unanswered(parent=parent)
    watchdog.stop()

    assert len(unanswered.failures) == 1
    assert "'Edit Label'" in unanswered.failures[0]
    assert "with no answer" in unanswered.failures[0]


def test_static_dialog_is_named_by_keyword_arguments() -> None:
    unanswered = _UnansweredDialogs(deadline_s=10.0)
    refuse = unanswered.refuse(name="QFileDialog.getSaveFileName")

    with pytest.raises(AssertionError, match="Save Annotation File"):
        refuse(None, caption="Save Annotation File")

    assert unanswered.failures == [
        "QFileDialog.getSaveFileName('Save Annotation File',) opened with no "
        "answer; patch it in the test"
    ]
