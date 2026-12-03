from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Final

import pytest
from PySide6.QtWidgets import QFileDialog
from PySide6.QtWidgets import QMessageBox
from pytestqt.qtbot import QtBot

import labelme._save_writer

from ..conftest import close_or_pause
from .conftest import MainWinFactory
from .conftest import answer_unsaved_changes_prompt
from .conftest import draw_and_commit_polygon
from .conftest import has_unsaved_changes
from .conftest import nudge_shape_right
from .conftest import show_window_and_wait_for_imagedata


def test_save_labels_reports_filesystem_failure_without_crashing(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pause: bool,
) -> None:
    RAW_FILE_NAME: Final[str] = "raw/2011_000003.jpg"

    win = main_win(
        file_or_dir=str(data_path / RAW_FILE_NAME),
        output_dir=str(tmp_path),
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)

    errors_shown: list[bool] = []

    def _record_critical(*_args: object, **_kwargs: object) -> int:
        errors_shown.append(True)
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "critical", _record_critical)

    def _raise(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only output directory")

    monkeypatch.setattr("pathlib.Path.mkdir", _raise)

    saved = win.save_labels(label_path=str(tmp_path / "out" / "2011_000003.json"))

    assert saved is False
    assert errors_shown
    assert has_unsaved_changes(win)

    monkeypatch.setattr(win, "_can_continue", lambda: True)
    close_or_pause(qtbot=qtbot, widget=win, pause=pause)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
def test_undo_after_a_failed_save_to_the_opened_file_keeps_unsaved_changes(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    loaded = label_file.read_bytes()
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": False})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Cancel
    )
    monkeypatch.setattr(
        QMessageBox, "critical", lambda *_a, **_k: QMessageBox.StandardButton.Ok
    )
    nudge_shape_right(qtbot=qtbot, win=win)
    folder_mode = label_file.parent.stat().st_mode
    label_file.parent.chmod(0o555)
    try:
        win._actions.save.trigger()
    finally:
        label_file.parent.chmod(folder_mode)
    assert label_file.read_bytes() == loaded

    win._actions.undo.trigger()

    assert has_unsaved_changes(win)
    assert win._status_bar.save.text() == "Unsaved changes"
    assert win._status_bar.retry.isVisible()
    assert not win._can_continue()
    assert prompts == ['Save annotation changes to "2011_000003.jpg"?']


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
def test_undo_after_a_failed_auto_save_to_the_opened_file_keeps_unsaved_changes(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    loaded = label_file.read_bytes()
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": True})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Cancel
    )
    folder_mode = label_file.parent.stat().st_mode
    label_file.parent.chmod(0o555)
    try:
        nudge_shape_right(qtbot=qtbot, win=win)
        qtbot.waitUntil(lambda: win._status_bar.save.text() == "Save failed")

        win._actions.undo.trigger()
        qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    finally:
        label_file.parent.chmod(folder_mode)

    assert label_file.read_bytes() == loaded
    assert has_unsaved_changes(win)
    assert win._status_bar.save.text() == "Save failed"
    assert win._status_bar.retry.isVisible()
    assert not win._can_continue()
    assert prompts == ['Save annotation changes to "2011_000003.jpg"?']


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
def test_undo_after_a_failed_auto_save_to_the_file_it_wrote_keeps_unsaved_changes(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": True})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Cancel
    )
    nudge_shape_right(qtbot=qtbot, win=win, shape_index=0)
    qtbot.waitUntil(lambda: win._status_bar.save.text() == "Saved")
    written = label_file.read_bytes()
    folder_mode = label_file.parent.stat().st_mode
    label_file.parent.chmod(0o555)
    try:
        nudge_shape_right(qtbot=qtbot, win=win, shape_index=1)
        qtbot.waitUntil(lambda: win._status_bar.save.text() == "Save failed")

        win._actions.undo.trigger()
        qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    finally:
        label_file.parent.chmod(folder_mode)

    assert label_file.read_bytes() == written
    assert has_unsaved_changes(win)
    assert win._status_bar.save.text() == "Save failed"
    assert win._status_bar.retry.isVisible()
    assert not win._can_continue()
    assert prompts == ['Save annotation changes to "2011_000003.jpg"?']


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
@pytest.mark.parametrize(
    "file_name", ["raw/2011_000003.jpg", "annotated/2011_000003.json"]
)
def test_retry_of_a_failed_save_as_after_discard_reports_the_failure(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    file_name: str,
) -> None:
    win = main_win(
        file_or_dir=str(data_path / file_name), config_overrides={"auto_save": False}
    )
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    had_annotation_file = win._actions.delete_file.isEnabled()
    draw_and_commit_polygon(
        qtbot=qtbot, win=win, label="cat", vertices=((0.2, 0.2), (0.6, 0.2), (0.6, 0.6))
    )
    empty_folder = tmp_path / "empty"
    empty_folder.mkdir()
    monkeypatch.setattr(
        QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(empty_folder)
    )
    answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )
    win._actions.open_dir.trigger()
    read_only = tmp_path / "read_only"
    read_only.mkdir()
    chosen = read_only / "chosen.json"
    monkeypatch.setattr(win, "prompt_save_file_path", lambda: str(chosen))
    monkeypatch.setattr(
        QMessageBox, "critical", lambda *_a, **_k: QMessageBox.StandardButton.Ok
    )
    read_only.chmod(0o555)
    try:
        win._actions.save_as.trigger()
        assert win._status_bar.save.text() == "Save failed"

        win._status_bar.retry.click()
        qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    finally:
        read_only.chmod(0o755)

    assert win._status_bar.save.text() == "Save failed"
    assert win._status_bar.retry.isVisible()
    assert win._actions.delete_file.isEnabled() == had_annotation_file
    assert not chosen.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
@pytest.mark.parametrize("target_name", ["2011_000003.json", "other.json"])
def test_failed_save_as_without_edits_leaves_unsaved_changes(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    target_name: str,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    target = label_file.with_name(target_name)
    loaded = label_file.read_bytes()
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": False})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    monkeypatch.setattr(win, "prompt_save_file_path", lambda: str(target))
    monkeypatch.setattr(
        QMessageBox, "critical", lambda *_a, **_k: QMessageBox.StandardButton.Ok
    )
    folder_mode = label_file.parent.stat().st_mode
    label_file.parent.chmod(0o555)
    try:
        win._actions.save_as.trigger()
    finally:
        label_file.parent.chmod(folder_mode)
    assert label_file.read_bytes() == loaded
    assert not label_file.with_name("other.json").exists()
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Discard
    )

    assert has_unsaved_changes(win)
    win.close()
    assert prompts == ['Save annotation changes to "2011_000003.jpg"?']


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
def test_close_asks_after_a_failed_retry_of_an_undone_edit(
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
        QMessageBox, "critical", lambda *_a, **_k: QMessageBox.StandardButton.Ok
    )
    draw_and_commit_polygon(
        qtbot=qtbot, win=win, label="cat", vertices=((0.2, 0.2), (0.6, 0.2), (0.6, 0.6))
    )
    folder_mode = label_file.parent.stat().st_mode
    label_file.parent.chmod(0o555)
    try:
        win._actions.save.trigger()
    finally:
        label_file.parent.chmod(folder_mode)
    assert win._status_bar.save.text() == "Save failed"
    release = threading.Event()

    def write(**_kwargs: object) -> None:
        assert release.wait(5), "test did not release the writer"
        raise PermissionError("read-only output")

    monkeypatch.setattr(labelme._save_writer, "write_save_request", write)
    win._status_bar.retry.click()
    win._actions.undo.trigger()
    release.set()
    qtbot.waitUntil(lambda: not win._save_writer.is_busy)
    label_file.unlink()
    prompts = answer_unsaved_changes_prompt(
        monkeypatch=monkeypatch, response=QMessageBox.StandardButton.Cancel
    )

    assert has_unsaved_changes(win)
    assert win._status_bar.save.text() == "Unsaved changes"
    assert win._status_bar.retry.isVisible()
    assert not win._can_continue()
    assert prompts == ['Save annotation changes to "2011_000003.jpg"?']


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX folder permissions")
def test_delete_file_after_a_failed_rewrite_of_a_save_as_target_removes_it(
    *,
    main_win: MainWinFactory,
    qtbot: QtBot,
    data_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label_file = data_path / "annotated/2011_000003.json"
    custom = label_file.with_name("custom.json")
    win = main_win(file_or_dir=str(label_file), config_overrides={"auto_save": False})
    show_window_and_wait_for_imagedata(qtbot=qtbot, win=win)
    monkeypatch.setattr(win, "prompt_save_file_path", lambda: str(custom))
    monkeypatch.setattr(
        QMessageBox, "critical", lambda *_a, **_k: QMessageBox.StandardButton.Ok
    )
    win._actions.save_as.trigger()
    assert custom.exists()
    nudge_shape_right(qtbot=qtbot, win=win)
    folder_mode = label_file.parent.stat().st_mode
    label_file.parent.chmod(0o555)
    try:
        win._actions.save.trigger()
    finally:
        label_file.parent.chmod(folder_mode)
    assert win._status_bar.save.text() == "Save failed"
    messages: list[str] = []

    def confirm(*, message: str) -> bool:
        messages.append(message)
        return True

    monkeypatch.setattr(win, "_confirm_deletion", confirm)
    win._actions.delete_file.trigger()

    assert messages == ['Delete "custom.json"? You can\'t undo this.']
    assert not custom.exists()
    assert label_file.exists()
