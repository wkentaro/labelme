from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import numpy as np
import pytest
from PySide6 import QtWidgets
from pytestqt.qtbot import QtBot

import labelme._core._save_request
import labelme._save_writer
from labelme._app import MainWindow
from labelme._core._save_request import SaveRequest
from labelme._core._shape import Shape

from .conftest import MainWinFactory
from .conftest import answer_unsaved_changes_prompt
from .conftest import has_unsaved_changes
from .conftest import show_window_and_wait_for_imagedata


def _status(*, win: MainWindow) -> tuple[str, str, bool]:
    return (
        win._status_bar.save.text(),
        win._status_bar.save.toolTip(),
        win._status_bar.retry.isVisible(),
    )


def _edit(*, win: MainWindow, x: float) -> None:
    win._commit_shapes(
        shapes=[Shape(label="object", points=np.array([[x, 10], [20, 10], [20, 20]]))]
    )


def test_status_bar_follows_a_failed_auto_save_through_retry(
    *, raw_win: MainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = labelme._save_writer.write_save_request
    failing = threading.Event()
    failing.set()
    entered = threading.Event()
    release = threading.Event()

    def write(*, request: SaveRequest) -> None:
        if failing.is_set():
            raise PermissionError("read-only output")
        entered.set()
        assert release.wait(5), "test did not release the writer"
        original(request=request)

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    raw_win._actions.save_auto.setChecked(True)
    path = raw_win.current_annotation_file_path()

    _edit(win=raw_win, x=1)
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    assert _status(win=raw_win) == ("Save failed", f"{path}\nread-only output", True)

    failing.clear()
    raw_win._status_bar.retry.click()
    qtbot.waitUntil(entered.is_set)
    assert _status(win=raw_win) == ("Saving…", path, False)

    release.set()
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    assert _status(win=raw_win) == ("Saved", path, False)
    assert Path(path).exists()


def test_status_bar_after_delete_file_drops_a_failed_save(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": False})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "critical",
        lambda *_a, **_k: QtWidgets.QMessageBox.StandardButton.Ok,
    )
    monkeypatch.setattr(win, "_confirm_deletion", lambda **_kwargs: True)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Discard
    )
    original = labelme._core._save_request.write_annotation_file

    def fail(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only output")

    monkeypatch.setattr(labelme._core._save_request, "write_annotation_file", fail)
    _edit(win=win, x=1)
    assert _status(win=win) == ("Unsaved changes", "", False)
    win._actions.save.trigger()
    assert _status(win=win) == ("Save failed", f"{label_file}\nread-only output", True)
    _edit(win=win, x=2)
    assert _status(win=win) == (
        "Unsaved changes",
        f"{label_file}\nread-only output",
        True,
    )

    monkeypatch.setattr(labelme._core._save_request, "write_annotation_file", original)
    win._actions.delete_file.trigger()
    assert not label_file.exists()
    assert _status(win=win) == ("", "", False)

    _edit(win=win, x=3)
    assert _status(win=win) == ("Unsaved changes", "", False)
    win._actions.save.trigger()
    assert _status(win=win) == ("Saved", str(label_file), False)
    assert label_file.exists()

    _edit(win=win, x=4)
    assert _status(win=win) == ("Unsaved changes", "", False)


def test_status_bar_after_opening_another_image_drops_a_failed_save(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / "annotated"), config_overrides={"auto_save": False}
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "critical",
        lambda *_a, **_k: QtWidgets.QMessageBox.StandardButton.Ok,
    )
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Discard
    )

    def fail(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only output")

    monkeypatch.setattr(labelme._core._save_request, "write_annotation_file", fail)
    _edit(win=win, x=1)
    path = win.current_annotation_file_path()
    win._actions.save.trigger()
    assert _status(win=win) == ("Save failed", f"{path}\nread-only output", True)

    win._open_next_image()
    qtbot.waitUntil(lambda: win._document is not None and not win._image.isNull())
    assert _status(win=win) == ("", "", False)

    _edit(win=win, x=2)
    assert _status(win=win) == ("Unsaved changes", "", False)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
def test_status_bar_after_a_failed_save_as_shows_the_error_and_retries_there(
    *,
    raw_win: MainWindow,
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_win._actions.save_auto.setChecked(False)
    read_only = tmp_path / "read-only"
    read_only.mkdir()
    read_only.chmod(0o555)
    destination = read_only / "chosen.json"
    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getSaveFileName",
        lambda **_kwargs: (str(destination), ""),
    )
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "critical",
        lambda *_a, **_k: QtWidgets.QMessageBox.StandardButton.Ok,
    )
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Discard
    )

    _edit(win=raw_win, x=1)
    raw_win._actions.save_as.trigger()
    text, tooltip, retry_visible = _status(win=raw_win)
    assert (text, retry_visible) == ("Save failed", True)
    assert tooltip.startswith(f"{destination}\n")
    assert "Permission denied" in tooltip

    read_only.chmod(0o755)
    raw_win._status_bar.retry.click()
    qtbot.waitUntil(lambda: not raw_win._save_writer.is_busy)
    assert _status(win=raw_win) == ("Saved", str(destination), False)
    assert destination.exists()
    assert not (tmp_path / "2011_000003.json").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
def test_status_bar_after_a_retry_outrun_by_an_edit_drops_the_resolved_failure(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": False})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "critical",
        lambda *_a, **_k: QtWidgets.QMessageBox.StandardButton.Ok,
    )
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Cancel
    )
    entered = threading.Event()
    release = threading.Event()
    original = labelme._save_writer.write_save_request

    def write(*, request: SaveRequest) -> None:
        entered.set()
        assert release.wait(5), "test did not release the writer"
        original(request=request)

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    loaded = label_file.read_bytes()

    _edit(win=win, x=1)
    folder_mode = label_file.parent.stat().st_mode
    label_file.parent.chmod(0o555)
    try:
        win._actions.save.trigger()
    finally:
        label_file.parent.chmod(folder_mode)
    assert label_file.read_bytes() == loaded
    text, failure, retry_visible = _status(win=win)
    assert (text, retry_visible) == ("Save failed", True)
    assert failure.startswith(f"{label_file}\n")
    assert "Permission denied" in failure

    win._status_bar.retry.click()
    qtbot.waitUntil(entered.is_set)
    assert _status(win=win) == ("Saving…", str(label_file), False)

    _edit(win=win, x=2)
    assert _status(win=win) == ("Unsaved changes", failure, True)

    release.set()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    assert label_file.read_bytes() != loaded
    assert _status(win=win) == ("Unsaved changes", "", False)
    assert has_unsaved_changes(win)
    assert not win._can_continue()
    assert len(prompts) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
def test_save_after_a_failed_save_as_and_an_edit_writes_the_chosen_file(
    *,
    raw_win: MainWindow,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_win._actions.save_auto.setChecked(False)
    read_only = tmp_path / "read-only"
    read_only.mkdir()
    destination = read_only / "chosen.json"
    dialogs: list[str] = []

    def choose(**kwargs: str) -> tuple[str, str]:
        dialogs.append(kwargs["dir"])
        return str(destination), ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", choose)
    monkeypatch.setattr(
        QtWidgets.QMessageBox,
        "critical",
        lambda *_a, **_k: QtWidgets.QMessageBox.StandardButton.Ok,
    )
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Discard
    )

    _edit(win=raw_win, x=1)
    read_only.chmod(0o555)
    try:
        raw_win._actions.save_as.trigger()
    finally:
        read_only.chmod(0o755)
    assert _status(win=raw_win)[0] == "Save failed"

    _edit(win=raw_win, x=2)
    raw_win._actions.save.trigger()
    assert _status(win=raw_win) == ("Saved", str(destination), False)
    assert len(dialogs) == 1
    assert destination.exists()
    assert not (tmp_path / "2011_000003.json").exists()


def _hold_writes(*, monkeypatch: pytest.MonkeyPatch) -> list[threading.Event]:
    original = labelme._save_writer.write_save_request
    gates: list[threading.Event] = []

    def write(*, request: SaveRequest) -> None:
        gate = threading.Event()
        gates.append(gate)
        assert gate.wait(5), "test did not release the writer"
        original(request=request)

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    return gates


def _auto_save_a_copied_image(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[MainWindow, Path, Path]:
    images = tmp_path / "images"
    images.mkdir()
    image = images / "0.jpg"
    image.write_bytes((data_path / "raw/2011_000003.jpg").read_bytes())
    output_dir = tmp_path / "A"
    win = main_win(
        file_or_dir=str(images),
        output_dir=str(output_dir),
        config_overrides={"auto_save": True},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Cancel
    )
    return win, image, output_dir / "0.json"


def _fail_auto_save_behind_a_held_write(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[MainWindow, list[threading.Event], Path, str]:
    win, image, label_file = _auto_save_a_copied_image(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
    gates = _hold_writes(monkeypatch=monkeypatch)

    _edit(win=win, x=1)
    qtbot.waitUntil(lambda: len(gates) == 1)
    image.parent.chmod(0o000)
    try:
        _edit(win=win, x=2)
    finally:
        image.parent.chmod(0o755)
    failure = f"{label_file}\n[Errno 13] Permission denied: '{image}'"
    assert _status(win=win) == ("Save failed", failure, True)

    win._actions.save_auto.setChecked(False)
    _edit(win=win, x=3)
    return win, gates, label_file, failure


def _saved_x(*, label_file: Path) -> float:
    return json.loads(label_file.read_text())["shapes"][0]["points"][0][0]


_unreadable_image_fails_capture = pytest.mark.skipif(
    sys.platform == "win32" or sys.version_info >= (3, 14),
    reason="Path.is_file raises EACCES only on POSIX before Python 3.14",
)


@_unreadable_image_fails_capture
def test_status_bar_after_an_earlier_write_finishes_keeps_the_failure(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win, gates, label_file, failure = _fail_auto_save_behind_a_held_write(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )

    gates[0].set()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    assert _status(win=win) == ("Unsaved changes", failure, True)

    win._status_bar.retry.click()
    qtbot.waitUntil(lambda: len(gates) == 2)
    gates[1].set()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    assert _status(win=win) == ("Saved", str(label_file), False)
    assert _saved_x(label_file=label_file) == 3


@_unreadable_image_fails_capture
def test_status_bar_after_an_earlier_write_finishes_behind_a_retry_keeps_the_failure(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win, gates, label_file, failure = _fail_auto_save_behind_a_held_write(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )

    win._status_bar.retry.click()
    gates[0].set()
    qtbot.waitUntil(lambda: len(gates) == 2)
    _edit(win=win, x=4)
    assert _status(win=win) == ("Unsaved changes", failure, True)

    gates[1].set()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    assert _status(win=win) == ("Unsaved changes", "", False)
    assert _saved_x(label_file=label_file) == 3


@_unreadable_image_fails_capture
def test_status_bar_after_a_write_queued_over_a_failure_drops_the_failure(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    win, image, label_file = _auto_save_a_copied_image(
        main_win=main_win,
        qtbot=qtbot,
        data_path=data_path,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
    gates = _hold_writes(monkeypatch=monkeypatch)

    _edit(win=win, x=1)
    qtbot.waitUntil(lambda: len(gates) == 1)
    _edit(win=win, x=2)
    image.parent.chmod(0o000)
    try:
        _edit(win=win, x=3)
    finally:
        image.parent.chmod(0o755)
    failure = f"{label_file}\n[Errno 13] Permission denied: '{image}'"
    assert _status(win=win) == ("Save failed", failure, True)

    _edit(win=win, x=4)
    win._actions.save_auto.setChecked(False)
    _edit(win=win, x=5)
    assert _status(win=win) == ("Unsaved changes", failure, True)

    gates[0].set()
    qtbot.waitUntil(lambda: len(gates) == 2)
    gates[1].set()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    assert _status(win=win) == ("Unsaved changes", "", False)
    assert _saved_x(label_file=label_file) == 4


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
@pytest.mark.parametrize("auto_save_while_retrying", [False, True])
def test_status_bar_after_a_retry_succeeds_behind_another_write_drops_the_failure(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    auto_save_while_retrying: bool,
) -> None:
    output_dir = tmp_path / "A"
    output_dir.mkdir()
    win = main_win(
        file_or_dir=str(data_path / "raw/2011_000003.jpg"),
        output_dir=str(output_dir),
        config_overrides={"auto_save": True},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Cancel
    )
    label_file = output_dir / "2011_000003.json"

    output_dir.chmod(0o555)
    try:
        _edit(win=win, x=1)
        qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    finally:
        output_dir.chmod(0o755)
    text, failure, retry_visible = _status(win=win)
    assert (text, retry_visible) == ("Save failed", True)
    assert failure.startswith(f"{label_file}\n")
    assert "Permission denied" in failure

    gates = _hold_writes(monkeypatch=monkeypatch)
    win._status_bar.retry.click()
    qtbot.waitUntil(lambda: len(gates) == 1)
    _edit(win=win, x=2)
    if not auto_save_while_retrying:
        win._actions.save_auto.setChecked(False)
        _edit(win=win, x=3)
        assert _status(win=win) == ("Unsaved changes", failure, True)

    gates[0].set()
    qtbot.waitUntil(lambda: len(gates) == 2)
    if auto_save_while_retrying:
        win._actions.save_auto.setChecked(False)
        _edit(win=win, x=3)
    assert _status(win=win) == ("Unsaved changes", "", False)
    assert win._actions.save.isEnabled()

    gates[1].set()
    assert not win._can_continue()
    assert len(prompts) == 1
    assert _status(win=win) == ("Unsaved changes", "", False)
    assert _saved_x(label_file=label_file) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
def test_status_bar_after_a_stale_retry_fails_keeps_the_failure(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output_dir = tmp_path / "A"
    output_dir.mkdir()
    win = main_win(
        file_or_dir=str(data_path / "raw/2011_000003.jpg"),
        output_dir=str(output_dir),
        config_overrides={"auto_save": True},
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QtWidgets.QMessageBox.StandardButton.Cancel
    )
    label_file = output_dir / "2011_000003.json"

    output_dir.chmod(0o555)
    try:
        _edit(win=win, x=1)
        qtbot.waitUntil(lambda: not win._save_writer.is_busy)
        failure = _status(win=win)[1]
        assert failure.startswith(f"{label_file}\n")

        gates = _hold_writes(monkeypatch=monkeypatch)
        win._status_bar.retry.click()
        qtbot.waitUntil(lambda: len(gates) == 1)
        win._actions.save_auto.setChecked(False)
        _edit(win=win, x=2)
        gates[0].set()
        qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    finally:
        output_dir.chmod(0o755)
    assert not label_file.exists()
    assert _status(win=win) == ("Unsaved changes", failure, True)
